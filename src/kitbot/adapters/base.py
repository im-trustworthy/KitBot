"""What every adapter shares. An adapter turns platform events into IncomingMessage objects,
hands them to the core, and sends back the Reply. It holds no model logic."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable

from ..core.message import IncomingMessage, Reply

Working = Callable[[], Awaitable[None]]
Handler = Callable[..., Awaitable[Reply | None]]

log = logging.getLogger("kitbot")


class Adapter(ABC):
    platform = "adapter"
    max_message_chars = 2000

    def __init__(self, handler: Handler, settings: dict | None = None):
        self.handler = handler
        self.settings = settings or {}

    @abstractmethod
    async def run(self) -> None:
        """Connect and serve until cancelled. Clean up in ``finally``."""

    async def dispatch(self, msg: IncomingMessage, working: Working | None = None) -> Reply | None:
        try:
            return await self.handler(msg, working=working)
        except Exception:
            log.exception("%s: handler failed", self.platform)
            return None

    def chunks(self, text: str) -> list[str]:
        return split_text(text, self.max_message_chars)


def split_text(text: str, limit: int) -> list[str]:
    """Split text into pieces no longer than ``limit``, preferring paragraph and line breaks."""
    text = text.strip()
    if not text:
        return []
    pieces = []
    while len(text) > limit:
        cut = -1
        for sep in ("\n\n", "\n", ". ", " "):
            cut = text.rfind(sep, 0, limit)
            if cut > limit // 2:
                cut += len(sep) if sep == ". " else 0
                break
        if cut <= 0:
            cut = limit
        pieces.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        pieces.append(text)
    return pieces
