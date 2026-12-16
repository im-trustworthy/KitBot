"""Decides whether a message is for the bot, and if so, what it asks for.

A message reaches the bot when one of these is true:

* the platform says it is addressed to the bot (an @mention, a reply, a direct message);
* it starts with a trigger word, optionally after a greeting: "kit, what's up", "hey kit ...";
* it ends with a trigger word after a comma: "what do you think, kit?";
* it is a slash command the bot knows: "/ask ...", "/image ...", "/kit ...".

Everything else returns ``None`` and never leaves the chat.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .message import IncomingMessage
from .persona import Persona

CHAT, IMAGE, HELP, FORGET = "chat", "image", "help", "forget"

IMAGE_WORDS = {"image", "img"}
PICTURE_WORDS = {"pic", "picture"}  # an image only as "picture of ..."
# "draw" asks for an image unless it starts a phrase like "draw up a plan".
NOT_DRAWING = {
    "up",
    "on",
    "upon",
    "out",
    "from",
    "back",
    "attention",
    "near",
    "closer",
    "conclusions",
    "straws",
    "lots",
}
HELP_PHRASES = {"help", "commands", "what can you do"}
FORGET_PHRASES = {"forget", "forget everything", "reset", "start over"}
SLASH_COMMANDS = {
    "ask": CHAT,
    "image": IMAGE,
    "draw": IMAGE,
    "help": HELP,
    "forget": FORGET,
    "reset": FORGET,
    "start": HELP,
}

GREETING = r"(?:(?:hey|hi|hello|yo|ok|okay|oi)[,!\s]+)?"
# After a trigger word: the end, a space, a comma, colon or semicolon, or end punctuation
# followed by a space or the end. So "kit, hi" and "kit?" count; "Kit's", "Kit-Kat" and
# "kit.com" don't.
AFTER_TRIGGER = r"(?=$|\s|[,:;]|[!?.]+(?:\s|$))"
SEPARATORS = " \t\n,:;!?.-"
SLASH_RE = re.compile(r"^/(?P<cmd>[A-Za-z0-9_]+)(?:@\S+)?(?:\s+(?P<rest>.*))?$", re.DOTALL)


@dataclass(frozen=True)
class Route:
    command: str
    text: str


class Router:
    def __init__(self, persona: Persona):
        words = "|".join(re.escape(w) for w in sorted(persona.trigger_words, key=len, reverse=True))
        self._start = re.compile(rf"^{GREETING}@?(?:{words}){AFTER_TRIGGER}", re.IGNORECASE)
        self._end = re.compile(rf",\s*@?(?:{words})\s*[?!.]*\s*$", re.IGNORECASE)
        self._anywhere = re.compile(rf"(?<![\w@'-])@?(?:{words}){AFTER_TRIGGER}", re.IGNORECASE)
        self._trigger_words = set(persona.trigger_words)
        self._trigger_anywhere = persona.trigger_anywhere

    def route(self, msg: IncomingMessage) -> Route | None:
        text = (msg.text or "").strip()

        slash = SLASH_RE.match(text)
        if slash:
            cmd = slash.group("cmd").lower()
            rest = (slash.group("rest") or "").strip()
            if cmd in SLASH_COMMANDS:
                return self._command(SLASH_COMMANDS[cmd], rest)
            if cmd in self._trigger_words:
                return self._classify(rest)
            if not (msg.addressed or msg.is_direct):
                return None

        if msg.addressed or msg.is_direct:
            return self._classify(self._strip_start(text) or text)

        start = self._start.match(text)
        if start:
            return self._classify(text[start.end() :].lstrip(SEPARATORS))

        end = self._end.search(text)
        if end:
            return self._classify(
                text[: end.start()].rstrip() + _trailing_mark(text[end.start() :])
            )

        if self._trigger_anywhere and self._anywhere.search(text):
            return self._classify(text)
        return None

    def _strip_start(self, text: str) -> str:
        start = self._start.match(text)
        return text[start.end() :].lstrip(SEPARATORS) if start else text

    def _classify(self, text: str) -> Route:
        text = text.strip()
        lowered = text.lower().rstrip("?!. ")
        if lowered in HELP_PHRASES:
            return Route(HELP, "")
        if lowered in FORGET_PHRASES:
            return Route(FORGET, "")
        prompt = _image_prompt(text)
        if prompt:
            return Route(IMAGE, prompt)
        return Route(CHAT, text or "hi")

    @staticmethod
    def _command(command: str, rest: str) -> Route:
        if command == CHAT:
            return Route(CHAT, rest or "hi")
        if command == IMAGE and not rest:
            return Route(HELP, "")
        return Route(command, rest)


def _image_prompt(text: str) -> str | None:
    """The image prompt if the text asks for an image ("image a cat", "draw a cat",
    "picture of a cat"), else None."""
    parts = text.split(None, 1)
    if len(parts) < 2:
        return None
    first, rest = parts[0].lower().rstrip(":,"), parts[1].strip()
    if first in IMAGE_WORDS:
        return rest
    if first == "draw":
        next_word = rest.split(None, 1)[0].lower().rstrip(":,")
        return None if next_word in NOT_DRAWING else rest
    if first in PICTURE_WORDS:
        of, _, subject = rest.partition(" ")
        return subject.strip() or None if of.lower() == "of" else None
    return None


def _trailing_mark(tail: str) -> str:
    """Keep a question mark that followed the trigger word: "is it raining, kit?"."""
    return "?" if "?" in tail else ""
