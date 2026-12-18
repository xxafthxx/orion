"""Hand a client website to Claude Code, with the three design skills the owner chose.

The local redesign (`design.py`) is a fast, free preview from templates. This is the other road: a bespoke build
by a cloud coding agent, for a client who is paying. ORION prepares a project folder with everything the agent
needs (the business's own text page by page, its photos and logo, the audit, the rules) and installs the skills
into that folder only, so they shape client builds and nothing else on this PC.

The skills are other people's open-source work, kept outside git in data/skills:
  impeccable (Paul Bakaus, Apache 2.0), design-taste-frontend (Leon Lin, MIT), emil-design-eng (Emil Kowalski, MIT),
  ui-ux-pro-max (Next Level Builder, MIT), web-design-guidelines (Vercel, MIT), better-ui (Jakub Krehel, MIT).
Three of them ship scripts. Whether the agent may run them is the owner's setting (`claude.website_commands`).

A build can also be asked for in 3D (`style="3d"`): a home page that is one 3D world the camera travels through as
the page scrolls. For that the project also gets ORION's own engine and its skill (`kit3d/`: three.js plus a
stage, as one local script), and the review photographs the page shot by shot.
"""
from __future__ import annotations

import base64
import io
import json
import re
import shutil
import subprocess
from pathlib import Path

from .. import config
from ..config import DATA
from . import HERE, LEADS, audit, pages
from .design import LABELS, business_name

STORE = config.ROOT / "data" / "skills"          # shared with test copies, like the models: never per data folder
# installed name -> (GitHub repository, folder of the skill inside it)
SKILLS = {
    "impeccable": ("pbakaus/impeccable", ".claude/skills/impeccable"),
    "design-taste-frontend": ("Leonxlnx/taste-skill", "skills/taste-skill"),
    "emil-design-eng": ("emilkowalski/skill", "skills/emil-design-eng"),
    "ui-ux-pro-max": ("nextlevelbuilder/ui-ux-pro-max-skill", ".claude/skills/ui-ux-pro-max"),
    "web-design-guidelines": ("vercel-labs/agent-skills", "skills/web-design-guidelines"),
    "better-ui": ("jakubkrehel/skills", "skills/better-ui"),
}
# What each is for in a client build, in the order the agent should reach for them.
ROLES = {
    "impeccable": "the design direction and its craft floor",
    "design-taste-frontend": "the page plan, layout, copy and photograph rules",
    "ui-ux-pro-max": "what suits this kind of business: read its `references/quick-reference.md`, and look this trade up in its "
                     "`data/` tables (`products.csv`, `colors.csv`, `typography.csv`, `landing.csv`) by reading them",
    "emil-design-eng": "motion and the details of interaction",
    "better-ui": "the exact values of the last polish: nested radii, optical alignment, shadows, image outlines, hover",
    "web-design-guidelines": "the check before you finish: read its `references/command.md` and go through every page against it",
}


KIT = HERE / "kit3d"                              # ORION's own: the 3D engine (dist), its skill and worked example
MARK = "orion3d.min.js"                           # a page that loads this is a 3D page


LANGUAGES = {"bg": "Bulgarian (български)", "en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian"}


def installed() -> list[str]:
    return [name for name in SKILLS if (STORE / name / "SKILL.md").exists()]


def install(source: Path | None = None, say=print) -> list[str]:
    """Fetch the three skills into data/skills (or copy them from clones already in `source`). Returns their names."""
    STORE.mkdir(parents=True, exist_ok=True)
    versions = {}
    for name, (repo, inside) in SKILLS.items():
        clone = (source / repo.replace("/", "_")) if source else STORE / "_src" / repo.replace("/", "_")
        if not clone.exists():
            say(f"Downloading {repo}")
            clone.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "clone", "--depth", "1", "--quiet", f"https://github.com/{repo}.git", str(clone)],
                           check=True, timeout=600)
        skill = clone / inside
        if not (skill / "SKILL.md").exists():
            raise RuntimeError(f"{repo} no longer has a skill at {inside}.")
        target = STORE / name
        if target.exists():
            shutil.rmtree(target)                          # a folder this function made, replaced by the newer copy
        shutil.copytree(skill, target)
        licence = next(iter(clone.glob("LICENSE*")), None)
        if licence:
            shutil.copy2(licence, target / "LICENSE-ORIGIN.txt")
        commit = subprocess.run(["git", "-C", str(clone), "log", "-1", "--format=%h %cs"], capture_output=True, text=True).stdout.strip()
        versions[name] = {"from": f"https://github.com/{repo}", "commit": commit}
        say(f"Installed {name} ({commit})")
    (STORE / "VERSIONS.json").write_text(json.dumps(versions, indent=1), encoding="utf-8")
    return list(versions)


