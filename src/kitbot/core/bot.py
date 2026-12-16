"""The core: takes an IncomingMessage, returns a Reply or None. No platform logic lives here."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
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
from .message import IncomingMessage, Reply
from .persona import Persona
from .router import FORGET, HELP, IMAGE, Route, Router

log = logging.getLogger("kitbot")

OUT_OF_JUICE = "I'm out of juice for today. The daily spending cap is reached; try again tomorrow."
REFUSED = "I can't help with that one."
FAILED = "Something went wrong on my end. Try again in a bit."
IMAGES_OFF = "Image generation is turned off here."

Working = Callable[[], Awaitable[None]]


@dataclass(frozen=True)
class Features:
    web_search: bool = True
    x_search: bool = True
    images: bool = True
    show_sources: bool = True
    max_sources: int = 3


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

        kind = "image" if route.command == IMAGE else "chat"
        held = self.limits.reserve(kind)
        if held is None:
            log.info("daily spend cap reached (%.4f USD)", self.limits.spent_today)
            return Reply(OUT_OF_JUICE, reply_to=msg.message_id)

        await _signal(working)
        cost: float | None = None
        try:
            if kind == "image":
                reply, cost = await self._image(msg, route)
            else:
                reply, cost = await self._chat(msg, route)
        finally:
            self.limits.settle(held, kind, cost)
        if self.log_content and reply:
            log.info("out %s: %s", msg.chat_key, reply.text)
        return reply

    async def _chat(self, msg: IncomingMessage, route: Route) -> tuple[Reply, float | None]:
        turns: list[Turn] = []
        for ex in self.memory.history(msg.chat_key):
            turns.append(Turn("user", f"{ex.user_name}: {ex.user_text}"))
            turns.append(Turn("assistant", ex.bot_text))
        turns.append(Turn("user", f"{msg.user_name}: {route.text}"))
        search = self.provider.supports_search
        request = ChatRequest(
            system=self.system_prompt(msg),
            turns=turns,
            temperature=self.persona.temperature,
            max_output_tokens=self.persona.max_output_tokens,
            web_search=search and self.features.web_search,
            x_search=search and self.features.x_search,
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
        self.memory.add(msg.chat_key, Exchange(msg.user_name, route.text, text))
        if self.features.show_sources and result.sources:
            text += "\n\n" + "\n".join(result.sources[: self.features.max_sources])
        return Reply(text, reply_to=msg.message_id), result.cost_usd

    async def _image(self, msg: IncomingMessage, route: Route) -> tuple[Reply, float | None]:
        if not (self.features.images and self.provider.supports_images):
            return Reply(IMAGES_OFF, reply_to=msg.message_id), None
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
        )

    def help_text(self) -> str:
        word = self.persona.trigger_words[0]
        lines = [
            f'I\'m {self.persona.name}. Start a message with "{word}" or @mention me.',
            f"  {word}, what's the capital of Peru?",
        ]
        if self.features.images and self.provider.supports_images:
            lines.append(f"  {word} image a cat in a spacesuit")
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
