"""Goals: what the owner wants done that takes more than one tool ("make the YouTube channel and do everything").

He asked on 29 Nov 2026 for ORION to reason about how to make something, check whether it can, and when it cannot,
not stop there: consult Codex or Claude and have the missing tool built. This is that loop:

1. plan     an engineer (Codex or Claude, the router's choice; the local model if neither is available) turns the
            goal into steps, each one of: a tool ORION has (with its arguments), a document an engineer writes into
            the goal's folder, an ability ORION lacks (built by develop_orion), or something only the owner can do.
2. check    every tool step is checked against the real tool list and its argument schema before anything runs; an
            unknown tool becomes a build step, a step that crosses the owner's boundaries becomes his.
3. do       steps run one at a time; a later step may use an earlier result ({result:N}). A failure is re-planned
            (twice at most), not reported and abandoned.
4. build    a missing ability is built by develop_orion, which restarts ORION; the goal is saved on disk and
            continues by itself after the restart, with the new tool in the plan.
5. notes    the goal keeps a live note in the Obsidian vault (ORION/Goals) and a folder of everything it made.

Never on a plan, whatever an engineer writes: spending money, signing in or creating accounts, publishing or posting,
sending messages, liking/following/commenting, approvals of any kind. Those steps are the owner's and are listed for him.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import config, control, execution, store
from .hub import hub

log = logging.getLogger(__name__)

ROOT = config.DATA / "goals"
MAX_STEPS = 14
MAX_REPLANS = 2
_lock = threading.RLock()

# Tools a plan may never run by itself: they belong to the owner, to the conversation, or to this engine.
NOT_IN_PLANS = {
    "marketing_approve_posts": "approving or posting is the owner's",
    "marketing_remove_posts": "deleting posts is confirmed by the owner",
    "publish_preview": "it publishes to his website",
    "build_website": "it spends his Claude plan on a client build he names",
    "forget": "forgetting is his decision", "undo_last_change": "his decision",
    "restart_orion": "ORION restarts itself after a build", "cancel_task": "conversation control",
    "control_coding_task": "conversation control", "develop_orion": "builds are their own step",
    "pursue_goal": "no goal inside a goal", "set_engineer_model": "his setting",
    "ask_claude_code": "for his other projects, when he asks",
}
OWNER_WORDS = re.compile(
    r"\b(?:sign(?:ing)? ?in|log(?:ging)? ?in|password|create (?:a |an )?(?:new )?(?:google |youtube )?account|"
    r"verify (?:your|the|his) (?:phone|identity)|pay|payment|purchase|buy|subscribe to a paid|credit card|"
    r"publish(?:ing)? (?:it |the video |publicly)|make (?:it|the video) public|go live|post (?:it|publicly)|"
    r"send (?:an? )?(?:email|message|dm)|like (?:posts?|videos?|comments?)|"
    r"follow (?:accounts?|channels?|people)|comment on|approve)\b", re.I)

PLAN_SHAPE = {
    "type": "object", "required": ["title", "steps"],
    "properties": {
        "title": {"type": "string"},
        "steps": {"type": "array", "items": {"type": "object", "required": ["title", "how"], "properties": {
            "title": {"type": "string"},
            "how": {"type": "string", "enum": ["tool", "write", "build", "owner"]},
            "tool": {"type": "string"}, "args": {"type": "object"},
            "file": {"type": "string"}, "brief": {"type": "string"},
            "ability": {"type": "string"}, "why": {"type": "string"}}}}}}

PLANNER = """You plan work for ORION, a voice assistant that runs on its owner's Windows PC and acts through tools.
The owner gave ORION a goal. Make the plan ORION will carry out by itself, now, without asking him anything.

THE GOAL (his words, with the recent conversation):
{goal}

{progress}
WHAT ORION KNOWS ABOUT HIM AND HIS WORK:
{memories}

ORION's source and its earlier work are in the current folder (for example youtube-channel/, HANDOFF.md, data/goals/).
Read what is relevant before you plan. Never open .env. Change nothing.

