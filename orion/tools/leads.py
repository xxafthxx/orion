"""Client finder and the work that follows a lead: audit, redesign, outreach draft.

Finds businesses of a type in a place (OpenStreetMap first, web search to top up), audits each one's own website
in the visible research Chrome, and saves a scored lead. For a lead it can then build a redesign of the whole site
from the business's own content, a before/after picture, an audit report (PDF) and a draft email. All of it runs
on this PC with no paid service (`orion/agency`). It never sends anything: the owner reviews and sends.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .. import agency, config, llm, store
from ..agency import audit as site_audit
from ..agency import builds, pipeline, publish, render, sources
from ..agency.looks import LOOKS
from ..browser import research
from ..hub import hub
from . import Ctx, tool, windows
from .web import web_results

LISTICLE = re.compile(r"\b(top|best)\s+\d+|\b\d+\s+(best|top)\b|near me|directory|reviews? of", re.I)


def _domain(url: str) -> str:
    return (urlparse(url).netloc or "").lower().removeprefix("www.")


def _skip(domain: str) -> bool:
    skips = config.get("leads.skip_domains", []) or []
    return not domain or any(domain == s or domain.endswith("." + s) for s in skips) or \
        domain.endswith((".gov", ".edu", ".gov.uk", ".ac.uk"))


def opportunity(findings: list[dict]) -> int:
    """0 to 100: how much a redesign would fix. Higher = the better prospect."""
    return min(100, round(sum(f["points"] for f in findings) * 0.6))


def push_leads() -> None:
    hub.emit("leads", items=[_card(x) for x in store.list_leads(limit=30)])


def _card(l: dict) -> dict:
    d, facts = agency.LEADS / l["domain"], l.get("facts") or {}
    has = lambda name: (d / name).exists()  # noqa: E731
    base = f"/data/leads/{l['domain']}"
    return {"id": l["id"], "name": l["name"], "domain": l["domain"], "url": l["url"], "score": l["score"],
            "issues": l["issues"][:4], "emails": l["emails"], "phones": l["phones"], "status": l["status"],
            "niche": l["niche"], "location": l["location"], "outreach": l["outreach"],
            "health": facts.get("health"), "report": has("report.pdf"), "redesign": has("compare.jpg"),
            "judged": (facts.get("redesign") or {}).get("judged"),    # {before, after, better, …}: the same checks run on the redesign
            "preview": (facts.get("preview") or {}).get("url", ""),
            "build": bool((facts.get("build") or {}).get("path")),
            "fit": _fit(l),                                # {fit, need, means, reach, verdict, reasons}: prospects.evaluate
            "shot": f"{base}/compare.jpg" if has("compare.jpg") else
                    f"{base}/before-desktop.jpg" if has("before-desktop.jpg") else f"{base}.jpg"}


def _save(result: dict, *, name: str = "", niche: str = "", location: str = "", extra: dict | None = None) -> dict:
    """Store an audit as a lead (new or updated) and show it in the Leads panel."""
    c, extra = result["content"], extra or {}
    old = next((l for l in store.list_leads(limit=500) if l["domain"] == c["domain"]), None) or {}
    from ..agency.design import business_name
    emails = list(dict.fromkeys([*c["emails"], *([extra["email"]] if extra.get("email") else [])]))[:3]
    phones = list(dict.fromkeys([*c["phones"], *([extra["phone"]] if extra.get("phone") else [])]))[:3]
    d = result["facts"]["desktop"]
    facts = dict(old.get("facts") or {}, health=result["scores"]["health"], areas=result["scores"]["areas"],
                 load_s=round(d["load"] / 1000, 1), https=result["https"], generator=d["generator"],
                 copyrightYear=d["copyrightYear"], h1text=d["h1text"], taken_over=result.get("taken_over", False),
                 # what met the visitor before the site did: cookie notices and pop-ups, kept out of the pictures but on record
                 notices=[dict(n, screen=screen) for screen, side in (("desktop", d), ("phone", result["facts"].get("phone") or {}))
                          for n in (side.get("settled") or {}).get("notices") or []])
    lid = store.upsert_lead(c["domain"], url=result["url"], name=name or old.get("name") or business_name(c),
                            niche=niche or old.get("niche") or "", location=location or old.get("location") or "",
                            emails=emails, phones=phones, score=opportunity(result["findings"]),
                            issues=[f["title"] for f in result["findings"]], facts=facts)
    lead = store.get_lead(lid)
    # How good a prospect: what the site needs, signs they can pay, and whether they can be reached.
    from ..agency import prospects
    fit = prospects.evaluate(lead, c, prospects.words_of(c))
    store.update_lead(lid, facts=json.dumps(dict(lead.get("facts") or {}, fit=fit)))
    lead = store.get_lead(lid)
    hub.emit("lead", lead=_card(lead))
    return lead


def _audit(ctx: Ctx, url: str, **save) -> dict | None:
    """Audit one address and save it. None when the site did not load."""
    domain, result, made = _domain(url), None, None
    # Plenty of small sites answer only with "www." or only without https: try the spellings a browser user would.
    for attempt in dict.fromkeys((url, f"https://www.{domain}/", f"http://{domain}/")):
        made = agency.LEADS / _domain(attempt)
        fresh = not made.exists()
        result = pipeline.audit_site(research.run, attempt, agency.folder(_domain(attempt)))
        ctx.check()
        if result:
            break
        if fresh and made.exists() and not any(made.iterdir()):
            made.rmdir()
    if not result:
        return None
    home = agency.LEADS / result["content"]["domain"]      # where the site really lives after its redirects
    if home != made:
        shutil.copytree(made, home, dirs_exist_ok=True)
        if fresh:                                          # only ever the folder this call created a moment ago
            shutil.rmtree(made, ignore_errors=True)
    return _save(result, **save)


def _candidates(ctx: Ctx, niche: str, location: str, want: int) -> list[dict]:
    """Business websites to look at: OpenStreetMap's list first, then web search for what it lacks."""
    seen, out = set(), []

    def add(url: str, title: str, **extra) -> None:
        d = _domain(url)
        if d in seen or _skip(d) or store.lead_exists(d):
            return
        seen.add(d)
        out.append({"domain": d, "url": f"{urlparse(url).scheme}://{urlparse(url).netloc}/", "title": title, **extra})

    try:
        for b in sources.businesses(niche, location, 60):
            if b["url"]:
                add(b["url"], b["name"], email=b["email"], phone=b["phone"], mapped=True)
    except Exception as e:  # noqa: BLE001  (the map servers are shared and sometimes busy; search still works)
        ctx.progress(f"OpenStreetMap: {str(e)[:90]}")
    ctx.progress(f"{len(out)} businesses with a website on the map")
    if len(out) < want * 2:
        from ..agency import prospects
        local = prospects.local_name(niche, location)      # searched in the place's own language first, where ORION knows the word
        for q in ([f"{local} {location}", f"{local} {location} контакти"] if local else []) +                  [f"{niche} {location}", f"{niche} in {location} contact us", f"local {niche} {location} website"]:
            try:
                ctx.check()
                results = web_results(q, 20)
            except Exception as e:  # noqa: BLE001
                if not out:
                    raise RuntimeError(f"Could not search for businesses: {e}") from e
                break
            for r in results:
                if not LISTICLE.search(r["title"]):
                    add(r["url"], r["title"])
            if len(out) >= want * 2:
                break
    return out


