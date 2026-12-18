"""3D models for client websites, made on this PC and kept in a library.

Three ways in, all local and free:
  an object from words   FLUX draws it (a pale model on a dark ground), TripoSG turns the picture into a mesh, Blender
                         thins it, stands it up, gives it a material and photographs it;
  an object from a file  the same from a picture or a mesh the owner already has;
  a wordmark             a name or initials as solid letters, in Blender, from the typeface the sites use.

What comes out is a .glb of one material, about 60,000 triangles, one unit across, with a preview picture. The 3D
engine (kit3d) loads it with `ORION3D.loadModel`. A generated object is decoration: it shows the kind of thing a
business works with, never its premises, people or products, and the brief for a Claude build says so.

The scripts in models/ are fixed. Speech reaches them only as a subject to draw, a name to set in letters, and
choices from lists (material, colour): nothing spoken is ever run as code.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from .. import config, control
from ..config import DATA
from . import HERE, LEADS

log = logging.getLogger(__name__)
LIB = DATA / "models"
SCRIPTS = HERE / "models"
MATERIALS = ("clay", "porcelain", "plastic", "rubber", "steel", "chrome", "gold", "glass")
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def slug(text: str) -> str:
    """A file name from any words: Latin letters and digits kept, Cyrillic turned to Latin, the rest to hyphens."""
    table = dict(zip("абвгдежзийклмнопрстуфхцчшщъьюя", "a b v g d e zh z i y k l m n o p r s t u f h ts ch sh sht a y yu ya".split()))
    out = "".join(table.get(c, c) for c in text.lower())
    return re.sub(r"[^a-z0-9]+", "-", out).strip("-")[:48] or "model"


def blender_exe() -> Path:
    set_to = config.get("models.blender", "")
    if set_to and Path(set_to).is_file():
        return Path(set_to)
    found = sorted(Path(r"C:\Program Files\Blender Foundation").glob("Blender */blender.exe"), reverse=True)
    if not found:
        raise RuntimeError("Blender is not installed where ORION looks (C:\\Program Files\\Blender Foundation). Set models.blender in config.yaml.")
    return found[0]


def _run(argv: list[str], timeout: int, marker: str, what: str) -> str:
    """Run one of the fixed scripts and return its output. The marker line is how a script says it really finished."""
    control.check()
    r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=QUIET)
    text = (r.stdout or "") + (r.stderr or "")
    if marker not in text:
        reason = next((ln for ln in reversed(text.splitlines()) if ln.strip() and not ln.startswith(("Blender ", "Read ", "Saved"))), "no output")
        raise RuntimeError(f"{what} did not finish: {reason[:300]}")
    return text


def _blender(script: str, *args: str, timeout: int = 900, marker: str) -> str:
    return _run([str(blender_exe()), "-b", "--factory-startup", "-P", str(SCRIPTS / script), "--", *args], timeout, marker, "Blender")


def free_vram() -> None:
    """Ask the image server and the language model to let go of the graphics card: the 3D generator needs about 6 GB
    of the 12 to itself. Both load again by themselves the next time they are used."""
    from .. import comfyui, llm
    if not comfyui.stop():                                 # ours and idle: gone, with its 12 GB. Otherwise ask it to let go.
        comfyui.release_idle()
    try:
        httpx.post(str(config.get("llm.host", "http://localhost:11434")).rstrip("/") + "/api/generate",
                   json={"model": llm.model(), "keep_alive": 0}, timeout=20)
    except httpx.HTTPError:
        pass


def _record(name: str, **facts) -> dict:
    meta = {"name": name, "file": str(LIB / f"{name}.glb"), "preview": str(LIB / f"{name}.png"),
            "made": time.strftime("%Y-%m-%d %H:%M"), **facts}
    (LIB / f"{name}.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    return meta


def _free_name(name: str) -> str:
    n, k = name, 2
    while (LIB / f"{n}.glb").exists():
        n, k = f"{name}-{k}", k + 1
    return n


def _colour(colour: str, default: str = "#c8ccd2") -> str:
    return colour if re.fullmatch(r"#[0-9a-fA-F]{6}", colour or "") else default


def finish(raw: Path, name: str, material: str, colour: str, tris: int = 60000, crumbs: bool = True, turn: float = 0) -> dict:
    """Blender: thin, stand up, give a material, export, photograph. Returns what it reports about the result."""
    LIB.mkdir(parents=True, exist_ok=True)
    out = _blender("finish.py", str(raw), str(LIB / f"{name}.glb"), str(LIB / f"{name}.png"), "--tris", str(tris),
                   "--material", material if material in MATERIALS else "clay", "--color", _colour(colour),
                   "--turn", str(turn), *(["--keep-largest"] if crumbs else []), marker="FINISHED")
    facts = json.loads(out[out.rindex("FINISHED") + 9:].splitlines()[0].replace("'", '"'))
    if not (LIB / f"{name}.glb").exists() or (LIB / f"{name}.glb").stat().st_size < 2000:
        raise RuntimeError("Blender finished but wrote no model.")
    return facts


def _font() -> Path:
    """The sites' own heavy typeface as one .ttf with Latin and Cyrillic (Blender cannot read the web's .woff2)."""
    ttf = LIB / "_fonts" / "manrope-800.ttf"
    if ttf.exists():
        return ttf
    from fontTools.merge import Merger
    from fontTools.ttLib import TTFont
    logging.getLogger("fontTools").setLevel(logging.WARNING)     # it narrates every table it merges
    ttf.parent.mkdir(parents=True, exist_ok=True)
    parts = []
    for script in ("latin", "cyrillic"):
        f = TTFont(HERE / "fonts" / f"manrope-{script}-800-normal.woff2")
        f.flavor = None
        part = ttf.parent / f"_{script}.ttf"
        f.save(part)
        parts.append(str(part))
    try:
        Merger().merge(parts).save(ttf)
    except Exception:  # noqa: BLE001  (two halves that will not join: the Cyrillic half alone still sets a Bulgarian name)
        log.info("font halves would not merge", exc_info=True)
        shutil.copy2(parts[1], ttf)
    return ttf


def wordmark(text: str, material: str = "steel", colour: str = "#c8ccd2", name: str = "", say=lambda t: None) -> dict:
    """A name or initials as solid letters. The letters are the business's own name; nothing is invented."""
    text = re.sub(r"\s+", " ", text).strip()[:40]
    if not text:
        raise RuntimeError("There is nothing to set in letters.")
    LIB.mkdir(parents=True, exist_ok=True)
    name = _free_name(name or f"wordmark-{slug(text)}")
    words, raw = LIB / f"{name}.txt", LIB / f"{name}.raw.obj"
    words.write_text(text, encoding="utf-8")
    try:
        say("Setting the letters in Blender")
        _blender("wordmark.py", str(words), str(_font()), str(raw), marker="WORDMARK")
        facts = finish(raw, name, material, colour, tris=40000, crumbs=False)
    finally:
        for f in (words, raw):
            f.unlink(missing_ok=True)
    return _record(name, kind="wordmark", text=text, material=material, colour=_colour(colour), **facts)


