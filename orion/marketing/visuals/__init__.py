"""Generated visuals: branded image cards, before/after composites and short MP4 videos.

Everything is rendered locally from HTML templates (agent/visuals/templates) in the brand's own
fonts and colours, configured under `visuals:` in the brand profile. Showcases come from the
profile's `showcases:` list and are only used with owner_agreed or anonymized.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape

from ..brands import Brand
from ..config import DATA
from . import camera
from .render import Renderer

log = logging.getLogger(__name__)
TEMPLATE_DIR = Path(__file__).parent / "templates"
MEDIA = DATA / "media"

# name: (output type, needs a showcase, size override)
TEMPLATES = {
    "tip_card": ("image", False, None),
    "question_card": ("image", False, None),
    "offer_card": ("image", False, None),
    "screenshot_card": ("image", False, None),
    "before_after": ("image", True, None),
    "phone_pair": ("image", True, None),
    "tip_reel": ("video", False, None),
    "before_after_reel": ("video", True, None),
}

_env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=select_autoescape(["html"]))


def _highlight(text) -> Markup:
    """*words* in a headline are shown in the accent colour."""
    safe = str(escape(text or ""))
    return Markup(re.sub(r"\*([^*]+)\*", r"<em>\1</em>", safe).replace("*", ""))


_env.filters["hl"] = _highlight


def themes(brand: Brand) -> dict:
    v = brand.data.get("visuals") or {}
    t = v.get("themes") or {}
    if not t:  # older profiles: a single colour set
        t = {"default": {"mode": "light", "heading": "serif", "colors": v.get("colors") or {}}}
    return t


def theme_rotation(brand: Brand) -> list[str]:
    t = themes(brand)
    rot = [n for n in ((brand.data.get("visuals") or {}).get("theme_rotation") or []) if n in t]
    return rot or list(t)


def choose_theme(brand: Brand, offset: int = 0) -> str:
    """Rotate evenly: the next theme after those already used by this brand's posts."""
    from .. import db  # local import to avoid a cycle
    rot = theme_rotation(brand)
    used = db.theme_counts(brand.slug, rot)
    order = sorted(range(len(rot)), key=lambda i: (used.get(rot[i], 0), i))
    return rot[order[offset % len(rot)]] if offset else rot[order[0]]


def enabled(brand: Brand) -> bool:
    return bool((brand.data.get("visuals") or {}).get("enabled"))


def usable_showcases(brand: Brand) -> list[dict]:
    out = []
    for s in brand.data.get("showcases") or []:
        if s.get("owner_agreed") or s.get("anonymized"):
            out.append(s)
    return out


def choose_template(brand: Brand, kind: str, slot: int) -> str:
    """Rotate through the kind's templates; skip showcase templates when no showcase is usable."""
    by_kind = (brand.data.get("visuals") or {}).get("by_kind") or {}
    options = [t for t in by_kind.get(kind, ["tip_card"]) if t in TEMPLATES]
    if not usable_showcases(brand):
        options = [t for t in options if not TEMPLATES[t][1]] or ["screenshot_card"]
    week = datetime.now().isocalendar().week
    return options[(week + slot) % len(options)] if options else "tip_card"


def pick_showcase(brand: Brand, sid: str | None = None, seed: int = 0) -> dict | None:
    """A usable showcase: the one named `sid`, otherwise rotate through them by `seed`."""
    shows = usable_showcases(brand)
    if sid:
        named = [s for s in shows if s.get("id") == sid]
        if named:
            return named[0]
    return shows[seed % len(shows)] if shows else None


def showcase_brief(s: dict) -> str:
    named = bool(s.get("owner_agreed"))
    who = f"{s.get('name')} ({s.get('site')}), {s.get('about', '')}" if named else \
        "a real business (do NOT name or identify it; it is shown blurred)"
    scores = ", ".join(f"{k} {v}" for k, v in (s.get("scores") or {}).items())
    return (f"The visual shows a before/after redesign of {who}. Before: {s.get('before_notes', '')} "
            f"After: {s.get('after_notes', '')}" + (f" Scores of the original page: {scores}." if scores else ""))


# ---- context ---------------------------------------------------------------------------

def _fonts_css(brand: Brand) -> str:
    d = brand.dir / ((brand.data.get("visuals") or {}).get("fonts_dir") or "assets/fonts")
    css = []
    for f in sorted(d.glob("*.woff2")):
        m = re.match(r"(.+?)-(?:latin|cyrillic)-(\d+)-(normal|italic)$", f.stem)
        if not m:
            continue
        family = " ".join(w.capitalize() for w in m.group(1).split("-"))
        data = base64.b64encode(f.read_bytes()).decode()
        css.append(f"@font-face{{font-family:'{family}';font-weight:{m.group(2)};font-style:{m.group(3)};"
                   f"src:url(data:font/woff2;base64,{data}) format('woff2');}}")
    return "\n".join(css)


