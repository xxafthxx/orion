"""Take stale notes out of the mind map.

Only notes ORION exported itself (`orion_memory_id` in the front matter, under `ORION/`) are touched, and they are
moved, never deleted: into `.orion-archive/<time>/` inside the vault, a dot-folder that the mind map (notegraph) and
Obsidian both skip. That makes the tidy reversible, which is why ORION may do it on the owner's word without asking
which notes: `restore` puts the last batch back. The owner's own notes are never moved."""
from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import datetime
from pathlib import Path

from . import config, llm, notegraph

log = logging.getLogger(__name__)
ARCHIVE = ".orion-archive"
MANIFEST = "removed.json"
SHARE = 0.5                                        # without a topic, one tidy takes out at most this share of the notes
JUDGE = {"type": "object", "properties": {"remove": {"type": "array", "items": {
    "type": "object", "properties": {"n": {"type": "integer"}, "reason": {"type": "string"}},
    "required": ["n", "reason"]}}}, "required": ["remove"]}


def vault() -> Path:
    folder = notegraph.vault_path()
    if not folder or not Path(folder).is_dir():
        raise RuntimeError("No notes folder is connected to the mind map, so there is nothing to tidy.")
    return Path(folder).resolve()


def own_notes(root: Path) -> list[dict]:
    """ORION's exported notes, oldest first: {path, id, kind, source, created, title, body}."""
    out = []
    base = root / "ORION"
    for path in sorted(base.rglob("*.md")) if base.is_dir() else []:
        rel = path.relative_to(root).as_posix()
        if any(part.startswith(".") for part in path.relative_to(root).parts) or not notegraph._safe(path, root):
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        front = re.match(r"\A---\s*\n(.*?)\n---(?:\n|$)", text.replace("\r\n", "\n"), re.S)
        number = re.search(r"^orion_memory_id:\s*(\d+)\s*$", front[1], re.M) if front else None
        if not number:
            continue                                # the owner's own note, or a filing index: not ORION's to move
        body, title, _, _ = notegraph._note_content(rel, text)
        field = lambda name: (re.search(rf"^{name}:\s*(.+?)\s*$", front[1], re.M) or [None, ""])[1]  # noqa: E731
        out.append({"path": rel, "id": int(number[1]), "kind": field("kind"), "source": field("source"),
                    "created": field("created"),
                    "title": title, "body": re.sub(r"^#\s+.+\n+", "", body).strip()})
    return sorted(out, key=lambda n: (n["created"], n["id"]))


def _words(note: dict) -> set[str]:
    stop = set("user wants want that this with from have will would should about into more than like "
               "orion project projects the and for are was were been his him".split())
    return set(re.findall(r"[^\W\d_]{3,}", f"{note['title']} {note['body']}".casefold())) - stop


def repeats(notes: list[dict]) -> dict[str, str]:
    """Notes that say what a newer note says: the older copy goes. Decided by overlap, with no model."""
    out, words = {}, {n["path"]: _words(n) for n in notes}
    for i, old in enumerate(notes):
        for new in notes[i + 1:]:
            a, b = words[old["path"]], words[new["path"]]
            if len(a) < 4 or not b:
                continue
            same_title = old["title"].casefold().replace(" ", "") == new["title"].casefold().replace(" ", "")
            covered, both = len(a & b) / len(a), len(a & b) / len(a | b)
            if both >= 0.6 or (same_title and covered >= 0.45) or (covered >= 0.8 and len(a) >= 6):
                out[old["path"]] = f"repeated by the newer note '{new['title']}'"
                break
    return out


