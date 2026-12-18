"""Global settings and paths."""
from __future__ import annotations

import logging
import os
from functools import lru_cache
from pathlib import Path

import yaml

from .. import config as _orion

# Data, brands, config.yaml and .env stay in the stand-alone app's folder (tests point this at a temporary copy).
ROOT = Path(os.environ.get("ORION_MARKETING_PATH") or _orion.get("marketing.path", str(_orion.ROOT / "data" / "marketing"))).resolve()
DATA = ROOT / "data"
BRANDS_DIR = ROOT / "brands"
SCREENSHOTS = DATA / "screenshots"
UPLOADS = DATA / "uploads"
DB_PATH = DATA / "agent.db"
LOG_PATH = DATA / "agent.log"

DEFAULTS = {
    "llm": {"host": "http://localhost:11434", "model": "gemma4:12b", "temperature": 0.8, "num_ctx": 8192},
    "dashboard": {"host": "127.0.0.1", "port": 8765},
    "runner": {"check_every_minutes": 3, "max_posts_per_day_per_channel": 3, "min_minutes_between_posts": 30},
    "browser": {"profile_dir": "data/chrome-profile", "channel": "chrome", "dry_run": False},
}


@lru_cache(maxsize=1)
def settings() -> dict:
    cfg = {k: dict(v) for k, v in DEFAULTS.items()}
    path = ROOT / "config.yaml"
    if path.exists():
        user = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for section, values in user.items():
            cfg.setdefault(section, {}).update(values or {})
    return cfg


def ensure_dirs() -> None:
    for d in (DATA, SCREENSHOTS, UPLOADS):
        d.mkdir(parents=True, exist_ok=True)


def setup_logging() -> None:
    ensure_dirs()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler()],
    )
