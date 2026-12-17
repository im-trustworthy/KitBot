"""`kitbot mcp`: Kit as an MCP server, so an AI app (Claude, Cursor and others) can set it up,
tune it, try it, run it and put it online for the person it is helping.

It speaks MCP over stdio and shares one settings store and one bot process with the
dashboard it can open. Tools never return a key's value, only whether it is set.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import mimetypes
import os
import shutil
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any, Literal

import httpx
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from . import hosting, running
from .app import config_warnings, quiet_libraries
from .config import (
    REASONING_EFFORTS,
    VIDEO_RESOLUTIONS,
    ConfigError,
    load_config,
    merge,
    platform_status,
)
from .core.persona import PersonaError, builtin_persona_names, load_persona
from .dashboard.server import Dashboard, create_app, decode_picture, free_port
from .providers import ProviderError

MEDIA_DIR = "kitbot-images"
START_WAIT_SECONDS = 4.0
MAX_INLINE_IMAGE_BYTES = 750_000
READS = ToolAnnotations(read_only_hint=True, open_world_hint=False)
CHANGES = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)
INSTRUCTIONS = """\
Kit is a self-hosted AI bot for group chats (Telegram, Discord, Slack, GroupMe) that runs on
this person's computer. These tools change its settings, keys and abilities, talk to it, run
it, and put it online. Settings are saved where Kit reads them (config.yaml, or .env), and a
running bot restarts with them.

- Start with get_status. It says what is set up and what is missing.
- To change several settings at once, use update_settings; otherwise use the specific tool.
- Prefer letting the person paste keys themselves: open_dashboard gives them a page for it. If
  they paste a key to you, set_api_key saves it; never repeat a key back.
- ask_bot spends real money (usually under a cent; pictures and videos more), within the daily
  spending cap. Try changes with it before telling the person they work.