def _find(ctx: Ctx, niche: str, location: str, count: int) -> list[dict]:
    ctx.stage("finding businesses", f"Looking for {niche} in {location}")
    cands = _candidates(ctx, niche, location, count)
    if not cands:
        return []
    ctx.stage("auditing websites", f"{len(cands)} candidate sites; opening the research window")
    windows.layout("split", None) if windows.orion_hwnd() else None
    saved = []
    for c in cands:
        if len(saved) >= count:
            break
        ctx.progress(f"Auditing {c['domain']} ({len(saved) + 1}/{count})")
        ctx.activity(f"auditing site {len(saved) + 1} of {count}, {c['domain']}")
        try:
            lead = _audit(ctx, c["url"], niche=niche, location=location,
                          name=c["title"] if c.get("mapped") else "", extra=c)
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "Cancelled":
                raise
            ctx.progress(f"Skipped {c['domain']}: {str(e)[:80]}")
            continue
        if not lead:
            ctx.progress(f"Skipped {c['domain']} (did not load)")
            continue
        saved.append(lead)
        fit = (lead.get("facts") or {}).get("fit") or {}
        ctx.progress(f"{c['domain']}: {fit.get('verdict', '?')}, fit {fit.get('fit', 0)}/100 (needs {fit.get('need', 0)}, means {fit.get('means', 0)}, "
                     f"reach {fit.get('reach', 0)})")
    push_leads()
    return sorted(saved, key=_order)


ORDER = {"pitch": 0, "maybe": 1, "skip": 2}


_judged: dict[tuple, dict] = {}


def _fit(lead: dict) -> dict:
    """The verdict on a lead. One saved before ORION judged prospects is judged now, from its saved audit, and remembered
    for as long as ORION runs (nothing is written: the next audit of it stores a verdict properly)."""
    stored = (lead.get("facts") or {}).get("fit")
    if stored:
        return stored
    key = (lead["domain"], lead.get("score"), tuple(lead.get("emails") or []), lead.get("niche"))
    if key not in _judged:
        from ..agency import prospects
        try:
            _judged[key] = prospects.evaluate(lead)
        except Exception:  # noqa: BLE001  (an audit file that will not load: fall back to what the site needs)
            _judged[key] = {"fit": lead.get("score", 0), "need": lead.get("score", 0), "means": 0, "reach": 0, "verdict": "maybe", "reasons": []}
    return _judged[key]


