"""Platform adapters. Each one is imported only when its platform is turned on."""

from __future__ import annotations

import os

from .base import Adapter, Handler


def build_adapter(name: str, handler: Handler, settings: dict) -> Adapter:
    env = os.environ
    if name == "telegram":
        from .telegram import TelegramAdapter

        return TelegramAdapter(handler, settings, token=env["TELEGRAM_BOT_TOKEN"])
    if name == "discord":
        from .discord import DiscordAdapter

        return DiscordAdapter(handler, settings, token=env["DISCORD_BOT_TOKEN"])
    if name == "slack":
        from .slack import SlackAdapter

        return SlackAdapter(
            handler, settings, bot_token=env["SLACK_BOT_TOKEN"], app_token=env["SLACK_APP_TOKEN"]
        )
    if name == "groupme":
        from .groupme import GroupMeAdapter

        return GroupMeAdapter(
            handler,
            settings,
            callback_secret=env["GROUPME_CALLBACK_SECRET"],
            default_bot_id=env.get("GROUPME_BOT_ID") or None,
            access_token=env.get("GROUPME_ACCESS_TOKEN") or None,
            bots=GroupMeAdapter.parse_bots(env.get("GROUPME_BOTS", "")),
        )
    raise ValueError(f"unknown platform '{name}'")


__all__ = ["Adapter", "Handler", "build_adapter"]
