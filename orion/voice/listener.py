"""Live microphone judgement, per HUD connection: is this frame the owner speaking, and did he say 'Orion'?

The HUD streams raw 16 kHz audio over /ws/audio while its microphone is open and asks for nothing else; this
module answers per 32 ms frame. The HUD keeps its own turn logic (push to talk, follow-up windows, unfinished
thoughts) and only swaps 'louder than the room' for these answers, so:

- capture starts on speech, not on any sound (music, fans, keyboard: Silero VAD);
- the end of a turn is the end of the OWNER's speech: once a voiceprint is enrolled, other voices (people in the
  room, TV, ORION's own voice) count as silence, so background talk no longer keeps the microphone open;
- hands-free waits for the personal wake-word model instead of transcribing every noise to look for 'Orion';
- 'Orion' while ORION is talking interrupts it (barge-in), only if the voiceprint agrees it is the owner.

Nothing here executes anything: verdicts go back to the HUD, which still transcribes and sends text as before.
"""
from __future__ import annotations

import logging
import time
from collections import deque

import numpy as np

from . import features as F

log = logging.getLogger(__name__)

SPEECH_ON, SPEECH_OFF = 0.5, 0.35      # hysteresis on Silero's probability
SPEAKER_EVERY = 0.5                    # seconds between voiceprint checks while someone speaks
SPEAKER_SPAN = 1.2                     # seconds of recent speech a check looks at (short: voices must not mix)
WAKE_MARGIN = 0.0                      # no leniency: ORION's own voice scores close to a lenient threshold
PRIOR_KEEP = 1.5                       # seconds of quiet after which the last voice verdict is forgotten
# One voiceprint of 0.6 s of speech is a noisy measurement: on the owner's own training recordings about 1 in 20
# comes out far below his threshold (a breath, a consonant). Acting on a single one made the HUD take back the
# start of his sentence and hear a pause in the middle of it. So "this is not the owner" needs two low scores in a
# row; the second opinion is asked for early.
DOUBTS_TO_REJECT = 2
SECOND_OPINION = 0.25                  # seconds until the re-check after a first low score


class _Models:
    """Shared, hot-reloaded when voice training writes new files."""

    def __init__(self) -> None:
        self.checked = 0.0
        self.stamp = None
        self.wake = None
        self.profile = None

    def refresh(self) -> None:
        if time.monotonic() - self.checked < 5:
            return
        self.checked = time.monotonic()
        from . import speaker, wakeword
        paths = (wakeword.model_path(), speaker.profile_path())
        stamp = tuple(p.stat().st_mtime if p.exists() else 0 for p in paths)
        if stamp == self.stamp:
            return
        self.stamp = stamp
        avail = F.available()
        from .. import config
        try:
            use = avail["wake_features"] and config.get("voice.wake_model", True) is not False
            self.wake = wakeword.load() if use else None
        except Exception:  # noqa: BLE001
            log.exception("Wake-word model could not be loaded; using the transcript check instead")
            self.wake = None
        try:
            self.profile = speaker.load() if avail["voiceprint"] else None
        except Exception:  # noqa: BLE001
            log.exception("Voiceprint could not be loaded; every voice counts")
            self.profile = None


MODELS = _Models()


def capabilities() -> dict:
    MODELS.refresh()
    return {"vad": F.available()["vad"], "wake_model": MODELS.wake is not None,
            "voiceprint": MODELS.profile is not None,
            "wake_stats": MODELS.wake[1] if MODELS.wake else None,
            "voice_stats": MODELS.profile[2] if MODELS.profile else None}