def _skills_into(project: Path, commands: bool) -> list[str]:
    """Copy the skills into the project's .claude/skills. Returns the names copied."""
    names = installed()
    for name in names:
        target = project / ".claude" / "skills" / name
        if not target.exists():
            shutil.copytree(STORE / name, target)
        md = target / "SKILL.md"
        text = (STORE / name / "SKILL.md").read_text(encoding="utf-8")     # from the store, so the setting can change later
        end = text.find("\n---", 4)                        # the end of the skill's header block
        if not commands and end > 0 and "\nhooks:" in text[:end]:
            # This skill asks Claude Code to run one of its scripts by itself whenever a session ends. Without
            # leave to run commands nothing of the skill's should run on its own either: that part is left out.
            text = re.sub(r"\nhooks:\n(?:[ \t]+.*\n?)*", "\n", text[:end]).rstrip("\n") + text[end:]
        md.write_text(text, encoding="utf-8")
    return names


def uses_3d(page: Path) -> bool:
    try:
        return MARK in page.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def kit_into(project: Path, skill: bool = True) -> tuple[int, list[str]]:
    """Give the project the 3D engine, its skill, and the client's photographs (and any .glb models the owner put in
    assets/models) in a form a page opened from disk can put inside the scene. Returns (photographs written, model
    file names). Always refreshed: these are ORION's files."""
    target = project / "assets" / "3d"
    target.mkdir(parents=True, exist_ok=True)
    for f in (KIT / "dist").iterdir():
        shutil.copy2(f, target / f.name)
    if skill:
        folder = project / ".claude" / "skills" / "immersive-3d"
        if folder.exists():
            shutil.rmtree(folder)                          # a folder this function made, replaced by the current copy
        shutil.copytree(KIT / "skill", folder)
    from PIL import Image
    lines = []
    for f in sorted((project / "assets").glob("photo-*.jpg"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))[:8]:
        try:
            im = Image.open(f).convert("RGB")
            im.thumbnail((1280, 1280))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=76, optimize=True)
            lines.append(f'  {json.dumps(f.name)}: "data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode()}"')
        except OSError:
            continue
    (target / "photos.js").write_text(
        "// Written by ORION: the client's photographs for use inside the 3D scene when the site is opened from disk.\n"
        "// The engine fetches this file by itself, and only then. On a web server it is never downloaded.\n"
        "Object.assign(ORION3D.photos, {\n" + ",\n".join(lines) + "\n});\n", encoding="utf-8")
    # Models are the owner's to supply (made in Blender, bought, generated): shapes that code cannot draw.
    (project / "assets" / "models").mkdir(exist_ok=True)
    glbs, room = [], 24_000_000
    for f in sorted((project / "assets" / "models").glob("*.glb")):
        if f.stat().st_size <= room:
            room -= f.stat().st_size
            glbs.append(f)
    (target / "models.js").write_text(
        "// Written by ORION: the model files in assets/models, for when the site is opened from disk. Never downloaded on a web server.\n"
        "Object.assign(ORION3D.models, {\n" + ",\n".join(
            f'  {json.dumps(f.name)}: "data:model/gltf-binary;base64,{base64.b64encode(f.read_bytes()).decode()}"' for f in glbs) + "\n});\n",
        encoding="utf-8")
    return len(lines), [f.name for f in glbs]


# Taste's checker fails a page for a real phone number, a street number or a postcode (its pages are demonstrations).
# It has an option for "the contacts the brief gives", --address-allow, but its finish gate never passes it on.
GATE_ARGS = "...(opts.primary ? ['--primary', opts.primary] : [])];"
GATE_HELPER = ("// Added by ORION for this client project: the checker's own --address-allow, which the gate does not pass on.\n"
               "// The client's real contacts are in .taste-skill/address-allow.txt (one line, | between them).\n"
               "const orionContacts = d => { try { const v = fs.readFileSync(path.join(d, '.taste-skill', 'address-allow.txt'), 'utf8')"
               ".trim(); return v ? ['--address-allow', v] : []; } catch { return []; } };\n")


def allow_contacts(project: Path, content: dict) -> tuple[str, bool]:
    """Make the client's real contacts pass Taste's checker. Returns (the allowed contacts, whether the gate was taught).

    The contacts go into .taste-skill/address-allow.txt, and this project's copy of the gate is given two lines so
    it hands them to the checker. If a newer version of the skill has changed that spot, nothing is edited and the
    brief tells the agent to pass the option, or waive those findings, by hand.
    """
    given = [*content.get("phones", [])[:3], *content.get("emails", [])[:2], content.get("address", "")]
    allow = "|".join(dict.fromkeys(re.sub(r"[|\r\n]+", " ", g).strip() for g in given if g and g.strip()))
    (project / ".taste-skill").mkdir(exist_ok=True)
    (project / ".taste-skill" / "address-allow.txt").write_text(allow, encoding="utf-8")
    gate = project / ".claude" / "skills" / "design-taste-frontend" / "scripts" / "gate.mjs"
    if not gate.exists():
        return allow, False
    text = gate.read_text(encoding="utf-8")
    if "orionContacts" in text:
        return allow, True
    anchor = "const dotOf = d => path.join(d, '.taste-skill');"
    if text.count(GATE_ARGS) != 1 or anchor not in text:
        return allow, False
    text = text.replace(GATE_ARGS, GATE_ARGS[:-2] + ", ...orionContacts(proj)];", 1).replace(anchor, GATE_HELPER + anchor, 1)
    gate.write_text(text, encoding="utf-8")
    return allow, True


