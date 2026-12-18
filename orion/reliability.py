"""Local performance/failure counters. Never persist prompts, tool arguments or tool output."""
from __future__ import annotations

import json
from contextlib import closing
import logging
import sqlite3
from datetime import datetime, timezone

from . import config


def record(event: str, **fields) -> None:
    try:
        config.DATA.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(config.DATA / "reliability.db", timeout=2)) as c, c:
            c.execute("CREATE TABLE IF NOT EXISTS events (ts TEXT, event TEXT, fields TEXT)")
            c.execute("INSERT INTO events VALUES (?, ?, ?)",
                      (datetime.now(timezone.utc).isoformat(), event, json.dumps(fields)))
            c.execute("DELETE FROM events WHERE rowid NOT IN (SELECT rowid FROM events ORDER BY rowid DESC LIMIT 10000)")
    except Exception:
        logging.getLogger(__name__).exception("Could not record reliability measurement")


def summary() -> dict:
    path = config.DATA / "reliability.db"
    if not path.exists():
        return {"events": 0, "note": "No measurements yet; no success rate can be inferred."}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as c:
        rows = c.execute("SELECT ts, event, fields FROM events ORDER BY rowid DESC LIMIT 1000").fetchall()
    counts, elapsed, timings, tools = {}, [], {}, {}
    skipped = 0
    for ts, event, payload in rows:
        try:
            fields = json.loads(payload)
            if not isinstance(fields, dict): raise ValueError("Invalid measurement")
        except (ValueError, TypeError):
            skipped += 1
            continue
        if event == "tool" and isinstance(fields.get("name"), str):
            status = fields.get("status")
            if status in ("ok", "failed", "invalid_arguments", "cancelled"):
                item = tools.setdefault(fields["name"], {"ok": 0, "failed": 0, "invalid_arguments": 0,
                    "cancelled": 0, "latest_failure_at": None})
                item[status] += 1
                if status in ("failed", "invalid_arguments") and item["latest_failure_at"] is None:
                    item["latest_failure_at"] = ts
        key = event + ":" + fields.get("status", "observed")
        counts[key] = counts.get(key, 0) + 1
        if event == "turn" and "elapsed" in fields:
            elapsed.append(fields["elapsed"])
        if "elapsed" in fields:
            timings.setdefault(event, []).append(fields["elapsed"])
        if fields.get("first_chunk_s") is not None:
            timings.setdefault("first_model_chunk", []).append(fields["first_chunk_s"])
    elapsed.sort()
    failures = []
    for name, item in tools.items():
        errors = item["failed"] + item["invalid_arguments"]
        attempts = item["ok"] + errors
        item["completed_attempts"] = attempts
        item["failure_rate"] = round(errors / attempts, 3) if attempts else None
        if errors >= 2:
            failures.append({"tool": name, **item, "failures": errors})
    failures.sort(key=lambda item: (-item["failures"], item["tool"]))
    return {"events": len(rows), "counts": counts, "skipped_invalid_events": skipped,
            "sample_scope": "Most recent 1000 recorded events; cancellations excluded from failure rates.",
            "tools": tools, "recurring_failures": failures[:5],
            "diagnosis_limit": "Repeated errors identify investigation candidates, not root causes. No automatic retries or fixes.",
            "turn_p50_seconds": round(elapsed[len(elapsed) // 2], 2) if elapsed else None,
            "turn_p95_seconds": round(elapsed[min(len(elapsed) - 1, int(len(elapsed) * .95))], 2) if elapsed else None,
            "timings": {name: {"samples": len(values), "p50_s": round(sorted(values)[len(values) // 2], 3)}
                        for name, values in timings.items()},
            "note": "Tool success is execution evidence, not a measurement of factual correctness."}


def baseline() -> dict:
    import platform
    import psutil
    from . import llm
    models = []
    try:
        for item in llm.client.list().models:
            detail = getattr(item, "details", None)
            models.append({"name": item.model, "bytes": item.size,
                           "quantization": getattr(detail, "quantization_level", None)})
    except Exception as e:
        models = [{"error": type(e).__name__}]
    return {"python": platform.python_version(), "platform": platform.system(),
            "ram_bytes": psutil.virtual_memory().total, "logical_cpus": psutil.cpu_count(),
            "model": llm.model(), "options": llm.options(), "keep_alive": config.get("llm.keep_alive"),
            "installed_models": models, "measurements": summary()}