def _order(lead: dict) -> tuple:
    f = _fit(lead)
    return (ORDER.get(f["verdict"], 1), -f["fit"])


def _brief(lead: dict) -> str:
    f = _fit(lead)
    return f"lead {lead['id']} {lead['name']} ({lead['domain']}): {f['verdict']}, fit {f['fit']}/100. " + "; ".join(f["reasons"][:3])


def _target(ctx: Ctx, niche: str, location: str) -> tuple[str, str, str]:
    """The business type and place to look in: what he said, or what ORION chooses, with why."""
    from ..agency import prospects
    location = (location or "").strip() or prospects.where()
    if not location:
        raise RuntimeError("Tell me which town or region to look in (or set leads.default_location in Settings): I have no leads yet to go by.")
    niche = (niche or "").strip()
    if niche.lower() in ("", "any", "anything", "business", "businesses", "clients", "client", "best", "auto"):
        pick = prospects.choose(location)
        ctx.progress(pick["said"])
        return pick["niche"], location, pick["said"] + " "
    return niche, location, ""


@tool("find_clients", "Find potential clients and judge each: audits business websites in a place and scores each on how much "
      "its site needs work, signs it can pay, and whether it can be reached. Use for 'find clients', 'find me dentists in "
      "Leeds'. Leave niche EMPTY unless he names a kind of business: ORION then picks the best kind itself. Background, a "
      "few minutes.",
      {"niche": {"type": "string", "description": "Business type only if he named one, else empty"},
       "location": {"type": "string", "description": "Place only if he named one, else empty"},
       "count": {"type": "integer", "description": "Sites to audit (default 6, max 12)"}},
      [], label="client finder", background=True)
def find_clients(ctx: Ctx, niche: str = "", location: str = "", count: int = 6) -> str:
    count = max(1, min(int(count or 6), int(config.get("leads.max_sites_per_run", 8)), 12))
    ctx.plan("choosing where to look", "finding businesses", "auditing websites")
    niche, location, chose = _target(ctx, niche, location)
    saved = _find(ctx, niche, location, count)
    if not saved:
        return f"{chose}I found no new business websites for {niche} in {location}. Try a different type or area."
    worth = [l for l in saved if _fit(l)["verdict"] == "pitch"]
    top = " ".join(_brief(l) + "." for l in saved[:3])
    return (f"{chose}Audited {len(saved)} {niche} websites in {location}: {len(worth)} worth pitching, "
            f"{sum(_fit(l)['verdict'] == 'skip' for l in saved)} not. Best first: {top} 'Can pay' is judged from public signs on their "
            f"site, not from their accounts. All are in the Leads panel; say 'run the campaign' to have redesigns and emails made.")


def _resolve(ref) -> dict | None:
    """Find a saved lead by id, domain or (part of) its name."""
    ref = str(ref).strip()
    numbered = re.fullmatch(r"(?:lead|number|no\.?|#)?\s*#?(\d+)", ref, re.I)      # "3", "lead 3", "#3"
    if numbered:
        return store.get_lead(int(numbered.group(1)))
    key = re.sub(r"^https?://(www\.)?", "", ref.lower()).strip("/ ")
    leads = store.list_leads(limit=200)
    words = [w for w in re.findall(r"[a-z0-9]+", key) if w not in ("the", "lead", "for", "that", "a")]
    for test in (lambda l: l["domain"] == key, lambda l: key in l["domain"] or l["domain"] in key,
                 lambda l: key in (l["name"] or "").lower(),
                 # "the frank dobby lead" for "Frank W Dobby & Co Ltd": every word said is in the name
                 lambda l: bool(words) and all(w in (l["name"] or "").lower() for w in words)):
        hit = [l for l in leads if test(l)]
        if hit:
            return hit[0]
    return None


def _address(ref: str) -> str:
    """A web address typed or spoken ('example.co.uk', 'https://…'), or '' when it is not one."""
    ref = str(ref).strip().lower().replace(" dot ", ".").replace(" ", "")
    if re.fullmatch(r"(https?://)?[\w-]+(\.[\w-]+)+(/\S*)?", ref):
        return ref if ref.startswith("http") else "https://" + ref
    return ""


LEAD_PARAM = {"lead": {"type": "string", "description": "The lead's id number, its domain (e.g. example.co.uk) or business name"}}
SITE_PARAM = {"site": {"type": "string", "description": "A saved lead (id number, domain or business name) or any website address"}}


