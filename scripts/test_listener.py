"""Listener regressions with real models on synthetic audio (Kokoro speech, generated noise); no microphone.

Checks what the owner asked for: background noise does not keep a turn open, another voice counts as silence once a
voiceprint exists, the wake word fires on 'Orion' and not on ordinary speech, uploads are validated, and the audio
socket refuses unauthenticated callers.
"""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from orion import config
from orion.voice import features as F

_kokoro = None


def say(text, voice="am_adam", speed=1.0):
    global _kokoro
    if _kokoro is None:
        from kokoro_onnx import Kokoro
        _kokoro = Kokoro(str(config.MODELS / "kokoro-v1.0.onnx"), str(config.MODELS / "voices-v1.0.bin"))
    s, sr = _kokoro.create(text, voice=voice, speed=speed, lang="en-gb" if voice[0] == "b" else "en-us")
    return F.resample(s, sr)


def pcm(audio):
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()


def run(listener, audio):
    """Feed in 2048-sample chunks like the HUD; returns per-frame (p, owner) arrays and wake count."""
    p, o, wakes = [], [], 0
    data = pcm(audio)
    for i in range(0, len(data), 4096):
        v = listener.feed(data[i:i + 4096])
        p += v["p"]
        o += v["o"]
        wakes += int(v["wake"])
    return np.array(p), np.array(o), wakes


def retracted(listener, audio):
    """Frames the listener first reported as the owner and then took back (another voice, once judged)."""
    data, total = pcm(audio), 0
    for i in range(0, len(data), 4096):
        total += listener.feed(data[i:i + 4096])["retract"]
    return total


