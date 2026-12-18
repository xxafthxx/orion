"""Weekly planner + writer: picks slots and post kinds, then asks the local LLM for copy."""
from __future__ import annotations

import json
import logging
import random
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl

from . import db, llm, visuals
from .brands import Brand, load_brand

log = logging.getLogger(__name__)
# Set by live.install(): PROGRESS(event, **data) for each step, WRITER(slot, channel) -> callback for streamed text.
PROGRESS = None
WRITER = None


def _tell(event: str, **data) -> None:
    if PROGRESS:
        try:
            PROGRESS(event, **data)
        except Exception:  # noqa: BLE001  (display only)
            log.exception("progress callback")


DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

KIND_GUIDE = {
    "tip": "A practical website tip the reader can check on their own site today (design, mobile, speed, "
           "clarity, trust, contact details, calls to action, SEO basics). Teach first; mention the tool only "
           "lightly at the end.",
    "showcase": "A before/after redesign showcase: what was wrong with the original page and what the redesign "
                "changed (headline, layout, calls to action, mobile). Concrete, visual language.",
    "offer": "Present one offer clearly: what you get, the price if relevant, how long it takes, and the "
             "guarantee. Honest and low-pressure.",
    "question": "An engagement question that invites comments from business owners about their website "
                "(e.g. what annoys them on other sites, what they'd change first). Short. Do not sell.",
}

# Per-channel writing rules. A brand can override with channels.<name>.style in its profile.
CHANNEL_STYLE = {
    "facebook_page": "Facebook Page post. 40-90 words, shorter is better. Hook in the first line (it shows before 'See more'). "
                     "Short paragraphs separated by blank lines. Conversational. No markdown (no **bold**, "
                     "no bullet asterisks; plain line breaks or simple emoji bullets are fine).",
    "linkedin": "LinkedIn post for business owners and web professionals. 80-160 words. A strong first line (it shows "
                "before 'see more'), then short paragraphs separated by blank lines. Professional and specific: one "
                "concrete observation or number, what it means for the reader's business, one clear next step. "
                "No markdown, no emoji bullets, at most one emoji. Write it differently from the Facebook version.",
    "instagram": "Instagram Reel caption. 30-60 words. First line is the hook. Casual and direct. The link is not "
                 "clickable in captions, so say 'link in bio' instead of pasting an address.",
}

CHANNEL_UTM_SOURCE = {"facebook_page": "facebook", "linkedin": "linkedin", "instagram": "instagram"}

TOPICS_SCHEMA = {
    "type": "object",
    "properties": {"posts": {"type": "array", "items": {
        "type": "object",
        "properties": {"kind": {"type": "string"}, "topic": {"type": "string"}},
        "required": ["kind", "topic"]}}},
    "required": ["posts"],
}

POST_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["text", "hashtags"],
}

POST_SCHEMA_VISUAL = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "visual": {"type": "object", "properties": {
            "label": {"type": "string"}, "headline": {"type": "string"},
            "points": {"type": "array", "items": {"type": "string"}}},
            "required": ["label", "headline", "points"]},
    },
    "required": ["text", "hashtags", "visual"],
}

_VIS = ('Also fill "visual": the text printed on the image of the post. "label": 1-3 words shown small at the top '
        '(e.g. "Website tip"). "headline": the hook, max 9 words, no hashtags, no emojis; wrap the 1-3 most '
        'important words in *asterisks* so they are highlighted (e.g. "Is your site *costing you customers*?"). ')
VISUAL_RULES = {
    "tip": _VIS + '"points": exactly 3 short steps or checks, max 6 words each.',
    "use_case": _VIS + '"points": one short sentence (max 12 words) saying what that person gets.',
    "question": _VIS + '"headline": the question itself, max 14 words. "points": [].',
    "offer": _VIS + '"points": [] (the prices are added by the design).',
    "_": _VIS + '"points": [] unless a short list really helps.',
}


