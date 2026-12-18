"""Compare local mix fingerprints without contacting an audio identification service."""
from itertools import combinations
import subprocess

import numpy as np

from . import video


def fingerprint(path):
    command = [video.ffmpeg(), "-v", "error", "-nostdin", "-i", str(path),
               "-map", "0:a:0", "-f", "chromaprint", "-fp_format", "raw", "pipe:1"]
    run = subprocess.run(command, capture_output=True, timeout=100,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if run.returncode or len(run.stdout) % 4:
        return None
    return np.frombuffer(run.stdout, dtype=np.uint8).reshape((-1, 4))


def compare_pair(first, second, *, max_offset=80, window=240):
    """Measure lowest bit error over a contiguous window, adjusted for short leading offsets."""
    table = np.array([i.bit_count() for i in range(256)], dtype=np.uint8)
    best = None
    for shift in range(-max_offset, max_offset + 1):
        a, b = first[max(shift, 0):], second[max(-shift, 0):]
        overlap = min(len(a), len(b))
        if overlap < window:
            continue
        distance = table[np.bitwise_xor(a[:overlap], b[:overlap])].sum(axis=1)
        totals = np.concatenate(([0], np.cumsum(distance, dtype=np.int64)))
        minimum = (totals[window:] - totals[:-window]).min()
        similarity = 1 - int(minimum) / (window * 32)
        best = similarity if best is None else max(best, similarity)
    return best


def screen(entries):
    available = [(name, fp) for name, path in entries if (fp := fingerprint(path)) is not None]
    comparisons = []
    for (first, a), (second, b) in combinations(available, 2):
        score = compare_pair(a, b)
        if score is not None:
            comparisons.append({"tracks": [first, second], "similarity": round(score, 4)})
    return {"method": "Chromaprint, best aligned contiguous approximately 30-second window",
            "scope": "local tracks in this package only", "tracks_fingerprinted": len(available),
            "pairs_compared": len(comparisons), "review_threshold": .88,
            "closest": sorted(comparisons, key=lambda pair: pair["similarity"], reverse=True)[:5],
            "review_flags": [pair for pair in comparisons if pair["similarity"] >= .88]}
