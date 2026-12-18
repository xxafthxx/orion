"""Opt-in real local coding benchmark; creates a unique scratch project, never edits a user's website.

Run: .venv\\Scripts\\python.exe -m scripts.benchmark_local_coding
Uses the configured local model only. npm dependency downloads require network access.
"""
from datetime import datetime
import json
import sys
import argparse
import tempfile
import time
from pathlib import Path

from orion import config, control, engineers


class Context:
    task = None

    def check(self):
        control.check()

    def stage(self, name, detail=""):
        print(f"{datetime.now():%H:%M:%S} {name}: {detail}", flush=True)

    def activity(self, text):
        print(text, flush=True)

    progress = activity


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--resume", type=Path)
    args = parser.parse_args()
    if args.model:
        config.CFG.setdefault("engineers", {})["local_model"] = args.model
    if args.native:
        config.CFG.setdefault("engineers", {})["local_backend"] = "native"
    root = args.resume.resolve() if args.resume else Path(tempfile.mkdtemp(prefix="orion-local-homepage-"))
    if args.resume and (root.parent != Path(tempfile.gettempdir()).resolve() or
                        not root.name.startswith("orion-local-homepage-") or not root.is_dir()):
        raise ValueError("Resume only accepts an existing benchmark scratch folder directly under TEMP.")
    request = ("Build a complete responsive modern immersive homepage for an architecture studio named LUMA. "
               "Use React and Vite with plain CSS. Put the project directly in the current folder. "
               "Include an editorial hero, three project cards, services, about and contact sections. "
               "Use warm ivory and charcoal with one amber accent, strong typography, generous whitespace, "
               "a subtle CSS architectural illustration, responsive navigation and working section links. "
               "Must work at mobile and desktop widths and respect reduced motion. "
               "No remote image/font dependencies or placeholder broken links. Provide package.json with dev/build "
               "scripts, index.html, source entry, imported CSS and a README with run instructions. "
               "No publishing or deployment.")
    started = time.monotonic()
    report = {"project": str(root), "model": config.get("engineers.local_model"), "ok": False}
    print(f"Scratch project: {root}", flush=True)
    try:
        with control.use(control.Token()):
            if args.resume:
                from orion import localcoding
                request += " Continue this existing benchmark; preserve completed work and finish missing requirements."
                try:
                    localcoding.verify(Context(), root, set())
                except (RuntimeError, ValueError, OSError) as exc:
                    request += "\nActual current verification failure to repair first:\n" + str(exc)[-7000:]
            answer, files = engineers._local(Context(), request, str(root), "edit", "benchmark", True)
        verified = (root / "package.json").exists() and (root / "dist" / "index.html").exists()
        verified = verified and (root / "README.md").exists()
        verified = verified and "npm run build passed" in answer and "browser smoke checks passed at 390/768/1440px" in answer
        report.update(ok=verified, answer=answer, files=files)
    except Exception as exc:
        report["error"] = str(exc)
    report["seconds"] = round(time.monotonic() - started, 1)
    (root / "benchmark-result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