def quiet_impeccable(project: Path) -> None:
    """Impeccable sends an anonymous record of the design direction it picked unless told not to: tell it not to."""
    cfg = project / ".impeccable" / "config.json"
    try:
        data = json.loads(cfg.read_text(encoding="utf-8")) if cfg.exists() else {}
    except ValueError:
        return                                             # not ours to rewrite
    if data.get("telemetry") is not False:
        cfg.parent.mkdir(exist_ok=True)
        cfg.write_text(json.dumps(dict(data, telemetry=False), indent=1), encoding="utf-8")


REVIEW = """() => ({
  overflow: document.documentElement.scrollWidth > innerWidth + 2,
  broken: [...document.images].filter(i => i.complete && i.naturalWidth === 0).length,
  h1: document.querySelectorAll('h1').length,
  clipped: [...document.querySelectorAll('h1, h2, h3, button, a')].filter(e => e.scrollWidth > e.clientWidth + 2 && getComputedStyle(e).overflow !== 'visible').length,
  // a heading whose words are wider than the column it was given: they run on under whatever is beside it
  spill: [...document.querySelectorAll('h1, h2, h3')].filter(e => e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 2).map(e => e.innerText.slice(0, 40)),
  // A heading and a picture that both sit in the normal flow of the page and still overlap: a layout that broke.
  // (A title deliberately laid over its photograph is positioned, and is left alone.)
  covered: (() => { const laid = e => { for (let n = e; n && n !== document.body; n = n.parentElement) {
        const p = getComputedStyle(n).position; if (p === 'absolute' || p === 'fixed') return true; } return false; };
      return [...document.querySelectorAll('h1, h2, h3')].filter(h => { const r = h.getBoundingClientRect();
        if (r.width < 4 || laid(h)) return false;
        return [...document.images].some(i => { if (laid(i)) return false; const q = i.getBoundingClientRect();
          const w = Math.min(r.right, q.right) - Math.max(r.left, q.left), t = Math.min(r.bottom, q.bottom) - Math.max(r.top, q.top);
          return w > 12 && t > 8 && w * t > r.width * r.height * 0.1; }); }).map(h => h.innerText.slice(0, 40)); })(),
})"""


READY = ("window.ORION3D && ORION3D.stages[0] && "
         "(document.documentElement.classList.contains('o3d-ready') || !ORION3D.stages[0].ok)")
SHOT = """() => { const s = ORION3D.stages[0].info(); const vis = e => { const b = e.getBoundingClientRect();
    return b.width > 4 && b.bottom > innerHeight * 0.2 && b.top < innerHeight * 0.8; };
  const faint = e => { for (let n = e; n && n !== document.body; n = n.parentElement) if (parseFloat(getComputedStyle(n).opacity) < 0.15) return true; return false; };
  return { calls: s.calls, triangles: s.triangles, errors: s.errors,
    // words that should have arrived by now and have not: a reveal that never fires leaves a section empty
    unseen: [...document.querySelectorAll('[data-reveal]')].filter(e => vis(e) && faint(e)).map(e => (e.innerText || e.tagName).trim().slice(0, 40)) }; }"""


FLICKER = 0.003                                   # more of a frame than this changing sharply is seen as shimmer


def _unsteady(page) -> float:
    """How much of this shot is not steady, 0 to 1. Time is stopped and the scene photographed three times with the
    camera turned a quarter of a pixel between them. A sound picture hardly changes; surfaces fighting over the same
    depth, patterns finer than a pixel and shaders that hang on rounding change whole patches."""
    from PIL import Image, ImageChops
    if not page.evaluate("typeof ORION3D.stages[0].hold === 'function'"):
        return 0.0
    page.add_style_tag(content=".o3d-page{visibility:hidden!important}")       # the scene alone: the page's own motion is not its fault
    page.evaluate("ORION3D.stages[0].hold(true)")
    frames = []
    for turn in (0, 0.25, 0.5):
        page.evaluate("k => ORION3D.stages[0].jog(k)", turn)
        page.wait_for_timeout(260)
        frames.append(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("L"))
    page.evaluate("() => { ORION3D.stages[0].jog(0); ORION3D.stages[0].hold(false); "
                  "document.querySelectorAll('style').forEach(s => { if (s.textContent.includes('.o3d-page{visibility:hidden')) s.remove(); }); }")
    worst = 0.0
    for a, b in ((frames[0], frames[1]), (frames[1], frames[2])):
        hist = ImageChops.difference(a, b).histogram()
        worst = max(worst, sum(hist[81:]) / max(1, a.width * a.height))
    return worst


