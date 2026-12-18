"""Workspace writing checks run in a disposable folder, never in the owner's real workspace."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orion.tools import Ctx
from orion.tools.workspace import BACKUPS, list_workspace, read_file, write_file


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "local_development"
        self.cfg = patch("orion.tools.workspace.config.get", return_value=str(self.root))
        self.cfg.start()
        self.ctx = Ctx("test")

    def tearDown(self):
        self.cfg.stop()
        self.temp.cleanup()

    def test_create_append_overwrite_with_backup(self):
        out = write_file(self.ctx, "TestProject/notes.md", "# Notes\nfirst")
        self.assertIn("Created", out)
        f = self.root / "TestProject" / "notes.md"
        self.assertEqual(f.read_text(encoding="utf-8"), "# Notes\nfirst")
        with self.assertRaises(RuntimeError):                       # create never replaces
            write_file(self.ctx, "TestProject/notes.md", "gone")
        write_file(self.ctx, "TestProject/notes.md", "second", "append")
        self.assertEqual(f.read_text(encoding="utf-8"), "# Notes\nfirst\nsecond")
        out = write_file(self.ctx, "TestProject/notes.md", "new text", "overwrite")
        self.assertIn("previous version", out)
        self.assertEqual(f.read_text(encoding="utf-8"), "new text")
        backups = list((self.root / BACKUPS).iterdir())
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "# Notes\nfirst\nsecond")
        self.assertIn("notes.md", read_file(self.ctx, "TestProject/notes.md"))
        listing = list_workspace(self.ctx)
        self.assertIn("TestProject/notes.md", listing)
        self.assertNotIn(BACKUPS, listing)

    def test_cannot_escape_or_write_programs(self):
        outside = Path(self.temp.name) / "outside.txt"
        for bad in ("../outside.txt", "TestProject/../../outside.txt", str(outside), "C:/Windows/x.txt",
                    "run.bat", "tool.exe", "script.ps1", "link.lnk", "NUL.txt", "bad:name.txt",
                    f"{BACKUPS}/x.txt", ""):
            with self.subTest(path=bad), self.assertRaises(RuntimeError):
                write_file(self.ctx, bad, "x")
        self.assertFalse(outside.exists())
        # an absolute path that points inside the workspace is fine
        write_file(self.ctx, str(self.root / "ok.txt"), "fine")
        self.assertTrue((self.root / "ok.txt").is_file())

    def test_links_out_of_the_workspace_are_refused(self):
        self.root.mkdir(parents=True)
        elsewhere = Path(self.temp.name) / "elsewhere"
        elsewhere.mkdir()
        try:
            os.symlink(elsewhere, self.root / "jump", target_is_directory=True)
        except OSError:
            self.skipTest("creating links needs Developer Mode or admin rights")
        with self.assertRaises(RuntimeError):
            write_file(self.ctx, "jump/escaped.txt", "x")
        self.assertFalse((elsewhere / "escaped.txt").exists())


def run_checks():
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(WorkspaceTests).run(result)
    if not result.wasSuccessful():
        raise AssertionError(str(result.failures + result.errors))
    return f"{result.testsRun} workspace checks passed (create, append, overwrite with backup, confinement, types)"
