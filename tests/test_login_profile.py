"""home/dot_profile is what a Linux `bash -lc` (and a mesh login) reads for PATH."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
PROFILE = ROOT / 'home/dot_profile'
SH = shutil.which('sh') if os.name != 'nt' else None


@unittest.skipUnless(SH, 'POSIX sh unavailable')
class LoginProfileBunPathTests(unittest.TestCase):
    def run_profile(self, home, initial, twice=False):
        script = 'export HOME="$1"; PATH="$2"; . "$3"; '
        if twice:
            script += '. "$3"; '
        script += 'command -v mayfly || echo MISSING; printf "%s\\n" "$PATH"'
        # Keep BASH_VERSION unset so the profile skips ~/.bashrc, as /bin/sh does.
        env = {'PATH': '/usr/bin:/bin'}
        return subprocess.run([SH, '-c', script, 'profile-check', str(home), initial, str(PROFILE)],
                              capture_output=True, text=True, timeout=10, env=env)

    def make_home(self, temp):
        home = pathlib.Path(temp)
        mayfly = home / '.bun/bin/mayfly'
        mayfly.parent.mkdir(parents=True)
        mayfly.write_text('#!/bin/sh\n')
        mayfly.chmod(0o700)
        return home

    def test_login_shell_finds_bun_linked_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            home = self.make_home(temp)
            result = self.run_profile(home, '/usr/bin:/bin')
            self.assertEqual(result.returncode, 0, result.stderr)
            found, path = result.stdout.splitlines()
            self.assertEqual(found, str(home / '.bun/bin/mayfly'))
            self.assertEqual(path.split(':')[0], str(home / '.bun/bin'))
            self.assertEqual(path.split(':')[-2:], ['/usr/bin', '/bin'])

    def test_sourcing_twice_adds_bun_once(self):
        with tempfile.TemporaryDirectory() as temp:
            home = self.make_home(temp)
            result = self.run_profile(home, '/usr/bin:/bin', twice=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            path = result.stdout.splitlines()[1]
            self.assertEqual(path.split(':').count(str(home / '.bun/bin')), 1)

    def test_absent_bun_directory_leaves_path_alone(self):
        with tempfile.TemporaryDirectory() as temp:
            result = self.run_profile(pathlib.Path(temp), '/usr/bin:/bin')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), ['MISSING', '/usr/bin:/bin'])


if __name__ == '__main__':
    unittest.main()
