"""Files and folders: create folders anywhere sensible, open any file or folder, find things by spoken name.

Spoken places ('desktop', 'downloads', 'D drive', 'my orion project', a full path, or any folder found by name) are
resolved to real paths. Finding uses the Windows Search index (fast, covers the indexed drives) and falls back to a
time-limited walk of the likely folders. Programs and scripts are never run from here: those are shown selected in
File Explorer instead, so a misheard name cannot execute code.
"""
from __future__ import annotations

from .. import control

import os
import re
import string
import subprocess
import time
from datetime import datetime
from pathlib import Path

from .. import config
from . import Ctx, tool, windows

RUNNABLE = {".exe", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi",
            ".msp", ".scr", ".py", ".pyw", ".reg", ".hta", ".cpl", ".jar", ".lnk", ".url", ".appref-ms"}
SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "__pycache__", "site-packages", "$recycle.bin", "appdata",
             "system volume information", "windows", "program files", "program files (x86)", "programdata", ".cache",
             "cache", "gpucache", "code cache", "dist-packages", ".next", ".idea", ".vs", "msocache", "recovery"}
JUNK = re.compile(r"\\(appdata|node_modules|\.git|\.venv|site-packages|__pycache__|\$recycle\.bin|windows|"
                  r"program files[^\\]*|programdata|[^\\]*cache[^\\]*|searches)(\\|$)", re.I)
PROTECTED = re.compile(r"^[a-z]:\\(windows|program files[^\\]*|programdata|\$recycle\.bin|system volume information|"
                       r"recovery|boot)(\\|$)", re.I)
FILLER = re.compile(r"\b(the|a|an|my|our|file|files|folder|folders|directory|document|called|named|please|"
                    r"item|thing|one)\b", re.I)
KINDS = {  # spoken type -> extensions
    "pdf": {".pdf"}, "word": {".doc", ".docx"}, "excel": {".xls", ".xlsx", ".csv"},
    "spreadsheet": {".xls", ".xlsx", ".csv"},
    "powerpoint": {".ppt", ".pptx"}, "presentation": {".ppt", ".pptx"}, "html": {".html", ".htm"},
    "web page": {".html", ".htm"}, "text": {".txt", ".md"}, "image": {".png", ".jpg", ".jpeg", ".gif", ".webp"},
    "picture": {".png", ".jpg", ".jpeg", ".gif", ".webp"}, "photo": {".png", ".jpg", ".jpeg", ".heic"},
    "video": {".mp4", ".mkv", ".mov", ".avi"}, "song": {".mp3", ".wav", ".flac", ".m4a"},
    "python": {".py"}, "javascript": {".js"}, "zip": {".zip", ".rar", ".7z"},
}


# ---- places --------------------------------------------------------------------------------

def known_folders() -> dict[str, str]:
    """The user's real special folders (they can be redirected, e.g. to OneDrive)."""
    out = {}
    try:
        from win32com.shell import shell
        for key, fid in (("desktop", "FOLDERID_Desktop"), ("documents", "FOLDERID_Documents"),
                         ("downloads", "FOLDERID_Downloads"), ("pictures", "FOLDERID_Pictures"),
                         ("music", "FOLDERID_Music"), ("videos", "FOLDERID_Videos"), ("home", "FOLDERID_Profile")):
            try:
                out[key] = shell.SHGetKnownFolderPath(getattr(shell, fid))
            except Exception:  # noqa: BLE001
                pass
    except ImportError:
        pass
    home = os.path.expanduser("~")
    for key, sub in (("home", ""), ("desktop", "Desktop"), ("documents", "Documents"), ("downloads", "Downloads"),
                     ("pictures", "Pictures"), ("music", "Music"), ("videos", "Videos")):
        out.setdefault(key, os.path.join(home, sub) if sub else home)
    return out


ALIASES = {"desktop": "desktop", "documents": "documents", "my documents": "documents", "docs": "documents",
           "downloads": "downloads", "download": "downloads", "pictures": "pictures", "photos": "pictures",
           "images": "pictures", "music": "music", "videos": "videos", "movies": "videos", "home": "home",
           "user folder": "home", "my folder": "home", "profile": "home"}


def drives() -> list[str]:
    return [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]


def _projects() -> dict[str, str]:
    try:
        from .claude_code import projects
        return projects()
    except Exception:  # noqa: BLE001
        return {}


