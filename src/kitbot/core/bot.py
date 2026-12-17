"""The core: takes an IncomingMessage, returns a Reply or None. No platform logic lives here."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass

from ..providers.base import (
    ChatRequest,
    Provider,
    ProviderError,
    ProviderRefusal,
    ProviderUnsupported,
    Turn,
)
from .limits import Limits
from .memory import Exchange, Memory
from .message import Image, IncomingMessage, Reply
from .persona import Persona
from .router import EDIT, FORGET, HELP, IMAGE, VIDEO, Route, Router

log = logging.getLogger("kitbot")

OUT_OF_JUICE = "I'm out of juice for today. The daily spending cap is reached; try again tomorrow."
REFUSED = "I can't help with that one."
FAILED = "Something went wrong on my end. Try again in a bit."
IMAGES_OFF = "Image generation is turned off here."
EDITS_OFF = "Editing pictures is turned off here."
VIDEOS_OFF = "Making videos is turned off here."
NO_PICTURE = "I couldn't open that picture. Try sending it again."
# How often to renew the "typing..." indicator while a slow reply, such as a video, is made.
KEEP_WORKING_SECONDS = 8.0
KINDS = {IMAGE: "image", EDIT: "edit", VIDEO: "video"}

Working = Callable[[], Awaitable[None]]


@dataclass(frozen=True)
class Features:
    web_search: bool = True
    x_search: bool = True
    images: bool = True
    show_sources: bool = True
    max_sources: int = 3
    image_edits: bool = True
    see_images: bool = True
    videos: bool = False


class Module:
    """An optional add-on that may answer messages the router ignores, such as music links."""

    name = "module"

    async def handle(self, msg: IncomingMessage) -> Reply | None:
        return None

    async def aclose(self) -> None:
        return None


class Bot:
    def __init__(
        self,
        persona: Persona,
        provider: Provider,
        memory: Memory | None = None,
        limits: Limits | None = None,
        features: Features | None = None,
        modules: Sequence[Module] = (),
        log_content: bool = False,
    ):
        self.persona = persona
        self.provider = provider
        self.memory = memory or Memory()
        self.limits = limits or Limits()
        self.features = features or Features()
        self.modules = list(modules)
        self.log_content = log_content
        self.router = Router(persona)
        self._announced_chats: set[str] = set()
        self._rate_noticed: set[str] = set()

    async def handle(self, msg: IncomingMessage, working: Working | None = None) -> Reply | None:
        """Answer a message, or return None to stay silent.

        ``working`` is called once a reply that needs the model is underway, so the adapter
        can show a typing indicator.
        """
        route = self.router.route(msg)
        if route is None:
            return await self._run_modules(msg)
        if not self.limits.chat_allowed(msg):
            return self._not_allowed(msg)
        if self.log_content:
            log.info("in  %s %s: %s", msg.chat_key, route.command, route.text)

        if route.command == HELP:
            return Reply(self.help_text(), reply_to=msg.message_id)
        if route.command == FORGET:
            self.memory.forget(msg.chat_key)
            return Reply(
                "Done. I've forgotten our conversation in this chat.", reply_to=msg.message_id
            )

        if not self.limits.take_user_slot(msg.user_key):
            if msg.user_key in self._rate_noticed:
                return None
            self._rate_noticed.add(msg.user_key)
            wait = self.limits.seconds_until_slot(msg.user_key)
            return Reply(
                f"Easy there. Give me {wait}s before the next one.", reply_to=msg.message_id
            )
        self._rate_noticed.discard(msg.user_key)

        kind = KINDS.get(route.command, "chat")
        off = self._turned_off(kind)
        if off:
            return Reply(off, reply_to=msg.message_id)
        held = self.limits.reserve(kind)
        if held is None:
            log.info("daily spend cap reached (%.4f USD)", self.limits.spent_today)
            return Reply(OUT_OF_JUICE, reply_to=msg.message_id)

        cost: float | None = None
        try:
            async with _keep_working(working):
                if kind == "image":
                    reply, cost = await self._image(msg, route)
                elif kind == "edit":
                    reply, cost = await self._edit(msg, route)
                elif kind == "video":
                    reply, cost = await self._video(msg, route)
                else:
                    reply, cost = await self._chat(msg, route)
        finally:
            self.limits.settle(held, kind, cost)
        if self.log_content and reply:
            log.info("out %s: %s", msg.chat_key, reply.text)
        return reply

    def _turned_off(self, kind: str) -> str | None:
        """Why this kind of request can't be served here, or None if it can."""
        f, p = self.features, self.provider
        if kind == "image" and not (f.images and p.supports_images):
            return IMAGES_OFF
        if kind == "edit" and not (f.image_edits and p.supports_edits):
            return EDITS_OFF
        if kind == "video" and not (f.videos and p.supports_video):
            return VIDEOS_OFF
        return None

    async def _pictures(self, msg: IncomingMessage, limit: int) -> list[Image]:
        """Download the pictures that came with the message. Called only for a message that is
        for the bot, after the allowlist and limits have let it through."""
        images = []
        for picture in msg.pictures[:limit]:
            try:
                image = await picture.fetch()
            except Exception as exc:
                log.warning("picture download failed in %s: %s", msg.chat_key, type(exc).__name__)
                continue
            if image.data:
                images.append(image)
        return images

    async def _chat(self, msg: IncomingMessage, route: Route) -> tuple[Reply, float | None]:
        turns: list[Turn] = []
        for ex in self.memory.history(msg.chat_key):
            turns.append(Turn("user", f"{ex.user_name}: {ex.user_text}"))
            turns.append(Turn("assistant", ex.bot_text))
        turns.append(Turn("user", f"{msg.user_name}: {route.text}"))
        images: list[Image] = []
        if msg.pictures and self.features.see_images and self.provider.supports_vision:
            images = await self._pictures(msg, limit=4)
        search = self.provider.supports_search
        request = ChatRequest(
            system=self.system_prompt(msg),
            turns=turns,
            temperature=self.persona.temperature,
            max_output_tokens=self.persona.max_output_tokens,
            web_search=search and self.features.web_search,
            x_search=search and self.features.x_search,
            top_p=self.persona.top_p,
            images=tuple(images),
        )
        try:
            result = await self.provider.chat(request)
        except ProviderRefusal as exc:
            log.info("chat refused in %s: %s%s", msg.chat_key, exc, _cost_note(exc.cost_usd))
            return Reply(REFUSED, reply_to=msg.message_id), exc.cost_usd
        except ProviderError as exc:
            log.warning("chat failed in %s: %s%s", msg.chat_key, exc, _cost_note(exc.cost_usd))
            return Reply(FAILED, reply_to=msg.message_id), exc.cost_usd

        log.info(
            "chat %s tokens=%d/%d cost=$%.5f today=$%.4f",
            msg.chat_key,
            result.input_tokens,
            result.output_tokens,
            result.cost_usd or 0.0,
            self.limits.spent_today + (result.cost_usd or 0.0),
        )
        text = clip(result.text, self.persona.max_reply_chars)
        asked = route.text + (" [with a picture]" if images else "")
        self.memory.add(msg.chat_key, Exchange(msg.user_name, asked, text))
        if self.features.show_sources and result.sources:
            text += "\n\n" + "\n".join(result.sources[: self.features.max_sources])
        return Reply(text, reply_to=msg.message_id), result.cost_usd

    async def _image(self, msg: IncomingMessage, route: Route) -> tuple[Reply, float | None]:
        try:
            result = await self.provider.image(route.text)
        except ProviderRefusal as exc:
            log.info("image refused in %s: %s%s", msg.chat_key, exc, _cost_note(exc.cost_usd))
            return Reply("I can't make that image.", reply_to=msg.message_id), exc.cost_usd
        except ProviderUnsupported:
            return Reply(IMAGES_OFF, reply_to=msg.message_id), None
        except ProviderError as exc:
            log.warning("image failed in %s: %s%s", msg.chat_key, exc, _cost_note(exc.cost_usd))
            return Reply(FAILED, reply_to=msg.message_id), exc.cost_usd
        log.info(
            "image %s cost=$%.4f today=$%.4f",
            msg.chat_key,
            result.cost_usd or 0.0,
            self.limits.spent_today + (result.cost_usd or 0.0),
        )
        return Reply("", image=result.image, reply_to=msg.message_id), result.cost_usd

    async def _edit(self, msg: IncomingMessage, route: Route) -> tuple[Reply, float | None]:
        images = await self._pictures(msg, limit=1)
        if not images:
            return Reply(NO_PICTURE, reply_to=msg.message_id), None
        try:
            result = await self.provider.edit_image(route.text, images[0])
        except ProviderRefusal as exc:
            log.info("edit refused in %s: %s%s", msg.chat_key, exc, _cost_note(exc.cost_usd))
            return Reply("I can't make that change.", reply_to=msg.message_id), exc.cost_usd
        except ProviderUnsupported:
            return Reply(EDITS_OFF, reply_to=msg.message_id), None
        except ProviderError as exc:
            log.warning("edit failed in %s: %s%s", msg.chat_key, exc, _cost_note(exc.cost_usd))
            return Reply(FAILED, reply_to=msg.message_id), exc.cost_usd
        log.info(
            "edit %s cost=$%.4f today=$%.4f",
            msg.chat_key,
            result.cost_usd or 0.0,
            self.limits.spent_today + (result.cost_usd or 0.0),
        )
        return Reply("", image=result.image, reply_to=msg.message_id), result.cost_usd

    async def _video(self, msg: IncomingMessage, route: Route) -> tuple[Reply, float | None]:
        start = None
        if msg.pictures:
            images = await self._pictures(msg, limit=1)
            if not images:
                return Reply(NO_PICTURE, reply_to=msg.message_id), None
            start = images[0]
        try:
            result = await self.provider.video(route.text, start)
        except ProviderRefusal as exc:
            log.info("video refused in %s: %s%s", msg.chat_key, exc, _cost_note(exc.cost_usd))
            return Reply("I can't make that video.", reply_to=msg.message_id), exc.cost_usd
        except ProviderUnsupported:
            return Reply(VIDEOS_OFF, reply_to=msg.message_id), None
        except ProviderError as exc:
            log.warning("video failed in %s: %s%s", msg.chat_key, exc, _cost_note(exc.cost_usd))
            return Reply(FAILED, reply_to=msg.message_id), exc.cost_usd
        log.info(
            "video %s cost=$%.4f today=$%.4f",
            msg.chat_key,
            result.cost_usd or 0.0,
            self.limits.spent_today + (result.cost_usd or 0.0),
        )
        return Reply("", video=result.video, reply_to=msg.message_id), result.cost_usd

    async def _run_modules(self, msg: IncomingMessage) -> Reply | None:
        if not self.modules or not self.limits.chat_allowed(msg):
            return None
        for module in self.modules:
            try:
                reply = await module.handle(msg)
            except Exception:
                log.exception("module %s failed", module.name)
                continue
            if reply is not None:
                return reply
        return None

    def _not_allowed(self, msg: IncomingMessage) -> Reply | None:
        keys = msg.allowlist_keys()
        wider = f" (or, to allow a wider scope instead: {', '.join(keys[1:])})" if keys[1:] else ""
        log.info("ignoring chat not on the allowlist: %s%s", keys[0], wider)
        if msg.chat_key in self._announced_chats:
            return None
        self._announced_chats.add(msg.chat_key)
        return Reply(
            f"I'm not switched on in this chat yet. To allow it, run "
            f"`uv run kitbot allow {msg.chat_key}` (or add {msg.chat_key} to "
            "KITBOT_ALLOWED_CHATS in .env) and restart me.",
            reply_to=msg.message_id,
        )

    def system_prompt(self, msg: IncomingMessage) -> str:
        where = "a direct message" if msg.is_direct else f"a {msg.platform} group chat"
        return (
            f"{self.persona.prompt}\n\n"
            f"You are {self.persona.name}, talking in {where}. Each user message starts with "
            "the sender's name. Reply as yourself, without a name prefix. Keep the reply under "
            f"{self.persona.max_reply_chars} characters. Write plain text: no headings, tables "
            "or code blocks unless asked."
            f"{self._abilities_note()}"
        )

    def _abilities_note(self) -> str:
        """What the app can do around the model, so the model never tells people it can't
        make a picture that the app would happily make."""
        word = self.persona.trigger_words[0]
        notes = []
        if not self._turned_off("image"):
            notes.append(
                f"Pictures are made by a separate image model: when someone asks for one, the "
                f'app sends it for them if they start with "{word} image" and say what they '
                "want. If they asked another way and reached you, tell them that, and never "
                "say you can't make pictures."
            )
        if not self._turned_off("edit"):
            notes.append(
                f'To change a picture, someone replies to it (or attaches it) with "{word} edit" '
                "and the change they want."
            )
        if not self._turned_off("video"):
            notes.append(f'Short videos come from "{word} video" and a description.')
        if self.features.see_images and self.provider.supports_vision:
            notes.append("You can see pictures people send with their message.")
        else:
            notes.append("You can't see pictures people send.")
        return "\n\n" + " ".join(notes)

    def help_text(self) -> str:
        word = self.persona.trigger_words[0]
        lines = [
            f'I\'m {self.persona.name}. Start a message with "{word}" or @mention me.',
            f"  {word}, what's the capital of Peru?",
        ]
        if not self._turned_off("image"):
            lines.append(f"  {word} image a cat in a spacesuit")
        if not self._turned_off("edit"):
            lines.append(f"  {word} edit make it nighttime (with a picture attached or replied to)")
        if self.features.see_images and self.provider.supports_vision:
            lines.append(f"  {word}, what's in this picture? (with a picture)")
        if not self._turned_off("video"):
            lines.append(f"  {word} video a cat surfing a wave")
        lines.append(f"  {word} forget (clears what I remember in this chat)")
        return "\n".join(lines)

    async def aclose(self) -> None:
        for module in self.modules:
            await module.aclose()
        await self.provider.aclose()


def _cost_note(cost: float | None) -> str:
    return f" (billed ${cost:.4f})" if cost else ""


async def _signal(working: Working | None) -> None:
    if working is None:
        return
    try:
        await working()
    except Exception:
        log.debug("typing indicator failed", exc_info=True)


@contextlib.asynccontextmanager
async def _keep_working(working: Working | None) -> AsyncIterator[None]:
    """Show "typing..." now, and renew it until the reply is ready."""
    await _signal(working)
    if working is None:
        yield
        return

    async def renew() -> None:
        while True:
            await asyncio.sleep(KEEP_WORKING_SECONDS)
            await _signal(working)

    task = asyncio.create_task(renew())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def clip(text: str, limit: int) -> str:
    """Cut text to ``limit`` characters at a sentence or word boundary."""
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    for mark in (". ", "! ", "? ", "\n"):
        idx = cut.rfind(mark)
        if idx > limit * 0.6:
            return cut[: idx + 1].rstrip()
    idx = cut.rfind(" ")
    return (cut[:idx] if idx > limit * 0.6 else cut).rstrip(" ,;:") + "…"
