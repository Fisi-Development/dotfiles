"""Exercise the Windows preflight against disposable profiles."""

import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "home/dot_agents/bin/windows_cache_preflight.py"
spec = importlib.util.spec_from_file_location("windows_cache_preflight", SCRIPT)
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bun = self.home / ".bunfig.toml"
        self.bun.write_text('[install.cache]\ndir = "C:/stores/bun"')
        self.uv = self.home / "uv/uv.toml"
        self.uv.parent.mkdir()
        self.uv.write_text('cache-dir = "C:/stores/uv"')
        self.enterContext(patch.dict(os.environ, {
            "USERPROFILE": str(self.home), "APPDATA": str(self.home),
            "LOCALAPPDATA": str(self.home), "BUN_INSTALL_CACHE_DIR": "wrong",
            "UV_CACHE_DIR": "wrong", "UNRELATED": "discard", "PATH": "tools",
        }, clear=True))
        self.run_tool = self.enterContext(patch.object(subprocess, "run"))
        self.run_tool.side_effect = self.query
        self.output = self.enterContext(patch("builtins.print"))

    def query(self, command, **kwargs):
        self.assertEqual(kwargs["env"]["PATH"], "tools")
        for name in ("BUN_INSTALL_CACHE_DIR", "UV_CACHE_DIR", "UNRELATED"):
            self.assertNotIn(name, kwargs["env"])
        return subprocess.CompletedProcess(command, 0, f"c:\\stores\\{command[0]}\n")

    def test_matches_with_filtered_environment(self):
        self.assertEqual(preflight.main(), 0)
        self.assertEqual([call.args[0] for call in self.run_tool.call_args_list],
                         [["bun", "pm", "cache"], ["uv", "cache", "dir"]])

    def test_mismatch(self):
        self.uv.write_text('cache-dir = "D:/other"')
        self.assertEqual(preflight.main(), 1)
        self.assertIn("expected", str(self.output.call_args))

    def test_unset_config(self):
        self.bun.write_text("[install.cache]")
        self.uv.unlink()
        self.assertEqual(preflight.main(), 1)
        self.run_tool.assert_not_called()

    def test_legacy_recreation_fails_even_when_output_matches(self):
        def recreate(command, **kwargs):
            if command[0] == "bun":
                (self.home / ".bun/install/cache").mkdir(parents=True)
            return self.query(command, **kwargs)

        self.run_tool.side_effect = recreate
        self.assertEqual(preflight.main(), 1)

    def test_existing_cache_is_preserved(self):
        legacy = self.home / "uv/cache"
        legacy.mkdir()
        self.assertEqual(preflight.main(), 0)
        self.assertTrue(legacy.is_dir())

    def test_missing_tool(self):
        self.run_tool.side_effect = FileNotFoundError("missing executable")
        self.assertEqual(preflight.main(), 1)