def resolve_place(text: str, search: bool = True) -> str | None:
    """A spoken place -> an existing folder path, or None. Never guesses a folder that does not exist.
    search=False only accepts paths, drives, special folders and projects (no name search)."""
    t = (text or "").strip().strip('"\'')
    if not t:
        return None
    expanded = os.path.expandvars(os.path.expanduser(t))
    if re.match(r"^[a-zA-Z]:[\\/]|^\\\\", expanded):
        return str(Path(expanded)) if os.path.isdir(expanded) else None
    low = re.sub(r"\b(the|my|on|in|at|folder|directory)\b", " ", t.lower())
    low = re.sub(r"\s+", " ", low).strip(" .")
    m = re.fullmatch(r"(?:drive\s*([a-z])|([a-z])\s*drive|([a-z]):?)", low)
    if m:
        d = (m.group(1) or m.group(2) or m.group(3)).upper() + ":\\"
        return d if os.path.exists(d) else None
    known = known_folders()
    if low in ALIASES:
        return known.get(ALIASES[low])
    for name, path in _projects().items():
        if low in (name, name.replace(" ", ""), name.replace(" ", "-"), f"{name} project"):
            return str(Path(path))
    if not search:
        return None
    hits = find(low, kind="folder", limit=4, budget=4.0)
    if not hits:
        return None
    close = [h for h in hits[1:] if h["score"] >= hits[0]["score"] - 3]
    if close:                    # never create or search in a guessed folder: let the user pick
        raise RuntimeError(f"Several folders are called '{text}'. Ask which one and use its full path:\n"
                           + _listing([hits[0], *close]))
    return hits[0]["path"]


# ---- finding ---------------------------------------------------------------------------------

def _norm(s: str) -> str:
    return re.sub(r"[\s_\-\.]+", " ", s.lower()).strip()


def parse_query(query: str) -> tuple[str, set[str]]:
    """'the index dot html file' -> ('index.html', {...}); 'march invoice pdf' -> ('march invoice', {'.pdf'})."""
    q = query.lower().strip().strip('"\'')
    q = re.sub(r"\s+dot\s+(\w+)", r".\1", q)
    exts: set[str] = set()
    for word, ext in KINDS.items():
        if re.search(rf"\b{word}s?\b", q):
            exts |= ext
            q = re.sub(rf"\b{word}s?\b", " ", q)
    q = re.sub(r"\s+", " ", FILLER.sub(" ", q)).strip(" .")
    return q, exts


def _score(path: str, name_q: str, exts: set[str], is_dir: bool, kind: str) -> int:
    name = os.path.basename(path.rstrip("\\/")) or path
    stem, ext = os.path.splitext(name)
    if is_dir:
        stem, ext = name, ""
    if (kind == "folder" and not is_dir) or (kind == "file" and is_dir):
        return 0
    if exts and ext.lower() not in exts:
        return 0
    nq, ns, nn = _norm(name_q), _norm(stem), _norm(name)
    if not nq:
        return 30 if exts else 0
    if nn == nq or ns == nq:
        s = 100
    elif ns.startswith(nq) or nn.startswith(nq):
        s = 80
    elif all(w in nn for w in nq.split()):
        s = 60
    else:
        return 0
    if JUNK.search(path):
        s -= 40
    s -= min(15, path.count("\\") * 1)                               # shallower first
    try:
        if time.time() - os.path.getmtime(path) < 30 * 86400:
            s += 4                                                   # recently used things are likelier
    except OSError:
        return 0
    return s


def _index_search(name_q: str, exts: set[str], scope: str | None, limit: int = 200) -> list[str]:
    """Windows Search index: fast over everything indexed. Empty list if the service is unavailable."""
    words = [w for w in re.split(r"[\s_\-]+", name_q.replace(".", " ")) if w]
    words = [re.sub(r"[^\w]", "", w) for w in words if re.sub(r"[^\w]", "", w)]
    if not words and not exts:
        return []
    cond = [f"System.FileName LIKE '%{w}%'" for w in words]
    if exts:
        cond.append("(" + " OR ".join(f"System.FileExtension = '{e}'" for e in sorted(exts)) + ")")
    if scope:
        cond.append(f"SCOPE = 'file:{scope.replace(chr(39), '')}'")
    sql = f"SELECT TOP {limit} System.ItemPathDisplay FROM SystemIndex WHERE " + " AND ".join(cond)
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        conn = win32com.client.Dispatch("ADODB.Connection")
        conn.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
        rs = win32com.client.Dispatch("ADODB.Recordset")
        rs.Open(sql, conn)
        out = []
        while not rs.EOF:
            out.append(str(rs.Fields.Item("System.ItemPathDisplay").Value))
            rs.MoveNext()
        rs.Close()
        conn.Close()
        return out
    except Exception:  # noqa: BLE001
        return []


