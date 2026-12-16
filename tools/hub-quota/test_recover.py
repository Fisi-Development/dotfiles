from copy import deepcopy
import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import recover


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        self.timer = dict(scope="credential", reason="credential_quota",
                          retry_at=(now + datetime.timedelta(days=2)).isoformat())
        self.work = dict(auth_index="work", cooldowns=[self.timer], unavailable=True)
        self.window = dict(used_percent=1, limit_window_seconds=recover.WEEK,
                           reset_at=now.timestamp() + recover.WEEK)
        self.limit = dict(allowed=True, limit_reached=False, primary_window=self.window)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pending = Path(tmp.name) / "pending"
        self.accounts = self.enterContext(patch.object(recover, "accounts",
                                                       return_value=(self.work, ["personal"])))
        self.usage = self.enterContext(patch.object(recover, "usage", return_value=self.limit))
        self.api = self.enterContext(patch.object(recover, "api"))

    def test_healthy_is_local_only(self):
        self.work["cooldowns"] = []
        recover.reconcile(self.pending)
        self.usage.assert_not_called()
        self.api.assert_not_called()

    def test_preserve_other_errors(self):
        self.work["cooldowns"].append(dict(scope="model", reason="unauthorized"))
        recover.reconcile(self.pending)
        self.usage.assert_not_called()
        self.api.assert_not_called()

    def test_same_window(self):
        self.window["reset_at"] -= 6 * 86400
        recover.reconcile(self.pending)
        self.api.assert_not_called()

    def test_secondary_full(self):
        self.limit["secondary_window"] = dict(used_percent=100)
        recover.reconcile(self.pending)
        self.api.assert_not_called()

    def test_quota_changed_during_probe(self):
        changed = deepcopy(self.work)
        changed["cooldowns"][0]["reason"] = "unauthorized"
        self.accounts.side_effect = [(self.work, ["personal"]), (changed, ["personal"])]
        recover.reconcile(self.pending)
        self.api.assert_not_called()

    def test_retries_only_release(self):
        ready = dict(self.work, unavailable=False, cooldowns=[])
        self.accounts.side_effect = [(w, ["personal"]) for w in
                                     (self.work, self.work, ready, ready, ready)]
        self.api.side_effect = [dict(status="ok", auth_index="work"), TimeoutError(),
                                dict(status="ok", auth_index="personal", removed=3)]
        with self.assertRaises(TimeoutError):
            recover.reconcile(self.pending)
        self.assertTrue(self.pending.exists())
        recover.reconcile(self.pending)
        self.assertFalse(self.pending.exists())
        self.assertEqual([c.args[0] for c in self.api.call_args_list], ["POST", "DELETE", "DELETE"])
