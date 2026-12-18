"""An accessibility pass on a page that is already open: axe-core, WCAG 2.1 levels A and AA.

Recorded beside the audit, never inside its score: the score compares a redesign with the original on the same
checks (judge.py), and this pass is not yet run on both sides.

What it is not: a compliance verdict. Automated rules find only part of the barriers a person meets (keyboard
traps, meaningless alt text, confusing order are invisible to it), and nobody may promise legal compliance from a
scan. The words used with a client are "failures found by automated checks".
"""
from __future__ import annotations

TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]
ORDER = {"critical": 0, "serious": 1, "moderate": 2, "minor": 3}
LIMITS = ("Automated checks (axe-core) on one page as loaded, cookie notice included. They find only part of real "
          "barriers; this is not a statement about legal compliance.")


def check(page) -> dict | None:
    """Run the rules on the open page. None when the page would not take the script (never raises)."""
    raw = getattr(page, "value", page)
    try:
        from axe_playwright_python.sync_playwright import Axe
        res = Axe().run(raw, options={"runOnly": {"type": "tag", "values": TAGS}, "resultTypes": ["violations"]})
        data = res.response
    except Exception:  # noqa: BLE001  (a page that blocks injected script, or a closed tab)
        return None
    rules = []
    for v in data.get("violations", []):
        rules.append({"id": v["id"], "impact": v.get("impact") or "minor", "help": v.get("help", ""),
                      "elements": len(v.get("nodes", [])),
                      "wcag": [t for t in v.get("tags", []) if t.startswith("wcag") and t[4:].isdigit()],
                      "example": ((v.get("nodes") or [{}])[0].get("html") or "")[:160]})
    rules.sort(key=lambda r: (ORDER.get(r["impact"], 9), -r["elements"]))
    by = {k: sum(1 for r in rules if r["impact"] == k) for k in ORDER}
    return {"engine": "axe-core " + str((data.get("testEngine") or {}).get("version", "")), "standard": "WCAG 2.1 A + AA",
            "url": data.get("url", ""), "rules_failed": len(rules), "elements_failing": sum(r["elements"] for r in rules),
            "rules_by_impact": by, "serious_or_critical": by["critical"] + by["serious"], "rules": rules,
            "limits": LIMITS}
