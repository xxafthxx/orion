"""ORION chooses who codes a job when the owner did not name anyone.

The decision is made in code, not by the conversational model, so it is repeatable and can be explained:

  size      how big the change looks (words in the request + the files it points at)
  ability   how likely each engineer is to finish a job of that size (a prior, corrected by ORION's own record)
  usage     how much of each cloud plan is left, against what a job of this size has cost before
  priority  high = best engineer first; normal = cheapest engineer likely to succeed; low = spare the cloud plans

The result is an ordered ladder. The first engineer starts; a failure or an exhausted plan moves the job one rung
down with the partial work. When the local model takes a job that is not small, a cloud model may be delegated the
(cheap) plan while the local model does the edits. An explicit choice by the owner never comes through here.
"""
from __future__ import annotations

import json
import re
import statistics
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import config

CLOUD = ("claude", "codex")
SIZES = ("small", "medium", "large")
# Chance of finishing a job of each size before ORION has a record of its own. The local model has never completed
# a change to ORION; these numbers are deliberately modest and are replaced by evidence as jobs finish.
ABILITY = {"local": {"small": 0.6, "medium": 0.25, "large": 0.05},
           "codex": {"small": 0.92, "medium": 0.86, "large": 0.75},
           "claude": {"small": 0.94, "medium": 0.9, "large": 0.85}}
# Share of the 5-hour window one job is expected to use, until measured.
COST = {"small": 3.0, "medium": 8.0, "large": 18.0}
LARGE = re.compile(r"\b(?:redesign\w*|rewrit\w*|refactor\w*|overhaul\w*|architecture|from scratch|whole|entire|"
                   r"migrat\w*|new system|pipeline|framework|rebuild\w*|way more|much (?:smarter|better)|"
                   r"self[- ]?(?:capable|coding|test\w*)|methodology)\b", re.I)
SMALL = re.compile(r"\b(?:typo|rename|wording|spelling|label|caption|tooltip|default|timeout|threshold|toggle|"
                   r"shortcut|volume|colou?r of|font size|a bit (?:bigger|smaller|faster|slower)|one line|"
                   r"small (?:change|fix|tweak)|tweak|bump)\b", re.I)
VISUAL = re.compile(r"\b(?:looks?|design\w*|style\w*|layout|animat\w*|3d|visual\w*|hud|galaxy|constellation|"
                    r"theme|colou?rs?|glow|beautiful|prettier|ui|interface|mind ?map|core)\b", re.I)
HIGH = re.compile(r"\b(?:urgent\w*|asap|right now|immediately|broken|crash\w*|critical|high priority|"
                  r"as fast as|can't use|cannot use|not working)\b", re.I)
LOW = re.compile(r"\b(?:low priority|no rush|when(?:ever)? you (?:have|get) time|not urgent|in the background|"
                 r"nice to have|some ?time|eventually|save (?:my )?(?:usage|tokens|credits))\b", re.I)
STOP = set("this that with from have make made want need like more some what when where which will would should "
           "could about into your yours orion please also just than then them they there here very much does done "
           "being been each every other only same such able change changes thing things user instruction".split())
_lock = threading.Lock()


def ledger_path() -> Path:
    return config.DATA / "routing.jsonl"


def live() -> bool:
    """Only the real running ORION keeps records. Unit tests and private test copies drive the same code with
    fake engineers; their results must never teach the router or fill the incident log."""
    from . import brain
    return brain.brain is not None and not config.TEST


def core_request(text: str) -> str:
    """The owner's own sentence, without the context ORION's brain wraps around it."""
    value = str(text or "")
    for marker in ("\n\nORION's task brief", "\nRecent user context:", "\nReference expert report"):
        value = value.split(marker)[0]
    for prefix in ("User's complete instruction (authoritative):", "Current instruction:"):
        value = value.replace(prefix, "")
    return value.strip()


def tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9_]{3,}", text.lower()) if w not in STOP}


def footprint(request: str, cwd) -> tuple[list[str], int]:
    """Source files whose name matches a word of the request, and their total lines: how much code is in play."""
    from . import localcoding
    root = Path(cwd)
    words = {w.replace("_", "") for w in tokens(request)}
    words |= {a + b for a, b in zip(re.findall(r"[a-z]+", request.lower()), re.findall(r"[a-z]+", request.lower())[1:])}
    if not root.is_dir() or not words:
        return [], 0
    hits, lines = [], 0
    try:
        names = list(localcoding.inventory(root.resolve()))
    except (RuntimeError, OSError):
        return [], 0
    for name in names:
        stem = Path(name).stem.lower().replace("_", "").replace("-", "")
        if len(stem) >= 4 and Path(name).suffix != ".md" and any(stem == w or (len(stem) >= 6 and stem in w) for w in words):
            hits.append(name.replace("\\", "/"))
            try:
                lines += sum(1 for _ in (root / name).open("rb"))
            except OSError:
                pass
    return sorted(hits)[:12], lines


