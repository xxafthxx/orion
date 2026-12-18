"""Project setup checks use disposable workspaces, never client files."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orion.tools import Ctx
from orion.tools.projects import initialize_project


class ProjectTests(unittest.TestCase):
    def test_setup_and_repeat_preserve_edits(self):
        with tempfile.TemporaryDirectory() as temp, patch("orion.tools.projects.config.get", return_value=temp):
            result = initialize_project(Ctx("test"), "Website", "Acme", "A fast accessible site")
            project = Path(result["path"])
            self.assertEqual(project, Path(temp) / "Acme" / "Website")
            self.assertEqual(len(result["created_files"]), 4)
            self.assertIn("A fast accessible site", (project / "brief/project-brief.md").read_text())
            notes = project / "admin/notes.md"
            notes.write_text("Client's own notes")
            again = initialize_project(Ctx("test"), "Website", "Acme", "Different brief")
            self.assertEqual(again["created_files"], [])
            self.assertEqual(notes.read_text(), "Client's own notes")
            self.assertTrue((project / "src").is_dir())

    def test_invalid_names_and_conflicts(self):
        with tempfile.TemporaryDirectory() as temp, patch("orion.tools.projects.config.get", return_value=temp):
            for name in ("", "..", "../escape", "C:\\escape", "NUL.txt", "bad:name"):
                with self.subTest(name=name), self.assertRaises(RuntimeError):
                    initialize_project(Ctx("test"), name)
            self.assertEqual(list(Path(temp).iterdir()), [])
            (Path(temp) / "Acme").write_text("keep")
            with self.assertRaises(RuntimeError):
                initialize_project(Ctx("test"), "Acme")
            self.assertEqual((Path(temp) / "Acme").read_text(), "keep")


def run_checks():
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(ProjectTests).run(result)
    if not result.wasSuccessful():
        raise AssertionError(str(result.failures + result.errors))
    return f"{result.testsRun} project setup checks passed (creation, preservation, invalid paths and conflicts)"
