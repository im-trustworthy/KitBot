"""Seeing pictures, editing them, making videos, personality settings and KITBOT_SETTINGS."""

import asyncio
import base64
import json
import socket

import httpx
import pytest
import yaml

from kitbot.app import build_adapters, build_bot, configured_persona
from kitbot.config import ConfigError, encode_settings, load_config, parse_settings
from kitbot.core import bot as bot_module
from kitbot.core.bot import EDITS_OFF, NO_PICTURE, VIDEOS_OFF, Features
from kitbot.core.limits import Limits
from kitbot.core.message import Image
from kitbot.core.persona import PersonaError, load_persona
from kitbot.core.router import CHAT, EDIT, IMAGE, VIDEO, Router
from kitbot.providers.base import ChatRequest, Pricing, ProviderRefusal, Turn
from kitbot.providers.openai_compat import OpenAICompatProvider
from kitbot.providers.xai import XAIProvider

from .conftest import message, picture

JPEG = Image(data=b"\xff\xd8 jpeg", mime_type="image/jpeg")
JPEG_URI = "data:image/jpeg;base64," + base64.b64encode(JPEG.data).decode()


# Routing ---------------------------------------------------------------------------------


@pytest.fixture
def router():
    return Router(load_persona("default"))


@pytest.mark.parametrize(
    "text, command, prompt",
    [
        ("kit can you make me a picture of a cat in a hat?", IMAGE, "a cat in a hat"),
        ("kit draw me a fox", IMAGE, "a fox"),
        ("kit generate an image of a dog surfing please", IMAGE, "a dog surfing"),
        ("kit show me a picture of a lighthouse", IMAGE, "a lighthouse"),
        ("kit make a video of a cat surfing", VIDEO, "a cat surfing"),
        ("kit video a cat surfing", VIDEO, "a cat surfing"),
        ("/video a cat surfing", VIDEO, "a cat surfing"),
        ("kit make me a sandwich", CHAT, "make me a sandwich"),
        ("kit draw up a plan", CHAT, "draw up a plan"),
        ("kit send me the photo op details", CHAT, "send me the photo op details"),
        ("kit edit my essay", CHAT, "edit my essay"),
        ("kit video", CHAT, "video"),
    ],
)
def test_plain_words_route_to_the_right_model(router, text, command, prompt):
    route = router.route(message(text))
    assert (route.command, route.text) == (command, prompt)


@pytest.mark.parametrize(
    "text, command, prompt",
    [
        ("kit edit make it nighttime", EDIT, "make it nighttime"),
        ("kit image add a party hat", EDIT, "add a party hat"),
        ("kit draw a moustache on him", EDIT, "a moustache on him"),
        ("kit video", VIDEO, ""),
        ("kit animate this", VIDEO, "this"),
        ("kit what's in this picture?", CHAT, "what's in this picture?"),
        ("/edit make it blue", EDIT, "make it blue"),
    ],
)
def test_a_picture_turns_requests_into_edits_and_animations(router, text, command, prompt):
    route = router.route(message(text, pictures=(picture(),)))
    assert (route.command, route.text) == (command, prompt)


# Pictures in, pictures and videos out -------------------------------------------------------


async def test_pictures_are_not_downloaded_for_messages_not_for_the_bot(make_bot, provider):
    pic = picture()
    assert await make_bot().handle(message("nice photo", pictures=(pic,))) is None
    assert pic.fetched == []


async def test_pictures_are_not_downloaded_in_chats_off_the_allowlist(make_bot, provider):
    pic = picture()
    await make_bot().handle(message("kit what is this?", chat_id="-999", pictures=(pic,)))
    assert pic.fetched == [] and provider.requests == []


async def test_the_model_sees_pictures_sent_with_a_question(make_bot, provider):
    reply = await make_bot().handle(message("kit what is this?", pictures=(picture(),)))
    assert reply.text == "Hello from the fake."
    assert [i.data for i in provider.requests[0].images] == [JPEG.data]


