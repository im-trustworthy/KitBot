"""A bare health check for hosts that expect a web port, such as Render.

When the host sets PORT and GroupMe (which has its own web server) is off, Kit answers
any request on that port with 200 "ok", so the host sees the bot as up. It reads nothing but
the request line, and never touches chat traffic.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from .base import Adapter

log = logging.getLogger("kitbot")

RESPONSE = (
    b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 2\r\n"
    b"Connection: close\r\n\r\nok"
)


class HealthAdapter(Adapter):
    platform = "health"

    def __init__(self, handler=None, settings=None, host: str = "0.0.0.0", port: int = 8080):
        super().__init__(handler, settings)
        self.host = host
        self.port = port

    async def run(self) -> None:
        try:
            server = await asyncio.start_server(self._answer, self.host, self.port)
        except OSError as exc:
            raise RuntimeError(f"could not listen on port {self.port}: {exc.strerror}") from None
        log.info("health check listening on %s:%d", self.host, self.port)
        async with server:
            await server.serve_forever()

    async def _answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            with contextlib.suppress(TimeoutError, ConnectionError, ValueError):
                await asyncio.wait_for(reader.readline(), timeout=5)
            writer.write(RESPONSE)
            with contextlib.suppress(ConnectionError):
                await writer.drain()
        finally:
            writer.close()
