"""ORION's own writing desk: the local model may create, change and read text files, but only inside one folder
(config 'workspace.root', the owner's Desktop\\local_development).

Guard rails, because the content comes from a small model acting on speech:
- every path is resolved and must stay inside the workspace ('..', other drives and links pointing outside fail);
- creating is the default; replacing an existing file must be asked for, and the old version is copied to
  .orion-backups/ first, so nothing the owner wrote is lost; appending is also possible;
- text only, with a size cap; program, script-host and shortcut types are refused (writing is never running);
- every write is read back and compared before ORION says it is done.
"""
from __future__ import annotations

from .. import control

import os
import shutil
from datetime import datetime
from pathlib import Path

from .. import config
from . import Ctx, tool

MAX_BYTES = 300_000
BACKUPS = ".orion-backups"
REFUSED = {".exe", ".dll", ".com", ".scr", ".msi", ".msp", ".sys", ".drv", ".cpl", ".ocx", ".lnk", ".url", ".pif",
           ".reg", ".hta", ".vbs", ".vbe", ".wsf", ".wsh", ".jse", ".bat", ".cmd", ".ps1", ".psm1", ".psd1",
           ".appref-ms", ".application", ".gadget", ".inf"}
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))}


def root() -> Path:
    r = Path(os.path.expandvars(str(config.get("workspace.root",
                                               Path.home() / "Desktop" / "local_development")))).expanduser()
    return r.resolve()


def resolve(rel: str, must_exist: bool = False) -> Path:
    """A path the model gave -> an absolute path that is guaranteed to be inside the workspace."""
    base = root()
    raw = (rel or "").strip().strip('"\'').replace("\\", "/")
    # Accept a full path only when it already points inside the workspace.
    p = Path(raw)
    if p.is_absolute() or (len(raw) > 1 and raw[1] == ":"):
        target = p.resolve()
    else:
        if not raw or raw in (".", "/"):
            target = base
        else:
            parts = [s for s in raw.split("/") if s not in ("", ".")]
            if any(s == ".." for s in parts):
                raise RuntimeError("Paths may not go up out of the workspace ('..').")
            for s in parts:
                if s.rstrip(". ").split(".")[0].upper() in RESERVED or any(c in s for c in '<>:"|?*'):
                    raise RuntimeError(f"'{s}' is not a valid file or folder name on Windows.")
            target = base.joinpath(*parts).resolve()
    if target != base and not target.is_relative_to(base):
        raise RuntimeError(f"I can only write inside {base}; '{rel}' is outside it.")
    if BACKUPS in target.relative_to(base).parts and not must_exist:
        raise RuntimeError("The backups folder is managed by ORION; write somewhere else.")
    if must_exist and not target.exists():
        raise RuntimeError(f"{target.relative_to(base) if target != base else base} does not exist in the workspace.")
    return target


def _backup(path: Path) -> Path:
    base = root()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = base / BACKUPS / f"{path.relative_to(base).as_posix().replace('/', '__')}.{stamp}.bak"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dest)
    return dest


@tool("write_file",
      "Write a text file in the owner's local development workspace (Desktop\\local_development): code, HTML, notes, "
      "lists, markdown, JSON. Use for 'write a file called notes.txt with ...', 'create hello.py that prints hello', "
      "'save this as todo.md in my local development folder', 'add a line to todo.txt' (mode append), 'replace the "
      "contents of index.html' (mode overwrite). Paths are relative to the workspace, subfolders like "
      "'TestProject/index.html' are created. Write the complete file content yourself.",
      {"path": {"type": "string", "description": "File path inside the workspace, e.g. 'TestProject/notes.md'"},
       "content": {"type": "string", "description": "The full text to write"},
       "mode": {"type": "string", "enum": ["create", "overwrite", "append"],
                "description": "create (default, never replaces), overwrite (old version is backed up), append"}},
      ["path", "content"], label="write file")
