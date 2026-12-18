"""ORION Ventures, discovery: what do people say, in public, they would pay to have solved?

The scout collects statements of pain from Hacker News (exact phrases such as "I'd pay for", "is there a tool"),
keeps where each was said, and groups them. Grouping is by the local model when it is running, else by keyword.
A statement is grade C evidence (a community signal): it can suggest a problem, it cannot prove a market.
"""
from __future__ import annotations

import json
import re

from .. import db, guard, llm
from ..connectors import sources
from ..settings import cfg, data_dir

THEMES = {
    "website monitoring / audits / SEO": r"\b(seo|site audit|uptime|lighthouse|broken links?|web ?vitals|accessib|wcag|crawl)",
    "invoicing / accounting / tax": r"\b(invoic|bookkeep|accounting|vat|tax(es)?\b|receipts?|expenses?)",
    "scheduling / booking": r"\b(schedul|booking|appointment|calendar)",
    "data extraction / scraping / documents": r"\b(scrap|pdf|ocr|extract|parse|spreadsheet|csv|excel)",
    "customer support / CRM / email": r"\b(crm|helpdesk|support tickets?|inbox|newsletter|email (tool|client|marketing))",
    "developer tooling / infra": r"\b(ci/?cd|deploy|kubernetes|docker|logs?\b|observab|api (monitor|test)|database|postgres)",
    "AI agents / LLM tooling": r"\b(llm|agents?\b|prompt|rag\b|claude|gpt|copilot|mcp\b)",
    "compliance / privacy / security": r"\b(gdpr|complian|soc ?2|privacy|cookie|consent|audit log|security review)",
    "personal finance / investing": r"\b(budget|portfolio|invest|stocks?|crypto|net worth)",
    "content / video / social": r"\b(video edit|youtube|podcast|social media|thumbnail|transcri)",
}


def scan(use_llm: bool = False) -> dict:
    """Collect and group. Returns themes with counts and the strongest statements, and saves the raw hits."""
    hits: dict[str, dict] = {}
    for q in cfg("ventures.hn_queries", []):
        for h in sources.hn_search(q, days=cfg("ventures.hn_days", 120)):
            if len(h["text"]) > 60:
                hits.setdefault(h["id"], {**h, "phrase": q})
    items = list(hits.values())
    for it in items:
        it["themes"] = [t for t, rx in THEMES.items() if re.search(rx, it["text"], re.I)]
    if use_llm:
        for it in items[:120]:
            guard.check()
            try:
                j = llm.ask_json(
                    "You sort public comments for a market researcher. Reply with JSON only: "
                    '{"problem": "<the unsolved problem in at most 12 words, or empty if none is stated>", '
                    '"would_pay": true|false, "who": "<the kind of person or business, at most 6 words>"}',
                    guard.untrusted(it["text"], 900))
                it["llm"] = {k: j.get(k) for k in ("problem", "would_pay", "who")}
            except Exception as e:  # noqa: BLE001  the scan is still useful without the model
                it["llm_error"] = str(e)[:80]
                break
    themes = {}
    for t in THEMES:
        got = [i for i in items if t in i["themes"]]
        themes[t] = {"statements": len(got),
                     "examples": [{"text": g["text"][:320], "url": g["url"], "date": g["date"],
                                   "problem": (g.get("llm") or {}).get("problem", "")} for g in got[:6]]}
    out = data_dir() / "ventures"
    out.mkdir(exist_ok=True)
    (out / f"hn-{db.now()[:10]}.json").write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"statements": len(items), "unthemed": sum(1 for i in items if not i["themes"]),
            "themes": dict(sorted(themes.items(), key=lambda kv: -kv[1]["statements"]))}