def gen3d() -> Path:
    root = Path(config.get("models.gen3d", "") or "gen3d")
    if not (root / "env-triposg" / "Scripts" / "python.exe").is_file() or not (root / "weights" / "TripoSG").is_dir():
        raise RuntimeError(f"The local 3D generator (TripoSG) is not at {root}. Set models.gen3d in config.yaml.")
    return root


def from_picture(picture: Path, name: str, material: str = "clay", colour: str = "#c8ccd2", say=lambda t: None, seed: int = 1,
                 subject: str = "") -> dict:
    """A picture of one object on a plain ground, to a finished model."""
    LIB.mkdir(parents=True, exist_ok=True)
    name = _free_name(slug(name))
    raw = LIB / f"{name}.raw.glb"
    root = gen3d()
    say("Giving the graphics card to the 3D generator")
    free_vram()
    try:
        say("Turning the picture into a 3D shape (about two minutes)")
        out = _run([str(root / "env-triposg" / "Scripts" / "python.exe"), str(SCRIPTS / "image_to_mesh.py"), str(root), str(picture),
                    str(raw), "--seed", str(seed)], 900, "MESH", "The 3D generator")
        say("Cleaning the shape up in Blender")
        facts = finish(raw, name, material, colour)
    finally:
        raw.unlink(missing_ok=True)
        raw.with_suffix(".cutout.png").unlink(missing_ok=True)
    seconds = re.search(r"MESH triangles (\d+) seconds (\d+)", out)
    return _record(name, kind="object", subject=subject, material=material, colour=_colour(colour), generator="TripoSG",
                   generator_seconds=int(seconds.group(2)) if seconds else 0, **facts)