def _logo_svg(brand: Brand) -> str:
    v = brand.data.get("visuals") or {}
    p = brand.dir / v.get("logo_svg", "")
    if v.get("logo_svg") and p.exists():
        svg = p.read_text(encoding="utf-8")
        return re.sub(r"<metadata>.*?</metadata>", "", svg, flags=re.S)
    return ""


def _uri(brand: Brand, rel: str | None) -> str:
    if not rel:
        return ""
    p = Path(rel)
    p = p if p.is_absolute() else brand.dir / p
    return p.resolve().as_uri() if p.exists() else ""


def _shots(brand: Brand) -> dict:
    v = brand.data.get("visuals") or {}
    out = {}
    for name, cfg in (v.get("screenshots") or {}).items():
        try:
            out[name] = camera.screenshot(cfg["url"], cfg.get("device", "desktop"),
                                          max_age_days=v.get("max_age_days", 7)).resolve().as_uri()
        except Exception as e:  # noqa: BLE001
            log.warning("Screenshot %s failed: %s", name, e)
            fallback = next((a for a in brand.assets() if "home" in a["file"]), None)
            out[name] = Path(fallback["path"]).as_uri() if fallback else ""
    return out


# Scene lengths (seconds) of the before/after reel, modelled on the brand's own reels:
# calm scenes held long enough to read, one wipe from the original to the redesign.
REEL_SCENES = {"hook": 3.2, "before": 4.6, "after": 4.8, "steps": 5.0}


def build_context(brand: Brand, template: str, spec: dict, showcase: dict | None, theme: str | None = None) -> dict:
    v = brand.data.get("visuals") or {}
    all_themes = themes(brand)
    theme = theme if theme in all_themes else theme_rotation(brand)[0]
    th = dict(all_themes[theme])
    is_video = TEMPLATES[template][0] == "video"
    reel = bool(is_video and v.get("reel_size"))
    w, h = v["reel_size"] if reel else v.get("size", [1080, 1350])
    sc = None
    if showcase:
        sc = dict(showcase)
        for k in ("before", "after", "before_full", "after_full", "before_phone", "after_phone",
                  "before_phone_full", "after_phone_full"):
            sc[k] = _uri(brand, showcase.get(k))
        sc["blur"] = not showcase.get("owner_agreed")
    needs_shots = template in ("screenshot_card",)
    n_points = len((spec.get("points") or [])[:3])
    end_at = 1.6 + 1.5 * n_points + 1.2
    scenes, steps = [], []
    if template == "before_after_reel" and showcase:
        steps = (v.get("steps") or [])[:3]
        t = 0.0
        for name, length in REEL_SCENES.items():
            if name == "steps" and not steps:
                continue
            scenes.append({"id": name, "a": round(t, 2), "b": round(t + length, 2)})
            t += length
        end_at = t
    return {
        "end_at": round(end_at, 2), "reel": reel, "scenes": scenes, "steps": steps,
        "W": w, "H": h, "c": th.get("colors") or {}, "theme": th, "theme_name": theme, "fonts_css": _fonts_css(brand), "logo": _logo_svg(brand),
        "brand_name": brand.name, "footer": v.get("footer", ""), "spec": spec, "sc": sc,
        "shots": _shots(brand) if needs_shots else {}, "plans": v.get("offer_plans") or [],
    }


