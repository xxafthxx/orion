"""Settings panel backend: validation, config.yaml edits that keep every comment, .env edits that keep every
other line, and the rule that a stored secret never comes back out.

Run: .venv\\Scripts\\python.exe -m unittest scripts.test_settings -v
Nothing here touches the owner's config.yaml or .env: both paths point into a temporary folder.
"""
from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from orion import config, settings

REAL = (config.ROOT / "config.yaml").read_text(encoding="utf-8")


class YamlEditTests(unittest.TestCase):
    def edit(self, text, path, value):
        out = settings.set_yaml(text, path, value)
        want = yaml.safe_load(text) or {}
        settings._assign(want, path, value)
        self.assertTrue(settings._same(yaml.safe_load(out) or {}, want), f"{path}: other settings changed")
        return out

    def test_scalar_changes_keep_comments_and_every_other_line(self):
        out = self.edit(REAL, "voice.end_of_turn.pause_ms", 1500)
        old, new = REAL.splitlines(), out.splitlines()
        self.assertEqual(len(old), len(new))
        changed = [(a, b) for a, b in zip(old, new) if a != b]
        self.assertEqual(len(changed), 1)
        self.assertIn("pause_ms: 1500", changed[0][1])
        self.assertIn("# a pause this long ends a request that sounds finished", changed[0][1])
        self.assertEqual(changed[0][0].index("#"), changed[0][1].index("#"))      # the note stays in its column

    def test_every_editable_setting_round_trips_on_the_real_file(self):
        samples = {"number": lambda f: f.low, "bool": lambda f: not settings._current(f),
                   "text": lambda f: "Test value 1"}
        text = REAL
        for key, f in settings.FIELDS.items():
            value = "bm_lewis" if key == "voice.tts.voice" else "base" if key == "voice.stt.model" else \
                "some-model:7b" if key == "llm.model" else "opus" if key == "claude.model" else samples[f.kind](f)
            text = self.edit(text, key, value)
        # Comments are the documentation of the file: none may disappear, apart from a commented-out example
        # that became the real setting (claude.model).
        lost = [c for c in (line.strip() for line in REAL.splitlines() if line.strip().startswith("#"))
                if c not in text and c != "# model: opus"]
        self.assertEqual(lost, [])
        self.assertIn("  model: opus", text)

    def test_missing_keys_are_added_inside_their_group(self):
        text = ("voice:\n  tts:\n    voice: bm_george   # British\n  wake_word: orion\n  # about the end of a turn\n"
                "  end_of_turn:\n    pause_ms: 1300\n\nmarketing:\n  path: D:/x\n")
        out = self.edit(text, "voice.follow_up.after_answer_s", 20)
        out = self.edit(out, "voice.follow_up.barge_in", False)
        lines = out.splitlines()
        at = lines.index("  follow_up:")
        self.assertEqual(lines[at - 1:at + 3], ["    pause_ms: 1300", "  follow_up:", "    after_answer_s: 20",
                                                "    barge_in: false"])
        self.assertLess(at, lines.index("marketing:"))
        out = self.edit(text, "obsidian.vault", "D:/Notes")           # a whole new top-level group
        self.assertTrue(out.rstrip().endswith("obsidian:\n  vault: D:/Notes"))
        out = self.edit(REAL, "leads.business.phone", "+44 20 7946 0000")
        lines = out.splitlines()
        self.assertEqual(lines[lines.index("    website: example.com") + 1], "    phone: +44 20 7946 0000")

    def test_unset_comments_the_line_out_and_set_brings_it_back(self):
        on = self.edit(REAL, "claude.model", "sonnet")
        self.assertIn("\n  model: sonnet\n", on)
        off = self.edit(on, "claude.model", settings.UNSET)
        self.assertIn("\n  # model: sonnet\n", off)
        self.assertNotIn("model", yaml.safe_load(off)["claude"])
        self.assertEqual(self.edit(off, "claude.model", settings.UNSET), off)

    def test_awkward_strings_are_quoted_and_groups_are_refused(self):
        for value in ("true", "123", "a: b", "x #y", 'say "hi"', "trailing ", "Ünïcode ok", ""):
            out = self.edit(REAL, "owner.address", value)
            self.assertEqual(yaml.safe_load(out)["owner"]["address"], value)
        with self.assertRaises(ValueError):
            settings.set_yaml(REAL, "voice.end_of_turn", 5)
        with self.assertRaises(ValueError):
            settings.set_yaml(REAL, "leads.skip_domains", "x")

    def test_windows_line_endings_survive(self):
        out = settings.set_yaml(REAL.replace("\n", "\r\n"), "voice.tts.speed", 1.2)
        self.assertEqual(out.count("\r\n"), REAL.count("\n"))
        self.assertNotIn("\n", out.replace("\r\n", ""))


class SaveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="orion-settings-test-")
        root = Path(self.tmp.name)
        self.cfg, self.env = root / "config.yaml", root / ".env"
        self.cfg.write_text(REAL, encoding="utf-8")
        self.env.write_text("# keys for ORION\nBRAVE_API_KEY=old-brave-key\n\nOTHER_THING=keep me  # note\n",
                            encoding="utf-8")
        self.patches = [patch.dict(os.environ, {"ORION_CONFIG_FILE": str(self.cfg), "ORION_ENV_FILE": str(self.env),
                                                "BRAVE_API_KEY": "old-brave-key"}),
                        patch.object(config, "CFG", copy.deepcopy(yaml.safe_load(REAL))),
                        patch.object(settings, "_restart", []),
                        patch.object(settings, "_ollama_models", lambda: [("gemma4:12b", "gemma4:12b"), ("other:1b", "other:1b")]),
                        patch("orion.hub.hub.emit")]
        for p in self.patches:
            p.start()
        for name in ("PREVIEW_FTP_USER", "PREVIEW_FTP_PASSWORD"):
            os.environ.pop(name, None)
        settings.FIELDS["llm.model"].options = settings._ollama_models

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        settings.FIELDS["llm.model"].options = settings._ollama_models
        self.tmp.cleanup()

    def test_save_validates_writes_and_applies(self):
        r = settings.save({"voice.end_of_turn.pause_ms": 1600, "voice.follow_up.after_answer_s": 20,
                           "owner.address": "boss", "voice.stt.model": "base", "llm.model": "other:1b"})
        self.assertEqual(r["errors"], {})
        self.assertEqual({s["key"] for s in r["saved"]}, {"voice.end_of_turn.pause_ms", "voice.follow_up.after_answer_s",
                                                         "owner.address", "voice.stt.model", "llm.model"})
        self.assertEqual(config.get("voice.end_of_turn.pause_ms"), 1600)          # live at once
        self.assertEqual(config.get("owner.address"), "boss")
        self.assertEqual(r["voice"]["pause_ms"], 1600)
        self.assertEqual(r["voice"]["after_answer_s"], 20)
        self.assertEqual(r["restart"], ["Speech recognition model"])              # says what waits for a restart
        on_disk = yaml.safe_load(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["voice"]["end_of_turn"]["pause_ms"], 1600)
        self.assertEqual(on_disk["llm"]["model"], "other:1b")
        self.assertIn("# gemma4:12b fits fully on the RTX 3060", self.cfg.read_text(encoding="utf-8"))

    def test_bad_values_are_refused_one_by_one_and_good_ones_still_saved(self):
        before = self.cfg.read_text(encoding="utf-8")
        r = settings.save({"voice.end_of_turn.pause_ms": 50, "voice.tts.speed": "fast", "llm.model": "not-installed",
                           "server.host": "0.0.0.0", "leads.business.email": "nope", "owner.address": "x\ny",
                           "voice.wake_model": "yes", "leads.preview.base_url": "http://insecure.example"})
        self.assertEqual(r["saved"], [])
        self.assertEqual(len(r["errors"]), 8)
        self.assertEqual(self.cfg.read_text(encoding="utf-8"), before)
        self.assertEqual(config.get("server.host"), "127.0.0.1")
        r = settings.save({"voice.tts.speed": 9, "leads.min_opportunity": 40})
        self.assertEqual([s["key"] for s in r["saved"]], ["leads.min_opportunity"])
        self.assertIn("voice.tts.speed", r["errors"])

    def test_unchanged_values_do_not_rewrite_the_file(self):
        stamp = self.cfg.stat().st_mtime_ns
        r = settings.save({"voice.end_of_turn.pause_ms": 1300, "owner.address": "sir", "claude.model": ""})
        self.assertEqual(r["saved"], [])
        self.assertEqual(self.cfg.stat().st_mtime_ns, stamp)

    def test_snapshot_never_contains_a_secret(self):
        os.environ["PREVIEW_FTP_PASSWORD"] = "hunter2-very-secret"
        for optional in ("UNSPLASH_ACCESS_KEY", "PEXELS_API_KEY"):      # whatever the real .env holds stays out of the test
            os.environ.pop(optional, None)
        snap = settings.snapshot()
        text = repr(snap)
        self.assertNotIn("old-brave-key", text)
        self.assertNotIn("hunter2-very-secret", text)
        state = {s["name"]: s["set"] for s in snap["secrets"]}
        self.assertEqual(state, {"BRAVE_API_KEY": True, "PREVIEW_FTP_USER": False, "PREVIEW_FTP_PASSWORD": True,
                                 "UNSPLASH_ACCESS_KEY": False, "PEXELS_API_KEY": False})
        keys = {f["key"] for g in snap["groups"] for f in g["fields"]}
        self.assertEqual(keys, set(settings.FIELDS))

    def test_secret_write_keeps_other_lines_and_returns_no_value(self):
        r = settings.set_secret("BRAVE_API_KEY", "new key with spaces #and hash")
        self.assertEqual(r, {"name": "BRAVE_API_KEY", "set": True})
        self.assertEqual(config.secret("BRAVE_API_KEY"), "new key with spaces #and hash")     # live at once
        text = self.env.read_text(encoding="utf-8")
        self.assertIn("# keys for ORION", text)
        self.assertIn("OTHER_THING=keep me  # note", text)
        self.assertNotIn("old-brave-key", text)
        from dotenv import dotenv_values
        self.assertEqual(dotenv_values(self.env)["BRAVE_API_KEY"], "new key with spaces #and hash")
        self.assertEqual(dotenv_values(self.env)["OTHER_THING"], "keep me")
        r = settings.set_secret("PREVIEW_FTP_PASSWORD", "p'a\"ss\\word$1")
        self.assertEqual(dotenv_values(self.env)["PREVIEW_FTP_PASSWORD"], "p'a\"ss\\word$1")
        self.assertEqual(settings.set_secret("BRAVE_API_KEY", None), {"name": "BRAVE_API_KEY", "set": False})
        self.assertEqual(config.secret("BRAVE_API_KEY"), "")
        self.assertNotIn("BRAVE_API_KEY", self.env.read_text(encoding="utf-8"))
        self.assertIn("OTHER_THING=keep me  # note", self.env.read_text(encoding="utf-8"))

    def test_secret_rules(self):
        for name, value in (("PATH", "x"), ("ORION_TEST", "1"), ("BRAVE_API_KEY", ""), ("BRAVE_API_KEY", "a\nB=c"),
                            ("BRAVE_API_KEY", "x" * 600), ("BRAVE_API_KEY", 5)):
            with self.assertRaises(ValueError) as caught:
                settings.set_secret(name, value)
            self.assertNotIn("a\nB=c", str(caught.exception))
        self.assertIn("BRAVE_API_KEY=old-brave-key", self.env.read_text(encoding="utf-8"))

    def test_a_test_copy_never_writes_the_owners_files(self):
        with patch.dict(os.environ), patch.object(config, "TEST", True), patch.object(config, "DATA", Path(self.tmp.name)):
            os.environ.pop("ORION_CONFIG_FILE")
            os.environ.pop("ORION_ENV_FILE")
            self.assertEqual(settings.config_path().parent, Path(self.tmp.name))
            self.assertEqual(settings.env_path().parent, Path(self.tmp.name))
            self.assertNotEqual(settings.config_path(), config.ROOT / "config.yaml")
            self.assertNotEqual(settings.env_path(), config.ROOT / ".env")


def run_checks():
    result = unittest.TestResult()
    for case in (YamlEditTests, SaveTests):
        unittest.defaultTestLoader.loadTestsFromTestCase(case).run(result)
    if not result.wasSuccessful():
        raise AssertionError("\n".join(detail for _, detail in result.failures + result.errors)[-1500:])
    return f"{result.testsRun} settings checks passed (config.yaml keeps its comments, .env its other lines, secrets stay in)"


if __name__ == "__main__":
    unittest.main()
