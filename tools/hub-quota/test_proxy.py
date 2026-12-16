"""Exercise a disposable CLIProxyAPI with a saved cooldown and simulated usage."""
import datetime
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import recover


@unittest.skipUnless(os.getenv("PROXY_BINARY"), "set PROXY_BINARY to run the proxy test")
class ProxyTest(unittest.TestCase):
    def test_early_reset(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        key = secrets.token_hex()
        (root / "management").write_text(key)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        accounts = root / "accounts"
        accounts.mkdir()
        for name, priority in [("work", 10), ("personal", 0)]:
            (accounts / f"{name}.json").write_text(json.dumps(
                dict(type="codex", priority=priority, email=name+"@example.invalid")))
        now = datetime.datetime.now(datetime.timezone.utc)
        deadline = (now + datetime.timedelta(days=3)).isoformat()
        record = dict(provider="codex", auth_id="work.json", updated_at=now.isoformat(),
                      status="error", next_retry_after=deadline, reason="credential_quota",
                      quota=dict(exceeded=True, reason="credential_quota", next_recover_at=deadline))
        (accounts / "work.cds").write_text(json.dumps(dict(version=1, records=[record])))
        config = root / "config.yaml"
        config.write_text(f"""config-version: 8
server:
  host: 127.0.0.1
  port: {port}
management:
  secret-key: "{key}"
  disable-control-panel: true
oauth:
  auth-dir: {accounts}
routing:
  session-affinity: true
  cooldown:
    save-cooldown-status: true
""")
        proc = subprocess.Popen([os.environ["PROXY_BINARY"], "-config", str(config),
                                 "-local-model"], cwd=root, stdout=subprocess.DEVNULL)
        self.addCleanup(proc.wait, timeout=10)
        self.addCleanup(proc.terminate)
        with patch.dict(os.environ, CREDENTIALS_DIRECTORY=str(root)), patch.object(
                recover, "PORT", port), patch.object(recover, "api", side_effect=self.fixture_api):
            for _ in range(60):
                try:
                    work, personal = recover.accounts()
                    if work["cooldowns"]:
                        break
                except (ConnectionError, ValueError):
                    pass
                time.sleep(.1)
            self.assertTrue(work["cooldowns"])
            self.assertEqual(len(personal), 1)
            self.allowed = False
            pending = root / "pending"
            recover.reconcile(pending)
            self.assertTrue(recover.accounts()[0]["cooldowns"])
            self.allowed = True
            self.released = None
            recover.reconcile(pending)
            self.assertEqual(recover.accounts()[0]["cooldowns"], [])
            self.assertEqual(self.released, personal[0])
            self.assertFalse(pending.exists())

    real_api = staticmethod(recover.api)

    def fixture_api(self, method, path, data=None):
        if path == "requests/api-call":
            self.assertEqual(data["method"], "GET")
            limit = dict(allowed=self.allowed, limit_reached=not self.allowed,
                         primary_window=dict(used_percent=0, limit_window_seconds=recover.WEEK,
                                             reset_at=int(time.time())+recover.WEEK))
            return dict(status_code=200, body=json.dumps(dict(plan_type=recover.WORK, rate_limit=limit)))
        result = self.real_api(method, path, data)
        if path == "credentials":
            for f in result["files"]:
                plan = recover.WORK if f.get("priority") else "pro"
                f["id_token"] = dict(plan_type=plan, chatgpt_account_id="fixture")
        if method == "DELETE":
            self.released = result["auth_index"]
        return result