def size_of(request: str, cwd=None) -> tuple[str, bool, list[str]]:
    """(small | medium | large, is it a visual change, why)."""
    text = core_request(request)
    files, lines = footprint(text, cwd) if cwd else ([], 0)
    large, small = len(set(m.lower() for m in LARGE.findall(text))), len(set(m.lower() for m in SMALL.findall(text)))
    parts = len(re.findall(r"\b(?:and then|also|as well as|plus|after that)\b|(?:^|\n)\s*(?:\d+[.)]|[-*])\s", text, re.I))
    sentences = len([s for s in re.split(r"[.!?\n]+", text) if len(s.split()) >= 4])
    score = 2 * large + min(parts, 3) + (len(text) > 500) + (sentences >= 5) + (len(files) >= 4) + (lines >= 1500) \
        - 2 * small
    visual = bool(VISUAL.search(text))
    if visual and lines >= 400:
        score += 1                                  # a look-and-feel change in a big front-end file is never small
    size = "large" if score >= 4 else "small" if score <= 0 and len(text) < 350 else "medium"
    why = [f"{len(text.split())} words"]
    if files:
        why.append(f"{len(files)} matching files, {lines} lines ({', '.join(files[:3])})")
    if large:
        why.append("asks for a broad change")
    if small:
        why.append("asks for a small tweak")
    if visual:
        why.append("changes how something looks")
    return size, visual, why


def priority_of(request: str, given: str = "") -> str:
    value = str(given or "").lower().strip()
    if value in ("high", "normal", "low"):
        return value
    text = core_request(request)
    return "high" if HIGH.search(text) else "low" if LOW.search(text) else "normal"


# ---------------------------------------------------------------- ORION's own record

def history() -> list[dict]:
    path = ledger_path()
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def record(engineer: str, kind: str, size: str, ok: bool, seconds: float, before: dict | None = None,
           after: dict | None = None, reason: str = "", visual: bool = False) -> None:
    """One finished attempt by one engineer. `before`/`after` are usage snapshots: what the attempt cost."""
    if not live():
        return
    used = {}
    for label, start in (before or {}).items():
        end = (after or {}).get(label)
        if end is not None and end >= start:      # a window that reset in between tells us nothing
            used[label] = round(end - start, 1)
    row = {"when": datetime.now().isoformat(timespec="seconds"), "engineer": engineer, "kind": kind, "size": size,
           "visual": visual, "ok": bool(ok), "seconds": round(seconds), "used": used, "reason": str(reason)[:200]}
    with _lock:
        path = ledger_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")


def ability(engineer: str, size: str, visual: bool = False, rows: list[dict] | None = None) -> float:
    """Prior blended with what actually happened: three imaginary jobs at the prior, then the evidence."""
    prior = ABILITY[engineer][size] * (0.5 if visual and engineer == "local" else 1.0)
    done = [r for r in (history() if rows is None else rows) if r.get("engineer") == engineer and r.get("size") == size]
    wins = sum(1 for r in done if r.get("ok"))
    return round((wins + prior * 3) / (len(done) + 3), 3)


def cost(engineer: str, size: str, window: str = "5-hour", rows: list[dict] | None = None) -> float:
    """Expected share of a usage window, in percent. Measured median once two jobs of that size were seen."""
    if engineer not in CLOUD:
        return 0.0
    seen = [r["used"][window] for r in (history() if rows is None else rows)
            if r.get("engineer") == engineer and r.get("size") == size and window in (r.get("used") or {})]
    if len(seen) >= 2:
        return round(max(0.5, statistics.median(seen)), 1)
    # Weekly prior: on 24 Nov 2026 one short Codex review moved the 5-hour and the weekly figure by 5 points each,
    # so the weekly window is treated as only about twice the 5-hour one until real jobs say otherwise.
    return COST[size] if window != "weekly" else round(COST[size] / 2, 1)


# ---------------------------------------------------------------- usage

def usage_snapshot(engineer: str) -> dict:
    """{window label: percent used} for windows that have not reset; {} when nothing is known."""
    from . import engineers
    if engineer not in CLOUD:
        return {}
    now = time.time()
    return {label: (0.0 if w.get("resets") and w["resets"] < now else float(w.get("pct", 0)))
            for label, w in ((engineers.usage(engineer) or {}).get("windows") or {}).items()}


def refresh_usage(max_age_hours: float = 3.0) -> None:
    """Bring the usage numbers up to date before deciding. Codex is free to read; Claude costs one tiny request,
    so only when its number is old, and never from a test copy."""
    from . import engineers
    try:
        engineers.codex_usage()
    except Exception:  # noqa: BLE001  a missing log must not block a coding job
        pass
    if config.TEST:
        return
    try:
        checked = (engineers.usage("claude") or {}).get("checked")
        age = (datetime.now() - datetime.fromisoformat(checked)).total_seconds() / 3600 if checked else 1e9
        if age > max_age_hours and not engineers.cooldown("claude"):
            engineers.refresh_claude_usage()
    except Exception:  # noqa: BLE001
        pass


