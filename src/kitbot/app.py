"""Entry point: loads config, builds the bot, and runs every enabled adapter in one process."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import re
import signal
import sys
from pathlib import Path

from dotenv import load_dotenv

from . import __version__, running
from .adapters import build_adapter
from .adapters.console import ConsoleAdapter
from .adapters.health import HealthAdapter
from .config import CHAT_ID, PLATFORMS, ConfigError, load_config, platform_status
from .core.bot import Bot, Features
from .core.limits import Limits
from .core.memory import Memory, SqliteMemory
from .core.persona import PersonaError, builtin_persona_names, load_persona
from .envfile import ENV_FILE, add_allowed_chat, env_file_warnings
from .modules import MusicLinks
from .providers import ProviderError, build_provider

log = logging.getLogger("kitbot")

MIN_GROUPME_SECRET = 16
SECRET_NAME = re.compile(r".*(_KEY|_TOKEN|_SECRET|_BOT_ID|_BOTS)$")
NO_TOKENS = (
    "No chat platform tokens found in .env. Add TELEGRAM_BOT_TOKEN (see README), "
    "or run `uv run kitbot console` to try the bot in this terminal."
)


def configured_persona(config: dict):
    persona = load_persona(config.get("persona")).tuned(config.get("personality"))
    return persona.renamed(config["name"]) if config.get("name") else persona


def build_bot(config: dict) -> Bot:
    persona = configured_persona(config)
    provider = build_provider(config["provider"])
    feats = config.get("features") or {}
    turns = int(feats.get("memory_turns", 6))
    memory = (
        SqliteMemory(feats["memory_path"], turns) if feats.get("memory_path") else Memory(turns)
    )
    lim = config.get("limits") or {}
    limits = Limits(
        allowed_chats=lim.get("allowed_chats") or [],
        user_requests=int(lim.get("user_requests", 5)),
        per_seconds=float(lim.get("per_seconds", 60)),
        daily_spend_usd=float(lim.get("daily_spend_usd", 2.0)),
    )
    features = Features(
        web_search=bool(feats.get("web_search", True)),
        x_search=bool(feats.get("x_search", True)),
        images=bool(feats.get("images", True)),
        show_sources=bool(feats.get("show_sources", True)),
        max_sources=int(feats.get("max_sources", 3)),
        image_edits=bool(feats.get("image_edits", True)),
        see_images=bool(feats.get("see_images", True)),
        videos=bool(feats.get("videos", False)),
    )
    modules = [MusicLinks()] if feats.get("music_links") else []
    return Bot(
        persona,
        provider,
        memory,
        limits,
        features,
        modules,
        log_content=bool((config.get("logging") or {}).get("log_content")),
    )


async def serve(bot: Bot, adapters: list) -> int:
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, stop.set)

    tasks = {asyncio.create_task(a.run(), name=a.platform): a for a in adapters}
    # The health check only reports on the chat platforms, so it stops when they do.
    chats = {t for t, a in tasks.items() if a.platform != "health"} or set(tasks)
    stopper = asyncio.create_task(stop.wait())
    failures = 0
    pending = set(tasks)
    while pending & chats and not stop.is_set():
        done, _ = await asyncio.wait(pending | {stopper}, return_when=asyncio.FIRST_COMPLETED)
        for task in done - {stopper}:
            pending.discard(task)
            platform = tasks[task].platform
            if task.cancelled():
                continue
            exc = task.exception()
            if exc is not None:
                failures += 1
                log.error("%s stopped: %s", platform, describe(exc))
            elif platform == "console":
                stop.set()
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    stopper.cancel()
    await bot.aclose()
    return 1 if failures and failures >= len(chats) else 0


def cmd_ship(args: argparse.Namespace) -> int:
    from . import hosting

    if args.env_file:
        try:
            env = hosting.host_env(args.config)
        except ConfigError as exc:
            print(f"config error: {exc}", file=sys.stderr)
            return 2
        path = hosting.write_env_file(args.env_file, env)
        print(f"Wrote {len(env)} variables to {path}: {', '.join(env)}.")
        print("It holds your keys: give it only to your host, and don't commit it.")
        return 0
    return asyncio.run(hosting.ship_to_render(args.config, args.service, wait=not args.no_wait))


def plan_platforms(config: dict, only: str | None = None) -> list[str]:
    """The chat platforms to start, or a ConfigError that says what's missing."""
    status = platform_status(config)
    wanted = [p.strip() for p in (only or "").split(",") if p.strip()]
    problems = [f"{n}: {s}" for n, s in status.items() if s.startswith("missing")]
    problems += [f"{n}: not configured" for n in wanted if status.get(n) != "on"]
    if problems:
        raise ConfigError("; ".join(problems))
    names = wanted or [n for n, s in status.items() if s == "on"]
    if not names:
        raise ConfigError(NO_TOKENS)
    secret = os.environ.get("GROUPME_CALLBACK_SECRET", "")
    if "groupme" in names and len(secret) < MIN_GROUPME_SECRET:
        raise ConfigError(
            f"GROUPME_CALLBACK_SECRET must be at least {MIN_GROUPME_SECRET} random characters"
        )
    return names