async def test_seeing_pictures_can_be_turned_off(make_bot, provider):
    pic = picture()
    await make_bot(features=Features(see_images=False)).handle(
        message("kit what is this?", pictures=(pic,))
    )
    assert pic.fetched == [] and provider.requests[0].images == ()
    assert "can't see pictures" in provider.requests[0].system


async def test_edit_sends_the_picture_and_returns_the_new_one(make_bot, provider):
    bot = make_bot()
    reply = await bot.handle(message("kit edit make it night", pictures=(picture(),)))
    assert reply.image.data == b"\x89PNG edited"
    assert provider.edits[0][0] == "make it night"
    assert bot.limits.spent_today == pytest.approx(0.08)


async def test_edits_can_be_turned_off(make_bot, provider):
    reply = await make_bot(features=Features(image_edits=False)).handle(
        message("kit edit make it night", pictures=(picture(),))
    )
    assert reply.text == EDITS_OFF and provider.edits == []


async def test_an_unreadable_picture_is_explained(make_bot, provider):
    reply = await make_bot().handle(
        message("kit edit make it night", pictures=(picture(fail=True),))
    )
    assert reply.text == NO_PICTURE and provider.edits == []


async def test_videos_are_off_until_switched_on(make_bot, provider):
    reply = await make_bot().handle(message("kit video a cat surfing"))
    assert reply.text == VIDEOS_OFF and provider.videos == []


async def test_video_reply_and_cost(make_bot, provider):
    bot = make_bot(features=Features(videos=True))
    reply = await bot.handle(message("kit make a video of a cat surfing"))
    assert reply.video.data == b"fake mp4"
    assert provider.videos == [("a cat surfing", None)]
    assert bot.limits.spent_today == pytest.approx(0.48)


async def test_a_picture_becomes_the_first_frame(make_bot, provider):
    await make_bot(features=Features(videos=True)).handle(
        message("kit video", pictures=(picture(),))
    )
    assert provider.videos[0][1].data == JPEG.data


async def test_videos_respect_the_spend_cap(make_bot, provider):
    limits = Limits(allowed_chats=["telegram:-100"], daily_spend_usd=0.50)
    reply = await make_bot(limits=limits, features=Features(videos=True)).handle(
        message("kit video a cat surfing")
    )
    assert provider.videos == [] and "juice" in reply.text.lower()


async def test_typing_is_renewed_during_slow_replies(make_bot, provider, monkeypatch):
    monkeypatch.setattr(bot_module, "KEEP_WORKING_SECONDS", 0.01)
    calls = []

    async def working():
        calls.append(1)

    original = provider.video

    async def slow_video(prompt, image=None):
        await asyncio.sleep(0.05)
        return await original(prompt, image)

    provider.video = slow_video
    await make_bot(features=Features(videos=True)).handle(
        message("kit video a cat"), working=working
    )
    assert len(calls) >= 3


async def test_the_model_is_told_how_pictures_are_made(make_bot, provider):
    await make_bot().handle(message("kit can you draw?"))
    system = provider.requests[0].system
    assert '"kit image"' in system and "never say you can't make pictures" in system


async def test_help_lists_the_abilities_that_are_on(make_bot):
    text = (await make_bot(features=Features(videos=True)).handle(message("kit help"))).text
    assert "kit edit" in text and "kit video" in text


# Personality -----------------------------------------------------------------------------------


