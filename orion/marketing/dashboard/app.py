"""Approval dashboard (localhost only)."""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import json

from .. import db, llm, planner, runner, visuals
from ..visuals import camera
from ..brands import asset_usable, list_brands, load_brand
from ..config import ROOT, UPLOADS, settings
from ..notify import notify
from ..publishers import compose_text
from ..publishers.base import images_of

log = logging.getLogger(__name__)
HERE = Path(__file__).parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
app = FastAPI(title="Marketing Agent")
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

PREFIX = "/marketing"          # where orion/server.py mounts these pages
STATE = {"runner_enabled": False}


# ---- helpers -----------------------------------------------------------------------------

def local(ts: str | None, tz, fmt: str = "%a %d %b, %H:%M") -> str:
    return db.parse(ts).astimezone(tz).strftime(fmt) if ts else "-"


templates.env.filters["local"] = local
templates.env.globals["compose_text"] = compose_text
templates.env.globals["images_of"] = images_of
templates.env.globals["quote"] = quote
templates.env.globals["root"] = PREFIX
templates.env.globals["is_video"] = lambda p: Path(p).suffix.lower() in (".mp4", ".webm", ".mov")
templates.env.globals["css_v"] = int((HERE / "static" / "style.css").stat().st_mtime)
MEDIA_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm", ".mov")


def back(url: str, msg: str = "", err: bool = False) -> RedirectResponse:
    if msg:
        url += ("&" if "?" in url else "?") + ("err=" if err else "msg=") + quote(msg)
    return RedirectResponse(PREFIX + url, status_code=303)


def ctx(request: Request, brand=None, **kw) -> dict:
    brands = list_brands()
    return {
        "request": request, "brands": brands, "brand": brand,
        "unseen": len(db.notifications(unseen_only=True)),
        "runner_on": STATE["runner_enabled"],
        "runner_stopping": runner.is_stopping(),
        "msg": request.query_params.get("msg"), "err": request.query_params.get("err"),
        **kw,
    }


def get_post_or_404(pid: int) -> dict:
    p = db.get_post(pid)
    if not p:
        raise HTTPException(404, "No such post")
    return p


def image_problems(post: dict) -> list[str]:
    """Showcase images of real businesses need consent or anonymization."""
    brand = load_brand(post["brand"])
    by_path = {a["path"]: a for a in brand.assets()}
    out = []
    for img in images_of(post):
        a = by_path.get(str(Path(img).resolve()))
        if a and not asset_usable(a):
            out.append(f"{Path(img).name} shows a real business ({a.get('business', 'unknown')}) without "
                       f"owner_agreed or anonymized in the profile.")
        if not Path(img).exists():
            out.append(f"{Path(img).name} does not exist.")
    return out


# ---- pages -------------------------------------------------------------------------------

@app.post("/api/runner/stop")
def stop_runner_api():
    runner.stop()
    STATE["runner_enabled"] = False
    return {"message": "Runner stop requested. Any publish already underway will finish. "
                       "These pages stay open. Restart ORION to run the queue again."}


@app.post("/runner/stop")
def stop_runner():
    return back("/", stop_runner_api()["message"])


@app.get("/", response_class=HTMLResponse)
def home():
    brands = list_brands()
    if not brands:
        return HTMLResponse("No brands yet. Create brands/&lt;slug&gt;/profile.yaml.")
    return RedirectResponse(f"{PREFIX}/brand/{brands[0].slug}")


@app.get("/brand/{slug}", response_class=HTMLResponse)
def brand_page(request: Request, slug: str):
    brand = load_brand(slug)
    posts = db.list_posts(brand=slug, statuses=["draft", "approved", "scheduled", "posting", "failed"])
    groups = {s: [p for p in posts if p["status"] == s] for s in ["failed", "draft", "approved", "scheduled", "posting"]}
    ok, llm_msg = llm.check()
    warnings = []
    for name, ch in brand.channels().items():
        if ch.get("publisher") == "facebook_browser" and not ch.get("page_url"):
            warnings.append(f"Set channels.{name}.page_url in brands/{slug}/profile.yaml before posting.")
    blocked = [a for a in brand.assets() if not a["usable"]]
    tomorrow = (datetime.now(brand.tz).date() + timedelta(days=1)).isoformat()
    return templates.TemplateResponse(request, "brand.html", ctx(
        request, brand, groups=groups, llm_ok=ok, llm_msg=llm_msg, warnings=warnings, blocked=blocked,
        job=db.latest_job("plan", slug), tomorrow=tomorrow, tz=brand.tz))


