"""Compact Ollama coding worker: structured, confined file actions instead of a large CLI tool prompt."""
from __future__ import annotations

import json
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path
import tempfile
import time

from . import config, control, llm, localcoding

SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["list", "search", "outline", "read", "write", "append", "replace",
                                              "git_status", "git_diff", "done"]},
        "path": {"type": "string", "pattern": "^[A-Za-z0-9_. /-]*$", "maxLength": 240},
        "content": {"type": "string", "maxLength": 10000},
        "old": {"type": "string"},
        "replace_all": {"type": "boolean"},
        "line": {"type": "integer", "minimum": 1},
        "count": {"type": "integer", "minimum": 1, "maximum": 160},
        "summary": {"type": "string"},
    },
    "required": ["action", "path", "content", "old", "line", "summary"],
    "additionalProperties": False,
}
SYSTEM = """You are a local coding worker. Return exactly one JSON file action per response.
Use project-relative paths with forward slashes, e.g. src/App.jsx. Never put Markdown punctuation in paths.
Work the way a senior engineer does: FIND the exact place first, read only around it, make ONE small exact edit,
look at the result, then the next edit. Never guess what a file contains.
Finding code: search (content = a word or phrase; path = a folder or file, empty for the whole project; returns
file, line number and the line) and outline (path = one file; returns its functions/classes with line numbers).
Use them before read: they are far cheaper than paging through a file.
Every write or replace of a .py, .js or .json file is syntax-checked. An edit that would break the file is REFUSED
and the file stays as it was; the error tells you the line. Fix your content and send the edit again.
Actions: list (one directory), read (up to count=160 lines starting at line; use count=40 for smaller chunks), write (complete file in content),
git_status (read-only working tree status), git_diff (read-only diff, optionally for path),
append (add a short chunk to an existing file), replace (replace one occurrence of old with content; set replace_all=true only when all matches are intended),
done (full requested plan in content for planning; concise handoff in summary for coding).
Read results include has_more and next_line. If has_more is false, you have reached EOF: do not read past it.
Keep content under 6000 characters per action; use append for longer files or split into smaller components.
Use empty strings for unused fields; line defaults to 1. You must READ an existing file before replacing it.
Preserve unrelated work. Never write reasoning/control tokens or Markdown fences into source files.
Use file actions to do the current work unit. Do not only describe changes. Successful actions are already applied; do not repeat completed writes.
Work without shell or subagents.
ORION installs dependencies and tests afterwards. Do not claim unrun tests passed. Do not ask to proceed.
Inspect actual tool results, correct errors, and stop with done when this unit is complete.
"""
BLOCKED = {".git", ".venv", "venv", "node_modules", "data", ".aws", ".codex", ".ssh"}


class ReadState(set):
    def __init__(self):
        super().__init__()
        self.versions = {}
        self.ranges = {}
        self.complete = set()

    def observe(self, path, raw, start, end, total):
        digest = hashlib.sha256(raw).hexdigest()
        if self.versions.get(path) != digest:
            self.ranges[path] = set()
            self.complete.discard(path)
        self.versions[path] = digest
        self.ranges.setdefault(path, set()).update(range(start, end))
        if len(self.ranges[path]) >= total:
            self.complete.add(path)
        self.add(path)


def resolve(root: Path, name: str) -> Path:
    if not isinstance(name, str) or any(c in name for c in "\r\n\x00`<>|?*:"):
        raise ValueError("Use a plain relative path such as src/App.jsx, without Markdown or a drive letter.")
    path = Path(name or ".")
    if path.is_absolute() or any(p.casefold() in BLOCKED or p.casefold().startswith(".env") for p in path.parts):
        raise ValueError("That path is outside the allowed source files.")
    result = (root / path).resolve()
    if not result.is_relative_to(root):
        raise ValueError("Stay within the selected project.")
    if any(p.casefold() in BLOCKED or p.casefold().startswith(".env") for p in result.relative_to(root).parts):
        raise ValueError("That path resolves into private/runtime files.")
    return result


OUTLINE = re.compile(r"^\s*(?:(?:async\s+)?def\s+\w+|class\s+\w+|(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*\w*|"
                     r"(?:export\s+)?class\s+\w+|(?:export\s+)?(?:const|let|var)\s+\w+\s*=\s*(?:async\s*)?(?:\(|function|\w+\s*=>)|"
                     r"@tool\(|[A-Z_]{3,}\s*=|[.#][\w-]+[^{;]*\{|@media[^{]*\{|\w+\s*\([^)]*\)\s*\{)")


