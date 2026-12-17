"""`kitbot mcp`: the tools an AI app uses to set up, tune, try, run and host Kit. Offline:
the model, the key checks and Render are fakes, and the client talks to the server in memory."""

import asyncio
import json
import os
import stat
from pathlib import Path

import httpx
import pytest
import yaml
from mcp.client import Client

from kitbot import hosting, mcp_server
from kitbot.config import load_config
from kitbot.envfile import read_env
from kitbot.mcp_server import TONES, KitControl, build_server, client_config
from kitbot.setup import Check

from .conftest import FakeProvider
from .test_dashboard import home, keep_environment, render_mock  # noqa: F401


@pytest.fixture
def fake(monkeypatch):
    provider = FakeProvider(replies=["sup"])
    monkeypatch.setattr("kitbot.dashboard.server.build_provider", lambda cfg: provider)
    return provider


def connect(control: KitControl | None = None) -> Client:
    """An MCP client talking to a fresh Kit server in memory. It must be opened and closed
    in the same task, so each test opens its own."""
    return Client(build_server(control=control))


async def call(client, tool: str, **arguments):
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


async def refused(client, tool: str, **arguments) -> str:
    result = await client.call_tool(tool, arguments)
    assert result.is_error
    return result.content[0].text


def saved(home) -> dict:  # noqa: F811
    path = home / "config.yaml"
    return (yaml.safe_load(path.read_text()) if path.exists() else None) or {}


async def test_every_tool_is_offered_and_reads_are_marked(home):  # noqa: F811
    async with connect() as kit:
        tools = {t.name: t for t in (await kit.list_tools()).tools}
        assert {
            "get_status",
            "get_settings",
            "update_settings",
            "set_name",
            "set_personality",
            "set_model",
            "list_models",
            "set_abilities",
            "set_limits",
            "allow_chat",
            "remove_chat",
            "set_api_key",
            "ask_bot",
            "start_bot",
            "stop_bot",
            "restart_bot",
            "bot_log",
            "open_dashboard",
            "ship_to_render",
            "render_deploy_status",
            "write_host_env_file",
        } <= set(tools)
        assert tools["get_status"].annotations.read_only_hint is True
        assert tools["ship_to_render"].annotations.destructive_hint is True


async def test_status_says_what_is_set_without_any_secret(home):  # noqa: F811
    async with connect() as kit:
        status = await call(kit, "get_status")
        assert status["name"] == "Elmo"
        assert status["trigger_word"] == "elmo"
        assert status["keys_set"]["XAI_API_KEY"] is True
        assert status["keys_set"]["TELEGRAM_BOT_TOKEN"] is False
        assert status["chat_apps"]["discord"]
        assert status["bot_running"] is False
        text = json.dumps(status)
        assert "test-key" not in text and "discord-test-token" not in text


async def test_settings_list_the_choices(home):  # noqa: F811
    async with connect() as kit:
        out = await call(kit, "get_settings")
        assert "{name}" in out["settings"]["personality"]["system_prompt"]
        assert "default" in out["personas"]
        assert "shorter" in out["tones"]


async def test_rename_goes_where_the_name_already_lives(home):  # noqa: F811
    async with connect() as kit:
        out = await call(kit, "set_name", name="Biscuit")
        assert out["settings"]["name"] == "Biscuit"
        assert read_env(home / ".env")["KITBOT_NAME"] == "Biscuit"
        assert "name" not in saved(home)


async def test_personality_tones_and_numbers_are_saved(home):  # noqa: F811
    async with connect() as kit:
        await call(kit, "set_personality", add_tones=["shorter", "sarcasm"], temperature=0.4)
        personality = saved(home)["personality"]
        assert personality["temperature"] == 0.4
        assert TONES["shorter"] in personality["system_prompt"]
        assert TONES["sarcasm"] in personality["system_prompt"]
        assert "{name}" in personality["system_prompt"]
        # Adding the same tone again doesn't repeat it.
        await call(kit, "set_personality", add_tones=["shorter"])
        assert saved(home)["personality"]["system_prompt"].count(TONES["shorter"]) == 1


async def test_switching_persona_takes_its_instructions(home):  # noqa: F811
    async with connect() as kit:
        await call(kit, "set_personality", persona="examples/trivia-host")
        config = saved(home)
        assert config["persona"] == "examples/trivia-host"
        assert "personality" not in config
        loaded = load_config()
        assert loaded["persona"] == "examples/trivia-host"
        status = await call(kit, "get_status")
        assert status["persona"] == "examples/trivia-host"