- Never allow every chat, and never raise the spending cap, unless the person asks.
- ship_to_render changes a live, paid service: only when the person asks.
"""

TONES = {
    "shorter": "Keep every reply to one or two short sentences.",
    "sarcasm": "Expect sarcasm and teasing. Play along with a dry comeback instead of answering "
    "literally.",
    "playful": "Be playful and joke around more.",
    "serious": "Stay calm and matter-of-fact; keep jokes rare.",
    "no_emojis": "Never use emojis.",
    "no_lists": "Never use bullet points or numbered lists.",
}


Tone = Literal["shorter", "sarcasm", "playful", "serious", "no_emojis", "no_lists"]


def _quiet_server(app, port: int):
    """A uvicorn server for the dashboard that leaves Ctrl-C and signals to the MCP host."""
    import uvicorn

    class Server(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):
            yield

    return Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))


class KitControl:
    """What the tools act on: the dashboard's settings store, test chat and bot process."""

    def __init__(self, config_path: str | None = None):
        self.dash = Dashboard(config_path, port=0)
        self.web: asyncio.Task | None = None
        self.web_server = None
        self.url: str | None = None

    @property
    def store(self):
        return self.dash.store

    def config(self) -> dict:
        return load_config(self.store.explicit)

    async def apply(self, changes: dict) -> dict:
        """Merge ``changes`` into the current settings, check them, save, and restart a
        running bot so it uses them."""
        draft = merge(self.store.current(), changes)
        saved = self.store.save(draft)
        restarted = self.dash.runner.running
        if restarted:
            await self.dash.runner.restart()
        return {
            "saved_to": saved,
            "bot_restarted": restarted,
            **self.outside_note(),
            "settings": self.store.current(),
        }

    def outside_note(self) -> dict:
        """A copy started outside these tools keeps its old settings until it restarts."""
        outside = self.dash.outside()
        if not outside:
            return {}
        return {
            "needs_restart": "Kit is running outside these tools on "
            + ", ".join(c.describe() for c in outside)
            + ", and uses these changes only after a restart. Ask the person to restart it, "
            "or, if they want, stop_bot with include_outside=true and then start_bot."
        }

    def status(self) -> dict:
        config = self.config()
        persona = load_persona(config.get("persona"))
        settings = self.store.current()
        feats = config["features"]
        return {
            "name": settings["name"],
            "trigger_word": settings["name"].split()[0].lower(),
            "persona": config.get("persona"),
            "persona_own_name": persona.name,
            "models": {
                "chat": config["provider"].get("model"),
                "image": config["provider"].get("image_model"),
                "video": config["provider"].get("video_model"),
                "reasoning_effort": config["provider"].get("reasoning_effort") or "default",
            },
            "abilities": {
                k: feats.get(k)
                for k in (
                    "images",
                    "image_edits",
                    "see_images",
                    "videos",
                    "web_search",
                    "x_search",
                    "show_sources",
                    "music_links",
                )
            },
            **self.bot_status(),
            "chat_apps": platform_status(config),
            "keys_set": {n: bool(os.environ.get(n, "").strip()) for n in self.dash.secret_names()},
            "allowed_chats": config["limits"].get("allowed_chats") or [],
            "daily_spend_usd": config["limits"].get("daily_spend_usd"),
            "test_chat_spent_today_usd": round(self.dash.chat.limits.spent_today, 5),
            "warnings": config_warnings(config),
            "dashboard_url": self.url,
            "settings_file": str(self.store.config_path),
            "render_service": hosting.service_name(),
        }

    def bot_status(self) -> dict:
        runner = self.dash.runner
        if runner.running:
            since = runner.started_at and time.strftime("%H:%M", time.localtime(runner.started_at))
            return {"bot_running": True, "bot_started_by": "these tools", "bot_since": since}
        outside = self.dash.outside()
        if outside:
            return {
                "bot_running": True,
                "bot_started_by": "outside these tools: a terminal or another dashboard",
                "bot_since": min((c.since for c in outside if c.since), default=None),
                "running_outside": [c.as_dict() for c in outside],
            }
        return {"bot_running": False}

    async def open_dashboard(self, open_browser: bool = True) -> str:
        if self.web is None or self.web.done():
            self.dash.port = free_port(8765)
            self.web_server = _quiet_server(create_app(self.dash), self.dash.port)
            self.web = asyncio.create_task(self.web_server.serve())
            for _ in range(50):
                if self.web_server.started or self.web.done():
                    break
                await asyncio.sleep(0.05)
            if self.web.done():
                raise ToolError("the dashboard couldn't start; is another program on its port?")
            self.url = f"http://127.0.0.1:{self.dash.port}/#token={self.dash.token}"
        if open_browser:
            await asyncio.to_thread(webbrowser.open, self.url)
        return self.url

    async def aclose(self) -> None:
        await self.dash.runner.stop()
        await self.dash.chat.aclose()
        if self.web_server is not None:
            self.web_server.should_exit = True
            if self.web is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self.web, timeout=5)


@contextlib.contextmanager
def _explained():
    """Turn Kit's own errors into tool errors the AI can show the person."""
    try:
        yield
    except (ConfigError, PersonaError, ProviderError, hosting.HostingError) as exc:
        raise ToolError(str(exc)) from None


def _given(**values: Any) -> dict:
    return {k: v for k, v in values.items() if v is not None}


def _save_media(data: bytes, mime: str, stem: str) -> str:
    folder = Path(MEDIA_DIR)
    folder.mkdir(exist_ok=True)
    ext = mimetypes.guess_extension(mime) or ".bin"
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{stem}{ext}"
    path.write_bytes(data)
    return str(path.resolve())


