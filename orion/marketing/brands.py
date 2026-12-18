"""Brand profiles: brands/<slug>/profile.yaml."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from .config import BRANDS_DIR


@dataclass
class Brand:
    slug: str
    dir: Path
    data: dict

    @property
    def name(self) -> str:
        return self.data.get("name", self.slug)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.data.get("timezone", "UTC"))

    def channels(self) -> dict:
        return {k: v for k, v in (self.data.get("channels") or {}).items() if v.get("enabled", True)}

    def channel(self, name: str) -> dict:
        return (self.data.get("channels") or {}).get(name, {})

    def assets(self) -> list[dict]:
        out = []
        for a in self.data.get("assets") or []:
            a = dict(a)
            a["path"] = str((self.dir / a["file"]).resolve())
            a["usable"] = asset_usable(a)
            out.append(a)
        return out

    def usable_assets(self, kind: str | None = None) -> list[dict]:
        return [a for a in self.assets() if a["usable"] and (kind is None or a.get("kind") == kind)]


def asset_usable(a: dict) -> bool:
    """Real-business showcases need the owner's agreement or anonymization."""
    if a.get("kind", "promo") != "showcase":
        return True
    return bool(a.get("owner_agreed") or a.get("anonymized"))


def load_brand(slug: str) -> Brand:
    d = BRANDS_DIR / slug
    p = d / "profile.yaml"
    if not p.exists():
        raise FileNotFoundError(f"No brand profile at {p}")
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return Brand(slug=slug, dir=d, data=data)


def list_brands() -> list[Brand]:
    out = []
    for p in sorted(BRANDS_DIR.glob("*/profile.yaml")):
        if p.parent.name.startswith("_"):
            continue
        out.append(load_brand(p.parent.name))
    return out