def _shots_3d(browser, f: Path, name: str, viewport: dict, shots: Path, problems: list[str], made: list[str]) -> None:
    """Photograph a 3D page once per chapter of its camera path, the way a visitor meets it, and check what a still
    picture cannot show: script errors, text that never appears, a frame with nothing in it, and what it costs to draw."""
    from PIL import Image, ImageStat
    phone = name == "mobile"
    # The desktop pass runs with motion on, so reveals and the intro are the real ones; the phone pass with motion
    # off, which also checks the page for a visitor who asked for that.
    page = browser.new_page(viewport=viewport, device_scale_factor=1, reduced_motion="reduce" if phone else "no-preference",
                            has_touch=phone, is_mobile=phone)
    where, logs, missing = f"{f.name} at {viewport['width']} px", [], []
    page.on("pageerror", lambda e: logs.append(str(e)[:260]))
    page.on("console", lambda m: logs.append(m.text[:260]) if m.type == "error" and "Failed to load resource" not in m.text else None)
    page.on("requestfailed", lambda r: missing.append(r.url.rsplit("/", 1)[-1][:80]))
    try:
        page.goto(f.as_uri(), wait_until="load", timeout=30000)
        try:
            page.wait_for_function(READY, timeout=45000)
        except Exception:  # noqa: BLE001
            problems.append(f"{where}: the 3D stage never drew a frame (a script error before stage.start(), or it was not called)")
        info = page.evaluate("window.ORION3D && ORION3D.stages[0] ? ORION3D.stages[0].info() : null")
        if not info or not info["ok"]:
            if info:
                problems.append(f"{where}: no WebGL in the review browser ({info['reason'][:80]}), so the scene could not be checked")
            for line in list(dict.fromkeys(logs))[:6]:
                problems.append(f"{where}: script error: {line}")
            shot = shots / f"{f.stem}-{name}.jpg"
            page.screenshot(path=str(shot), type="jpeg", quality=74)
            made.append(f"brief/review/{shot.name}")
            return
        if info["chapters"] < 2:
            problems.append(f"{where}: the camera has {info['chapters']} chapter(s); a scroll-driven page needs one per section")
        worst = {"calls": 0, "triangles": 0}
        for i in range(max(1, info["chapters"])):
            page.evaluate("""i => { const s = ORION3D.stages[0]; s._layout(); document.documentElement.style.scrollBehavior = 'auto';
                scrollTo(0, s._anchors.length ? s._anchors[i] : 0); }""", i)
            page.wait_for_timeout(700 if phone else 2300)
            facts = page.evaluate(SHOT)
            shot = shots / f"{f.stem}-{name}-shot{i + 1}.jpg"
            page.screenshot(path=str(shot), type="jpeg", quality=80)
            made.append(f"brief/review/{shot.name}")
            for k in worst:
                worst[k] = max(worst[k], facts[k])
            logs += facts["errors"]
            for text in facts["unseen"][:2]:
                problems.append(f"{where}, shot {i + 1}: the text '{text}' never appears (its reveal did not fire, or something keeps it invisible)")
            if ImageStat.Stat(Image.open(shot).convert("L").resize((64, 36))).stddev[0] < 5:
                problems.append(f"{where}, shot {i + 1}: almost nothing to see, the frame is one flat colour (camera inside or behind something, "
                                "no light, or a shader that did not compile)")
            elif not phone:
                shake = _unsteady(page)
                if shake > FLICKER:
                    problems.append(f"{where}, shot {i + 1}: {shake * 100:.1f}% of the picture flickers when the camera moves a quarter of a pixel. "
                                    "Look for two surfaces in the same place or within a few centimetres (z-fighting), a pattern finer than "
                                    "a pixel far from the camera, or a shader value that depends on rounding. See 'Steady pictures' in the skill.")
        if worst["calls"] > 150:
            problems.append(f"{where}: {worst['calls']} draw calls in one shot (budget 150): draw repeated things with stage.instances")
        if worst["triangles"] > 600_000:
            problems.append(f"{where}: {worst['triangles']:,} triangles in one shot (budget 600,000)")
        for line in list(dict.fromkeys(logs))[:6]:
            problems.append(f"{where}: script error: {line}")
        if missing:
            problems.append(f"{where}: missing file(s) the page asks for: {', '.join(list(dict.fromkeys(missing))[:8])}")
        facts = page.evaluate(REVIEW)
        if facts["overflow"]:
            problems.append(f"{where}: the page scrolls sideways")
        if facts["h1"] != 1:
            problems.append(f"{where}: {facts['h1']} main headings instead of one")
    finally:
        page.close()


