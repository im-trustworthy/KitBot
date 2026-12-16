import asyncio
import io
import stat

import httpx
import pytest
from dotenv import dotenv_values

from kitbot.app import main
from kitbot.config import load_config
from kitbot.core.persona import load_persona
from kitbot.envfile import add_allowed_chat, update_env
from kitbot.setup import (
    DISCORD_PERMISSIONS,
    Discovery,
    Wizard,
    check_discord,
    check_groupme,
    check_model_key,
    check_slack,
    check_telegram,
)

from .conftest import FakeProvider, message

KEY = "xai-secret-key-value"
TOKEN = "123456:telegram-secret-token"


def client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class SlowLines:
    """Typed lines that arrive a moment after they are asked for, so chat messages that are
    already on their way get there first."""

    def __init__(self, lines):
        self.items = list(lines)

    async def get(self):
        await asyncio.sleep(0.05)
        return self.items.pop(0) if self.items else None


class ScriptedUI:
    def __init__(self, answers=(), lines=()):
        self.answers = list(answers)
        self.keyboard = list(lines)
        self.out: list[str] = []

    def say(self, text=""):
        self.out.append(text)

    def ask(self, question, default=""):
        self.out.append(question)
        return self.answers.pop(0) or default

    def secret(self, question):
        self.out.append(question)
        return self.answers.pop(0)

    def lines(self):
        return SlowLines(self.keyboard)

    @property
    def text(self) -> str:
        return "\n".join(self.out)


class FakeAdapter:
    def __init__(self, handler, messages, replies):
        self.handler, self.messages, self.replies = handler, messages, replies

    async def run(self):
        for msg in self.messages:
            self.replies.append(await self.handler(msg))
        await asyncio.Event().wait()


