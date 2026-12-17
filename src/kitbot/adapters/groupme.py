"""GroupMe, over its bot callback URL and /v3/bots/post. This one needs a public HTTPS URL.

GroupMe does not sign callbacks, so the callback path carries a secret
(``/groupme/<GROUPME_CALLBACK_SECRET>``). Requests to any other path are rejected.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request

from ..core.message import PICTURE_TYPES, Image, IncomingMessage, Picture, Reply
from .base import Adapter

log = logging.getLogger("kitbot.groupme")

POST_URL = "https://api.groupme.com/v3/bots/post"
IMAGE_SERVICE_URL = "https://image.groupme.com/pictures"


class _Server(uvicorn.Server):
    """A uvicorn server that leaves signal handling to the app."""

    def install_signal_handlers(self) -> None:
        return None

    @contextlib.contextmanager
    def capture_signals(self):
        yield


class GroupMeAdapter(Adapter):
    platform = "groupme"
    max_message_chars = 1000

    def __init__(
        self,
        handler,
        settings=None,
        callback_secret: str = "",
        default_bot_id: str | None = None,
        access_token: str | None = None,
        http: httpx.AsyncClient | None = None,
        bots: dict[str, str] | None = None,
    ):
        super().__init__(handler, settings)
        self.callback_secret = callback_secret
        self.bots = {str(k): str(v) for k, v in (bots or {}).items()}
        # With a group-to-bot map, only mapped groups are answered: a fallback bot would post
        # one group's conversation into another group.
        self.default_bot_id = None if self.bots else default_bot_id
        self.access_token = access_token
        self.http = http or httpx.AsyncClient(timeout=30)
        self._tasks: set[asyncio.Task] = set()
        self.web = self.build_app()

    def build_app(self) -> FastAPI:
        web = FastAPI(
            docs_url=None,
            redoc_url=None,
            openapi_url=None,
            telemetry={"auto_configure": False},
        )

        @web.get("/healthz")
        async def healthz() -> dict:
            return {"ok": True}

        @web.post("/groupme/{secret}")
        async def callback(secret: str, request: Request) -> dict:
            if not hmac.compare_digest(secret.encode(), self.callback_secret.encode()):
                log.warning("groupme: rejected a callback with the wrong secret")
                raise HTTPException(status_code=404)
            try:
                payload = await request.json()
            except ValueError as exc:
                raise HTTPException(status_code=400) from exc
            if isinstance(payload, dict):
                task = asyncio.create_task(self.handle_callback(payload))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
            return {"ok": True}

        return web

    async def run(self) -> None:
        host = self.settings.get("host", "0.0.0.0")
        port = int(self.settings.get("port", 8080))
        server = _Server(
            uvicorn.Config(
                self.web,
                host=host,
                port=port,
                log_level="warning",
                access_log=False,
                lifespan="off",
            )
        )
        log.info("groupme: listening on %s:%d (callback path /groupme/<secret>)", host, port)

        async def serve() -> None:
            # uvicorn calls sys.exit() when it can't bind, which would stop every platform.
            try:
                await server.serve()
            except SystemExit:
                raise RuntimeError(
                    f"could not listen on port {port}; another program may be using it "
                    "(set PORT in .env to use a different port)"
                ) from None

        serving = asyncio.create_task(serve())
        try:
            await asyncio.shield(serving)
        except asyncio.CancelledError:
            server.should_exit = True
            await serving
            raise
        finally:
            await self.http.aclose()

    def bot_id_for(self, group_id: str) -> str | None:
        return self.bots.get(group_id) or self.default_bot_id

    @staticmethod
    def parse_bots(value: str) -> dict[str, str]:
        """Parse GROUPME_BOTS, a comma-separated list of group_id:bot_id pairs."""
        bots = {}
        for pair in value.replace("\n", ",").split(","):
            if not pair.strip():
                continue
            group, sep, bot = pair.strip().partition(":")
            if not sep or not group.strip() or not bot.strip():
                raise ValueError("GROUPME_BOTS must look like group_id:bot_id,group_id:bot_id")
            bots[group.strip()] = bot.strip()
        return bots

    async def handle_callback(self, payload: dict) -> None:
        if payload.get("sender_type") != "user":
            return
        group_id = str(payload.get("group_id") or "")
        bot_id = self.bot_id_for(group_id)
        if not group_id or not bot_id:
            log.info("groupme: no bot for group %s; add it to GROUPME_BOTS", group_id or "?")
            return
        msg = IncomingMessage(
            platform=self.platform,
            chat_id=group_id,
            user_id=str(payload.get("user_id") or payload.get("sender_id") or ""),
            user_name=str(payload.get("name") or "someone"),
            text=str(payload.get("text") or ""),
            message_id=str(payload.get("id") or "") or None,
            pictures=self.pictures_in(payload),
        )
        reply = await self.dispatch(msg)
        if reply:
            await self.send(bot_id, reply)

    def pictures_in(self, payload: dict) -> tuple[Picture, ...]:
        """Pictures posted with the message. GroupMe serves them from public URLs."""
        pictures = []
        for item in payload.get("attachments") or []:
            url = item.get("url") if isinstance(item, dict) else None
            if item.get("type") != "image" or not str(url or "").startswith("https://"):
                continue

            async def fetch(url=url) -> Image:
                response = await self.http.get(url, follow_redirects=True)
                response.raise_for_status()
                mime = response.headers.get("content-type", "").split(";")[0]
                return Image(
                    data=response.content, mime_type=mime if mime in PICTURE_TYPES else "image/jpeg"
                )

            pictures.append(Picture(fetch))
        return tuple(pictures)

    async def send(self, bot_id: str, reply: Reply) -> None:
        text = reply.text
        if reply.video and reply.video.url:
            # GroupMe's bot API can't post a video file, so the clip goes out as a link.
            text = f"{text}\n{reply.video.url}".strip()
        picture_url = None
        if reply.image:
            picture_url = await self.upload_image(reply.image.data, reply.image.mime_type)
            if picture_url is None and reply.image.url:
                text = f"{text}\n{reply.image.url}".strip()
            elif picture_url is None:
                text = (f"{text}\n" if text else "") + (
                    "(I made an image, but posting images to GroupMe needs GROUPME_ACCESS_TOKEN.)"
                )
        chunks = self.chunks(text) or [""]
        for i, chunk in enumerate(chunks):
            body = {"bot_id": bot_id, "text": chunk}
            if i == 0 and picture_url:
                body["picture_url"] = picture_url
            if not chunk and "picture_url" not in body:
                continue
            try:
                response = await self.http.post(POST_URL, json=body)
                if response.status_code >= 300:
                    log.warning("groupme: post failed with HTTP %d", response.status_code)
            except httpx.HTTPError as exc:
                log.warning("groupme: post failed: %s", type(exc).__name__)

    async def upload_image(self, data: bytes | None, mime_type: str) -> str | None:
        if not data or not self.access_token:
            return None
        try:
            response = await self.http.post(
                IMAGE_SERVICE_URL,
                content=data,
                headers={"X-Access-Token": self.access_token, "Content-Type": mime_type},
            )
            response.raise_for_status()
            return (response.json().get("payload") or {}).get("picture_url")
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("groupme: image upload failed: %s", type(exc).__name__)
            return None
