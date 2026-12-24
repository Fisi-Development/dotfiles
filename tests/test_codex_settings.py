"""Checks for codex_settings.py, which pins Codex settings in an existing config.toml."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / 'home/dot_agents/bin/codex_settings.py'
SEED = Path(__file__).resolve().parents[1] / 'home/private_dot_codex/create_private_config.toml'

# The shape of DESKTOP-O91444G's live config on 3 Dec 2026: the import switch on inside
# [desktop], followed by [desktop.*] subtables that must not be mistaken for [desktop].
LIVE = '''model = "gpt-6"
project_doc_max_bytes = 131072

[projects.'c:\\users\\gwmai\\git\\harbor']
trust_level = "trusted"

[desktop]
show-context-window-usage = true
external-agent-import-sync-enabled = true
enabled-reasoning-efforts = [
    "low",
    "high",
]

[desktop.open-in-target-preferences]
external-agent-import-sync-enabled = true

[desktop.daybreak-enabled]
value = true
'''


LIVE += '\n[agents]\nmax_concurrent_threads_per_session = 128\n'


class CodexSettingsTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        spec = importlib.util.spec_from_file_location('codex_settings', SCRIPT)
        self.script = importlib.util.module_from_spec(spec)
        with patch.object(Path, 'home', return_value=self.home):
            spec.loader.exec_module(self.script)
        self.config = self.home / '.codex/config.toml'
        self.config.parent.mkdir()

    def write(self, text):
        # Bytes, so Windows text mode cannot turn the fixture's LF into CRLF.
        self.config.write_bytes(text.encode('utf-8'))

    def text(self):
        return self.config.read_bytes().decode('utf-8')

    def run_script(self, *args):
        out = io.StringIO()
        with patch('sys.argv', ['codex_settings.py', *args]), redirect_stdout(out), \
                redirect_stderr(io.StringIO()):
            code = self.script.main()
        return code, out.getvalue()

    def parsed(self):
        return tomllib.loads(self.text())

    def test_turns_off_the_import_switch_in_desktop_only(self):
        self.write(LIVE)
        self.assertEqual(self.run_script('--check')[0], 1)

        self.assertEqual(self.run_script()[0], 0)

        data = self.parsed()
        self.assertIs(data['desktop']['external-agent-import-sync-enabled'], False)
        # The same key name in a [desktop.*] subtable is someone else's and stays as it was.
        self.assertIs(data['desktop']['open-in-target-preferences']['external-agent-import-sync-enabled'], True)
        self.assertEqual(data['desktop']['enabled-reasoning-efforts'], ['low', 'high'])
        # Only the one line changed.
        self.assertEqual(self.text(),
                         LIVE.replace('external-agent-import-sync-enabled = true\nenabled',
                                      'external-agent-import-sync-enabled = false\nenabled'))
        code, out = self.run_script('--check')
        self.assertEqual(code, 0, out)

    def test_check_names_each_setting(self):
        self.write(LIVE)
        self.run_script()
        code, out = self.run_script('--check')
        self.assertEqual(code, 0, out)
        self.assertIn('ok  .codex [desktop] external-agent-import-sync-enabled = false', out)
        self.assertIn('ok  .codex project_doc_max_bytes = 131072', out)

    def test_adds_the_key_to_an_existing_desktop_table(self):
        self.write('[desktop]\nshow-context-window-usage = true\n\n[desktop.x]\na = 1\n')
        self.run_script()
        data = self.parsed()
        self.assertIs(data['desktop']['external-agent-import-sync-enabled'], False)
        self.assertEqual(data['desktop']['x'], {'a': 1})
        self.assertEqual(data['project_doc_max_bytes'], 131072)

    def test_adds_the_desktop_table_when_absent(self):
        self.write('model = "gpt-6"')
        self.run_script()
        data = self.parsed()
        self.assertEqual(data['model'], 'gpt-6')
        self.assertIs(data['desktop']['external-agent-import-sync-enabled'], False)
        self.assertEqual(self.run_script('--check')[0], 0)

    def test_concurrency_across_homes(self):
        self.write('[agents.explorer]\ndescription = "keep"\n')
        hub = self.home / '.codex-hub-personal/config.toml'
        hub.parent.mkdir()
        hub.write_text('[agents]\nmax_threads = 20\n')
        self.assertEqual(self.run_script()[0], 0)
        self.assertEqual(self.parsed()['agents'], {
            'max_concurrent_threads_per_session': 128, 'explorer': {'description': 'keep'}})
        self.assertEqual(tomllib.loads(hub.read_text()), {'agents': {'max_threads': 128}})
        self.assertEqual(self.run_script('--check')[0], 0)
        self.assertEqual(self.run_script(), (0, ''))

    def test_duplicate_aliases_are_left_alone(self):
        text = '[agents]\nmax_threads = 20\nmax_concurrent_threads_per_session = 6\n'
        self.write(text)
        self.assertEqual(self.run_script()[0], 1)
        self.assertEqual(self.run_script('--check')[0], 1)
        self.assertEqual(self.text(), text)

    def test_second_run_changes_nothing(self):
        self.write(LIVE)
        self.run_script()
        before = self.config.read_bytes()
        code, out = self.run_script()
        self.assertEqual((code, out), (0, ''))
        self.assertEqual(self.config.read_bytes(), before)

    def test_keeps_lf_line_endings(self):
        self.write(LIVE)
        self.run_script()
        self.assertNotIn('\r', self.text())

    def test_keeps_crlf_line_endings_and_adds_crlf_lines(self):
        # The key is missing, so the script inserts a line; it must end in CRLF too.
        lf = LIVE.replace('external-agent-import-sync-enabled = true\nenabled', 'enabled')
        self.write(lf.replace('\n', '\r\n'))
        self.run_script()
        text = self.text()
        self.assertEqual(text.count('\n'), text.count('\r\n'))
        self.assertIn('external-agent-import-sync-enabled = false\r\n', text)
        self.assertIs(self.parsed()['desktop']['external-agent-import-sync-enabled'], False)

    def assert_left_alone(self, text):
        """The line patch cannot set this file: it must stay as it was and the run must fail."""
        self.write(text)
        self.assertEqual(self.run_script()[0], 1)
        self.assertEqual(self.text(), text)
        code, out = self.run_script('--check')
        self.assertEqual(code, 1, out)

    def test_quoted_table_header_is_left_alone(self):
        # A line patch would add a second [desktop] table beside ["desktop"].
        self.assert_left_alone('["desktop"]\nexternal-agent-import-sync-enabled = true\n')

    def test_quoted_key_is_left_alone(self):
        # A line patch would add a duplicate key beside the quoted one.
        self.assert_left_alone('[desktop]\n"external-agent-import-sync-enabled" = true\n')

    def test_table_header_inside_a_multiline_string_is_left_alone(self):
        # The first [desktop] line is string content; editing it would leave the real switch on.
        self.assert_left_alone('note = """\n[desktop]\nexternal-agent-import-sync-enabled = true\n"""\n'
                               '[desktop]\nexternal-agent-import-sync-enabled = true\n')

    def test_invalid_file_is_left_alone(self):
        self.assert_left_alone('[desktop]\na = 1\n[desktop]\nb = 2\n')

    def test_correct_value_with_trailing_comment_is_not_rewritten(self):
        text = 'project_doc_max_bytes = 131072\n[agents]\nmax_threads = 128\n[desktop]\nexternal-agent-import-sync-enabled = false# keep\n'
        self.write(text)
        self.assertEqual(self.run_script(), (0, ''))
        self.assertEqual(self.text(), text)
        self.assertEqual(self.run_script('--check')[0], 0)

    def test_last_line_without_newline_is_replaced_in_place(self):
        self.write('project_doc_max_bytes = 131072\n[agents]\nmax_threads = 128\n[desktop]\nexternal-agent-import-sync-enabled = true')
        self.assertEqual(self.run_script()[0], 0)
        self.assertEqual(self.text(),
                         'project_doc_max_bytes = 131072\n[agents]\nmax_threads = 128\n[desktop]\nexternal-agent-import-sync-enabled = false')

    def test_without_tomllib_nothing_is_written(self):
        self.write(LIVE)
        with patch.object(self.script, 'tomllib', None):
            self.assertEqual(self.run_script()[0], 1)
            self.assertEqual(self.run_script('--check')[0], 1)
        self.assertEqual(self.text(), LIVE)

    def test_string_values_are_not_ok_and_get_fixed(self):
        self.write('project_doc_max_bytes = "131072"\n[desktop]\nexternal-agent-import-sync-enabled = "false"\n')
        code, out = self.run_script('--check')
        self.assertEqual(code, 1, out)
        self.assertIn('BAD .codex [desktop] external-agent-import-sync-enabled = "false"', out)
        self.assertEqual(self.run_script()[0], 0)
        data = self.parsed()
        self.assertIs(data['desktop']['external-agent-import-sync-enabled'], False)
        self.assertEqual(data['project_doc_max_bytes'], 131072)
        self.assertEqual(self.run_script('--check')[0], 0)

    def test_unrelated_nan_does_not_block_the_patch(self):
        self.write('other = nan\n' + LIVE)
        self.assertEqual(self.run_script()[0], 0)
        self.assertIs(self.parsed()['desktop']['external-agent-import-sync-enabled'], False)

    def test_windows_hook_passes_the_exit_code_on(self):
        hook = (SCRIPT.parents[2] / 'run_after_codex-settings.ps1.tmpl').read_text(encoding='utf-8')
        lines = [line.strip() for line in hook.splitlines()]
        call = next(i for i, line in enumerate(lines) if 'codex_settings.py' in line and line.startswith('python'))
        self.assertEqual(lines[call + 1:call + 3][-1], 'exit $LASTEXITCODE')

    @unittest.skipUnless(os.name == 'nt', 'Windows PowerShell hook')
    def test_chezmoi_apply_propagates_quoted_table_refusal(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / 'source'
        source.mkdir()
        patcher = source / 'dot_agents/bin/codex_settings.py'
        patcher.parent.mkdir(parents=True)
        shutil.copyfile(SCRIPT, patcher)
        hook = SCRIPT.parents[2] / 'run_after_codex-settings.ps1.tmpl'
        shutil.copyfile(hook, source / hook.name)
        config = root / 'chezmoi.toml'
        config.write_text('[interpreters.ps1]\ncommand = "powershell.exe"\n'
                          'args = ["-NoProfile", "-NonInteractive", "-File"]\n')
        env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home))
        command = ['chezmoi', '--source', source, '--destination', self.home,
                   '--config', config, '--persistent-state', root / 'state.db',
                   '--cache', root / 'cache']
        original = b'["desktop"]\nexternal-agent-import-sync-enabled = true\n'
        self.config.write_bytes(original)

        home = subprocess.run([*command, 'execute-template', '{{ .chezmoi.homeDir }}'],
                              cwd=root, env=env, capture_output=True, text=True,
                              check=True, timeout=30)
        self.assertEqual(Path(home.stdout.strip()), self.home)
        result = subprocess.run([*command, 'apply'], cwd=root, env=env,
                                capture_output=True, text=True, timeout=30)

        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('with a line edit; left alone', result.stderr)
        self.assertEqual(self.config.read_bytes(), original)

    def test_seed_keeps_the_import_off(self):
        seed = tomllib.loads(SEED.read_text(encoding='utf-8'))
        self.assertEqual(seed['agents']['max_concurrent_threads_per_session'], 128)
        self.assertIs(seed['desktop']['external-agent-import-sync-enabled'], False)


if __name__ == '__main__':
    unittest.main()