ORION'S TOOLS (name, what it does, arguments as JSON schema):
{tools}

Each step is one of:
- "tool": a call to one of the tools above. "tool" is its exact name, "args" its arguments exactly as its schema says.
  An argument may use {{result:N}} for the result of step N (a file path for a "write" step).
- "write": a document an expert writes and ORION saves in the goal folder: "file" (name.md, or name.json for data a
  later tool reads, such as a video script) and "brief" (everything the writer needs: purpose, audience, length,
  format, the facts it must use). Use this for scripts, plans, channel texts, descriptions, research write-ups.
  For a video, call make_video with the subject and the length: it writes, edits and presents the full episode itself
  (ORION on camera); do not write a video script in a "write" step first.
- "build": an ability ORION does not have and needs for this goal (no tool above can do it). "ability" describes the
  new tool precisely: what it takes, what it does on this PC, what it returns, how to test it safely. It is built and
  tested by a coding agent, ORION restarts, and the plan continues. Use it only when no tool above can do the step.
- "owner": something only the owner can do: spending money, signing in, creating or changing an account, publishing
  or posting anything publicly, sending messages, approving, or a fact only he knows. Say exactly what he must do and
  where; ORION prepares everything around it.

Rules: at most {max_steps} steps, in the order they run. Prefer existing tools. Do the real work (make the thing),
not research about the work, unless the goal is research. Never plan sending messages, liking, following,
commenting, trading or moving money. Reply with JSON only:
{{"title": "short name of the goal", "steps": [{{"title": "...", "how": "tool|write|build|owner", "tool": "...",
"args": {{}}, "file": "...", "brief": "...", "ability": "...", "why": "one line"}}]}}"""


# ---------------------------------------------------------------- storage

def _path(gid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{8}", gid or ""):
        raise ValueError("Unknown goal.")
    return ROOT / f"{gid}.json"


def load(gid: str) -> dict:
    return json.loads(_path(gid).read_text(encoding="utf-8"))


def save(goal: dict) -> None:
    with _lock:
        ROOT.mkdir(parents=True, exist_ok=True)
        goal["updated"] = datetime.now().isoformat(timespec="seconds")
        tmp = _path(goal["id"]).with_suffix(".tmp")
        tmp.write_text(json.dumps(goal, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, _path(goal["id"]))
    try:
        write_note(goal)
    except Exception:  # noqa: BLE001  (the note is a mirror; the goal file is the record)
        log.warning("goal note not written", exc_info=True)


def all_goals() -> list[dict]:
    if not ROOT.is_dir():
        return []
    out = []
    for p in sorted(ROOT.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def find(text: str = "") -> dict | None:
    """The goal he means: by ID, by words of its title, or the most recent one."""
    goals = all_goals()
    key = (text or "").strip().lower()
    if not goals:
        return None
    if re.fullmatch(r"[0-9a-f]{8}", key):
        return next((g for g in goals if g["id"] == key), None)
    if key:
        words = set(re.findall(r"\w{4,}", key))
        scored = [(len(words & set(re.findall(r"\w{4,}", (g["title"] + " " + g["asked"][:400]).lower()))), g)
                  for g in goals]
        best = max(scored, key=lambda x: x[0])
        if best[0]:
            return best[1]
    return goals[0]


def folder(goal: dict) -> Path:
    from .tools import workspace
    f = workspace.root() / "goals" / goal["slug"]
    f.mkdir(parents=True, exist_ok=True)
    return f


def log_line(goal: dict, text: str) -> None:
    goal.setdefault("log", []).append([datetime.now().strftime("%d %b %H:%M"), text[:400]])
    del goal["log"][:-60]


# ---------------------------------------------------------------- the note in the second brain

def write_note(goal: dict) -> Path | None:
    """The goal as a note in the Obsidian vault. Only a note carrying this goal's own ID is ever rewritten."""
    from . import obsidian
    if not config.get("obsidian.enabled", True):
        return None
    vault = obsidian.vault_path()
    if not vault.is_dir() and not config.TEST:
        return None
    target = vault / "ORION" / "Goals" / f"{goal['slug']}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    marker = f"orion_goal_id: {goal['id']}"
    if target.exists() and marker not in target.read_text(encoding="utf-8", errors="replace")[:400]:
        target = target.with_name(f"{goal['slug']}-{goal['id']}.md")
    marks = {"done": "x", "failed": "!", "owner": "?", "skipped": "-", "running": ">", "building": ">"}
    lines = ["---", marker, f"status: {goal['status']}", f"started: {goal['created']}",
             f"updated: {goal.get('updated', '')}", "tags: [orion/goal]", "---", "",
             f"# {goal['title']}", "", f"**Status:** {status_words(goal)}", "",
             f"**What he asked:** {goal['asked'][:600]}", "", f"**Folder:** `{goal.get('folder', '')}`", "",
             "## Steps", ""]
    for s in goal["steps"]:
        lines.append(f"- [{marks.get(s['status'], ' ')}] **{s['title']}** ({s['how']}"
                     f"{': ' + s['tool'] if s.get('tool') else ''})")
        if s.get("result"):
            lines.append(f"  - {str(s['result'])[:300]}")
    owner = [s for s in goal["steps"] if s["status"] == "owner"]
    if owner:
        lines += ["", "## Waiting on you", ""] + [f"- {s['title']}: {s.get('why') or s.get('brief') or ''}"
                                                   for s in owner]
    lines += ["", "## Log", ""] + [f"- {t} {x}" for t, x in goal.get("log", [])[-25:]]
    fd, tmp = tempfile.mkstemp(prefix=".orion-", suffix=".tmp", dir=target.parent)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, target)
    goal["note"] = str(target)
    return target


