"""Discord, over the gateway with discord.py. No public URL is needed."""

from __future__ import annotations

import io
import logging
import re

import discord

from ..core.message import IncomingMessage, Reply
from .base import Adapter

log = logging.getLogger("kitbot.discord")


class DiscordAdapter(Adapter):
    platform = "discord"
    max_message_chars = 2000

    def __init__(self, handler, settings=None, token: str = ""):
        super().__init__(handler, settings)
        self.token = token
        intents = discord.Intents.default()
        intents.message_content = bool(self.settings.get("message_content", True))
        self.client = discord.Client(intents=intents)
        self.client.event(self.on_ready)
        self.client.event(self.on_message)

    async def run(self) -> None:
        try:
            await self.client.start(self.token)
        finally:
            if not self.client.is_closed():
                await self.client.close()

    async def on_ready(self) -> None:
        log.info("discord: connected as %s", self.client.user)

    async def on_message(self, message: discord.Message) -> None:
        me = self.client.user
        if me is None or message.author.bot or message.author.id == me.id:
            return
        addressed = me in message.mentions
        ref = message.reference
        if ref and isinstance(ref.resolved, discord.Message) and ref.resolved.author.id == me.id:
            addressed = True
        text = message.content or ""
        if addressed:
            text = re.sub(rf"<@!?{me.id}>", " ", text)
            text = " ".join(text.split())

        channel = message.channel
        scope = []
        if message.guild:
            scope.append(str(message.guild.id))
        parent_id = getattr(channel, "parent_id", None)
        if parent_id:
            scope.append(str(parent_id))
        msg = IncomingMessage(
            platform=self.platform,
            chat_id=str(channel.id),
            user_id=str(message.author.id),
            user_name=message.author.display_name,
            text=text,
            addressed=addressed,
            is_direct=isinstance(channel, discord.DMChannel),
            scope_ids=tuple(scope),
            message_id=str(message.id),
        )

        async def typing() -> None:
            await channel.typing()

        reply = await self.dispatch(msg, working=typing)
        if reply:
            await self._send(message, reply)

    async def _send(self, message: discord.Message, reply: Reply) -> None:
        no_ping = discord.AllowedMentions(
            everyone=False, roles=False, users=False, replied_user=False
        )
        try:
            chunks = self.chunks(reply.text)
            file = None
            if reply.image and reply.image.data:
                file = discord.File(io.BytesIO(reply.image.data), filename=reply.image.filename)
            elif reply.image and reply.image.url:
                chunks.append(reply.image.url)
            if not chunks and file is None:
                return
            first = chunks.pop(0) if chunks else None
            # No pings, and no link previews: source and song.link URLs stay plain links.
            kwargs = {"allowed_mentions": no_ping, "suppress_embeds": True}
            if file is not None:
                kwargs["file"] = file
            await message.reply(first, mention_author=False, **kwargs)
            for chunk in chunks:
                await message.channel.send(chunk, allowed_mentions=no_ping, suppress_embeds=True)
        except discord.DiscordException as exc:
            log.warning("discord: send failed: %s", exc)
