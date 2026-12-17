"""Decides whether a message is for the bot, and if so, what it asks for.

A message reaches the bot when one of these is true:

* the platform says it is addressed to the bot (an @mention, a reply, a direct message);
* it starts with a trigger word, optionally after a greeting: "kit, what's up", "hey kit ...";
* it ends with a trigger word after a comma: "what do you think, kit?";
* it is a slash command the bot knows: "/ask ...", "/image ...", "/kit ...".

Everything else returns ``None`` and never leaves the chat.

With a picture attached (or replied to), "kit edit ..." and "kit image ..." change that
picture, and "kit video ..." animates it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .message import IncomingMessage
from .persona import Persona

CHAT, IMAGE, EDIT, VIDEO, HELP, FORGET = "chat", "image", "edit", "video", "help", "forget"

IMAGE_WORDS = {"image", "img"}
EDIT_WORDS = {"edit"}  # only with a picture: "kit edit my essay" is a question
VIDEO_WORDS = {"video", "vid", "animate"}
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
# Asking in plain words: "make me a picture of a cat", "can you draw a cat?",
# "generate an image of a cat", "make a video of a cat surfing".
POLITE = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+|please\s+|pls\s+|plz\s+|now\s+)+", re.IGNORECASE
)
CREATE_VERBS = r"make|create|generate|draw|paint|render|design|produce|whip\s+up|cook\s+up"
SHARE_VERBS = r"show|send|give|get"
PICTURE_NOUNS = (
    r"image|picture|pic|photo|drawing|painting|illustration|artwork|sketch|portrait|render"
)
VIDEO_NOUNS = r"video|clip|animation|gif"
MEDIA_REQUEST = re.compile(
    rf"^(?P<verb>{CREATE_VERBS}|{SHARE_VERBS})\s+(?:me\s+|us\s+)?"
    r"(?:a\s+|an\s+|another\s+|one\s+|some\s+|the\s+)?(?:new\s+|quick\s+|little\s+)?"
    rf"(?P<noun>{PICTURE_NOUNS}|{VIDEO_NOUNS})s?\b"
    r"\s*(?P<link>of|showing|with|where|:)?\s*(?P<subject>.*)$",
    re.IGNORECASE | re.DOTALL,
)
SHARE = re.compile(rf"^(?:{SHARE_VERBS})$", re.IGNORECASE)
VIDEO_NOUN = re.compile(rf"^(?:{VIDEO_NOUNS})$", re.IGNORECASE)
HELP_PHRASES = {"help", "commands", "what can you do"}
FORGET_PHRASES = {"forget", "forget everything", "reset", "start over"}
SLASH_COMMANDS = {
    "ask": CHAT,
    "image": IMAGE,
    "draw": IMAGE,
    "edit": EDIT,
    "video": VIDEO,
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
                return self._command(SLASH_COMMANDS[cmd], rest, bool(msg.pictures))
            if cmd in self._trigger_words:
                return self._classify(rest, msg)
            if not (msg.addressed or msg.is_direct):
                return None

        if msg.addressed or msg.is_direct:
            return self._classify(self._strip_start(text) or text, msg)

        start = self._start.match(text)
        if start:
            return self._classify(text[start.end() :].lstrip(SEPARATORS), msg)

        end = self._end.search(text)
        if end:
            return self._classify(
                text[: end.start()].rstrip() + _trailing_mark(text[end.start() :]), msg
            )

        if self._trigger_anywhere and self._anywhere.search(text):
            return self._classify(text, msg)
        return None

    def _strip_start(self, text: str) -> str:
        start = self._start.match(text)
        return text[start.end() :].lstrip(SEPARATORS) if start else text

    def _classify(self, text: str, msg: IncomingMessage) -> Route:
        text = text.strip()
        lowered = text.lower().rstrip("?!. ")
        if lowered in HELP_PHRASES:
            return Route(HELP, "")
        if lowered in FORGET_PHRASES:
            return Route(FORGET, "")
        request = _media_request(text)
        if request:
            command, subject = request
            if command == VIDEO and (subject or msg.pictures):
                return Route(VIDEO, subject)
            if command == IMAGE and subject:
                return Route(EDIT if msg.pictures else IMAGE, subject)
        first, _, rest = text.partition(" ")
        first = first.lower().rstrip(":,")
        if first in VIDEO_WORDS and (rest.strip() or msg.pictures):
            return Route(VIDEO, rest.strip())
        if msg.pictures and first in EDIT_WORDS | IMAGE_WORDS and rest.strip():
            return Route(EDIT, rest.strip())
        prompt = _image_prompt(text)
        if prompt:
            return Route(EDIT if msg.pictures else IMAGE, prompt)
        return Route(CHAT, text or "hi")

    @staticmethod
    def _command(command: str, rest: str, has_pictures: bool = False) -> Route:
        if command == CHAT:
            return Route(CHAT, rest or "hi")
        if command == IMAGE and has_pictures and rest:
            return Route(EDIT, rest)
        if command in (IMAGE, EDIT) and not rest:
            return Route(HELP, "")
        if command == EDIT and not has_pictures:
            return Route(CHAT, f"edit {rest}")
        if command == VIDEO and not (rest or has_pictures):
            return Route(HELP, "")
        return Route(command, rest)


def _media_request(text: str) -> tuple[str, str] | None:
    """(IMAGE or VIDEO, subject) when the text asks in plain words for a picture or a video,
    such as "can you make me a picture of a cat?". Showing or sending only counts with "of"
    ("show me a picture of a cat"), so "send me the photo op details" stays a question."""
    text = POLITE.sub("", text.strip())
    match = MEDIA_REQUEST.match(text)
    if not match:
        return None
    if SHARE.match(match.group("verb")) and not match.group("link"):
        return None
    subject = match.group("subject").strip().rstrip("?!. ")
    subject = re.sub(r"[\s,]+(?:please|pls|plz|thanks|thank you)$", "", subject, flags=re.I)
    command = VIDEO if VIDEO_NOUN.match(match.group("noun")) else IMAGE
    return command, subject.strip()


def _image_prompt(text: str) -> str | None:
    """The image prompt if the text asks for an image ("image a cat", "draw a cat",
    "can you draw me a cat?", "picture of a cat"), else None."""
    text = POLITE.sub("", text.strip()).rstrip("?! ")
    parts = text.split(None, 1)
    if len(parts) < 2:
        return None
    first, rest = parts[0].lower().rstrip(":,"), parts[1].strip()
    if first in IMAGE_WORDS:
        return rest
    if first == "draw":
        next_word = rest.split(None, 1)[0].lower().rstrip(":,")
        if next_word in ("me", "us") and len(rest.split(None, 1)) > 1:
            rest = rest.split(None, 1)[1]
        return None if next_word in NOT_DRAWING else rest
    if first in PICTURE_WORDS:
        of, _, subject = rest.partition(" ")
        return subject.strip() or None if of.lower() == "of" else None
    return None


def _trailing_mark(tail: str) -> str:
    """Keep a question mark that followed the trigger word: "is it raining, kit?"."""
    return "?" if "?" in tail else ""
