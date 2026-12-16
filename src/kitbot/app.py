"""Entry point: loads config, builds the bot, and runs every enabled adapter in one process."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import sys

from dotenv import load_dotenv

from . import __version__
from .adapters import build_adapter
from .adapters.console import ConsoleAdapter
from .config import PLATFORM_SECRETS, ConfigError, load_config, platform_status
from .core.bot import Bot, Features
from .core.limits import Limits
from .core.memory import Memory, SqliteMemory
from .core.persona import PersonaError, builtin_persona_names, load_persona
from .modules import MusicLinks
from .providers import ProviderError, build_provider

log = logging.getLogger("kitbot")

MIN_GROUPME_SECRET = 16


def build_bot(config: dict) -> Bot:
    persona = load_persona(config.get("persona"))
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
    stopper = asyncio.create_task(stop.wait())
    failures = 0
    pending = set(tasks)
    while pending and not stop.is_set():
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
    return 1 if failures and failures == len(tasks) else 0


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
    names = {n for group in PLATFORM_SECRETS.values() for n in group}
    names |= {"GROUPME_BOT_ID", "GROUPME_ACCESS_TOKEN", "XAI_API_KEY"}
    for name in names:
        value = os.environ.get(name, "")
        if len(value) >= 6:
            text = text.replace(value, f"<{name}>")
    return text


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, str(level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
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
    persona = load_persona(config.get("persona"))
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
    print(
        f"limits:    {lim['user_requests']} requests/user/{lim['per_seconds']}s, "
        f"${float(lim['daily_spend_usd']):.2f}/day"
    )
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
    sub.add_parser("personas", help="list the built-in personas")
    args = parser.parse_args(argv)
    if args.command is None:
        args.command, args.only = "run", None
    return args


def main(argv: list[str] | None = None) -> int:
    load_dotenv(".env")
    args = parse_args(argv)
    if args.command == "personas":
        print("\n".join(builtin_persona_names()))
        return 0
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
        status = platform_status(config)
        wanted = [p.strip() for p in (args.only or "").split(",") if p.strip()]
        problems = [f"{n}: {s}" for n, s in status.items() if s.startswith("missing")]
        problems += [f"{n}: not configured" for n in wanted if status.get(n) != "on"]
        if problems:
            print("error: " + "; ".join(problems), file=sys.stderr)
            return 2
        names = wanted or [n for n, s in status.items() if s == "on"]
        if not names:
            print(
                "No chat platform tokens found in .env. Add TELEGRAM_BOT_TOKEN (see README), "
                "or run `kitbot console` to try the bot in this terminal.",
                file=sys.stderr,
            )
            return 2
        secret = os.environ.get("GROUPME_CALLBACK_SECRET", "")
        if "groupme" in names and len(secret) < MIN_GROUPME_SECRET:
            print(
                f"error: GROUPME_CALLBACK_SECRET must be at least {MIN_GROUPME_SECRET} "
                "random characters",
                file=sys.stderr,
            )
            return 2
        adapters = [build_adapter(n, bot.handle, config["platforms"].get(n) or {}) for n in names]
        chats = config["limits"].get("allowed_chats") or []
        log.info(
            "starting %s as %s; allowlist: %s",
            ", ".join(names),
            bot.persona.name,
            ", ".join(chats) if chats else "empty",
        )
    try:
        return asyncio.run(serve(bot, adapters))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