def write_file(ctx: Ctx, path: str, content: str, mode: str = "create") -> str:
    target = resolve(path)
    base = root()
    if target == base or target.is_dir():
        raise RuntimeError(f"'{path}' is a folder; give a file name.")
    if target.suffix.lower() in REFUSED:
        raise RuntimeError(f"I don't write {target.suffix} files: they are programs, scripts that run on "
                           "double-click, or shortcuts.")
    data = content.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise RuntimeError(f"That is {len(data) // 1000} KB; I write at most {MAX_BYTES // 1000} KB per file.")
    mode = mode if mode in ("create", "overwrite", "append") else "create"
    rel = target.relative_to(base).as_posix()
    existed = target.exists()
    if existed and mode == "create":
        raise RuntimeError(f"{rel} already exists, so I left it alone. Say 'overwrite' to replace it (I keep a "
                           "backup) or 'append' to add to it.")
    ctx.progress(f"Writing {rel}")
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = _backup(target) if existed and mode == "overwrite" else None
    before = target.read_bytes() if existed and mode == "append" else b""
    if mode == "append" and before and not before.endswith(b"\n") and data and not data.startswith(b"\n"):
        data = b"\n" + data
    with open(target, "ab" if mode == "append" else "wb") as f:
        f.write(data)
    if target.read_bytes() != before + data:                     # verify before claiming success
        raise RuntimeError(f"Writing {rel} could not be verified; check the file.")
    lines = (before + data).decode("utf-8", "replace").count("\n") + 1
    what = {"create": "Created", "overwrite": "Replaced" if existed else "Created", "append": "Appended to"}[mode]
    msg = f"{what} {rel} in the workspace ({len(before + data)} bytes, {lines} lines) at {target}."
    if backup:
        msg += f" The previous version is saved as {backup.relative_to(base).as_posix()}."
    return msg


@tool("read_file",
      "Read a text file from the owner's local development workspace (Desktop\\local_development), e.g. before "
      "changing it. Use for 'what is in notes.txt', 'read my todo list in local development'.",
      {"path": {"type": "string", "description": "File path inside the workspace"}},
      ["path"], label="read file")
def read_file(ctx: Ctx, path: str) -> str:
    target = resolve(path, must_exist=True)
    if target.is_dir():
        raise RuntimeError(f"'{path}' is a folder; use workspace with action list.")
    ctx.progress(f"Reading {target.name}")
    text = target.read_text(encoding="utf-8", errors="replace")
    head = f"{target.relative_to(root()).as_posix()} ({len(text)} characters):\n"
    return head + (text if len(text) <= 5000 else text[:5000] + "\n[... cut; the file is longer ...]")


@tool("list_workspace",
      "List the files and folders in the owner's local development workspace (Desktop\\local_development) or one of "
      "its subfolders. Use for 'what is in my local development folder', 'which files did you write'.",
      {"folder": {"type": "string", "description": "Subfolder inside the workspace; empty = the whole workspace"}},
      label="list workspace")
def list_workspace(ctx: Ctx, folder: str = "") -> str:
    base = root()
    if not base.exists():
        return f"The workspace {base} does not exist yet; it is created with the first file."
    start = resolve(folder, must_exist=True)
    ctx.progress(f"Listing {start}")
    rows = []
    for dirpath, dirs, files in os.walk(start):
        ctx.check()
        dirs[:] = sorted(d for d in dirs if d != BACKUPS)
        depth = Path(dirpath).relative_to(start).parts
        if len(depth) > 4:
            continue
        rel = Path(dirpath).relative_to(base).as_posix()
        if rel != ".":
            rows.append(f"{rel}/")
        for name in sorted(files):
            p = Path(dirpath, name)
            rows.append(f"{p.relative_to(base).as_posix()} ({p.stat().st_size} bytes)")
        if len(rows) > 150:
            rows.append("... more not shown")
            break
    return f"Workspace {base}:\n" + ("\n".join(rows) if rows else "(empty)")


SELFTEST = [("list_workspace", {})]                    # read-only