async def test_switching_persona_keeps_what_the_person_wrote(home):  # noqa: F811
    async with connect() as kit:
        await call(kit, "set_personality", instructions="You are {name}. Only speak in rhymes.")
        await call(kit, "set_personality", persona="examples/trivia-host")
        assert saved(home)["personality"]["system_prompt"].endswith("Only speak in rhymes.")


async def test_models_and_effort(home):  # noqa: F811
    async with connect() as kit:
        await call(kit, "set_model", chat_model="grok-test", reasoning_effort="low")
        assert saved(home)["provider"] == {"model": "grok-test", "reasoning_effort": "low"}
        await call(kit, "set_model", reasoning_effort="default")
        assert "reasoning_effort" not in saved(home)["provider"]
        await refused(kit, "set_model")


async def test_abilities_and_limits(home):  # noqa: F811
    async with connect() as kit:
        await call(kit, "set_abilities", videos=True, video_seconds=8, web_search=False)
        await call(kit, "set_limits", daily_spend_usd=5)
        config = load_config()
        assert config["features"]["videos"] is True
        assert config["features"]["web_search"] is False
        assert config["provider"]["video_seconds"] == 8
        assert config["limits"]["daily_spend_usd"] == 5


async def test_bad_settings_are_refused_and_nothing_is_written(home):  # noqa: F811
    async with connect() as kit:
        message = await refused(kit, "set_personality", temperature=7)
        assert "temperature" in message
        message = await refused(kit, "update_settings", changes={"provider": {"video_seconds": 99}})
        assert "video_seconds" in message
        assert not (home / "config.yaml").exists()


async def test_allowing_and_removing_chats(home):  # noqa: F811
    async with connect() as kit:
        out = await call(kit, "allow_chat", chat_id="discord:123")
        assert out["allowed_chats"] == ["discord:123"]
        assert (await call(kit, "allow_chat", chat_id="discord:123"))["already_allowed"]
        assert "anyone" in await refused(kit, "allow_chat", chat_id="*")
        out = await call(kit, "remove_chat", chat_id="discord:123")
        assert out["allowed_chats"] == []
        await refused(kit, "remove_chat", chat_id="discord:999")


async def test_a_key_is_checked_saved_and_never_echoed(home, monkeypatch):  # noqa: F811
    async with connect() as kit:

        async def telegram_ok(token, http):
            return Check(True, "connected to @kit_bot")

        monkeypatch.setattr("kitbot.setup.check_telegram", telegram_ok)
        out = await call(kit, "set_api_key", name="TELEGRAM_BOT_TOKEN", value="123:secret-value")
        assert out == {
            "saved": "TELEGRAM_BOT_TOKEN",
            "bot_restarted": False,
            "checked": True,
            "ok": True,
            "result": "connected to @kit_bot",
            "warnings": [],
        }
        assert read_env(home / ".env")["TELEGRAM_BOT_TOKEN"] == "123:secret-value"
        assert (await call(kit, "get_status"))["keys_set"]["TELEGRAM_BOT_TOKEN"] is True


async def test_a_rejected_key_is_not_saved(home, monkeypatch):  # noqa: F811
    async with connect() as kit:

        async def telegram_no(token, http):
            return Check(False, "Telegram rejected the token; copy it from @BotFather again")

        monkeypatch.setattr("kitbot.setup.check_telegram", telegram_no)
        message = await refused(kit, "set_api_key", name="TELEGRAM_BOT_TOKEN", value="bad")
        assert "rejected" in message and "bad" not in message.split(":", 1)[-1].split()
        assert "TELEGRAM_BOT_TOKEN" not in read_env(home / ".env")


async def test_only_keys_kit_uses_are_accepted(home):  # noqa: F811
    async with connect() as kit:
        assert "not a key Kit uses" in await refused(kit, "set_api_key", name="PATH", value="x")


async def test_ask_bot_answers_with_saved_settings(home, fake):  # noqa: F811
    async with connect() as kit:
        await call(kit, "set_personality", instructions="You are {name}. Answer in one word.")
        out = await call(kit, "ask_bot", message="hi")
        assert out["text"] == "sup"
        assert fake.requests[0].system.startswith("You are Elmo. Answer in one word.")