# What FLUX is asked for: the shape and nothing else, in the form the cut-out and the 3D generator read best.
PICTURE = ("A single {subject}, the whole object in frame with space around it, three-quarter view from slightly above, "
           "sculpted in matte pale grey clay with no colour and no texture, soft even studio light, on a plain solid black "
           "background, no floor, no shadow, no text, no other objects, product model render")


def looks_like(preview: Path, subject: str) -> dict | None:
    """The local model's opinion of the finished model's picture. None when it could not be asked."""
    from .. import llm
    try:
        r = llm.chat(model=config.get("vision.model") or llm.model(), think=False, format="json",
                     keep_alive=config.get("llm.keep_alive", "30m"), request_timeout_s=120, options=llm.options(temperature=0.1),
                     messages=[{"role": "system", "content": "You look at one picture of a 3D model and answer about it. Reply with one JSON object only."},
                               {"role": "user", "images": [preview.read_bytes()], "content":
                                f'This is a grey 3D model that is meant to be: {subject}.\nReply {{"shows": "what it looks like, in a few words", '
                                '"recognisable": true or false}. recognisable is true only if someone shown this picture would name that '
                                "object without being told."}])
        data = json.loads(r.message.content or "{}")
        return {"shows": str(data.get("shows", ""))[:80], "recognisable": data.get("recognisable") is True}
    except Exception as e:  # noqa: BLE001
        log.warning("could not judge the model of %r: %s", subject, str(e)[:120])
        return None


