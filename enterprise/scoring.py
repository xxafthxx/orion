"""How an opportunity is scored, and why a confident story cannot outrank a measured one.

Ten criteria, each 0-5, weighted (config.yaml). Three rules keep the number honest:

1. Evidence or a cap. A criterion scored above `unsupported_cap` must name evidence items graded A, B or C that
   support it. Without them it is cut to the cap, and the cut is shown.
2. Grade D never lifts anything. Influencer income claims, "estimated revenue" tools, projections and model output
   are stored (grade D) but do not count as support. Demand and monetization need real signals.
3. Confidence discounts the total. Each criterion takes the best grade under it (A 1.0, B 0.8, C 0.5, none 0.2);
   the weighted mean is the confidence, and the ranking uses score x (0.5 + 0.5 x confidence). An idea resting on
   anecdotes can reach at most three quarters of what the same idea would with measurements.

Evidence that counts against the opportunity (stance -1) is never dropped: it is listed beside the score, and the
challenger is expected to use it.
"""
from __future__ import annotations

from .settings import cfg

CRITERIA = ["demand", "monetization", "competition", "differentiation", "time_to_revenue", "capital", "automation",
            "feasibility", "scalability", "risk"]
RANK = {"A": 4, "B": 3, "C": 2, "D": 1}


def compute(scores: dict, evidence: dict[int, dict]) -> dict:
    """`scores`: criterion -> {score, why, evidence:[ids]}. Returns the same with caps applied, plus the totals."""
    w = cfg("scoring.weights")
    cap = cfg("scoring.unsupported_cap", 2)
    conf = cfg("scoring.confidence")
    out, total, confidence = {}, 0.0, 0.0
    for name in CRITERIA:
        s = dict(scores.get(name) or {})
        raw = max(0.0, min(5.0, float(s.get("score", 0) or 0)))
        cited = [evidence[i] for i in s.get("evidence", []) if i in evidence]
        supporting = [e for e in cited if e["grade"] in ("A", "B", "C") and e["stance"] >= 0]
        best = max((e["grade"] for e in supporting), key=lambda g: RANK[g], default=None)
        final = raw if (supporting or raw <= cap) else float(cap)
        out[name] = {"score": final, "asked": raw, "capped": final < raw, "why": s.get("why", ""),
                     "evidence": [e["id"] for e in cited], "best_grade": best or "none"}
        total += w[name] * final / 5
        confidence += w[name] * conf[best or "none"]
    score = round(total * 100, 1)
    confidence = round(confidence, 3)
    return {"scores": out, "score": score, "confidence": confidence,
            "ranked": round(score * (0.5 + 0.5 * confidence), 1)}