async def test_ask_bot_shows_and_saves_a_picture(fake, home):  # noqa: F811
    async with connect() as kit:
        result = await kit.call_tool("ask_bot", {"message": "draw a cat"})
        assert not result.is_error
        out = json.loads(result.content[0].text)
        assert fake.image_prompts == ["a cat"]
        assert result.content[1].type == "image"
        assert result.content[1].mime_type == "image/png"
        path = out["image_file"]
        assert path.startswith(str(home / "kitbot-images"))
        assert Path(path).read_bytes() == b"\x89PNG fake"


async def test_ask_bot_sends_a_picture_file(fake, home):  # noqa: F811
    async with connect() as kit:
        (home / "cat.png").write_bytes(b"\x89PNG cat")
        await call(kit, "ask_bot", message="what is this?", picture_path=str(home / "cat.png"))
        assert fake.requests[0].images[0].mime_type == "image/png"
        await refused(kit, "ask_bot", message="and this?", picture_path=str(home / "nope.png"))


async def test_the_bot_starts_and_its_log_is_read(home, monkeypatch):  # noqa: F811
    monkeypatch.delenv("DISCORD_BOT_TOKEN")
    monkeypatch.setattr(mcp_server, "START_WAIT_SECONDS", 0)
    control = KitControl()
    async with connect(control) as client:
        await call(client, "start_bot")
        for _ in range(150):
            if not control.dash.runner.running and control.dash.runner.exit_code is not None:
                break
            await asyncio.sleep(0.1)
        log = "\n".join((await call(client, "bot_log"))["log"])
        assert "No chat platform tokens" in log
        assert (await call(client, "stop_bot"))["bot_running"] is False


async def test_open_dashboard_serves_the_same_settings(home, monkeypatch):  # noqa: F811
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    async with connect() as client:
        out = await call(client, "open_dashboard")
        url = out["opened"]
        assert opened == [url]
        base, token = url.split("/#token=")
        await call(client, "set_name", name="Biscuit")
        async with httpx.AsyncClient() as http:
            state = (await http.get(f"{base}/api/state", headers={"X-Kit-Token": token})).json()
            assert state["settings"]["name"] == "Biscuit"
            assert (await http.get(f"{base}/api/state")).status_code == 401
        assert (await call(client, "open_dashboard"))["opened"] == url


async def test_ship_to_render_sends_settings_and_reports(home, monkeypatch):  # noqa: F811
    monkeypatch.setenv("RENDER_API_KEY", "rnd_test")
    calls = []
    real = hosting.Render
    monkeypatch.setattr(
        hosting,
        "Render",
        lambda key: real(key, render_mock(calls, statuses=("build_in_progress",))),
    )
    async with connect() as client:
        out = await call(client, "ship_to_render")
        assert out["service"] == "kitbot"
        assert "KITBOT_SETTINGS" in out["sent"] and "XAI_API_KEY" in out["sent"]
        assert "test-key" not in json.dumps(out)
        status = await call(client, "render_deploy_status")
        assert status["status"] == "build_in_progress"


async def test_ship_to_render_needs_a_key(home):  # noqa: F811
    async with connect() as kit:
        assert "RENDER_API_KEY" in await refused(kit, "ship_to_render")


async def test_env_file_for_other_hosts(home):  # noqa: F811
    async with connect() as kit:
        out = await call(kit, "write_host_env_file", path="kit.env")
        assert "XAI_API_KEY" in out["variables"]
        assert "test-key" not in json.dumps(out)
        assert stat.S_IMODE(os.stat(home / "kit.env").st_mode) == 0o600


def test_client_config_points_at_this_folder(tmp_path):
    entry = client_config(folder=tmp_path)
    assert entry["args"] == ["--directory", str(tmp_path.resolve()), "run", "kitbot", "mcp"]
    with_config = client_config(str(tmp_path / "my.yaml"), folder=tmp_path)
    assert with_config["args"][-3:] == ["--config", str((tmp_path / "my.yaml").resolve()), "mcp"]


def test_no_library_logs_request_urls(home):  # noqa: F811
    # Telegram's API URL holds the bot token, and AI apps keep MCP servers' logs on disk.
    import logging

    build_server()
    for name in ("httpx", "httpcore", "uvicorn"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING
