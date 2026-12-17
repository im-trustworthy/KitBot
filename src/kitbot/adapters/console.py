"""A local REPL that behaves like a group chat, for trying the bot without any chat app."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from pathlib import Path

from ..core.message import IncomingMessage, Reply
from .base import Adapter

EXIT_WORDS = {"exit", "quit", "/exit", "/quit"}


class ConsoleAdapter(Adapter):
    platform = "console"
    max_message_chars = 10_000

    def __init__(
        self,
        handler,
        settings=None,
        bot_name: str = "bot",
        direct: bool = False,
        image_dir: str = "kitbot-images",
    ):
        super().__init__(handler, settings)
        self.bot_name = bot_name
        self.direct = direct
        self.image_dir = Path(image_dir)
        self._thought = False

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        lines: asyncio.Queue[str | None] = asyncio.Queue()

        def read_stdin() -> None:
            for line in sys.stdin:
                loop.call_soon_threadsafe(lines.put_nowait, line.rstrip("\n"))
            loop.call_soon_threadsafe(lines.put_nowait, None)

        threading.Thread(target=read_stdin, name="console-stdin", daemon=True).start()
        count = 0
        prompt()
        while True:
            line = await lines.get()
            if line is None or line.strip().lower() in EXIT_WORDS:
                print()
                return
            if not line.strip():
                prompt()
                continue
            count += 1
            msg = IncomingMessage(
                platform="console",
                chat_id="local",
                user_id="you",
                user_name="You",
                text=line,
                is_direct=self.direct,
                message_id=str(count),
            )
            self._thought = False
            reply = await self.dispatch(msg, working=self._thinking)
            if reply:
                self.show(reply)
            prompt()

    async def _thinking(self) -> None:
        if not self._thought:
            self._thought = True
            print(f"  ({self.bot_name} is thinking...)", flush=True)

    def show(self, reply: Reply) -> None:
        if reply.text:
            print(f"{self.bot_name}> {reply.text}", flush=True)
        if reply.image:
            if reply.image.data:
                self.image_dir.mkdir(parents=True, exist_ok=True)
                name = f"{time.strftime('%Y%m%d-%H%M%S')}-{reply.image.filename}"
                path = self.image_dir / name
                path.write_bytes(reply.image.data)
                print(f"{self.bot_name}> [image saved to {path}]", flush=True)
            elif reply.image.url:
                print(f"{self.bot_name}> [image] {reply.image.url}", flush=True)
        if reply.video:
            if reply.video.data:
                self.image_dir.mkdir(parents=True, exist_ok=True)
                path = self.image_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{reply.video.filename}"
                path.write_bytes(reply.video.data)
                print(f"{self.bot_name}> [video saved to {path}]", flush=True)
            elif reply.video.url:
                print(f"{self.bot_name}> [video] {reply.video.url}", flush=True)


def prompt() -> None:
    print("you> ", end="", flush=True)
