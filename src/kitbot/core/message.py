"""The only data shapes adapters exchange with the core."""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

# Larger pictures are skipped: the model accepts up to 25 MiB, and big files are slow to fetch.
MAX_PICTURE_BYTES = 20 * 1024 * 1024
# The picture formats the models read.
PICTURE_TYPES = ("image/jpeg", "image/png", "image/webp")


@dataclass(frozen=True)
class IncomingMessage:
    """A chat message, translated from a platform event by an adapter.

    ``chat_id`` is the conversation the reply goes to (a Telegram chat, a Discord channel, a
    Slack channel, a GroupMe group). ``scope_ids`` lists wider containers the chat belongs to,
    such as a Discord server or a Slack workspace, so either can be put on the allowlist.

    ``addressed`` is set by the adapter when the platform itself says the message is for the
    bot: an @mention, a reply to one of the bot's messages, or a direct message.

    ``pictures`` are the images sent with the message, or with the message it replies to.
    Each is fetched only if the message turns out to be for the bot.
    """

    platform: str
    chat_id: str
    user_id: str
    user_name: str
    text: str
    addressed: bool = False
    is_direct: bool = False
    scope_ids: tuple[str, ...] = ()
    message_id: str | None = None
    pictures: tuple[Picture, ...] = ()

    @property
    def chat_key(self) -> str:
        return f"{self.platform}:{self.chat_id}"

    @property
    def user_key(self) -> str:
        return f"{self.platform}:{self.user_id}"

    def allowlist_keys(self) -> list[str]:
        return [self.chat_key, *(f"{self.platform}:{s}" for s in self.scope_ids)]


@dataclass(frozen=True)
class Picture:
    """An image someone sent. ``fetch`` downloads it; the adapter supplies it, so only the
    adapter knows how its platform serves files."""

    fetch: Callable[[], Awaitable[Image]] = field(compare=False, repr=False)


@dataclass(frozen=True)
class Image:
    """An image. Adapters prefer ``data`` and fall back to ``url``."""

    data: bytes | None = None
    url: str | None = None
    mime_type: str = "image/jpeg"

    @property
    def filename(self) -> str:
        ext = {"image/png": "png", "image/webp": "webp", "image/gif": "gif"}.get(self.mime_type)
        return f"image.{ext or 'jpg'}"

    def data_uri(self) -> str:
        return f"data:{self.mime_type};base64,{base64.b64encode(self.data or b'').decode()}"


@dataclass(frozen=True)
class Video:
    """A generated video clip. Adapters prefer ``data`` and fall back to ``url``."""

    data: bytes | None = None
    url: str | None = None
    mime_type: str = "video/mp4"

    @property
    def filename(self) -> str:
        return "video.mp4"


@dataclass(frozen=True)
class Reply:
    """What the bot sends back: text, and optionally an image or a video."""

    text: str = ""
    image: Image | None = None
    reply_to: str | None = None
    video: Video | None = None
