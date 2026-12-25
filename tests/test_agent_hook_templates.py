import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
CHEZMOI = shutil.which('chezmoi')
CLAUDE = (
    'home/private_dot_claude/modify_settings.json',
    'home/private_dot_claude-hub-personal/modify_private_settings.json',
)
CODEX = ('home/private_dot_codex/modify_hooks.json', 'home/dot_codex-work/modify_hooks.json')
FROZEN_CLAUDE = (
    r'^(Bash|PowerShell|Monitor|ScheduleWakeup|Read|Grep|Glob|'
    r'mcp__t3-code__task_status|mcp__t3-code__delegate_task|'
    r'mcp__t3-code__watch_pull_request|Agent|Task|Edit|Write|MultiEdit|'
    r'NotebookEdit|mcp__t3-code__t3_thread_launch|mcp__t3-code__t3_thread_read|'
    r'mcp__t3-code__t3_background_wait|mcp__t3-code__t3_theme_set|'
    r'mcp__t3-code__(pull_request|ci)_[a-z_]+|mcp__harbor-hub__hub__approval_wait|'
    r'mcp__(harbor-hub__)?linear__save_comment|Workflow)$'
)
# Tool-only library entries (Harbor skills/skill-router/scripts/library_steer.py HOOK_TOOL_NAMES):
# a library.toml entry that selects on one of these tools never fires unless the matcher admits it.
CLAUDE_TOOL_ONLY = (
    'mcp__t3-code__t3_background_wait', 'mcp__t3-code__t3_theme_set', 'mcp__t3-code__pull_request_read',
    'mcp__t3-code__pull_request_create', 'mcp__t3-code__pull_request_merge', 'mcp__t3-code__ci_logs',
    'mcp__harbor-hub__hub__approval_wait', 'mcp__harbor-hub__linear__save_comment',
    'mcp__linear__save_comment', 'Workflow',
)
CODEX_TOOL_ONLY = (
    'mcp__t3_code__t3_background_wait', 'mcp__t3-code__t3_theme_set', 'mcp__t3_code_direct__pull_request_read',
    'mcp__t3_code__pull_request_merge', 'mcp__t3-code__ci_logs', 'mcp__harbor_hub__hub__approval_wait',
    'mcp__harbor_hub__linear__save_comment', 'mcp__harbor-hub__linear__save_comment', 'mcp__linear__save_comment',
)
NOT_TOOL_ONLY = ('mcp__t3-code__unwatch_pull_request', 'mcp__t3-code__read_pull_request_guide',
                 'mcp__harbor-hub__linear__list_comments', 'mcp__t3_code__unwatch_pull_request')
FROZEN_CODEX = (
    r'^(Bash|PowerShell|exec_command|shell|shell_command|local_shell|unified_exec|'
    r'collaborationspawn_agent|mcp__t3_code__delegate_task|mcp__t3-code__delegate_task|'
    r'mcp__t3_code_direct__delegate_task|mcp__t3_code__watch_pull_request|'
    r'mcp__t3-code__watch_pull_request|apply_patch|mcp__t3_code__t3_thread_launch|'
    r'mcp__t3-code__t3_thread_launch|mcp__t3_code_direct__t3_thread_launch|'
    r'mcp__t3_code__t3_thread_read|mcp__t3-code__t3_thread_read|'
    r'mcp__t3_code_direct__t3_thread_read|'
    r'mcp__(t3_code|t3-code|t3_code_direct)__(t3_background_wait|t3_theme_set|(pull_request|ci)_[a-z_]+)|'
    r'mcp__(harbor-hub|harbor_hub)__(hub__approval_wait|linear__save_comment)|mcp__linear__save_comment)$'
)
HIDDEN_HOOK = {
    'type': 'command',
    'command': 'python3 /b/skill-router/scripts/hidden_skills_context.py',
    'timeout': 10,
}

_HOME = tempfile.TemporaryDirectory()
unittest.addModuleCleanup(_HOME.cleanup)


def setUpModule():
    for path in (
        '.agents/skills/skill-router/scripts/library_steer.py',
        '.agents/skills/full-send/scripts/ship_verbs.py',
        '.harbor/current/tools/slow_turn_retro.py',
    ):
        script = pathlib.Path(_HOME.name) / path
        script.parent.mkdir(parents=True, exist_ok=True)
        script.touch()