def headroom(engineer: str, size: str, reserve: float, rows: list[dict] | None = None) -> tuple[bool, str]:
    """Can this plan afford a job of this size and still keep `reserve` percent back?"""
    if engineer not in CLOUD:
        return True, "no usage limit"
    used = usage_snapshot(engineer)
    if not used:
        return True, "usage not known yet"
    notes = []
    for label, pct in used.items():
        key = "weekly" if "week" in label else "5-hour"
        need, left = cost(engineer, size, key, rows), 100 - pct
        notes.append(f"{label} {left:.0f}% left, job needs about {need:.0f}%")
        if left - need < reserve:
            return False, f"{label} limit has {left:.0f}% left and this job needs about {need:.0f}%"
    return True, "; ".join(notes)


# ---------------------------------------------------------------- the decision

@dataclass
class Route:
    order: list[str]
    size: str = "medium"
    visual: bool = False
    priority: str = "normal"
    planner: str = ""                              # cloud engineer delegated the plan when local does the edits
    reasons: list[str] = field(default_factory=list)
    skipped: dict = field(default_factory=dict)    # engineer -> why it is not on the ladder
    failed: dict = field(default_factory=dict)     # engineer -> why it was taken off during the job
    kind: str = "develop"

    def demote(self, engineer: str, why: str) -> bool:
        """Take an engineer off the ladder after it failed. False when nobody is left to hand over to."""
        if engineer in self.order and len(self.order) > 1:
            self.order.remove(engineer)
            self.failed[engineer] = str(why)[:200]
            if self.planner == engineer:
                self.planner = ""
            return True
        return False

    def say(self) -> str:
        """Short enough to be spoken: who, why, who is next, who is left out."""
        from .engineers import LABELS
        text = f"I chose {LABELS[self.order[0]]} for this {self.size} job"
        if self.planner:
            text += f", with {LABELS[self.planner]} writing the plan"
        text += f", because {self.reasons[0]}." if self.reasons else "."
        if len(self.order) > 1:
            text += " If that fails I hand it to " + ", then ".join(LABELS[n] for n in self.order[1:]) + "."
        if self.skipped:
            text += " Not used: " + "; ".join(f"{LABELS[n]} ({why})" for n, why in self.skipped.items()) + "."
        return text

    def detail(self) -> str:
        """The full reasoning, for the HUD feed and coding_choice."""
        return self.say() + " Basis: " + "; ".join(self.reasons[1:]) + "."


def plan(kind: str, request: str, cwd=None, priority: str = "", available=None) -> Route:
    """Order the engineers for this job. `available` maps name -> (ready, why not) and exists for tests."""
    from . import engineers
    size, visual, why = size_of(request, cwd)
    level = priority_of(request, priority)
    rows = history()
    reserve = float(config.get("engineers.reserve_percent", 10))
    reserve = 0.0 if level == "high" else reserve * 2 if level == "low" else reserve
    configured = [n for n in (config.get(f"engineers.{kind}") or engineers.DEFAULT_ORDER[kind]) if n in engineers.RUNNERS]
    ready = available if available is not None else {
        s["name"]: (s["ready"], "not installed" if not s["installed"] else f"out of usage until {s['limited_until']}")
        for s in engineers.status()}
    candidates, skipped = [], {}
    for name in configured:
        ok, note = ready.get(name, (False, "not configured"))
        if not ok:
            skipped[name] = note
            continue
        fits, note = headroom(name, size, reserve, rows)
        if not fits:
            skipped[name] = note
            continue
        candidates.append(name)
    if not candidates:                             # everything is short: the least-bad option is better than nothing
        candidates = [n for n in configured if ready.get(n, (False, ""))[0]] or ["local"]
        skipped = {n: w for n, w in skipped.items() if n not in candidates}
    chance = {n: ability(n, size, visual, rows) for n in candidates}
    enough = float(config.get("engineers.local_first_confidence", 0.5))
    by_strength = sorted(candidates, key=lambda n: (-chance[n], configured.index(n)))
    if level == "high":
        order = by_strength
        lead = "high priority, so the strongest engineer goes first"
    else:
        cheap = [n for n in candidates if n == "local" and (chance[n] >= enough or level == "low")]
        cloud = [n for n in by_strength if n != "local"]
        # Among cloud plans of similar strength, spend the one with more room left.
        cloud.sort(key=lambda n: (-round(chance[n], 1), max(usage_snapshot(n).values(), default=0), configured.index(n)))
        order = cheap + cloud + [n for n in candidates if n == "local" and n not in cheap]
        lead = ("the local model is likely enough to manage it and costs no usage" if cheap and level != "low" else
                "low priority, so the cloud plans are spared" if cheap else
                "the local model rarely finishes a job like this")
    route = Route(order, size, visual, level, reasons=[lead, "; ".join(why)], skipped=skipped, kind=kind)
    route.reasons.append(", ".join(f"{n} {chance[n]:.0%} likely" for n in order))
    if (order[0] == "local" and size != "small" and config.get("engineers.cloud_plans_for_local", True)):
        helper = next((n for n in by_strength if n != "local" and headroom(n, "small", reserve, rows)[0]), "")
        route.planner = helper
    return route
