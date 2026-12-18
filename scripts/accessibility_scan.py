"""Measure automated accessibility failures on the home pages of large Bulgarian online sellers.

    .venv\\Scripts\\python.exe scripts\\accessibility_scan.py            # the built-in list
    .venv\\Scripts\\python.exe scripts\\accessibility_scan.py --no-registry a.bg b.bg

One visit to each home page in a normal visible Chrome (closed at the end), the same axe-core pass the audit now
runs (orion/agency/accessibility.py). Read-only: nothing is clicked, accepted or submitted.

It is ORION Enterprise's experiment "Measure 30 in-scope shops": the hypothesis and the lines for pass and abandon
are written into the registry BEFORE the first page is opened, and the result is recorded against them.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orion.agency import accessibility  # noqa: E402

# Retailers that sell online to Bulgarian consumers and plainly employ more than ten people, so the microenterprise
# exemption does not apply to them. Chosen by being well known, before any of them was measured.
SHOPS = ["emag.bg", "technopolis.bg", "technomarket.bg", "zora.bg", "ozone.bg", "ardes.bg", "plesio.bg", "praktiker.bg",
         "mr-bricolage.bg", "sportdepot.bg", "remixshop.com", "sopharmacy.bg", "subra.bg", "benu.bg", "ebag.bg",
         "ciela.com", "helikon.bg", "office1.bg", "videnov.bg", "aiko-bg.com", "hippoland.net", "comsed.net", "jar.bg",
         "desktop.bg", "laptop.bg", "orangecenter.bg", "book.store.bg", "sportvision.bg", "lillydrogerie.bg",
         "metro.bg", "vivacom.bg", "a1.bg", "yettel.bg", "fashiondays.bg", "notino.bg", "douglas.bg", "jysk.bg",
         "ikea.bg", "decathlon.bg", "dm-drogeriemarkt.bg"]
SLUG = "ventures-accessibility-fixes-bulgaria"
TITLE = "Measure automated accessibility failures on 30+ in-scope shops"
ACTOR = "claude-desktop:research"


def scan(urls: list[str]) -> list[dict]:
    from playwright.sync_api import sync_playwright
    out = []
    with tempfile.TemporaryDirectory(prefix="orion-a11y-") as profile, sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(profile, channel="chrome", headless=False, no_viewport=True,
                                                   args=["--window-size=1366,900"])
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            for host in urls:
                url = host if host.startswith("http") else f"https://{host}/"
                row = {"shop": host, "url": url}
                try:
                    page.goto(url, wait_until="load", timeout=35000)
                    page.wait_for_timeout(2500)                     # late scripts and the cookie notice
                    row["final_url"] = page.url
                    res = accessibility.check(page)
                    if res is None:
                        row["error"] = "the page would not take the checks"
                    else:
                        row.update({k: res[k] for k in ("engine", "rules_failed", "elements_failing", "rules_by_impact",
                                                        "serious_or_critical")})
                        row["rules"] = [{k: r[k] for k in ("id", "impact", "elements")} for r in res["rules"]]
                except Exception as e:  # noqa: BLE001  one shop not loading must not end the run
                    row["error"] = str(e).splitlines()[0][:140]
                print(f"{host:<24} {row.get('rules_failed', '-'):>3} rules, {row.get('serious_or_critical', '-')} serious/critical"
                      f"  {row.get('error', '')}", flush=True)
                out.append(row)
        finally:
            ctx.close()
    return out


def summarise(rows: list[dict]) -> dict:
    ok = [r for r in rows if "error" not in r]
    freq: dict[str, int] = {}
    for r in ok:
        for rule in r["rules"]:
            freq[rule["id"]] = freq.get(rule["id"], 0) + 1
    return {"asked": len(rows), "measured": len(ok), "not_loaded": [r["shop"] for r in rows if "error" in r],
            "with_serious_or_critical": sum(1 for r in ok if r["serious_or_critical"] > 0),
            "share_with_serious_or_critical": round(sum(1 for r in ok if r["serious_or_critical"] > 0) / max(1, len(ok)), 3),
            "with_no_failure": sum(1 for r in ok if r["rules_failed"] == 0),
            "median_rules_failed": statistics.median(r["rules_failed"] for r in ok) if ok else 0,
            "median_elements_failing": statistics.median(r["elements_failing"] for r in ok) if ok else 0,
            "most_common_rules": dict(sorted(freq.items(), key=lambda kv: -kv[1])[:10]),
            "engine": ok[0]["engine"] if ok else "", "when": datetime.now().isoformat(timespec="minutes")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("shops", nargs="*")
    ap.add_argument("--no-registry", action="store_true", help="measure and print only")
    a = ap.parse_args()
    exp_id = None
    if not a.no_registry:
        from enterprise import db, registry as R
        running = db.one("SELECT e.id FROM experiments e JOIN opportunities o ON o.id=e.opportunity_id WHERE o.slug=? "
                         "AND e.title=? AND e.status='running'", SLUG, TITLE)
        if running:
            exp_id = running["id"]
        else:
            exp = R.propose_experiment(
                SLUG, TITLE,
                "Most large Bulgarian online sellers still fail basic automated accessibility checks seventeen months "
                "after the duty began: at least 80% of them show one or more serious or critical WCAG 2.1 A/AA "
                "failures on their home page, with a median of three or more failing rules.",
                "Open the home page of 40 well-known retailers (list fixed beforehand in scripts/accessibility_scan.py) "
                "once each in a visible Chrome, run axe-core 4.14 restricted to WCAG 2.1 A and AA rules, count failing "
                "rules by impact. Home page only, as loaded, cookie notice included.",
                "30 or more shops measured; 80% or more with a serious or critical failure; median failing rules 3 or more.",
                "Fewer than 40% of measured shops show a serious or critical failure (the larger sellers have already "
                "fixed their sites, so there is nothing to sell them).",
                "read_only_zero_cost", ACTOR, max_days=1)
            exp_id = exp["id"]
            R.advance(SLUG, "proposed", ACTOR, "Second experiment, read-only: measure the prevalence before any outreach.")
            R.advance(SLUG, "approved", ACTOR, "Pre-approved by policy: read-only, zero cost, nothing public.")
            R.start_experiment(exp_id, ACTOR)
            R.advance(SLUG, "experimenting", ACTOR)
    t = time.time()
    rows = scan(a.shops or SHOPS)
    s = summarise(rows)
    s["minutes"] = round((time.time() - t) / 60, 1)
    out = Path(__file__).resolve().parent.parent / "data" / "enterprise" / "ventures"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"accessibility-{datetime.now():%Y-%m-%d}.json").write_text(
        json.dumps({"summary": s, "shops": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(s, ensure_ascii=False, indent=1))
    if exp_id:
        from enterprise import registry as R
        share, med, n = s["share_with_serious_or_critical"], s["median_rules_failed"], s["measured"]
        outcome = ("inconclusive" if n < 30 else "pass" if share >= 0.8 and med >= 3 else "fail" if share < 0.4
                   else "inconclusive")
        R.finish_experiment(exp_id, {"summary": s, "shops": [{k: r.get(k) for k in ("shop", "rules_failed",
                                                                                  "serious_or_critical", "error")} for r in rows]},
                            f"{n} of {s['asked']} home pages measured. {s['with_serious_or_critical']} ({share:.0%}) show at "
                            f"least one serious or critical WCAG 2.1 A/AA failure; the median shop fails {med} rules on "
                            f"{s['median_elements_failing']} elements; {s['with_no_failure']} show none. Most common: "
                            + ", ".join(f"{k} ({v})" for k, v in list(s["most_common_rules"].items())[:5])
                            + ". This measures how common the problem is among sellers who are legally in scope. It does "
                              "not show that any of them will pay to have it fixed.", outcome, ACTOR)
        eid = R.add_evidence(SLUG, "measurement", "A", "ORION accessibility pass (axe-core) on retailers' home pages",
                             f"{s['with_serious_or_critical']} of {n} large Bulgarian online sellers ({share:.0%}) have at "
                             f"least one serious or critical automated WCAG 2.1 A/AA failure on their home page; median "
                             f"{med} failing rules. Automated checks only; home page only.", ACTOR, data=s)
        R.advance(SLUG, "analysed", ACTOR)
        print("experiment", exp_id, outcome, "evidence", eid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