def status_words(goal: dict) -> str:
    steps = goal["steps"]
    done = sum(1 for s in steps if s["status"] == "done")
    owner = sum(1 for s in steps if s["status"] == "owner")
    failed = sum(1 for s in steps if s["status"] == "failed")
    now = next((s["title"] for s in steps if s["status"] in ("running", "building")), "")
    text = f"{goal['status']}; {done} of {len(steps)} steps done"
    if now:
        text += f"; now: {now}"
    if owner:
        text += f"; {owner} waiting on you"
    if failed:
        text += f"; {failed} failed"
    return text


# ---------------------------------------------------------------- planning

def tool_catalogue(short: bool = False) -> str:
    from .tools import visible
    lines = []
    for t in visible():
        if t.name in NOT_IN_PLANS or (t.absorbs and set(t.absorbs) <= set(NOT_IN_PLANS)):
            continue
        desc = t.description[:170] if short else t.description
        args = {k: {kk: vv for kk, vv in v.items() if kk in ("type", "enum", "description")} for k, v in t.params.items()}
        lines.append(f"- {t.name}: {desc} ARGS {json.dumps(args, ensure_ascii=False)} REQUIRED {t.required}")
    return "\n".join(lines)


def _json_in(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON in the plan")
    return json.loads(text[start:end + 1])


def ask_planner(ctx, goal: dict, progress: str = "") -> dict:
    """A plan from a cloud engineer (the router's choice), or from the local model when none is available."""
    from . import memory
    memories = memory.relevant_block(goal["asked"][:2000]) or "(nothing recalled)"
    prompt = PLANNER.format(goal=goal["asked"][-9000:], progress=progress, memories=memories[-4000:],
                            tools=tool_catalogue(), max_steps=MAX_STEPS)
    try:
        from . import engineers
        text, _, who = engineers.run(ctx, prompt, str(config.ROOT), "read", "consult",
                                     goal.get("engineer") or "auto", f"goal:{goal['id']}", True)
        plan = _json_in(text)
        plan["planner"] = who
        return plan
    except control.Cancelled:
        raise
    except Exception as e:  # noqa: BLE001  (no engineer, or an answer that is not a plan: the local model plans)
        log.info("cloud planner unavailable (%s); planning with the local model", e)
        ctx.progress(f"Cloud planner unavailable ({str(e)[:80]}); planning locally")
        from . import llm
        short = PLANNER.format(goal=goal["asked"][-5000:], progress=progress, memories=memories[-1500:],
                               tools=tool_catalogue(short=True), max_steps=MAX_STEPS)
        short = short.replace("Read what is relevant before you plan. Never open .env. Change nothing.", "")
        r = llm.chat(model=llm.model(), think=False, format=PLAN_SHAPE, options=llm.options(temperature=0.2),
                     keep_alive=config.get("llm.keep_alive", "30m"),
                     messages=[{"role": "user", "content": short}])
        plan = _json_in(r.message.content or "{}")
        plan["planner"] = "the local model"
        return plan


def check_steps(raw: list) -> list[dict]:
    """The plan against what ORION really has. Nothing here is taken on trust from the planner."""
    from .tools import TOOLS, resolve
    steps = []
    for item in (raw or [])[:MAX_STEPS]:
        if not isinstance(item, dict) or not str(item.get("title", "")).strip():
            continue
        how = item.get("how") if item.get("how") in ("tool", "write", "build", "owner") else "owner"
        s = {"title": str(item["title"])[:160], "how": how, "tool": str(item.get("tool") or ""),
             "args": item.get("args") if isinstance(item.get("args"), dict) else {},
             "file": re.sub(r"[^\w.-]+", "-", str(item.get("file") or ""))[:80],
             "brief": str(item.get("brief") or "")[:6000], "ability": str(item.get("ability") or "")[:4000],
             "why": str(item.get("why") or "")[:300], "status": "todo", "result": ""}
        if how == "tool":
            try:
                # A combined tool is checked as the tool it stands for, so NOT_IN_PLANS cannot be stepped around.
                s["tool"], s["args"] = resolve(s["tool"], s["args"])
            except ValueError as e:
                s["why"] = (s["why"] + f" ({e})").strip()
            t = TOOLS.get(s["tool"])
            if s["tool"] in NOT_IN_PLANS:
                s.update(how="owner", why=f"{s['tool']}: {NOT_IN_PLANS[s['tool']]}")
            elif t is None:
                # The planner named a tool ORION does not have: that is an ability to build, not a call to try.
                s.update(how="build", ability=s["ability"] or f"A tool named {s['tool']} that can: {s['title']}. "
                         f"Arguments the plan wanted: {json.dumps(s['args'])}. {s['why']}")
            else:
                unknown = set(s["args"]) - set(t.params)
                s["args"] = {k: v for k, v in s["args"].items() if k in t.params}
                if unknown:
                    s["why"] = (s["why"] + f" (dropped arguments {sorted(unknown)})").strip()
                try:
                    execution.validate_arguments(t, s["args"])
                except ValueError as e:
                    # checked again when it runs, once any {result:N} is filled in; a missing required argument
                    # with no placeholder to fill it means the step cannot run as planned: it is built instead
                    if not any("{result:" in str(v) for v in s["args"].values()) and \
                            set(t.required) - set(s["args"]):
                        s.update(how="build", ability=f"{s['title']}: the plan called {s['tool']} without what it "
                                 f"needs ({e}). {s['why']}")
        # Writing a document is never the owner's; a tool or a build that signs in, pays, publishes or sends is.
        if how in ("tool", "build") and OWNER_WORDS.search(s["title"] + " " + s["ability"][:300]):
            s.update(how="owner", why=s["why"] or "this step is the owner's (an account, money, publishing or sending)")
        if how == "write" and not s["file"]:
            s["file"] = re.sub(r"[^\w]+", "-", s["title"].lower()).strip("-")[:50] + ".md"
        if how == "build" and not s["ability"]:
            s["ability"] = s["title"] + ". " + s["why"]
        steps.append(s)
    if not steps:
        raise RuntimeError("The plan had no steps I could use.")
    return steps


# ---------------------------------------------------------------- doing

def substitute(value, goal: dict):
    """{result:N} in an argument becomes what step N produced."""
    if isinstance(value, str):
        def one(m):
            n = int(m.group(1)) - 1
            if 0 <= n < len(goal["steps"]):
                return str(goal["steps"][n].get("output") or goal["steps"][n].get("result") or "")
            return ""
        value = re.sub(r"\{result:(\d+)\}", one, value)
        # A bare file name the plan wrote earlier ("episode1.json") means the file in this goal's folder.
        if re.fullmatch(r"[\w.-]+\.(?:md|txt|json|png|mp4|wav)", value) and goal.get("folder"):
            made = Path(goal["folder"]) / value
            if made.is_file():
                return str(made)
        return value
    if isinstance(value, dict):
        return {k: substitute(v, goal) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, goal) for v in value]
    return value