def _walk(roots: list[str], name_q: str, exts: set[str], kind: str, budget: float, max_depth: int = 7) -> list[str]:
    """Breadth-first walk of the roots with a time budget, skipping caches, system and dependency folders."""
    deadline, out = time.time() + budget, []
    queue = [(r, 0) for r in roots]
    nq = _norm(name_q)
    while queue and time.time() < deadline:
        control.check()
        folder, depth = queue.pop(0)
        try:
            with os.scandir(folder) as it:
                for e in it:
                    control.check()
                    low = e.name.lower()
                    try:
                        is_dir = e.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if (not nq or all(w in _norm(e.name) for w in nq.split())) and \
                            (not exts or os.path.splitext(low)[1] in exts):
                        out.append(e.path)
                    if is_dir and depth < max_depth and low not in SKIP_DIRS and not low.startswith((".", "$")):
                        queue.append((e.path, depth + 1))
        except OSError:
            continue
    return out


def find(query: str, location: str = "", kind: str = "any", limit: int = 8, budget: float = 6.0) -> list[dict]:
    """Best matches for a spoken name, best first: [{path, name, folder, is_dir, score}]."""
    name_q, exts = parse_query(query)
    scope = resolve_place(location) if location else None
    if location and not scope:
        raise RuntimeError(f"I could not find a place called '{location}'.")
    def rank(paths) -> list[dict]:
        rows = []
        for p in paths:
            p = str(Path(p))
            is_dir = os.path.isdir(p)
            s = _score(p, name_q, exts, is_dir, kind)
            if s > 0:
                rows.append({"path": p, "name": os.path.basename(p) or p, "folder": os.path.dirname(p),
                             "is_dir": is_dir, "score": s})
        return rows

    found = set(_index_search(name_q, exts, scope))                 # fast path: the Windows Search index
    scored = rank(found)
    # The index does not cover every folder (some project folders are excluded), so also walk the likely places,
    # level by level: briefly when the index already has an exact name match, longer when it has not.
    exact = any(_norm(os.path.splitext(r["name"])[0]) == _norm(name_q) or _norm(r["name"]) == _norm(name_q)
                for r in scored)
    roots = [scope] if scope else [known_folders()["home"]] + [d for d in drives() if not d.startswith("C")]
    walk_for = min(budget, 8) if scope or not exact else min(budget, 2.0)
    scored = rank(found | set(_walk(roots, name_q, exts, kind, walk_for)))
    scored.sort(key=lambda r: (-r["score"], len(r["path"])))
    return scored[:limit]


# ---- opening -------------------------------------------------------------------------------

def _raise_window(name: str) -> str:
    """Opened windows from this background service would only flash in the taskbar: really bring them forward."""
    stem = os.path.splitext(name)[0]
    for _ in range(14):
        control.sleep(0.25)
        h = windows.find(name) or (windows.find(stem) if len(stem) >= 3 else None)
        if h:
            windows.bring_to_front(h)
            return " " + windows.status_line(h)
    return ""


def open_path(path: str) -> str:
    control.check()
    p = Path(path)
    if not p.exists():
        raise RuntimeError(f"{path} does not exist.")
    if p.is_dir():
        os.startfile(str(p))
        return f"Opened the folder {p} in File Explorer." + _raise_window(p.name or str(p))
    if p.suffix.lower() in RUNNABLE:
        subprocess.Popen(["explorer.exe", "/select,", str(p)])
        return (f"{p.name} is a program or script, so I did not run it; I showed it selected in File Explorer "
                f"in {p.parent}." + _raise_window(p.parent.name))
    os.startfile(str(p))
    return f"Opened {p.name} (in {p.parent}) with its usual program." + _raise_window(p.name)


def _listing(rows: list[dict]) -> str:
    return "\n".join(f"{i}. {'folder' if r['is_dir'] else 'file'} {r['name']} in {r['folder']} -> {r['path']}"
                     for i, r in enumerate(rows, 1))


# ---- tools ---------------------------------------------------------------------------------

@tool("create_folder",
      "Create a new folder anywhere on the PC. Use for 'create/make a folder called X on the desktop', 'new folder "
      "in my documents', 'make a folder Invoices on the D drive', 'create a folder X in my orion project'. Location "
      "can be desktop, documents, downloads, pictures, music, videos, home, a drive like 'D drive', a project name, "
      "a full path, or the name of an existing folder; default desktop. Name may contain subfolders like 'Clients/Acme'.",
      {"name": {"type": "string", "description": "Name of the new folder"},
       "location": {"type": "string", "description": "Where to create it; default desktop"},
       "open_after": {"type": "boolean", "description": "Open it in File Explorer afterwards (default false)"}},
      ["name"], label="new folder")
