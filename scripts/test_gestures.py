"""Gesture tags in ORION's replies (orion/gestures.py): taken out of what is shown and spoken, kept as timed cues.

    .venv\Scripts\python.exe -m scripts.test_gestures
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orion import gestures  # noqa: E402
from orion.brain import clean_for_speech  # noqa: E402

CASES = [
    # (reply as the model writes it, text shown and spoken, [(clip, at)])
    ("[wave] Good evening, sir. Today I want to show you [present] how a rainbow forms.",
     "Good evening, sir. Today I want to show you how a rainbow forms.", [("greeting", 0.0), ("present-to-side", 0.672)]),
    ("[count] First, light enters the drop.", "First, light enters the drop.", [("present-happy-hand", 0.0)]),
    ("It's all about momentum, sir. [salute]", "It's all about momentum, sir.", [("salute", 1.0)]),
    ("[thumbs up] Done, and [Thumbs-Up] again.", "Done, and again.", [("agreeing", 0.0), ("agreeing", 0.56)]),
    ("*Stretches arms* To start, I view your PC as one system.", "To start, I view your PC as one system.", [("arm-stretching", 0.0)]),
    ("*Types on tablet* For instance, a new client.", "For instance, a new client.", []),
    ("(laughs) That was funny.", "That was funny.", []),                    # retired: removed, plays nothing
    ("The array [0] holds [the first item] and I flew to (Mars).", "The array [0] holds [the first item] and I flew to (Mars).", []),
    ("[lean in] Here it is.", "Here it is.", [("talking-asking", 0.0)]),
    ("[sparkle] Look.", "Look.", []),
    ("No cues here at all.", "No cues here at all.", []),
]


def main() -> int:
    bad = 0
    for raw, want_text, want_cues in CASES:
        words, cues = gestures.for_speech(raw, clean_for_speech)
        shown = gestures.strip(raw)
        got = [(c["clip"], c["at"]) for c in cues]
        ok = shown == want_text and words == clean_for_speech(want_text) and len(got) == len(want_cues) and all(
            g[0] == w[0] and abs(g[1] - w[1]) < 0.03 for g, w in zip(got, want_cues))
        bad += not ok
        print(f"{'PASS' if ok else 'FAIL'} {raw!r} -> {shown!r} {got}")
    # every gesture the prompt offers plays a clip that exists
    root = Path(__file__).resolve().parent.parent / "ui" / "assets" / "clips"
    missing = [f"{tag} -> {clip}" for tag, clip in gestures.CUES.items()
               if clip and not ((root / f"{clip}.json").exists() or (root / "library" / f"{clip}.json").exists())]
    bad += bool(missing)
    print(f"{'PASS' if not missing else 'FAIL'} every tag's clip exists ({len(gestures.CUES)} tags){': missing ' + ', '.join(missing) if missing else ''}")
    import re
    from orion.brain import system_prompt
    tags = set(re.findall(r"\[([a-z ]+)\]", system_prompt().split("Tags, by meaning:")[1].split("Tags are never")[0]))
    unknown = sorted(t for t in tags if not gestures.CUES.get(t))
    bad += bool(unknown)
    print(f"{'PASS' if not unknown else 'FAIL'} every tag the prompt offers plays a clip ({len(tags)}){': ' + ', '.join(unknown) if unknown else ''}")
    retired = {"excited", "counting-to-five", "explaining-emphasis", "pointing-gesture", "thumbs-up", "lets-go", "reaching-out",
               "laughing", "telling-secret", "disappointed"}
    used = sorted(set(gestures.CUES.values()) & retired)
    bad += bool(used)
    print(f"{'PASS' if not used else 'FAIL'} no retired clip is played{': ' + ', '.join(used) if used else ''}")
    print("ALL GESTURE CHECKS PASSED" if not bad else f"{bad} GESTURE CHECK(S) FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
