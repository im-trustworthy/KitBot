"""The only data shapes adapters exchange with the core."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class IncomingMessage:
    """A chat message, translated from a platform event by an adapter.

    ``chat_id`` is the conversation the reply goes to (a Telegram chat, a Discord channel, a
    Slack channel, a GroupMe group). ``scope_ids`` lists wider containers the chat belongs to,
    such as a Discord server or a Slack workspace, so either can be put on the allowlist.

    ``addressed`` is set by the adapter when the platform itself says the message is for the
    bot: an @mention, a reply to one of the bot's messages, or a direct message.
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

    @property
    def chat_key(self) -> str:
        return f"{self.platform}:{self.chat_id}"

    @property
    def user_key(self) -> str:
        return f"{self.platform}:{self.user_id}"

    def allowlist_keys(self) -> list[str]:
        return [self.chat_key, *(f"{self.platform}:{s}" for s in self.scope_ids)]


@dataclass(frozen=True)
class Image:
    """A generated image. Adapters prefer ``data`` and fall back to ``url``."""

    data: bytes | None = None
    url: str | None = None
    mime_type: str = "image/jpeg"

    @property
    def filename(self) -> str:
        ext = {"image/png": "png", "image/webp": "webp", "image/gif": "gif"}.get(self.mime_type)
        return f"image.{ext or 'jpg'}"


@dataclass(frozen=True)
class Reply:
    """What the bot sends back: text, an optional image, or both."""

    text: str = ""
    image: Image | None = None
    reply_to: str | None = None