def test_update_env_keeps_comments_and_drops_duplicates(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# keys\nXAI_API_KEY=old\nOTHER=1\nXAI_API_KEY=\n")
    update_env(env, {"XAI_API_KEY": "new", "KITBOT_NAME": "Big Al"})
    assert env.read_text() == '# keys\nXAI_API_KEY=new\nOTHER=1\nKITBOT_NAME="Big Al"\n'
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    update_env(env, {"ODD": 'a "quoted" \\ value'})
    assert dotenv_values(env)["ODD"] == 'a "quoted" \\ value'
    assert dotenv_values(env)["KITBOT_NAME"] == "Big Al"


def test_add_allowed_chat(tmp_path):
    env = tmp_path / ".env"
    env.write_text("KITBOT_ALLOWED_CHATS=\n")
    assert add_allowed_chat(env, "telegram:-1")
    assert not add_allowed_chat(env, "telegram:-1")
    assert add_allowed_chat(env, "slack:C1")
    assert env.read_text() == "KITBOT_ALLOWED_CHATS=telegram:-1,slack:C1\n"


async def test_model_key_check():
    def handler(req):
        if req.headers["authorization"] != f"Bearer {KEY}":
            return httpx.Response(401)
        return httpx.Response(200, json={"data": [{"id": "grok-4.3", "aliases": ["grok"]}]})

    good = await check_model_key({"kind": "xai", "model": "grok"}, KEY, client(handler))
    assert good.ok and not good.warnings
    old = await check_model_key({"kind": "xai", "model": "grok-1"}, KEY, client(handler))
    assert old.ok and "KITBOT_MODEL" in old.warnings[0] and "grok-4.3" in old.warnings[0]
    bad = await check_model_key({"kind": "xai", "model": "grok"}, "nope", client(handler))
    assert not bad.ok and "rejected" in bad.summary


async def test_telegram_check_spots_privacy_mode_and_never_shows_the_token():
    def handler(req):
        if TOKEN in str(req.url):
            me = {"username": "kit_test_bot", "can_join_groups": True}
            return httpx.Response(200, json={"ok": True, "result": me})
        return httpx.Response(401, json={"ok": False})

    check = await check_telegram(TOKEN, client(handler))
    assert check.ok and check.extra["privacy"] == "on"
    assert "/setprivacy" in check.warnings[0]
    assert not (await check_telegram("1:wrong", client(handler))).ok

    def offline(req):
        raise httpx.ConnectError(f"failed to reach {req.url}")

    down = await check_telegram(TOKEN, client(offline))
    assert not down.ok and TOKEN not in down.summary


async def test_discord_check_builds_the_invite_link_and_checks_the_intent():
    flags = {"value": 0}

    def handler(req):
        assert req.headers["authorization"] == "Bot dtoken"
        app = {"id": "42", "name": "Kit", "flags": flags["value"], "bot": {"username": "Kit"}}
        return httpx.Response(200, json=app)

    check = await check_discord("dtoken", client(handler))
    assert check.extra["invite"] == (
        "https://discord.com/oauth2/authorize?client_id=42&scope=bot&permissions=274878008320"
    )
    assert DISCORD_PERMISSIONS == 274878008320
    assert "Message Content Intent" in check.warnings[0]
    assert not (await check_discord("dtoken", client(handler), message_content=False)).warnings
    flags["value"] = 1 << 19
    assert not (await check_discord("dtoken", client(handler))).warnings


async def test_slack_check():
    def handler(req):
        token = req.headers["authorization"].removeprefix("Bearer ")
        if req.url.path.endswith("auth.test"):
            body = {"ok": token == "xoxb-1", "user": "kit", "team": "Acme", "error": "invalid_auth"}
        else:
            body = {"ok": token == "xapp-1", "url": "wss://x", "error": "invalid_auth"}
        return httpx.Response(200, json=body)

    good = await check_slack("xoxb-1", "xapp-1", client(handler))
    assert good.ok and good.summary == "connected to @kit in Acme"
    assert "xoxb-" in (await check_slack("xapp-1", "xoxb-1", client(handler))).summary
    bad = await check_slack("xoxb-1", "xapp-2", client(handler))
    assert not bad.ok and "app token" in bad.summary


async def test_groupme_check_compares_the_callback_url():
    def handler(req):
        assert req.headers["x-access-token"] == "gm-token"
        bot = {"bot_id": "b1", "name": "Kit", "group_name": "Family", "callback_url": "https://old"}
        return httpx.Response(200, json={"response": [bot]})

    check = await check_groupme("b1", "gm-token", "s" * 24, client(handler))
    assert check.ok and check.summary == "found bot Kit in Family"
    assert "Callback URL" in check.warnings[0]
    assert not (await check_groupme("b2", "gm-token", "s" * 24, client(handler))).ok
    assert (await check_groupme("b2", "", "s" * 24, client(handler))).ok


def services(req):
    if req.url.host == "api.x.ai":
        return httpx.Response(200, json={"data": [{"id": "grok-4.3"}]})
    if req.url.host == "api.telegram.org":
        me = {"username": "jarvis_bot", "can_read_all_group_messages": True}
        return httpx.Response(200, json={"ok": True, "result": me})
    raise AssertionError(f"unexpected request to {req.url.host}")


async def test_wizard_end_to_end(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env.example").write_text(
        "# Copy to .env\nXAI_API_KEY=\nKITBOT_NAME=\nTELEGRAM_BOT_TOKEN=\nKITBOT_ALLOWED_CHATS=\n"
    )
    provider = FakeProvider(replies=["Hi there!"])
    replies = []
    hellos = [message("hello everyone"), message("jarvis hello"), message("jarvis, hello again")]
    ui = ScriptedUI(
        answers=[
            "",  # personality: keep default
            "Jarvis",  # name
            KEY,  # model key
            "",  # send a test message: yes
            "telegram",  # chat apps
            TOKEN,  # telegram token
            "5",  # spending cap
            "",  # start now: yes
        ],
        lines=["y", ""],  # switch on in the chat that said hello, then done
    )
    environ: dict[str, str] = {}
    wizard = Wizard(
        ui,
        env_path=tmp_path / ".env",
        environ=environ,
        http=client(services),
        provider_factory=lambda cfg: provider,
        make_adapter=lambda name, handler, settings: FakeAdapter(handler, hellos, replies),
    )
    assert await wizard.run() == 0

    saved = dotenv_values(tmp_path / ".env")
    assert saved["KITBOT_NAME"] == "Jarvis"
    assert saved["XAI_API_KEY"] == KEY
    assert saved["TELEGRAM_BOT_TOKEN"] == TOKEN
    assert saved["KITBOT_DAILY_SPEND_USD"] == "5"
    assert saved["KITBOT_ALLOWED_CHATS"] == "telegram:-100"
    assert (tmp_path / ".env").read_text().startswith("# Copy to .env\n")

    assert replies[0] is None  # not addressed to the bot: dropped unread
    assert replies[1].text.startswith("Hi! Finish setup")
    assert replies[2] is None  # same chat again: asked about once
    assert "You are Jarvis" in provider.requests[0].system
    assert "Jarvis> Hi there!" in ui.text
    assert "Switched on in telegram:-100" in ui.text
    assert KEY not in ui.text and TOKEN not in ui.text
    assert ui.answers == []


async def test_wizard_keeps_working_values_without_asking_for_them(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"XAI_API_KEY={KEY}\nTELEGRAM_BOT_TOKEN={TOKEN}\n")
    environ = {"XAI_API_KEY": KEY, "TELEGRAM_BOT_TOKEN": TOKEN}
    ui = ScriptedUI(answers=["", "", "n", "", "", "n"])
    wizard = Wizard(ui, env_path=env, environ=environ, http=client(services))
    assert await wizard.run() == 0
    assert "Paste" not in ui.text
    assert "kitbot allow <id>" in ui.text
    assert env.read_text() == f"XAI_API_KEY={KEY}\nTELEGRAM_BOT_TOKEN={TOKEN}\n"


async def test_discovery_can_switch_on_a_whole_server(tmp_path):
    env = tmp_path / ".env"
    env.write_text("")
    msg = message("kit hello", platform="discord", chat_id="555", scope_ids=("777",))
    replies = []
    ui = ScriptedUI(lines=["s", ""])
    found = Discovery(
        load_config(environ={}),
        load_persona("default"),
        ui,
        env,
        make_adapter=lambda name, handler, settings: FakeAdapter(handler, [msg], replies),
    )
    assert await found.run(["discord"]) == ["discord:777"]
    assert dotenv_values(env)["KITBOT_ALLOWED_CHATS"] == "discord:777"
    assert "the whole server discord:777" in ui.text


async def test_discovery_leaves_allowed_chats_alone(tmp_path):
    env = tmp_path / ".env"
    env.write_text("KITBOT_ALLOWED_CHATS=telegram:-100\n")
    replies = []
    found = Discovery(
        load_config(environ={"KITBOT_ALLOWED_CHATS": "telegram:-100"}),
        load_persona("default"),
        ScriptedUI(lines=[""]),
        env,
        make_adapter=lambda n, h, s: FakeAdapter(h, [message("kit hello")], replies),
    )
    assert await found.run(["telegram"]) == []
    assert replies[0].text.startswith("I'm already switched on")


async def test_discovery_reports_a_chat_app_that_fails(tmp_path):
    class Broken:
        async def run(self):
            raise RuntimeError("boom")

    ui = ScriptedUI()
    found = Discovery(
        load_config(environ={}),
        load_persona("default"),
        ui,
        tmp_path / ".env",
        make_adapter=lambda *args: Broken(),
    )
    assert await found.run(["telegram"]) == []
    assert "telegram stopped: RuntimeError: boom" in ui.text


def test_setup_needs_a_terminal(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert main(["setup"]) == 2
    assert "run it yourself in a terminal" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["", "Kit"])
async def test_wizard_keeps_the_default_name_out_of_env(tmp_path, name):
    env = tmp_path / ".env"
    env.write_text(f"XAI_API_KEY={KEY}\n")
    # personality, name, no test message, Telegram, no token yet (Enter twice), keep the cap
    ui = ScriptedUI(answers=["", name, "n", "", "", "", ""])
    wizard = Wizard(ui, env_path=env, environ={"XAI_API_KEY": KEY}, http=client(services))
    await wizard.run()
    assert ui.answers == []
    assert "KITBOT_NAME" not in env.read_text()


async def test_one_empty_enter_does_not_skip_a_token(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"XAI_API_KEY={KEY}\n")
    # personality, name, no test message, Telegram, Enter by accident, then the token,
    # keep the cap, don't start now
    ui = ScriptedUI(answers=["", "", "n", "telegram", "", TOKEN, "", "n"])
    wizard = Wizard(ui, env_path=env, environ={"XAI_API_KEY": KEY}, http=client(services))
    assert await wizard.run() == 0
    assert "Nothing was pasted" in ui.text
    assert dotenv_values(env)["TELEGRAM_BOT_TOKEN"] == TOKEN
    assert ui.answers == []


async def test_a_yes_or_no_answer_is_not_taken_as_the_name(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"XAI_API_KEY={KEY}\nKITBOT_NAME=Elmo\n")
    environ = {"XAI_API_KEY": KEY, "KITBOT_NAME": "Elmo"}
    # personality, "n" meant for a later question, then Enter to keep Elmo, no test message,
    # Telegram, no token (Enter twice), keep the cap
    ui = ScriptedUI(answers=["", "n", "", "n", "", "", "", ""])
    wizard = Wizard(ui, env_path=env, environ=environ, http=client(services))
    assert await wizard.run() == 0
    assert "yes-or-no question" in ui.text
    assert dotenv_values(env)["KITBOT_NAME"] == "Elmo"
    assert ui.answers == []
