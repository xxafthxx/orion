"""The client side of the owner's web design business, run entirely on this PC.

`sources` finds businesses (OpenStreetMap, free and open), `audit` measures a website in the visible research
browser and reads its content, `design` turns that content into a redesigned page from hand-built templates, and
`report` makes the audit report and the before/after picture. The local language model only rewrites copy; it
never writes HTML and is never trusted with a fact: numbers it did not get from the site are removed.

Nothing here costs credits, and nothing here sends anything. The tools are in `orion/tools/leads.py`.
"""
from pathlib import Path

from ..config import DATA

HERE = Path(__file__).parent
LEADS = DATA / "leads"


def folder(domain: str) -> Path:
    """Where everything made for one business lives: screenshots, report, redesign, draft."""
    d = LEADS / domain
    d.mkdir(parents=True, exist_ok=True)
    return d
