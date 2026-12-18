"""The steps in order, for the tools and for `scripts/agency_run.py`.

`run` is how to reach the browser: `research.run` inside ORION (the visible research Chrome, one thread), or any
function that calls `fn(page)`. Every step writes its results into the business's folder and can be repeated.
"""
from __future__ import annotations

from pathlib import Path

import json

from . import accessibility, audit, design, judge, render


def audit_site(run, url: str, out: Path, deep: bool = True) -> dict | None:
    def both(page):
        result = audit.inspect(page, url, out, deep=deep)
        if result is not None and deep:
            # Recorded beside the audit and not in its score (see accessibility.py); the page is still open.
            result["accessibility"] = accessibility.check(page)
            if result["accessibility"]:
                (out / "accessibility.json").write_text(json.dumps(result["accessibility"], ensure_ascii=False, indent=1),
                                                        encoding="utf-8")
        return result
    return run(both)


def redesign(run, out: Path, niche: str = "", location: str = "", name: str = "", say=lambda text: None,
             look: str = "", ctx=None) -> dict:
    """Build the redesign, its screenshots, the before/after picture and the report from a saved audit."""
    data = audit.load(out)
    if not data:
        raise RuntimeError("That site has not been audited yet.")
    if data.get("taken_over"):
        raise RuntimeError("That address no longer shows the business (it has gambling content on it now), so there "
                           "is nothing of theirs to redesign. It is still a lead: they need a new website.")
    say("Collecting their logo and photos")
    run(lambda page: audit.fetch_images(page, data["content"], out))
    audit.save(out, data)                                  # which photo was saved as which file: needed to build again
    say("Writing the copy and laying out the page")
    meta = design.build(data, out, niche, location, name, look=look, say=say, ctx=ctx)
    say("Photographing the redesign on desktop and phone")
    meta["problems"] = render.shoot(out)["problems"]
    say("Measuring it against their own site with the same checks")
    meta["judged"] = judge.verdict(data, out)
    # Lower than their own site on how it looks or how it fits a phone is the design's fault, and another look may
    # not share it: try the next one once and keep whichever measures better. (Asked for by name, a look is kept.)
    if not look and set(meta["judged"]["worse"]) & {"design", "mobile"}:
        say("It measured lower than their site on design, so trying another look")
        first = meta
        meta = design.build(data, out, niche, location, name, look="another", say=say, ctx=ctx)
        meta["problems"] = render.shoot(out)["problems"]
        meta["judged"] = judge.verdict(data, out)
        if (first["judged"]["better"], first["judged"]["after"]) > (meta["judged"]["better"], meta["judged"]["after"]):
            meta = design.build(data, out, niche, location, name, look=first["theme"], say=say, ctx=ctx)
            meta["problems"], meta["judged"] = render.shoot(out)["problems"], first["judged"]
    meta["problems"] = meta["problems"] + meta["judged"]["problems"]
    (out / "redesign.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    say("Making the before and after picture and the report")
    meta["compare"] = str(render.compare(out, meta["name"], data["content"]["domain"], stock=bool(meta["stock"]), judged=meta["judged"]))
    meta["report"] = str(render.report(out, data, meta["name"], redesign=True))
    meta["page"] = str(out / "redesign" / "index.html")
    return meta