async def _check_key(name: str, value: str, config: dict) -> dict:
    """Ask the service that issued the key whether it works. Never returns the key."""
    from . import setup

    env = {**os.environ, name: value}
    async with httpx.AsyncClient(timeout=20) as http:
        if name == (config["provider"].get("api_key_env") or "XAI_API_KEY"):
            check = await setup.check_model_key(config["provider"], value, http)
        elif name == "TELEGRAM_BOT_TOKEN":
            check = await setup.check_telegram(value, http)
        elif name == "DISCORD_BOT_TOKEN":
            mc = bool((config["platforms"].get("discord") or {}).get("message_content", True))
            check = await setup.check_discord(value, http, mc)
        elif name in ("SLACK_BOT_TOKEN", "SLACK_APP_TOKEN") and all(
            env.get(n, "").strip() for n in ("SLACK_BOT_TOKEN", "SLACK_APP_TOKEN")
        ):
            check = await setup.check_slack(env["SLACK_BOT_TOKEN"], env["SLACK_APP_TOKEN"], http)
        elif name in ("GROUPME_BOT_ID", "GROUPME_ACCESS_TOKEN") and env.get("GROUPME_BOT_ID"):
            check = await setup.check_groupme(
                env["GROUPME_BOT_ID"],
                env.get("GROUPME_ACCESS_TOKEN", ""),
                env.get("GROUPME_CALLBACK_SECRET", ""),
                http,
            )
        else:
            return {"checked": False}
    return {
        "checked": True,
        "ok": check.ok,
        "result": check.summary,
        "warnings": check.warnings,
        **({"invite_link": check.extra["invite"]} if "invite" in check.extra else {}),
    }


