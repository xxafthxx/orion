"""Explicit retry and verification of automatic Second Brain exports."""
from .. import obsidian
from . import Ctx, tool


@tool('sync_obsidian',
      "Sync captured insights, discussion notes, projects and plans to the Obsidian Second Brain vault as Markdown. "
      "Use for 'sync my Second Brain', 'write my notes to Obsidian', 'retry Obsidian sync'. "
      "New captures sync automatically; this also exports older captured notes. Does not invent discussion content.",
      {}, [], label='sync Obsidian')
def sync_obsidian(ctx: Ctx) -> dict:
    ctx.progress('Syncing Second Brain notes')
    return obsidian.sync()