def run_tool(parent, name: str, args: dict) -> tuple[bool, str]:
    """Run one of ORION's tools now, as its own satellite on the HUD, and wait for it (background tools included)."""
    from . import reliability
    from .tools import TOOLS, Ctx, task_begin, task_end, resolve
    name, args = resolve(name, args)
    if name in NOT_IN_PLANS:
        raise RuntimeError(f"{name} is not run by a goal: {NOT_IN_PLANS[name]}")
    t = TOOLS[name]
    execution.validate_arguments(t, args)
    node = uuid.uuid4().hex[:8]
    detail = ", ".join(str(v) for v in args.values())[:80]
    hub.emit("node_start", id=node, name=name, label=t.label, detail=detail, background=t.background)
    hub.feed_line(f"{t.label}" + (f": {detail}" if detail else ""), "task")
    task = task_begin(node, t, detail)
    task.token = parent.token                     # stopping the goal stops what it is running
    began = time.monotonic()
    ok, text, cancelled = False, "", False
    try:
        with control.use(parent.token):
            out = t.fn(Ctx(node), **args)
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
        ok = True
    except control.Cancelled as e:
        cancelled, text = True, str(e)
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("goal step %s failed", name)
        text = f"{name} failed: {e}"
    finally:
        task_end(node, ok, text[:6000], cancelled)
        hub.emit("node_end", id=node, ok=ok, cancelled=cancelled, summary=text[:140])
        reliability.record("tool", name=name, status="cancelled" if cancelled else "ok" if ok else "failed",
                           elapsed=time.monotonic() - began, goal=True)
    return ok, text[:6000]