@app.get("/brand/{slug}/job", response_class=HTMLResponse)
def job_status(request: Request, slug: str):
    return templates.TemplateResponse(request, "_job.html", {"request": request, "job": db.latest_job("plan", slug),
                                                    "brand": load_brand(slug)})


@app.post("/brand/{slug}/plan")
def plan(slug: str, start: str = Form("")):
    job = db.latest_job("plan", slug)
    if job and job["status"] == "running":
        return back(f"/brand/{slug}", "A plan is already being generated.", True)
    start_d = date.fromisoformat(start) if start else None
    from .. import live
    answer = live.generate(slug, start_d)
    return back(f"/brand/{slug}", "" if answer == "started" else answer, answer != "started")


@app.get("/brand/{slug}/calendar", response_class=HTMLResponse)
def calendar(request: Request, slug: str, offset: int = 0):
    brand = load_brand(slug)
    today = datetime.now(brand.tz).date()
    monday = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
    days = [monday + timedelta(days=i) for i in range(7)]
    start = datetime.combine(monday, datetime.min.time(), brand.tz)
    posts = db.list_posts(brand=slug, start=db.iso(start), end=db.iso(start + timedelta(days=7)))
    by_day = {d: [] for d in days}
    for p in posts:
        d = db.parse(p["scheduled_at"]).astimezone(brand.tz).date()
        if d in by_day:
            by_day[d].append(p)
    return templates.TemplateResponse(request, "calendar.html", ctx(
        request, brand, days=days, by_day=by_day, offset=offset, today=today, tz=brand.tz))


@app.get("/brand/{slug}/history", response_class=HTMLResponse)
def history(request: Request, slug: str):
    brand = load_brand(slug)
    posts = db.list_posts(brand=slug, statuses=["posted", "failed", "rejected"], order="recent")
    return templates.TemplateResponse(request, "history.html", ctx(request, brand, posts=posts, tz=brand.tz))


@app.get("/notifications", response_class=HTMLResponse)
def notifications(request: Request):
    items = db.notifications()
    page = templates.TemplateResponse(request, "notifications.html", ctx(request, None, items=items))
    db.mark_notifications_seen()
    return page


@app.get("/post/{pid}", response_class=HTMLResponse)
def post_page(request: Request, pid: int):
    p = get_post_or_404(pid)
    brand = load_brand(p["brand"])
    local_dt = local(p["scheduled_at"], brand.tz, "%Y-%m-%dT%H:%M") if p["scheduled_at"] else ""
    waiting = posting_wait_message(p, brand) if p["status"] == "scheduled" else ""
    return templates.TemplateResponse(request, "post.html", ctx(
        request, brand, p=p, tz=brand.tz, local_dt=local_dt, events=db.events(pid), waiting=waiting,
        problems=image_problems(p), assets=brand.assets(), max_chars=63206,
        vis_on=visuals.enabled(brand), vis_templates=list(visuals.TEMPLATES),
        spec=json.loads(p["visual"]) if p.get("visual") else visuals.default_spec(p),
        showcases=visuals.usable_showcases(brand), vis_themes=list(visuals.themes(brand)),
        variants=json.loads(p.get("variants") or "{}")))


# ---- post actions ------------------------------------------------------------------------

@app.post("/post/{pid}/save")
async def save(pid: int, text: str = Form(...), hashtags: str = Form(""), link: str = Form(""),
               when: str = Form(""), images: list[str] = Form([]), add_asset: str = Form(""),
               upload: UploadFile | None = None, then: str = Form("save")):
    p = get_post_or_404(pid)
    if p["status"] in ("posted", "posting"):
        return back(f"/post/{pid}", "This post can no longer be edited.", True)
    brand = load_brand(p["brand"])
    imgs = [i for i in images if i]
    if add_asset:
        imgs.append(add_asset)
    if upload is not None and upload.filename:
        ext = Path(upload.filename).suffix.lower()
        if ext not in MEDIA_EXT:
            return back(f"/post/{pid}", "Only image or video files can be attached.", True)
        UPLOADS.mkdir(parents=True, exist_ok=True)
        dest = UPLOADS / f"post{pid}-{datetime.now():%Y%m%d%H%M%S}{ext}"
        dest.write_bytes(await upload.read())
        imgs.append(str(dest))
    fields = dict(text=text.replace("\r\n", "\n").strip(), hashtags=hashtags.strip(), link=link.strip(),
                  image_path="\n".join(dict.fromkeys(imgs)))
    if when:
        at = datetime.fromisoformat(when).replace(tzinfo=brand.tz)
        if db.iso(at) != p["scheduled_at"]:
            late = int((brand.data.get("cadence") or {}).get("late_minutes", 120))
            fields["scheduled_at"] = db.iso(at)
            fields["window_end"] = db.iso(at + timedelta(minutes=late))
    else:
        fields["scheduled_at"] = None
        fields["window_end"] = None
    db.update_post(pid, **fields)
    db.log(pid, "info", "Edited")
    if then == "approve":
        return approve(pid, next="")
    return back(f"/post/{pid}", "Saved.")


