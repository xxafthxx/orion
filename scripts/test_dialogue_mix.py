"""A track with an opening scene (voices + ambience) must keep its exact length through the dialogue mix.

On 13 Dec 2026 the jazz noir playlist stopped at render: "Track 1 changed duration during dialogue mixing: 99.948s
versus 100.000s". The ducked bed mixed with an ambience layer ended ~50 ms early in ffmpeg; `mix_segment` now pads
and cuts to the track's own sample count. Builds its own sounds with ffmpeg; touches nothing in data/.

Run: .venv\\Scripts\\python.exe scripts\\test_dialogue_mix.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import soundfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orion import music_package, music_release_media as media, video  # noqa: E402


def make(source: str, out: Path) -> None:
    subprocess.run([video.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", source,
                    str(out)], check=True)


class SceneMix(unittest.TestCase):
    def test_voices_and_ambience_keep_the_track_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            make("sine=f=220:d=100:sample_rate=48000", d / "mono.wav")
            subprocess.run([video.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(d / "mono.wav"),
                            "-ac", "2", str(d / "segment-0.flac")], check=True)
            for i, (f, s) in enumerate([(300, 1.92), (450, 1.68), (520, 3.04)], 1):
                make(f"sine=f={f}:d={s}:sample_rate=24000", d / f"dialogue-0{i}.wav")
            media.render_ambience("rain", 12.12, d, "ambience-01.wav", music_package.run)
            cues = [{"offset": 1.8, "duration": 1.92, "stem": "dialogue-01.wav", "processing": "cinematic"},
                    {"offset": 4.02, "duration": 1.68, "stem": "dialogue-02.wav", "processing": "cinematic"},
                    {"offset": 5.88, "duration": 3.04, "stem": "dialogue-03.wav", "processing": "cinematic"},
                    {"offset": 0.6, "duration": 12.12, "stem": "ambience-01.wav", "ambience": "rain",
                     "processing": "natural"}]
            for name, part in (("scene", cues), ("voices", cues[:3]), ("ambience", cues[3:])):
                media.mix_segment("segment-0.flac", f"mixed-{name}.flac", part, 0.0, d, music_package.run)
                self.assertEqual(soundfile.info(d / f"mixed-{name}.flac").frames,
                                 soundfile.info(d / "segment-0.flac").frames, name)

    def test_last_light_voices_sit_low_and_the_band_ducks_deep(self):
        # The the reference playlist mix (14 Dec 2026): voices ~9 dB under the track, the band down ~15 dB under them.
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            make("sine=f=220:d=20:sample_rate=48000", d / "mono.wav")
            subprocess.run([video.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(d / "mono.wav"),
                            "-ac", "2", str(d / "segment-0.flac")], check=True)
            make("sine=f=400:d=2:sample_rate=24000", d / "dialogue-01.wav")
            calls = []

            def run(args, directory, stage):
                calls.append(" ".join(args))
                music_package.run(args, directory, stage)

            cue = {"offset": 2.0, "duration": 2.0, "stem": "dialogue-01.wav", "processing": "classic"}
            media.mix_segment("segment-0.flac", "mixed.flac", [cue], 0.0, d, run)
            self.assertIn(media.MIXES["classic"][1], calls[-1])
            self.assertEqual(soundfile.info(d / "mixed.flac").frames, soundfile.info(d / "segment-0.flac").frames)
            self.assertLess(media.MIXES["classic"][0], music_package.TRACK_LUFS - 6)


class AlbumSound(unittest.TestCase):
    def test_the_master_is_last_lights_by_default(self):
        self.assertTrue(music_package.classic())
    """13 Dec 2026: "not crisp", "transitions between the tracks has to be better"."""

    def test_a_silent_tail_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tail.flac"
            make("sine=f=330:d=30:sample_rate=48000,apad=pad_dur=8", out)
            self.assertAlmostEqual(music_package.music_ends(out), 31.0, delta=.3)    # 30 s of music + 1 s kept

    def test_tracks_overlap_without_dead_air(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for i, f in enumerate((220, 330, 440)):
                subprocess.run([video.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                                f"sine=f={f}:d=20:sample_rate=48000", "-ac", "2", str(d / f"s{i}.flac")], check=True)
            music_package.run(["-nostdin", "-i", "s0.flac", "-i", "s1.flac", "-i", "s2.flac", "-filter_complex",
                               music_package.crossfade_graph(3) + "[out]", "-map", "[out]", "album.flac"], d, "test")
            starts, total = music_package.joined([20, 20, 20])
            self.assertEqual(starts, [0, 20 - music_package.CROSSFADE, 40 - 2 * music_package.CROSSFADE])
            audio, rate = soundfile.read(d / "album.flac")
            self.assertAlmostEqual(len(audio) / rate, total, delta=.02)
            quietest = min(abs(audio[i:i + rate // 10]).max() for i in range(0, len(audio) - rate // 10, rate // 10))
            self.assertGreater(quietest, .125 / 2)       # the tone is 1/8 full scale; a gap would read ~0

    def test_a_dark_boomy_track_is_brightened_and_its_bass_cut(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dark.flac"
            make("anoisesrc=d=20:c=brown:r=48000:a=0.3", out)                           # -6 dB/octave: dull, heavy
            moves = dict(music_package.tone_correction(out))
            self.assertGreater(moves[5000], 2)
            self.assertGreater(moves[10000], 2)
            # brightened, but never more than TOP_BOOST up there: a bigger lift raises ACE-Step's hiss (14 Dec 2026)
            self.assertTrue(all(g <= music_package.TOP_BOOST[1] for c, g in moves.items() if c >= music_package.TOP_BOOST[0]))
            self.assertLess(moves[80], 0)
            self.assertTrue(all(music_package.TONE_LIMITS[0] <= g <= music_package.TONE_LIMITS[1]
                                for g in moves.values()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