def syntax_error(path: Path, content: str) -> str:
    """'' when the text parses as its file type, otherwise the parser's message. Unknown types always pass."""
    suffix = path.suffix.lower()
    try:
        if suffix == ".py":
            compile(content, path.name, "exec")
        elif suffix == ".json":
            json.loads(content)
        elif suffix in (".js", ".mjs"):
            node = shutil.which("node")
            if not node:
                return ""
            with tempfile.TemporaryDirectory() as folder:
                probe = Path(folder) / (path.stem + ".mjs")     # .mjs: HUD scripts are ES modules
                probe.write_text(content, encoding="utf-8")
                r = subprocess.run([node, "--check", str(probe)], capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if r.returncode:
                    lines = [x for x in r.stderr.strip().splitlines() if x.strip()]
                    where = next((x for x in lines if probe.name in x), "")
                    number = where.rsplit(":", 1)[-1] if where else "?"
                    message = next((x for x in lines if "Error" in x), lines[-1] if lines else "syntax error")
                    return f"line {number}: {message.strip()}"
    except SyntaxError as exc:
        return f"line {exc.lineno}: {exc.msg}" + (f" near: {exc.text.strip()[:120]}" if exc.text else "")
    except ValueError as exc:
        return str(exc)[:200]
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return ""


def source_files(root: Path, start: Path):
    """Text source under start, skipping private/runtime folders, bounded so a search stays quick."""
    if start.is_file():
        yield start
        return
    count = 0
    for folder, dirs, files in os.walk(start):
        dirs[:] = sorted(d for d in dirs if d.casefold() not in BLOCKED and not d.startswith(".")
                         and d not in ("__pycache__", "dist", "build"))
        for name in sorted(files):
            path = Path(folder) / name
            if (name.casefold().startswith(".env") or path.suffix.lower() not in localcoding.SOURCE
                    or path.stat().st_size > 500_000):
                continue
            count += 1
            if count > 3000:
                return
            yield path


def action(root: Path, request: dict, access: str, read: set[Path], touched: set[str], read_chars: int = 16000):
    control.check()
    op = request.get("action")
    if op == "done":
        return "\n".join(str(request.get(k) or "") for k in ("content", "summary")).strip() or "Work unit ended."
    path = resolve(root, request.get("path", ""))
    if op in ("git_status", "git_diff"):
        args = ["git", "--no-pager", "-c", "core.fsmonitor=false"]
        args += (["status", "--short"] if op == "git_status" else
                 ["diff", "--no-ext-diff", "--", str(path.relative_to(root)),
                  ":(exclude)**/.env*", ":(exclude).env*"])
        result = control.run(args, cwd=str(root), timeout=localcoding.remaining(15), capture_output=True,
                             text=True, encoding="utf-8", errors="replace",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise ValueError((result.stderr or "Git inspection failed")[:500])
        return {"output": result.stdout[:16000], "truncated": len(result.stdout) > 16000}
    if op == "search":
        needle = str(request.get("content") or request.get("old") or "").strip()
        if len(needle) < 2:
            raise ValueError("search needs the word or phrase to find in content.")
        low, hits, files = needle.casefold(), [], set()
        for file in source_files(root, path):
            try:
                text = file.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            if low not in text.casefold():
                continue
            name = file.relative_to(root).as_posix()
            for number, line in enumerate(text.splitlines(), 1):
                if low in line.casefold():
                    files.add(name)
                    if len(hits) < 40:
                        hits.append(f"{name}:{number}: {line.strip()[:160]}")
        return {"matches": hits, "files": len(files), "truncated": len(hits) >= 40,
                "hint": "" if hits else "No match. Try a shorter or different word, or list the folder."}
    if op == "outline":
        if not path.is_file():
            raise ValueError("outline needs one file path.")
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        marks = [f"{n}: {line.strip()[:110]}" for n, line in enumerate(lines, 1)
                 if len(line) - len(line.lstrip()) <= 4 and OUTLINE.match(line)]
        step = max(1, len(marks) // 120 + (len(marks) % 120 > 0))
        return {"lines": len(lines), "outline": marks[::step][:120],
                "hint": "Read around the line you need with read line=<number> count=40."}
    if op == "list":
        return {"entries": [p.name + ("/" if p.is_dir() else "") for p in sorted(path.iterdir())
                            if p.name.casefold() not in BLOCKED and not p.name.casefold().startswith(".env")][:150]}
    if op == "read":
        if path.stat().st_size > 500_000:
            raise ValueError("File too large; choose a smaller source file.")
        raw = path.read_bytes()
        lines = raw.decode("utf-8-sig").splitlines()
        start = max(0, int(request.get("line", 1)) - 1)
        count = min(160, max(1, int(request.get("count", 160))))
        read.add(path)
        chunk, size = [], 0
        for line in lines[start:start + count]:
            if size + len(line) + 1 > read_chars:
                if not chunk:
                    raise ValueError("This single line is too large; read an unminified source file.")
                break
            chunk.append(line)
            size += len(line) + 1
        end = min(len(lines), start + len(chunk))
        more = end < len(lines)
        if isinstance(read, ReadState):
            read.observe(path, raw, start, end, len(lines))
        return {"next_line": end + 1 if more else None, "has_more": more,
                "lines": len(lines), "start": start + 1, "end": end, "content": "\n".join(chunk)}
    if op not in ("write", "append", "replace"):
        raise ValueError("Unknown action; use list/read/write/append/replace/done.")
    if access == "read":
        raise ValueError("This work unit is read-only. Return a plan using done.summary.")
    if path.exists() and path not in read:
        raise ValueError("Read the existing file before changing it.")
    if path.exists() and isinstance(read, ReadState):
        if read.versions.get(path) != hashlib.sha256(path.read_bytes()).hexdigest():
            raise ValueError("The file changed since your read. Read it again before modifying it.")
    content = request.get("content")
    if not isinstance(content, str):
        raise ValueError("content must be a string containing actual source.")
    if op == "write" and path.exists():
        previous = path.read_text(encoding="utf-8")
        if (len(previous) > 16000 or len(previous.splitlines()) > 160) and not (
                isinstance(read, ReadState) and path in read.complete):
            raise ValueError("Use exact replace/append, or read ALL pages of this file before a complete rewrite; "
                             "do not overwrite unseen content.")
    if op == "append":
        previous = path.read_text(encoding="utf-8")
        content = previous + content
    if op == "replace":
        old = request.get("old")
        previous = path.read_text(encoding="utf-8")
        all_matches = request.get("replace_all", False)
        if not isinstance(all_matches, bool):
            raise ValueError("replace_all must be a boolean.")
        if not isinstance(old, str) or not old or not previous.count(old):
            raise ValueError("old must match exactly one existing substring. Copy it verbatim from read; do not repeat "
                             "an unchanged failed match. Alternatively read ALL file pages then write, or append an additive fix.")
        if previous.count(old) != 1 and not all_matches:
            raise ValueError(f"old matches {previous.count(old)} locations. Use unique surrounding text, or explicitly "
                             "set replace_all=true if every match should change.")
        content = previous.replace(old, content) if all_matches else previous.replace(old, content, 1)
    if len(content) > 150_000 or content.lstrip().startswith("```") or any(
            line.lstrip().startswith(("<|channel>", "<|im_start|>", "<|im_end|>")) for line in content.splitlines()):
        raise ValueError("Write only source code, with no fences/control tokens; split oversized files.")
    broken = syntax_error(path, content) if op != "append" else ""
    # Only a file that parsed before can be "broken by this edit"; a new or already-broken file gets a warning.
    worked = path.exists() and not syntax_error(path, path.read_text(encoding="utf-8", errors="replace"))
    if broken and worked:
        # Refused, not written: a small model recovers from "your edit was rejected" far better than from a
        # file it has already broken and can no longer read sensibly.
        raise ValueError(f"REFUSED, file unchanged: the result would not parse ({broken}). "
                         "Correct the content (check brackets, quotes and indentation) and send the edit again.")
    undo = localcoding._UNDO.get()
    if undo is not None and path not in undo:
        undo[path] = path.read_bytes() if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    # A complete action is atomic; cancellation cannot leave half of a generated source file.
    control.check()
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".orion-write-", delete=False) as out:
            temp = Path(out.name)
            out.write(content)
        control.check()
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    relative = path.relative_to(root).as_posix()
    touched.add(relative)
    was_complete = isinstance(read, ReadState) and path in read.complete
    read.add(path)
    if isinstance(read, ReadState):
        read.versions[path] = hashlib.sha256(path.read_bytes()).hexdigest()
        read.ranges[path] = set()
        if op == "write" or was_complete:
            read.complete.add(path)
    result = {"written": relative, "characters": len(content)}
    partial = syntax_error(path, content) if op == "append" else broken
    if partial:
        result["warning"] = f"The file does not parse yet ({partial}). Fine if more chunks follow; otherwise fix it."
    elif path.suffix.lower() in (".py", ".js", ".mjs", ".json"):
        result["syntax"] = "ok"
    return result


def run(ctx, task: str, cwd: str, access: str, key: str, fresh: bool):
    # Read-only consultations have no outer coding transaction, but still need a total budget.
    budget = None
    if localcoding._DEADLINE.get() is None:
        budget = localcoding._DEADLINE.set(time.monotonic() + float(config.get("engineers.local_timeout_minutes", 20)) * 60)
    try:
        return _run(ctx, task, cwd, access, key, fresh)
    finally:
        if budget is not None:
            localcoding._DEADLINE.reset(budget)


def _run(ctx, task: str, cwd: str, access: str, key: str, fresh: bool):
    from .engineers import selected_model
    root = Path(cwd).resolve()
    instructions = []
    for name in ("AGENTS.md", "CLAUDE.md"):
        path = root / name
        if path.is_file():
            instructions.append(f"{name}:\n{path.read_text(encoding='utf-8')[:16000]}")
    listing = action(root, {"action": "list", "path": ""}, "read", set(), set())
    if access == "read" and "implementation steps" in task:
        task += "\nFor planning, put the FULL numbered plan in done.content, not merely a claim that a plan exists."
    context = int(config.get("engineers.local_num_ctx", 0) or config.get("llm.num_ctx", 16384))
    budget_chars = max(4000, (context - 2048) * 3)
    # ORION's brain attaches recent conversation and reports to a request; a brief that alone fills the window
    # leaves no room to read code. Keep its head (the instruction, the plan, the current unit) and its tail.
    room = max(6000, budget_chars // 3 - sum(len(x) for x in instructions))
    if len(task) > room:
        task = task[:room * 2 // 3] + "\n[... older context omitted to leave room for code ...]\n" + task[-room // 3:]
    limit = max(8, int(config.get("engineers.local_unit_actions", 40)))
    base = [{"role": "system", "content": SYSTEM + "\n" + "\n".join(instructions)},
            {"role": "user", "content": task + "\nUse relative paths in every file action. Working directory: " + str(root) + "\nInitial directory listing: " + json.dumps(listing)}]
    schema = SCHEMA if access != "read" else {**SCHEMA, "properties": {**SCHEMA["properties"],
              "action": {"type": "string", "enum": ["list", "search", "outline", "read", "git_status", "git_diff", "done"]}}}
    history, receipts, read, touched = [], [], ReadState(), set()
    repeats, last_request = 0, None
    reads: dict = {}                               # (path, first line, file version) -> times read in this unit
    for step in range(limit):
        ctx.check()
        localcoding.remaining(1)
        messages = base + [dict(message) for message in history]
        if history:
            messages[-1]["content"] += "\nPrevious action receipts: " + "; ".join(receipts[-16:])
            if step >= limit - 4:
                messages[-1]["content"] += (f"\nOnly {limit - step} actions remain in this work unit: finish the "
                                            "essential edit and use done with an honest handoff of what is left.")
        while len(messages) > len(base) + 2 and sum(len(m["content"]) for m in messages) > budget_chars:
            del messages[len(base):len(base) + 2]
        if sum(len(m["content"]) for m in messages) > budget_chars:
            raise RuntimeError("The brief plus latest action result exceeds local context; use read count=40 or a narrower task. "
                               "The latest action result was not silently discarded.")
        # A read-only unit answers with a plan or a verdict, never with file contents: a long reply there is the
        # model pasting source back (seen in a real trial: minutes per reply, truncated JSON).
        ceiling = 6144 if access != "read" else 2048
        output_limit = max(1024, min(ceiling, context - sum(len(m["content"]) for m in messages) // 3 - 512))
        ctx.activity(f"local inference: choosing action {step + 1} for the current work unit")
        try:
            response = llm.chat(model=selected_model(ctx, "local"), messages=messages,
                                format=schema, stream=False,
                                options=llm.options(temperature=0.2, num_predict=output_limit, num_ctx=context),
                                request_timeout_s=localcoding.remaining(180),
                                keep_alive=config.get("llm.keep_alive", "30m"))
        except llm.ollama.ResponseError as exc:
            if exc.status_code == 404:
                from .engineers import Unavailable
                raise Unavailable(f"The selected local model is unavailable: {exc}") from exc
            raise RuntimeError(f"Local model inference failed: {exc}") from exc
        ctx.check()
        localcoding.remaining(1)
        raw = response.message.content or ""
        request = {}
        try:
            request = json.loads(raw)
            if not isinstance(request, dict):
                raise ValueError("Return one JSON action object.")
            # The same request twice in a row is a loop, not progress: say so instead of burning the budget.
            same = {k: request.get(k) for k in ("action", "path", "content", "old", "line")}
            repeats = repeats + 1 if same == last_request else 0
            last_request = same
            if repeats >= 2 and request.get("action") != "done":
                raise ValueError("You sent this exact action three times. It will not give a different result. "
                                 "Choose a different action: search for the text, read another range, or finish with done.")
            location = str(request.get("path", "")) + (f" line {request.get('line', 1)}" if request.get("action") == "read" else "")
            ctx.activity(f"local {request.get('action')}: {location}")
            ctx.progress(f"Local action {step + 1}: {request.get('action')} {location}".strip())
            if request.get("action") == "read":
                # Seen in a real trial: a small model cycles through the same three reads until its budget is
                # gone, because older results scroll out of its window. One re-read is allowed; then it must act.
                target = resolve(root, request.get("path", ""))
                version = hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else ""
                mark = (target, int(request.get("line", 1) or 1), version)
                reads[mark] = reads.get(mark, 0) + 1
                if reads[mark] > 2:
                    raise ValueError(f"You have already read {request.get('path')} from line {mark[1]} twice and it "
                                     "has not changed. Reading it again gives nothing new. Act on what you know: "
                                     + ("finish NOW with done and put your numbered plan in content."
                                        if access == "read" else
                                        "make the edit with replace (copy old exactly from what you read), search for "
                                        "a specific word, read a DIFFERENT range, or finish with done."))
            # One read may take an eighth of the window, so several stay visible at once.
            result = action(root, request, access, read, touched, max(4000, min(16000, budget_chars // 8)))
            if request.get("action") == "done":
                return result, sorted(touched)
            receipts.append(f"read {request.get('path')} lines {result['start']}-{result['end']} of {result['lines']}"
                            if request.get("action") == "read" else
                            # Where the hits were stays in view after the full result has scrolled out.
                            f"search '{str(request.get('content'))[:40]}' found: "
                            + ("; ".join(m[:150] for m in result["matches"][:4]) or "nothing")
                            if request.get("action") == "search" else
                            f"{request.get('action')} {request.get('path')}: succeeded")
        except (ValueError, OSError) as exc:
            detail = str(exc)[:600]
            if isinstance(exc, json.JSONDecodeError):
                detail += " Your JSON action was invalid or truncated. Use shorter content (under 6000 characters) and append chunks or split files. Do not rewrite unrelated correct files."
            ctx.progress("Local action needs correction: " + detail[:180])
            result = {"error": detail}
            receipts.append("Action error: " + str(exc)[:160])
        # Retain the last actions faithfully so the model knows what it just wrote. Older pairs are
        # discarded by the context budget; source remains available through read.
        history += [{"role": "assistant", "content": raw[:50000]},
                    {"role": "user", "content": "Actual action result: " + json.dumps(result)}]
    if touched:
        # Edits were made and are on disk: let ORION's checks judge them instead of discarding the unit.
        return (f"Work unit used all {limit} actions without a final report. Files edited: "
                + ", ".join(sorted(touched)) + ". Treat as unfinished and verify."), sorted(touched)
    raise RuntimeError(f"Local work unit reached its {limit}-action limit without editing anything or reporting.")