@tool("list_leads", "List saved leads (potential clients), best prospects first.", label="leads")
def list_leads(ctx: Ctx) -> list[dict] | str:
    leads = sorted(store.list_leads(limit=40), key=lambda l: (l["status"] != "new", *_order(l)))[:12]
    return [{"id": l["id"], "name": l["name"], "domain": l["domain"], "verdict": _fit(l)["verdict"], "fit": _fit(l)["fit"],
             "why": _fit(l)["reasons"][:2], "status": l["status"], "email": (l["emails"] or [""])[0],
             "redesign": (agency.LEADS / l["domain"] / "compare.jpg").exists()} for l in leads] or "No leads saved yet."


@tool("open_lead", "Open something of a saved lead: its live website, the redesign preview ORION built, the audit "
      "report (PDF), the before and after picture, its folder with all the files, or the website Claude Code built "
      "(build). Use for 'show me the redesign for lead 3', 'open the report', 'open the build for lead 3'.",
      {**LEAD_PARAM, "what": {"type": "string", "enum": ["site", "redesign", "report", "picture", "folder", "build"],
                              "description": "What to open (default site)"}}, ["lead"], label="open lead")
def open_lead(ctx: Ctx, lead: str, what: str = "site") -> str:
    l = _resolve(lead)
    if not l:
        return "No saved lead matches that. Call leads with action list to see them."
    d = agency.LEADS / l["domain"]
    built = ((l.get("facts") or {}).get("build") or {}).get("path", "")
    target = {"redesign": d / "redesign" / "index.html", "report": d / "report.pdf", "picture": d / "compare.jpg",
              "folder": d, "build": Path(built or d) / ("index.html" if built else "no-build")}.get(what)
    if target is None:
        windows.open_in_chrome(l["url"])
        return f"Opened {l['domain']}."
    if not target.exists():
        raise RuntimeError(f"There is no {what} for {l['name']} yet. Run redesign_site for lead {l['id']} first.")
    if what == "folder":
        import os
        os.startfile(str(target))  # noqa: S606  (Explorer, on a folder ORION itself wrote)
    else:
        windows.open_in_chrome(target.as_uri())
    return f"Opened the {what} for {l['name']}."


@tool("audit_site", "Audit one website in full and write the audit report (PDF): how it works on a phone, speed, "
      "Google visibility, trust, enquiries and design. Works for a saved lead or any address, which is then saved "
      "as a lead. Use for 'audit example.co.uk', 'check this website'. Runs in the background for about a minute.",
      SITE_PARAM, ["site"], label="site audit", background=True)
def audit_site(ctx: Ctx, site: str) -> str:
    lead = _resolve(site)
    url = lead["url"] if lead else _address(site)
    if not url:
        raise RuntimeError("That is neither a saved lead nor a web address.")
    ctx.plan("auditing the website", "writing the report")
    ctx.stage("auditing the website", f"Opening {_domain(url)} at desktop and phone size")
    lead = _audit(ctx, url)
    if not lead:
        raise RuntimeError(f"{_domain(url)} did not load, so there is nothing to audit.")
    ctx.stage("writing the report", "Writing the report")
    out = agency.folder(lead["domain"])
    data = site_audit.load(out)
    render.report(out, data, lead["name"], redesign=(out / "after-desktop.jpg").exists())
    push_leads()
    areas = data["scores"]["areas"]
    weakest = min(areas, key=areas.get)
    return (f"{lead['name']} ({lead['domain']}) scores {data['scores']['health']} out of 100 with {len(data['findings'])} "
            f"issues. Weakest area: {site_audit.CATEGORIES[weakest][0].lower()} at {areas[weakest]}. Top issues: "
            f"{'; '.join(lead['issues'][:3]) or 'none'}. The report is saved on lead {lead['id']}.")


def _redesign(ctx: Ctx, lead: dict, look: str = "") -> dict:
    out = agency.folder(lead["domain"])
    if not site_audit.load(out):
        ctx.progress(f"Auditing {lead['domain']} first")
        lead = _audit(ctx, lead["url"]) or lead
        if not site_audit.load(out):
            raise RuntimeError(f"{lead['domain']} did not load, so it cannot be redesigned.")
    if look == "3d":                                       # the opening is a 3D model on a stage: make sure there is one
        from ..agency import models3d
        ctx.progress("Getting a 3D model for the opening")
        models3d.for_lead(ctx, lead)
    meta = pipeline.redesign(research.run, out, lead["niche"], lead["location"], lead["name"], say=ctx.progress, look=look, ctx=ctx)
    store.update_lead(lead["id"], facts=json.dumps(dict(
        lead.get("facts") or {}, redesign=dict({k: meta.get(k) for k in ("theme", "brand", "copy_from", "photos", "headline", "stock", "hero", "model")},
                                                 judged={k: meta["judged"][k] for k in ("before", "after", "better", "worse", "fixed", "found")}))))
    hub.emit("lead", lead=_card(store.get_lead(lead["id"])))
    return meta