def output_of(text: str) -> str:
    """What a later step can use from a tool's result: a file it made, if it names one; otherwise the text."""
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            for key in ("video", "path", "file", "folder", "url", "id"):
                if data.get(key):
                    return str(data[key])
    except ValueError:
        pass
    return text[:3000]


def write_document(ctx, goal: dict, step: dict) -> str:
    from . import engineers
    brief = (f"You are writing one document for this goal: {goal['title']}.\nWhat the owner asked: "
             f"{goal['asked'][-2500:]}\n\nThe document: {step['title']}\n{step['brief']}\n\n"
             "Write the finished document itself, ready to use, not a description of it. "
             + ("Return valid JSON only." if step["file"].endswith(".json") else "Use Markdown.")
             + " Do not create or change any files.")
    earlier = [s for s in goal["steps"] if s["status"] == "done" and s.get("output") and s["how"] == "write"]
    for s in earlier[-3:]:
        p = Path(s["output"])
        if p.is_file():
            brief += f"\n\nEarlier document '{s['title']}':\n" + p.read_text(encoding="utf-8")[:6000]
    scratch = config.DATA / "consult"
    scratch.mkdir(parents=True, exist_ok=True)
    text, _, who = engineers.run(ctx, brief, str(scratch), "read", "consult", goal.get("engineer") or "auto",
                                 f"goal:{goal['id']}:w", True)
    if step["file"].endswith(".json"):
        text = json.dumps(_json_in(text), indent=1, ensure_ascii=False)
    target = folder(goal) / step["file"]
    target.write_text(text, encoding="utf-8")
    store.kv_set("expert:last_report", text[:32000])
    return str(target)


