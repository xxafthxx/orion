"""Pictures for the sections of a redesign that have none.

A page of six text sections in a row reads as a wall, however well each is set. Where a business's own site gave a
section no picture, one is found for it: first a free photograph (Unsplash and Pexels when the owner has put a key
in Settings, Openverse's public-domain photographs with none), chosen by the local model looking at the candidates;
and where nothing fitting is found, one is made on this PC with FLUX. Not every section gets one: every other text
section of a page, a few to a page, so text and pictures alternate.

These pictures are atmosphere, never evidence, exactly as `stock.py` says of the photograph that leads a page: they
go beside a section's words only (never into the gallery of the business's work, never as its people), the footer
says that placeholder photographs and generated illustrations were used and credits the photographers, and ORION
tells the owner how many of each. What was chosen is remembered in the lead's folder (pictures.json), so building
the same site again, or in another look, does not search or generate again.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
from pathlib import Path

from .. import config, llm
from . import stock

log = logging.getLogger(__name__)
# What FLUX is asked for around the scene the local model describes.
PROMPT = ("{scene} Professional documentary photograph, natural daylight, realistic colours, sharp detail, shallow depth of field. "
          "No text, no letters, no numbers, no logos, no watermark, no faces looking at the camera.")
SIZE = (1024, 768)                                         # the largest 4:3 the generator makes


def most() -> int:
    """How many sections of one site may be given a picture (0 turns it off)."""
    return int(config.get("leads.redesign.section_pictures", 10)) if stock.enabled() or generated() else 0


def generated() -> int:
    """How many of those may be made with the image generator when no photograph fits (0 = never generate)."""
    return int(config.get("leads.redesign.generated_pictures", 3))


def _key(page: str, sec: dict) -> str:
    said = sec["heading"] or " ".join(sec["paras"])[:60]
    return f"{page}|{hashlib.sha1(said.encode('utf-8')).hexdigest()[:12]}"


def slots(pages: list[tuple[str, list[dict]]], loose, limit: int, per_page: int = 3) -> list[tuple[str, dict]]:
    """The sections to find a picture for, most worth it first: (page file, section).

    On each page, the text sections that would stand as plain prose (`loose` says which: not a run of short points,
    not questions, not a history) and say enough to sit beside a picture; of those every other one, so pictures and
    text alternate; and the pages take turns, so ten pictures are spread over a site, not spent on its first page."""
    per: list[list[tuple[str, dict]]] = []
    for file, secs in pages:
        said = lambda x: sum(len(p.split()) for p in x["paras"]) + sum(len(r.split()) for rows in x["lists"] for r in rows)  # noqa: E731
        able = [secs[i] for i in loose(secs) if not secs[i]["images"] and said(secs[i]) >= (15 if secs[i]["heading"] else 40)]
        # Beside a section that already has a picture the next one stays text: start one further on.
        taken = [i for i in range(len(secs)) if secs[i]["images"]]
        start = 1 if taken and able and secs.index(able[0]) == taken[0] + 1 else 0
        per.append([(file, s) for s in able[start::2][:per_page]])
    out = []
    for turn in range(per_page):
        out += [p[turn] for p in per if len(p) > turn]
    return out[:limit]


def briefs(name: str, niche: str, wanted: list[tuple[str, dict]]) -> list[dict]:
    """For each section, English words to search stock libraries with and a scene for the generator: [{"search", "scene"}].
    The local model writes them from the section's heading and opening (whatever language those are in); without it,
    the trade's own stock words take turns."""
    spare = next((list(words) for pattern, words in stock.WORDS.items() if re.search(pattern, f"{niche} {name}".lower())), [])
    spare = spare or [f"{niche} work" if niche.isascii() and niche else "small business workplace", "office desk daylight"]
    out = [{"search": spare[n % len(spare)], "scene": f"A photograph of {spare[n % len(spare)]}."} for n in range(len(wanted))]
    lines = "\n".join(f"{n}. {sec['heading'] or '(no heading)'}: {' '.join(sec['paras'])[:150]}" for n, (_, sec) in enumerate(wanted, 1))
    try:
        r = llm.chat(model=llm.model(), think=False, format="json", keep_alive=config.get("llm.keep_alive", "30m"),
                     request_timeout_s=180, options=llm.options(temperature=0.3),
                     messages=[{"role": "system", "content": "You choose photographs for the sections of a business's website. Reply with one JSON object only."},
                               {"role": "user", "content":
                                f"Business: {name}. Type: {niche or 'unknown'}.\nThese sections of its website have no photograph:\n{lines}\n\n"
                                'Reply {"pictures": [{"n": 1, "search": "...", "scene": "..."}, ...]} with one entry for every section.\n'
                                '"search": 2 to 4 plain English words to find a stock photograph that suits that section. Name things a '
                                "camera can see: a place, tools, materials, a machine, hands at work. No brand names, no city names, no "
                                'abstract words like "quality" or "success".\n'
                                '"scene": one English sentence describing such a photograph in detail (what is in it, where, the light). '
                                "No readable text, no logos, no faces.\nEvery section gets a different picture."}])
        for row in json.loads(r.message.content or "{}").get("pictures", []):
            n = int(row.get("n", 0)) - 1
            search = re.sub(r"[^a-zA-Z ]", " ", str(row.get("search", ""))).strip()
            search = re.sub(r"\s+", " ", search)[:48]
            scene = re.sub(r"\s+", " ", str(row.get("scene", ""))).strip()[:320]
            if 0 <= n < len(out) and 3 <= len(search) and len(search.split()) <= 5:
                out[n] = {"search": search, "scene": scene if len(scene) > 20 else f"A photograph of {search}."}
    except Exception as e:  # noqa: BLE001  (no model, bad JSON: the trade's stock words serve)
        log.warning("could not write picture briefs: %s", str(e)[:120])
    return out


