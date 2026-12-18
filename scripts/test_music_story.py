"""The playlist's words follow what the owner asked (13 Dec 2026): one story, an opening, dialogue or none; his line
count and speaker are exact; a story ends on the last track with its bottom line; feelings answer each other.

Run: .venv\\Scripts\\python.exe scripts\\test_music_story.py      (no model, no voices: the rules only)
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orion import music_story as story  # noqa: E402

MAN = {"id": "det", "character": "The Detective", "direction": "dry", "provenance": {"designed_from": "A tired man"}}
WOMAN = {"id": "lady", "character": "The Lady", "direction": "cool", "provenance": {"designed_from": "A woman in her thirties"}}
HOST = {"id": "host", "character": "The Host", "direction": "warm", "provenance": {"designed_from": "A man in his fifties"}}


def line(voice, text="Sit down and tell me why.", intensity=.5):
    return {"voice": voice, "text": text, "emotion": "dry", "intensity": intensity, "pause_after": .4}


class Asked(unittest.TestCase):
    def test_his_words_choose_the_form(self):
        cases = {
            "Include an introductory line spoken by a man in an old-school crime movie voice": "opening",
            "a noir playlist that tells one story about a stolen ledger": "story",
            "jazz playlist with dialogues between the tracks": "dialogue",
            "lo-fi playlist, no dialogue please": "none",
            "just the music, 6 tracks": "none",
            "instrumental only noir": "none",
            "only an opening scene, nothing after": "opening",
        }
        for brief, mode in cases.items():
            self.assertEqual(story.mode_of(brief), mode, brief)

    def test_nothing_said_uses_the_default(self):
        with patch.object(story.config, "get", return_value="story"):
            self.assertEqual(story.mode_of("bossa nova lounge playlist, 8 tracks"), "story")

    def test_his_line_count_and_speaker_are_read(self):
        self.assertEqual(story.limits_of("an introductory line spoken by a man in an old crime movie voice"),
                         {"opening_lines": 1, "speaker": "man"})
        self.assertEqual(story.limits_of("only an opening with a woman's voice"), {"speaker": "woman"})
        self.assertEqual(story.limits_of("a noir playlist about a ledger"), {})

    def test_who_is_a_man_or_a_woman(self):
        self.assertEqual([story.gender(row) for row in (MAN, WOMAN, HOST)], ["man", "woman", "man"])

    def test_a_story_ends_on_the_last_track_and_beats_spread(self):
        self.assertEqual(story.slots(6, "story"), [2, 4, 5, 6])
        self.assertEqual(story.slots(12, "story"), [4, 6, 9, 12])
        self.assertEqual(story.slots(6, "opening"), [])
        self.assertEqual(story.slots(6, "none"), [])

    def test_dialogue_falls_where_last_light_had_it(self):
        # the reference playlist (14 Dec 2026, the owner's best): exchanges at the start and at tracks 5 and 10 of 12.
        self.assertEqual(story.slots(12, "dialogue"), [5, 10])
        self.assertEqual(story.slots(2, "dialogue"), [2])
        self.assertEqual(story.slots(6, "dialogue"), [3, 5])


class Checked(unittest.TestCase):
    cast = [MAN, WOMAN]

    def check(self, script, mode="story", tracks=(2, 4, 6), limits=None, narrator=None):
        return story.check(script, mode, list(tracks), limits or {}, self.cast, narrator)

    def test_one_line_from_a_man_means_exactly_that(self):
        limits = {"opening_lines": 1, "speaker": "man"}
        self.check({"opening": [line("det")]}, "opening", (), limits)
        with self.assertRaisesRegex(ValueError, "exactly 1"):
            self.check({"opening": [line("det"), line("lady")]}, "opening", (), limits)
        with self.assertRaisesRegex(ValueError, "spoken by a man"):
            self.check({"opening": [line("lady")]}, "opening", (), limits)

    def test_a_story_must_end_on_the_last_track_with_a_bottom_line(self):
        good = {"bottom_line": "He takes the money.", "opening": [line("det", intensity=.4)],
                "beats": [{"track": 4, "lines": [line("lady", intensity=.7)]},
                          {"track": 6, "lines": [line("det", intensity=.3)]}]}
        opening, beats = self.check(good)
        self.assertEqual([beat["track"] for beat in beats], [4, 6])
        with self.assertRaisesRegex(ValueError, "ends with a beat at track 6"):
            self.check({**good, "beats": good["beats"][:1]})
        with self.assertRaisesRegex(ValueError, "bottom line"):
            self.check({**good, "bottom_line": ""})

    def test_feelings_must_move(self):
        flat = {"bottom_line": "x", "opening": [line("det"), line("lady")],
                "beats": [{"track": 4, "lines": [line("det")]}, {"track": 6, "lines": [line("lady")]}]}
        with self.assertRaisesRegex(ValueError, "same intensity"):
            self.check(flat)

    def test_the_narrator_only_opens(self):
        script = {"bottom_line": "x", "opening": [line("host", "Nineteen forty-eight. A hotel above the docks.", .3),
                                                  line("det", intensity=.6)],
                  "beats": [{"track": 6, "lines": [line("lady", intensity=.4)]}]}
        self.check(script, tracks=(6,), narrator=HOST)
        with self.assertRaisesRegex(ValueError, "narrator"):
            self.check({**script, "opening": list(reversed(script["opening"]))}, tracks=(6,), narrator=HOST)
        with self.assertRaisesRegex(ValueError, "no narrator"):
            self.check({**script, "beats": [{"track": 6, "lines": [line("host", intensity=.2)]}]}, tracks=(6,),
                       narrator=HOST)

    def test_long_lines_and_strangers_are_refused(self):
        with self.assertRaises(ValueError):
            self.check({"opening": [line("det", " ".join(["word"] * 20))]}, "opening", ())
        with self.assertRaises(ValueError):
            self.check({"opening": [line("someone")]}, "opening", ())

    def test_an_exchange_is_two_lines_asker_first(self):
        # The dialogue form: the asker says something, the answerer answers; one exchange at every given track.
        good = {"bottom_line": "He stayed for the company.", "opening": [line("det"), line("lady")],
                "beats": [{"track": 2, "lines": [line("det"), line("lady")]}]}
        opening, beats = story.check_exchanges(good, [2], self.cast)
        self.assertEqual([row["voice"] for row in opening], ["det", "lady"])
        self.assertEqual([beat["track"] for beat in beats], [2])
        with self.assertRaisesRegex(ValueError, "exactly two lines"):
            story.check_exchanges({**good, "opening": [line("lady"), line("det")]}, [2], self.cast)
        with self.assertRaisesRegex(ValueError, "exactly two lines"):
            story.check_exchanges({**good, "opening": [line("det")]}, [2], self.cast)
        with self.assertRaisesRegex(ValueError, "each of these tracks"):
            story.check_exchanges({**good, "beats": []}, [2], self.cast)
        # gemma, 14 Dec 2026: the opening, then one more at track 1 and the ending at 2: the code places them
        extra = {**good, "beats": [{"track": 1, "lines": [line("det", "Is the name right?"), line("lady")]},
                                   {"track": 2, "lines": [line("det"), line("lady", "She got the treatment.")]}]}
        _, beats = story.check_exchanges(extra, [2], self.cast)
        self.assertEqual([(beat["track"], beat["lines"][1]["text"]) for beat in beats], [(2, "She got the treatment.")])
        with self.assertRaisesRegex(ValueError, "bottom line"):
            story.check_exchanges({**good, "bottom_line": ""}, [2], self.cast)

    def test_the_writer_is_told_against_the_owners_complaints(self):
        # "I also dont like the response about owing the night a page" (14 Dec 2026).
        self.assertIn("owes the night a page", story.EXCHANGES)
        self.assertNotIn("ambience", story.EXCHANGES)

    def test_no_dialogue_writes_nothing(self):
        self.assertEqual(story.write("no dialogue", count=6), {"mode": "none", "scene": None, "dialogue": []})


if __name__ == "__main__":
    unittest.main(verbosity=2)