def _clean_spec(spec: dict, kind: str) -> dict:
    clean = lambda t: re.sub(r"\s+", " ", re.sub(r"#\w+|https?://\S+", "", str(t))).strip(" .") if t else ""
    head = clean(spec.get("headline"))
    if kind == "question" and head and not head.endswith("?"):
        head += "?"
    pts = [clean(p) for p in (spec.get("points") or []) if clean(p)][:3]
    return {"label": clean(spec.get("label"))[:28], "headline": head[:120], "points": pts}


VISUAL_ONLY_SCHEMA = {"type": "object", "properties": {"visual": POST_SCHEMA_VISUAL["properties"]["visual"]},
                      "required": ["visual"]}


def add_visual(pid: int, template: str | None = None, theme: str | None = None) -> list[str]:
    """Write the image text for an existing post with the LLM and render its visual."""
    post = db.get_post(pid)
    brand = load_brand(post["brand"])
    slot = post["id"]
    template = template or post.get("template") or visuals.choose_template(brand, post["kind"], slot)
    showcase = visuals.pick_showcase(brand, seed=pid) if visuals.TEMPLATES[template][1] else None
    note = visuals.showcase_brief(showcase) if showcase else ""
    data = llm.chat_json(brand_brief(brand), f"""Here is a finished {post['kind']} post:

{post['text']}

{note}
{VISUAL_RULES.get(post['kind'], VISUAL_RULES['_'])}
The image text must agree with the post and only use facts given above.

Return JSON: {{"visual": {{"label": "...", "headline": "...", "points": ["..."]}}}}""", VISUAL_ONLY_SCHEMA)
    spec = _clean_spec(data.get("visual") or {}, post["kind"])
    theme = theme or post.get("theme") or visuals.choose_theme(brand)
    db.update_post(pid, template=template, visual=visuals.spec_json(spec), theme=theme)
    variants = visuals.render_variants(brand, db.get_post(pid), template, spec, showcase["id"] if showcase else None)
    cur = db.get_post(pid)
    # Drop old fallback brand images that the planner attached before visuals existed.
    cur["image_path"] = "\n".join(m for m in (cur.get("image_path") or "").splitlines()
                                  if Path(m).parent != brand.dir / "assets")
    db.update_post(pid, **visuals.apply_variants(cur, variants, theme))
    db.log(pid, "info", f"Visual rendered: {template} ({', '.join(variants)}; using {theme})")
    return variants[theme] if theme in variants else next(iter(variants.values()))


def rerender_variants(pid: int) -> dict[str, list[str]]:
    """Re-render an existing post's visual in every theme, keeping its text, template and chosen theme."""
    post = db.get_post(pid)
    brand = load_brand(post["brand"])
    if not post.get("template"):
        return {"": add_visual(pid)}
    spec = json.loads(post["visual"]) if post.get("visual") else visuals.default_spec(post)
    showcase = visuals.pick_showcase(brand, seed=pid) if visuals.TEMPLATES[post["template"]][1] else None
    variants = visuals.render_variants(brand, post, post["template"], spec, showcase["id"] if showcase else None)
    theme = post.get("theme") or visuals.choose_theme(brand)
    db.update_post(pid, **visuals.apply_variants(db.get_post(pid), variants, theme))
    db.log(pid, "info", f"Visual re-rendered in {', '.join(variants)} (using {theme})")
    return variants


# ---- slots -----------------------------------------------------------------------------

def _parse_window(w: str) -> tuple[time, time]:
    a, b = w.split("-")
    return time.fromisoformat(a.strip()), time.fromisoformat(b.strip())


def kinds_for_week(mix: dict, n: int, rng: random.Random) -> list[str]:
    total = sum(mix.values()) or 1
    raw = {k: v * n / total for k, v in mix.items()}
    counts = {k: int(v) for k, v in raw.items()}
    keys = list(raw)
    rng.shuffle(keys)  # random tie-break, so fractional kinds alternate between weeks
    for k in sorted(keys, key=lambda k: raw[k] - counts[k], reverse=True)[: n - sum(counts.values())]:
        counts[k] += 1
    # Interleave so the same kind is not back to back where avoidable.
    out: list[str] = []
    pool = dict(counts)
    while len(out) < n:
        options = [k for k, c in pool.items() if c > 0 and (not out or k != out[-1])] or \
                  [k for k, c in pool.items() if c > 0]
        options.sort(key=lambda k: -pool[k])
        top = [k for k in options if pool[k] == pool[options[0]]]
        k = rng.choice(top)
        out.append(k)
        pool[k] -= 1
    return out