def build(ctx, goal: dict, step: dict) -> str:
    """Have the missing ability built. develop_orion tests it and restarts ORION; the goal continues after that."""
    from .tools.claude_code import develop_orion
    if goal.get("builds", 0) >= int(config.get("goals.max_builds", 2)):
        raise RuntimeError("This goal already had its abilities built; more need his word.")
    goal["builds"] = goal.get("builds", 0) + 1
    step["status"] = "building"
    goal["status"] = "building"
    save(goal)
    request = (f"[goal {goal['id']}] ORION needs a new ability to reach a goal its owner set: {goal['title']}.\n"
               f"The ability (add it as a tool in orion/tools/, following CLAUDE.md):\n{step['ability']}\n\n"
               f"Why: {step['why']}\nThe owner's words: {goal['asked'][-1500:]}\n"
               "Keep the tool description short (two or three sentences and the phrases). Nothing it does may spend "
               "money, sign in, create accounts, publish, post or send. Test it safely.\n"
               # 29 Nov 2026: a build for this goal wrote a one-episode tool with the goal's ID, cereal prices and a
               # special case in goals.py, and changed the site audit's timings to get its tests through.
               "Build it as a GENERAL ability that serves any goal of this kind: no goal ID, title, episode, product "
               "or figure from this goal in the code. Change only the files the new ability needs; do not change "
               "goals.py, the site audit (orion/agency), the self-test or unrelated modules. If a test unrelated to "
               "the ability fails, leave that code alone and say which test failed.")
    return develop_orion(ctx, request, engineer=goal.get("engineer") or "auto")


def pursue(ctx, goal: dict) -> dict:
    """Carry the goal as far as it goes now. Returns the goal as it stands."""
    goal["status"] = "running"
    save(goal)
    replans = goal.setdefault("replans", 0)
    i = 0
    while i < len(goal["steps"]):
        ctx.check()
        step = goal["steps"][i]
        i += 1
        if step["status"] not in ("todo", "running"):
            continue
        number = f"{i} of {len(goal['steps'])}"
        ctx.stage("working", f"Step {number}: {step['title']}")
        step["status"] = "running"
        save(goal)
        try:
            if step["how"] == "owner":
                step["status"] = "owner"
                log_line(goal, f"Waiting on him: {step['title']}")
                continue
            if step["how"] == "write":
                step["output"] = write_document(ctx, goal, step)
                step["result"] = f"Written: {step['output']}"
            elif step["how"] == "build":
                result = build(ctx, goal, step)
                step["result"] = result[:600]
                if "Restart handoff begun" in result:
                    goal["status"] = "building"
                    step["status"] = "built"
                    log_line(goal, f"Built: {step['title']}. ORION restarts and continues the goal.")
                    save(goal)
                    return goal
                raise RuntimeError(result[:400])
            else:
                args = substitute(step["args"], goal)
                ok, text = run_tool(ctx, step["tool"], args)
                step["result"] = text[:1500]
                if not ok:
                    raise RuntimeError(text[:600])
                step["output"] = output_of(text)
            step["status"] = "done"
            log_line(goal, f"Done: {step['title']}")
        except control.Cancelled:
            step["status"] = "todo"
            goal["status"] = "stopped"
            log_line(goal, "Stopped by him.")
            save(goal)
            raise
        except Exception as e:  # noqa: BLE001
            goal["status"] = "running"
            step["status"] = "failed"
            step["result"] = str(e)[:800]
            log_line(goal, f"Failed: {step['title']}: {str(e)[:200]}")
            save(goal)
            if replans < MAX_REPLANS:
                # Do not stop at the first wall: plan the rest again knowing what failed and why.
                replans += 1
                goal["replans"] = replans
                ctx.stage("re-planning", f"Step {number} failed; finding another way")
                done = goal["steps"][:i]
                plan = ask_planner(ctx, goal, progress_text(goal, f"Step '{step['title']}' failed: {str(e)[:600]}"))
                goal["steps"] = done + check_steps(plan.get("steps", []))
                log_line(goal, f"Re-planned after a failure ({len(goal['steps']) - len(done)} steps left).")
        save(goal)
    owner = [s for s in goal["steps"] if s["status"] == "owner"]
    failed = [s for s in goal["steps"] if s["status"] == "failed"]
    goal["status"] = "waiting on you" if owner else "done" if not failed else "partly done"
    log_line(goal, f"Finished this run: {status_words(goal)}.")
    save(goal)
    return goal