@tool("redesign_site", "Build a redesign of a business's whole website on this PC, free, from its own text, photos and brand "
      "colour, with before and after pictures and the audit report. For a saved lead or any web address. Use for 'redesign "
      "lead 3', 'make a redesign for example.co.uk', 'redesign lead 3 in another look', 'redesign lead 3 in 3D'. "
      "Background, about a minute (six in 3D).",
      {**SITE_PARAM, "look": {"type": "string", "enum": ["", "another", "3d", "flat", *LOOKS],
                              "description": "Empty: ORION chooses. another: a different design. 3d: open on a 3D model. "
                                             "flat: remove it. Or a look he names."}},
      ["site"], label="redesign", background=True)
def redesign_site(ctx: Ctx, site: str, look: str = "") -> str:
    lead = _resolve(site)
    ctx.plan("auditing the website", "building the redesign")
    if not lead:
        url = _address(site)
        if not url:
            raise RuntimeError("That is neither a saved lead nor a web address.")
        ctx.stage("auditing the website", f"Auditing {_domain(url)}")
        lead = _audit(ctx, url)
        if not lead:
            raise RuntimeError(f"{_domain(url)} did not load, so it cannot be redesigned.")
    ctx.stage("building the redesign", f"Redesigning {lead['name']}")
    meta = _redesign(ctx, lead, look)
    push_leads()
    hub.emit("show_lead", id=lead["id"])
    notes = []
    if meta.get("hero") == "stage":
        notes.append(f"it opens on a 3D model made on this PC ({meta['model']}), which is decoration and not their product")
    if meta["stock"] or meta.get("generated"):
        parts = ([f"{meta['stock']} placeholder photograph{'s' if meta['stock'] > 1 else ''} from free libraries, credited in the footer"]
                 if meta["stock"] else []) + ([f"{meta['generated']} picture{'s' if meta['generated'] > 1 else ''} generated on this PC"]
                                               if meta.get("generated") else [])
        notes.append(" and ".join(parts) + ", beside sections their own site gave no picture: they are placeholders, "
                     "to be replaced with the business's own photographs in a real build")
    if meta["copy_from"] != "model":
        notes.append("the copy is their own text, unedited")
    if not meta["photos"] and not meta["stock"]:
        notes.append("their site had no usable photos and no fitting free one was found, so the site is typographic")
    if meta["problems"]:
        notes.append("check before sending: " + "; ".join(meta["problems"]))
    unread = ((site_audit.load(agency.folder(lead["domain"])) or {}).get("content") or {}).get("unread") or []
    if unread:
        notes.append(f"{len(unread)} of their pages could not be read and are missing: {', '.join(unread[:4])}; run it again")
    from ..agency import judge
    return (f"The redesign for {lead['name']} is ready: a {len(meta['pages'])} page site in the look called "
            f"{meta['theme']} ({meta['says']}), in their own colour {meta['brand']}, headline '{meta['headline']}'" + (f" ({'; '.join(notes)})" if notes else "") +
            f". {judge.said(meta['judged'])} It is on lead {lead['id']} in the Leads panel with the before and after picture and the report.")


@tool("build_website", "Have Claude Code build the real, finished website for a saved lead with the design skills. The "
      "paid-client build: it uses the Claude plan. Use ONLY when he names Claude or asks for the real, final or client "
      "website: 'have Claude build the website for lead 3'. With style 3d, a 3D website ('build a 3D website for lead 3'). "
      "Background, 20 to 60 minutes.",
      {**LEAD_PARAM, "notes": {"type": "string", "description": "What he said about how the site should be, else empty"},
       "style": {"type": "string", "enum": ["", "3d"], "description": "3d for a 3D, immersive or cinematic website, else empty"}},
      ["lead"], label="website build", background=True)
