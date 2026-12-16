"""`kitbot setup`: a few questions in the terminal, and the bot is ready.

The wizard saves each answer to .env as it goes, checks every key with the service that
issued it, and can start the bot so people say hello in their group and the wizard switches
it on there. Secrets are read without echo and never printed. The one exception is GroupMe's
callback URL, which the person has to paste into GroupMe and which contains its secret.
"""

from __future__ import annotations

import asyncio
import getpass
import os
import secrets
import shutil
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .adapters import build_adapter
from .app import configured_persona, describe, redact, setup_logging
from .config import ConfigError, load_config, platform_status
from .core.message import IncomingMessage, Reply
from .core.persona import Persona, PersonaError, builtin_persona_names, load_persona
from .core.router import Router
from .envfile import ENV_FILE, add_allowed_chat, update_env
from .providers import ChatRequest, ProviderError, Turn, build_provider

XAI_BASE_URL = "https://api.x.ai/v1"
DISCORD_API = "https://discord.com/api/v10"
# Discord sets one of these application flags when Message Content Intent is turned on: the
# first for verified apps, the second for everyone else.
MESSAGE_CONTENT_FLAGS = (1 << 18) | (1 << 19)
# View Channels, Send Messages, Attach Files, Read Message History, Send Messages in Threads.
DISCORD_PERMISSIONS = sum(1 << bit for bit in (10, 11, 15, 16, 38))
SCOPE_WORD = {"discord": "server", "slack": "workspace"}
MIN_GROUPME_SECRET = 16
APPS = ("telegram", "discord", "slack", "groupme")


@dataclass
class Check:
    """The outcome of checking one key with its service. Never holds the key itself."""

    ok: bool
    summary: str
    warnings: list[str] = field(default_factory=list)
    extra: dict[str, str] = field(default_factory=dict)


def _unreachable(service: str, exc: Exception) -> Check:
    # Only the exception's type: its text can include the request URL, and Telegram's URL
    # contains the bot token.
    return Check(False, f"couldn't reach {service} ({type(exc).__name__}); check your connection")