def progress_text(goal: dict, extra: str = "") -> str:
    done = [s for s in goal["steps"] if s["status"] in ("done", "built", "owner", "failed")]
    if not done and not extra:
        return ""
    lines = ["WHAT IS ALREADY DONE (do not repeat it; plan only what is left):"]
    for s in done:
        lines.append(f"- [{s['status']}] {s['title']}: {str(s.get('output') or s.get('result') or '')[:300]}")
    if extra:
        lines.append(extra)
    return "\n".join(lines) + "\n"


def start(ctx, asked: str, engineer: str = "") -> dict:
    """A new goal from his words: planned, checked, saved, then pursued."""
    goal = {"id": uuid.uuid4().hex[:8], "asked": asked.strip()[-12000:], "title": "New goal", "slug": "",
            "created": datetime.now().isoformat(timespec="seconds"), "status": "planning", "steps": [],
            "engineer": engineer if engineer not in ("", "auto") else "", "builds": 0, "replans": 0, "log": []}
    ctx.plan("planning", "working", "re-planning")
    ctx.stage("planning", "Asking an engineer for a plan built from my real tools")
    plan = ask_planner(ctx, goal)
    goal["title"] = str(plan.get("title") or asked[:60]).strip()[:100]
    goal["slug"] = (re.sub(r"[^a-z0-9]+", "-", goal["title"].lower()).strip("-")[:50] or "goal") + "-" + goal["id"][:4]
    goal["steps"] = check_steps(plan.get("steps", []))
    goal["planner"] = plan.get("planner", "")
    goal["folder"] = str(folder(goal))
    log_line(goal, f"Planned by {goal['planner']}: {len(goal['steps'])} steps.")
    save(goal)
    try:
        from . import memory
        memory.add(f"Goal '{goal['title']}' (goal {goal['id']}) is being carried out by ORION; its files are in "
                   f"{goal['folder']} and its note in the vault under ORION/Goals.", kind="project", source="goal")
    except Exception:  # noqa: BLE001
        log.info("goal memory not saved", exc_info=True)
    return pursue(ctx, goal)


def after_restart() -> list[str]:
    """Goals that were waiting for an ability to be built: the IDs to continue now that ORION is back."""
    return [g["id"] for g in all_goals() if g.get("status") == "building"]


def resume(ctx, goal: dict) -> dict:
    """Continue a goal: after a build the rest is re-planned with the new tool in the list."""
    built = [s for s in goal["steps"] if s["status"] in ("built", "building")]
    for s in built:
        s["status"] = "done"
    if built:
        ctx.stage("re-planning", "The new ability is in; planning the rest with it")
        done = [s for s in goal["steps"] if s["status"] != "todo"]
        plan = ask_planner(ctx, goal, progress_text(goal, "The ability built in the last step is now one of the "
                                                         "tools above; use it."))
        goal["steps"] = done + check_steps(plan.get("steps", []))
        log_line(goal, "Back after the build; re-planned the rest.")
    for s in goal["steps"]:
        if s["status"] == "failed" and not built:
            s["status"] = "todo"                       # 'carry on' retries what failed
    return pursue(ctx, goal)


def summary(goal: dict) -> dict:
    return {"goal": goal["id"], "title": goal["title"], "status": status_words(goal), "folder": goal.get("folder"),
            "note": goal.get("note", ""),
            "steps": [f"{n}. [{s['status']}] {s['title']}" + (f": {str(s.get('result'))[:160]}" if s.get("result") else "")
                      for n, s in enumerate(goal["steps"], 1)],
            "waiting_on_owner": [f"{s['title']}: {s.get('why') or s.get('brief')[:200]}" for s in goal["steps"]
                                 if s["status"] == "owner"]}