def create_folder(ctx: Ctx, name: str, location: str = "desktop", open_after: bool = False) -> str:
    raw = name.strip().strip('"\'')
    if re.match(r"^[a-zA-Z]:[\\/]", raw):                             # a full path was given as the name
        target = Path(raw)
    else:
        base = resolve_place(location or "desktop")
        if not base:
            raise RuntimeError(f"I could not find a place called '{location}', so I created nothing.")
        parts = [re.sub(r'[<>:"|?*]', "", s).strip(" .") for s in re.split(r"[\\/]", raw)]
        parts = [s for s in parts if s and s not in ("..", ".")]
        if not parts:
            raise RuntimeError("That folder name is empty once invalid characters are removed.")
        target = Path(base, *parts)
    if PROTECTED.match(str(target)):
        raise RuntimeError(f"I won't create folders inside Windows system folders ({target}).")
    ctx.progress(f"Creating {target}")
    existed = target.is_dir()
    try:
        target.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        raise RuntimeError(f"Windows refused to create {target}: that place needs administrator rights.") from None
    except OSError as e:
        raise RuntimeError(f"Could not create {target}: {e.strerror or e}") from None
    if not target.is_dir():
        raise RuntimeError(f"The folder {target} was not created.")
    msg = f"The folder {target} already existed; nothing changed." if existed else f"Created the folder {target}."
    if open_after:
        msg += " " + open_path(str(target))
    return msg


@tool("open_item",
      "Open a file or folder on the PC: by full path, a place (desktop, downloads, documents, 'D drive', a project), "
      "or by name, which is searched for. Use for 'open my downloads folder', 'open the index file', 'open index.html "
      "in the orion project', 'open the invoice pdf', 'show me the Clients folder'. For programs use open_app; for "
      "websites use open_url. If several things match equally it lists them instead: ask which one, then call again "
      "with the full path.",
      {"target": {"type": "string", "description": "Path, place or name of the file or folder, e.g. 'index.html'"},
       "location": {"type": "string", "description": "Optional: where to look, e.g. 'orion project', 'D drive'"},
       "kind": {"type": "string", "enum": ["any", "file", "folder"], "description": "Default any"}},
      ["target"], label="open file")
def open_item(ctx: Ctx, target: str, location: str = "", kind: str = "any") -> str:
    t = target.strip().strip('"\'')
    direct = os.path.expandvars(os.path.expanduser(t))
    if re.match(r"^[a-zA-Z]:[\\/]|^\\\\", direct):
        if not os.path.exists(direct):
            raise RuntimeError(f"{direct} does not exist.")
        ctx.progress(f"Opening {direct}")
        return open_path(direct)
    if not location and kind != "file":
        place = resolve_place(t, search=False)                       # 'my downloads folder', 'D drive', a project
        if place:
            ctx.progress(f"Opening {place}")
            return open_path(place)
    ctx.progress(f"Searching for {t}" + (f" in {location}" if location else ""))
    rows = find(t, location, kind)
    if not rows:
        raise RuntimeError(f"I could not find anything called '{t}'" + (f" in {location}" if location else "") + ".")
    top = rows[0]
    rivals = [r for r in rows[1:] if r["score"] >= top["score"] - 3 and r["score"] >= 80]
    if rivals:
        return (f"Several things match '{t}' equally well, so I opened nothing yet. Ask the user which one (read "
                f"the folders briefly), then call files with action open and that full path:\n" + _listing([top, *rivals][:6]))
    ctx.progress(f"Opening {top['name']}")
    return open_path(top["path"])


@tool("find_items",
      "Search the PC for files or folders by name and say where they are, without opening them. Use for 'find "
      "the index file', 'where is my invoice pdf', 'search for a folder called Clients', 'do I have a file called X'. "
      "This searches filenames only. To find words inside local documents or notes, use search_documents.",
      {"query": {"type": "string", "description": "Name or part of the name, optionally with a type like 'pdf'"},
       "location": {"type": "string", "description": "Optional: where to look"},
       "kind": {"type": "string", "enum": ["any", "file", "folder"], "description": "Default any"}},
      ["query"], label="find files")
def find_items(ctx: Ctx, query: str, location: str = "", kind: str = "any") -> str:
    ctx.progress(f"Searching for {query}" + (f" in {location}" if location else ""))
    rows = find(query, location, kind)
    if not rows:
        return f"Nothing called '{query}' was found" + (f" in {location}" if location else "") + "."
    when = lambda p: datetime.fromtimestamp(os.path.getmtime(p)).strftime("%d %b %Y")   # noqa: E731
    return f"Found {len(rows)} match(es), best first:\n" + "\n".join(
        f"{i}. {'folder' if r['is_dir'] else 'file'} {r['name']} in {r['folder']} (changed {when(r['path'])})"
        f" -> {r['path']}" for i, r in enumerate(rows, 1))


SELFTEST = [("find_items", {"query": "selftest.py", "location": str(config.ROOT / "scripts")})]   # read-only