def build_website(ctx: Ctx, lead: str, notes: str = "", style: str = "") -> str:
    from . import claude_code
    l = _resolve(lead)
    if not l:
        return "No saved lead matches that. Call leads with action list to see them."
    if not builds.installed():
        raise RuntimeError("The design skills are not installed. Run scripts\\install_design_skills.py once.")
    # A test copy of ORION prepares the project in its own data folder and stops there: no agent, no plan usage.
    root = str(config.DATA / "builds") if config.TEST else claude_code.projects().get("local development")
    if config.TEST:
        Path(root).mkdir(parents=True, exist_ok=True)
    if not root or not Path(root).is_dir():
        raise RuntimeError("The local development folder (claude.projects in config.yaml) does not exist.")
    ctx.plan("reading their site", "preparing the brief", "building with Claude Code")
    if not (agency.LEADS / l["domain"] / "redesign" / "index.html").exists():
        ctx.stage("reading their site", f"Reading {l['domain']} and saving its text and photos")
        _redesign(ctx, l)
        l = store.get_lead(l["id"])
    ctx.stage("preparing the brief", "Writing the brief and installing the design skills in the project")
    immersive = str(style).strip().lower() in ("3d", "three", "immersive")
    project, task = builds.prepare(l, Path(root), notes, "3d" if immersive else "")
    phone = (l.get("phones") or [""])[0]
    checks = [{"kind": "file", "path": "index.html"}, {"kind": "file", "path": "HANDOVER.md"},
              {"kind": "contains", "path": "index.html", "value": "noindex"}]
    if immersive:
        checks += [{"kind": "contains", "path": "index.html", "value": builds.MARK}, {"kind": "file", "path": "assets/scene.js"}]
    if config.TEST:
        return (f"Test mode: the {'3D ' if immersive else ''}project for {l['name']} is prepared in {project} with its brief, "
                f"{len(list((project / 'brief' / 'content').glob('*.md')))} pages of content and the skills "
                f"{', '.join(builds.installed() + (['immersive-3d'] if immersive else []))}. Claude Code was not started.")
    ctx.stage("building with Claude Code", f"Claude Code is building the site in {project.name}")
    looks = {"done": 0, "wanted": int(config.get("claude.website_3d_reviews", 2)) if immersive else 1}

    def look() -> str:
        """Photograph what was built and ask for a review pass on the pictures (the agent cannot open a browser).
        A 3D scene is written blind, so it gets more than one look."""
        if not config.get("claude.website_review", True) or looks["done"] >= looks["wanted"]:
            return ""
        looks["done"] += 1
        ctx.progress("Photographing every page Claude built, for its review pass")
        problems, shots = builds.review(project)
        return builds.review_task(problems, shots, again=looks["done"] > 1) if shots else ""

    report = claude_code.project_task(ctx, task, project.name, str(project), "claude", "", checks, "",
                                      access="full" if config.get("claude.website_commands", False) else "edit",
                                      follow_up=look)
    ctx.progress("Photographing the finished pages")
    left, _ = builds.review(project)                       # the final pictures, for the owner, and what is still wrong
    made = sorted(f.name for f in project.glob("*.html"))
    store.update_lead(l["id"], facts=json.dumps(dict(store.get_lead(l["id"]).get("facts") or {},
                                                     build={"path": str(project), "pages": made})))
    push_leads()
    missing = "" if not phone or phone.replace(" ", "") in (project / "index.html").read_text(
        encoding="utf-8", errors="replace").replace(" ", "") else " Check: their phone number is not on the home page."
    still = f" The page check still finds: {'; '.join(left[:4])}." if left else " The page check finds nothing wrong."
    return (f"Claude Code built the {'3D ' if immersive else ''}website for {l['name']}: {len(made)} pages in {project}, reviewed "
            f"{'once' if looks['done'] == 1 else str(looks['done']) + ' times'} from screenshots (they are in brief/review there).{still} Read HANDOVER.md there for what the client still has to "
            f"supply.{missing} Say 'open the build for lead {l['id']}' to see it. {report[:500]}")


def _online(url: str) -> bool:
    """True when the address really serves one of ORION's preview pages."""
    try:
        r = httpx.get(url, timeout=20, follow_redirects=True, headers={"Cache-Control": "no-cache"})
        return r.status_code == 200 and 'content="noindex"' in r.text and len(r.text) > 2000
    except httpx.HTTPError:
        return False


@tool("publish_preview", "Upload a lead's redesign preview to the owner's own website and give back the private link "
      "to put in an email, or take a preview down again. Only when he asks: 'upload the preview for lead 3', 'put "
      "the redesign online', 'get me a link for that dentist', 'take the preview for lead 3 down'.",
      {**LEAD_PARAM, "action": {"type": "string", "enum": ["upload", "remove"], "description": "upload (default) or remove"}},
      ["lead"], label="preview upload")