@app.post("/post/{pid}/approve")
def approve(pid: int, next: str = Form("")):
    p = get_post_or_404(pid)
    dest = next or f"/post/{pid}"
    if p["status"] not in ("draft", "failed", "approved", "rejected"):
        return back(dest, f"Cannot approve a post that is {p['status']}.", True)
    probs = image_problems(p)
    if probs:
        return back(dest, "Not approved: " + " ".join(probs), True)
    now = db.now_utc()
    status = "approved"
    if p["scheduled_at"]:
        if p["window_end"] and db.parse(p["window_end"]) < now:
            return back(dest, "Its time has passed. Pick a new time, then approve.", True)
        status = "scheduled"
    db.update_post(pid, status=status, approved_at=db.iso(now), error=None)
    db.log(pid, "info", f"Approved -> {status}")
    runner.WAKE.set()
    return back(dest, "Approved and scheduled." if status == "scheduled" else "Approved. Set a time to schedule it.")


@app.post("/post/{pid}/unapprove")
def unapprove(pid: int, next: str = Form("")):
    p = get_post_or_404(pid)
    if p["status"] in ("approved", "scheduled"):
        db.update_post(pid, status="draft", approved_at=None)
        db.log(pid, "info", "Moved back to draft")
    return back(next or f"/post/{pid}", "Back to draft.")


@app.post("/post/{pid}/reject")
def reject(pid: int, next: str = Form("")):
    p = get_post_or_404(pid)
    if p["status"] in ("posted", "posting"):
        return back(next or f"/post/{pid}", "Too late to reject.", True)
    db.update_post(pid, status="rejected", approved_at=None)
    db.log(pid, "info", "Rejected")
    return back(next or f"/brand/{p['brand']}", f"Post #{pid} rejected.")


@app.post("/post/{pid}/delete")
def delete(pid: int):
    p = get_post_or_404(pid)
    if p["status"] == "posting":
        return back(f"/post/{pid}", "It is being posted right now.", True)
    db.delete_post(pid)
    return back(f"/brand/{p['brand']}", f"Post #{pid} deleted.")


@app.post("/post/{pid}/postnow")
def post_now(pid: int):
    p = get_post_or_404(pid)
    if p["status"] not in ("approved", "scheduled") or not p["approved_at"]:
        return back(f"/post/{pid}", "Approve it first.", True)
    if not STATE["runner_enabled"]:
        return back(f"/post/{pid}", "The runner is off. Restart ORION to switch it back on.", True)
    now = db.now_utc()
    db.update_post(pid, status="scheduled", scheduled_at=db.iso(now), window_end=db.iso(now + timedelta(hours=1)))
    db.log(pid, "info", "Post now requested")
    runner.WAKE.set()
    waiting = posting_wait_message({**p, "window_end": db.iso(now + timedelta(hours=1))}, load_brand(p["brand"]))
    return back(f"/post/{pid}", "Queued. " + (waiting or "The runner will open Chrome when it picks up this post."))


def posting_wait_message(post: dict, brand) -> str:
    until, reason = runner.posting_delay(post["channel"])
    if not reason:
        return ""
    message = reason
    if until:
        message += f" Earliest eligible time: {local(db.iso(until), brand.tz)} ({brand.tz})."
        message += " Chrome opens after the runner's next check once eligible."
        if post.get("window_end") and until > db.parse(post["window_end"]):
            message += " This is after the posting window; choose a later time and approve again."
    return message


@app.post("/post/{pid}/dryrun")
def dry_run(pid: int):
    p = get_post_or_404(pid)
    if p["status"] == "posting":
        return back(f"/post/{pid}", "It is being posted right now.", True)
    threading.Thread(target=runner.publish_post, args=(p,), kwargs={"dry_run": True}, daemon=True).start()
    return back(f"/post/{pid}", "Dry run started: Chrome opens, fills the post, and stops before Post. "
                                "Refresh this page in a minute for the screenshot.")