def image_size(p: Path) -> tuple[int, int] | None:
    """Width/height of a PNG, JPEG or WebP without extra libraries."""
    try:
        b = p.read_bytes()
    except OSError:
        return None
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        t = b[12:16]
        if t == b"VP8X":
            return 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
        if t == b"VP8 ":
            return int.from_bytes(b[26:28], "little") & 0x3FFF, int.from_bytes(b[28:30], "little") & 0x3FFF
        if t == b"VP8L":
            bits = int.from_bytes(b[21:25], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if b[:2] == b"\xff\xd8":
        i = 2
        while i < len(b) - 9:
            if b[i] != 0xFF:
                i += 1
                continue
            m, ln = b[i + 1], int.from_bytes(b[i + 2:i + 4], "big")
            if m in (0xC0, 0xC1, 0xC2):
                return int.from_bytes(b[i + 7:i + 9], "big"), int.from_bytes(b[i + 5:i + 7], "big")
            i += 2 + ln
    return None


# ---- entry points ----------------------------------------------------------------------

def default_spec(post: dict) -> dict:
    first = post["text"].strip().split("\n")[0]
    return {"label": post["kind"].replace("_", " ").title(), "headline": first[:90], "points": []}


def render(brand: Brand, post: dict, template: str, spec: dict | None = None,
           showcase_id: str | None = None, theme: str | None = None) -> list[str]:
    if template not in TEMPLATES:
        raise ValueError(f"Unknown template {template}")
    kind, needs_sc, _ = TEMPLATES[template]
    spec = spec or default_spec(post)
    showcase = pick_showcase(brand, showcase_id) if needs_sc else None
    if needs_sc and not showcase:
        raise ValueError("No usable showcase (needs owner_agreed or anonymized in the profile).")
    ctx = build_context(brand, template, spec, showcase, theme or post.get("theme"))
    html = _env.get_template(f"{template}.html").render(**ctx)
    MEDIA.mkdir(parents=True, exist_ok=True)
    stem = f"post{post.get('id', 0)}-{template}-{ctx['theme_name']}-{datetime.now():%Y%m%d-%H%M%S}"
    with Renderer() as r:
        if kind == "video":
            out = r.mp4(html, (ctx["W"], ctx["H"]), MEDIA / f"{stem}.mp4")
        else:
            out = r.png(html, (ctx["W"], ctx["H"]), MEDIA / f"{stem}.png")
        audio_cfg = (brand.data.get("visuals") or {}).get("audio") or {}
        if kind == "video" and audio_cfg.get("enabled", False):
            from .audio import add_soundtrack
            add_soundtrack(out, ctx["end_at"] + 3.0, sound_events(template, ctx), audio_cfg,
                           brand.dir / audio_cfg.get("music_dir", "music"), seed=int(post.get("id") or 0))
    log.info("Rendered %s for post %s -> %s", template, post.get("id"), out)
    return [str(out)]


def sound_events(template: str, ctx: dict) -> list[dict]:
    """When each sound effect plays, matching the animation timings in the templates."""
    ev = []
    end = ctx["end_at"]
    if template == "before_after_reel":
        sc = {s["id"]: s for s in ctx["scenes"]}
        show = ctx["sc"] or {}
        if "before" in sc:
            ev.append({"sfx": "swell", "t": sc["before"]["a"], "lead": 0.45})
            for i in range(len((show.get("issues") or [show.get("before_notes")])[:4])):
                ev.append({"sfx": "pop", "t": sc["before"]["a"] + 0.9 + 0.45 * i + 0.06})
        if "after" in sc:
            # the wipe runs right -> left over 1.1 s starting 0.15 s into the scene
            ev.append({"sfx": "whoosh", "t": sc["after"]["a"] + 0.15, "length": 1.35, "lead": 0.1,
                       "pan_from": 0.7, "pan_to": -0.7})
            for i in range(len((show.get("wins") or [show.get("after_notes")])[:4])):
                ev.append({"sfx": "pop", "t": sc["after"]["a"] + 1.4 + 0.45 * i + 0.06})
        if "steps" in sc:
            ev.append({"sfx": "swell", "t": sc["steps"]["a"], "lead": 0.45})
            for i in range(len(ctx.get("steps") or [])):
                ev.append({"sfx": "pop", "t": sc["steps"]["a"] + 0.4 + 0.5 * i + 0.06})
    elif template == "tip_reel":
        for i in range(len((ctx["spec"].get("points") or [])[:3])):
            ev.append({"sfx": "pop", "t": 1.6 + 1.5 * i + 0.06})
    ev.append({"sfx": "chime", "t": end + 0.15})
    return ev


def render_variants(brand: Brand, post: dict, template: str, spec: dict | None = None,
                    showcase_id: str | None = None) -> dict[str, list[str]]:
    """Render the visual once per colour theme (light and dark) so either can be used."""
    out = {}
    for theme in theme_rotation(brand):
        out[theme] = render(brand, post, template, spec, showcase_id, theme)
    return out


def apply_variants(post: dict, variants: dict[str, list[str]], theme: str) -> dict:
    """DB fields for a post that uses `theme`, keeping uploads and screenshots attached to it."""
    keep = [m for m in (post.get("image_path") or "").splitlines() if m and Path(m).parent != MEDIA]
    old = [m for paths in json.loads(post.get("variants") or "{}").values() for m in paths]
    for f in old + [m for m in (post.get("image_path") or "").splitlines() if Path(m).parent == MEDIA]:
        if f not in [m for paths in variants.values() for m in paths]:
            Path(f).unlink(missing_ok=True)          # replaced generated files
    theme = theme if theme in variants else next(iter(variants))
    return {"theme": theme, "variants": json.dumps(variants), "image_path": "\n".join(variants[theme] + keep)}


def spec_json(spec: dict) -> str:
    return json.dumps(spec, ensure_ascii=False)
