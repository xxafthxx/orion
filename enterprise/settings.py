"""Paths, settings and secrets. Secrets are read by name from the environment or the project's .env, never logged."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent


def data_dir() -> Path:
    """Where the databases live. ENTERPRISE_DATA points tests at a throwaway folder."""
    d = Path(os.environ.get("ENTERPRISE_DATA") or REPO / "data" / "enterprise")
    d.mkdir(parents=True, exist_ok=True)
    return d


@lru_cache(maxsize=1)
def _config() -> dict:
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}


def cfg(path: str, default=None):
    """`cfg("quant.interval_s", 20)`."""
    node = _config()
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


@lru_cache(maxsize=32)
def secret(name: str) -> str:
    """A key by name, or "" when it is not set. The value is never written anywhere by this package."""
    if os.environ.get(name):
        return os.environ[name]
    env = REPO / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith(name + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""