def review(project: Path) -> tuple[list[str], list[str]]:
    """Photograph every page the agent built, at desktop and phone width, into brief/review. Returns (problems, pictures).

    The agent cannot open a browser; this is how it gets to see its own work, and how the owner sees it.
    """
    from . import render
    shots = project / "brief" / "review"
    shots.mkdir(parents=True, exist_ok=True)
    for old in shots.glob("*.jpg"):
        old.unlink()
    files = sorted(project.glob("*.html"), key=lambda f: (f.name != "index.html", f.name))

    def work():
        from playwright.sync_api import sync_playwright
        problems, made = [], []
        with sync_playwright() as p:
            browser = render._browser(p)
            try:
                for name, (viewport, scale) in render.SIZES.items():
                    page = browser.new_page(viewport=viewport, device_scale_factor=1, reduced_motion="reduce")
                    for f in files:
                        if uses_3d(f):
                            _shots_3d(browser, f, name, viewport, shots, problems, made)
                            continue
                        page.goto(f.as_uri(), wait_until="load", timeout=30000)
                        page.evaluate("""async () => { await document.fonts.ready; const imgs = [...document.images];
                            imgs.forEach(i => { i.loading = 'eager'; });
                            await Promise.all(imgs.map(i => i.complete ? 0 : new Promise(r => { i.onload = i.onerror = r; setTimeout(r, 4000); }))); }""")
                        page.wait_for_timeout(250)
                        facts = page.evaluate(REVIEW)
                        where = f"{f.name} at {viewport['width']} px"
                        if facts["overflow"]:
                            problems.append(f"{where}: the page scrolls sideways")
                        if facts["broken"]:
                            problems.append(f"{where}: {facts['broken']} picture(s) do not load")
                        if facts["h1"] != 1:
                            problems.append(f"{where}: {facts['h1']} main headings instead of one")
                        if facts["clipped"]:
                            problems.append(f"{where}: {facts['clipped']} heading(s) or button(s) cut off")
                        for text in facts["spill"][:3]:
                            problems.append(f"{where}: the heading '{text}' is wider than its column and runs under what is beside it")
                        for text in facts["covered"][:3]:
                            problems.append(f"{where}: the heading '{text}' overlaps a picture")
                        height = min(int(page.evaluate("document.documentElement.scrollHeight")), 7000)
                        shot = shots / f"{f.stem}-{name}.jpg"
                        page.screenshot(path=str(shot), type="jpeg", quality=72, full_page=True,
                                        clip={"x": 0, "y": 0, "width": viewport["width"], "height": height})
                        made.append(f"brief/review/{shot.name}")
                    page.close()
            finally:
                browser.close()
        return problems, made
    return render._apart(work)


def review_task(problems: list[str], shots: list[str], again: bool = False) -> str:
    """What to ask the agent once its pages have been photographed."""
    found = "\n".join(f"- {p}" for p in problems) or "- none"
    if any("-shot" in s for s in shots):
        return (("These are new pictures, taken after your last round of fixes. " if again else
                 "You built this website in an earlier session without being able to see it. ")
                + "The 3D home page has been photographed once per shot of its camera path, at desktop width (1440, motion on) "
                "and phone width (390): the files ending -shot1, -shot2 and so on. The ordinary pages are photographed whole. "
                "All of them: " + ", ".join(shots) + ".\n"
                "Open every picture. Look at each shot as a still from a film, and be hard on it:\n"
                "- Is the subject clearly there, lit, and clear of the words? (Aim the camera at it and use `shift` or `lift`.)\n"
                "- Is any frame black, empty, mostly bare ground or sky, or blown out to white?\n"
                "- Is anything cut by the frame edge that should not be, or is the camera inside or behind an object?\n"
                "- Do the words read over the picture behind them, at both widths?\n"
                "- Does each shot show something of this business that the one before did not?\n"
                "- Does it look made with care, or like plain boxes? Add the small parts where the camera is close.\n"
                f"Automatic checks found:\n{found}\n"
                "Fix the scene and the page (not `assets/3d/`, which is the engine). Follow `.claude/skills/immersive-3d/SKILL.md` "
                "and every rule in brief/BRIEF.md. When you are done, add a short 'After review' section to HANDOVER.md saying "
                "what you changed" + (" this time." if again else "."))
    return ("You built this website in an earlier session without being able to see it. Every page has now been "
            "photographed at desktop width (1440) and phone width (390): " + ", ".join(shots) + ".\n"
            "Open every one of those pictures and look at it as the designer of this site. Fix what you find: text over "
            "pictures, anything cut off or running off the side, uneven or cramped spacing, empty stretches, text that is "
            "hard to read, sections that look unfinished, a phone layout that is only the desktop one squeezed.\n"
            f"Automatic checks found:\n{found}\n"
            "Keep the content and every rule in brief/BRIEF.md. When you are done, add a short 'After review' section to "
            "HANDOVER.md saying what you changed.")


