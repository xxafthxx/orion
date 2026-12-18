"""Event hub: anything in the backend (any thread) can push an event to the HUD over WebSocket."""
from __future__ import annotations

import asyncio
import json
import logging
from collections import deque

log = logging.getLogger(__name__)


class Hub:
    def __init__(self) -> None:
        self.clients: set = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.feed: deque = deque(maxlen=60)      # recent activity lines, replayed to a new client

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    def emit(self, type_: str, **data) -> None:
        """Thread-safe broadcast."""
        msg = {"type": type_, **data}
        if type_ == "feed":
            self.feed.append(msg)
        if not self.loop or not self.clients:
            return
        try:
            self.loop.call_soon_threadsafe(asyncio.ensure_future, self._send(msg))
        except RuntimeError:
            pass

    async def _send(self, msg: dict) -> None:
        text = json.dumps(msg, default=str)
        for ws in list(self.clients):
            try:
                await ws.send_text(text)
            except Exception:  # noqa: BLE001
                self.clients.discard(ws)

    def feed_line(self, text: str, level: str = "info") -> None:
        from datetime import datetime
        self.emit("feed", text=text, level=level, ts=datetime.now().strftime("%H:%M"))


hub = Hub()