def fan(seconds, level=0.05, seed=1):
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(int(F.SR * seconds))
    spec = np.fft.rfft(white) / np.sqrt(np.arange(len(white) // 2 + 1) + 1)
    x = np.fft.irfft(spec, len(white))
    return (x / np.abs(x).max() * level).astype(np.float32)


class ListenerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(F.available().values()):
            raise unittest.SkipTest("voice models not installed")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name)
        cls.patch = patch.object(config, "DATA", cls.data)       # no owner models or recordings involved
        cls.patch.start()
        from orion.voice import listener
        listener.MODELS.checked = 0
        listener.MODELS.stamp = None

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.tmp.cleanup()

    def fresh(self):
        from orion.voice import listener
        listener.MODELS.checked = 0
        return listener.Listener()

    def test_loud_fan_noise_does_not_keep_the_turn_open(self):
        speech = say("Open Chrome and play some music please.")
        noise = fan(4.0, level=0.08)
        audio = noise.copy()
        audio[F.SR // 2:F.SR // 2 + len(speech)] += speech
        p, owner, _ = run(self.fresh(), audio)
        end = (F.SR // 2 + len(speech)) // F.FRAME
        self.assertGreater(owner[:end].sum(), 0.6 * len(speech) / F.FRAME * 0.8)
        # Within 0.5 s of the last word nothing counts as speech, although the fan is as loud as before.
        self.assertEqual(int(owner[end + 16:].sum()), 0)
        rms = np.sqrt(np.mean(noise[-F.SR:] ** 2))
        self.assertGreater(rms, 0.011 * 1.0)        # loud enough that the old loudness rule would keep listening

    def test_other_voice_counts_as_silence_after_enrolment(self):
        from orion.voice import speaker
        mine = [say(t, "am_adam") for t in ("I need to finish the website by Friday.", "Remind me to call the bank.",
                                            "The weather looks good today.", "Play some relaxing music.")]
        others = [say("This is a completely different person talking.", v) for v in ("bf_emma", "af_heart", "bm_george")]
        stats = speaker.enroll(mine, others)
        self.assertIsNotNone(stats)
        self.assertEqual(stats["impostors_accepted"], 0.0)
        me = say("Can you open the marketing dashboard?", "am_adam")
        tv = say("And now the evening news with the latest headlines from around the world.", "bf_isabella")
        gap = np.zeros(int(0.8 * F.SR), np.float32)
        audio = np.concatenate([me, gap, tv])
        _, owner, _ = run(self.fresh(), audio)
        tv_start = (len(me) + len(gap)) // F.FRAME
        self.assertGreater(owner[:len(me) // F.FRAME].mean(), 0.6)
        # The other voice may count for at most its first ~0.9 s: until two voiceprints in a row say "not him"
        # (one alone is too often wrong about the owner). Those frames are then taken back from the HUD.
        self.assertLessEqual(int(owner[tv_start:].sum()), 30)
        self.assertGreaterEqual(retracted(self.fresh(), audio), int(owner[tv_start:].sum()))
        # Short phrases (lyrics, interjections) used to stay 'not judged yet' and count as the owner (~70%).
        chatter = [x for t in ("Look at me.", "Okay.", "It's on the roof.", "Look at me.", "Don't listen.")
                   for x in (say(t, "bf_emma"), np.zeros(int(0.4 * F.SR), np.float32))]
        _, owner, _ = run(self.fresh(), np.concatenate([me, gap] + chatter))
        self.assertLessEqual(int(owner[(len(me) + len(gap)) // F.FRAME:].sum()), 30)
        # ORION's own voice, then the owner answering 0.3 s later. Unless the HUD says ORION has stopped
        # (forget_voice), his first 0.6 s is distrusted because "another voice was just speaking".
        orion = say("How can I help you further with finding those clients?", "bm_george") * 0.5
        answer = np.concatenate([np.zeros(int(0.3 * F.SR), np.float32), say("Yes, please do that.", "am_adam")])
        late = []
        for told in (False, True):
            ear = self.fresh()
            run(ear, orion)
            if told:
                ear.forget_voice()
            p, owner, _ = run(ear, answer)
            late.append(int(np.argmax(owner > 0)) - int(np.argmax(p >= 0.5)))
        self.assertGreaterEqual(late[0], 12)       # distrusted for about half a second
        self.assertLessEqual(late[1], 1)           # heard from his first word
        # The whole-utterance check before anything is sent.
        def wav(audio):
            buf = io.BytesIO()
            import soundfile as sf
            sf.write(buf, audio, F.SR, format="WAV")
            return buf.getvalue()
        self.assertEqual(speaker.judge(wav(np.concatenate(chatter)))["voice"], "other")
        self.assertEqual(speaker.judge(wav(say("Please open the marketing dashboard for me.", "am_adam")))["voice"],
                         "owner")
        self.assertEqual(speaker.judge(wav(say("Yes.", "bf_emma")))["voice"], "unknown")   # too short to judge
        speaker.profile_path().unlink()

    def test_one_low_voice_score_does_not_reject_the_owner(self):
        """On the owner's own recordings about 1 voiceprint in 20 of a short stretch scores far below his threshold.
        Acting on one took back the start of his sentence; now it takes two in a row."""
        from orion.voice import listener, speaker
        mine = [say(t, "am_adam") for t in ("I need to finish the website by Friday.", "Remind me to call the bank.",
                                            "The weather looks good today.", "Play some relaxing music.")]
        speaker.enroll(mine, [say("This is a completely different person talking.", v) for v in ("bf_emma", "af_heart")])
        speech = say("Can you remove all of the leads we have up until now so we can generate new ones?", "am_adam")
        real = listener.Listener._measure
        try:
            for scores, rejected in (([0.01], False), ([0.01, 0.02], True), ([0.9, 0.01, 0.9, 0.01], False)):
                def scripted(scores=scores):
                    calls = []

                    def measure(self):
                        sim = real(self)
                        if sim is None:
                            return None
                        calls.append(sim)
                        if len(calls) <= len(scores):                 # the first judgements come out as scripted
                            self.similarity = scores[len(calls) - 1]
                        return self.similarity
                    return measure
                listener.Listener._measure = scripted()
                p, owner, _ = run(self.fresh(), speech)
                listener.Listener._measure = scripted()
                taken_back = retracted(self.fresh(), speech)
                if rejected:
                    self.assertGreater(taken_back, 0)
                else:
                    self.assertEqual(taken_back, 0, f"scores {scores}: his words were taken back")
                    self.assertGreaterEqual(int(owner.sum()), int((p >= 0.5).sum()) - 2)
        finally:
            listener.Listener._measure = real
            speaker.profile_path().unlink()

    def test_short_answers_are_kept_when_an_answer_is_expected(self):
        from orion.voice import stt
        for said in ("Okay.", "OK", "Thank you.", "Bye.", "So..."):
            self.assertEqual(stt.clean(said), "")                     # alone, these are Whisper's inventions
            self.assertEqual(stt.clean(said, answer=True), said)      # after ORION spoke, they are his answer
        for junk in ("Thanks for watching!", "Subtitles by the Amara.org community", "you", "..."):
            self.assertEqual(stt.clean(junk, answer=True), "")
        self.assertEqual(stt.clean("Open Chrome."), "Open Chrome.")

    def test_wake_word_fires_on_orion_not_on_speech(self):
        from orion.voice import wakeword
        real = Path(config.ROOT / "data" / "voice" / "wake.npz")
        if not real.exists():
            self.skipTest("no trained wake-word model on this PC yet")
        (self.data / "voice").mkdir(exist_ok=True)
        (self.data / "voice" / "wake.npz").write_bytes(real.read_bytes())
        try:
            model = wakeword.load()[0]
            live_hits = offline_hits = 0
            for v in ("am_adam", "bf_emma", "af_heart") + tuple(sorted(wakeword.HELD_OUT)[:5]):
                audio = np.concatenate([fan(0.8, 0.01), say("Orion.", v), fan(1.2, 0.01)])
                live = run(self.fresh(), audio)[2] > 0
                heard = (np.clip(audio, -1, 1) * 32767).astype("<i2").astype(np.float32) / 32768
                offline = float(model(F.stacks(F.clip_embeddings(heard)[1:])).max()) >= model.threshold
                live_hits, offline_hits = live_hits + live, offline_hits + offline
                # The live stream must judge exactly like the training features (no grid or batching drift).
                self.assertEqual(live, offline, v)
            self.assertGreaterEqual(live_hits, 3)
            chatter = np.concatenate([say(t, v) for t, v in (("Onion soup is on the menu tonight.", "bf_isabella"),
                                                              ("Ryan called about the meeting in Oregon.", "am_michael"),
                                                              ("I am here, sir. How can I help you today?", "bm_george"))])
            self.assertEqual(run(self.fresh(), chatter)[2], 0)
        finally:
            (self.data / "voice" / "wake.npz").unlink()


class UploadAndSocketTests(unittest.TestCase):
    def test_sample_validation(self):
        import soundfile as sf
        from orion.voice import training
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "DATA", Path(tmp)):
            buf = io.BytesIO()
            sf.write(buf, (np.sin(np.arange(16000) / 5) * 0.3).astype(np.float32), 16000, format="WAV")
            self.assertEqual(training.save("wake", buf.getvalue())["wake"], 1)
            for kind, body in (("other", buf.getvalue()), ("wake", b"not audio")):
                with self.assertRaises(ValueError):
                    training.save(kind, body)
            silent = io.BytesIO()
            sf.write(silent, np.zeros(16000, np.float32), 16000, format="WAV")
            with self.assertRaises(ValueError):
                training.save("wake", silent.getvalue())
            with self.assertRaises(ValueError):
                training.start()                       # too few recordings

    def test_audio_socket_requires_a_session(self):
        from fastapi.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect
        from orion import security, server
        origin = f"http://{security.expected_host()}"
        client = TestClient(server.app, base_url=origin, client=("127.0.0.1", 54321))
        try:
            with self.assertRaises(WebSocketDisconnect) as ctx:
                with client.websocket_connect("/ws/audio", headers={"Origin": origin}):
                    pass
            self.assertEqual(ctx.exception.code, 1008)
            # With a session: audio is judged, the one allowed marker is accepted, any other text closes the socket.
            client.post("/api/session", headers={"Origin": origin, "X-ORION-Setup": security.access_key()})
            cookie = {"Origin": origin, "Host": security.expected_host(),
                      "Cookie": f"{security.COOKIE_NAME}={client.cookies.get(security.COOKIE_NAME)}"}
            with client.websocket_connect("/ws/audio", headers=cookie) as ws:
                self.assertTrue(ws.receive_json()["marks"])
                ws.send_text("orion-stopped")
                ws.send_bytes(bytes(4096))
                self.assertEqual(len(ws.receive_json()["p"]), 4)
                ws.send_text("run this")
                with self.assertRaises(WebSocketDisconnect) as ctx:
                    ws.receive_json()
                self.assertEqual(ctx.exception.code, 1008)
        finally:
            client.close()


def run_checks():
    result = unittest.TestResult()
    for case in (ListenerTests, UploadAndSocketTests):
        unittest.defaultTestLoader.loadTestsFromTestCase(case).run(result)
    if not result.wasSuccessful():
        raise AssertionError("\n".join(detail for _, detail in result.failures + result.errors))
    skipped = f", {len(result.skipped)} skipped ({result.skipped[0][1]})" if result.skipped else ""
    return f"{result.testsRun - len(result.skipped)} listener checks passed{skipped}"


if __name__ == "__main__":
    print(run_checks())