def judged(notes: list[dict], topic: str = "", abilities: str = "") -> dict[str, str]:
    """The local model's view of which notes no longer earn a place; {} when it cannot be asked."""
    if not notes:
        return {}
    lines = "\n".join(f"{i}. [{n['created'][:10]}, {n['kind']}] {n['title']}: "
                      + re.sub(r"\s+", " ", n["body"])[:260] for i, n in enumerate(notes, 1))
    owner = config.get("owner.name", "User")
    aim = (f"Remove ONLY the notes that are about: {topic}. Keep every other note." if topic.strip() else
           "Remove a note when it is: a request for a change that has clearly been made since; a one-off task or "
           "question that is over; an early version of something a later note states better; or a passing detail "
           "with nothing to act on. Keep lasting goals, preferences, strategy, how he works, current projects, and "
           "anything you are not sure about.")
    system = (f"You tidy {owner}'s mind map. Its notes were written automatically from his conversations with his "
              f"assistant ORION. Today is {datetime.now():%d %B %Y}. {aim} Give each removal a reason of a few "
              "words. Answer in JSON." + (f"\nWhat ORION can already do (a note asking for one of these is finished): "
                                          f"{abilities}." if abilities and not topic.strip() else ""))
    try:
        r = llm.chat(model=llm.model(), think=False, format=JUDGE, options=llm.options(temperature=0),
                     keep_alive=config.get("llm.keep_alive", "30m"),
                     messages=[{"role": "system", "content": system}, {"role": "user", "content": lines}])
        picks = json.loads(r.message.content or "{}").get("remove") or []
    except Exception as exc:  # noqa: BLE001  (an unreachable model leaves the repeats, which need none)
        from . import control
        if isinstance(exc, control.Cancelled):
            raise
        log.warning("mind map tidy: the model could not judge the notes: %s", exc)
        return {}
    out = {}
    for pick in picks:
        if isinstance(pick, dict) and isinstance(pick.get("n"), int) and 1 <= pick["n"] <= len(notes):
            why = re.sub(r"\s+", " ", str(pick.get("reason") or "no longer needed"))
            # the model names other notes by their place in its list, which means nothing to anyone else
            out[notes[pick["n"] - 1]["path"]] = re.sub(r"\bnotes? #?\d+(?:\s*(?:/|,|and)\s*\d+)*", "a later note", why)[:90]
    return out


def choose(notes: list[dict], topic: str = "", abilities: str = "") -> dict[str, str]:
    """{path: reason} for this tidy. A named topic takes what the model matched; otherwise repeats first, then the
    model's picks oldest first, never more than SHARE of the notes at once. A note he asked ORION to save
    (source: told) is his: only a topic he names can take it out."""
    if topic.strip():
        return judged(notes, topic)
    picks = repeats(notes)
    rest = [n for n in notes if n["path"] not in picks and n["source"] != "told"]
    for path, reason in judged(rest, abilities=abilities).items():
        picks.setdefault(path, reason)
    limit = int(len(notes) * SHARE)
    order = [n["path"] for n in notes if n["path"] in picks]          # oldest first
    return {p: picks[p] for p in order[:limit]}


def archive(root: Path, picks: dict[str, str], notes: list[dict]) -> list[dict]:
    """Move the picked notes into a new archive batch and write what was moved and why. Returns the moved notes."""
    if not picks:
        return []
    batch = root / ARCHIVE / datetime.now().strftime("%Y%m%d-%H%M%S")
    batch.mkdir(parents=True, exist_ok=False)
    titles, moved = {n["path"]: n["title"] for n in notes}, []
    for rel, reason in picks.items():
        source = root / rel
        if not source.is_file() or not notegraph._safe(source, root):
            continue
        target = batch / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        moved.append({"path": rel, "title": titles.get(rel, Path(rel).stem), "reason": reason})
    (batch / MANIFEST).write_text(json.dumps({"when": datetime.now().isoformat(timespec="seconds"), "notes": moved},
                                             ensure_ascii=False, indent=1), encoding="utf-8")
    return moved


def last_batch(root: Path) -> Path | None:
    """The newest batch that still holds notes."""
    folder = root / ARCHIVE
    batches = sorted((b for b in folder.iterdir() if b.is_dir() and (b / MANIFEST).is_file()), reverse=True) \
        if folder.is_dir() else []
    return next((b for b in batches if any(b.rglob("*.md"))), None)


def restore(root: Path) -> list[str]:
    """Put the last batch back where it was; a note whose place has been taken since stays in the archive."""
    batch = last_batch(root)
    if not batch:
        return []
    back = []
    for entry in json.loads((batch / MANIFEST).read_text(encoding="utf-8")).get("notes", []):
        source, target = batch / entry["path"], root / entry["path"]
        if source.is_file() and not target.exists() and target.resolve().is_relative_to(root):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(target))
            back.append(entry["title"])
    return back