def _json(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


async def check_model_key(provider: dict, key: str, http: httpx.AsyncClient) -> Check:
    """Listing models is free, proves the key, and shows whether the configured model exists."""
    kind = provider.get("kind", "xai")
    base = provider.get("base_url") or (XAI_BASE_URL if kind == "xai" else None)
    if not base:
        return Check(False, "provider.base_url is required for openai_compat")
    try:
        r = await http.get(f"{base.rstrip('/')}/models", headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError as exc:
        return _unreachable(base, exc)
    if r.status_code in (401, 403):
        return Check(False, f"the key was rejected (HTTP {r.status_code}); copy it again")
    if r.status_code >= 400:
        return Check(False, f"the model service answered HTTP {r.status_code}")
    ids: set[str] = set()
    for model in _json(r).get("data") or []:
        if isinstance(model, dict):
            ids.add(str(model.get("id")))
            ids.update(str(a) for a in model.get("aliases") or [])
    check = Check(True, "the key is valid")
    wanted = provider.get("model")
    if ids and wanted not in ids:
        some = ", ".join(sorted(ids)[:6])
        check.warnings.append(
            f"model {wanted} isn't available to this key. Set KITBOT_MODEL in .env to one "
            f"that is (this key can use: {some})."
        )
    return check


async def check_telegram(token: str, http: httpx.AsyncClient) -> Check:
    try:
        r = await http.get(f"https://api.telegram.org/bot{token}/getMe")
    except httpx.HTTPError as exc:
        return _unreachable("Telegram", exc)
    body = _json(r)
    if r.status_code != 200 or not body.get("ok"):
        return Check(False, "Telegram rejected the token; copy it from @BotFather again")
    me = body.get("result") or {}
    name = me.get("username") or me.get("first_name") or "your bot"
    check = Check(True, f"connected to @{name}", extra={"username": name})
    if not me.get("can_read_all_group_messages"):
        check.extra["privacy"] = "on"
        check.warnings.append(
            f"privacy mode is on, so @{name} only sees messages that @mention it. Send "
            f"/setprivacy to @BotFather, pick @{name}, and choose Disable. If the bot is "
            "already in a group, remove it and add it again afterwards."
        )
    if me.get("can_join_groups") is False:
        check.warnings.append(
            f"@{name} can't be added to groups. Send /setjoingroups to @BotFather, pick it, "
            "and choose Enable."
        )
    return check


async def check_discord(token: str, http: httpx.AsyncClient, message_content: bool = True) -> Check:
    try:
        r = await http.get(
            f"{DISCORD_API}/applications/@me", headers={"Authorization": f"Bot {token}"}
        )
    except httpx.HTTPError as exc:
        return _unreachable("Discord", exc)
    if r.status_code == 401:
        return Check(
            False, "Discord rejected the token; on the Bot page, choose Reset Token and copy it"
        )
    if r.status_code >= 400:
        return Check(False, f"Discord answered HTTP {r.status_code}")
    app = _json(r)
    name = (app.get("bot") or {}).get("username") or app.get("name") or "your bot"
    check = Check(True, f"connected to {name}")
    if app.get("id"):
        check.extra["invite"] = (
            f"https://discord.com/oauth2/authorize?client_id={app['id']}"
            f"&scope=bot&permissions={DISCORD_PERMISSIONS}"
        )
    if message_content and not int(app.get("flags") or 0) & MESSAGE_CONTENT_FLAGS:
        check.warnings.append(
            "Message Content Intent is off, so the bot can't start. In the Developer Portal, "
            "open Bot, turn on Message Content Intent, and choose Save Changes."
        )
    return check


async def check_slack(bot_token: str, app_token: str, http: httpx.AsyncClient) -> Check:
    if not bot_token.startswith("xoxb-"):
        return Check(False, "the bot token should start with xoxb- (OAuth & Permissions page)")
    if not app_token.startswith("xapp-"):
        return Check(
            False, "the app token should start with xapp- (Basic Information, App-Level Tokens)"
        )
    try:
        auth = await http.post(
            "https://slack.com/api/auth.test", headers={"Authorization": f"Bearer {bot_token}"}
        )
        conn = await http.post(
            "https://slack.com/api/apps.connections.open",
            headers={"Authorization": f"Bearer {app_token}"},
        )
    except httpx.HTTPError as exc:
        return _unreachable("Slack", exc)
    a, c = _json(auth), _json(conn)
    if not a.get("ok"):
        return Check(
            False,
            f"Slack rejected the bot token ({a.get('error', auth.status_code)}); "
            "reinstall the app and copy it again",
        )
    if not c.get("ok"):
        return Check(
            False,
            f"Slack rejected the app token ({c.get('error', conn.status_code)}); it needs the "
            "connections:write scope, and Socket Mode must be on",
        )
    return Check(True, f"connected to @{a.get('user', 'your bot')} in {a.get('team', 'Slack')}")


async def check_groupme(
    bot_id: str, access_token: str, secret: str, http: httpx.AsyncClient
) -> Check:
    if not access_token:
        return Check(True, "bot ID saved (add an access token to have it checked)")
    try:
        r = await http.get(
            "https://api.groupme.com/v3/bots", headers={"X-Access-Token": access_token}
        )
    except httpx.HTTPError as exc:
        return _unreachable("GroupMe", exc)
    if r.status_code == 401:
        return Check(False, "GroupMe rejected the access token; copy it again")
    if r.status_code >= 400:
        return Check(False, f"GroupMe answered HTTP {r.status_code}")
    bots = [b for b in _json(r).get("response") or [] if isinstance(b, dict)]
    bot = next((b for b in bots if str(b.get("bot_id")) == bot_id), None)
    if bot is None:
        return Check(False, "no bot with that ID on this GroupMe account; copy the Bot ID again")
    check = Check(True, f"found bot {bot.get('name')} in {bot.get('group_name')}")
    if not str(bot.get("callback_url") or "").rstrip("/").endswith(f"/groupme/{secret}"):
        check.warnings.append(
            "the GroupMe bot's Callback URL doesn't point to this Kit yet. Set it at "
            "dev.groupme.com to <public address>/groupme/<GROUPME_CALLBACK_SECRET from .env>."
        )
    return check


class Terminal:
    """Questions and answers in this terminal."""

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def ask(self, question: str, default: str = "") -> str:
        hint = f" [{default}]" if default else ""
        return input(f"{question}{hint}: ").strip() or default

    def secret(self, question: str) -> str:
        return getpass.getpass(f"{question}: ").strip()

    def lines(self) -> asyncio.Queue[str | None]:
        """Lines typed from now on, for when the wizard waits on chats and the keyboard."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | None] = asyncio.Queue()

        def read() -> None:
            for line in sys.stdin:
                loop.call_soon_threadsafe(queue.put_nowait, line.rstrip("\n"))
            loop.call_soon_threadsafe(queue.put_nowait, None)

        threading.Thread(target=read, name="setup-stdin", daemon=True).start()
        return queue


def yes(ui, question: str, default: bool = True) -> bool:
    while True:
        answer = ui.ask(f"{question} ({'Y/n' if default else 'y/N'})").strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        ui.say("Please answer y or n.")


class Discovery:
    """Runs the chat apps without the model: a hello in a chat that isn't switched on yet
    is shown in the terminal, and the person decides whether to switch the bot on there.
    Messages that don't call the bot are dropped unread, as when the bot runs for real."""

    def __init__(self, config: dict, persona: Persona, ui, env_path: Path, make_adapter=None):
        self.config = config
        self.persona = persona
        self.ui = ui
        self.env_path = env_path
        self.make_adapter = make_adapter or build_adapter
        self.router = Router(persona)
        self.allowed = set(config["limits"].get("allowed_chats") or [])
        self.found: asyncio.Queue[IncomingMessage] = asyncio.Queue()
        self.seen: set[str] = set()
        self.lines = None
        self._line: asyncio.Future | None = None

    async def handle(self, msg: IncomingMessage, working=None) -> Reply | None:
        if self.router.route(msg) is None or msg.chat_key in self.seen:
            return None
        self.seen.add(msg.chat_key)
        if "*" in self.allowed or self.allowed & set(msg.allowlist_keys()):
            return Reply(
                "I'm already switched on here. I'll answer once setup is done and I'm running.",
                reply_to=msg.message_id,
            )
        self.found.put_nowait(msg)
        return Reply(
            "Hi! Finish setup in the terminal to switch me on here.", reply_to=msg.message_id
        )

    def _next_line(self) -> asyncio.Future:
        if self._line is None:
            self._line = asyncio.ensure_future(self.lines.get())
        return self._line

    async def read_line(self) -> str | None:
        try:
            return await self._next_line()
        finally:
            self._line = None

    async def run(self, names: list[str]) -> list[str]:
        ui, name = self.ui, self.persona.name
        tasks: dict[asyncio.Task, str] = {}
        for app in names:
            try:
                adapter = self.make_adapter(
                    app, self.handle, self.config["platforms"].get(app) or {}
                )
            except (KeyError, ValueError) as exc:
                ui.say(f"  {app} can't start: {redact(str(exc))}")
                continue
            tasks[asyncio.create_task(adapter.run(), name=app)] = app
        if not tasks:
            return []
        word = self.persona.trigger_words[0]
        ui.say(f"{name} is connecting to {', '.join(tasks.values())}.")
        ui.say(f'In each group or channel you want it in, say "{word} hello".')
        ui.say("Press Enter here when you're done.")
        self.lines = ui.lines()
        added: list[str] = []
        alive = set(tasks)
        waiting_msg: asyncio.Future | None = None
        try:
            while alive:
                waiting_msg = waiting_msg or asyncio.ensure_future(self.found.get())
                line = self._next_line()
                done, _ = await asyncio.wait(
                    {waiting_msg, line, *alive}, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done & alive:
                    alive.discard(task)
                    exc = None if task.cancelled() else task.exception()
                    reason = describe(exc) if exc else "it disconnected"
                    ui.say(f"  {tasks[task]} stopped: {reason}")
                if waiting_msg in done:
                    msg, waiting_msg = waiting_msg.result(), None
                    key = await self.ask_about(msg)
                    if key is None:
                        break
                    if key:
                        add_allowed_chat(self.env_path, key)
                        self.allowed.add(key)
                        added.append(key)
                        ui.say(f"  Switched on in {key}.")
                    else:
                        ui.say("  Left it off there.")
                    ui.say("Say hello somewhere else, or press Enter when you're done.")
                elif line in done:
                    text = await self.read_line()
                    if text is None or not text.strip():
                        break
                    ui.say("Press Enter when you're done.")
            if not alive:
                ui.say("No chat app is connected, so setup can't listen for hellos.")
        finally:
            for pending in (waiting_msg, self._line):
                if pending is not None:
                    pending.cancel()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return added

    async def ask_about(self, msg: IncomingMessage) -> str | None:
        """The chat ID to allow, "" to leave the chat off, or None if input has ended."""
        keys = msg.allowlist_keys()
        who = msg.user_name or "Someone"
        scope = SCOPE_WORD.get(msg.platform) if len(keys) > 1 else None
        while True:
            if scope:
                self.ui.say(
                    f"{who} said hello in {keys[0]}. Switch {self.persona.name} on in just this "
                    f"channel (c), the whole {scope} {keys[1]} (s), or not there (n)? (C/s/n)"
                )
            else:
                self.ui.say(
                    f"{who} said hello in {keys[0]}. Switch {self.persona.name} on there? (Y/n)"
                )
            answer = await self.read_line()
            if answer is None:
                return None
            answer = answer.strip().lower()
            if answer in ("n", "no"):
                return ""
            if not answer or answer in ("y", "yes", "c"):
                return keys[0]
            if scope and answer == "s":
                return keys[1]
            self.ui.say("Please answer with one of the letters shown.")


class Wizard:
    def __init__(
        self,
        ui,
        env_path: str | Path = ENV_FILE,
        config_path: str | None = None,
        environ: dict[str, str] | None = None,
        http: httpx.AsyncClient | None = None,
        provider_factory: Callable = build_provider,
        make_adapter: Callable | None = None,
    ):
        self.ui = ui
        self.env_path = Path(env_path)
        self.config_path = config_path
        self.environ = os.environ if environ is None else environ
        self.http = http
        self.provider_factory = provider_factory
        self.make_adapter = make_adapter
        self.client: httpx.AsyncClient | None = None
        self.persona: Persona | None = None
        self.todo: list[str] = []
        self.hints: list[str] = []

    def config(self) -> dict:
        return load_config(self.config_path, environ=self.environ)

    def get(self, name: str) -> str:
        return self.environ.get(name) or ""

    def save(self, values: dict[str, str]) -> None:
        update_env(self.env_path, values)
        self.environ.update(values)

    def paste(self, question: str) -> str:
        """Ask for a secret. An empty Enter is easy to press by accident while copying a token
        from a browser, so it skips only when pressed twice in a row."""
        value = self.ui.secret(question)
        if not value:
            self.ui.say("  Nothing was pasted. Paste it now, or press Enter again to skip this.")
            value = self.ui.secret(question)
        return value

    def report(self, check: Check) -> None:
        self.ui.say(f"  {'OK' if check.ok else 'Problem'}: {check.summary}")
        for warning in check.warnings:
            self.ui.say(f"  Warning: {warning}")
            self.todo.append(warning)

    async def run(self) -> int:
        ui = self.ui
        if not self.env_path.exists():
            example = self.env_path.with_name(".env.example")
            if example.exists():
                shutil.copyfile(example, self.env_path)
            update_env(self.env_path, {})
            ui.say(f"Created {self.env_path}.")
        try:
            self.config()
        except ConfigError as exc:
            ui.say(f"config error: {exc}")
            return 2
        ui.say("This sets up your bot in a few questions, saving each answer to .env.")
        ui.say("Press Enter to keep the value in [brackets]. When you paste a key or token,")
        ui.say("nothing appears on screen; that's on purpose.")
        self.client = self.http or httpx.AsyncClient(timeout=20)
        try:
            self.personality()
            self.name()
            await self.model_key()
            await self.chat_apps()
            self.spending_cap()
            await self.switch_on()
        finally:
            if self.http is None:
                await self.client.aclose()
        self.finish()
        return 0

    def personality(self) -> None:
        ui = self.ui
        current = self.config().get("persona") or "default"
        ui.say("\n1. Personality")
        ui.say(f"Built in: {', '.join(builtin_persona_names())}. Or give a path to your own.")
        while True:
            choice = ui.ask("Personality", current)
            try:
                load_persona(choice)
                break
            except PersonaError as exc:
                ui.say(f"  {exc}")
        if choice != current:
            self.save({"KITBOT_PERSONA": choice})

    def name(self) -> None:
        ui = self.ui
        config = self.config()
        base = load_persona(config.get("persona"))
        current = config.get("name") or base.name
        ui.say("\n2. Name")
        ui.say(f'People call the bot by its name, as in "{current.lower()}, what\'s the weather?"')
        while True:
            name = " ".join(ui.ask("Name", current).split())
            if name.lower() in ("y", "n", "yes", "no"):
                ui.say(
                    "  That looks like the answer to a yes-or-no question. Type the name you want, "
                    f"or press Enter to keep {current}."
                )
                continue
            try:
                base.renamed(name)
                break
            except PersonaError as exc:
                ui.say(f"  {exc}")
        if name != current:
            self.save({"KITBOT_NAME": "" if name == base.name else name})
        self.persona = configured_persona(self.config())

    async def model_key(self) -> None:
        ui = self.ui
        provider = self.config()["provider"]
        var = provider.get("api_key_env") or "XAI_API_KEY"
        ui.say("\n3. AI model key")
        key = self.get(var)
        if key:
            ui.say(f"{var} is already set. Checking it...")
        elif provider.get("kind", "xai") == "xai":
            ui.say("Create a key at https://console.x.ai under API Keys. The account needs")
            ui.say("credits: add some under Billing if it has none.")
        while True:
            if not key:
                key = self.paste(f"Paste your {var}")
                if not key:
                    self.todo.append(f"Add {var} to .env: the bot can't answer without it.")
                    return
            check = await check_model_key(provider, key, self.client)
            self.report(check)
            if check.ok:
                if key != self.get(var):
                    self.save({var: key})
                break
            if not yes(ui, "Paste a different key?"):
                self.todo.append(f"Put a working key in {var} in .env.")
                return
            key = ""
        if yes(ui, "Send one test message to check the account can pay? It costs under a cent."):
            await self.test_message()

    async def test_message(self) -> None:
        ui, persona = self.ui, self.persona
        try:
            provider = self.provider_factory(self.config()["provider"])
        except ProviderError as exc:
            ui.say(f"  Problem: {redact(str(exc))}")
            return
        try:
            result = await provider.chat(
                ChatRequest(
                    system=persona.prompt,
                    turns=[Turn("user", "You: say hi to the person setting you up")],
                    max_output_tokens=500,
                )
            )
        except ProviderError as exc:
            ui.say(f"  Problem: {redact(str(exc))}")
            self.todo.append(
                "The test message failed: check the key and the account's credits at "
                "https://console.x.ai."
            )
            return
        finally:
            await provider.aclose()
        cost = f" (cost ${result.cost_usd:.4f})" if result.cost_usd else ""
        ui.say(f"  {persona.name}> {result.text.strip()}{cost}")

    async def chat_apps(self) -> None:
        ui = self.ui
        ui.say("\n4. Chat apps")
        status = platform_status(self.config(), self.environ)
        configured = [app for app, state in status.items() if state != "off"]
        ui.say("The bot can join Telegram, Discord, Slack and GroupMe. Telegram is quickest.")
        while True:
            answer = ui.ask(
                "Which ones? (separate several with commas)", ",".join(configured) or "telegram"
            )
            picked = list(dict.fromkeys(a.strip().lower() for a in answer.split(",") if a.strip()))
            unknown = [a for a in picked if a not in APPS]
            if not unknown:
                break
            ui.say(f"  Pick from {', '.join(APPS)} (not {', '.join(unknown)}).")
        for app in picked:
            ui.say(f"\n{app.capitalize() if app != 'groupme' else 'GroupMe'}")
            await getattr(self, f"setup_{app}")()

    async def token(self, var: str, label: str, check, instructions: list[str]) -> Check | None:
        """Keep a token that works, or ask for one until it does (or the person gives up)."""
        ui = self.ui
        value = self.get(var)
        if value:
            ui.say(f"{var} is already set. Checking it...")
            result = await check(value)
            self.report(result)
            if result.ok:
                return result
        else:
            for line in instructions:
                ui.say(line)
            ui.say("Take your time: this waits while you do that.")
        while True:
            value = self.paste(f"Paste the {label}")
            if not value:
                self.todo.append(f"Add {var} to .env.")
                return None
            result = await check(value)
            self.report(result)
            if result.ok:
                self.save({var: value})
                return result
            if not yes(ui, "Try again?"):
                self.todo.append(f"Put a working {var} in .env.")
                return None

    async def setup_telegram(self) -> None:
        result = await self.token(
            "TELEGRAM_BOT_TOKEN",
            "bot token from @BotFather",
            lambda t: check_telegram(t, self.client),
            [
                "In Telegram, message @BotFather (https://t.me/BotFather):",
                "  1. send /newbot, pick a name and a username, and copy the token;",
                "  2. send /setprivacy, pick your bot, and choose Disable, so it hears its name.",
                "Then add the bot to your group.",
            ],
        )
        if result and result.extra.get("privacy") == "on":
            self.hints.append(
                f'On Telegram, privacy mode is still on: say "@{result.extra["username"]} hello" '
                "instead."
            )

    async def setup_discord(self) -> None:
        settings = self.config()["platforms"].get("discord") or {}
        message_content = settings.get("message_content", True) is not False
        result = await self.token(
            "DISCORD_BOT_TOKEN",
            "Discord bot token",
            lambda t: check_discord(t, self.client, message_content),
            [
                "In the Discord Developer Portal (https://discord.com/developers/applications):",
                "  1. choose New Application, name it, and create it;",
                "  2. open Bot, choose Reset Token, and copy the token;",
                "  3. on the same page, turn on Message Content Intent and save.",
            ],
        )
        if result and result.extra.get("invite"):
            self.ui.say("To add the bot to your server, open this link, pick the server, and")
            self.ui.say("choose Authorize:")
            self.ui.say(f"  {result.extra['invite']}")
            self.ui.ask("Press Enter once the bot is in your server")

    async def setup_slack(self) -> None:
        ui = self.ui
        bot, app = self.get("SLACK_BOT_TOKEN"), self.get("SLACK_APP_TOKEN")
        if bot and app:
            ui.say("The Slack tokens are already set. Checking them...")
            result = await check_slack(bot, app, self.client)
            self.report(result)
            if result.ok:
                return
        else:
            ui.say("Create the Slack app from the manifest in docs/platforms/slack.md (steps 3")
            ui.say("to 5). It gives you two tokens: xapp-... and xoxb-....")
        while True:
            app = self.paste("Paste the app-level token (xapp-...)")
            bot = self.paste("Paste the bot token (xoxb-...)") if app else ""
            if not app or not bot:
                self.todo.append("Add SLACK_APP_TOKEN and SLACK_BOT_TOKEN to .env.")
                return
            if app.startswith("xoxb-") and bot.startswith("xapp-"):
                app, bot = bot, app
                ui.say("  (Those were the other way round; I swapped them.)")
            result = await check_slack(bot, app, self.client)
            self.report(result)
            if result.ok:
                self.save({"SLACK_APP_TOKEN": app, "SLACK_BOT_TOKEN": bot})
                self.hints.append("On Slack, first invite the bot: /invite @<its name>.")
                return
            if not yes(ui, "Try again?"):
                self.todo.append("Put working Slack tokens in .env.")
                return

    async def setup_groupme(self) -> None:
        ui = self.ui
        if self.get("GROUPME_BOTS"):
            ui.say("GROUPME_BOTS is set, so your list of groups stays as it is. To change it,")
            ui.say("see Several groups in docs/platforms/groupme.md.")
            return
        secret = self.get("GROUPME_CALLBACK_SECRET")
        if len(secret) < MIN_GROUPME_SECRET:
            secret = secrets.token_urlsafe(24)
            self.save({"GROUPME_CALLBACK_SECRET": secret})
            ui.say("Made a callback secret and saved it in .env.")
        ui.say("GroupMe delivers messages to a public web address: start a tunnel (step 4 of")
        ui.say("docs/platforms/groupme.md) or use your Render address.")
        address = ui.ask("Public address, such as https://x.trycloudflare.com (Enter to skip)")
        address = address.strip().rstrip("/")
        if address:
            if not address.startswith("https://"):
                ui.say("  Warning: GroupMe needs an https:// address.")
            ui.say("At dev.groupme.com, open Bots, choose Create Bot, pick the group, and set")
            ui.say("the Callback URL to this (it contains your secret, so don't share it):")
            ui.say(f"  {address}/groupme/{secret}")
        else:
            self.todo.append(
                "Set the GroupMe bot's Callback URL to "
                "<public address>/groupme/<GROUPME_CALLBACK_SECRET from .env>."
            )
        bot_id = self.get("GROUPME_BOT_ID")
        if not bot_id or not yes(ui, "Keep the GroupMe bot ID that's already in .env?"):
            bot_id = self.paste("Paste the Bot ID")
            if not bot_id:
                self.todo.append("Add GROUPME_BOT_ID to .env.")
                return
        access = self.get("GROUPME_ACCESS_TOKEN")
        if not access:
            ui.say("Optional: an access token (Access Token, top right at dev.groupme.com) lets")
            ui.say("the bot post images, and lets setup check the bot ID.")
            access = ui.secret("Paste the access token (Enter to skip)")
        result = await check_groupme(bot_id, access, secret, self.client)
        self.report(result)
        if result.ok:
            self.save(
                {"GROUPME_BOT_ID": bot_id, **({"GROUPME_ACCESS_TOKEN": access} if access else {})}
            )
        else:
            self.todo.append("Put a working GROUPME_BOT_ID in .env.")

    def spending_cap(self) -> None:
        ui = self.ui
        cap = float(self.config()["limits"]["daily_spend_usd"])
        ui.say("\n5. Daily spending cap")
        ui.say("The bot stops answering for the day once it has spent this much on the model.")
        ui.say("It resets at 00:00 UTC. 0 turns the cap off.")
        while True:
            answer = ui.ask("Cap in US dollars", f"{cap:g}").lstrip("$")
            try:
                value = float(answer)
            except ValueError:
                value = -1.0
            if value >= 0:
                break
            ui.say("  Give a number, such as 2 or 0.5.")
        if value != cap:
            self.save({"KITBOT_DAILY_SPEND_USD": f"{value:g}"})

    async def switch_on(self) -> None:
        ui, name = self.ui, self.persona.name
        ui.say("\n6. Switch it on in your groups")
        config = self.config()
        apps = [
            app for app, state in platform_status(config, self.environ).items() if state == "on"
        ]
        word = self.persona.trigger_words[0]
        later = (
            f'Say "{word} hello" in your group; the bot replies with the chat\'s ID. Run '
            "`uv run kitbot allow <id>` with it, then restart the bot."
        )
        if not apps:
            ui.say("No chat app is ready yet. Run `uv run kitbot setup` again once it is.")
            return
        if not yes(ui, f"Start {name} now, so you can say hello in your groups and switch it on?"):
            self.todo.append(later)
            return
        for hint in self.hints:
            ui.say(hint)
        found = Discovery(config, self.persona, ui, self.env_path, self.make_adapter)
        added = await found.run(apps)
        if added:
            ui.say(f"Switched on in: {', '.join(added)}.")
        else:
            self.todo.append(later)

    def finish(self) -> None:
        ui = self.ui
        ui.say("\nDone. Your settings are in .env.")
        if self.todo:
            ui.say("Still to do:")
            for item in dict.fromkeys(self.todo):
                ui.say(f"  - {item}")
        ui.say(f"Start {self.persona.name if self.persona else 'the bot'}: uv run kitbot")
        ui.say("Check the setup any time: uv run kitbot check")


def run_setup(config_path: str | None = None, env_path: str = ENV_FILE) -> int:
    if not sys.stdin.isatty():
        print(
            "error: setup asks questions, so run it yourself in a terminal: uv run kitbot setup",
            file=sys.stderr,
        )
        return 2
    setup_logging("WARNING")
    try:
        return asyncio.run(Wizard(Terminal(), env_path, config_path).run())
    except (KeyboardInterrupt, EOFError):
        print("\nSetup stopped. What you finished is saved in .env.")
        return 130
