"""Pin Codex settings in ~/.codex*/config.toml on this host.

chezmoi runs this after every apply (run_after_codex-settings.*). Codex owns
config.toml and chezmoi only seeds it (create_private_config.toml), so a setting that
must reach existing hosts is patched here instead. It is idempotent and touches
only the keys in SETTINGS, leaving the rest of the file byte for byte.

- project_doc_max_bytes = 131072 (top level): Codex reads at most 32 KiB of
  AGENTS.md per session by default (budget shared across the root-to-cwd chain),
  so it saw only the first 536 of 1,784 lines of the Hermes repo's 81-96 KB
  AGENTS.md and none of apps/desktop/AGENTS.md. Claude Code loads the whole file.
  Raising the cap took Astra from 0/3 to 2/3 on the PF-002 composer replay (h113),
  with Sol unchanged at 3/3 (prompt-flexibility-pf001, pf002/rounds.md round 11).
- [desktop] external-agent-import-sync-enabled = false: with it on, the Codex
  desktop app imports Claude Code's home items about every 12 hours and copied
  ~/.claude/skills/synced (claude.ai account skills) into Codex's skills root
  ~/.agents/skills, where every harness that reads that root listed them twice
  (bosun case own-tools-sync/unknown-writer-copies-claude-ai-synced-skills-into-agents,
  Nov-Dec 2026). Royal's skills reach Codex through ~/.agents/skills already.

`--check` prints each setting per config and exits 1 when one is missing or
wrong.
"""
from __future__ import annotations

from pathlib import Path
import re
import sys

# (table, key) -> value as written in TOML. Table None is the top level.
SETTINGS = {
    (None, 'project_doc_max_bytes'): '131072',
    ('desktop', 'external-agent-import-sync-enabled'): 'false',
}
HOME = Path.home()
HEADER = re.compile(r'^\s*\[\s*([^\[\]]+?)\s*\]\s*(#.*)?$')


def is_header(line):
    return line.lstrip().startswith('[')


def section(lines, table):
    """Return (start, end) of a table's key lines, or None when the table is absent.

    The top level runs from the first line to the first table header; a table
    runs from the line after its own header to the next header.
    """
    if table is None:
        return 0, next((i for i, line in enumerate(lines) if is_header(line)), len(lines))
    for i, line in enumerate(lines):
        m = HEADER.match(line)
        if m and m.group(1) == table:
            end = next((j for j in range(i + 1, len(lines)) if is_header(lines[j])), len(lines))
            return i + 1, end
    return None


def label(table, key):
    return key if table is None else f'[{table}] {key}'


def patch(path, check):
    # newline='' keeps the file's own line endings: text mode would turn every LF into
    # CRLF on Windows when it writes.
    with open(path, encoding='utf-8', newline='') as f:
        lines = f.read().splitlines(keepends=True)
    eol = '\r\n' if lines and lines[0].endswith('\r\n') else '\n'
    found, changed = {}, []
    for (table, key), want in SETTINGS.items():
        pattern = re.compile(rf'^\s*{re.escape(key)}\s*=\s*(\S+)')
        span = section(lines, table)
        hit = None if span is None else next(
            (i for i in range(*span) if pattern.match(lines[i])), None)
        got = pattern.match(lines[hit]).group(1) if hit is not None else None
        found[f'{path.parent.name} {label(table, key)}'] = (got, want)
        if check or got == want:
            continue
        if lines and not lines[-1].endswith('\n'):
            lines[-1] += eol
        if hit is not None:
            lines[hit] = f'{key} = {want}{eol}'
        elif span is not None:
            # Insert after the table's last key line, before trailing blank lines.
            at = span[1]
            while at > span[0] and not lines[at - 1].strip():
                at -= 1
            lines.insert(at, f'{key} = {want}{eol}')
        else:
            lines.extend([eol, f'[{table}]{eol}', f'{key} = {want}{eol}'])
        changed.append(label(table, key))
    if changed:
        text = ''.join(lines)
        if not valid(text):
            print(f'codex-settings: not writing {path}: the patched file does not parse as TOML',
                  file=sys.stderr)
            return found
        with open(path, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        print(f'codex-settings: set {", ".join(changed)} in {path}')
    return found


def valid(text):
    try:
        import tomllib
    except ImportError:  # Python before 3.11: skip the parse check.
        return True
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return False
    return True


def main():
    check = '--check' in sys.argv[1:]
    found = {}
    for home in ('.codex', '.codex-work'):
        path = HOME / home / 'config.toml'
        if path.is_file():
            found.update(patch(path, check))
    if not check:
        return 0
    bad = 0
    for key, (got, want) in sorted(found.items()):
        ok = got == want
        bad += not ok
        print(f'{"ok " if ok else "BAD"} {key} = {got} (want {want})')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
