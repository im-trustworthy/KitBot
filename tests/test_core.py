from pathlib import Path

import pytest
import yaml

from kitbot.adapters.base import split_text
from kitbot.core.limits import Limits
from kitbot.core.memory import Exchange, Memory, SqliteMemory
from kitbot.core.persona import Persona, PersonaError, builtin_persona_names, load_persona
from kitbot.modules.music_links import MusicLinks

from .conftest import message

PERSONA_DIR = Path(__file__).parents[1] / "src" / "kitbot" / "personas"


def test_all_builtin_personas_load():
    names = builtin_persona_names()
    assert "default" in names
    for name in names:
        persona = load_persona(name)
        assert persona.trigger_words
        assert len(persona.system_prompt) > 50


def test_builtin_personas_have_a_comment_header():
    for path in PERSONA_DIR.rglob("*.yaml"):
        assert path.read_text().startswith("#"), f"{path.name} needs a header comment"


def test_persona_from_file(tmp_path):
    path = tmp_path / "mine.yaml"
    path.write_text(yaml.safe_dump({"name": "Pip", "system_prompt": "Be Pip."}))
    persona = load_persona(str(path))
    assert persona.name == "Pip"
    assert persona.trigger_words == ("pip",)


@pytest.mark.parametrize(
    "data, error",
    [
        ({"system_prompt": "x"}, "name"),
        ({"name": "A", "system_prompt": "x", "temperature": 3}, "temperature"),
        ({"name": "A", "system_prompt": "x", "max_reply_chars": 10}, "max_reply_chars"),
        ([1, 2], "mapping"),
    ],
)
def test_persona_validation(data, error):
    with pytest.raises(PersonaError, match=error):
        Persona.from_dict(data)


def test_unknown_persona_lists_builtins():
    with pytest.raises(PersonaError, match="default"):
        load_persona("does-not-exist")


def test_memory_keeps_last_n():
    memory = Memory(2)
    for i in range(3):
        memory.add("c", Exchange("Sam", f"q{i}", f"a{i}"))
    assert [e.user_text for e in memory.history("c")] == ["q1", "q2"]
    assert memory.history("other") == []
    memory.forget("c")
    assert memory.history("c") == []


def test_memory_off():
    memory = Memory(0)
    memory.add("c", Exchange("Sam", "q", "a"))
    assert memory.history("c") == []


def test_sqlite_memory_survives_reopen(tmp_path):
    path = tmp_path / "memory.db"
    memory = SqliteMemory(path, 2)
    for i in range(3):
        memory.add("c", Exchange("Sam", f"q{i}", f"a{i}"))
    reopened = SqliteMemory(path, 2)
    assert [e.user_text for e in reopened.history("c")] == ["q1", "q2"]
    reopened.forget("c")
    assert SqliteMemory(path, 2).history("c") == []


class Clock:
    def __init__(self, now: float = 1_800_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_rate_limit_window_slides():
    clock = Clock()
    limits = Limits(user_requests=2, per_seconds=60, clock=clock)
    assert limits.take_user_slot("u")
    assert limits.take_user_slot("u")
    assert not limits.take_user_slot("u")
    assert limits.seconds_until_slot("u") == 60
    clock.now += 61
    assert limits.take_user_slot("u")


def test_daily_cap_resets_at_utc_midnight():
    clock = Clock(1_800_000_000.0)
    limits = Limits(daily_spend_usd=1.0, clock=clock)
    limits.record_spend(1.2)
    assert not limits.budget_left()
    clock.now += 86_400
    assert limits.budget_left()
    assert limits.spent_today == 0


def test_zero_cap_means_no_cap():
    limits = Limits(daily_spend_usd=0)
    limits.record_spend(1000)
    assert limits.budget_left()


def test_allowlist():
    limits = Limits(allowed_chats=["telegram:-100", " slack:T1 "])
    assert limits.chat_allowed(message("x"))
    assert not limits.chat_allowed(message("x", chat_id="-200"))
    assert limits.chat_allowed(message("x", platform="slack", chat_id="C1", scope_ids=("T1",)))


@pytest.mark.parametrize(
    "text, found",
    [
        ("https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC", True),
        ("https://open.spotify.com/intl-de/track/4uLU6hMCjMI75M1A2tKUQC?si=x", True),
        ("https://music.apple.com/us/album/some-album/1440857781?i=1440857795", True),
        ("https://music.youtube.com/watch?v=dQw4w9WgXcQ", True),
        ("https://www.deezer.com/en/track/3135556", True),
        ("https://tidal.com/browse/track/77646169", True),
        ("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M", False),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", False),
        ("no links here", False),
    ],
)
async def test_music_link_detection(text, found):
    reply = await MusicLinks().handle(message(f"check this {text} out"))
    assert (reply is not None) == found
    if found:
        assert reply.text.startswith("Other services: https://song.link/https://")


async def test_music_links_dedupe_and_cap():
    link = "https://open.spotify.com/track/abc"
    others = " ".join(f"https://open.spotify.com/track/t{i}" for i in range(5))
    reply = await MusicLinks(max_links=3).handle(message(f"{link} {link} {others}"))
    assert reply.text.count("song.link") == 3


def test_split_text():
    assert split_text("", 10) == []
    assert split_text("short", 10) == ["short"]
    text = "para one is here.\n\npara two is here too."
    assert split_text(text, 25) == ["para one is here.", "para two is here too."]
    pieces = split_text("x" * 25, 10)
    assert pieces == ["x" * 10, "x" * 10, "x" * 5]
    long = "word " * 100
    assert all(len(p) <= 40 for p in split_text(long, 40))


def test_persona_can_be_renamed():
    persona = load_persona("default").renamed("  Big   Al ")
    assert persona.name == "Big Al"
    assert persona.trigger_words == ("big al",)
    assert persona.prompt.startswith("You are Big Al,")
    with pytest.raises(PersonaError):
        load_persona("default").renamed("<script>")
    with pytest.raises(PersonaError, match="2 to 32"):
        load_persona("default").renamed("n")


def test_limits_reserve_and_settle():
    limits = Limits(daily_spend_usd=0.15)
    held = [limits.reserve("chat") for _ in range(4)]
    assert held == [0.05, 0.05, 0.05, None]
    for amount in held[:3]:
        limits.settle(amount, "chat", 0.004)
    assert limits.spent_today == pytest.approx(0.012)
    assert limits.estimate("chat") == 0.004
    assert limits.reserve("chat") == 0.004


def test_sqlite_memory_keeps_the_newest_even_if_the_clock_steps_back(tmp_path, monkeypatch):
    path = tmp_path / "m.db"
    memory = SqliteMemory(path, max_turns=2)
    for i, at in enumerate([100.0, 50.0, 10.0]):
        monkeypatch.setattr("kitbot.core.memory.time.time", lambda at=at: at)
        memory.add("c", Exchange("Sam", f"q{i}", f"a{i}"))
    monkeypatch.undo()
    assert [e.user_text for e in memory.history("c")] == ["q1", "q2"]
    assert path.stat().st_mode & 0o777 == 0o600
