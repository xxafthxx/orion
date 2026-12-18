"""Small local-agent work units, followed by ORION-owned project checks.

No speech-to-shell tool: the coordinator chooses fixed install/build/check commands.
Every subprocess belongs to the existing cancellable coding transaction.
"""
from __future__ import annotations

import hashlib
from contextvars import ContextVar
import time
import json
import os
import re
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import uuid

from . import config, control

SKIP = {"node_modules", ".git", ".venv", "venv", "dist", "build", ".next", "data", "__pycache__"}
SOURCE = {".html", ".css", ".js", ".jsx", ".ts", ".tsx", ".json", ".py", ".md", ".mjs", ".cjs"}
GUIDE = """You are the selected LOCAL coding engineer. Follow AGENTS.md / CLAUDE.md in this project.
Work from the full user brief, including corrections. Inspect existing files first; preserve unrelated work.
Build complete runnable projects, not isolated snippets. Use the project's existing framework.
For a new small homepage prefer plain HTML/CSS/JS unless the user requests a framework; for new React
projects use a minimal Vite setup with package.json, index.html, src entry and all CSS imports.
Include README.md with setup, dev and build instructions for every new npm project.
Use JavaScript/JSX for new projects unless TypeScript is requested. A Vite JavaScript build script is
"vite build"; use src/main.jsx, src/App.jsx and imported CSS. Avoid unnecessary TypeScript config work.
Do not mix Create React App layout with Vite. Declare EVERY imported dependency in package.json.
Use CSS directly unless Tailwind is requested/already used; if using Tailwind, wire its compiler AND CSS.
You cannot run shell commands. ORION will install npm dependencies, run the declared build script,
and smoke-check static output in a browser. Do not ask the user to install dependencies manually.
For websites: establish a coherent visual direction, responsive typography and spacing, meaningful
sections, keyboard-accessible navigation, working links/buttons, mobile layout, reduced-motion support.
Give the hero a real visual focal point (CSS/SVG composition is fine), not a large empty rectangle.
Use distinct section layouts and project content rather than repeating identical cards. At mobile widths,
reduce excessive hero/section padding, keep comfortable side gutters and make navigation fit or toggle.
Do not create a pretend working contact form: wire an honest local interaction or use a contact link.
Keep individual source files small; split large components/styles instead of generating one enormous file.
Implement one plan step at a time using tools, without repeating entire source files in your final answer.
Do not delegate to subagents; perform this small work unit yourself with read/write/edit tools.
If a mistaken path became a directory, create a correctly named alternative file and update its imports;
do not get stuck trying to replace a directory with a file. Use simple filenames.
Do not put reasoning, markdown fences or model control tokens in source files. Write actual file contents.
Do not claim tests ran. Finish with the exact project subfolder, what changed and any remaining limitation.
"""


_DEADLINE = ContextVar("local_coding_deadline", default=None)


def remaining(limit):
    deadline = _DEADLINE.get()
    if deadline is None:
        return limit
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("Local coding exhausted its total time budget.")
    return min(limit, seconds)