def test_personality_settings_change_the_persona(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text(
        "personality:\n  system_prompt: You are {name}, terse.\n  temperature: 0.3\n"
        "  top_p: 0.8\n  max_reply_chars: 200\n"
    )
    persona = configured_persona(load_config(environ={}))
    assert persona.prompt == "You are Kit, terse."
    assert (persona.temperature, persona.top_p, persona.max_reply_chars) == (0.3, 0.8, 200)


def test_empty_personality_keeps_the_persona():
    assert load_persona("default").tuned({"temperature": None}) == load_persona("default")


@pytest.mark.parametrize("bad", [{"top_p": 0}, {"top_p": 1.5}, {"temperature": 3}])
def test_personality_values_are_checked(bad):
    with pytest.raises(PersonaError):
        load_persona("default").tuned(bad)


async def test_top_p_reaches_the_provider(make_bot, provider):
    persona = load_persona("default").tuned({"top_p": 0.6})
    await make_bot(persona=persona).handle(message("kit hi"))
    assert provider.requests[0].top_p == 0.6


# KITBOT_SETTINGS ---------------------------------------------------------------------------


SETTINGS = {"name": "Pip", "personality": {"temperature": 0.4}, "features": {"videos": True}}


@pytest.mark.parametrize(
    "value",
    [
        yaml.safe_dump(SETTINGS),
        json.dumps(SETTINGS),
        encode_settings(SETTINGS),
    ],
)
def test_settings_env_var_takes_yaml_json_or_base64(tmp_path, monkeypatch, value):
    monkeypatch.chdir(tmp_path)
    config = load_config(environ={"KITBOT_SETTINGS": value})
    assert config["name"] == "Pip"
    assert config["personality"]["temperature"] == 0.4
    assert config["features"]["videos"] is True


def test_settings_env_var_beats_config_yaml_and_loses_to_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("name: Fromfile\nlimits:\n  daily_spend_usd: 1\n")
    config = load_config(
        environ={"KITBOT_SETTINGS": encode_settings(SETTINGS), "KITBOT_DAILY_SPEND_USD": "3"}
    )
    assert config["name"] == "Pip"
    assert config["limits"]["daily_spend_usd"] == 3


@pytest.mark.parametrize(
    "value, error",
    [
        ("nmae: Pip", "unknown setting"),
        ("!!!notbase64", "YAML, JSON or base64"),
        ("- a: 1\n- b: 2", "mapping"),
    ],
)
def test_bad_settings_env_var(value, error):
    with pytest.raises(ConfigError, match=error):
        parse_settings(value, "KITBOT_SETTINGS")


@pytest.mark.parametrize(
    "text, error",
    [
        ("provider:\n  reasoning_effort: extreme\n", "reasoning_effort"),
        ("provider:\n  video_seconds: 30\n", "video_seconds"),
        ("provider:\n  video_resolution: 4k\n", "video_resolution"),
        ("personality:\n  temperature: warm\n", "personality.temperature"),
        ("personality:\n  trigger_anywhere: maybe\n", "trigger_anywhere"),
    ],
)
def test_new_settings_are_checked(tmp_path, monkeypatch, text, error):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text(text)
    with pytest.raises(ConfigError, match=error):
        load_config(environ={})


# Providers --------------------------------------------------------------------------------


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url="https://api.test/v1", transport=httpx.MockTransport(handler))


XAI_REPLY = {
    "status": "completed",
    "output": [{"type": "message", "content": [{"type": "output_text", "text": "A cat."}]}],
    "usage": {"input_tokens": 900, "output_tokens": 3},
}


async def test_xai_sends_pictures_and_top_p():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=XAI_REPLY)

    provider = XAIProvider(model="m", client=mock_client(handler))
    request = ChatRequest("sys", [Turn("user", "Sam: what is this?")], top_p=0.7, images=(JPEG,))
    assert (await provider.chat(request)).text == "A cat."
    body = seen["body"]
    assert body["top_p"] == 0.7
    assert body["input"][-1]["content"] == [
        {"type": "input_text", "text": "Sam: what is this?"},
        {"type": "input_image", "image_url": JPEG_URI},
    ]


async def test_xai_leaves_out_top_p_when_unset():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=XAI_REPLY)

    await XAIProvider(model="m", client=mock_client(handler)).chat(
        ChatRequest("sys", [Turn("user", "hi")])
    )
    assert "top_p" not in seen["body"]
    assert seen["body"]["input"][-1]["content"] == "hi"