def render(rel, stdin_text):
    env = {**os.environ, 'HOME': _HOME.name, 'USERPROFILE': _HOME.name}
    result = subprocess.run(
        [CHEZMOI, '--source', str(ROOT), 'execute-template', '--with-stdin',
         '-f', str(ROOT / rel)],
        input=stdin_text, capture_output=True, text=True, timeout=60, env=env,
    )
    if result.returncode != 0:
        raise AssertionError(f'{rel}: chezmoi exited {result.returncode}: {result.stderr}')
    return result.stdout


def steer_group(doc, event):
    group, = [
        group for group in doc['hooks'][event]
        if any('skill-router/scripts/library_steer.py' in hook.get('command', '')
               for hook in group['hooks'])
    ]
    return group


@unittest.skipUnless(CHEZMOI, 'chezmoi unavailable')
class AgentHookTemplatesTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'linux', 'Linux profiles')
    def test_claude_retains_six_months_in_both_linux_profiles(self):
        for rel in CLAUDE:
            for previous, expected in ((None, 186), (30, 186), (186, 186), (9999, 9999)):
                with self.subTest(template=rel, previous=previous):
                    settings = {'env': {'PROFILE_MARKER': 'preserve'}}
                    if previous is not None:
                        settings['cleanupPeriodDays'] = previous
                    rendered = render(rel, json.dumps(settings))
                    result = json.loads(rendered)
                    self.assertEqual(result.get('cleanupPeriodDays'), expected)
                    self.assertEqual(result['env']['PROFILE_MARKER'], 'preserve')
                    self.assertEqual(render(rel, rendered), rendered)

    def test_claude_matcher_is_frozen(self):
        for rel in CLAUDE:
            with self.subTest(template=rel):
                doc = json.loads(render(rel, '{}'))
                matcher = steer_group(doc, 'PreToolUse')['matcher']
                self.assertEqual(matcher, FROZEN_CLAUDE)
                for tool in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit',
                             'mcp__t3-code__t3_thread_launch', 'mcp__t3-code__t3_thread_read',
                             'Bash', 'Agent') + CLAUDE_TOOL_ONLY:
                    self.assertIsNotNone(re.fullmatch(matcher, tool), tool)
                for tool in ('Skill', 'EditX') + NOT_TOOL_ONLY:
                    self.assertIsNone(re.fullmatch(matcher, tool), tool)

    def test_codex_matcher_is_frozen(self):
        for rel in CODEX:
            with self.subTest(template=rel):
                doc = json.loads(render(rel, '{}'))
                group = steer_group(doc, 'PreToolUse')
                matcher = group['matcher']
                self.assertEqual(matcher, FROZEN_CODEX)
                for tool in ('apply_patch', 'exec_command',
                             'mcp__t3_code_direct__t3_thread_launch',
                             'mcp__t3_code__t3_thread_read',
                             'mcp__t3-code__t3_thread_read',
                             'mcp__t3_code_direct__t3_thread_read') + CODEX_TOOL_ONLY:
                    self.assertIsNotNone(re.fullmatch(matcher, tool), tool)
                for tool in NOT_TOOL_ONLY:
                    self.assertIsNone(re.fullmatch(matcher, tool), tool)
                self.assertEqual(len(group['hooks']), 1)
                hook = group['hooks'][0]
                self.assertEqual(hook['timeout'], 10)
                self.assertTrue(hook['command'].endswith('hook codex'), hook['command'])

    def test_codex_templates_are_identical(self):
        self.assertEqual((ROOT / CODEX[0]).read_bytes(), (ROOT / CODEX[1]).read_bytes())

    def test_hidden_skills_hook_is_stripped_hook_by_hook(self):
        herdr = {'type': 'command', 'command': 'herdr-agent-state codex', 'timeout': 5}
        mixed_hook = {
            'type': 'command',
            'command': 'python3 /a/skill-router/scripts/hidden_skills_context.py codex',
            'timeout': 10,
        }
        stdin_text = json.dumps({'hooks': {'SessionStart': [
            {'matcher': '', 'hooks': [herdr, mixed_hook]},
            {'matcher': '', 'hooks': [HIDDEN_HOOK]},
        ]}})
        for rel in CLAUDE + CODEX:
            with self.subTest(template=rel):
                output = render(rel, stdin_text)
                self.assertNotIn('hidden_skills_context', output)
                doc = json.loads(output)
                self.assertEqual(doc['hooks']['SessionStart'], [
                    {'matcher': '', 'hooks': [herdr]},
                    steer_group(doc, 'SessionStart'),
                ])

    def test_codex_strip_alone_rewrites_and_clean_file_passes_through(self):
        for rel in CODEX:
            with self.subTest(template=rel):
                clean = render(rel, '{}')
                self.assertEqual(render(rel, clean), clean)
                doc = json.loads(clean)
                doc['hooks']['SessionStart'].insert(0, {'matcher': '', 'hooks': [HIDDEN_HOOK]})
                output = render(rel, json.dumps(doc, indent=2))
                self.assertNotIn('hidden_skills_context', output)
                self.assertEqual(json.loads(output)['hooks']['SessionStart'],
                                 json.loads(clean)['hooks']['SessionStart'])

    def test_codex_existing_group_keeps_position(self):
        before = {
            'matcher': '^Bash$',
            'hooks': [{'type': 'command', 'command': 'tool-a', 'timeout': 5}],
        }
        after = {
            'matcher': '^Bash$',
            'hooks': [{'type': 'command', 'command': 'tool-b', 'timeout': 5}],
        }
        old = {
            'matcher': '^(Bash)$',
            'hooks': [{
                'type': 'command',
                'command': 'python3 "/old/.agents/skills/skill-router/scripts/library_steer.py" hook codex',
                'timeout': 10,
            }],
        }
        stdin_text = json.dumps({'hooks': {'PreToolUse': [before, old, after]}})
        for rel in CODEX:
            with self.subTest(template=rel):
                doc = json.loads(render(rel, stdin_text))
                groups = doc['hooks']['PreToolUse']
                self.assertEqual(len(groups), 4)
                self.assertEqual(groups[0], before)
                self.assertEqual(groups[1], steer_group(doc, 'PreToolUse'))
                self.assertEqual(groups[1]['matcher'], FROZEN_CODEX)
                self.assertEqual(groups[2], after)
                self.assertEqual(len(groups[3]['hooks']), 1)
                self.assertIn('full-send/scripts/ship_verbs.py', groups[3]['hooks'][0]['command'])

    def test_listing_fraction_is_point_one(self):
        for rel in CLAUDE:
            for stdin_text in ('{}', '{"skillListingBudgetFraction": 0.02}'):
                with self.subTest(template=rel, stdin=stdin_text):
                    doc = json.loads(render(rel, stdin_text))
                    self.assertEqual(doc.get('skillListingBudgetFraction'), 0.1)

    def test_synced_skills_hidden_but_hand_values_kept(self):
        hand_values = {'docs': 'on', 'morning': 'off', 'aws-iam': 'name-only'}
        stdin_text = json.dumps({'skillOverrides': hand_values})
        for rel in CLAUDE:
            with self.subTest(template=rel):
                overrides = json.loads(render(rel, stdin_text))['skillOverrides']
                for name in ('built-in-browser', 'chrome-browser', 'computer-use',
                             'deep-research', 'google-workspace', 'import-memory',
                             'skill-creator'):
                    self.assertEqual(overrides.get(name), 'user-invocable-only', name)
                for name, value in hand_values.items():
                    self.assertEqual(overrides[name], value, name)
                for name in ('pdf', 'docx', 'xlsx', 'pptx'):
                    self.assertNotIn(name, overrides)
                if rel == CLAUDE[0]:
                    self.assertEqual(overrides['amazon-bedrock'], 'off')

    def test_hub_empty_file_passes_through(self):
        self.assertEqual(render(CLAUDE[1], ''), '')

    def test_retired_stop_hooks_are_stripped_and_not_registered(self):
        unrelated = {'type': 'command', 'command': 'custom-stop-logger', 'timeout': 5}
        legacy_stop = {
            'hooks': {
                'Stop': [
                    {'matcher': '', 'hooks': [{'type': 'command', 'command': 'telepathica hook stop', 'timeout': 10}]},
                    {
                        'matcher': 'custom-matcher',
                        'hooks': [
                            unrelated,
                            {'type': 'command', 'command': 'python3 "/old/.agents/skills/skill-router/scripts/library_steer.py" hook claude', 'timeout': 10},
                            {'type': 'command', 'command': 'python3 "/old/.harbor/current/tools/slow_turn_retro.py" hook claude', 'timeout': 15},
                        ],
                    },
                    {
                        'matcher': 'ship-mixed',
                        'hooks': [
                            unrelated,
                            {'type': 'command', 'command': 'python3 "/old/.agents/skills/full-send/scripts/ship_verbs.py" hook claude', 'timeout': 15},
                            {'type': 'command', 'command': 'python3 "/old/.harbor/current/tools/slow_turn_retro.py" hook claude', 'timeout': 15},
                        ],
                    },
                    {'matcher': '', 'hooks': [{'type': 'command', 'command': 'python3 "/old/.harbor/current/tools/slow_turn_retro.py" hook claude', 'timeout': 15}]},
                ],
            },
        }
        for rel in CLAUDE + CODEX:
            for stdin_text in ('{}', json.dumps(legacy_stop)):
                with self.subTest(template=rel, has_legacy=stdin_text != '{}'):
                    rendered = render(rel, stdin_text)
                    doc = json.loads(rendered)
                    stop_groups = doc.get('hooks', {}).get('Stop', [])
                    for group in stop_groups:
                        for hook in group.get('hooks', []):
                            cmd = hook.get('command', '')
                            self.assertNotIn('tools/slow_turn_retro.py', cmd)
                            self.assertNotIn('skill-router/scripts/library_steer.py', cmd)
                    if stdin_text != '{}':
                        self.assertTrue(
                            any('telepathica hook stop' in h.get('command', '') for g in stop_groups for h in g.get('hooks', [])),
                        )
                        mixed = [g for g in stop_groups if g.get('matcher') == 'custom-matcher']
                        self.assertEqual(mixed, [{'matcher': 'custom-matcher', 'hooks': [unrelated]}])
                        ship_mixed = [g for g in stop_groups if g.get('matcher') == 'ship-mixed']
                        self.assertEqual(len(ship_mixed), 1)
                        self.assertEqual(ship_mixed[0]['hooks'][0], unrelated)
                        self.assertEqual(len(ship_mixed[0]['hooks']), 2)
                        self.assertIn('full-send/scripts/ship_verbs.py', ship_mixed[0]['hooks'][1]['command'])
                        self.assertEqual(render(rel, rendered), rendered)

    def test_auspex_post_has_no_t3_background_wait_hook(self):
        # The mcp_tool hook fired on synchronous calls (`bosun case hold auspex/...`,
        # any `$?`) with a blank task id, which T3 rejects; the post note now asks
        # the agent to call t3_background_wait itself (harbor PR 2438).
        fake = pathlib.Path(_HOME.name) / '.cargo/bin/auspex'
        fake.parent.mkdir(parents=True, exist_ok=True)
        fake.touch()
        self.addCleanup(fake.unlink)
        old_wait = {
            'type': 'mcp_tool', 'server': 't3-code', 'tool': 't3_background_wait',
            'input': {'taskIds': ['${tool_response.backgroundTaskId}']},
            'if': 'Bash(*auspex* hold *)', 'timeout': 15,
        }
        old_post = {'type': 'command', 'command': '"/old/auspex" hook claude post || true',
                    'if': 'Bash(*auspex* hold *)', 'timeout': 10}
        legacy = {'hooks': {'PostToolUse': [
            {'matcher': '^Bash$', 'hooks': [old_post, old_wait]},
            {'matcher': '^Bash$', 'hooks': [old_wait]},
        ]}}
        for rel in CLAUDE:
            for stdin_text in ('{}', json.dumps(legacy)):
                with self.subTest(template=rel, has_legacy=stdin_text != '{}'):
                    rendered = render(rel, stdin_text)
                    hooks = [h for g in json.loads(rendered)['hooks']['PostToolUse']
                             for h in g['hooks']]
                    self.assertFalse([h for h in hooks if 't3_background_wait' in json.dumps(h)])
                    posts = [h for h in hooks if h.get('command', '').endswith('hook claude post || true')]
                    self.assertEqual(len(posts), 1, posts)
                    self.assertIn(str(fake), posts[0]['command'])
                    self.assertEqual(render(rel, rendered), rendered)

    def test_auspex_hook_gate_switches_pre_tool_use_only_when_marker_present(self):
        fake = pathlib.Path(_HOME.name) / '.cargo/bin/auspex'
        fake.parent.mkdir(parents=True, exist_ok=True)
        fake.touch()
        self.addCleanup(fake.unlink)

        # Without ~/.harbor/auspex-hook-gate.v1, PreToolUse stays on direct Python.
        for rel in CLAUDE + CODEX:
            doc = json.loads(render(rel, '{}'))
            pre_ls = steer_group(doc, 'PreToolUse')['hooks'][0]['command']
            self.assertNotIn('hook-gate', pre_ls)

        marker = pathlib.Path(_HOME.name) / '.harbor/auspex-hook-gate.v1'
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(str(fake) + '\n', encoding='utf-8')
        self.addCleanup(marker.unlink)

        for rel in CLAUDE:
            rendered = render(rel, '{}')
            doc = json.loads(rendered)
            pre_ls = steer_group(doc, 'PreToolUse')['hooks'][0]['command']
            self.assertIn('hook-gate library-steer claude', pre_ls)
            self.assertIn('skill-router/scripts/library_steer.py', pre_ls)
            start_ls = steer_group(doc, 'SessionStart')['hooks'][0]['command']
            self.assertNotIn('hook-gate', start_ls)
            if rel == CLAUDE[0]:
                pre_fs = [
                    h['command']
                    for g in doc['hooks']['PreToolUse']
                    for h in g['hooks']
                    if 'full-send/scripts/ship_verbs.py' in h.get('command', '')
                ]
                self.assertEqual(len(pre_fs), 1)
                self.assertIn('hook-gate ship-verbs claude', pre_fs[0])
                stop_fs = [
                    h['command']
                    for g in doc['hooks']['Stop']
                    for h in g['hooks']
                    if 'full-send/scripts/ship_verbs.py' in h.get('command', '')
                ]
                self.assertEqual(len(stop_fs), 1)
                self.assertNotIn('hook-gate', stop_fs[0])
            self.assertEqual(render(rel, rendered), rendered)

        for rel in CODEX:
            rendered = render(rel, '{}')
            doc = json.loads(rendered)
            pre_ls = steer_group(doc, 'PreToolUse')['hooks'][0]['command']
            self.assertIn('hook-gate library-steer codex', pre_ls)
            self.assertIn('skill-router/scripts/library_steer.py', pre_ls)
            self.assertNotIn('hook-gate', steer_group(doc, 'SessionStart')['hooks'][0]['command'])
            pre_fs = [
                h['command']
                for g in doc['hooks']['PreToolUse']
                for h in g['hooks']
                if 'full-send/scripts/ship_verbs.py' in h.get('command', '')
            ]
            self.assertEqual(len(pre_fs), 1)
            self.assertIn('hook-gate ship-verbs codex', pre_fs[0])
            self.assertEqual(render(rel, rendered), rendered)

        # S1: when the marker names ~/.local/bin/auspex, an older ~/.cargo/bin/auspex must NOT shadow it.
        local_bin = pathlib.Path(_HOME.name) / '.local/bin/auspex'
        local_bin.parent.mkdir(parents=True, exist_ok=True)
        local_bin.touch()
        self.addCleanup(local_bin.unlink)
        marker.write_text(str(local_bin) + '\n', encoding='utf-8')
        for rel in CLAUDE + CODEX:
            doc = json.loads(render(rel, '{}'))
            pre_ls = steer_group(doc, 'PreToolUse')['hooks'][0]['command']
            self.assertIn(str(local_bin), pre_ls)
            self.assertNotIn(str(fake), pre_ls)

        # Codex rejects a marker pointing outside ~/.cargo/bin or ~/.local/bin and stays on Python.
        untrusted = pathlib.Path(_HOME.name) / 'other/auspex'
        untrusted.parent.mkdir(parents=True, exist_ok=True)
        untrusted.touch()
        self.addCleanup(untrusted.unlink)
        marker.write_text(str(untrusted) + '\n', encoding='utf-8')
        for rel in CODEX:
            doc = json.loads(render(rel, '{}'))
            pre_ls = steer_group(doc, 'PreToolUse')['hooks'][0]['command']
            self.assertNotIn('hook-gate', pre_ls)

        # Claude templates keep direct Python if a custom marker path contains double-quote-unsafe chars ($).
        dollar = pathlib.Path(_HOME.name) / 'dir$1/auspex'
        dollar.parent.mkdir(parents=True, exist_ok=True)
        dollar.touch()
        self.addCleanup(dollar.unlink)
        marker.write_text(str(dollar) + '\n', encoding='utf-8')
        for rel in CLAUDE:
            doc = json.loads(render(rel, '{}'))
            pre_ls = steer_group(doc, 'PreToolUse')['hooks'][0]['command']
            self.assertNotIn('hook-gate', pre_ls)


if __name__ == '__main__':
    unittest.main()
