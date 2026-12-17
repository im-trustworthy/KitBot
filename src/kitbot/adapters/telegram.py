"""Telegram, over the Bot API with long polling. No public URL is needed."""

from __future__ import annotations

import asyncio
import logging
import re

from telegram import (
    BotCommand,
    LinkPreviewOptions,
    Message,
    MessageEntity,
    ReplyParameters,
    Update,
)
from telegram.constants import ChatAction, ChatType
from telegram.error import TelegramError
from telegram.ext import Application, ContextTypes, MessageHandler, filters

from ..core.message import MAX_PICTURE_BYTES, PICTURE_TYPES, Image, IncomingMessage, Picture, Reply
from .base import Adapter

log = logging.getLogger("kitbot.telegram")

COMMANDS = [
    BotCommand("ask", "Ask a question"),
    BotCommand("image", "Make an image"),
    BotCommand("video", "Make a short video"),
    BotCommand("forget", "Forget this chat's conversation"),
    BotCommand("help", "How to talk to me"),
]
COMMAND_RE = re.compile(r"^/\w+@(\w+)")
CAPTION_LIMIT = 1024


# New messages only: an edit to "kit ..." must not get a second, billed answer.
NEW_MESSAGES = (filters.TEXT | filters.CAPTION) & filters.UpdateType.MESSAGE


def pictures_in(message: Message, bot) -> tuple[Picture, ...]:
    """The photo (or image file) sent with the message, or with the message it replies to."""
    pictures = []
    for source in (message, message.reply_to_message):
        if source is None:
            continue
        file_id, size, mime = None, 0, "image/jpeg"
        if source.photo:
            largest = source.photo[-1]
            file_id, size = largest.file_id, largest.file_size or 0
        elif source.document and source.document.mime_type in PICTURE_TYPES:
            doc = source.document
            file_id, size, mime = doc.file_id, doc.file_size or 0, doc.mime_type
        if not file_id or size > MAX_PICTURE_BYTES:
            continue

        async def fetch(file_id=file_id, mime=mime) -> Image:
            file = await bot.get_file(file_id)
            return Image(data=bytes(await file.download_as_bytearray()), mime_type=mime)

        pictures.append(Picture(fetch))
    return tuple(pictures)


class TelegramAdapter(Adapter):
    platform = "telegram"
    max_message_chars = 4096

    def __init__(self, handler, settings=None, token: str = ""):
        super().__init__(handler, settings)
        self.token = token
        self.app: Application | None = None

    async def run(self) -> None:
        builder = Application.builder().token(self.token).concurrent_updates(True)
        api_url = str(self.settings.get("api_url") or "").rstrip("/")
        if api_url:
            # A self-hosted Bot API server serves the same paths as Telegram's own.
            builder = builder.base_url(f"{api_url}/bot").base_file_url(f"{api_url}/file/bot")
        self.app = builder.build()
        self.app.add_handler(MessageHandler(NEW_MESSAGES, self._on_message))
        async with self.app:
            await self.app.start()
            await self.app.updater.start_polling(drop_pending_updates=True)
            me = self.app.bot
            log.info("telegram: connected as @%s", me.username)
            try:
                await me.set_my_commands(COMMANDS)
            except TelegramError:
                log.debug("telegram: could not register commands", exc_info=True)
            try:
                await asyncio.Event().wait()
            finally:
                await self.app.updater.stop()
                await self.app.stop()

    async def _on_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        user = update.effective_user
        if message is None or user is None or user.is_bot:
            return
        text = message.text or message.caption or ""
        bot = context.bot
        username = (bot.username or "").lower()

        command = COMMAND_RE.match(text)
        if command and command.group(1).lower() != username:
            return

        addressed = False
        types = [MessageEntity.MENTION, MessageEntity.TEXT_MENTION]
        entities = (
            message.parse_entities(types) if message.text else message.parse_caption_entities(types)
        )
        for entity, value in entities.items():
            if entity.type == MessageEntity.MENTION and value.lower() == f"@{username}":
                addressed = True
                text = text.replace(value, " ", 1)
            elif (
                entity.type == MessageEntity.TEXT_MENTION
                and entity.user
                and entity.user.id == bot.id
            ):
                addressed = True
        replied = message.reply_to_message
        if replied and replied.from_user and replied.from_user.id == bot.id:
            addressed = True

        msg = IncomingMessage(
            platform=self.platform,
            chat_id=str(message.chat_id),
            user_id=str(user.id),
            user_name=user.first_name or user.username or "someone",
            text=" ".join(text.split()) if addressed else text,
            addressed=addressed,
            is_direct=message.chat.type == ChatType.PRIVATE,
            message_id=str(message.message_id),
            pictures=pictures_in(message, bot),
        )

        async def typing() -> None:
            await bot.send_chat_action(message.chat_id, ChatAction.TYPING)

        reply = await self.dispatch(msg, working=typing)
        if reply:
            await self._send(bot, message.chat_id, reply)

    async def _send(self, bot, chat_id: int, reply: Reply) -> None:
        reply_params = None
        if reply.reply_to:
            reply_params = ReplyParameters(
                message_id=int(reply.reply_to), allow_sending_without_reply=True
            )
        no_preview = LinkPreviewOptions(is_disabled=True)
        try:
            if reply.video and (reply.video.data or reply.video.url):
                caption = reply.text if len(reply.text) <= CAPTION_LIMIT else None
                await bot.send_video(
                    chat_id,
                    video=reply.video.data or reply.video.url,
                    caption=caption or None,
                    reply_parameters=reply_params,
                    supports_streaming=True,
                )
                if caption is not None or not reply.text:
                    return
            if reply.image and (reply.image.data or reply.image.url):
                caption = reply.text if len(reply.text) <= CAPTION_LIMIT else None
                await bot.send_photo(
                    chat_id,
                    photo=reply.image.data or reply.image.url,
                    caption=caption or None,
                    reply_parameters=reply_params,
                )
                if caption is not None or not reply.text:
                    return
            for i, chunk in enumerate(self.chunks(reply.text)):
                await bot.send_message(
                    chat_id,
                    chunk,
                    link_preview_options=no_preview,
                    reply_parameters=reply_params if i == 0 else None,
                )
        except TelegramError as exc:
            log.warning("telegram: send failed: %s", exc)