async def test_xai_edit_image():
    seen = {}

    def handler(req):
        seen["path"], seen["body"] = req.url.path, json.loads(req.content)
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(b"new").decode()}]})

    provider = XAIProvider(
        model="m",
        image_model="img",
        pricing=Pricing(usd_per_image=0.04),
        client=mock_client(handler),
    )
    result = await provider.edit_image("make it night", JPEG)
    assert seen["path"] == "/v1/images/edits"
    assert seen["body"] == {
        "model": "img",
        "prompt": "make it night",
        "image": {"url": JPEG_URI, "type": "image_url"},
    }
    assert result.image.data == b"new"
    assert result.cost_usd == pytest.approx(0.08)


def video_provider(handler, downloads=None, **kwargs) -> XAIProvider:
    return XAIProvider(
        model="m",
        video_model="vid",
        video_seconds=4,
        video_poll_seconds=0,
        pricing=Pricing(usd_per_video_second=0.05),
        client=mock_client(handler),
        download_transport=httpx.MockTransport(downloads or (lambda r: httpx.Response(404))),
        **kwargs,
    )


async def test_xai_video_waits_for_the_clip_and_downloads_it():
    polls = []
    started = {}

    def handler(req):
        if req.method == "POST":
            started.update(json.loads(req.content))
            return httpx.Response(200, json={"request_id": "r1"})
        polls.append(req.url.path)
        if len(polls) < 3:
            return httpx.Response(200, json={"status": "pending"})
        return httpx.Response(
            200,
            json={
                "status": "done",
                "video": {"url": "https://vidgen.test/r1.mp4", "duration": 4},
            },
        )

    def downloads(req):
        assert "authorization" not in req.headers
        return httpx.Response(200, content=b"mp4 bytes", headers={"content-type": "video/mp4"})

    result = await video_provider(handler, downloads).video("a cat surfing", JPEG)
    assert started == {
        "model": "vid",
        "duration": 4,
        "resolution": "480p",
        "prompt": "a cat surfing",
        "image": {"url": JPEG_URI},
    }
    assert polls == ["/v1/videos/r1"] * 3
    assert result.video.data == b"mp4 bytes"
    assert result.cost_usd == pytest.approx(0.20)


async def test_xai_video_that_fails_moderation_is_a_refusal():
    def handler(req):
        if req.method == "POST":
            return httpx.Response(200, json={"request_id": "r1"})
        return httpx.Response(200, json={"status": "failed", "error": {"code": "moderation"}})

    with pytest.raises(ProviderRefusal):
        await video_provider(handler).video("something not allowed")


async def test_xai_video_gives_up_after_its_timeout():
    def handler(req):
        if req.method == "POST":
            return httpx.Response(200, json={"request_id": "r1"})
        return httpx.Response(200, json={"status": "pending"})

    with pytest.raises(Exception, match="too long"):
        await video_provider(handler, video_timeout_seconds=0).video("a cat")


async def test_openai_compat_sends_pictures_and_top_p():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "A cat."}, "finish_reason": "stop"}]}
        )

    provider = OpenAICompatProvider(model="m", client=mock_client(handler))
    await provider.chat(ChatRequest("sys", [Turn("user", "what?")], top_p=0.9, images=(JPEG,)))
    assert seen["body"]["top_p"] == 0.9
    assert seen["body"]["messages"][-1]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": JPEG_URI},
    }


# Hosting -------------------------------------------------------------------------------------


@pytest.fixture
def unused_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def test_health_check_answers_on_the_hosts_port(tmp_path, monkeypatch, unused_port):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setenv("PORT", str(unused_port))
    config = load_config(environ={})
    bot = build_bot(config)
    adapters = build_adapters(config, bot, [])
    assert [a.platform for a in adapters] == ["health"]

    task = asyncio.create_task(adapters[0].run())
    try:
        for _ in range(50):
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", unused_port)
                break
            except OSError:
                await asyncio.sleep(0.02)
        writer.write(b"GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n")
        await writer.drain()
        answer = await reader.read()
        writer.close()
        assert answer.startswith(b"HTTP/1.1 200") and answer.endswith(b"ok")
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await bot.aclose()


def test_no_health_check_without_a_port_or_with_groupme(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.delenv("PORT", raising=False)
    config = load_config(environ={})
    bot = build_bot(config)
    assert build_adapters(config, bot, []) == []
