"""Fetch (or update) the design skills ORION gives Claude Code for client website builds.

    .venv\Scripts\python.exe scripts\install_design_skills.py            # download from GitHub
    .venv\Scripts\python.exe scripts\install_design_skills.py --from C:\path\to\clones   # use clones you already have

They go to data/skills (not in git): impeccable, design-taste-frontend, emil-design-eng, ui-ux-pro-max,
web-design-guidelines, better-ui. ORION copies them into
each client website project; they are not installed for the rest of Claude Code. Run again to update.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="source", default="")
    a = ap.parse_args()
    from orion.agency import builds
    print("Installed:", ", ".join(builds.install(Path(a.source) if a.source else None)), "in", builds.STORE)