def generate(ctx, subject: str, material: str = "clay", colour: str = "#c8ccd2", name: str = "") -> dict:
    """An object from words. ctx is the tool's (or a stand-in with stage/progress/check)."""
    from .. import comfyui, images
    subject = re.sub(r"[^\w\s,'-]", " ", subject, flags=re.UNICODE).strip()[:120]
    if len(subject) < 3:
        raise RuntimeError("Say what object to make.")
    ctx.progress(f"Drawing {subject} for the 3D generator")
    art = comfyui.generate(ctx, PICTURE.format(subject=subject), 1024, 1024)
    meta = from_picture(images.path(art["id"]), name or subject, material, colour, say=ctx.progress, subject=subject)
    meta["picture"] = art["id"]
    ctx.progress("Checking that it looks like what was asked for")
    verdict = looks_like(Path(meta["preview"]), subject)
    meta["judged"] = verdict or {"shows": "not checked", "recognisable": None}
    (LIB / f"{meta['name']}.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    return meta


# The object that stands for a trade: one plain solid thing a picture-to-3D generator gets right (no thin wires, no
# people, no food). Where a trade is not here, the business's own name in solid letters is used instead: always true.
SUBJECTS = {
    r"dent|стоматолог|зъболекар": ("human molar tooth", "porcelain", "#f4f1ea"),
    r"plumb|heating|boiler|водопровод|вик": ("adjustable pipe wrench", "steel", "#b8c0c9"),
    r"electric|електро": ("light bulb", "porcelain", "#f3f0e6"),
    r"roof|покрив": ("small house with a pitched roof", "clay", "#d8d2c8"),
    r"build|construct|строител": ("construction hard hat", "plastic", "#f4b41a"),
    r"account|book-?keep|счетовод": ("desk calculator", "plastic", "#e7e9ee"),
    r"law|solicitor|legal|адвокат": ("judge's wooden gavel", "plastic", "#6b4a33"),
    r"hotel|guest|хотел": ("hotel reception desk bell", "gold", "#d9b45a"),
    r"restaurant|bistro|ресторант": ("restaurant serving cloche dome", "chrome", "#d6dbe2"),
    r"cafe|coffee|кафе": ("coffee cup on a saucer", "porcelain", "#f4f1ea"),
    r"hair|barber|salon|фризьор|салон": ("hair dryer", "plastic", "#2b2f36"),
    r"garage|mechanic|tyre|auto|автосервиз": ("alloy car wheel with tyre", "steel", "#aab2bc"),
    r"garden|landscap|градин": ("metal watering can", "steel", "#9fb3a6"),
    r"clean|почистване": ("spray bottle", "plastic", "#e9edf2"),
    r"physio|gym|fitness|фитнес": ("kettlebell", "steel", "#3a3f47"),
    r"vet|ветеринар": ("dog bone", "porcelain", "#f1ede2"),
    r"lock|ключар": ("door key", "gold", "#d2b25c"),
    r"estate|property|имоти": ("small modern house", "clay", "#dcd8cf"),
    r"optic|eye|оптик": ("pair of glasses", "plastic", "#22262c"),
}


def for_lead(ctx, lead: dict) -> dict:
    """The model a lead's 3D opening shows: the one it already has, else the object of its trade, else its name in
    letters. A generated object the local model does not recognise is not used: the name is."""
    folder = LEADS / lead["domain"] / "models"
    have = sorted(folder.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True) if folder.is_dir() else []
    for f in have:
        if f.with_suffix(".glb").exists():
            return json.loads(f.read_text(encoding="utf-8"))
    words = f"{lead.get('niche') or ''} {lead.get('name') or ''}".lower()
    pick = next((v for pattern, v in SUBJECTS.items() if re.search(pattern, words)), None)
    meta = None
    if pick and not config.TEST:                           # a test copy never spends five minutes of the graphics card
        ready = next((m for m in library() if m.get("subject") == pick[0] and (m.get("judged") or {}).get("recognisable")), None)
        try:
            meta = ready or generate(ctx, *pick)
        except Exception as e:  # noqa: BLE001  (no generator, no graphics memory: the name in letters still works)
            log.warning("no generated model for %s: %s", lead["domain"], str(e)[:200])
            ctx.progress("The object could not be made; setting their name in letters instead")
        if meta and (meta.get("judged") or {}).get("recognisable") is False:
            ctx.progress(f"That came out looking like {meta['judged']['shows']}; using their name in letters instead")
            meta = None
    if not meta:
        meta = wordmark(lead.get("name") or lead["domain"], "steel", say=ctx.progress)
    attach(lead["domain"], meta["name"])
    return meta


def library() -> list[dict]:
    out = []
    for f in sorted(LIB.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            meta = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if (LIB / f"{meta.get('name')}.glb").exists():
            out.append(meta)
    return out


def find(name: str) -> dict | None:
    want = slug(name)
    models = library()
    return next((m for m in models if m["name"] == want), None) or next((m for m in models if want and want in m["name"]), None)


def attach(domain: str, name: str) -> Path:
    """Give a lead a model: a 3D build of its website will be told to use it."""
    meta = find(name)
    if not meta:
        raise RuntimeError(f"There is no model called {name} in the library.")
    target = LEADS / domain / "models"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(meta["file"], target / f"{meta['name']}.glb")
    shutil.copy2(LIB / f"{meta['name']}.json", target / f"{meta['name']}.json")
    return target / f"{meta['name']}.glb"
