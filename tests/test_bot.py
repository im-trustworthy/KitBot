import asyncio
import logging

import pytest

from kitbot.core.bot import FAILED, IMAGES_OFF, OUT_OF_JUICE, REFUSED, Bot, Features, clip
from kitbot.core.limits import Limits
from kitbot.core.message import IncomingMessage, Reply
from kitbot.core.persona import load_persona
from kitbot.modules import MusicLinks
from kitbot.providers.base import ProviderError, ProviderRefusal

from .conftest import FakeProvider, message


async def test_triggered_message_gets_a_reply(make_bot, provider):
    bot = make_bot()
    reply = await bot.handle(message("kit, say hi"))
    assert reply.text == "Hello from the fake."
    assert reply.reply_to == "7"
    request = provider.requests[0]
    assert request.turns[-1].text == "Sam: say hi"
    assert "You are Kit" in request.system
    assert request.web_search and request.x_search


async def test_untriggered_message_never_reaches_the_provider(make_bot, provider):
    bot = make_bot()
    assert await bot.handle(message("just chatting about kits")) is None
    assert provider.requests == []


async def test_memory_carries_recent_exchanges(make_bot, provider):
    provider.replies = ["Paris.", "About 2.1 million."]
    bot = make_bot()
    await bot.handle(message("kit capital of France?"))
    await bot.handle(message("kit and its population?", user_name="Alex"))
    turns = provider.requests[1].turns
    assert [t.role for t in turns] == ["user", "assistant", "user"]
    assert turns[0].text == "Sam: capital of France?"
    assert turns[1].text == "Paris."
    assert turns[2].text == "Alex: and its population?"


async def test_forget_clears_memory(make_bot, provider):
    bot = make_bot()
    await bot.handle(message("kit remember me"))
    reply = await bot.handle(message("kit forget"))
    assert "forgotten" in reply.text
    await bot.handle(message("kit who am I"))
    assert len(provider.requests[-1].turns) == 1


async def test_chat_not_on_allowlist_is_told_once(make_bot, provider):
    bot = make_bot(limits=Limits(allowed_chats=[]))
    first = await bot.handle(message("kit hi"))
    assert "telegram:-100" in first.text and "KITBOT_ALLOWED_CHATS" in first.text
    assert await bot.handle(message("kit hi again")) is None
    assert provider.requests == []


async def test_scope_ids_can_be_allowlisted(make_bot, provider):
    bot = make_bot(limits=Limits(allowed_chats=["discord:999"]))
    msg = message("kit hi", platform="discord", chat_id="123", scope_ids=("999",))
    assert (await bot.handle(msg)).text == "Hello from the fake."


async def test_star_allows_every_chat(make_bot):
    bot = make_bot(limits=Limits(allowed_chats=["*"]))
    assert (await bot.handle(message("kit hi", chat_id="anything"))).text


async def test_console_is_always_allowed(make_bot):
    bot = make_bot(limits=Limits(allowed_chats=[]))
    msg = message("kit hi", platform="console", chat_id="local")
    assert (await bot.handle(msg)).text == "Hello from the fake."


async def test_rate_limit_replies_once_then_stays_quiet(make_bot, provider):
    bot = make_bot(limits=Limits(allowed_chats=["*"], user_requests=2, per_seconds=60))
    assert (await bot.handle(message("kit one"))).text
    assert (await bot.handle(message("kit two"))).text
    third = await bot.handle(message("kit three"))
    assert third.text.startswith("Easy there")
    assert await bot.handle(message("kit four")) is None
    assert len(provider.requests) == 2
    other_user = await bot.handle(message("kit hi", user_id="43"))
    assert other_user.text == "Hello from the fake."


async def test_daily_cap_says_out_of_juice(make_bot, provider):
    provider.cost = 1.5
    bot = make_bot(limits=Limits(allowed_chats=["*"], daily_spend_usd=2.0))
    await bot.handle(message("kit one"))
    await bot.handle(message("kit two"))
    reply = await bot.handle(message("kit three"))
    assert reply.text == OUT_OF_JUICE
    assert len(provider.requests) == 2


async def test_refusal_becomes_a_friendly_reply(make_bot, provider):
    provider.fail_with = ProviderRefusal("HTTP 400: content policy")
    bot = make_bot()
    assert (await bot.handle(message("kit something bad"))).text == REFUSED


async def test_provider_error_is_reported_without_details(make_bot, provider):
    provider.fail_with = ProviderError("HTTP 500")
    bot = make_bot()
    assert (await bot.handle(message("kit hi"))).text == FAILED


async def test_image_command(make_bot, provider):
    bot = make_bot()
    reply = await bot.handle(message("kit image a cat on a skateboard"))
    assert provider.image_prompts == ["a cat on a skateboard"]
    assert reply.image.data.startswith(b"\x89PNG")
    assert bot.limits.spent_today == 0.04


async def test_images_can_be_turned_off(make_bot, provider):
    bot = make_bot(features=Features(images=False))
    reply = await bot.handle(message("kit image a cat"))
    assert reply.text == IMAGES_OFF
    assert provider.image_prompts == []


