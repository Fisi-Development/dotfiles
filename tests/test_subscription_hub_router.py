import hashlib
import importlib.util
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / 'home/dot_agents/bin/executable_subscription-hub-router.py'
spec = importlib.util.spec_from_file_location('router', SCRIPT)
router = importlib.util.module_from_spec(spec)
spec.loader.exec_module(router)


class Reply(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != '/_hub/status':
            return self.send_error(404)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(self.server.reply).encode())


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.home / 'fixture'
        self.source.write_bytes(b'fixture')
        self.digest = hashlib.sha256(b'fixture').hexdigest()

    def endpoint(self):
        server = self.enterContext(HTTPServer(('127.0.0.1', 0), Reply))
        self.enterContext(patch.object(router, 'ADDRESS', server.server_address))
        worker = threading.Thread(target=server.serve_forever, args=(0.02,))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        return server

    def test_cli_requires_explicit_action_and_digest(self):
        for args in ([], ['--install', str(self.source)], ['--status', '--sha256', self.digest]):
            p = subprocess.run([sys.executable, '-I', str(SCRIPT), *args], capture_output=True)
            self.assertEqual(p.returncode, 2)

    def test_bad_digest_and_port_conflict_leave_no_installation(self):
        with self.assertRaisesRegex(RuntimeError, 'mismatch'):
            router.manage(self.home, self.source, '0' * 64)
        self.endpoint()
        with patch.object(sys, 'platform', 'linux'), self.assertRaises(OSError):
            router.manage(self.home, self.source, self.digest)
        self.assertFalse((self.home / '.local').exists())

    def test_response_contract(self):
        server = self.endpoint()
        server.reply = dict(primary=False, standby=True, chosen='m6-2.royal-burbot.ts.net')
        self.assertEqual(router.status(), server.reply)
        server.reply = dict(primary=False, standby=False, chosen='')
        self.assertEqual(router.status(), server.reply)
        server.reply = dict(primary=True, standby=True, chosen='unexpected.example')
        with self.assertRaisesRegex(RuntimeError, 'Unexpected'):
            router.status()

    def test_install_repeat_verify_upgrade_and_tamper(self):
        self.enterContext(patch.object(sys, 'platform', 'linux'))
        self.enterContext(patch.object(router, 'ADDRESS', ('127.0.0.1', 0)))
        server = None
        events = []

        def service(home, binary, install, changed):
            nonlocal server
            events.append((install, changed))
            self.assertEqual(binary.read_bytes(), self.source.read_bytes())
            if not server:
                server = self.endpoint()
                server.reply = dict(primary=True, standby=False, chosen='m6.royal-burbot.ts.net')

        with patch.object(router, 'linux', service):
            router.manage(self.home, self.source, self.digest)
            router.manage(self.home, self.source, self.digest)
            router.manage(self.home, None, None)
            self.source.write_bytes(b'updated')
            router.manage(self.home, self.source, hashlib.sha256(b'updated').hexdigest())
            self.assertEqual(events, [(True, True), (True, False), (False, False), (True, True)])
            (self.home / '.local/share/subscription-hub-router/router').write_bytes(b'edited')
            with self.assertRaisesRegex(RuntimeError, 'unmanaged'):
                router.manage(self.home, self.source, hashlib.sha256(b'updated').hexdigest())

    def test_failed_launch_check_keeps_receipt_with_installed_binary(self):
        self.enterContext(patch.object(sys, 'platform', 'linux'))
        self.enterContext(patch.object(router, 'ADDRESS', ('127.0.0.1', 0)))
        root = self.home / '.local/share/subscription-hub-router'

        def first(home, binary, install, changed):
            server = self.endpoint()
            server.reply = dict(primary=True, standby=False, chosen='m6.royal-burbot.ts.net')

        with patch.object(router, 'linux', first):
            router.manage(self.home, self.source, self.digest)
        updated = hashlib.sha256(b'updated').hexdigest()
        self.source.write_bytes(b'updated')
        with patch.object(router, 'linux', side_effect=RuntimeError('not running')), \
                self.assertRaisesRegex(RuntimeError, 'not running'):
            router.manage(self.home, self.source, updated)
        self.assertEqual((root / 'sha256').read_text().strip(), updated)
        self.assertEqual((root / 'router').read_bytes(), b'updated')
        self.source.write_bytes(b'third')
        with patch.object(router, 'linux'):
            router.manage(self.home, self.source, hashlib.sha256(b'third').hexdigest())
        self.assertEqual((root / 'router').read_bytes(), b'third')

    @unittest.skipUnless(hasattr(os, 'getuid'), 'needs Unix uid')
    def test_mac_waits_for_keepalive_restart_after_replacing_binary(self):
        binary = self.home / 'router'
        path = self.home / 'Library/LaunchAgents' / (router.LABEL + '.plist')
        clock = [0.0]
        running = f'path = {path}\nprogram = {binary}\nstate = running'

        def launchctl(*args, optional=False):
            if args[1] != 'print':
                return ''
            if optional:
                return 'state = running'
            return running if clock[0] >= 11 else f'path = {path}\nprogram = {binary}\nstate = not running'

        def advance(seconds):
            clock[0] += seconds

        with patch.object(router, 'command', side_effect=launchctl), \
                patch.object(router.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(router.time, 'sleep', side_effect=advance):
            router.mac(self.home, binary, True, True)
        self.assertGreaterEqual(clock[0], 11)

    def test_registration_preserves_foreign_unit(self):
        path = self.home / router.UNIT
        path.write_bytes(b'not the router')
        with self.assertRaisesRegex(RuntimeError, 'Unmanaged'):
            router.register_file(path, router.UNIT_DATA)
        self.assertEqual(path.read_bytes(), b'not the router')

    @unittest.skipUnless(sys.platform == 'linux' and shutil.which('systemd-analyze'), 'needs systemd')
    def test_systemd_unit_syntax(self):
        path = self.home / router.UNIT
        path.write_bytes(router.UNIT_DATA.replace(b'%h/.local/share/subscription-hub-router/router', b'/bin/true'))
        subprocess.run(['systemd-analyze', '--user', 'verify', str(path)], check=True, capture_output=True)

    @unittest.skipUnless(hasattr(os, 'getuid'), 'needs Unix uid')
    def test_mac_registration(self):
        binary = self.home / 'router'
        path = self.home / 'Library/LaunchAgents' / (router.LABEL + '.plist')
        info = f'path = {path}\nprogram = {binary}\nstate = running'
        with patch.object(router, 'command', side_effect=['', '', '', info]):
            router.mac(self.home, binary, True, True)
        self.assertEqual(plistlib.loads(path.read_bytes()), dict(Label=router.LABEL,
                         ProgramArguments=[str(binary)], RunAtLoad=True, KeepAlive=True))

    def test_windows_binary_must_be_gui(self):
        data = bytearray(512)
        data[:2] = b'MZ'
        data[60] = 128
        data[128:132] = b'PE\0\0'
        with patch.object(sys, 'platform', 'win32'):
            with self.assertRaisesRegex(RuntimeError, 'windowsgui'):
                router.check_binary(data, hashlib.sha256(data).hexdigest())
            data[128 + 92] = 2
            router.check_binary(data, hashlib.sha256(data).hexdigest())


if __name__ == '__main__':
    unittest.main()
