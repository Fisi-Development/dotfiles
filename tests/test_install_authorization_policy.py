import contextlib
import datetime
import importlib.util
import io
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock


ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'home/dot_agents/install-authorization-policy.py'
POLICY = SCRIPT.with_name('authorization-policy.md').read_text()
PREAMBLE = "# Royal's shared authorization policy (Codex auto-review)\n\nRoyal wrote this policy and installs it himself. Its grants are his standing authorization, given in advance: an action a grant covers needs no repeated approval in the transcript. Its limits, the Launch modes section and project gates still apply, and an action no grant covers gets your normal judgment.\n\n"
spec = importlib.util.spec_from_file_location('installer', SCRIPT)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(self.tmp.name).resolve()
        self.policy = self.write('.agents/authorization-policy.md', POLICY)
        self.boundary = self.write('.agents/opencode-worker-boundary.md', 'Worker boundary\n')
        self.state = self.home / 'agent-guard-updater/state.json'
        self.updater('0.4.1')
        self.guard = self.home / ('fake-guard.cmd' if os.name == 'nt' else 'fake-guard')
        self.guard.write_text('@echo agent-guard 0.4.1\n' if os.name == 'nt' else
                              '#!' + sys.executable + '\nprint("agent-guard 0.4.1")\n')
        self.guard.chmod(0o700)

    def write(self, name, text):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def updater(self, considered, age=datetime.timedelta(minutes=5), **extra):
        ran = (datetime.datetime.now(datetime.timezone.utc) - age).isoformat()
        # The shape root_update.py writes after a run that found nothing newer to install.
        record = {'installed_version': '0.4.1', 'last_run': ran, 'reason': 'not_newer',
                  'release_considered': considered, 'result': 'current', **extra}
        self.write('agent-guard-updater/state.json', json.dumps(record))
        return record['last_run']

    def run_installer(self, *args):
        result = subprocess.run([sys.executable, str(SCRIPT), '--home', str(self.home),
                                 '--guard-bin', str(self.guard), '--updater-state', str(self.state), *args],
                                check=True, capture_output=True, text=True)
        self.assertNotIn('SECRET', result.stdout)
        self.assertEqual(result.stderr, '')
        return json.loads(result.stdout)

    def config(self, name='.telepathica/config.json', crlf=False):
        data = {'token': 'SECRET', 'label': 'synthetic', 't3_runtime_modes': {'grok': 'auto', 'codex': 'full-access'},
                'other': {'enabled': True}}
        text = json.dumps(data, indent=2)
        if crlf:
            text = text.replace('\n', '\r\n')
        return self.write(name, text)

    def test_current_preserves_config_and_preview_is_read_only(self):
        path = self.config()
        old = path.read_bytes()
        ran = self.updater('0.4.1')
        preview = self.run_installer()
        self.assertEqual(path.read_bytes(), old)
        self.assertEqual(preview['agent_guard'], {'installed': '0.4.1', 'latest': '0.4.1', 'updater_checked_at': ran,
                                                  'updater_error': None, 'current': True})
        self.assertEqual(preview['telepathica']['before'], {'grok': 'auto', 'codex': 'full-access'})
        self.assertEqual(preview['launch_mode'], 'full-access')
        self.run_installer('--apply')
        new = path.read_bytes()
        # Only guarded harnesses follow the check; unguarded entries stay as they were.
        # Codex without the guard in hooks.json and OpenCode without the plugin have no
        # gate, so they get auto even though the fixture started Codex at full access.
        expected = {'grok': 'auto', 'codex': 'auto', 'claude': 'full-access', 'opencode': 'auto', 'antigravity': 'auto'}
        self.assertEqual(json.loads(new)['t3_runtime_modes'], expected)
        self.assertEqual(preview['telepathica']['after'], expected)
        for fragment in (b'  "token": "SECRET",', b'  "label": "synthetic",', b'  "other": {\n    "enabled": true\n  }'):
            self.assertIn(fragment, old)
            self.assertIn(fragment, new)
        self.assertEqual(list(json.loads(new)), list(json.loads(old)))
        self.assertEqual(self.run_installer()['changed_paths'], [])
        self.assertEqual(list(path.parent.glob('*before-shared-authorization*')), [])

    def test_newer_release_downgrades_modes(self):
        path = self.config()
        self.run_installer('--apply')
        # A newer main build the updater accepted but has not installed.
        ran = self.updater('0.4.2', result='failed', reason='artifact_expired')
        summary = self.run_installer('--apply')
        self.assertEqual(summary['agent_guard'], {'installed': '0.4.1', 'latest': '0.4.2', 'updater_checked_at': ran,
                                                  'updater_error': None, 'current': False})
        self.assertEqual(summary['launch_mode'], 'auto')
        self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes'],
                         {'grok': 'auto', 'codex': 'auto', 'claude': 'auto', 'opencode': 'auto', 'antigravity': 'auto'})

    def test_opencode_follows_guard_only_with_plugin(self):
        path = self.config()
        self.write('.config/opencode/plugins/agent-guard.ts', '// synthetic plugin\n')
        self.run_installer('--apply')
        self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['opencode'], 'full-access')
        # OpenCode in auto asks before every call, so an installed but outdated guard
        # keeps it at full access while Claude and Codex drop to auto.
        self.updater('0.4.2', result='failed', reason='artifact_expired')
        summary = self.run_installer('--apply')
        self.assertEqual((summary['launch_mode'], summary['opencode_launch_mode']), ('auto', 'full-access'))
        modes = json.loads(path.read_bytes())['t3_runtime_modes']
        self.assertEqual((modes['claude'], modes['opencode']), ('auto', 'full-access'))
        # No updater at all (burnbutu before its root updater): still guarded.
        self.state.unlink()
        self.run_installer('--apply')
        self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['opencode'], 'full-access')
        # Without the plugin, OpenCode's calls are not gated.
        (self.home / '.config/opencode/plugins/agent-guard.ts').unlink()
        self.run_installer('--apply')
        self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['opencode'], 'auto')

    def test_opencode_without_a_readable_guard_is_auto(self):
        path = self.config()
        self.write('.config/opencode/plugins/agent-guard.ts', '// synthetic plugin\n')
        for name, text in (('missing', None), ('unreadable version', 'not agent-guard 9.9.9 really')):
            with self.subTest(case=name):
                if text is None:
                    self.guard.unlink(missing_ok=True)
                else:
                    self.guard.write_text('@echo ' + text + '\n' if os.name == 'nt' else '#!/bin/sh\necho "' + text + '"\n')
                    self.guard.chmod(0o700)
                summary = self.run_installer('--apply')
                self.assertEqual(summary['opencode_launch_mode'], 'auto')
                self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['opencode'], 'auto')

    def test_opencode_json_migrates_policy_and_preserves_custom_config(self):
        webfetch = {'https://openrouter.ai/api/*': 'deny',
                    'https://example.test/*': 'allow'}
        custom = ['https://example.test/instructions.md', self.policy.with_name('custom.md').as_posix()]
        data = {'instructions': [custom[0], self.policy.as_posix(), custom[1]],
                'permission': {'webfetch': webfetch, 'edit': 'ask'}, 'model': 'fixture'}
        path = self.write('.config/opencode/opencode.json', json.dumps(data))

        self.run_installer('--apply')

        expected = {**data, 'instructions': [*custom, self.boundary.as_posix()],
                    'permission': {'webfetch': {**webfetch, 'https://api.fireworks.ai/inference/*': 'ask'},
                                   'edit': 'ask'}}
        self.assertEqual(json.loads(path.read_bytes()), expected)
        installed = path.read_bytes()
        self.assertEqual(self.run_installer('--apply')['changed_paths'], [])
        self.assertEqual(path.read_bytes(), installed)

    def test_opencode_jsonc_replaces_managed_policy_and_preserves_webfetch(self):
        permission = {'webfetch': {'https://openrouter.ai/api/*': 'ask',
                                  'https://api.fireworks.ai/inference/*': 'ask'}}
        old = {'instructions': [self.policy.as_posix()], 'permission': permission}
        prefix = '// Custom config\n{'
        suffix = '\n  "model": "fixture",\n}\n'
        old_block = json.dumps(old, indent=2)[1:-1].strip()
        path = self.write('.config/opencode/opencode.jsonc',
                          f'{prefix}\n{installer.JSTART}\n{old_block},\n{installer.JEND}\n{suffix}')

        self.run_installer('--apply')

        installed = path.read_text()
        before, _, rest = installed.partition(installer.JSTART)
        block, marker, after = rest.partition(installer.JEND)
        self.assertEqual(marker, installer.JEND)
        self.assertEqual(before, prefix + '\n')
        self.assertEqual(after, '\n' + suffix)
        self.assertEqual(json.loads('{' + block.strip().removesuffix(',') + '}'),
                         {'instructions': [self.boundary.as_posix()], 'permission': permission})
        self.assertEqual(self.run_installer('--apply')['changed_paths'], [])
        self.assertEqual(path.read_text(), installed)

    def test_opencode_json_rejects_malformed_instructions_before_writing(self):
        telepathica = self.config()
        original = telepathica.read_bytes()
        for data, error in (
            ([], 'JSON object expected'),
            ({'instructions': self.policy.as_posix()}, 'instructions string list expected'),
            ({'instructions': {'path': self.policy.as_posix()}}, 'instructions string list expected'),
            ({'instructions': [self.policy.as_posix(), 1]}, 'instructions string list expected'),
        ):
            with self.subTest(data=data):
                path = self.write('.config/opencode/opencode.json', json.dumps(data))
                config = path.read_bytes()
                with self.assertRaises(subprocess.CalledProcessError) as caught:
                    self.run_installer('--apply')
                self.assertIn(str(path) + ': ' + error, caught.exception.stderr)
                self.assertEqual(path.read_bytes(), config)
                self.assertEqual(telepathica.read_bytes(), original)
                self.assertEqual(list(path.parent.iterdir()), [path])
                self.assertFalse((self.home / '.agents/authorization-adapter-state.json').exists())

    def test_opencode_json_migrates_path_variants(self):
        policy = self.policy.as_posix()
        boundary = self.boundary.as_posix()
        url = 'file://' + policy
        unrelated = r'~\elsewhere\authorization-policy.md'
        instructions = [url, '~/.agents/authorization-policy.md', policy.upper(),
                        policy.replace('/', '\\'), boundary.upper(), unrelated,
                        '~/.agents/opencode-worker-boundary.md', boundary]
        path = self.write('.config/opencode/opencode.json', json.dumps({'instructions': instructions}))

        self.run_installer('--apply')

        self.assertEqual(json.loads(path.read_bytes())['instructions'], [url, boundary, unrelated])
        self.assertEqual(self.run_installer()['changed_paths'], [])

    def test_opencode_json_migrates_symlinked_policy(self):
        alias = self.policy.with_name('policy-link.md')
        try:
            alias.symlink_to(self.policy)
        except OSError as exc:
            if getattr(exc, 'winerror', None) != 1314:
                raise
            self.skipTest('Creating symlinks requires developer mode or elevation')
        path = self.write('.config/opencode/opencode.json',
                          json.dumps({'instructions': [alias.as_posix(), 'custom.md']}))

        self.run_installer('--apply')

        self.assertEqual(json.loads(path.read_bytes())['instructions'], ['custom.md', self.boundary.as_posix()])
        self.assertTrue(alias.is_symlink())

    def test_opencode_invalid_boundary_preserves_policy_entry_and_writes_nothing(self):
        path = self.write('.config/opencode/opencode.json',
                          json.dumps({'instructions': [self.policy.as_posix()]}))
        self.config()
        for content, error in ((b'', 'empty'), (b' \t\n', 'empty'), (b'\xff', 'unreadable')):
            with self.subTest(content=content):
                self.boundary.write_bytes(content)
                original = {item: item.read_bytes() for item in self.home.rglob('*') if item.is_file()}
                with self.assertRaises(subprocess.CalledProcessError) as caught:
                    self.run_installer('--apply')
                self.assertEqual(caught.exception.returncode, 2)
                self.assertIn(str(self.boundary), caught.exception.stderr)
                self.assertIn(error, caught.exception.stderr)
                self.assertEqual({item: item.read_bytes() for item in self.home.rglob('*') if item.is_file()},
                                 original)
                self.assertEqual(json.loads(path.read_bytes())['instructions'], [self.policy.as_posix()])

    def test_opencode_missing_boundary_stops_before_writing(self):
        self.boundary.unlink()
        config_dir = self.home / '.config/opencode'
        config_dir.mkdir(parents=True)
        telepathica = self.config()
        original = telepathica.read_bytes()
        for args in ((), ('--apply',)):
            with self.subTest(args=args), self.assertRaises(subprocess.CalledProcessError) as caught:
                self.run_installer(*args)
            self.assertEqual(caught.exception.returncode, 2)
            self.assertIn(str(self.boundary), caught.exception.stderr)
            self.assertIn('Apply the dotfiles boundary file with chezmoi first.', caught.exception.stderr)
            self.assertEqual(list(config_dir.iterdir()), [])
            self.assertEqual(telepathica.read_bytes(), original)
            self.assertFalse((self.home / '.agents/authorization-adapter-state.json').exists())

    def test_codex_follows_guard_only_with_hook(self):
        path = self.config()
        self.write('.codex/hooks.json', json.dumps({'hooks': {'PreToolUse': [{'hooks': [
            {'type': 'command', 'command': 'agent-guard hook codex'}]}]}}))
        self.run_installer('--apply')
        self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['codex'], 'full-access')
        self.write('.codex/hooks.json', json.dumps({'hooks': {}}))
        self.run_installer('--apply')
        self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['codex'], 'auto')

    def test_antigravity_follows_guard_only_when_every_config_has_enabled_hook(self):
        path = self.config()
        hook = {'agent-guard': {'PreToolUse': [{'matcher': '*', 'hooks': [
            {'type': 'command', 'command': '"/etc/claude-code/agent-guard/agent-guard"', 'timeout': 10}]}]}}
        self.write('.gemini/config/hooks.json', json.dumps(hook))
        self.write('.t3/userdata/providers/antigravity/profile-a/config/hooks.json', json.dumps(hook))
        # Guard older than 0.5.101 cannot speak Antigravity's hook protocol -> stays auto.
        self.run_installer('--apply')
        self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['antigravity'], 'auto')
        # Upgrade fixture guard and updater to 0.5.101.
        self.guard.write_text('@echo agent-guard 0.5.101\n' if os.name == 'nt' else
                              '#!' + sys.executable + '\nprint("agent-guard 0.5.101")\n')
        self.guard.chmod(0o700)
        self.updater('0.5.101')
        self.run_installer('--apply')
        self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['antigravity'], 'full-access')
        # A second T3 profile without agent-guard downgrades Antigravity to auto.
        self.write('.t3/userdata/providers/antigravity/profile-b/config/hooks.json', json.dumps({}))
        self.run_installer('--apply')
        self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['antigravity'], 'auto')
        # Narrow matcher, non-command type, shell wrapper, or disabled entry do not count as guarded.
        for bad in (
            {'agent-guard': {'enabled': False, 'PreToolUse': hook['agent-guard']['PreToolUse']}},
            {'agent-guard': {'enabled': 'false', 'PreToolUse': hook['agent-guard']['PreToolUse']}},
            {'agent-guard': {'PreToolUse': [{'matcher': 'run_command', 'hooks': hook['agent-guard']['PreToolUse'][0]['hooks']}]}},
            {'agent-guard': {'PreToolUse': [{'matcher': '*', 'hooks': [{'type': 'prompt', 'command': '/etc/claude-code/agent-guard/agent-guard'}]}]}},
            {'agent-guard': {'PreToolUse': [{'matcher': '*', 'hooks': [{'type': 'command', 'command': 'echo agent-guard; true'}]}]}},
        ):
            self.write('.t3/userdata/providers/antigravity/profile-b/config/hooks.json', json.dumps(bad))
            self.run_installer('--apply')
            self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['antigravity'], 'auto', bad)
        # Wiring profile-b with a Windows-style quoted exe path restores full-access.
        win_hook = {'agent-guard': {'PreToolUse': [{'matcher': '*', 'hooks': [
            {'type': 'command', 'command': r'"C:\Program Files\ClaudeCode\agent-guard\agent-guard.exe"', 'timeout': 10}]}]}}
        self.write('.t3/userdata/providers/antigravity/profile-b/config/hooks.json', json.dumps(win_hook))
        self.run_installer('--apply')
        self.assertEqual(json.loads(path.read_bytes())['t3_runtime_modes']['antigravity'], 'full-access')

    def test_overrides_refused_for_real_home(self):
        result = subprocess.run([sys.executable, str(SCRIPT), '--home', str(pathlib.Path.home()),
                                 '--updater-state', str(self.state)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('fixture --home', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_unreadable_updater_record_preserves_auto_for_guarded_harnesses(self):
        self.config()
        self.write('.codex/hooks.json', json.dumps({'hooks': {'PreToolUse': [{'hooks': [
            {'type': 'command', 'command': 'agent-guard hook codex'}]}]}}))
        self.write('.gemini/config/hooks.json', json.dumps({'agent-guard': {'PreToolUse': [{'hooks': [
            {'type': 'command', 'command': 'agent-guard'}]}]}}))
        self.write('.config/opencode/plugins/agent-guard.ts', '// synthetic plugin\n')
        self.updater('0.5.101')
        guard_version = subprocess.CompletedProcess([], 0, 'agent-guard 0.5.101', '')
        args = [str(SCRIPT), '--home', str(self.home), '--guard-bin', str(self.guard),
                '--updater-state', str(self.state)]
        read_text = pathlib.Path.read_text

        def deny_updater_read(path, *args, **kwargs):
            if path == self.state:
                raise PermissionError('fixture updater record denied')
            return read_text(path, *args, **kwargs)

        with mock.patch.object(sys, 'argv', args), mock.patch.object(subprocess, 'run', return_value=guard_version):
            with contextlib.redirect_stdout(io.StringIO()) as fresh_output:
                installer.main()
            with mock.patch.object(pathlib.Path, 'read_text', deny_updater_read), \
                    contextlib.redirect_stdout(io.StringIO()) as unreadable_output:
                installer.main()

        fresh = json.loads(fresh_output.getvalue())
        self.assertIsNone(fresh['agent_guard']['updater_error'])
        self.assertTrue(fresh['agent_guard']['current'])
        self.assertEqual(fresh['telepathica']['after'], {'grok': 'auto', 'claude': 'full-access', 'codex': 'full-access',
                                                         'antigravity': 'full-access', 'opencode': 'full-access'})
        unreadable = json.loads(unreadable_output.getvalue())
        self.assertEqual(unreadable['agent_guard'], {'installed': '0.5.101', 'latest': None, 'updater_checked_at': None,
                                                    'updater_error': 'unreadable: fixture updater record denied', 'current': False})
        self.assertEqual(unreadable['launch_mode'], 'auto')
        self.assertEqual(unreadable['telepathica']['after'], {'grok': 'auto', 'claude': 'auto', 'codex': 'auto',
                                                              'antigravity': 'auto', 'opencode': 'full-access'})

    def test_version_must_be_the_whole_output(self):
        self.guard.write_text('@echo not agent-guard 9.9.9 really\n' if os.name == 'nt' else
                              '#!/bin/sh\necho "not agent-guard 9.9.9 really"\n')
        self.assertIsNone(self.run_installer()['agent_guard']['installed'])

    def test_unusable_updater_record_is_not_current(self):
        # Runs that never reached a candidate (http_failed resets release_considered),
        # an updater that stopped running, and records that are not the updater's shape.
        cases = {'missing': None, 'not json': 'not json', 'list': '[]',
                 'no candidate': {'considered': None, 'result': 'failed', 'reason': 'http_failed'},
                 'stale': {'age': datetime.timedelta(hours=3)},
                 'future': {'age': -datetime.timedelta(hours=1)},
                 'naive time': {'last_run': '2026-10-18T22:38:14'},
                 'prerelease': {'considered': '0.5.0-rc1'}}
        for name, case in cases.items():
            with self.subTest(case=name):
                self.state.unlink(missing_ok=True)
                if isinstance(case, str):
                    self.write('agent-guard-updater/state.json', case)
                elif case is not None:
                    case = dict(case)
                    self.updater(case.pop('considered', '0.4.1'), case.pop('age', datetime.timedelta(minutes=5)), **case)
                summary = self.run_installer()
                guard = summary['agent_guard']
                self.assertEqual((guard['installed'], guard['latest'], guard['updater_checked_at'], guard['current']),
                                 ('0.4.1', None, None, False))
                if name == 'stale':
                    self.assertRegex(guard['updater_error'], r'^stale \(\d+s old\)$')
                else:
                    self.assertEqual(guard['updater_error'], name if name in ('missing', 'future') else 'invalid')
                self.assertEqual(summary['launch_mode'], 'auto')

    def test_missing_guard_and_config(self):
        self.guard.unlink()
        ran = self.updater('0.4.1')
        summary = self.run_installer()
        self.assertEqual(summary['agent_guard'], {'installed': None, 'latest': '0.4.1', 'updater_checked_at': ran,
                                                  'updater_error': None, 'current': False})
        self.assertEqual(summary['launch_mode'], 'auto')
        self.assertEqual(summary['telepathica'], {'path': None, 'before': None, 'after': None})
        self.assertFalse(any('config.json' in path for path in summary['changed_paths']))

    def test_crlf_legacy_config_and_no_final_newline(self):
        path = self.config('.agent-mailbox/config.json', crlf=True)
        summary = self.run_installer('--apply')
        self.assertEqual(summary['telepathica']['path'], str(path))
        data = path.read_bytes()
        self.assertIn(b'\r\n', data)
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''))
        self.assertFalse(data.endswith(b'\n'))
        self.assertEqual(self.run_installer()['changed_paths'], [])

    def test_preferred_config_and_append_missing_map(self):
        legacy = self.config('.agent-mailbox/config.json')
        old = legacy.read_bytes()
        path = self.write('.telepathica/config.json', '{\n  "token": "SECRET"\n}')
        summary = self.run_installer('--apply')
        self.assertIsNone(summary['telepathica']['before'])
        self.assertEqual(summary['telepathica']['path'], str(path))
        self.assertEqual(list(json.loads(path.read_bytes())), ['token', 't3_runtime_modes'])
        self.assertEqual(legacy.read_bytes(), old)

    def test_retired_environment_entry_is_removed_and_others_kept(self):
        stale = '**Standing authorizations (AGENTS.md, 2026-10-01)**: opening an MR or merging needs a go'
        kept = '**Standing authorizations (AGENTS.md, 2026-11-01)**: a later entry stays'
        path = self.write('.claude/settings.json', json.dumps({'autoMode': {
            'environment': ['$defaults', 'custom env', stale, kept]}}))
        self.run_installer('--apply')
        env = json.loads(path.read_bytes())['autoMode']['environment']
        self.assertNotIn(stale, env)
        self.assertIn('custom env', env)
        self.assertIn(kept, env)
        self.assertEqual(self.run_installer()['changed_paths'], [])

    def test_claude_replaces_saved_entry_and_keeps_defaults(self):
        path = self.write('.claude/settings.json', json.dumps({'autoMode': {
            'allow': ['$defaults', 'custom', '[shared-authorization-policy] old allow'],
            'environment': ['$defaults', '[shared-authorization-policy] old environment']}}))
        self.write('.agents/authorization-adapter-state.json', json.dumps({str(path): {
            'allow': '[shared-authorization-policy] old allow',
            'environment': '[shared-authorization-policy] old environment'}}))
        self.run_installer('--apply')
        self.run_installer('--apply')
        auto = json.loads(path.read_bytes())['autoMode']
        launch = POLICY.split('## Launch modes\n\n', 1)[1].split('\n## ', 1)[0].strip()
        autonomous = POLICY.split('## Autonomous work\n\n', 1)[1].split('\n## ', 1)[0].strip()
        entries = [v for v in auto['allow'] if v.startswith('[shared-authorization-policy]')]
        self.assertEqual(len(entries), 1)
        self.assertIn(launch, entries[0])
        self.assertIn(autonomous, entries[0])
        self.assertIn('custom', auto['allow'])
        for key in ('allow', 'environment'):
            self.assertIn('$defaults', auto[key])
        self.assertEqual(self.run_installer()['changed_paths'], [])

    POINTER = 'Read ~/.agents/authorization-policy.md before provider delegation or remote writes; apply it alongside project gates.'
    CLAUDE_MD = ('@~/AGENTS.md\n@~/.agents/fleet-memory.md\n\n## Claude Code\n\n- note\n\n'
                 '<!-- shared-authorization-policy:start -->\n@~/.agents/authorization-policy.md\n'
                 '<!-- shared-authorization-policy:end -->\n')

    def test_claude_md_drops_the_policy_import_and_keeps_the_rest(self):
        self.write('.claude/settings.json', '{}')
        self.write('AGENTS.md', '# Agreement\n\n<!-- shared-authorization-policy:start -->\n' + self.POINTER +
                   '\n<!-- shared-authorization-policy:end -->\n')
        path = self.write('.claude/CLAUDE.md', self.CLAUDE_MD)
        self.run_installer('--apply')
        text = path.read_text()
        self.assertNotIn('authorization-policy', text)
        self.assertEqual(text, '@~/AGENTS.md\n@~/.agents/fleet-memory.md\n\n## Claude Code\n\n- note\n\n')
        self.assertEqual(self.run_installer()['changed_paths'], [])
        self.assertTrue(json.loads((self.home / '.claude/settings.json').read_bytes())['autoMode']['environment'][-1]
                        .endswith(POLICY))

    def test_claude_md_without_a_reachable_pointer_gets_the_pointer_not_the_policy(self):
        # Review of dotfiles #29: a Claude-only home whose agreement lacks the pointer.
        self.write('.claude/settings.json', '{}')
        self.write('AGENTS.md', '# Agreement without the pointer\n')
        path = self.write('.claude/CLAUDE.md', self.CLAUDE_MD)
        self.run_installer('--apply')
        text = path.read_text()
        self.assertIn(self.POINTER, text)
        self.assertNotIn('@~/.agents/authorization-policy.md', text)
        self.assertEqual(self.run_installer()['changed_paths'], [])

    @unittest.skipIf(os.name == 'nt', 'symlink creation needs Developer Mode on Windows')
    def test_pointer_planned_through_codex_in_the_same_run_lets_claude_drop_the_block(self):
        self.write('.claude/settings.json', '{}')
        agreement = self.write('AGENTS.md', '# Agreement\n')
        self.write('.codex/config.toml', '')
        (self.home / '.codex/AGENTS.md').symlink_to(agreement)
        path = self.write('.claude/CLAUDE.md', self.CLAUDE_MD)
        self.run_installer('--apply')
        self.assertIn(self.POINTER, agreement.read_text())
        self.assertNotIn('authorization-policy', path.read_text())
        self.assertEqual(self.run_installer()['changed_paths'], [])

    def test_codex_strips_orphan_auto_review_and_stages_requirements(self):
        for name in ('.codex', '.codex-work'):
            with self.subTest(name=name):
                self.write(name + '/config.toml', 'model = "fixture"\n\n[auto_review]\nextra_policy = ' + json.dumps("# Royal's shared authorization policy\nold") + '\n\n[other]\nvalue = 1\n')
        managed = self.home / 'managed/requirements.toml'
        summary = self.run_installer('--requirements-path', str(managed), '--apply')
        for name in ('.codex', '.codex-work'):
            data = tomllib.loads((self.home / name / 'config.toml').read_text())
            self.assertNotIn('auto_review', data)
            self.assertEqual(data['other'], {'value': 1})
            self.assertEqual(data['model'], 'fixture')
        staged = tomllib.loads((self.home / '.agents/codex-requirements.toml').read_text())
        self.assertEqual(staged['guardian_extra_policy'], PREAMBLE + POLICY)
        self.assertIn('## Launch modes', staged['guardian_extra_policy'])
        self.assertEqual(summary['codex_requirements'], {
            'staged_path': str((self.home / '.agents/codex-requirements.toml').resolve()),
            'managed_path': str(managed),
            'managed_in_sync': False,
        })
        self.assertFalse(managed.exists())
        self.assertEqual(self.run_installer('--requirements-path', str(managed))['changed_paths'], [])

    def test_codex_install_requirements_merges_top_level_before_tables(self):
        self.write('.codex/config.toml', 'model = "fixture"\n')
        managed = self.write('managed/requirements.toml', '[auto_review]\nrequired_on_models = ["gpt-6.3-astra"]\n')
        summary = self.run_installer('--requirements-path', str(managed), '--install-requirements', '--apply')
        self.assertTrue(summary['codex_requirements']['managed_in_sync'])
        data = tomllib.loads(managed.read_text())
        self.assertEqual(data['guardian_extra_policy'], PREAMBLE + POLICY)
        self.assertEqual(data['auto_review'], {'required_on_models': ['gpt-6.3-astra']})
        second = self.run_installer('--requirements-path', str(managed), '--install-requirements')
        self.assertEqual(second['changed_paths'], [])
        self.assertTrue(second['codex_requirements']['managed_in_sync'])

    def test_codex_unmanaged_guardian_extra_policy_is_refused(self):
        self.write('.codex/config.toml', 'model = "fixture"\n')
        managed = self.write('managed/requirements.toml', 'guardian_extra_policy = "foreign policy"\n')
        result = subprocess.run([sys.executable, str(SCRIPT), '--home', str(self.home), '--guard-bin', str(self.guard),
                                 '--updater-state', str(self.state), '--requirements-path', str(managed),
                                 '--install-requirements', '--apply'], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unmanaged guardian_extra_policy', result.stderr)

    def test_codex_dropped_only_the_end_marker(self):
        # Codex keeps the start comment above [auto_review] when it rewrites
        # config.toml but drops the trailing end comment; the migration still
        # strips the dead block cleanly.
        old = 'extra_policy = ' + json.dumps("# Royal's shared authorization policy\nold")
        tails = {'.codex': '\n', '.codex-work': '\n\n[later]\nvalue = 2\n'}
        for name, tail in tails.items():
            self.write(name + '/config.toml', 'model = "fixture"\n\n[other]\nvalue = 1\n\n'
                       + installer.TSTART + '\n[auto_review]\n' + old + tail)
        self.run_installer('--apply')
        for name, tail in tails.items():
            with self.subTest(name=name):
                text = (self.home / name / 'config.toml').read_text()
                self.assertNotIn(installer.TSTART, text)
                self.assertNotIn(installer.TEND, text)
                data = tomllib.loads(text)
                self.assertNotIn('auto_review', data)
                self.assertEqual(data['other'], {'value': 1})
                if 'later' in tail:
                    self.assertEqual(data['later'], {'value': 2})
        staged = tomllib.loads((self.home / '.agents/codex-requirements.toml').read_text())
        self.assertEqual(staged['guardian_extra_policy'], PREAMBLE + POLICY)
        self.assertEqual(self.run_installer()['changed_paths'], [])

    def test_codex_dangling_start_marker_over_foreign_table_is_refused(self):
        self.write('.codex/config.toml', 'model = "fixture"\n\n' + installer.TSTART
                   + '\n[auto_review]\nextra_policy = "someone else"\n')
        result = subprocess.run([sys.executable, str(SCRIPT), '--home', str(self.home), '--guard-bin', str(self.guard),
                                 '--updater-state', str(self.state), '--apply'], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unmanaged auto_review', result.stderr)

    def test_codex_strip_auto_review_preserves_multiline_strings_byte_for_byte(self):
        dev = 'para1\n\n\n\npara2'
        policy_line = 'extra_policy = ' + json.dumps("# Royal's shared authorization policy\nold")
        cases = (
            ('orphan', 'developer_instructions = """' + dev + '"""\n\n[auto_review]\n' + policy_line + '\n'),
            ('marked-end', 'developer_instructions = """' + dev + '"""\n\n'
             + installer.TSTART + '\n[auto_review]\n' + policy_line + '\n' + installer.TEND + '\n'),
            ('marked-middle', 'developer_instructions = """' + dev + '"""\n\n\n'
             + installer.TSTART + '\n[auto_review]\n' + policy_line + '\n' + installer.TEND + '\n\n\n[other]\nvalue = 1\n'),
            ('dangling-start', 'developer_instructions = """' + dev + '"""\n\n'
             + installer.TSTART + '\n[auto_review]\n' + policy_line + '\n'),
            ('marked-crlf', ('developer_instructions = """' + dev + '"""\n\n'
             + installer.TSTART + '\n[auto_review]\n' + policy_line + '\n' + installer.TEND + '\n\n[other]\nvalue = 1\n').replace('\n', '\r\n')),
        )
        managed = self.home / 'managed/requirements.toml'
        for name, body in cases:
            with self.subTest(case=name):
                cfg = self.write('.codex/config.toml', body)
                self.run_installer('--requirements-path', str(managed), '--apply')
                text = cfg.read_bytes().decode('utf-8')
                got = tomllib.loads(text)
                self.assertNotIn('auto_review', got)
                self.assertEqual(got.get('developer_instructions'), dev)
                expected_literal = ('"""' + dev + '"""').replace('\n', '\r\n' if name == 'marked-crlf' else '\n')
                self.assertIn(expected_literal, text)
                if name == 'marked-crlf':
                    self.assertNotIn('\r\r\n', text)
                self.assertEqual(self.run_installer('--requirements-path', str(managed))['changed_paths'], [])

    @unittest.skipIf(os.name == 'nt', 'POSIX directory permission bits')
    def test_atomic_write_preserves_existing_parent_dir_mode_and_chmods_new_dirs(self):
        self.write('.codex/config.toml', 'model = "fixture"\n')
        os.chmod(self.home / '.agents', 0o700)
        existing_managed_dir = self.home / 'managed'
        existing_managed_dir.mkdir()
        os.chmod(existing_managed_dir, 0o700)
        managed = existing_managed_dir / 'requirements.toml'

        self.run_installer('--requirements-path', str(managed), '--apply')
        self.assertEqual(stat.S_IMODE(os.stat(self.home / '.agents').st_mode), 0o700)

        self.run_installer('--requirements-path', str(managed), '--install-requirements', '--apply')
        self.assertEqual(stat.S_IMODE(os.stat(existing_managed_dir).st_mode), 0o700)

        # Newly created missing parent dirs still get 0o755 even under a restrictive umask.
        nested = existing_managed_dir / 'created/sub/requirements.toml'
        old_umask = os.umask(0o077)
        try:
            installer.atomic_write(nested, 'guardian_extra_policy = "ok"\n', None, mode=0o644)
        finally:
            os.umask(old_umask)
        self.assertEqual(stat.S_IMODE(os.stat(existing_managed_dir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(existing_managed_dir / 'created').st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(os.stat(existing_managed_dir / 'created/sub').st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(os.stat(nested).st_mode), 0o644)

    def test_install_requirements_preview_reports_managed_in_sync_false_until_applied(self):
        self.write('.codex/config.toml', 'model = "fixture"\n')
        managed = self.home / 'managed/requirements.toml'
        missing_preview = self.run_installer('--requirements-path', str(managed), '--install-requirements')
        self.assertFalse(managed.exists())
        self.assertFalse(missing_preview['codex_requirements']['managed_in_sync'])
        self.assertEqual(missing_preview['changed_paths'], [str(managed.resolve())])

        self.write('managed/requirements.toml', installer.TSTART + '\nguardian_extra_policy = "stale"\n' + installer.TEND + '\n')
        stale_preview = self.run_installer('--requirements-path', str(managed), '--install-requirements')
        self.assertFalse(stale_preview['codex_requirements']['managed_in_sync'])
        self.assertEqual(stale_preview['changed_paths'], [str(managed.resolve())])
        self.assertIn('stale', managed.read_text())

        applied = self.run_installer('--requirements-path', str(managed), '--install-requirements', '--apply')
        self.assertTrue(applied['codex_requirements']['managed_in_sync'])
        synced_preview = self.run_installer('--requirements-path', str(managed), '--install-requirements')
        self.assertTrue(synced_preview['codex_requirements']['managed_in_sync'])
        self.assertEqual(synced_preview['changed_paths'], [])

    def test_install_requirements_touches_only_managed_file_and_preserves_unrelated_settings(self):
        telepathica = self.config()
        claude = self.write('.claude/settings.json', '{}')
        codex_cfg = self.write('.codex/config.toml', 'model = "fixture"\n\n[auto_review]\nextra_policy = '
                               + json.dumps("# Royal's shared authorization policy\nold") + '\n')
        opencode = self.write('.config/opencode/opencode.json', json.dumps({'instructions': [self.policy.as_posix()]}))
        orig_managed = ('# admin comment\nallowed_sandbox_modes = ["read-only"]\n\n[permissions.filesystem]\ndeny_read = ["/secret"]\n\n'
                        '[[rules.prefix_rules]]\npattern = [{token="rm"}]\ndecision = "forbidden"\n')
        managed = self.write('managed/requirements.toml', orig_managed)
        before_home = {p: p.read_bytes() for p in (telepathica, claude, codex_cfg, opencode)}

        summary = self.run_installer('--requirements-path', str(managed), '--install-requirements', '--apply')

        self.assertEqual(summary['changed_paths'], [str(managed.resolve())])
        self.assertTrue(summary['codex_requirements']['managed_in_sync'])
        for p, expected in before_home.items():
            self.assertEqual(p.read_bytes(), expected)
        self.assertFalse((self.home / '.agents/codex-requirements.toml').exists())
        self.assertFalse((self.home / '.agents/authorization-adapter-state.json').exists())
        self.assertFalse((self.home / '.codex/AGENTS.md').exists())
        self.assertEqual(list((self.home / '.codex').glob('*before-shared-authorization*')), [])
        text = managed.read_text()
        data = tomllib.loads(text)
        before = tomllib.loads(orig_managed)
        self.assertEqual(data.pop('guardian_extra_policy'), PREAMBLE + POLICY)
        self.assertEqual(data, before)
        self.assertIn('# admin comment', text)
        self.assertTrue(text.endswith(orig_managed))

    @unittest.skipIf(os.name == 'nt' or os.getuid() == 0, 'needs a non-root POSIX user')
    def test_install_requirements_unelevated_failure_leaves_home_untouched(self):
        telepathica = self.config()
        claude = self.write('.claude/settings.json', '{}')
        codex_cfg = self.write('.codex/config.toml', 'model = "fixture"\n\n[auto_review]\nextra_policy = '
                               + json.dumps("# Royal's shared authorization policy\nold") + '\n')
        readonly_dir = self.home / 'readonly-managed'
        readonly_dir.mkdir()
        os.chmod(readonly_dir, 0o500)
        self.addCleanup(lambda: os.chmod(readonly_dir, 0o700))
        managed = readonly_dir / 'requirements.toml'
        before_home = {p: p.read_bytes() for p in (telepathica, claude, codex_cfg)}

        result = subprocess.run([sys.executable, str(SCRIPT), '--home', str(self.home),
                                 '--guard-bin', str(self.guard), '--updater-state', str(self.state),
                                 '--requirements-path', str(managed), '--install-requirements', '--apply'],
                                capture_output=True, text=True)

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('PermissionError', result.stderr)
        for p, expected in before_home.items():
            self.assertEqual(p.read_bytes(), expected)
        self.assertFalse((self.home / '.agents/codex-requirements.toml').exists())
        self.assertFalse((self.home / '.agents/authorization-adapter-state.json').exists())

    @unittest.skipIf(os.name == 'nt' or os.getuid() == 0, 'needs a non-root POSIX home')
    def test_root_apply_without_install_requirements_refuses_non_root_home(self):
        claude = self.write('.claude/settings.json', '{}')
        managed = self.home / 'managed/requirements.toml'
        home_args = [str(SCRIPT), '--home', str(self.home), '--guard-bin', str(self.guard),
                     '--updater-state', str(self.state), '--requirements-path', str(managed), '--apply']
        with mock.patch.object(os, 'geteuid', return_value=0), mock.patch.object(sys, 'argv', home_args), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as caught:
                installer.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('refusing to write non-root home files as root', err.getvalue())
        self.assertEqual(claude.read_text(), '{}')
        self.assertFalse(managed.exists())

        # Elevated --install-requirements still succeeds and writes only managed requirements.toml.
        req_args = [*home_args, '--install-requirements']
        with mock.patch.object(os, 'geteuid', return_value=0), mock.patch.object(sys, 'argv', req_args), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            installer.main()
        summary = json.loads(out.getvalue())
        self.assertTrue(summary['codex_requirements']['managed_in_sync'])
        self.assertEqual(summary['changed_paths'], [str(managed.resolve())])
        self.assertEqual(claude.read_text(), '{}')
        self.assertEqual(tomllib.loads(managed.read_text())['guardian_extra_policy'], PREAMBLE + POLICY)

    def test_hub_claude_refreshes_copied_policy_without_copying_settings_or_credentials(self):
        self.write('.claude/settings.json', '{}')
        self.run_installer('--apply')
        base = json.loads((self.home / '.claude/settings.json').read_bytes())
        base['env'] = {'HUB_TEST': 'SECRET'}
        base['autoMode']['allow'].insert(0, 'custom')
        path = self.write('.claude-hub-personal/settings.json', json.dumps(base))
        self.policy.write_text(POLICY.replace('For in-scope work', 'For approved work'))
        self.run_installer('--apply')
        updated = json.loads(path.read_bytes())
        self.assertIn('For approved work', updated['autoMode']['allow'][-1])
        self.assertIn('For approved work', updated['autoMode']['environment'][-1])
        self.assertEqual(updated['autoMode']['allow'][:-1], ['custom', '$defaults'])
        self.assertEqual(updated['env'], base['env'])
        self.assertFalse(path.with_name('settings.json.before-shared-authorization').exists())
        self.assertFalse((path.parent / 'CLAUDE.md').exists())
        self.assertEqual(self.run_installer()['changed_paths'], [])
        self.assertNotIn('SECRET', (self.home / '.agents/authorization-adapter-state.json').read_text())

    def test_hub_claude_rejects_unrecognized_generated_policy(self):
        path = self.write('.claude-hub-personal/settings.json', json.dumps({'autoMode': {
            'allow': ['$defaults', '[shared-authorization-policy] not generated']}}))
        before = path.read_bytes()
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_installer('--apply')
        self.assertEqual(path.read_bytes(), before)

    def test_claude_allows_scoped_mr_comments_without_other_project_grants(self):
        path = self.write('.claude/settings.json', '{}')
        self.run_installer('--apply')
        allow = json.loads(path.read_bytes())['autoMode']['allow'][-1]
        self.assertIn('post GitLab comments and replies without asking', allow)
        self.assertIn('same-project infinituspay1/ MRs except ip-gitops', allow)
        self.assertIn('No quick actions. Honor read-only and draft-only requests.', allow)
        self.assertNotIn('may self-approve and merge after a clean', allow)

    def test_requested_chezmoi_rollout_reaches_all_adapters_with_limits(self):
        self.write('.claude/settings.json', '{}')
        for name in ('.codex', '.codex-work'):
            self.write(name + '/config.toml', 'model = "fixture"\n')
        managed = self.home / 'managed/requirements.toml'
        home_preview = self.run_installer('--requirements-path', str(managed))
        self.assertEqual((self.home / '.claude/settings.json').read_text(), '{}')
        self.assertTrue(home_preview['changed_paths'])
        self.assertFalse(home_preview['codex_requirements']['managed_in_sync'])
        home_apply = self.run_installer('--requirements-path', str(managed), '--apply')
        self.assertFalse(managed.exists())
        self.assertFalse(home_apply['codex_requirements']['managed_in_sync'])
        req_preview = self.run_installer('--requirements-path', str(managed), '--install-requirements')
        self.assertFalse(req_preview['codex_requirements']['managed_in_sync'])
        self.assertEqual(req_preview['changed_paths'], [str(managed.resolve())])
        req_apply = self.run_installer('--requirements-path', str(managed), '--install-requirements', '--apply')
        self.assertTrue(req_apply['codex_requirements']['managed_in_sync'])
        auto = json.loads((self.home / '.claude/settings.json').read_bytes())['autoMode']
        policies = [
            auto['allow'][-1],
            auto['environment'][-1],
            tomllib.loads((self.home / '.agents/codex-requirements.toml').read_text())['guardian_extra_policy'],
            tomllib.loads(managed.read_text())['guardian_extra_policy'],
        ]
        for policy in policies:
            with self.subTest(adapter=policies.index(policy)):
                self.assertIn('When the task asks for a rollout, `chezmoi apply` and `chezmoi verify`', policy)
                self.assertIn('`~/.codex/rules`, `~/.codex-work/rules` and `~/.claude/rules`', policy)
                self.assertIn('rollout and are not Self-Modification.', policy)
                self.assertIn('permission settings outside that rollout.', policy)
                self.assertIn('Unasked widening of permissions\nstays denied.', policy)
        revision_line = next(line for line in POLICY.splitlines()
                             if line.startswith('Policy revision: '))
        revision = revision_line.split('. ', 1)[0] + '.'
        self.assertIn(revision, auto['environment'][-1])
        self.assertEqual(self.run_installer('--requirements-path', str(managed))['changed_paths'], [])
        self.assertTrue(self.run_installer('--requirements-path', str(managed))['codex_requirements']['managed_in_sync'])
        self.assertEqual(self.run_installer('--requirements-path', str(managed), '--install-requirements')['changed_paths'], [])


class GuardStatusTests(unittest.TestCase):
    NOW = datetime.datetime(2026, 10, 18, 22, 40, tzinfo=datetime.timezone.utc)
    RAN = '2026-10-18T22:38:14.713025+00:00'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)

    def result(self, stdout):
        return subprocess.CompletedProcess([], 0, stdout, '')

    def state(self, considered):
        # The record a live updater wrote on 18 Oct 2026, with the version varied.
        path = self.root / 'agent-guard-updater/state.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({'installed_version': considered, 'last_run': self.RAN, 'reason': 'not_newer',
                                    'release_considered': considered, 'result': 'current'}))
        return path

    def status(self, version, path, **kwargs):
        with mock.patch.object(installer.subprocess, 'run', side_effect=[self.result('agent-guard ' + version)]) as run:
            return installer.agent_guard_status('/guard', path, now=self.NOW, **kwargs), run

    def test_numeric_versions_and_installed_ahead(self):
        status, run = self.status('0.10.0', self.state('0.10.0'), fixture=True)
        self.assertEqual(status, {'installed': '0.10.0', 'latest': '0.10.0', 'updater_checked_at': self.RAN,
                                  'updater_error': None, 'current': True})
        self.assertEqual(run.call_args_list[0].args[0], ['/guard', '--version'])
        self.assertEqual(run.call_args_list[0].kwargs['timeout'], 10)
        self.assertNotIn('shell', run.call_args_list[0].kwargs)
        # Nothing else runs: the updater's record is the only source for the newest build.
        self.assertEqual(run.call_count, 1)
        self.assertTrue(self.status('0.10.0', self.state('0.9.12'), fixture=True)[0]['current'])
        self.assertFalse(self.status('0.9.9', self.state('0.10.0'), fixture=True)[0]['current'])

    def test_failures_are_unknown(self):
        path = self.state('0.4.1')
        for failure in (FileNotFoundError(), subprocess.TimeoutExpired('fixture', 10),
                        subprocess.CalledProcessError(1, 'fixture'), self.result('unparseable')):
            with self.subTest(failure=failure):
                with mock.patch.object(installer.subprocess, 'run', side_effect=[failure]):
                    status = installer.agent_guard_status('/guard', path, fixture=True, now=self.NOW)
                self.assertEqual((status['installed'], status['latest'], status['current']), (None, '0.4.1', False))

    def test_record_beside_the_installed_guard(self):
        # Each default binary pairs with the updater that installs it, under the same protected root.
        # Pure paths of each host's flavour, so both assertions hold on Windows and POSIX.
        self.assertEqual(installer.updater_state_path(pathlib.PurePosixPath(installer.GUARD_PATHS[0].as_posix())),
                         pathlib.PurePosixPath('/Library/Application Support/ClaudeCode/agent-guard-updater/state.json'))
        self.assertEqual(installer.updater_state_path(pathlib.PureWindowsPath(str(installer.GUARD_PATHS[1]))),
                         pathlib.PureWindowsPath(r'C:\Program Files\ClaudeCode\agent-guard-updater\state.json'))
        binary = self.root / 'agent-guard' / 'agent-guard.exe'
        binary.parent.mkdir()
        binary.touch()
        self.state('0.4.1')
        with mock.patch.object(installer, 'GUARD_PATHS', (self.root / 'absent', binary)), \
                mock.patch.object(installer, 'protected', return_value=True) as protected, \
                mock.patch.object(installer.subprocess, 'run', side_effect=[self.result('agent-guard 0.4.1')]) as run:
            status = installer.agent_guard_status(now=self.NOW)
        self.assertEqual(run.call_args_list[0].args[0][0], str(binary))
        self.assertEqual(protected.call_args.args[0], self.root / 'agent-guard-updater/state.json')
        self.assertEqual((status['latest'], status['current'], status['updater_error']), ('0.4.1', True, None))

    def test_real_home_requires_a_protected_record(self):
        with mock.patch.object(installer, 'protected', return_value=False):
            status = self.status('0.4.1', self.state('0.4.1'))[0]
        self.assertEqual((status['latest'], status['current'], status['updater_error']), (None, False, 'untrusted'))

    def test_no_guard_has_no_updater_to_check(self):
        with mock.patch.object(installer, 'GUARD_PATHS', (self.root / 'absent',)):
            status = installer.agent_guard_status(now=self.NOW)
        self.assertEqual(status, {'installed': None, 'latest': None, 'updater_checked_at': None,
                                  'updater_error': None, 'current': False})

    @unittest.skipIf(os.name == 'nt' or os.getuid() == 0, 'needs a non-root POSIX user')
    def test_user_owned_record_is_unprotected(self):
        # A record a user can write could claim any version; only root's counts.
        path = self.state('0.4.1')
        self.assertFalse(installer.protected(path))
        self.assertEqual(installer.updater_latest(path, now=self.NOW), (None, None, 'untrusted'))


if __name__ == '__main__':
    unittest.main()