def publish_preview(ctx: Ctx, lead: str, action: str = "upload") -> str:
    l = _resolve(lead)
    if not l:
        return "No saved lead matches that. Call leads with action list to see them."
    facts = l.get("facts") or {}
    old = facts.get("preview") or {}
    if action == "remove" and not old.get("slug"):
        return f"Nothing was removed: {l['name']} has no preview online."
    s = publish.settings()
    if action == "remove":
        ctx.progress(f"Taking the preview for {l['name']} down")
        gone = publish.remove(old["slug"], s)
        if _online(old["url"]):
            raise RuntimeError(f"I deleted {gone} files but {old['url']} still answers. Check the hosting.")
        store.update_lead(l["id"], facts=json.dumps({k: v for k, v in facts.items() if k != "preview"}))
        push_leads()
        return f"The preview for {l['name']} is offline ({gone} files deleted). Its link no longer works."
    folder = agency.LEADS / l["domain"] / "redesign"
    if not (folder / "index.html").exists():
        raise RuntimeError(f"There is no redesign for {l['name']} yet. Run redesign_site for lead {l['id']} first.")
    slug = old.get("slug") or publish.new_slug(l["name"] or l["domain"])      # uploading again keeps the same link
    url = f"{s['base_url']}/{slug}/"
    ctx.progress(f"Uploading the preview for {l['name']}")
    sent = publish.upload(folder, slug, s, say=ctx.progress)
    if not _online(url):
        cleaned = ""
        if not old.get("slug"):                            # do not leave files online that no lead knows about
            try:
                publish.remove(slug, s)
                cleaned = " I deleted them again."
            except Exception:  # noqa: BLE001
                cleaned = f" They are still in the folder {slug} on the server."
        raise RuntimeError(f"{sent} files were uploaded, but {url} does not show the page.{cleaned} The FTP account's "
                           f"folder is not the folder the website shows at {s['base_url']}: in the hosting panel, the "
                           "account's directory must be the website's own folder plus the preview folder (or set "
                           "leads.preview remote_dir and base_url in config.yaml to where it really is).")
    store.update_lead(l["id"], facts=json.dumps(dict(facts, preview={"slug": slug, "url": url})))
    push_leads()
    hub.emit("show_lead", id=l["id"])
    return (f"The preview for {l['name']} is online and I checked that it opens: {url} . It is not listed anywhere and "
            f"search engines are told to ignore it. The link is on lead {l['id']}; a new draft email will include it.")


OPT_OUT = {"en": "If this is not of interest, just say so and I will not write again.",
           "bg": "Ако това не Ви интересува, просто ми кажете и няма да Ви пиша повече."}


def _signature() -> str:
    b = config.get("leads.business", {}) or {}
    lines = [b.get("name") or config.get("owner.name", ""), b.get("role", ""),
             " · ".join(x for x in (b.get("email"), b.get("phone"), b.get("website")) if x), b.get("address", "")]
    return "\n".join(x for x in lines if x)


def _compose(lead: dict, language: str = "", instruction: str = "") -> dict:
    """Write or rewrite the lead's email (agency/outreach.py). Nothing is saved here: the caller decides."""
    from ..agency import outreach
    out = agency.LEADS / lead["domain"]
    b = config.get("leads.business", {}) or {}
    return outreach.compose({"facts": {}, "issues": [], **lead}, out, site_audit.load(out),
                            _signature() or b.get("name") or config.get("owner.name", ""),
                            language, instruction, previous=lead.get("outreach") or "")


def _draft(lead: dict) -> str:
    """The first email's text, as before: the opt-out line and the signature are always added by code."""
    return _compose(lead)["text"]


def _save_draft(lead: dict, made: dict, instruction: str = "") -> None:
    """Put the draft in the lead's folder, keeping the one it replaces."""
    from ..agency import outreach
    outreach.remember(agency.folder(lead["domain"]), made, instruction)


@tool("draft_outreach", "Write or rewrite the first email to a saved lead, in English or Bulgarian, from what was "
      "measured on their own site and the redesign if one was built. Saved on the lead for the user to send himself; "
      "ORION never sends email. Use for 'draft an email for lead 3', 'redraft it shorter', 'write it in Bulgarian', "
      "'make it about their phone page', 'less formal'.",
      {**LEAD_PARAM,
       "language": {"type": "string", "enum": ["", "en", "bg"], "description": "en or bg; empty = the language of their site, or of the current draft"},
       "instruction": {"type": "string", "description": "For a rewrite: how to change the current draft, in the user's words. Empty for a first draft"}},
      ["lead"], label="draft outreach")
def draft_outreach(ctx: Ctx, lead: str, language: str = "", instruction: str = "") -> str:
    l = _resolve(lead)
    if not l:
        return "No saved lead matches that. Call leads with action list to see them."
    again = bool(l.get("outreach")) and bool(instruction.strip() or language)
    ctx.progress(f"{'Rewriting' if again else 'Writing'} the email for {l['name']}")
    made = _compose(l, language if language in ("en", "bg") else "", instruction)
    _save_draft(l, made, instruction)
    text = made["text"]
    store.update_lead(l["id"], outreach=text, status="drafted" if l["status"] == "new" else l["status"])
    push_leads()
    hub.emit("show_lead", id=l["id"])
    to = f" Their public address is {l['emails'][0]}." if l["emails"] else " No public email was found for them."
    return (f"{'Rewritten' if again else 'Draft'} for {l['name']} ({l['domain']}) in {'Bulgarian' if made['language'] == 'bg' else 'English'}, "
            f"saved on lead {l['id']} for review; nothing was sent.{to} "
            + (f"Note: {made['note']} " if made["note"] else "")
            + ("The draft it replaces is kept. " if again else "") + f"Draft: {text[:400]}")


