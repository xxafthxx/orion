"""Voice and workflow entry points for Music Studio."""
from . import Ctx, tool
from .. import music, music_director


@tool("produce_music", "Queue original instrumental music in Music Studio. Use for 'generate a jazz track' or "
      "'produce an album'. Supply a musical concept or provide your own track-specific captions.",
      {"title": {"type": "string"}, "captions": {"type": "array", "items": {"type": "string"}},
       "brief": {"type": "string", "description": "Musical concept for the local music director."},
       "minutes": {"type": "number", "description": "Total requested duration in minutes."},
       "auto_package": {"type": "boolean", "description": "Render a local review package after technical checks."}},
      ["title", "minutes"], label="music studio", background=True)
def produce_music(ctx: Ctx, title: str, minutes: float, captions: list[str] | None = None, brief: str = "",
                  auto_package: bool = False) -> str:
    if captions:
        jobs = music.queue_album(title, captions, minutes, auto_package=auto_package)
    else:
        ctx.progress(f"Designing the tracklist for {title}")
        jobs = music_director.queue(brief, title, minutes, auto_package=auto_package)
    ctx.progress(f"Queued {len(jobs)} track(s) for {title}")
    return f"Queued {len(jobs)} instrumental track(s) for {title}. Review progress and audio in Music Studio."
