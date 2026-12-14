"""Pin Codex settings in ~/.codex*/config.toml on this host.

chezmoi runs this after every apply (run_after_codex-settings.*). Codex owns
config.toml and chezmoi only seeds it (create_private_config.toml), so a setting that
must reach existing hosts is patched here instead. It is idempotent and touches
only the pinned keys, leaving the rest of the file byte for byte.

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

What counts is the parsed file, not its text: a setting is read with tomllib, the
patch edits plain `key = value` lines, and the result is written only when parsing
it gives every setting its wanted value. A file the line patch cannot fix (a quoted
or dotted key, a table written another way) is left alone and the run exits 1, so
the chezmoi hook shows it. Needs Python 3.11+ for tomllib.

`--check` prints each setting per config and exits 1 when one is missing or
wrong.
"""
from __future__ import annotations

from pathlib import Path
import re
import sys

try:
    import tomllib
except ImportError:  # Python before 3.11.
    tomllib = None

# (table, key) -> wanted value. Table None is the top level.
SETTINGS = {
    (None, 'project_doc_max_bytes'): 131072,
    ('desktop', 'external-agent-import-sync-enabled'): False,
}
HOME = Path.home()
HEADER = re.compile(r'^\s*\[\s*([^\[\]"\']+?)\s*\]\s*(#.*)?$')


def toml(value):
    if isinstance(value, str):
        return '"' + value + '"'
    return str(value).lower() if isinstance(value, bool) else str(value)


def matches(got, want):
    # Typed: "false" or 0 is not false, and True == 1 must not count.
    return type(got) is type(want) and got == want


def parse(text):
    # Floats as strings: an unrelated `x = nan` would otherwise never compare equal.
    return tomllib.loads(text, parse_float=str)


def effective(data, table, key):
    scope = data if table is None else data.get(table)
    return scope.get(key) if isinstance(scope, dict) else None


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


def insert(lines, at, new, eol):
    if at and not lines[at - 1].endswith('\n'):
        lines[at - 1] += eol
    lines[at:at] = new


def patch(path, check, *, hub=False):
    """Return ({label: (got, want, matches)}, ok)."""
    # newline='' keeps the file's own line endings: text mode would turn every LF into
    # CRLF on Windows when it writes.
    with open(path, encoding='utf-8', newline='') as f:
        text = f.read()
    try:
        data = parse(text)
    except tomllib.TOMLDecodeError as e:
        print(f'codex-settings: {path} does not parse as TOML ({e}); left alone', file=sys.stderr)
        return {f'{path.parent.name} {label(t, k)}': (None, toml(w), False)
                for (t, k), w in SETTINGS.items()}, False
    # The old and new names are aliases. Codex rejects a config with both.
    keys = ('max_concurrent_threads_per_session', 'max_threads')
    present = [k for k in keys if effective(data, 'agents', k) is not None]
    if len(present) > 1:
        print(f'codex-settings: duplicate concurrency keys in {path}, left alone', file=sys.stderr)
        return {}, False
    settings = {} if hub else SETTINGS.copy()
    settings['agents', next(iter(present), keys[0])] = 128
    name = path.parent.name
    found = {f'{name} {label(t, k)}': (effective(data, t, k), w) for (t, k), w in settings.items()}
    todo = [(t, k, w) for (t, k), w in settings.items() if not matches(effective(data, t, k), w)]
    report = {n: (None if g is None else toml(g), toml(w), matches(g, w)) for n, (g, w) in found.items()}
    if check or not todo:
        return report, True

    lines = text.splitlines(keepends=True)
    eol = '\r\n' if lines and lines[0].endswith('\r\n') else '\n'
    for table, key, want in todo:
        line = f'{key} = {toml(want)}{eol}'
        pattern = re.compile(rf'^\s*{re.escape(key)}\s*=')
        span = section(lines, table)
        hit = None if span is None else next(
            (i for i in range(*span) if pattern.match(lines[i])), None)
        if hit is not None:
            lines[hit] = line if lines[hit].endswith('\n') else line.rstrip('\r\n')
        elif span is not None:
            # Insert after the table's last key line, before trailing blank lines.
            at = span[1]
            while at > span[0] and not lines[at - 1].strip():
                at -= 1
            insert(lines, at, [line], eol)
        else:
            insert(lines, len(lines), [eol, f'[{table}]{eol}', line], eol)
    new = ''.join(lines)
    try:
        result = parse(new)
    except tomllib.TOMLDecodeError:
        result = None
    # The parsed result must be the parsed original with only the wanted values set, so
    # an edit that landed inside a multi-line string, or anywhere else, is never written.
    expected = parse(text)
    for table, key, want in todo:
        scope = expected if table is None else expected.setdefault(table, {})
        if isinstance(scope, dict):
            scope[key] = want
        else:  # `desktop = "..."`: no table to put the key in.
            expected = None
            break
    if expected is None or result != expected:
        print(f'codex-settings: could not set {", ".join(label(t, k) for t, k, _ in todo)} in {path} '
              'with a line edit; left alone, set it by hand', file=sys.stderr)
        return report, False
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(new)
    print(f'codex-settings: set {", ".join(label(t, k) for t, k, _ in todo)} in {path}')
    return {n: (toml(w), toml(w), True) for n, (_, w) in found.items()}, True


def main():
    if tomllib is None:
        print('codex-settings: needs Python 3.11+ (tomllib); nothing checked or changed', file=sys.stderr)
        return 1
    check = '--check' in sys.argv[1:]
    found, ok = {}, True
    for home in ('.codex', '.codex-work', '.codex-hub-personal'):
        path = HOME / home / 'config.toml'
        if path.is_file():
            got, fine = patch(path, check, hub=home == '.codex-hub-personal')
            found.update(got)
            ok = ok and fine
    if not check:
        return 0 if ok else 1
    bad = int(not ok)
    for key, (got, want, good) in sorted(found.items()):
        bad += not good
        print(f'{"ok " if good else "BAD"} {key} = {got} (want {want})')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