@tool("client_campaign", "The whole client search in one go, unattended: choose the kind of business (unless he names "
      "one), find, audit, judge, build a redesign for each of the best and draft an email to each. Nothing is sent. Use "
      "for 'get me clients', 'run a client campaign', 'do the whole thing'. Leave niche EMPTY unless he names a kind of "
      "business. Background, ten to twenty minutes.",
      {"niche": {"type": "string", "description": "Business type only if he named one, else empty"},
       "location": {"type": "string", "description": "Place only if he named one, else empty"},
       "count": {"type": "integer", "description": "Sites to audit (default 6, max 12)"},
       "redesigns": {"type": "integer", "description": "How many get a redesign and a draft (default 3, max 5)"},
       "three_d": {"type": "boolean", "description": "true only if he asks for 3D openings"},
       "upload": {"type": "boolean", "description": "true only if he says to upload or publish the previews"}},
      [], label="client campaign", background=True)
def client_campaign(ctx: Ctx, niche: str = "", location: str = "", count: int = 6, redesigns: int = 3, three_d: bool = False,
                    upload: bool = False) -> str:
    count = max(1, min(int(count or 6), int(config.get("leads.max_sites_per_run", 8)), 12))
    redesigns = max(1, min(int(redesigns or 3), 5))
    ctx.plan("choosing where to look", "finding businesses", "auditing websites", "building redesigns",
             *(["uploading previews"] if upload else []), "drafting emails")
    niche, location, chose = _target(ctx, niche, location)
    saved = _find(ctx, niche, location, count)
    if not saved:
        return f"{chose}I found no new business websites for {niche} in {location}. Try a different type or area."
    # Worth a redesign: the verdict says pitch (needs it, can pay, can be reached). If none do, the best of the
    # "maybe"s that can at least be written to, so a run is not wasted; never a "skip".
    worth = [l for l in saved if _fit(l)["verdict"] == "pitch"][:redesigns]
    if not worth:
        worth = [l for l in saved if _fit(l)["verdict"] == "maybe" and l["emails"] and not (l.get("facts") or {}).get("taken_over")][:1]
    done, failed, online = [], [], 0
    for i, lead in enumerate(worth, 1):
        ctx.stage("building redesigns", f"Redesign {i} of {len(worth)}: {lead['name']}")
        try:
            _redesign(ctx, lead, "3d" if three_d else "")
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "Cancelled":
                raise
            failed.append(f"{lead['name']}: {str(e)[:90]}")
            continue
        done.append(lead)
    if upload:                                             # only because he said so, in this request
        for i, lead in enumerate(done, 1):
            ctx.stage("uploading previews", f"Preview {i} of {len(done)}: {lead['name']}")
            try:
                publish_preview(ctx, str(lead["id"]), "upload")
                online += 1
            except Exception as e:  # noqa: BLE001
                if type(e).__name__ == "Cancelled":
                    raise
                failed.append(f"upload for {lead['name']}: {str(e)[:120]}")
    for i, lead in enumerate(done, 1):
        ctx.stage("drafting emails", f"Email {i} of {len(done)}: {lead['name']}")
        made = _compose(store.get_lead(lead["id"]))
        _save_draft(lead, made)
        text = made["text"]
        store.update_lead(lead["id"], outreach=text, status="drafted")
    push_leads()
    ready = " ".join(_brief(l) + ("." if l["emails"] else ". No public email: ring them.") for l in done)
    left = [l for l in saved if l not in worth]
    passed = " ".join(f"{l['name']}: {_fit(l)['reasons'][0]}." for l in left[:4])
    return (f"{chose}Audited {len(saved)} {niche} websites in {location}. {len(done)} have a redesign, a before and after picture, "
            f"a report and a draft email ready for your review. {ready or ''} "
            + (f"{online} preview{'s are' if online != 1 else ' is'} online, with the link in the email. " if upload else "")
            + (f"Not pitched: {passed} " if passed else "")
            + (f"Failed: {'; '.join(failed)}. " if failed else "")
            + "'Can pay' is judged from public signs on their site, not from their accounts. Nothing was sent.")


@tool("show_section_library", "Open ORION's library of website sections and elements in the browser: every design, to look "
      "through in any look, colour and screen width. Use for 'show me the section library', 'open the design library'.",
      {}, [], label="section library")
def show_section_library(ctx: Ctx) -> str:
    from ..agency import library
    if library.stale():
        ctx.progress("Building the library")
        library.build(say=ctx.progress)
    front = library.ROOT / "index.html"
    if not config.TEST:
        windows.open_in_chrome(front.as_uri())
    facts = json.loads((library.ROOT / "library.json").read_text(encoding="utf-8"))
    return (f"The section library is open: {facts['designs']} designs of {facts['kinds']} kinds, each shown in any of the nine looks. "
            f"It is the file {front}.")


SELFTEST = [("list_leads", {})]