def make_slots(brand: Brand, start: date, rng: random.Random) -> list[tuple[datetime, datetime]]:
    """Return (scheduled_at, window_end) in brand-local time for the 7 days from `start`."""
    cad = brand.data.get("cadence") or {}
    n = int(cad.get("posts_per_week", 5))
    allowed = [d.lower()[:3] for d in cad.get("days", DAYS)]
    windows = [_parse_window(w) for w in cad.get("windows", ["10:00-12:00"])]
    days = [start + timedelta(days=i) for i in range(7)]
    days = [d for d in days if DAYS[d.weekday()] in allowed] or days
    n = min(n, len(days) * len(windows))
    # Spread n posts evenly over the available days.
    if n <= len(days):
        picks = [days[round(i * (len(days) - 1) / max(n - 1, 1))] for i in range(n)] if n > 1 else [days[0]]
        picks = sorted(set(picks))
        for d in days:  # rounding collisions: fill with unused days
            if len(picks) >= n:
                break
            if d not in picks:
                picks.append(d)
        picks.sort()
    else:
        picks = sorted((days * len(windows))[:n])
    now = datetime.now(brand.tz)
    slots, used = [], set()
    for d in picks:
        choices = [w for w in windows if (d, w) not in used] or windows
        ws, we = rng.choice(choices)
        used.add((d, (ws, we)))
        start_dt = datetime.combine(d, ws, brand.tz)
        end_dt = datetime.combine(d, we, brand.tz)
        latest = end_dt - timedelta(minutes=min(30, (end_dt - start_dt).seconds // 120))
        span = max(int((latest - start_dt).total_seconds() // 60), 0)
        at = start_dt + timedelta(minutes=rng.randint(0, span))
        if at < now + timedelta(minutes=15):
            continue  # too soon / in the past
        slots.append((at, end_dt))
    return slots


# ---- prompts ---------------------------------------------------------------------------

def _bullets(items) -> str:
    out = []
    for x in items or []:
        if isinstance(x, dict):
            x = f"{x.get('name', '')}: {x.get('detail', '')}"
        out.append(f"- {str(x).strip()}")
    return "\n".join(out)


def brand_brief(brand: Brand) -> str:
    d = brand.data
    samples = "\n\n---\n".join(s.strip() for s in d.get("sample_posts") or [])
    sections = [
        ("BRAND", brand.name),
        ("WHAT IT IS", (d.get("what_it_is") or "").strip()),
        ("VOICE", (d.get("voice") or "").strip()),
        ("AUDIENCE", (d.get("audience") or "").strip()),
        ("OFFERS", _bullets(d.get("offers"))),
        ("CUSTOMER JOURNEY", _bullets(d.get("funnel"))),
        ("FACTS YOU MAY USE", _bullets(d.get("facts"))),
        ("LANGUAGE", d.get("language", "English")),
        ("TONE", (d.get("tone") or "").strip()),
        ("DO", _bullets(d.get("do"))),
        ("DON'T", _bullets(d.get("dont"))),
    ]
    body = "\n".join(f"{k}:\n{v}" if "\n" in v else f"{k}: {v}" for k, v in sections if v)
    return f"""You write social media posts for this brand.

{body}

ALWAYS: never invent clients, projects, statistics, results or testimonials. Only state facts given above.

EXAMPLE POSTS IN THE BRAND VOICE (match the style, never copy them):
{samples}
"""


def utm_link(url: str, channel: str, campaign: str, content: str) -> str:
    if not url or url.startswith("mailto:"):
        return url
    parts = urlsplit(url)
    q = dict(parse_qsl(parts.query))
    q.update({"utm_source": CHANNEL_UTM_SOURCE.get(channel, channel), "utm_medium": "social",
              "utm_campaign": campaign, "utm_content": content})
    return urlunsplit(parts._replace(query=urlencode(q)))


def _clean_text(text: str) -> str:
    text = re.sub(r"https?://\S+", "", text)              # links are added separately (with UTM)
    text = re.sub(r"(?m)^\s*(#\w+\s*)+$", "", text)       # trailing hashtag lines; tags are separate
    text = text.replace("**", "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _clean_tags(tags: list[str], limit: int = 3) -> str:
    out = []
    for t in tags:
        t = re.sub(r"[^\w]", "", t.lstrip("#"))
        if t and t.lower() not in [o.lower() for o in out]:
            out.append(t)
    return " ".join("#" + t for t in out[:limit])


def kind_cfg(brand: Brand, kind: str) -> dict:
    return ((brand.data.get("content_kinds") or {}).get(kind)) or {}


def kind_guide(brand: Brand, kind: str) -> str:
    return (kind_cfg(brand, kind).get("guide") or KIND_GUIDE.get(kind, kind)).strip()


def pick_angle(brand: Brand, kind: str, rng: random.Random, taken: set[str]) -> str:
    """Least recently used angle for this kind, so the week (and the weeks after) stay varied."""
    angles = kind_cfg(brand, kind).get("angles") or []
    if not angles:
        return ""
    last = db.angle_last_used(brand.slug, angles)
    free = [a for a in angles if a not in taken] or angles
    rng.shuffle(free)
    free.sort(key=lambda a: last.get(a) or "")   # never used first, then oldest
    taken.add(free[0])
    return free[0]


# Rotated so a week's posts do not all open the same way (e.g. all with "Is your website...?").
OPENINGS = [
    "Open with a direct instruction the reader can do right now.",
    "Open with a short, plain statement of fact (no question).",
    "Open with a one-line mini scenario the reader recognises.",
    "Open with a specific observation about websites (no question).",
    "Open with a short question, then answer it.",
]

# Rotated calls to action, so posts do not all end with the same sentence.
ENDINGS = [
    "End with one short sentence pointing to the free scores (link below).",
    "End with a plain invitation to try it on their own page, no 'link below' phrase.",
    "End with a one-line challenge: check this on your own site today.",
    "End with the next step in the customer journey that fits this post.",
    "End without a sales line: just a short takeaway sentence.",
]


def pick_images(brand: Brand, kind: str, rng: random.Random, used: set[str]) -> list[str]:
    for_kinds = brand.data.get("images_for_kinds") or ["showcase", "offer"]
    if kind == "showcase":
        shows = brand.usable_assets("showcase")
        if shows:
            by_biz: dict[str, list[dict]] = {}
            for a in shows:
                by_biz.setdefault(a.get("business", a["file"]), []).append(a)
            fresh = [b for b in by_biz if not any(a["path"] in used for a in by_biz[b])] or list(by_biz)
            biz = rng.choice(fresh)
            return [a["path"] for a in by_biz[biz]]
    if kind in for_kinds:
        promos = brand.usable_assets("promo")
        fresh = [a for a in promos if a["path"] not in used] or promos
        if fresh:
            return [rng.choice(fresh)["path"]]
    return []


def _image_context(brand: Brand, images: list[str]) -> str:
    if not images:
        return "No image is attached; the text must stand on its own."
    lines = []
    for a in brand.assets():
        if a["path"] in images:
            named = a.get("kind") == "showcase" and a.get("owner_agreed")
            who = f" Business: {a.get('business')} (owner agreed to be named)." if named else \
                (" Do NOT name or identify the business; describe it only generically (e.g. 'a local carpentry company')."
                 if a.get("kind") == "showcase" else "")
            lines.append(f"- {a.get('description', '')}{who}")
    return "Attached image(s):\n" + "\n".join(lines)


# ---- main entry -----------------------------------------------------------------------

def plan_week(slug: str, start: date | None = None, seed: int | None = None) -> list[int]:
    brand = load_brand(slug)
    ok, msg = llm.check()
    if not ok:
        raise llm.LLMError(msg)
    rng = random.Random(seed)
    start = start or (datetime.now(brand.tz).date() + timedelta(days=1))
    slots = make_slots(brand, start, rng)
    if not slots:
        raise ValueError("No free slots in that week (check cadence days/windows).")
    kinds = kinds_for_week(brand.data.get("content_mix") or {"tip": 1}, len(slots), rng)
    taken: set[str] = set()
    angles = [pick_angle(brand, k, rng, taken) for k in kinds]
    openings, endings = OPENINGS[:], ENDINGS[:]
    rng.shuffle(openings)
    rng.shuffle(endings)
    week = f"{start.isocalendar().year}-W{start.isocalendar().week:02d}"
    system = brand_brief(brand)
    _tell("plan", brand=slug, name=brand.name, week=week, channels=list(brand.channels()),
          slots=[{"i": i, "kind": k, "angle": a, "when": at.strftime("%a %d %b %H:%M")}
                 for i, ((at, _), k, a) in enumerate(zip(slots, kinds, angles))])
    _tell("topics_start")

    # Step 1: distinct topics for the whole week, avoiding recent ones.
    recent = db.recent_topics(slug)
    avoid = "\n".join(f"- {t}" for t in recent) or "(none yet)"
    kind_lines = "\n".join(
        f"{i+1}. {k}: {kind_guide(brand, k)}" + (f"\n   ANGLE: {a}" if a else "")
        for i, (k, a) in enumerate(zip(kinds, angles)))
    topics = llm.chat_json(system, f"""Plan {len(kinds)} posts for next week, in this order:
{kind_lines}

Give each post a short, specific topic (one sentence) that fits its kind and angle. All topics must
be clearly different from each other and from these recent topics:
{avoid}

Return JSON: {{"posts": [{{"kind": "...", "topic": "..."}}, ...]}} with exactly {len(kinds)} items in order.""",
                           TOPICS_SCHEMA)
    topic_list = [p.get("topic", "") for p in topics.get("posts", [])]
    topic_list += [""] * (len(kinds) - len(topic_list))
    _tell("topics", topics=topic_list[:len(kinds)])

    ids: list[int] = []
    used_images: set[str] = set()
    use_visuals = visuals.enabled(brand)
    for i, ((at, wend), kind, angle, topic) in enumerate(zip(slots, kinds, angles, topic_list)):
        template = visuals.choose_template(brand, kind, i) if use_visuals else ""
        theme = visuals.choose_theme(brand) if use_visuals else None
        showcase = (visuals.pick_showcase(brand, seed=start.isocalendar().week + i)
                    if template and visuals.TEMPLATES[template][1] else None)
        images = [] if use_visuals else pick_images(brand, kind, rng, used_images)
        used_images.update(images)
        guide = kind_guide(brand, kind)
        if kind == "showcase" and not showcase and not any(
                a["path"] in images and a.get("kind") == "showcase" for a in brand.assets()):
            guide += (" Only describe examples listed in the facts; do NOT invent or describe any other client "
                      "project or results.")
        if use_visuals:
            media_note = (visuals.showcase_brief(showcase) if showcase else
                          f"A branded {visuals.TEMPLATES[template][0]} will be made from your 'visual' fields.")
        else:
            media_note = _image_context(brand, images)
        opening = "Open with a short question." if kind == "question" else openings[i % len(openings)]
        for channel, ch_cfg in brand.channels().items():
            style = ch_cfg.get("style") or CHANNEL_STYLE.get(channel, "Social media post.")
            link_url = (brand.data.get("links") or {}).get("main", "")
            with_link = kind != "question" and bool(link_url)
            _tell("write_start", i=i, channel=channel, kind=kind, topic=topic,
                  first=channel == next(iter(brand.channels())))
            data = llm.chat_json(system, f"""Write one post.

CHANNEL: {style}
KIND: {kind} - {guide}
{f"ANGLE: {angle}" if angle else ""}
TOPIC: {topic or 'your choice, fitting the kind'}
OPENING: {opening}
ENDING: {"Invite answers in the comments." if kind == "question" else endings[i % len(endings)]} This is the last line: use only one call to action in the whole post.
MEDIA: {media_note}
{"A link to the tool is added automatically under the text, so you may say 'link below' but do not write any URL." if with_link else "No link will be added. Do not write any URL."}
Hashtags: choose 1-3, preferably from: {', '.join(brand.data.get('hashtags') or [])}. Put them only in the "hashtags" field, not in the text.
{VISUAL_RULES.get(kind, VISUAL_RULES["_"]) if use_visuals else ""}

Return JSON: {{"text": "...", "hashtags": ["..."]{', "visual": {"label": "...", "headline": "...", "points": ["..."]}' if use_visuals else ''}}}""",
                                 POST_SCHEMA_VISUAL if use_visuals else POST_SCHEMA,
                                 on_delta=WRITER(i, channel) if WRITER else None)
            text = _clean_text(data.get("text", ""))
            if not text:
                log.warning("Empty text for slot %s, skipping", i)
                continue
            link = utm_link(link_url, channel, f"{slug}-{week}", f"{kind}-{i+1}") if with_link else ""
            auto = bool(ch_cfg.get("auto_approve"))
            spec = _clean_spec(data.get("visual") or {}, kind) if use_visuals else {}
            pid = db.add_post(
                brand=slug, channel=channel, kind=kind, angle=angle, topic=topic, text=text,
                hashtags=_clean_tags(data.get("hashtags") or []), link=link,
                image_path="\n".join(images), status="scheduled" if auto else "draft",
                scheduled_at=db.iso(at), window_end=db.iso(wend), week=week,
                approved_at=db.iso(db.now_utc()) if auto else None,
                template=template, visual=visuals.spec_json(spec) if spec else None, theme=theme,
            )
            _tell("written", i=i, channel=channel, post_id=pid, text=text, words=len(text.split()),
                  hashtags=db.get_post(pid)["hashtags"])
            if use_visuals:
                _tell("visual_start", i=i, channel=channel, post_id=pid, template=template,
                      label=template.replace("_", " "), video=visuals.TEMPLATES[template][0] == "video")
                try:
                    variants = visuals.render_variants(brand, db.get_post(pid), template, spec,
                                                       showcase["id"] if showcase else None)
                    db.update_post(pid, **visuals.apply_variants(db.get_post(pid), variants, theme))
                    db.log(pid, "info", f"Visual rendered: {template} ({', '.join(variants)}; using {theme})")
                    _tell("visual_done", i=i, channel=channel, post_id=pid,
                          media=visuals.TEMPLATES[template][0], themes=list(variants))
                except Exception as e:  # noqa: BLE001  (a visual problem must not lose the post)
                    log.exception("Visual failed for post %s", pid)
                    fallback = pick_images(brand, kind, rng, used_images)
                    db.update_post(pid, image_path="\n".join(fallback))
                    db.log(pid, "error", f"Visual {template} failed ({e}); used a fallback image.")
                    _tell("visual_failed", i=i, channel=channel, post_id=pid, message=str(e)[:200])
            if auto:
                db.log(pid, "info", "Auto-approved (brand setting)")
            ids.append(pid)
            _tell("post_done", i=i, channel=channel, post_id=pid)
            log.info("Planned post %s: %s %s at %s", pid, channel, kind, at)
    _tell("done", ids=ids, count=len(ids), brand=slug)
    return ids


def write_post(slug: str, channel: str, kind: str, topic: str, at: datetime | None = None) -> int:
    """Write one draft on request (the weekly planner's writer and visuals, for a single post). Returns its id."""
    brand = load_brand(slug)
    ok, msg = llm.check()
    if not ok:
        raise llm.LLMError(msg)
    ch_cfg = brand.channel(channel)
    if not ch_cfg or not ch_cfg.get("enabled", True):
        raise ValueError(f"The channel '{channel}' is not switched on for {brand.name}.")
    if kind not in (brand.data.get("content_kinds") or KIND_GUIDE):
        kind = "tip"
    day = (at or datetime.now(brand.tz)).date()
    week = f"{day.isocalendar().year}-W{day.isocalendar().week:02d}"
    use_visuals = visuals.enabled(brand)
    template = visuals.choose_template(brand, kind, 0) if use_visuals else ""
    theme = visuals.choose_theme(brand) if use_visuals else None
    showcase = visuals.pick_showcase(brand, seed=day.toordinal()) if template and visuals.TEMPLATES[template][1] else None
    if template and visuals.TEMPLATES[template][1] and not showcase:
        template = "tip_card"                      # no showcase the owner agreed to: a plain branded card instead
    media_note = (visuals.showcase_brief(showcase) if showcase else
                  f"A branded {visuals.TEMPLATES[template][0]} will be made from your 'visual' fields.") if use_visuals \
        else "No image is attached; the text must stand on its own."
    link_url = (brand.data.get("links") or {}).get("main", "")
    with_link = kind != "question" and bool(link_url)
    _tell("plan", brand=slug, name=brand.name, week=week, channels=[channel],
          slots=[{"i": 0, "kind": kind, "angle": "", "topic": topic,
                  "when": at.strftime("%a %d %b %H:%M") if at else "no time set"}])
    _tell("write_start", i=0, channel=channel, kind=kind, topic=topic, first=True)
    data = llm.chat_json(brand_brief(brand), f"""Write one post.

CHANNEL: {ch_cfg.get("style") or CHANNEL_STYLE.get(channel, "Social media post.")}
KIND: {kind} - {kind_guide(brand, kind)}
TOPIC: {topic}
ENDING: {"Invite answers in the comments." if kind == "question" else "One short call to action as the last line."}
MEDIA: {media_note}
{"A link to the tool is added automatically under the text, so you may say 'link below' but do not write any URL." if with_link else "No link will be added. Do not write any URL."}
Hashtags: choose 1-3, preferably from: {', '.join(brand.data.get('hashtags') or [])}. Put them only in the "hashtags" field, not in the text.
{VISUAL_RULES.get(kind, VISUAL_RULES["_"]) if use_visuals else ""}

Return JSON: {{"text": "...", "hashtags": ["..."]{', "visual": {"label": "...", "headline": "...", "points": ["..."]}' if use_visuals else ''}}}""",
                         POST_SCHEMA_VISUAL if use_visuals else POST_SCHEMA,
                         on_delta=WRITER(0, channel) if WRITER else None)
    text = _clean_text(data.get("text", ""))
    if not text:
        raise llm.LLMError("The writer returned no text.")
    late = int((brand.data.get("cadence") or {}).get("late_minutes", 120))
    spec = _clean_spec(data.get("visual") or {}, kind) if use_visuals else {}
    pid = db.add_post(
        brand=slug, channel=channel, kind=kind, angle="", topic=topic, text=text,
        hashtags=_clean_tags(data.get("hashtags") or []),
        link=utm_link(link_url, channel, f"{slug}-{week}", f"{kind}-request") if with_link else "",
        image_path="", status="draft", scheduled_at=db.iso(at) if at else None,
        window_end=db.iso(at + timedelta(minutes=late)) if at else None, week=week,
        template=template or None, visual=visuals.spec_json(spec) if spec else None, theme=theme)
    _tell("written", i=0, channel=channel, post_id=pid, text=text, words=len(text.split()),
          hashtags=db.get_post(pid)["hashtags"])
    if use_visuals:
        _tell("visual_start", i=0, channel=channel, post_id=pid, template=template,
              label=template.replace("_", " "), video=visuals.TEMPLATES[template][0] == "video")
        try:
            variants = visuals.render_variants(brand, db.get_post(pid), template, spec, showcase["id"] if showcase else None)
            db.update_post(pid, **visuals.apply_variants(db.get_post(pid), variants, theme))
            db.log(pid, "info", f"Visual rendered: {template} ({', '.join(variants)}; using {theme})")
            _tell("visual_done", i=0, channel=channel, post_id=pid, media=visuals.TEMPLATES[template][0], themes=list(variants))
        except Exception as e:  # noqa: BLE001  (a visual problem must not lose the post)
            log.exception("Visual failed for post %s", pid)
            db.log(pid, "error", f"Visual {template} failed ({e}).")
            _tell("visual_failed", i=0, channel=channel, post_id=pid, message=str(e)[:200])
    _tell("post_done", i=0, channel=channel, post_id=pid)
    _tell("done", ids=[pid], count=1, brand=slug)
    return pid
