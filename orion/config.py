"""Paths + settings. config.yaml holds settings, .env holds secrets."""
from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("ORION_DATA_DIR", str(ROOT / "data"))).resolve()
UI = ROOT / "ui"
TTS_DIR = DATA / "tts"
MODELS = Path(os.environ.get("ORION_MODELS_DIR", str(ROOT / "data" / "models"))).resolve()  # shared read-only model assets, including isolated test runs
DB_PATH = DATA / "orion.db"

load_dotenv(ROOT / ".env")

with open(ROOT / "config.yaml", encoding="utf-8") as f:
    CFG: dict = yaml.safe_load(f) or {}


# Test mode: scripts/selftest.py starts a private copy on another port, with no scheduler and no HUD window.
TEST = os.environ.get("ORION_TEST") == "1"
if os.environ.get("ORION_PORT", "").isdigit():
    CFG.setdefault("server", {})["port"] = int(os.environ["ORION_PORT"])


def get(path: str, default=None):
    """get('llm.model') -> value from config.yaml."""
    node = CFG
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def secret(name: str) -> str:
    return os.environ.get(name, "").strip()


def ensure_dirs() -> None:
    for d in (DATA, TTS_DIR, MODELS):
        d.mkdir(parents=True, exist_ok=True)


CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]


def chrome_path() -> str | None:
    for p in CHROME_CANDIDATES:
        if os.path.exists(p):
            return p
    return None