class Listener:
    def __init__(self) -> None:
        MODELS.refresh()
        self.vad = F.SpeechDetector()
        # Load every model now, before the HUD is told we are ready: a slow first chunk would make the HUD give
        # up on the listener and fall back to the loudness check for a while.
        if MODELS.wake is not None:
            F.wake_embeddings(np.zeros((1, F.WAKE_WINDOW), np.float32))
        if MODELS.profile is not None:
            F.voiceprint(np.zeros(F.SR, np.float32))
        self.vad(np.zeros(F.FRAME, np.float32))
        self.vad.reset()
        self.leftover = np.zeros(0, np.float32)
        # Newest audio; a window may end up to one step before 'now', so keep one step more than a window.
        self.raw = np.zeros(F.WAKE_WINDOW + F.WAKE_STEP, np.float32)
        self.since_step = 0
        self.embeddings: deque = deque(maxlen=F.WAKE_EMBEDDINGS)
        self.speech = False
        self.voiced: deque = deque(maxlen=int(SPEAKER_SPAN * F.SR / F.FRAME))  # recent speech frames
        self.since_check = 0.0
        self.similarity = None
        self.verdict = None                                 # this stretch of speech: None undecided, True owner, False other
        self.doubts = 0                                     # low scores in a row
        self.quiet = 0.0
        self.trusted = 0                                    # frames reported as the owner before a judgement
        self.prior = None                                   # last verdict, kept over short pauses
        self.wake_wait = 0

    def forget_voice(self) -> None:
        """ORION has just stopped talking (the HUD says so): whatever voice was heard until now was its own, through
        the speakers. Without this the next voice, the owner answering, was distrusted for its first 0.6 s (a short
        "yes" was never heard at all) and its voiceprint was mixed with the tail of ORION's sentence."""
        self.voiced.clear()
        self.similarity = self.verdict = self.prior = None
        self.doubts = self.trusted = 0
        self.since_check = SPEAKER_EVERY

    def feed(self, pcm16: bytes) -> dict:
        """Raw little-endian int16 audio -> verdicts for each complete 512-sample frame in it."""
        MODELS.refresh()
        audio = np.concatenate([self.leftover, np.frombuffer(pcm16, "<i2").astype(np.float32) / 32768.0])
        n = len(audio) // F.FRAME
        self.leftover = audio[n * F.FRAME:]
        probs, owner, judged, wake, retract = [], [], [], False, 0
        for i in range(n):
            frame = audio[i * F.FRAME:(i + 1) * F.FRAME]
            p = self.vad(frame)
            self.speech = p >= (SPEECH_OFF if self.speech else SPEECH_ON)
            if self.speech:
                self.quiet = 0.0
                self.voiced.append(frame)
                self.since_check += F.FRAME / F.SR
                if self.since_check >= SPEAKER_EVERY and self._check_speaker():
                    self.since_check = 0.0                  # judged; until then try again every frame
                    if self.verdict is None:                # one low score: ask again soon, keep trusting meanwhile
                        self.since_check = SPEAKER_EVERY - SECOND_OPINION
                    else:
                        if not self.verdict:
                            # The frames we let through on trust were someone else: tell the HUD to take them back.
                            retract += self.trusted
                        self.trusted = 0
            else:
                self.since_check = SPEAKER_EVERY            # check promptly when the next speech begins
                self.quiet += F.FRAME / F.SR
                if self.quiet >= 0.25 and self.voiced:      # after a short gap the next voice may be someone else
                    if self.verdict is not None:            # ...but most likely the same one: keep the verdict
                        self.prior = self.verdict
                    self.voiced.clear()
                    self.similarity = self.verdict = None
                    self.doubts = self.trusted = 0
                if self.quiet >= PRIOR_KEEP:
                    self.prior = None
            wake = self._wake_step(frame) or wake
            probs.append(round(p, 3))
            mine = self.speech and self.is_owner(use_prior=True)
            if mine and MODELS.profile is not None and self.verdict is None:
                self.trusted += 1                           # owner on trust: no voiceprint judgement yet
            owner.append(int(mine))
            # Per frame: was this owner decision backed by a voiceprint judgement (not merely on trust)?
            judged.append(int(mine and MODELS.profile is not None and self.verdict is True))
        return {"p": probs, "o": owner, "c": judged, "wake": wake, "retract": retract,
                "sim": None if self.similarity is None else round(self.similarity, 3)}

    def is_owner(self, use_prior: bool = False) -> bool:
        if MODELS.profile is None:
            return True                       # no voiceprint enrolled: every voice counts
        if self.verdict is None:
            # Not judged yet (too little speech, or one low score awaiting its second opinion): a voice just
            # heard (short pause) is presumed to continue; otherwise assume the owner and retract if the
            # judgement disagrees.
            return self.prior if use_prior and self.prior is not None else True
        return self.verdict

    def _measure(self) -> float | None:
        """Similarity of the recent speech to the owner's voiceprint; None when there is too little speech yet."""
        if MODELS.profile is None or len(self.voiced) * F.FRAME < F.SR * 0.6:
            return None
        vp = F.voiceprint(np.concatenate(list(self.voiced)))
        if vp is None:
            return None
        self.similarity = float(vp @ MODELS.profile[0])
        return self.similarity

    def _check_speaker(self) -> bool:
        """Judge the current stretch of speech; False when there is too little speech yet."""
        sim = self._measure()
        if sim is None:
            return False
        if sim >= MODELS.profile[1]:
            self.verdict, self.doubts = True, 0
        else:
            self.doubts += 1
            if self.doubts >= DOUBTS_TO_REJECT:
                self.verdict = False
        return True

    def _wake_step(self, frame: np.ndarray) -> bool:
        self.raw = np.concatenate([self.raw[len(frame):], frame])
        self.since_step += len(frame)
        if MODELS.wake is None or self.since_step < F.WAKE_STEP:
            return False
        fired = False
        while self.since_step >= F.WAKE_STEP:
            self.since_step -= F.WAKE_STEP
            # The window ends since_step samples before 'now', matching the offline 80 ms grid.
            end = len(self.raw) - self.since_step
            window = self.raw[max(0, end - F.WAKE_WINDOW):end]
            window = np.pad(window, (F.WAKE_WINDOW - len(window), 0))
            self.embeddings.append(F.wake_embeddings(window[None])[0])
            if self.wake_wait:
                self.wake_wait -= 1
                continue
            emb = list(self.embeddings)
            emb = [emb[0]] * (F.WAKE_EMBEDDINGS - len(emb)) + emb
            model = MODELS.wake[0]
            if float(model(np.concatenate(emb)[None])[0]) >= model.threshold:
                self.wake_wait = 19                         # ~1.5 s refractory
                if MODELS.profile is not None:
                    # The wake word is judged on this one measurement, strictly (no second opinion): ORION's own
                    # voice saying "Orion" through the speakers must never wake it.
                    sim = self._measure()
                    mine = (self.prior is not False) if sim is None else sim >= MODELS.profile[1] - WAKE_MARGIN
                    if not mine:
                        log.info("Wake word from another voice ignored (similarity %.2f)", sim or 0)
                        continue
                fired = True
        return fired
