"""Slack, with Bolt in Socket Mode. No public URL is needed."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict

from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp
from slack_sdk.errors import SlackApiError

from ..core.message import IncomingMessage, Reply
from .base import Adapter

log = logging.getLogger("kitbot.slack")

HANDLED_SUBTYPES = {None, "thread_broadcast", "file_share"}


class SlackAdapter(Adapter):
    platform = "slack"
    max_message_chars = 3900

    def __init__(self, handler, settings=None, bot_token: str = "", app_token: str = ""):
        super().__init__(handler, settings)
        self.app_token = app_token
        self.app = AsyncApp(token=bot_token)
        self.bot_user_id: str | None = None
        self._seen: OrderedDict[str, float] = OrderedDict()
        self._names: dict[str, str] = {}
        self.app.event("app_mention")(self._on_event)
        self.app.event("message")(self._on_event)

    async def run(self) -> None:
        auth = await self.app.client.auth_test()
        self.bot_user_id = auth.get("user_id")
        log.info(
            "slack: connected to %s (team ID %s) as %s",
            auth.get("team"),
            auth.get("team_id"),
            auth.get("user"),
        )
        handler = AsyncSocketModeHandler(self.app, self.app_token)
        await handler.connect_async()
        try:
            await asyncio.Event().wait()
        finally:
            await handler.close_async()

    async def _on_event(self, event: dict, client) -> None:
        if event.get("bot_id") or event.get("subtype") not in HANDLED_SUBTYPES:
            return
        user = event.get("user")
        channel = event.get("channel")
        ts = event.get("ts")
        if not user or not channel or not ts or user == self.bot_user_id:
            return
        if self._already_seen(f"{channel}:{ts}"):
            return

        text = strip_slack_markup(event.get("text") or "")
        mention = f"<@{self.bot_user_id}>"
        addressed = event.get("type") == "app_mention" or mention in text
        if addressed:
            text = " ".join(text.replace(mention, " ").split())
        is_direct = event.get("channel_type") == "im"
        team = event.get("team")
        msg = IncomingMessage(
            platform=self.platform,
            chat_id=channel,
            user_id=user,
            user_name=await self._name(client, user),
            text=text,
            addressed=addressed,
            is_direct=is_direct,
            scope_ids=(team,) if team else (),
            message_id=ts,
        )
        reply = await self.dispatch(msg)
        if reply:
            await self._send(client, channel, event.get("thread_ts"), reply)

    async def _send(self, client, channel: str, thread_ts: str | None, reply: Reply) -> None:
        try:
            if reply.image and reply.image.data:
                await client.files_upload_v2(
                    channel=channel,
                    file=reply.image.data,
                    filename=reply.image.filename,
                    initial_comment=slack_escape(reply.text) or None,
                    thread_ts=thread_ts,
                )
                return
            text = reply.text
            if reply.image and reply.image.url:
                text = f"{text}\n{reply.image.url}".strip()
            for chunk in self.chunks(text):
                await client.chat_postMessage(
                    channel=channel,
                    text=slack_escape(chunk),
                    thread_ts=thread_ts,
                    unfurl_links=False,
                    unfurl_media=False,
                )
        except SlackApiError as exc:
            log.warning("slack: send failed: %s", exc.response.get("error"))

    async def _name(self, client, user: str) -> str:
        if user in self._names:
            return self._names[user]
        name = "someone"
        try:
            info = await client.users_info(user=user)
            profile = (info.get("user") or {}).get("profile") or {}
            name = profile.get("display_name") or profile.get("real_name") or name
        except SlackApiError:
            log.debug("slack: users_info failed; add the users:read scope to show names")
        self._names[user] = name
        return name

    def _already_seen(self, key: str) -> bool:
        """Slack sends both app_mention and message for one @mention; handle it once."""
        now = time.monotonic()
        while self._seen and now - next(iter(self._seen.values())) > 600:
            self._seen.popitem(last=False)
        if key in self._seen:
            return True
        self._seen[key] = now
        return False


def strip_slack_markup(text: str) -> str:
    """Turn <http://x|label> links and <#C1|name> channel refs into plain text."""
    text = re.sub(r"<(https?://[^|>]+)\|[^>]+>", r"\1", text)
    text = re.sub(r"<(https?://[^>]+)>", r"\1", text)
    text = re.sub(r"<#[A-Z0-9]+\|([^>]+)>", r"#\1", text)
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def slack_escape(text: str) -> str:
    """Escape &, < and > so model output can't become an @channel ping or a disguised link."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
