"""Create a repeatable local workspace without replacing the owner's work."""
from __future__ import annotations

import re
from pathlib import Path

from .. import config
from . import Ctx, tool


def _name(value: str, label: str) -> str:
    value = value.strip()
    if (not value or len(value) > 80 or value in (".", "..") or value.endswith((".", " "))
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', value)
            or value.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                                               *(f"COM{i}" for i in range(10)),
                                               *(f"LPT{i}" for i in range(10))}):
        raise RuntimeError(f"Please use a simple {label} name, up to 80 characters, without path characters.")
    return value


def _inside(path: Path, root: Path) -> None:
    if not path.resolve().is_relative_to(root):
        raise RuntimeError("This project contains a link outside the projects folder; setup was stopped.")


@tool("initialize_project",
      "Set up local folders, a project brief, notes and a kickoff checklist for a new client or project. "
      "Use when the owner says 'I am starting a new client called Acme', 'start a new project called Acme website', "
      "or 'initialize a project'. Repeated calls preserve existing files. Does not build a website.",
      {"name": {"type": "string", "description": "Project name, or client name when no project name is given"},
       "client": {"type": "string", "description": "Client name if supplied, otherwise leave empty"},
       "brief": {"type": "string", "description": "Known goals or requirements, otherwise leave empty"}},
      ["name"], label="project setup")
def initialize_project(ctx: Ctx, name: str, client: str = "", brief: str = "") -> dict:
    name = _name(name, "project")
    client = _name(client, "client") if client.strip() else ""
    if len(brief) > 4000:
        raise RuntimeError("Please keep the initial project brief under 4,000 characters.")
    root = Path(config.get("projects.root", str(config.ROOT / "projects"))).expanduser()
    if not root.is_absolute():
        root = config.ROOT / root
    root = root.resolve()
    project = root / client / name if client and client.casefold() != name.casefold() else root / name
    folders = [project / part for part in ("brief", "assets", "src", "deliverables", "admin")]
    files = {
        project / "README.md": f"# {name}\n\nClient: {client or 'Not specified'}\n\n"
        "Start with brief/project-brief.md and admin/kickoff-checklist.md.\n\n"
        "- brief: requirements and references\n- assets: client content and images\n"
        "- src: project source files\n- deliverables: work ready for review\n- admin: planning and notes\n",
        project / "brief" / "project-brief.md": f"# Project brief: {name}\n\n"
        f"Client: {client or 'Not specified'}\n\n## Goals and requirements\n{brief or 'To be agreed.'}\n\n"
        "## Scope and deliverables\nTo be agreed.\n\n## Budget and deadline\nTo be agreed.\n\n"
        "## References and client contacts\nTo be added.\n",
        project / "admin" / "kickoff-checklist.md": "# Kickoff checklist\n\n"
        "- [ ] Confirm goals and audience\n- [ ] Agree scope and deliverables\n"
        "- [ ] Agree budget, payment terms and deadline\n- [ ] Collect client content and brand assets\n"
        "- [ ] Record references and requirements\n- [ ] Plan milestones and client review\n"
        "- [ ] Confirm approval before delivery or publication\n",
        project / "admin" / "notes.md": f"# Notes: {name}\n\n",
    }
    ctx.progress(f"Setting up {name}")
    created, preserved = [], []
    try:
        # Check all destinations before writing, including existing junctions and file links.
        for path in [project, *folders, *files]:
            _inside(path, root)
            if path.exists() and (path.is_dir() if path in files else not path.is_dir()):
                raise RuntimeError(f"Setup is blocked by an existing item at {path}.")
        for folder in folders:
            folder.mkdir(parents=True, exist_ok=True)
        for path, content in files.items():
            try:
                with path.open("x", encoding="utf-8") as out:
                    out.write(content)
                created.append(str(path.relative_to(project)))
            except FileExistsError:
                preserved.append(str(path.relative_to(project)))
        if not all(p.is_dir() for p in folders) or not all(p.is_file() for p in files):
            raise RuntimeError("Project setup could not be verified. Existing files were preserved.")
    except OSError as exc:
        raise RuntimeError(f"Could not finish project setup at {project}: {exc}. "
                           "Some items may already exist; retrying preserves them.") from exc
    return {"project": name, "path": str(project), "created_files": created, "preserved_files": preserved,
            "summary": "Project folders, brief, kickoff checklist and notes are ready. Existing files were preserved."}