def build_adapters(config: dict, bot: Bot, names: list[str]) -> list:
    """One adapter per platform, plus a health check when a host asks for a web port."""
    adapters = [build_adapter(n, bot.handle, config["platforms"].get(n) or {}) for n in names]
    port = os.environ.get("PORT", "").strip()
    if port and "groupme" not in names:
        adapters.append(HealthAdapter(port=int(port)))
    return adapters


def describe(exc: BaseException) -> str:
    """A one-line, loggable description of an adapter failure, with secrets redacted."""
    text = redact(f"{type(exc).__name__}: {exc}")
    lowered = text.lower()
    if any(
        w in lowered
        for w in (
            "unauthorized",
            "invalidtoken",
            "rejected by the server",
            "invalid token",
            "improper token",
            "invalid_auth",
            "not_authed",
            "loginfailure",
        )
    ):
        text += " (check the token in .env)"
    if "privilegedintentsrequired" in lowered:
        text += (
            " (turn on the Message Content intent in the Discord developer portal, or set "
            "platforms.discord.message_content: false)"
        )
    return text


def redact(text: str) -> str:
    """Replace the value of every secret-looking environment variable with its name."""
    for name, value in os.environ.items():
        if not SECRET_NAME.fullmatch(name):
            continue
        parts = [value]
        if name == "GROUPME_BOTS":
            parts += [p.partition(":")[2].strip() for p in value.split(",")]
        for part in parts:
            if len(part) >= 6:
                text = text.replace(part, f"<{name}>")
    return text


def config_warnings(config: dict, provider=None) -> list[str]:
    warnings = []
    lim = config.get("limits") or {}
    cost_blind = (
        provider.cost_blind
        if provider is not None
        else config["provider"].get("kind") == "openai_compat"
        and not (
            config["provider"].get("input_usd_per_mtok")
            or config["provider"].get("output_usd_per_mtok")
        )
    )
    if float(lim.get("daily_spend_usd") or 0) > 0 and cost_blind:
        warnings.append(
            "the daily spending cap can't see what this provider charges: set "
            "provider.input_usd_per_mtok and output_usd_per_mtok in config.yaml (calls are "
            "still counted if the provider reports their cost)"
        )
    if os.environ.get("GROUPME_BOTS") and os.environ.get("GROUPME_BOT_ID"):
        warnings.append(
            "GROUPME_BOTS is set, so GROUPME_BOT_ID is ignored: list every group in GROUPME_BOTS"
        )
    return warnings


