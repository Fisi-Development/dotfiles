"""Only synthetic inputs. Real encrypted inputs are checked by the staging command."""
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/agreement/stage.py"
spec = importlib.util.spec_from_file_location("agreement_stage", SCRIPT)
stage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage)


class AgreementTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "profile"
        self.files = {src: src.encode() for src in stage.PROTECTED}

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
        return path

    def test_only_reviewed_ranges_survive(self):
        rows = [f"{i}\n".encode() for i in range(1, 96)]
        actual = stage.compose(b"".join(rows), b"new\n")
        kept = [34, 42, *range(47, 51), *range(65, 70), *range(74, 96)]
        self.assertEqual(actual.split(), [b"new"] + [str(i).encode() for i in kept])
        with self.assertRaises(stage.Drift):
            stage.compose(b"".join(rows[1:]), b"new\n")

    def test_unreviewed_intro_rejected(self):
        with patch.object(stage, "regular", return_value=b"opaque"), \
                patch.object(stage, "decrypt", return_value=b"changed\n"), \
                self.assertRaises(stage.Drift):
            stage.rebuild(b"x\n" * 95)

    def profile(self):
        for src, name in stage.PLAIN.items():
            self.write(self.home / name, self.files[src])
        self.write(self.home / "AGENTS.md", b"shared\n")
        self.write(self.home / ".claude/CLAUDE.md", b"adapter")
        self.write(self.home / ".codex-work/AGENTS.md", self.files[stage.WORK])
        for name in (".codex", ".codex-hub-personal", ".gemini"):
            root = self.home / name
            root.mkdir()
            (root / "AGENTS.md").symlink_to(self.home / "AGENTS.md")

    def verify(self):
        stage.check_home(self.home, b"shared\n", b"adapter", self.files)

    def test_all_regular_targets_fail_closed(self):
        self.profile()
        self.verify()
        for name in ("AGENTS.md", ".claude/CLAUDE.md", ".codex-work/AGENTS.md",
                     *stage.PLAIN.values()):
            with self.subTest(name=name):
                path = self.home / name
                saved = path.read_bytes()
                path.write_bytes(saved + b"edit")
                with self.assertRaises(stage.Drift):
                    self.verify()
                path.write_bytes(saved)

    def test_work_must_never_inherit_personal_profile(self):
        self.profile()
        path = self.write(self.home / ".codex-work/AGENTS.override.md", b"shared\n")
        with self.assertRaises(stage.Drift):
            self.verify()
        path.unlink()
        path = self.home / ".codex-work/AGENTS.md"
        path.unlink()
        path.symlink_to(self.home / "AGENTS.md")
        with self.assertRaises(stage.Drift):
            self.verify()

    def test_stale_override_or_disconnected_link_rejected(self):
        self.profile()
        self.write(self.home / ".agents/fleet-memory.md", b"digest")
        with patch.object(stage, "FLEET_HEADER", hashlib.sha256(b"header").hexdigest()):
            for name in (".codex", ".codex-hub-personal"):
                path = self.write(self.home / name / "AGENTS.override.md",
                                  b"header\n\nshared\n\ndigest")
            self.verify()
            saved = path.read_bytes()
            for change in (b"header", b"shared", b"digest"):
                path.write_bytes(saved.replace(change, b"other"))
                with self.assertRaises(stage.Drift):
                    self.verify()
            path.write_bytes(saved)
            entry = self.home / ".codex/AGENTS.md"
            entry.unlink()
            entry.write_bytes(b"shared\n")
            with self.assertRaises(stage.Drift):
                self.verify()

    def test_pair_binds_exact_rollback_and_both_rendered_values(self):
        old = self.write(self.root / "rollback" / stage.SOURCE, b"old")
        new = self.write(self.root / "candidate" / stage.SOURCE, b"new")
        with patch.object(stage, "render", side_effect=lambda x: x.upper()), \
                patch.object(stage, "decrypt", return_value=b"OLD"):
            self.assertEqual(stage.check_pair(self.root, b"old", b"NEW"), b"new")
            for path in (old, new):
                saved = path.read_bytes()
                path.write_bytes(saved.upper() if path == old else b"wrong")
                with self.assertRaises(stage.Drift):
                    stage.check_pair(self.root, b"old", b"NEW")
                path.write_bytes(saved)

    def test_source_drift_prevents_staging(self):
        for src, value in self.files.items():
            self.write(self.root / src, value)
        self.files[stage.SOURCE] = b"original"
        self.write(self.root / stage.SOURCE, b"edited")
        with patch.object(stage, "ROOT", self.root), \
                patch.object(stage, "pinned", side_effect=self.files.__getitem__), \
                patch.object(stage, "decrypt", return_value=b"synthetic"), \
                patch.object(stage, "rebuild", return_value=b"new"), \
                patch.object(stage, "stage") as write, \
                patch.object(sys, "argv", ["stage.py", "--stage"]):
            with self.assertRaisesRegex(stage.Drift, "agreement source"):
                stage.main()
            self.write(self.root / stage.SOURCE, b"original")
            self.write(self.root / stage.WORK, b"edited")
            with self.assertRaisesRegex(stage.Drift, "source drift"):
                stage.main()
            write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
