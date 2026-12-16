"""Music links: when someone shares a song, reply with a page that has it on every service.

The reply is a song.link page built from the shared URL. Kit calls no API. The page is
fetched when someone opens it, or when the chat app builds a link preview: Kit turns previews
off on Telegram, Discord and Slack, but GroupMe may still fetch one, which shows song.link the
shared link.
"""

from __future__ import annotations

import re

from ..core.bot import Module
from ..core.message import IncomingMessage, Reply

MUSIC_URL = re.compile(
    r"https?://(?:"
    r"open\.spotify\.com/(?:intl-[a-z]{2}/)?(?:track|album)/[A-Za-z0-9]+"
    r"|spotify\.link/[A-Za-z0-9]+"
    r"|music\.apple\.com/[a-z]{2}/(?:album|song)/[^\s?#]+(?:\?i=\d+)?"
    r"|music\.youtube\.com/watch\?v=[\w-]+"
    r"|(?:www\.)?deezer\.com/(?:[a-z]{2}/)?(?:track|album)/\d+"
    r"|(?:listen\.)?tidal\.com/(?:browse/)?(?:track|album)/\d+"
    r"|(?:www\.)?soundcloud\.com/[\w-]+/[\w-]+"
    r")",
    re.IGNORECASE,
)


class MusicLinks(Module):
    name = "music_links"

    def __init__(self, max_links: int = 3):
        self.max_links = max_links

    async def handle(self, msg: IncomingMessage) -> Reply | None:
        urls = list(dict.fromkeys(m.group(0) for m in MUSIC_URL.finditer(msg.text or "")))
        if not urls:
            return None
        lines = [f"Other services: {song_link(u)}" for u in urls[: self.max_links]]
        return Reply("\n".join(lines), reply_to=msg.message_id)


def song_link(url: str) -> str:
    return f"https://song.link/{url}"