async def test_search_toggle(make_bot, provider):
    bot = make_bot(features=Features(web_search=False, x_search=True))
    await bot.handle(message("kit news?"))
    assert not provider.requests[0].web_search
    assert provider.requests[0].x_search


async def test_sources_are_appended(make_bot):
    provider = FakeProvider(sources=("https://a.example", "https://b.example"))
    bot = make_bot(provider=provider, features=Features(max_sources=1))
    reply = await bot.handle(message("kit news?"))
    assert reply.text == "Hello from the fake.\n\nhttps://a.example"


async def test_long_replies_are_clipped(make_bot):
    provider = FakeProvider(replies=["word " * 400])
    bot = make_bot(provider=provider)
    reply = await bot.handle(message("kit ramble"))
    assert len(reply.text) <= bot.persona.max_reply_chars


async def test_working_callback_runs_only_for_model_calls(make_bot):
    calls = []

    async def working():
        calls.append(1)

    bot = make_bot()
    await bot.handle(message("kit help"), working=working)
    assert calls == []
    await bot.handle(message("kit hi"), working=working)
    assert calls == [1]


async def test_help_mentions_trigger_word(make_bot):
    reply = await make_bot().handle(message("kit help"))
    assert '"kit"' in reply.text and "image" in reply.text


async def test_message_content_is_not_logged_by_default(make_bot, caplog):
    caplog.set_level(logging.DEBUG, logger="kitbot")
    bot = make_bot()
    await bot.handle(message("kit my secret plans for saturday"))
    assert "secret plans" not in caplog.text
    assert "Hello from the fake" not in caplog.text


async def test_message_content_is_logged_when_asked(make_bot, caplog):
    caplog.set_level(logging.INFO, logger="kitbot")
    bot = make_bot(log_content=True)
    await bot.handle(message("kit my secret plans"))
    assert "secret plans" in caplog.text


async def test_modules_see_only_allowed_chats(provider):
    bot = Bot(
        load_persona("default"),
        provider,
        limits=Limits(allowed_chats=["telegram:-100"]),
        modules=[MusicLinks()],
    )
    link = "https://open.spotify.com/track/abc123"
    reply = await bot.handle(message(f"listen to this {link}"))
    assert reply.text == f"Other services: https://song.link/{link}"
    assert await bot.handle(message(link, chat_id="-200")) is None
    assert provider.requests == []


async def test_failing_module_does_not_break_the_bot(provider):
    class Broken(MusicLinks):
        async def handle(self, msg: IncomingMessage) -> Reply | None:
            raise RuntimeError("boom")

    bot = Bot(
        load_persona("default"), provider, limits=Limits(allowed_chats=["*"]), modules=[Broken()]
    )
    assert await bot.handle(message("https://open.spotify.com/track/abc")) is None


def test_clip_prefers_sentence_boundaries():
    text = "First sentence here. Second sentence is longer and keeps going on and on."
    assert clip(text, 30) == "First sentence here."
    assert clip(text, 45) == "First sentence here. Second sentence is…"
    assert clip("short", 40) == "short"
    assert clip("a" * 100, 50).endswith("…")


async def test_billed_refusals_count_against_the_cap(make_bot):
    limits = Limits(allowed_chats=["telegram:-100"], user_requests=0, daily_spend_usd=0.12)
    provider = FakeProvider(fail_with=ProviderRefusal("blocked", cost_usd=0.05))
    bot = make_bot(provider=provider, limits=limits)
    replies = [await bot.handle(message("kit, something rude")) for _ in range(4)]
    assert [r.text for r in replies] == [REFUSED, REFUSED, REFUSED, OUT_OF_JUICE]
    assert limits.spent_today == pytest.approx(0.15)


async def test_concurrent_requests_cannot_blow_through_the_cap(make_bot):
    class Slow(FakeProvider):
        async def chat(self, request):
            await asyncio.sleep(0.01)
            return await super().chat(request)

    limits = Limits(allowed_chats=["telegram:-100"], user_requests=0, daily_spend_usd=0.10)
    bot = make_bot(provider=Slow(cost=0.02), limits=limits)
    replies = await asyncio.gather(
        *(bot.handle(message("kit, hi", user_id=str(i))) for i in range(40))
    )
    assert any(r.text == OUT_OF_JUICE for r in replies)
    assert limits.spent_today <= 0.10


async def test_renamed_bot_answers_to_its_new_name(make_bot, provider):
    bot = make_bot(persona=load_persona("default").renamed("Jarvis"))
    assert await bot.handle(message("kit, hi")) is None
    reply = await bot.handle(message("jarvis, hi"))
    assert reply.text == "Hello from the fake."
    assert "You are Jarvis" in provider.requests[0].system
    assert "Kit" not in provider.requests[0].system


async def test_not_allowed_log_names_one_id_first(make_bot, caplog):
    caplog.set_level(logging.INFO, logger="kitbot")
    bot = make_bot()
    msg = message("kit hi", platform="discord", chat_id="555", scope_ids=("777",))
    await bot.handle(msg)
    assert "allowlist: discord:555 (or, to allow a wider scope instead: discord:777)" in caplog.text