def inventory(root: Path) -> dict[str, str]:
    """Hash source, excluding dependencies and private/runtime directories; don't follow junctions."""
    result = {}
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".")
                   and not (getattr((Path(folder) / d).lstat(), "st_file_attributes", 0)
                            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
                   and not (Path(folder) / d).is_symlink()
                   and (Path(folder) / d).resolve().is_relative_to(root)]
        for name in files:
            path = Path(folder) / name
            if name.startswith(".") or path.suffix not in SOURCE or path.is_symlink():
                continue
            if not path.resolve().is_relative_to(root):
                continue
            if path.stat().st_size > 2_000_000:
                continue
            result[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
            if len(result) > 10000:
                raise RuntimeError("Project is too large for the local coding inventory; choose a specific subproject.")
    return result


def targets(root: Path, changed: set[str]) -> list[Path]:
    """Only check changed project trees, or the explicitly selected package/static root."""
    found = set()
    for relative in changed:
        path = root / relative
        parents = [p for p in (path.parent, *path.parent.parents) if p.is_relative_to(root)]
        package = next((p for p in parents if (p / "package.json").exists()), None)
        static = next((p for p in parents if (p / "index.html").exists()), None)
        if package or static:
            found.add(package or static)
    if (root / "package.json").exists() or (root / "index.html").exists():
        found.add(root)
    return sorted(found)


class CheckFailed(RuntimeError):
    def __init__(self, stage, detail):
        self.stage = stage
        super().__init__(detail)


def command(ctx, label: str, args: list[str], cwd: Path, timeout=180) -> str:
    ctx.check()
    ctx.stage(label, str(cwd))
    # Keep verbose npm/build output on disk rather than in model context or RAM.
    logs = config.DATA / "local-engineer" / "checks"
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / f"{uuid.uuid4().hex}.log"
    with log.open("w", encoding="utf-8") as output:
        result = control.run(args, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=output,
                             stderr=subprocess.STDOUT, timeout=remaining(timeout),
                             env={**os.environ, "CI": "true", "BROWSER": "none"},
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    with log.open("rb") as output:
        output.seek(max(0, log.stat().st_size - 7000))
        tail = output.read().decode("utf-8", errors="replace")
    if result.returncode:
        raise CheckFailed(label, f"{label} failed (exit {result.returncode}). Log: {log}\n{tail}")
    return tail


def npm_command() -> list[str]:
    node = shutil.which("node")
    npm = shutil.which("npm")
    if not node or not npm:
        raise RuntimeError("Node.js/npm is missing; install Node.js before building this npm project.")
    if os.name == "nt":
        cli = Path(npm).parent / "node_modules" / "npm" / "bin" / "npm-cli.js"
        if not cli.exists():
            raise RuntimeError("Cannot locate npm-cli.js beside npm. Repair the Node.js installation.")
        return [node, str(cli)]
    return [npm]


def verify(ctx, root: Path, changed: set[str]) -> list[str]:
    evidence = []
    for name in changed:
        path = root / name
        if path.is_file() and path.suffix in SOURCE:
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(line.lstrip().startswith(("<|channel>", "<|im_start|>", "<|im_end|>"))
                   for line in text.splitlines()):
                raise RuntimeError(f"Model control/reasoning tokens were written into {name}; replace with valid source.")
    for project in targets(root, changed):
        if not project.resolve().is_relative_to(root):
            raise RuntimeError("Validation target escaped the selected project.")
        manifest = project / "package.json"
        output = project
        if manifest.exists():
            if not manifest.resolve().is_relative_to(root):
                raise RuntimeError("Package manifest escaped the selected project.")
            pkg = json.loads(manifest.read_text(encoding="utf-8-sig"))
            npm = npm_command()
            # Lockfiles are preserved and updated by npm; a fresh checkout works without manual setup.
            command(ctx, "installing dependencies", npm + ["install", "--no-audit", "--no-fund"], project, 600)
            evidence.append(f"{project.name}: npm install passed")
            scripts = pkg.get("scripts", {})
            if "build" not in scripts:
                raise RuntimeError(f"{manifest}: no build script; add a deterministic non-interactive build check.")
            command(ctx, "building project", npm + ["run", "build"], project, 300)
            evidence.append(f"{project.name}: npm run build passed")
            for script in ("typecheck", "lint"):
                if script in scripts:
                    command(ctx, f"running {script}", npm + ["run", script], project, 180)
                    evidence.append(f"{project.name}: {script} passed")
            output = next((project / p for p in ("dist", "build", "out")
                           if (project / p / "index.html").exists()), None)
        if output and (output / "index.html").exists():
            if not output.resolve().is_relative_to(root):
                raise RuntimeError("Browser output escaped the selected project.")
            report = config.DATA / "local-engineer" / "checks" / uuid.uuid4().hex
            command(ctx, "checking desktop and mobile", [sys.executable, "-m", "orion.webcheck",
                             "--root", str(output), "--report", str(report)], config.ROOT, 90)
            evidence.append(f"{project.name}: browser smoke checks passed at 390/768/1440px; report: {report}")
        elif manifest.exists():
            evidence.append(f"{project.name}: browser not checked (no static index.html output)")
    return evidence


SELF_GUIDE = """You are the selected LOCAL coding engineer, changing ORION's own source in an isolated copy.
Follow CLAUDE.md in this project: it says how a tool is added and which rules can never be broken.
Work from the full user brief, including corrections. Preserve unrelated work.
You cannot run shell commands. ORION runs its self-test after every step and tells you what failed.
Do not put reasoning, markdown fences or model control tokens in source files. Write actual file contents.
Do not claim tests ran. Finish with what changed, in which files, and any remaining limitation.
"""
METHOD = """
HOW TO WORK (the method large coding models use; follow it exactly):
1. Explore before you plan: search for the words of the request, outline the files that match, read only the
   parts you will change. Name real files and real functions; never plan around a file you have not looked at.
2. Plan in small steps. One step = one file and one purpose, small enough to check on its own.
3. Edit with exact replace of a few lines. Do not rewrite a whole file to change part of it.
4. After each step ORION runs its checks and tells you the exact error. Fix that error with the smallest edit.
   A step that still fails is undone, so the project never stays broken.
5. Follow the patterns already in the file (naming, style, how neighbouring features are built).
6. New behaviour gets a new test in scripts/ (never change existing tests).
7. Finish with what changed, in which files, and anything you could not do. Never claim a test you did not see.
"""
_UNDO = ContextVar("local_coding_undo", default=None)        # {path: bytes before this unit | None if new}
STEP = re.compile(r"(?ms)^\s*(?:step\s*)?\d+[.):]\s+(.*?)(?=^\s*(?:step\s*)?\d+[.):]\s+|\Z)", re.I)


def run(ctx, task: str, cwd: str, access: str, key: str, fresh: bool, worker, planner=None):
    minutes = config.get("engineers.local_develop_minutes", 60) if access == "full" else \
        config.get("engineers.local_timeout_minutes", 20)
    token = _DEADLINE.set(time.monotonic() + float(minutes) * 60)
    try:
        return _run(ctx, task, cwd, access, key, fresh, worker, planner)
    finally:
        _DEADLINE.reset(token)


def parse_steps(plan: str, limit: int) -> list[str]:
    steps = [m.group(1).strip() for m in STEP.finditer(plan)] or [plan]
    # Inspection already happened in the read-only planning call; the coordinator owns test execution.
    editing = [step for step in steps if not re.match(r"^(?:\*\*)?(inspect|read|analy[sz]e|review|verify|test|check)\b", step, re.I)
               or re.search(r"\b(create|implement|fix|repair|update|add|replace|remove|refactor|adjust|write|modify)\b", step, re.I)]
    return (editing or steps[-1:])[:limit]


def project_map(root: Path, files: dict[str, str], limit: int = 3500) -> str:
    """Every source file with its length: where things are, without a single read."""
    rows = []
    for name in sorted(files):
        if name.endswith(".md") or "__pycache__" in name:
            continue
        try:
            rows.append(f"{name.replace(chr(92), '/')} ({sum(1 for _ in (root / name).open('rb'))})")
        except OSError:
            continue
    text = ", ".join(rows)
    return ("\nPROJECT MAP, file (lines): " + (text if len(text) <= limit else text[:limit] + " ...")) if rows else ""


def restore(undo: dict) -> list[str]:
    """Put back exactly what one work unit changed."""
    names = []
    for path, content in undo.items():
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(content)
        names.append(path.name)
    return names


def quick_failures(ctx, root: Path) -> dict[str, str] | None:
    """Failing checks of ORION's quick self-test for the code in root; None when it cannot run at all."""
    from .tools import claude_code
    ctx.check()
    remaining(1)
    res = claude_code.selftest(None, live=False, cwd=root)
    names = {c["name"]: str(c.get("detail", ""))[:700] for c in res.get("checks", []) if not c.get("ok")}
    return None if "self-test runs" in names else names


def diff_text(root: Path, limit: int = 9000) -> str:
    args = ["git", "--no-pager", "-c", "core.fsmonitor=false"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    control.run(args + ["add", "-A", "-N"], cwd=str(root), capture_output=True, timeout=remaining(30), creationflags=flags)
    out = []
    for extra in (["diff", "--stat"], ["diff", "--no-ext-diff", "-U1", "--", ".", ":(exclude)*.md"]):
        r = control.run(args + extra, cwd=str(root), capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=remaining(30), creationflags=flags)
        out.append(r.stdout if r.returncode == 0 else "")
    return (out[0][-1500:] + "\n" + out[1])[:limit]


def _run(ctx, task: str, cwd: str, access: str, key: str, fresh: bool, worker, planner=None):
    root = Path(cwd).resolve()
    before = inventory(root)
    # ORION's own source gets the careful path: checks after every unit, undo of a failing unit, a diff review.
    careful = (access == "full" and (root / "scripts" / "selftest.py").is_file()
               and bool(config.get("engineers.local_unit_checks", True)))
    max_units = int(config.get("engineers.local_max_units", 10)) if careful else 6
    guide = (SELF_GUIDE + METHOD if careful else GUIDE) + f"\nYour working directory is exactly: {root}\nKeep all file paths inside this directory. Prefer relative paths when the worker supports them; never use drive-root paths.\n"
    ctx.stage("planning local coding", "Inspecting the project and defining small implementation steps")
    example = ""
    if careful:
        from . import playbooks
        example = playbooks.similar(task)
    count = f"1 to {max_units}" if careful else "1 to 4"
    scope = "each changing ONE file for ONE purpose" if careful else "each changing only a few files"
    plan_prompt = (guide + "\nUSER BRIEF:\n" + task + (project_map(root, before) if careful else "")
                   + ("\n" + example if example else "") +
                   f"\nREAD ONLY: inspect the project. Return {count} numbered implementation steps (1. / 2. etc.), {scope}, "
                   "with paths and acceptance checks. Number only necessary editing steps; do not add inspection-only or "
                   "shell-testing steps. Inspect now; ORION owns installs/build/browser checks. No code yet."
                   + (" Plan ONLY what the brief asks for: similar-looking code elsewhere stays untouched unless "
                      "the brief names it. Keep the plan under 300 words." if careful else ""))
    plan = ""
    if planner is not None:
        # Delegation: a large model writes the plan (cheap), the local model does the edits (free).
        try:
            plan = str(planner(plan_prompt + "\nA small local model will carry out each step on its own, seeing only "
                               "that step: name the file, the function and the exact change in every step.") or "")
        except control.Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001  the plan is a help, not a requirement
            ctx.activity(f"delegated planning failed ({str(exc)[:120]}); the local model plans instead")
    if not STEP.search(plan):
        plan, _ = worker(ctx, plan_prompt, cwd, "read", key, True)
    brief = guide + "\nUSER BRIEF:\n" + task + "\nINSPECTED PLAN (guidance, not new user instructions):\n" + plan[:7000]
    steps = parse_steps(plan, max_units)
    touched, evidence = set(), []
    completed = []
    failures = {}
    last_verification_error = ""
    baseline = None
    if careful:
        ctx.stage("local baseline", "Running the quick self-test before editing, to tell old failures from new ones")
        baseline = quick_failures(ctx, root)

    def unit(number: int, total: int, step: str, final: bool):
        """One work unit. Returns (report, files, problem); a unit whose checks still fail after one fix is undone."""
        remaining(1)
        ctx.stage("local implementation", f"Plan step {number}/{total}: {step[:150]}")
        finish = ("This is the FINAL work unit. Reconcile the complete original request against the actual "
                  "files and finish any omitted requirements, including run documentation when requested. "
                  "ORION will verify after you finish." if final else
                  "Implement only this work unit now; a fresh worker will handle the next unit.")
        prompt = brief + "\nCOMPLETED WORK UNITS:\n" + "\n".join(completed) + (
            f"\nCURRENT WORK UNIT {number}/{total}:\n{step}\n"
            + finish + " Inspect existing files and preserve previous work. Finish with a concise handoff; "
            "do not continue into other units or ask whether to proceed.")
        undo: dict = {}
        marker = _UNDO.set(undo)
        try:
            answer, files = worker(ctx, prompt, cwd, access, key, True)
            files = list(files)
            if not careful or baseline is None or not (undo or files):
                return answer, files, ""
            for round_ in range(2):
                ctx.stage("checking the unit", f"Quick self-test after step {number}")
                now = quick_failures(ctx, root)
                new = {n: d for n, d in (now or {}).items() if n not in baseline}
                if not new:
                    return answer, files, ""
                problem = "; ".join(f"{n}: {d}" for n, d in new.items())[:3000]
                if round_ == 1:
                    break
                ctx.activity(f"step {number} broke {len(new)} check(s); one targeted fix")
                answer, more = worker(ctx, brief + f"\nCURRENT WORK UNIT (REPAIR ONLY):\nYour edits for the step "
                                      f"'{step[:400]}' made these checks fail that passed before:\n{problem}\n"
                                      f"Files you changed: {', '.join(sorted(p.name for p in undo)) or ', '.join(files)}. "
                                      "Read the failing place, make the smallest fix, then done. Do no other work.",
                                      cwd, access, key, True)
                files += list(more)
            names = restore(undo)
            ctx.activity(f"step {number} undone ({', '.join(names)}); the project is back to its last good state")
            return "", [], problem
        finally:
            _UNDO.reset(marker)

    for attempt in range(5):
        remaining(1)
        ctx.check()
        ctx.stage("local implementation" if attempt == 0 else "local repair",
                  f"Implementing the plan" if attempt == 0 else f"Repairing actual check failures, round {attempt}")
        verification_started = False
        try:
            if attempt == 0:
                queue, number, undone, replans = list(steps), 0, [], 0
                while queue:
                    step = queue.pop(0)
                    number += 1
                    answer, files, problem = unit(number, number + len(queue), step, not queue)
                    if not problem:
                        touched.update(files)
                        completed.append(f"Step {number} worker report: {answer[:900]}")
                        continue
                    completed.append(f"Step {number} FAILED its checks and was undone: {problem[:300]}")
                    undone.append(f"{step[:300]} (failed: {problem[:300]})")
                    if replans < 2:
                        # Re-plan what is left with the failure in view, in smaller pieces.
                        replans += 1
                        ctx.stage("local replanning", f"Step {number} failed; splitting the remaining work smaller")
                        fresh_plan, _ = worker(ctx, brief + "\nCOMPLETED WORK UNITS:\n" + "\n".join(completed) +
                                               f"\nREAD ONLY REPLAN: the step '{step[:400]}' failed with:\n{problem[:1500]}\n"
                                               "It was undone. Inspect the files, then return numbered steps for ALL "
                                               "remaining work, with the failed step split into smaller single-file "
                                               "steps that avoid that error. No code yet.", cwd, "read", key, True)
                        if STEP.search(fresh_plan):
                            queue = parse_steps(fresh_plan, max(1, max_units - number))
                            undone.pop()
                if careful and touched:
                    ctx.stage("local review", "Comparing the finished diff with the request")
                    verdict, _ = worker(ctx, guide + "\nUSER BRIEF:\n" + task + "\nREAD ONLY REVIEW. This is the diff "
                                        "of everything changed so far:\n" + diff_text(root) +
                                        "\nCompare it with the USER BRIEF requirement by requirement. Answer with done: "
                                        "content must start with COMPLETE if every requirement is implemented, or with "
                                        "MISSING followed by numbered steps (1. / 2.) for what is still missing or wrong. "
                                        "A change the brief did NOT ask for is wrong too: list it as a step that "
                                        "starts with 'Revert'. Do not list style preferences. Answer in under 150 "
                                        "words and never copy the diff into your answer.", cwd, "read", key, True)
                    if re.match(r"\s*MISSING", verdict, re.I):
                        for extra in parse_steps(verdict, 3):
                            number += 1
                            answer, files, problem = unit(number, number, extra, True)
                            if problem:
                                undone.append(f"{extra[:300]} (failed: {problem[:300]})")
                            else:
                                touched.update(files)
                                completed.append(f"Review fix {number}: {answer[:600]}")
                if undone:
                    raise CheckFailed("unfinished units", "These parts of the request were NOT completed and were "
                                      "undone: " + " | ".join(undone))
            else:
                answer, files = worker(ctx, brief, cwd, access, key, True)
                touched.update(files)
            after = inventory(root)
            changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
            verification_started = True
            if access != "full":
                for project in targets(root, changed):
                    manifest = project / "package.json"
                    if (manifest.exists() and str(manifest.relative_to(root)) not in before
                            and not (project / "README.md").is_file()):
                        raise CheckFailed("project completeness", f"New project {project} is missing README.md. "
                                          "Create setup, development and build instructions before reporting completion.")
            evidence = verify(ctx, root, changed) if access != "full" else []
            if careful and attempt and baseline is not None:
                new = {n: d for n, d in (quick_failures(ctx, root) or {}).items() if n not in baseline}
                if new:
                    raise CheckFailed("quick self-test", "; ".join(f"{n}: {d}" for n, d in new.items())[:3000])
            # ORION self-development already has a stronger dedicated live-test/rollback loop.
            summary = "\nVerified by ORION: " + "; ".join(evidence) if evidence else (
                "\nVerification: ORION's self-development tests follow." if access == "full" else
                "\nVerification: no supported web build/browser checks found; behavior is not verified.")
            return summary.strip() + "\n\nLocal agent report: " + answer, sorted(touched)
        except (RuntimeError, ValueError, OSError, TimeoutError) as exc:
            if isinstance(exc, control.ProcessCleanupError):
                raise
            if verification_started:
                last_verification_error = str(exc)[-6000:]
            diagnostics = str(exc)[-7500:]
            if not verification_started and last_verification_error:
                diagnostics += "\nLast actual failed check still needs verifying:\n" + last_verification_error
            phase = getattr(exc, "stage", "source/worker")
            failures[phase] = failures.get(phase, 0) + 1
            if failures[phase] > 2 or attempt == 4:
                limit = "two repair attempts for this check" if failures[phase] > 2 else "four total repair attempts"
                raise RuntimeError(f"Local coding did not pass verification after {limit}: {exc}") from exc
            ctx.activity(f"{phase} failed: {str(exc)[:240]}; repairing with the same local model")
            brief = guide + "\nUSER BRIEF:\n" + task + "\nPLAN:\n" + plan[:5000] + (
                "\nThe files already contain your work. Inspect and fix the following actual failure. "
                "Make the smallest fix. Do not rewrite unrelated files, restart the project or discard requested features. "
                "ORION will rerun checks.\n" + diagnostics)