def cmd_allow(chat: str, path: str = ENV_FILE) -> int:
    """Add one chat ID to KITBOT_ALLOWED_CHATS in .env without printing anything else in it."""
    chat = chat.strip()
    if chat == "*":
        print("error: to allow every chat, edit KITBOT_ALLOWED_CHATS in .env yourself")
        return 2
    if not CHAT_ID.fullmatch(chat) or chat.split(":", 1)[0] not in PLATFORMS:
        print(
            f"error: '{chat}' isn't a chat ID. Give one ID as platform:id, such as "
            "telegram:-1001234567890 (Kit logs it when someone talks to it in a new chat)."
        )
        return 2
    if not Path(path).exists():
        print(f"error: no {path} here. Run this in the Kit folder (cp .env.example .env first).")
        return 2
    if not add_allowed_chat(path, chat):
        print(f"{chat} is already allowed. Restart Kit if it isn't answering there yet.")
        return 0
    print(f"Allowed {chat} in {path}. Restart Kit to apply it.")
    return 0


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, str(level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    quiet_libraries()


def quiet_libraries() -> None:
    """Libraries log each request's URL at INFO, and Telegram's URL holds the bot token."""
    for noisy in (
        "httpx",
        "httpcore",
        "telegram",
        "discord",
        "slack_bolt",
        "slack_sdk",
        "apscheduler",
        "uvicorn",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("discord.client").setLevel(logging.ERROR)


def cmd_check(config: dict) -> int:
    persona = configured_persona(config)
    provider = config["provider"]
    print(f"kitbot {__version__}")
    print(f"persona:   {persona.name} (triggers: {', '.join(persona.trigger_words)})")
    print(
        f"provider:  {provider['kind']} model={provider['model']} "
        f"image_model={provider.get('image_model')}"
    )
    key_env = provider.get("api_key_env")
    print(f"api key:   {key_env} is {'set' if os.environ.get(key_env or '') else 'NOT set'}")
    for name, state in platform_status(config).items():
        print(f"{name + ':':10} {state}")
    lim = config["limits"]
    chats = lim.get("allowed_chats") or []
    print(f"allowlist: {', '.join(chats) if chats else 'empty (no group chats allowed yet)'}")
    cap = float(lim["daily_spend_usd"])
    print(
        f"limits:    {lim['user_requests']} requests/user/{lim['per_seconds']}s, "
        + (f"${cap:.2f}/day" if cap > 0 else "no daily spending cap")
    )
    copies = running.running()
    print(
        "running:   "
        + (", ".join(c.describe() for c in copies) if copies else "not from this folder")
    )
    for warning in config_warnings(config):
        print(f"warning:   {warning}")
    return 0


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="kitbot",
        description="Give your group chat its own AI. One bot, any chat app, your persona, "
        "your keys.",
    )
    parser.add_argument("--config", help="path to config.yaml (default: ./config.yaml if present)")
    parser.add_argument("--version", action="version", version=f"kitbot {__version__}")
    sub = parser.add_subparsers(dest="command")
    run = sub.add_parser("run", help="run every chat platform that has a token (the default)")
    run.add_argument("--only", help="comma-separated platforms to run, e.g. telegram,discord")
    console = sub.add_parser("console", help="chat with the bot in this terminal")
    console.add_argument(
        "--direct", action="store_true", help="answer every line, as in a direct message"
    )
    sub.add_parser("check", help="show the loaded config and which platforms will start")
    allow = sub.add_parser("allow", help="allow the bot to answer in a chat (edits .env)")
    allow.add_argument("chat", help="the chat ID Kit logged, such as telegram:-1001234567890")
    sub.add_parser("personas", help="list the built-in personas")
    sub.add_parser("setup", help="answer a few questions to set the bot up (writes .env)")
    dash = sub.add_parser("dashboard", help="open a page to tune, test, run and host the bot")
    dash.add_argument("--port", type=int, default=8765, help="port on 127.0.0.1 (default 8765)")
    dash.add_argument("--no-browser", action="store_true", help="print the link, don't open it")
    mcp = sub.add_parser("mcp", help="let an AI app such as Claude run and tune Kit (MCP)")
    mcp.add_argument(
        "--show-config", action="store_true", help="print what to add to your AI app's settings"
    )
    ship = sub.add_parser(
        "ship", help="send your settings and keys to your Render service and redeploy it"
    )
    ship.add_argument(
        "--service", help="the Render service's name (default: RENDER_SERVICE or kitbot)"
    )
    ship.add_argument("--no-wait", action="store_true", help="don't wait for the deploy to finish")
    ship.add_argument(
        "--env-file",
        metavar="PATH",
        help="for any other host: write the variables to this file instead of sending them",
    )
    args = parser.parse_args(argv)
    if args.command is None:
        args.command, args.only = "run", None
    return args


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ENV_FILE)
    args = parse_args(argv)
    for warning in env_file_warnings():
        print(f"warning: {warning}", file=sys.stderr)
    if args.command == "personas":
        print("\n".join(builtin_persona_names()))
        return 0
    if args.command == "allow":
        return cmd_allow(args.chat)
    if args.command == "setup":
        from .setup import run_setup

        return run_setup(args.config)
    if args.command == "dashboard":
        from .dashboard import run_dashboard

        return run_dashboard(args.config, args.port, open_browser=not args.no_browser)
    if args.command == "ship":
        return cmd_ship(args)
    if args.command == "mcp":
        from .mcp_server import run_mcp, show_client_config

        return show_client_config(args.config) if args.show_config else run_mcp(args.config)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    setup_logging(config["logging"].get("level", "INFO"))

    try:
        if args.command == "check":
            return cmd_check(config)
        bot = build_bot(config)
    except (PersonaError, ProviderError, ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.command == "console":
        adapters = [ConsoleAdapter(bot.handle, bot_name=bot.persona.name, direct=args.direct)]
        word = bot.persona.trigger_words[0]
        hint = (
            "Every line goes to the bot."
            if args.direct
            else (f'Start a line with "{word}" to talk to {bot.persona.name}, as in a group chat.')
        )
        print(f"{hint} Type exit to quit.")
    else:
        try:
            names = plan_platforms(config, args.only)
            adapters = build_adapters(config, bot, names)
        except ConfigError as exc:
            message = str(exc)
            if message == NO_TOKENS and os.environ.get("PORT", "").strip() and not args.only:
                # A new host before its settings arrive: stay up so the first deploy works.
                log.warning("no chat app tokens yet; waiting for settings (kitbot ship)")
                names, adapters = [], [HealthAdapter(port=int(os.environ["PORT"]))]
            else:
                print(message if message == NO_TOKENS else f"error: {message}", file=sys.stderr)
                return 2
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        claim, taken = running.claim(names)
        if taken:
            print(
                "error: Kit is already answering on "
                + ", ".join(c.describe() for c in taken)
                + " from this folder. Stop that copy first (Ctrl+C in its terminal), or every "
                "message gets two answers.",
                file=sys.stderr,
            )
            return 2
        for warning in config_warnings(config, bot.provider):
            log.warning("%s", warning)
        chats = config["limits"].get("allowed_chats") or []
        log.info(
            "starting %s as %s; allowlist: %s",
            ", ".join(names) or "the health check only",
            bot.persona.name,
            ", ".join(chats) if chats else "empty",
        )
    try:
        return asyncio.run(serve(bot, adapters))
    except KeyboardInterrupt:
        return 0
    finally:
        if args.command != "console":
            claim.release()


if __name__ == "__main__":
    sys.exit(main())
