"""Kit's real Telegram code, end to end, against a stand-in Bot API server on this machine:
python-telegram-bot polls it over HTTP, Kit answers through it, and nothing leaves the
machine. It checks what the README's Telegram quickstart promises."""

import asyncio
import contextlib
import logging

import pytest

from kitbot.adapters.telegram import TelegramAdapter
from kitbot.app import describe
from kitbot.core.bot import Features
from kitbot.core.limits import Limits

from .conftest import FakeProvider
from .fake_telegram import BOT, GROUP, FakeTelegram


@pytest.fixture
async def telegram():
    fake = FakeTelegram()
    await fake.start()
    yield fake
    await fake.stop()


@contextlib.asynccontextmanager
async def kit_on(telegram, bot):
    adapter = TelegramAdapter(bot.handle, {"api_url": telegram.url}, token=telegram.token)
    task = asyncio.create_task(adapter.run())
    try:
        await telegram.wait_polling()
        yield adapter
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.fixture
def provider():
    return FakeProvider(replies=["hey there", "second", "third", "fourth"])


@pytest.fixture
def kit(make_bot, provider):
    return make_bot(
        limits=Limits(allowed_chats=[f"telegram:{GROUP}"]),
        features=Features(images=True, image_edits=True, see_images=True),
    )


async def test_it_connects_and_registers_its_commands(telegram, kit):
    async with kit_on(telegram, kit):
        methods = [c["method"] for c in telegram.calls]
        assert methods[:2] == ["getMe", "deleteWebhook"]
        await asyncio.sleep(0.2)
        commands = telegram.sent("setMyCommands")
        assert [c["command"] for c in commands[0]["commands"]] == [
            "ask",
            "image",
            "video",
            "forget",
            "help",
        ]


async def test_the_quickstart_first_message_says_how_to_allow_the_chat(telegram, make_bot, caplog):
    # A new install allows no chats yet: the log and a one-time reply name the chat for
    # `kitbot allow`, and the model is never called.
    caplog.set_level(logging.INFO, logger="kitbot")
    provider = FakeProvider(replies=["hi"])
    bot = make_bot(provider=provider, limits=Limits(allowed_chats=[]))
    async with kit_on(telegram, bot):
        telegram.say("kit hello", chat_id=-100555)
        [notice] = await telegram.wait_sent(1)
        telegram.say("kit hello??", chat_id=-100555)
        await asyncio.sleep(0.3)
    assert "ignoring chat not on the allowlist: telegram:-100555" in caplog.text
    assert notice["chat_id"] == -100555
    assert "uv run kitbot allow telegram:-100555" in notice["text"]
    assert len(telegram.sent()) == 1
    assert provider.requests == []


async def test_it_answers_kit_hello_in_an_allowed_group(telegram, kit, provider):
    async with kit_on(telegram, kit):
        said = telegram.say("kit hello")
        [reply] = await telegram.wait_sent(1)
    assert reply["method"] == "sendMessage"
    assert reply["chat_id"] == GROUP
    assert reply["text"] == "hey there"
    assert reply["reply_parameters"]["message_id"] == said["message_id"]
    assert telegram.sent("sendChatAction")[0]["action"] == "typing"
    assert provider.requests[0].turns[-1].text.endswith("hello")


async def test_messages_not_meant_for_it_never_leave(telegram, kit, provider):
    async with kit_on(telegram, kit):
        telegram.say("hello all, kit is great")
        telegram.say("who wants lunch")
        telegram.say("kit what's up")
        await telegram.wait_sent(1)
        await asyncio.sleep(0.2)
    assert len(telegram.sent()) == 1
    assert len(provider.requests) == 1


async def test_mentions_replies_and_commands(telegram, kit, provider):
    async with kit_on(telegram, kit):
        telegram.say(f"@{BOT['username']} what's up")
        await telegram.wait_sent(1)
        bot_message = telegram.sent()[0]
        reply_to = {
            "message_id": 1000,
            "date": 0,
            "chat": {"id": GROUP, "type": "supergroup"},
            "from": BOT,
            "text": bot_message["text"],
        }
        telegram.say("and then?", reply_to=reply_to)
        await telegram.wait_sent(2)
        telegram.say("/help@someone_elses_bot")
        telegram.say(f"/help@{BOT['username']}")
        await telegram.wait_sent(3)
        await asyncio.sleep(0.2)
    texts = [c["text"] for c in telegram.sent()]
    assert texts[:2] == ["hey there", "second"]
    assert len(texts) == 3 and "kit" in texts[2].lower()
    assert len(provider.requests) == 2


async def test_it_sends_a_picture(telegram, kit, provider):
    async with kit_on(telegram, kit):
        telegram.say("kit, draw me a cat in a hat")
        [photo] = await telegram.wait_sent(1, "sendPhoto")
    assert photo["chat_id"] == GROUP
    assert photo["photo"] == b"\x89PNG fake"
    assert provider.image_prompts == ["a cat in a hat"]


async def test_it_looks_at_a_photo_it_was_asked_about(telegram, kit, provider):
    async with kit_on(telegram, kit):
        photo = telegram.say(photo=b"\xff\xd8 a jpeg")
        telegram.say("kit what's in this?", reply_to=photo)
        await telegram.wait_sent(1)
    assert [c["method"] for c in telegram.calls if c["method"] == "getFile"] == ["getFile"]
    assert provider.requests[0].images[0].data == b"\xff\xd8 a jpeg"


async def test_a_photo_nobody_asked_about_is_never_downloaded(telegram, kit, provider):
    async with kit_on(telegram, kit):
        telegram.say("look at my dog", photo=b"\xff\xd8 dog")
        telegram.say("kit hi")
        await telegram.wait_sent(1)
        await asyncio.sleep(0.2)
    assert telegram.sent("getFile") == []
    assert provider.requests[0].images == ()


async def test_a_wrong_token_fails_to_start_and_stays_out_of_the_log(telegram, kit, monkeypatch):
    token = "999:not-the-right-token"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    adapter = TelegramAdapter(kit.handle, {"api_url": telegram.url}, token=token)
    with pytest.raises(Exception, match="rejected") as failed:
        await asyncio.wait_for(adapter.run(), 10)
    logged = describe(failed.value)
    assert token not in logged
    assert "<TELEGRAM_BOT_TOKEN>" in logged and "check the token in .env" in logged
