import json
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / 'home/private_dot_gemini/modify_settings.json'


@unittest.skipUnless(shutil.which('chezmoi'), 'chezmoi unavailable')
class GeminiHistoryTests(unittest.TestCase):
    def render(self, document):
        return subprocess.run(
            ['chezmoi', '--source', str(ROOT), 'execute-template', '--with-stdin', '-f', str(TEMPLATE)],
            input=document, capture_output=True, text=True, check=True, timeout=15,
        ).stdout

    def test_extends_default_without_replacing_other_settings(self):
        for settings in ({}, {'general': {'enablePromptCompletion': True}, 'ui': {'theme': 'Default'}}):
            with self.subTest(settings=settings):
                rendered = self.render(json.dumps(settings))
                expected = {**settings, 'general': {**settings.get('general', {}),
                                                   'sessionRetention': {'maxAge': '186d'}}}
                self.assertEqual(json.loads(rendered), expected)
                self.assertEqual(self.render(rendered), rendered)

    def test_preserves_an_explicit_retention_policy(self):
        for policy in ({'enabled': False}, {'maxAge': '2y'}, {'maxAge': '186d'}):
            with self.subTest(policy=policy):
                original = json.dumps({'general': {'sessionRetention': policy}})
                self.assertEqual(self.render(original), original)

    def test_does_not_fill_an_empty_profile(self):
        self.assertEqual(self.render(''), '')

    def test_fails_closed_on_invalid_json(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.render('{')