def build_server(config_path: str | None = None, control: KitControl | None = None) -> MCPServer:
    kit = control or KitControl(config_path)

    @contextlib.asynccontextmanager
    async def lifespan(server: MCPServer):
        try:
            yield {}
        finally:
            await kit.aclose()

    mcp = MCPServer("kitbot", instructions=INSTRUCTIONS, lifespan=lifespan)
    quiet_libraries()  # after the MCP library sets up logging, which turns them up to INFO
    mcp.kit = kit  # for tests

    @mcp.tool(annotations=READS)
    def get_status() -> dict:
        """What Kit is and what it needs: its name, models, abilities, which chat apps and keys
        are set up (never the keys themselves), allowed chats, the spending cap, whether the
        bot is running on this computer (started by these tools, a terminal or a dashboard)
        and since when, and any setup warnings. A copy on a hosting service can't be seen
        from here. Call this first."""
        with _explained():
            return kit.status()

    @mcp.tool(annotations=READS)
    def get_settings() -> dict:
        """Every setting the dashboard shows, with the bot's full instructions (its system
        prompt), plus the built-in personas, reasoning efforts and video resolutions to choose
        from. update_settings takes changes in the same shape."""
        with _explained():
            return {
                "settings": kit.store.current(),
                "personas": builtin_persona_names(),
                "reasoning_efforts": list(REASONING_EFFORTS),
                "video_resolutions": list(VIDEO_RESOLUTIONS),
                "tones": TONES,
            }

    @mcp.tool(annotations=CHANGES)
    async def update_settings(changes: dict[str, Any]) -> dict:
        """Change any settings at once. `changes` has the shape get_settings returns, holding
        only what changes, for example {"personality": {"temperature": 0.5}, "features":
        {"videos": true}}. null resets a setting to its default. Checked before saving."""
        with _explained():
            return await kit.apply(changes)

    @mcp.tool(annotations=CHANGES)
    async def set_name(name: str) -> dict:
        """Rename the bot. People talk to it by this name ("biscuit, what's up?") and it
        introduces itself with it. 2 to 32 letters. Its name inside each chat app is set in
        that app."""
        with _explained():
            return await kit.apply({"name": name})

    @mcp.tool(annotations=CHANGES)
    async def set_personality(
        instructions: str | None = None,
        add_instructions: str | None = None,
        add_tones: list[Tone] | None = None,
        persona: str | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        reset_top_p: bool = False,
        max_reply_chars: int | None = None,
        trigger_anywhere: bool | None = None,
    ) -> dict:
        """Change how the bot talks. Give only what changes.

        instructions: replaces its whole system prompt; write {name} where its name belongs.
        add_instructions: lines added to the end of the current instructions.
        add_tones: ready-made lines, e.g. "shorter" for brief replies, "sarcasm" to play along
          with teasing instead of answering literally.
        persona: start over from a built-in persona (see get_settings), resetting the
          instructions and other personality settings to that persona's.
        temperature: 0 to 1; lower is steadier, higher more playful (xAI caps it at 1).
        top_p: 0 to 1; lower picks safer words. reset_top_p: back to the model's default.
        max_reply_chars: replies are cut to this length (at least 50).
        trigger_anywhere: answer when its name appears anywhere in a message.
        """
        with _explained():
            changes: dict[str, Any] = {}
            personality: dict[str, Any] = _given(
                temperature=temperature,
                top_p=top_p,
                max_reply_chars=max_reply_chars,
                trigger_anywhere=trigger_anywhere,
            )
            if reset_top_p:
                personality["top_p"] = None
            if persona is not None:
                changes["persona"] = persona
                base = load_persona(persona).system_prompt
            else:
                base = kit.store.current()["personality"]["system_prompt"]
            prompt = instructions if instructions is not None else None
            extra = [add_instructions.strip()] if add_instructions else []
            extra += [TONES[t] for t in add_tones or []]
            if extra:
                text = prompt if prompt is not None else base
                extra = [line for line in extra if line not in text]
                prompt = text.rstrip() + ("\n" + "\n".join(extra) if extra else "")
            if prompt is not None:
                personality["system_prompt"] = prompt
            if personality:
                changes["personality"] = personality
            if not changes:
                raise ToolError("nothing to change: give at least one setting")
            return await kit.apply(changes)

    @mcp.tool(annotations=CHANGES)
    async def set_model(
        chat_model: str | None = None,
        image_model: str | None = None,
        video_model: str | None = None,
        reasoning_effort: Literal["default", "none", "low", "medium", "high", "xhigh"]
        | None = None,
    ) -> dict:
        """Choose the models. list_models shows what the xAI key can use. reasoning_effort is
        how hard the chat model thinks: more is slower and costs more, and models accept
        different levels ("default" leaves it to the model)."""
        with _explained():
            provider = _given(model=chat_model, image_model=image_model, video_model=video_model)
            if reasoning_effort is not None:
                provider["reasoning_effort"] = (
                    None if reasoning_effort == "default" else reasoning_effort
                )
            if not provider:
                raise ToolError("nothing to change: give at least one model or effort")
            return await kit.apply({"provider": provider})

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
    async def list_models() -> dict:
        """The chat, image and video models the xAI key can use."""
        models = await kit.dash.models()
        if not models:
            raise ToolError("couldn't list models: is XAI_API_KEY set and valid?")
        return models

    @mcp.tool(annotations=CHANGES)
    async def set_abilities(
        images: bool | None = None,
        image_edits: bool | None = None,
        see_images: bool | None = None,
        videos: bool | None = None,
        web_search: bool | None = None,
        x_search: bool | None = None,
        show_sources: bool | None = None,
        music_links: bool | None = None,
        memory_turns: int | None = None,
        video_seconds: int | None = None,
        video_resolution: Literal["480p", "720p", "1080p"] | None = None,
    ) -> dict:
        """Switch abilities on or off. images: make pictures. image_edits: change a picture
        someone sends. see_images: look at pictures sent with a question. videos: short clips,
        $0.10 to $0.50 each (off by default). web_search and x_search: look things up.
        show_sources: link what it looked up. music_links: answer song links with links for
        every streaming app. memory_turns: exchanges remembered per chat (0 forgets).
        video_seconds (1 to 15) and video_resolution set the clips' length and quality."""
        with _explained():
            features = _given(
                images=images,
                image_edits=image_edits,
                see_images=see_images,
                videos=videos,
                web_search=web_search,
                x_search=x_search,
                show_sources=show_sources,
                music_links=music_links,
                memory_turns=memory_turns,
            )
            provider = _given(video_seconds=video_seconds, video_resolution=video_resolution)
            changes = _given(features=features or None, provider=provider or None)
            if not changes:
                raise ToolError("nothing to change: give at least one ability")
            return await kit.apply(changes)

    @mcp.tool(annotations=CHANGES)
    async def set_limits(
        daily_spend_usd: float | None = None,
        user_requests: int | None = None,
        per_seconds: float | None = None,
    ) -> dict:
        """The daily spending cap in US dollars (0 turns it off; resets at midnight UTC), and
        the per-person rate limit: user_requests per per_seconds. Raise the cap only when the
        person asks."""
        with _explained():
            limits = _given(
                daily_spend_usd=daily_spend_usd,
                user_requests=user_requests,
                per_seconds=per_seconds,
            )
            if not limits:
                raise ToolError("nothing to change: give at least one limit")
            return await kit.apply({"limits": limits})

    @mcp.tool(annotations=CHANGES)
    async def allow_chat(chat_id: str) -> dict:
        """Let the bot answer in a chat, given as platform:id (such as discord:1234567890).
        When someone talks to the bot in a chat that isn't allowed, its log (bot_log) shows
        "ignoring chat not on the allowlist: <id>": use that first ID."""
        with _explained():
            chat_id = chat_id.strip()
            if chat_id == "*":
                raise ToolError(
                    "allowing every chat lets anyone who adds the bot spend the person's "
                    "credits; if they want that, they can set KITBOT_ALLOWED_CHATS=* in .env"
                )
            chats = list(kit.config()["limits"].get("allowed_chats") or [])
            if chat_id in chats:
                return {"already_allowed": True, "allowed_chats": chats}
            result = await kit.apply({"limits": {"allowed_chats": [*chats, chat_id]}})
            return {**result, "allowed_chats": [*chats, chat_id]}

    @mcp.tool(annotations=CHANGES)
    async def remove_chat(chat_id: str) -> dict:
        """Stop the bot answering in a chat (platform:id)."""
        with _explained():
            chats = list(kit.config()["limits"].get("allowed_chats") or [])
            if chat_id.strip() not in chats:
                raise ToolError(f"{chat_id} isn't on the allowlist: {', '.join(chats) or 'empty'}")
            left = [c for c in chats if c != chat_id.strip()]
            result = await kit.apply({"limits": {"allowed_chats": left}})
            return {**result, "allowed_chats": left}

    @mcp.tool(annotations=CHANGES)
    async def set_api_key(name: str, value: str, skip_check: bool = False) -> dict:
        """Save a key or token to .env: XAI_API_KEY, TELEGRAM_BOT_TOKEN, DISCORD_BOT_TOKEN,
        SLACK_BOT_TOKEN, SLACK_APP_TOKEN, GROUPME_BOT_ID, GROUPME_CALLBACK_SECRET, GROUPME_BOTS,
        GROUPME_ACCESS_TOKEN or RENDER_API_KEY. It is checked with the service that issued it
        first, and refused if that service rejects it (a Discord token also returns the link
        that adds the bot to a server). The value is never returned. The key passes through
        this conversation; open_dashboard lets the person paste it privately instead."""
        with _explained():
            allowed = set(kit.dash.secret_names())
            if name not in allowed:
                raise ToolError(f"not a key Kit uses; one of: {', '.join(sorted(allowed))}")
            value = value.strip()
            if not value:
                raise ToolError("the value is empty")
            check = {"checked": False}
            if not skip_check:
                check = await _check_key(name, value, kit.config())
                unreachable = str(check.get("result", "")).startswith("couldn't reach")
                if check.get("checked") and not check.get("ok") and not unreachable:
                    raise ToolError(f"not saved: {check['result']}")
            kit.store.save_secrets({name: value}, allowed)
            restarted = kit.dash.runner.running
            if restarted:
                await kit.dash.runner.restart()
            return {"saved": name, "bot_restarted": restarted, **check}

    @mcp.tool()
    async def ask_bot(
        message: str, picture_path: str | None = None, start_over: bool = False
    ) -> list:
        """Talk to the bot as a member of a group chat would, with its saved settings, and get
        its reply: the best way to check a change works. No trigger word is needed. Pictures
        it makes are saved under kitbot-images/ and shown; picture_path attaches a JPEG, PNG
        or WebP file (for "what's in this?" or "edit make it night"). start_over clears what
        it remembers of this test chat. Costs what a real reply costs."""
        with _explained():
            if start_over:
                kit.dash.chat.forget()
            picture = None
            if picture_path:
                path = Path(picture_path).expanduser()
                if not path.is_file():
                    raise ToolError(f"no file at {path}")
                mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
                picture = decode_picture(
                    f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"
                )
            config = kit.store.candidate({})
            out = await kit.dash.chat.reply(config, message, picture)
            content: list = []
            for kind in ("image", "video"):
                media = out.pop(kind, None)
                if not media:
                    continue
                if media.startswith("data:"):
                    header, _, payload = media.partition(",")
                    data = base64.b64decode(payload)
                    mime = header.removeprefix("data:").split(";")[0]
                    out[f"{kind}_file"] = _save_media(data, mime, kind)
                    if kind == "image" and len(data) <= MAX_INLINE_IMAGE_BYTES:
                        content.append(Image(data=data, format=mime.split("/")[-1]))
                else:
                    out[f"{kind}_url"] = media
            return [out, *content]

    @mcp.tool()
    async def start_bot() -> dict:
        """Start the bot on this computer, connected to every chat app whose token is set. It
        runs until stop_bot, or until this AI app closes. Refused while Kit already runs on
        this computer outside these tools. A copy on a hosting service can't be seen from
        here: if one runs, every message gets two answers. Returns the first lines of its
        log."""
        with _explained():
            if kit.dash.runner.running:
                return {"already_running": True, "log": _tail(kit, 15)}
            problem = kit.dash.outside_error()
            if problem:
                raise ToolError(
                    str(problem).replace("the dashboard", "these tools")
                    + " If the person wants these tools to run it, stop_bot with "
                    "include_outside=true stops that copy."
                )
            await kit.dash.runner.start()
            await asyncio.sleep(START_WAIT_SECONDS)
            return {"running": kit.dash.runner.running, "log": _tail(kit, 15)}

    @mcp.tool()
    async def stop_bot(include_outside: bool = False) -> dict:
        """Stop the bot that start_bot (or the dashboard) started. include_outside also stops
        a Kit started outside these tools on this computer (as Ctrl+C in its terminal would);
        only when the person asks."""
        await kit.dash.runner.stop()
        out: dict[str, Any] = {"log": _tail(kit, 5)}
        outside = kit.dash.outside()
        if include_outside and outside:
            left = await running.stop(outside)
            out["stopped_outside"] = [c.as_dict() for c in outside if c not in left]
            if left:
                out["still_running_outside"] = [c.as_dict() for c in left]
        return {**kit.bot_status(), **out}

    @mcp.tool()
    async def restart_bot() -> dict:
        """Restart the bot that start_bot (or the dashboard) started, so it reloads its
        settings and keys."""
        if not kit.dash.runner.running and kit.dash.outside():
            raise ToolError(
                "Kit is running outside these tools, so they can't restart it. Ask the person "
                "to restart it, or, if they want, stop_bot with include_outside=true and then "
                "start_bot."
            )
        await kit.dash.runner.restart()
        await asyncio.sleep(START_WAIT_SECONDS)
        return {"running": kit.dash.runner.running, "log": _tail(kit, 15)}

    @mcp.tool(annotations=READS)
    def bot_log(lines: int = 40) -> dict:
        """The end of the running bot's log: connections, chat IDs it ignored (for
        allow_chat), costs and errors. It never contains what people said."""
        out = {**kit.bot_status(), "log": _tail(kit, max(1, min(lines, 500)))}
        if not kit.dash.runner.running and kit.dash.outside():
            out["note"] = "Kit was started outside these tools; its log is where it was started."
        return out

    @mcp.tool()
    async def open_dashboard() -> dict:
        """Open Kit's dashboard in the person's browser: a page on this computer for every
        setting, pasting keys privately, a test chat, running the bot and putting it online.
        It shares settings and the running bot with these tools."""
        url = await kit.open_dashboard()
        return {"opened": url, "note": "only this computer can open it, and only with this link"}

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True, open_world_hint=True))
    async def ship_to_render(service: str | None = None) -> dict:
        """Send the settings and keys to the person's Render service and redeploy it (see
        docs/hosting.md; the service must exist and RENDER_API_KEY must be set). This changes
        a live, paid service: only when the person asks. Check progress with
        render_deploy_status."""
        with _explained():
            name = (service or "").strip() or hosting.service_name()
            env = hosting.host_env(kit.store.explicit)
            render = hosting.Render(os.environ.get(hosting.RENDER_KEY_ENV, "").strip())
            try:
                kit.dash.deploy = await render.ship(name, env)
            finally:
                await render.aclose()
            deploy = kit.dash.deploy
            return {
                "service": name,
                "sent": list(env),
                "deploy_status": deploy.status,
                "render_dashboard": deploy.dashboard_url,
            }

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
    async def render_deploy_status() -> dict:
        """The status of the last ship_to_render deploy: live, or still building, or failed."""
        with _explained():
            deploy = kit.dash.deploy
            if deploy is None or not deploy.deploy_id:
                return {"status": deploy.status if deploy else "nothing shipped yet"}
            render = hosting.Render(os.environ.get(hosting.RENDER_KEY_ENV, "").strip())
            try:
                deploy.status = await render.deploy_status(deploy.service_id, deploy.deploy_id)
            finally:
                await render.aclose()
            return {"status": deploy.status, "render_dashboard": deploy.dashboard_url}

    @mcp.tool(annotations=CHANGES)
    def write_host_env_file(path: str = "kit.env") -> dict:
        """For hosts other than Render: write every variable a hosted Kit needs (its settings
        and keys) to a file for the person to load into their host. Returns the names, never
        the values. The file holds keys: it must not be committed or shared."""
        with _explained():
            env = hosting.host_env(kit.store.explicit)
            written = hosting.write_env_file(path, env)
            return {"file": str(written.resolve()), "variables": list(env)}

    return mcp


def _tail(kit: KitControl, count: int) -> list[str]:
    return [line["text"] for line in kit.dash.runner.since(0)[-count:]]


def client_config(config_path: str | None = None, folder: Path | None = None) -> dict:
    """The entry an MCP client needs to start this Kit, with this folder's full path, so it
    works whatever folder the client starts it from."""
    folder = (folder or Path.cwd()).resolve()
    args = ["--directory", str(folder), "run", "kitbot"]
    if config_path:
        args += ["--config", str(Path(config_path).resolve())]
    return {"command": shutil.which("uv") or "uv", "args": [*args, "mcp"]}


def show_client_config(config_path: str | None = None) -> int:
    entry = client_config(config_path)
    print("Add this to your AI app's MCP settings (for example claude_desktop_config.json):\n")
    print(json.dumps({"mcpServers": {"kitbot": entry}}, indent=2))
    print("\nFor Claude Code:\n")
    print(" ".join(["claude mcp add kitbot --", entry["command"], *entry["args"]]))
    return 0


def run_mcp(config_path: str | None = None) -> int:
    try:
        load_config(config_path)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    build_server(config_path).run("stdio")
    return 0
