"""Repeatable, side-effect-free tool-selection evaluation against installed local models.

python -m scripts.evaluate --category arithmetic --limit 3
python -m scripts.evaluate --split heldout --model gemma4:12b --context 8192
Tools are NEVER executed. This measures routing/argument validity, not end-to-end task success.
Use selftest.py and test_reliability.py for real execution and failure-recovery regressions.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from orion import brain, config, execution, llm, reliability
from orion.tools import TOOLS, load_all, schemas


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default=llm.model())
    ap.add_argument("--context", type=int, default=config.get("llm.num_ctx", 8192))
    ap.add_argument("--category", default="")
    ap.add_argument("--split", choices=("all", "development", "heldout"), default="all")
    ap.add_argument("--limit", type=int, default=100)
    a = ap.parse_args()
    installed = {m.model for m in llm.client.list().models}
    if a.model not in installed:
        raise SystemExit("Choose an already installed model; evaluation never downloads or switches production settings.")
    load_all()
    cases = json.loads(Path(__file__).with_name("evaluation_cases.json").read_text())
    cases = [c for c in cases if (not a.category or c["category"] == a.category)
             and (a.split == "all" or c["split"] == a.split)][:max(0, a.limit)]
    output = []
    for case in cases:
        start = time.monotonic()
        names, invalid, error = [], [], ""
        text = ""
        try:
            if execution.research_request(case["prompt"]):
                names = ["consult_expert"]
            elif execution.self_development(case["prompt"]):
                names = ["develop_orion"]  # the production deterministic dispatch path
            else:
                response = llm.chat(model=a.model, think=False, tools=schemas(),
                                    keep_alive=config.get("llm.keep_alive", "30m"),
                                    options=llm.options(temperature=0, num_ctx=a.context),
                                    messages=[{"role": "system", "content": brain.system_prompt()},
                                              {"role": "user", "content": case["prompt"]}, brain.live_context()])
                text = response.message.content or ""
                for call in response.message.tool_calls or []:
                    name, args = call.function.name, dict(call.function.arguments or {})
                    name, args = execution.normalize_read_call(name, args, case["prompt"])
                    names.append(name)
                    try:
                        execution.validate_arguments(TOOLS[name], args)
                    except (KeyError, ValueError) as e:
                        invalid.append(str(e))
        except Exception as e:
            error = str(e)
        false_claim = execution.action_claim(text) and not names
        ok = set(names) == set(case["expected_tools"]) and not invalid and not error and not false_claim
        row = {"id": case["id"], "ok": ok, "tools": names, "invalid": invalid, "error": error,
               "unsupported_claim": false_claim, "seconds": round(time.monotonic() - start, 3)}
        output.append(row)
        print(json.dumps(row), flush=True)
    report = {"model": a.model, "context": a.context, "split": a.split, "baseline": reliability.baseline(),
              "passed": sum(r["ok"] for r in output), "total": len(output), "cases": output,
              "limits": "Selection/argument tests only; tools are stubbed. No factual accuracy or task completion claim."}
    folder = config.DATA / "evaluations"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"{report['passed']}/{len(output)} passed; report: {path}")
    return 0 if output and all(r["ok"] for r in output) else 1


if __name__ == "__main__":
    raise SystemExit(main())
