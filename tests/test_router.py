import pytest

from kitbot.core.persona import Persona, load_persona
from kitbot.core.router import CHAT, FORGET, HELP, IMAGE, Router

from .conftest import message


@pytest.fixture
def router() -> Router:
    return Router(load_persona("default"))


@pytest.mark.parametrize(
    "text, expected",
    [
        ("kit what's the weather", "what's the weather"),
        ("Kit, what's the weather?", "what's the weather?"),
        ("KIT: tell me a joke", "tell me a joke"),
        ("hey kit how are you", "how are you"),
        ("ok kit, summarize that", "summarize that"),
        ("@kit hello", "hello"),
        ("what do you think, kit?", "what do you think?"),
        ("thoughts on this, Kit", "thoughts on this"),
    ],
)
def test_trigger_word_starts_a_chat(router, text, expected):
    route = router.route(message(text))
    assert route is not None
    assert route.command == CHAT
    assert route.text == expected


@pytest.mark.parametrize(
    "text",
    [
        "I bought a new drum kit",
        "kitchen is a mess",
        "the starter kit, though",
        "kitty says hi",
        "just a normal message",
        "",
    ],
)
def test_other_messages_are_ignored(router, text):
    assert router.route(message(text)) is None


def test_trigger_anywhere_is_opt_in():
    persona = Persona("Kit", ("kit",), "x", trigger_anywhere=True)
    router = Router(persona)
    assert router.route(message("so what does kit think about pizza")).command == CHAT
    assert router.route(message("kitchen")) is None


def test_addressed_messages_need_no_trigger(router):
    route = router.route(message("what's 2+2", addressed=True))
    assert route.command == CHAT and route.text == "what's 2+2"
    assert router.route(message("hello", is_direct=True)).command == CHAT


def test_addressed_message_drops_leading_name(router):
    assert router.route(message("kit, hi there", addressed=True)).text == "hi there"


@pytest.mark.parametrize(
    "text, command, rest",
    [
        ("kit image a cat in a hat", IMAGE, "a cat in a hat"),
        ("kit draw: a red bicycle", IMAGE, "a red bicycle"),
        ("kit help", HELP, ""),
        ("kit, help?", HELP, ""),
        ("kit forget", FORGET, ""),
        ("kit reset", FORGET, ""),
        ("kit help me write a poem", CHAT, "help me write a poem"),
        ("kit image", CHAT, "image"),
        ("kit", CHAT, "hi"),
    ],
)
def test_commands(router, text, command, rest):
    route = router.route(message(text))
    assert (route.command, route.text) == (command, rest)


@pytest.mark.parametrize(
    "text, command, rest",
    [
        ("/ask why is the sky blue", CHAT, "why is the sky blue"),
        ("/ask@kit_test_bot why", CHAT, "why"),
        ("/image a lighthouse", IMAGE, "a lighthouse"),
        ("/image", HELP, ""),
        ("/kit tell me a joke", CHAT, "tell me a joke"),
        ("/help", HELP, ""),
        ("/forget", FORGET, ""),
    ],
)
def test_slash_commands(router, text, command, rest):
    route = router.route(message(text))
    assert (route.command, route.text) == (command, rest)


def test_unknown_slash_command_is_ignored(router):
    assert router.route(message("/weather london")) is None
    assert router.route(message("/weather london", addressed=True)).command == CHAT


def test_multiple_trigger_words():
    router = Router(Persona("Quizzy", ("quiz", "quizzy"), "x"))
    assert router.route(message("quizzy, a question about space")).text == "a question about space"
    assert router.route(message("quiz me")).text == "me"


@pytest.mark.parametrize(
    "text",
    [
        "Kit-Kat or Twix?",
        "Kit's flight lands at 6",
        "kit.com is down",
        "kitchen is closed",
        "the kit is in the car",
    ],
)
def test_lookalikes_never_trigger(router, text):
    assert router.route(message(text)) is None


@pytest.mark.parametrize(
    "text, command, rest",
    [
        ("kit draw up a plan for Friday", CHAT, "draw up a plan for Friday"),
        ("kit picture this: a beach", CHAT, "picture this: a beach"),
        ("kit picture of a beach", IMAGE, "a beach"),
        ("kit draw a red bicycle", IMAGE, "a red bicycle"),
        ("kit image\na cat", IMAGE, "a cat"),
        ("kit,what's up", CHAT, "what's up"),
        ("kit... you there", CHAT, "you there"),
    ],
)
def test_image_words_and_separators(router, text, command, rest):
    route = router.route(message(text))
    assert (route.command, route.text) == (command, rest)
