import os
from pathlib import Path
import subprocess
import tempfile
import unittest


HOME = Path(__file__).resolve().parents[1] / 'home'


class GitHistoryTests(unittest.TestCase):
    def test_checkpoint_is_excluded_but_feature_branch_survives(self):
        alias = next(line.split('=', 1)[1].strip() for line in
                     (HOME / 'dot_gitconfig.tmpl').read_text().splitlines()
                     if line.strip().startswith('log-code ='))
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')

            def git(*args):
                return subprocess.check_output(
                    ['git', '-c', 'alias.log-code=' + alias, '-c', 'user.name=Test',
                     '-c', 'user.email=test@example.invalid', *args],
                    cwd=tmp, env=env, text=True).strip()

            git('init', '-q', '-b', 'main')
            git('commit', '--allow-empty', '-qm', 'base')
            git('switch', '-qc', 'feature')
            path = Path(tmp) / 'file'
            path.write_text('needle\n')
            git('add', 'file')
            git('commit', '-qm', 'feature')
            git('switch', '-q', '--detach')
            path.write_text('needle\nneedle\n')
            git('commit', '-qam', 'snapshot')
            git('update-ref', 'refs/t3/orchestration-v2/checkpoints/test', 'HEAD')
            git('switch', '-q', 'main')
            args = ['--format=%s', '-Sneedle', '--', 'file']
            self.assertIn('snapshot', git('log', '--all', *args))
            self.assertEqual(git('log-code', *args), 'feature')

    def test_ignore_templates_match(self):
        self.assertEqual((HOME / 'modify_dot_gitignore').read_bytes(),
                         (HOME / 'dot_config/git/modify_ignore').read_bytes())
