"""Read-only preflight and encrypted staging. No apply, config edit or rollout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BASE = "92933edd361e3a7f80c9b4403b62cf5862ea28de"
SOURCE = "home/encrypted_AGENTS.md.age"
CONFIG = "home/.chezmoi.toml.tmpl"
CLAUDE = "home/private_dot_claude/encrypted_CLAUDE.md.age"
WORK = "home/dot_codex-work/AGENTS.md"
PLAIN = {
    "home/dot_config/opencode/AGENTS.md": ".config/opencode/AGENTS.md",
    **{"home/dot_agents/" + name: ".agents/" + name for name in (
        "authorization-policy.md", "install-authorization-policy.py",
        "opencode-worker-boundary.md", "standing-alignment.md", "model-policy.toml",
    )},
}
PROTECTED = (
    ".chezmoiroot", "home/.chezmoiignore", CONFIG, CLAUDE, WORK, *PLAIN,
    "home/private_dot_codex/symlink_AGENTS.md.tmpl",
    "home/private_dot_gemini/symlink_AGENTS.md.tmpl",
    "home/dot_agents/bin/executable_subscription-hub-profiles.py",
    "home/private_dot_codex/modify_hooks.json", "home/dot_codex-work/modify_hooks.json",
    "home/private_dot_claude/modify_settings.json",
    "home/private_dot_claude-hub-personal/modify_private_settings.json",
    "home/private_dot_gemini/modify_settings.json",
    "home/dot_config/opencode/modify_private_opencode.json",
)
# Review a new base and the complete result before changing either pin.
RESULT = "2325637066b234893fbab0f1ae19e5b45d0e39ad942751cb3f2a20e28b46a66f"
FLEET_HEADER = "4605f8765e1e2919abacf03fa6c6468b4a318ca1ede9978588bd8cda55554b9c"


class Drift(Exception):
    pass


def require(ok, label):
    if not ok:
        raise Drift(label)


def run(argv, data=b""):
    proc = subprocess.run(argv, input=data, capture_output=True, cwd=ROOT)
    require(proc.returncode == 0, argv[0] + " failed")
    return proc.stdout


def pinned(path):
    return run(["git", "--no-replace-objects", "cat-file", "blob", BASE + ":" + path])


def decrypt(blob):
    key = Path.home() / ".config/chezmoi/key.txt"
    return run(["age", "-d", "-i", str(key)], blob)


def regular(path):
    require(path.is_file() and not path.is_symlink(), "expected regular file " + path.name)
    return path.read_bytes()


def compose(original, intro):
    # One-based inclusive ranges in BASE only. Keep the original bytes, including
    # paragraph breaks, through the last protected marker. Never parse a live edit.
    lines = original.splitlines(keepends=True)
    require(len(lines) == 95 and intro.endswith(b"\n"), "source shape")
    commands = lines[33] + lines[41]  # 34 and 42
    ownership = b"".join(lines[46:50])  # 47..50
    shipping = b"".join(lines[64:69])  # 65..69
    runtime_and_gates = b"".join(lines[73:])  # 74..95
    return b"\n".join((intro, commands, ownership + shipping + runtime_and_gates))


def rebuild(original):
    intro = decrypt(regular(Path(__file__).with_name("intro.md.age")))
    candidate = compose(original, intro)
    require(hashlib.sha256(candidate).hexdigest() == RESULT, "unreviewed result")
    require(all(name in candidate for name in (
        b"t3-swarm", b"full-send", b"Full Send", b"Tee Up", b"Full Stop", b".stop",
    )), "missing workflow")
    require(len(candidate) < len(original), "no reduction")
    return candidate


def check_home(home, agreement, claude, files):
    def expect(name, expected):
        require(regular(home / name) == expected, "target drift " + name)

    expect("AGENTS.md", agreement)
    expect(".claude/CLAUDE.md", claude)
    for src, name in PLAIN.items():
        expect(name, files[src])
    for profile in (".codex-work", ".codex-hub-work"):
        root = home / profile
        if root.exists() or root.is_symlink():
            expect(profile + "/AGENTS.md", files[WORK])
            override = root / "AGENTS.override.md"
            require(not (override.exists() or override.is_symlink()), "work override")
    hub = home / ".claude-hub-personal"
    if hub.exists() or hub.is_symlink():
        entry = hub / "CLAUDE.md"
        if entry.is_symlink():
            require(entry.resolve() == home / ".claude/CLAUDE.md", "Claude hub link")
        else:
            expect(".claude-hub-personal/CLAUDE.md", claude)
    for profile in (".codex", ".codex-hub-personal", ".gemini"):
        root = home / profile
        if profile != ".codex" and not (root.exists() or root.is_symlink()):
            continue
        entry = root / "AGENTS.md"
        if os.name == "nt" and profile == ".codex-hub-personal" and not entry.is_symlink():
            # subscription-hub-profiles can maintain a copy without Developer Mode.
            expect(profile + "/AGENTS.md", agreement)
        else:
            require(entry.is_symlink() and entry.resolve() == home / "AGENTS.md",
                    "shared link " + profile)
        if profile == ".gemini":
            continue
        digest = home / ".agents/fleet-memory.md"
        override = root / "AGENTS.override.md"
        if digest.exists() or digest.is_symlink() or override.exists() or override.is_symlink():
            header, _, body = regular(override).partition(b"\n\n")
            require(hashlib.sha256(header).hexdigest() == FLEET_HEADER
                    and body == agreement.rstrip() + b"\n\n" + regular(digest),
                    "stale override " + profile)


def stage(cipher, candidate, config):
    recipients = re.findall(rb'^\s*recipient\s*=\s*"(age1[a-z0-9]+)"\s*$', config, re.M)
    require(len(recipients) == 1, "recipient configuration")
    encrypted = run(["age", "-a", "-r", recipients[0].decode("ascii")], candidate)
    require(decrypt(encrypted) == candidate, "encryption round trip")
    parent = Path(tempfile.gettempdir()).resolve()
    require(not parent.is_relative_to(ROOT), "scratch inside source")
    out = Path(tempfile.mkdtemp(dir=parent, prefix="agreement-"))
    for state, data in (("rollback", cipher), ("candidate", encrypted)):
        path = out / state / SOURCE
        path.parent.mkdir(mode=0o700, parents=True)
        path.write_bytes(data)
    return out


def render(source):
    # Never evaluate templates or hooks supplied by a pair. Expose just one
    # encrypted file to chezmoi and capture the rendered target in memory.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        dest = root / "dest"
        dest.mkdir()
        path = root / SOURCE
        path.parent.mkdir()
        path.write_bytes(source)
        config = root / "chezmoi.toml"
        key = Path.home() / ".config/chezmoi/key.txt"
        config.write_text('encryption = "age"\n[age]\nidentity = ' + json.dumps(str(key)) + "\n",
                          encoding="utf-8")
        return run(["chezmoi", "--config", config, "--source", path.parent, "--destination", dest,
                    "--persistent-state", root / "state", "--cache", root / "cache",
                    "--use-builtin-age=true", "--no-tty", "cat", dest / "AGENTS.md"])


def check_pair(out, cipher, candidate):
    require(regular(out / "rollback" / SOURCE) == cipher, "rollback mismatch")
    incoming = regular(out / "candidate" / SOURCE)
    require(render(incoming) == candidate, "staged candidate mismatch")
    require(render(cipher) == decrypt(cipher), "rollback render mismatch")
    return incoming


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stage", action="store_true", help="create a fresh private scratch pair")
    mode.add_argument("--pair", type=Path, help="verify an existing scratch pair")
    parser.add_argument("--source", choices=("base", "candidate"), default="base")
    parser.add_argument("--target", choices=("base", "candidate"), default="base")
    args = parser.parse_args()
    if "candidate" in (args.source, args.target) and not args.pair:
        parser.error("candidate checks require --pair")
    files = {name: pinned(name) for name in PROTECTED}
    for name, data in files.items():
        require(regular(ROOT / name) == data, "source drift " + name)
    cipher = pinned(SOURCE)
    original = decrypt(cipher)
    candidate = rebuild(original)
    incoming = check_pair(args.pair, cipher, candidate) if args.pair else None
    expected = incoming if args.source == "candidate" else cipher
    require(regular(ROOT / SOURCE) == expected, "agreement source drift")
    target = candidate if args.target == "candidate" else original
    check_home(Path.home().resolve(), target, decrypt(files[CLAUDE]), files)
    if args.stage:
        out = stage(cipher, candidate, files[CONFIG])
        check_pair(out, cipher, candidate)
        print("pair", out)
    print("verified", BASE, "source", args.source, "target", args.target,
          "bytes", len(original), len(candidate))


if __name__ == "__main__":
    try:
        main()
    except Drift as exc:
        raise SystemExit("stopped: " + str(exc)) from None
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit("stopped: " + type(exc).__name__) from None