def _markdown(pg: dict) -> str:
    """One page of theirs as text the agent can read: their words, their photos, in order."""
    out = [f"# {pg['title']}", ""]
    if pg["lead"]:
        out += [pg["lead"], ""]
    if pg["photo"]:
        out += [f"![]({pg['photo']['file']})", ""]
    for s in pg["sections"]:
        if s["heading"]:
            out += [f"## {s['heading']}", ""]
        for tile in s.get("tiles") or []:
            out += [f"### {tile['heading']}", f"![]({tile['photo']['file']})", ""]
        out += [p + "\n" for p in s["paras"]]
        for rows in s["lists"]:
            out += [f"- {r}" for r in rows] + [""]
        for rows in s["tables"]:
            out += ["| " + " | ".join(r) + " |" for r in rows] + [""]
        out += [f"> {q['text']}\n" for q in s["quotes"]]
        out += [f"![]({i['file']})" for i in s["images"]] + ([""] if s["images"] else [])
    return "\n".join(out).strip() + "\n"


def prepare(lead: dict, root: Path, notes: str = "", style: str = "") -> tuple[Path, str]:
    """Make (or refresh) the project folder for this lead's website. Returns (folder, the task for the agent).

    style "3d": a home page that is a 3D world the page scrolls through, in a folder of its own beside the ordinary build.

    Only ORION's own files are written: brief/, the skills, and CLAUDE.md when there is none. Anything the agent or
    the owner already made in the folder is left alone.
    """
    out = LEADS / lead["domain"]
    data = audit.load(out)
    if not data or not (out / "redesign" / "index.html").exists():
        raise RuntimeError("That lead has no redesign yet. Run redesign_site first: it reads their whole site.")
    content = data["content"]
    lang = "bg" if content.get("cyrillic") or content.get("lang") == "bg" else (content.get("lang") or "en")
    labels = dict(LABELS["en"], **LABELS.get(lang, {}))
    content["address"] = pages.find_address(content)
    inner = pages.build(content, labels)
    name = lead.get("name") or business_name(content)
    immersive = style == "3d"
    project = root / f"{pages.slug(name) or pages.slug(lead['domain']) or 'client'}{'-3d' if immersive else ''}-website"
    commands = bool(config.get("claude.website_commands", False))
    brief = project / "brief"
    (brief / "content").mkdir(parents=True, exist_ok=True)
    (project / "assets").mkdir(exist_ok=True)
    for f in (out / "redesign" / "assets").iterdir():      # their logo and photos; fonts are the agent's choice
        if f.is_file() and f.suffix.lower() in (".jpg", ".png", ".svg") and not (project / "assets" / f.name).exists():
            shutil.copy2(f, project / "assets" / f.name)
    (project / "assets" / "fonts").mkdir(exist_ok=True)      # open-licence type with Latin and Cyrillic, for the agent to use
    for f in list((HERE / "fonts").glob("*.woff2")) + [HERE / "fonts" / "OFL.txt"]:
        if f.exists() and not (project / "assets" / "fonts" / f.name).exists():
            shutil.copy2(f, project / "assets" / "fonts" / f.name)
    for old in (brief / "content").glob("*.md"):
        old.unlink()
    home = pages.sections(content.get("flow", []))
    home_page = {"title": name, "lead": (content.get("footerText") or [""])[0], "photo": None, "sections": [
        dict(s, images=[p for p in (pages.photo(content, i) for i in s["images"]) if p], tiles=[]) for s in home]}
    (brief / "content" / "index.md").write_text(_markdown(home_page), encoding="utf-8")
    for pg in inner:
        (brief / "content" / pg["file"].replace(".html", ".md")).write_text(_markdown(pg), encoding="utf-8")
    for shot in ("before-desktop.jpg", "before-full.jpg", "before-mobile.jpg", "after-desktop-full.jpg"):
        if (out / shot).exists():
            shutil.copy2(out / shot, brief / shot.replace("after-desktop-full", "quick-preview-by-template"))
    meta = json.loads((out / "redesign.json").read_text(encoding="utf-8")) if (out / "redesign.json").exists() else {}
    logo = (content.get("logo") or {}).get("file", "")
    findings = "\n".join(f"- {f['title']}: {f['why']}" for f in data["findings"][:8]) or "- nothing serious"
    listing = "\n".join(f"- `{pg['file']}`: {pg['label']}" + (f" (their page: {pg['source']})" if pg["source"] else " (new)")
                        for pg in [{"file": "index.html", "label": labels["home"], "source": data["url"]}] + inner)
    skills = _skills_into(project, commands)
    if immersive and (out / "models").is_dir():        # models made or chosen for this lead (make_3d_model)
        (project / "assets" / "models").mkdir(exist_ok=True)
        for f in (out / "models").glob("*.glb"):
            shutil.copy2(f, project / "assets" / "models" / f.name)
    in_scene, glbs = kit_into(project) if immersive else (0, [])
    allowed, taught = allow_contacts(project, content)
    quiet_impeccable(project)
    scripts = ("You cannot run shell commands in this session. Where a skill tells you to run one of its scripts, do what "
               "the script is for by hand, following the skill's written rules, and carry on. Do not stop or ask.")
    if commands:
        scripts = ("You may run the skills' own scripts (their checkers and helpers) in this folder.\n"
                   "The design-taste-frontend checker fails a page for a real phone number, street number or postcode. "
                   "Here those are the client's own and must stay. "
                   + ("Its finish gate in this project already allows them (`.taste-skill/address-allow.txt`). " if taught else
                      "Its finish gate cannot be told about them in this version. ")
                   + f"When you run `consistency.mjs` yourself, add `--address-allow \"{allowed}\"`. If the gate still "
                   "reports `phone-number`, `street-number` or `postcode` for one of these contacts, waive that finding in "
                   "`.taste-skill/waivers.json` with the reason \"the client's real contact, given in the brief\". Never "
                   "remove or disguise a contact to make a check pass.")
    owner = f"\n## From the owner\n\n{notes.strip()}\n" if notes.strip() else ""
    roles = "\n".join(f"- `{s}`: {ROLES.get(s, 'see its SKILL.md')}." for s in ROLES if s in skills) or "NONE INSTALLED"
    credits = meta.get("credits") or []
    stock_rule = "" if not credits else (
        " The files named `stock-*` (or the photograph addresses below) are free placeholder photographs chosen for this "
        "business: " + "; ".join(f"{c.get('by') or c['provider']} ({c['provider']}, {c.get('by_url') or 'no link'})" for c in credits)
        + ". Use them only as atmosphere where the client has nothing of its own, never as its premises, people or work, "
        "name the photographers in one footer line, and list them in HANDOVER.md as placeholders to replace.")
    cyrillic = "" if lang != "bg" or config.get("leads.redesign.bulgarian_letterforms", False) else (
        "\n   Bulgarian type: with `lang=\"bg\"` these and many other fonts switch to their special Bulgarian letter shapes "
        "(в like B, т like m, д like g). The owner wants ordinary Cyrillic. Keep `lang=\"bg\"` and put "
        "`*,*::before,*::after{font-feature-settings:\"locl\" 0 !important}` in the stylesheet. It must be on every element "
        "and `!important`, because each `font:` shorthand resets it.")
    files_rule = ("No framework, no build step, no CDN: fonts and scripts are local files." if not immersive else
                  "No framework, no build step, no CDN, no `import` and no `type=\"module\"`: fonts and scripts are local files, and "
                  "the only library is the 3D engine already in `assets/3d/` (do not edit that folder).")
    photos_note = f" (and {in_scene} of their photographs can be placed inside the scene with `stage.photo`)" if in_scene else ""
    models_note = ("there are no model files" if not glbs else
                   "except the model files the owner supplied in `assets/models/` (" + ", ".join(f"`{g}`" for g in glbs) + "): load each with "
                   "`ORION3D.loadModel('assets/models/<file>')`, give it a place in the world that suits what its name says it is, "
                   "light it, and make it the subject of a shot. Each is one unit across, stands on y = 0 and faces +Z: scale it "
                   "to its true size. A model whose name starts `wordmark-` is the business's name in solid letters. The others "
                   "are generated shapes of the kind of thing the business works with: decoration, never shown as its own "
                   "products, and listed in HANDOVER.md as generated")
    three_d = "" if not immersive else f"""
## This build is 3D

The home page is one 3D world behind the page's own HTML, and the camera travels through it as the visitor scrolls,
one shot per section. The other pages listed above are ordinary fast pages in the same type and colours, without 3D.

- Read `.claude/skills/immersive-3d/SKILL.md` and its `example/` (a complete working page) before designing. It has the
  page skeleton, the engine's functions, how to direct the scene, the budgets, and how to write a scene nobody can
  watch while writing it. Its rules are part of this brief.
- The engine is `assets/3d/orion3d.min.js` (three.js r170 plus ORION's stage) with `assets/3d/orion3d.css`. You write
  `index.html`, the stylesheet and `assets/scene.js`.
- Build the world out of what this business really does, taken from `brief/content/`. Where the brief gives a number,
  the scene shows that number. Shapes come from code; {models_note}{photos_note}.
- Their photographs still appear in the HTML beside the words they belong to (rule 3).
- With no WebGL, and for a visitor who asked for less motion, the page must still read well: see the skill.
- ORION will photograph every shot after you finish and give you the pictures to work from. Write HANDOVER.md now anyway.
"""
    (brief / "BRIEF.md").write_text(f"""# Website for {name}

Real client work. The business exists and this site will go live on its own domain.

- Business: {name} ({lead.get('niche') or 'local business'}), {lead.get('location') or content['address']}
- Their current site: {data['url']}
- Language of the site: {LANGUAGES.get(lang, lang)}. Write every word of the site in this language. Do not translate their text into another language.
- Brand colour taken from their site or logo: {meta.get('brand', 'unknown')}{' (logo: `' + logo + '`)' if logo else ' (no logo file was found: set their name in type)'}

## Contact details (use exactly these, everywhere)

- Phone: {(content.get('phones') or ['none found'])[0]}
- Email: {(content.get('emails') or ['none found'])[0]}
- Address: {content['address'] or 'none found'}
- Opening hours: {'; '.join(content.get('hours') or []) or 'none found: do not show any'}

## What is wrong with the site they have (measured)

{findings}

Screenshots of it: `brief/before-desktop.jpg`, `brief/before-full.jpg`, `brief/before-mobile.jpg`.

## Pages to build

{listing}

Each page's text and photos are in `brief/content/<page>.md`, in their own words and their own order. Keep the
meaning and the facts. You may tighten sentences, reorder sections and write headings, navigation labels and
button text. You may not add facts.

## Rules that outrank everything, including the skills

1. Nothing invented: no prices, opening hours, years, numbers, awards, guarantees, reviews, team members or
   services that are not in `brief/`. If something a page needs is missing, leave it out and list it in HANDOVER.md.
2. The real phone number, email and address above, as real links (`tel:`, `mailto:`). Never placeholder contacts.
3. Their own photographs first (in `assets/`, named `photo-*`).{stock_rule} No other stock, stand-in or generated
   images. Where there is no photograph for a place, design with type, colour and space.
4. Plain HTML, CSS and a little JavaScript at the root of this folder: `index.html`, one file per page, `assets/`.
   {files_rule} Relative links, so the site works
   from any folder and opened straight from disk. `assets/fonts/` has Manrope (400 to 800) and Playfair Display
   (500, 600, italic 500) as woff2, each in a `-latin-` and a `-cyrillic-` file, free to use (OFL). Use them, or
   another typeface only if you can supply its files; never a font that only exists on Windows.{cyrillic}
5. Every page has `<meta name="robots" content="noindex">` until the owner launches it, one `<h1>`, a title and a
   description, works at 390, 768 and 1440 pixels wide without sideways scrolling, and can be used by keyboard.
6. The enquiry form is plain HTML with `action="#"`; say in HANDOVER.md that it needs wiring to the client's email.

## The design skills

{len(skills)} skills are installed in `.claude/skills/`. Load each before the part of the work it is for, and build to
their standard:

{roles}

Where a skill and this brief disagree, this brief wins. In particular: `design-taste-frontend` tells you to print
no real phone number, to put contacts on `.example` and to assume plausible hours and prices. Those rules are for
demonstration sites. They do NOT apply here: rules 1 to 3 above do.
{scripts}

`brief/quick-preview-by-template.jpg` is a quick template version made automatically from the same content. It is
the baseline to beat, not a design to copy.
{three_d}{owner}
## When you finish

Write `HANDOVER.md`: the pages built, the design direction in three sentences, what the client must supply or
decide, and anything you were unsure of.
""", encoding="utf-8")
    if not (project / "CLAUDE.md").exists():
        (project / "CLAUDE.md").write_text(
            f"# {name}: client website\n\nRead `brief/BRIEF.md` first; its rules outrank the skills in `.claude/skills/`.\n"
            "The site is plain HTML at the root of this folder. `brief/` is reference material: do not link to it from "
            "the site and do not edit it.\n", encoding="utf-8")
    task = (f"Build the website for {name} in this folder. Read brief/BRIEF.md first and follow it exactly: it lists the "
            f"pages, gives each page's text in brief/content/, the photos in assets/, and the rules. Use the design "
            f"skills in .claude/skills/ ({', '.join(skills)}) as the brief says. Build every page listed, "
            f"then write HANDOVER.md."
            + (" This is the 3D build: the home page is a scroll-driven 3D scene made with the engine in assets/3d/. Read "
               ".claude/skills/immersive-3d/SKILL.md and its example before anything else, and plan the world and every "
               "camera shot in coordinates before you write the scene." if immersive else "")
            + (f" The owner adds: {notes.strip()}" if notes.strip() else ""))
    return project, task