def _photograph(brief: dict, what: str, assets: Path, n: int, seen: set[str]) -> dict | None | bool:
    """A free photograph for this brief: the picture, None when the libraries have nothing that fits, False when
    they could not be asked or the local model could not look (so it is worth asking again another time)."""
    try:
        found = [c for c in stock.search(brief["search"], 6) if c["id"] not in seen]
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "Cancelled":
            raise
        return False
    if not found:
        return None
    best = stock.choose(found, what, people_ok=False)
    if not best:
        return None
    seen.add(best["id"])
    kept = stock.keep(best, assets, 100 + n)
    if kept and not kept["file"].startswith("http"):       # a saved copy gets a name of its own: every build clears "stock-*"
        saved = assets / Path(kept["file"]).name
        saved.replace(assets / f"pic-{n}.jpg")
        kept["file"] = f"assets/pic-{n}.jpg"
    return dict(kept, alt="", why=best.get("why", "")) if kept else None


def _card_to_the_generator() -> None:
    """Ask the language model to let go of the graphics card while pictures are made. Measured on the RTX 3060: with
    both loaded a 1024 x 768 picture took 212 to 297 seconds, with the card to itself 79. The model loads again by
    itself the next time it is spoken to (and to look at what was made)."""
    import httpx
    try:
        httpx.post(str(config.get("llm.host", "http://localhost:11434")).rstrip("/") + "/api/generate",
                   json={"model": llm.model(), "keep_alive": 0}, timeout=20)
    except httpx.HTTPError:
        pass


def _make(ctx, brief: dict, assets: Path, n: int) -> Path:
    """One picture made on this PC for this brief, saved beside the page."""
    from PIL import Image

    from .. import comfyui, images
    art = comfyui.generate(ctx, PROMPT.format(scene=brief["scene"]), *SIZE)
    assets.mkdir(parents=True, exist_ok=True)
    target = assets / f"made-{n}.jpg"
    Image.open(images.path(art["id"])).convert("RGB").save(target, quality=86, optimize=True, progressive=True)
    return target