@app.post("/post/{pid}/mark-posted")
def mark_posted(pid: int):
    p = get_post_or_404(pid)
    if p["status"] != "failed":
        return back(f"/post/{pid}", "Only failed posts can be marked as posted by hand.", True)
    db.update_post(pid, status="posted", posted_at=db.iso(db.now_utc()), error=None)
    db.log(pid, "info", "Marked as posted by hand")
    return back(f"/post/{pid}", "Marked as posted.")


@app.post("/post/{pid}/visual")
def render_visual(pid: int, template: str = Form(...), label: str = Form(""), headline: str = Form(""),
                  points: str = Form(""), showcase: str = Form(""), theme: str = Form("")):
    p = get_post_or_404(pid)
    if p["status"] in ("posted", "posting"):
        return back(f"/post/{pid}", "This post can no longer be edited.", True)
    if template not in visuals.TEMPLATES:
        return back(f"/post/{pid}", "Unknown template.", True)
    spec = {"label": label.strip(), "headline": headline.strip(),
            "points": [x.strip() for x in points.splitlines() if x.strip()][:3]}
    brand = load_brand(p["brand"])
    theme = theme if theme in visuals.themes(brand) else (p.get("theme") or visuals.choose_theme(brand))
    db.update_post(pid, template=template, visual=visuals.spec_json(spec), theme=theme)

    def work():
        try:
            # Light and dark versions; uploads and captured screenshots stay attached.
            variants = visuals.render_variants(brand, db.get_post(pid), template, spec, showcase or None)
            db.update_post(pid, **visuals.apply_variants(db.get_post(pid), variants, theme))
            db.log(pid, "info", f"Visual rendered: {template} ({', '.join(variants)}; using {theme})")
        except Exception as e:  # noqa: BLE001
            log.exception("Render failed")
            db.log(pid, "error", f"Visual {template} failed: {e}")
            notify("Visual failed", f"#{pid}: {e}", pid)

    threading.Thread(target=work, daemon=True).start()
    kind = visuals.TEMPLATES[template][0]
    return back(f"/post/{pid}", f"Rendering the {kind}... refresh in {'about 20 seconds' if kind == 'video' else 'a few seconds'}.")


@app.post("/post/{pid}/variant")
def use_variant(pid: int, theme: str = Form(...)):
    """Switch between the light and dark version of the post's visual."""
    p = get_post_or_404(pid)
    if p["status"] in ("posted", "posting"):
        return back(f"/post/{pid}", "This post can no longer be edited.", True)
    variants = json.loads(p.get("variants") or "{}")
    if theme not in variants:
        return back(f"/post/{pid}", "That version has not been rendered.", True)
    db.update_post(pid, **visuals.apply_variants(p, variants, theme))
    db.log(pid, "info", f"Using the {theme} version")
    return back(f"/post/{pid}", f"Now using the {theme} version.")


@app.post("/post/{pid}/capture")
def capture(pid: int, url: str = Form(...), device: str = Form("desktop")):
    p = get_post_or_404(pid)
    if p["status"] in ("posted", "posting"):
        return back(f"/post/{pid}", "This post can no longer be edited.", True)
    if not url.startswith(("http://", "https://")):
        return back(f"/post/{pid}", "Enter a full address starting with https://", True)
    try:
        shot = camera.capture_for_post(url, device, pid)
    except Exception as e:  # noqa: BLE001
        return back(f"/post/{pid}", f"Screenshot failed: {e}", True)
    db.update_post(pid, image_path="\n".join(images_of(p) + [str(shot)]))
    db.log(pid, "info", f"Screenshot added: {url} ({device})")
    return back(f"/post/{pid}", "Screenshot added.")


# ---- files -------------------------------------------------------------------------------

@app.get("/file")
def file(path: str):
    p = Path(path).resolve()
    if ROOT.resolve() not in p.parents or not p.is_file() or p.suffix.lower() not in MEDIA_EXT:
        raise HTTPException(404)
    return FileResponse(p)


def run(with_runner: bool = True) -> None:
    import socket
    import uvicorn
    cfg = settings()["dashboard"]
    with socket.socket() as s:
        if s.connect_ex((cfg["host"], int(cfg["port"]))) == 0:
            print(f"Already running at http://{cfg['host']}:{cfg['port']}")
            return
    db.init()
    if with_runner:
        STATE["runner_enabled"] = True
        runner.start_thread()
    try:
        uvicorn.run(app, host=cfg["host"], port=int(cfg["port"]), log_level="warning")
    finally:
        runner.stop()
        STATE["runner_enabled"] = False
