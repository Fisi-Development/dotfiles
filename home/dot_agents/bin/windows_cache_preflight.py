"""Check Windows cache locations before cleanup without changing existing caches."""

import os
from pathlib import Path, PureWindowsPath
import subprocess
import tomllib


CORE = set("""
    PATH PATHEXT SHELL COMSPEC SYSTEMROOT WINDIR SYSTEMDRIVE
    USERNAME USERDOMAIN USERPROFILE HOMEDRIVE HOMEPATH
    PROGRAMFILES PROGRAMFILES(X86) PROGRAMW6432 PROGRAMDATA
    LOCALAPPDATA APPDATA TEMP TMP TMPDIR POWERSHELL PWSH
""".split())


def identity(path):
    try:
        stat = path.lstat()
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino


def check(command, config, key, legacy, env):
    label = " ".join(command)
    try:
        value = tomllib.loads(config.read_text(encoding="utf-8-sig"))
        for part in key.split("."):
            value = value[part]
        if not isinstance(value, str) or not PureWindowsPath(value).is_absolute():
            raise ValueError("expected an absolute Windows path")
        expected = PureWindowsPath(value)
        if expected == PureWindowsPath(legacy):
            raise ValueError("the configured store is the legacy cache")
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"FAIL {label}: set {key} in {config} ({error})")
        return False

    before = identity(legacy)
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True,
                                timeout=30, check=True)
        actual = result.stdout.strip()
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"FAIL {label}: {error} {getattr(error, 'stderr', '') or ''}")
        actual = ""

    if identity(legacy) != before:
        print(f"FAIL {label}: legacy cache appeared or changed at {legacy}. Stop cleanup.")
        return False
    if PureWindowsPath(actual) != expected:
        print(f"FAIL {label}: got {actual!r}, expected {expected} from {config} ({key})")
        return False
    state = "absent" if before is None else "already present, same directory"
    print(f"OK {label} -> {actual} | legacy {legacy} ({state})")
    return True


def main():
    env = {k.upper(): v for k, v in os.environ.items() if k.upper() in CORE}
    env.setdefault("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    print("Codex core environment: BUN_INSTALL_CACHE_DIR and UV_CACHE_DIR absent")
    try:
        home = Path(env["USERPROFILE"])
        roaming = Path(env["APPDATA"])
        local = Path(env["LOCALAPPDATA"])
        bun = check(["bun", "pm", "cache"], home / ".bunfig.toml", "install.cache.dir",
                    home / ".bun/install/cache", env)
        uv = check(["uv", "cache", "dir"], roaming / "uv/uv.toml", "cache-dir",
                   local / "uv/cache", env)
    except (KeyError, OSError) as error:
        print(f"FAIL check Windows profile paths and permissions: {error}")
        return 1
    return 0 if bun and uv else 1


if __name__ == "__main__":
    raise SystemExit(main())