def _accept(target: Path, what: str) -> dict | None:
    """The made picture, if the local model, shown it, says it suits; otherwise it is deleted. An unjudged picture
    is not used either: a wrong picture is worse than none."""
    from PIL import Image
    im = Image.open(target)
    small = im.copy()
    small.thumbnail((640, 640))
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=80)
    verdict = stock.judge(buf.getvalue(), what, people_ok=False)
    if not verdict or not verdict["fits"]:
        log.info("generated picture refused for %r: %s", what, (verdict or {}).get("shows", "could not be looked at"))
        target.unlink(missing_ok=True)
        return None
    return {"file": f"assets/{target.name}", "w": im.width, "h": im.height, "alt": "", "made": True, "why": verdict["shows"]}


def fill(out: Path, pages: list[tuple[str, list[dict]]], loose, name: str, niche: str, say=lambda text: None, ctx=None) -> list[dict]:
    """Give pictures to the sections that should have one, in place (`section["images"] = [picture]`), and return the
    pictures placed. `pages` is [(page file, its sections)]; `ctx` is the running tool's context, needed to generate
    (without it, or in test mode, only photographs are looked for).

    pictures.json remembers, per section: the picture chosen; or that the libraries had nothing fitting (with the
    brief, so a later build that may generate does so without asking again); or that a generated one was refused too."""
    limit = most()
    if limit < 1:
        return []
    wanted = slots(pages, loose, limit)
    if not wanted:
        return []
    assets, note = out / "redesign" / "assets", out / "pictures.json"
    try:
        known = json.loads(note.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    may_make = generated() if ctx is not None and not config.TEST else 0
    placed, todo, left = [], [], []                        # left: (key, section, brief, what) with no photograph, for the generator

    def give(key: str, sec: dict, pic: dict) -> None:
        sec["images"] = [pic]
        placed.append(pic)
        known[key] = pic

    def about(sec: dict, brief: dict) -> str:
        return f"{niche or 'a local business'} ({name}), beside a section about: {sec['heading'] or brief['search']}"

    for file, sec in wanted:
        key = _key(file, sec)
        had = known.get(key)
        if had and not had.get("none") and (had["file"].startswith("http") or (out / "redesign" / had["file"]).is_file()):
            give(key, sec, had)
        elif had and had.get("none"):
            if not had.get("made") and had.get("brief"):
                left.append((key, sec, had["brief"], about(sec, had["brief"])))
        else:
            todo.append((key, sec))
    if todo and stock.enabled():
        say(f"Choosing pictures for {len(todo)} section{'s' if len(todo) > 1 else ''} that have none")
        seen = {p_["file"] for p_ in placed}
        for n, ((key, sec), brief) in enumerate(zip(todo, briefs(name, niche, todo)), len(known) + 1):
            say(f"Looking for a photograph: {brief['search']}")
            got = _photograph(brief, about(sec, brief), assets, n, seen)
            if got:
                give(key, sec, got)
            else:
                if got is None:                            # looked, and nothing suits (False: could not look; ask again next time)
                    known[key] = {"none": True, "brief": brief}
                left.append((key, sec, brief, about(sec, brief)))
    elif todo:                                             # photographs are switched off: straight to the generator
        left += [(key, sec, brief, about(sec, brief)) for (key, sec), brief in zip(todo, briefs(name, niche, todo))]
    made = []
    if left[:may_make]:
        say(f"No photograph fitted {len(left[:may_make])} section{'s' if len(left[:may_make]) > 1 else ''}, so making "
            f"{'pictures' if len(left[:may_make]) > 1 else 'a picture'} on this PC (about a minute and a half each)")
        _card_to_the_generator()
    for n, (key, sec, brief, what) in enumerate(left[:may_make], len(known) + 101):
        say(f"Making a picture: {brief['search']}")
        try:
            made.append((key, sec, brief, what, _make(ctx, brief, assets, n)))
        except Exception as e:  # noqa: BLE001  (the image server is not installed, or busy: the section stays text)
            if type(e).__name__ == "Cancelled":
                raise
            log.warning("could not generate a picture for %r: %s", sec["heading"], str(e)[:160])
            say("The image generator could not be used, so those sections stay as text")
            break
    for key, sec, brief, what, target in made:             # looked at afterwards, so the generator kept the card throughout
        got = _accept(target, what)
        if got:
            give(key, sec, got)
        else:
            known[key] = {"none": True, "brief": brief, "made": True}
    note.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")
    return placed
