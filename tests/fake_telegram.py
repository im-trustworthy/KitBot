"""A stand-in for Telegram's Bot API, served on this machine.

It answers the HTTP calls python-telegram-bot makes, hands the bot the messages a test "says"
through getUpdates, and records everything the bot sends back. Kit reaches it through the
`platforms.telegram.api_url` setting, so its real Telegram code runs without a Telegram
account or a network connection.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import re
import time

from aiohttp import web

BOT = {
    "id": 999,
    "is_bot": True,
    "first_name": "Kit",
    "username": "kit_test_bot",
    "can_join_groups": True,
    "can_read_all_group_messages": True,
    "supports_inline_queries": False,
}
PERSON = {"id": 42, "is_bot": False, "first_name": "Sam"}
GROUP = -100123
TEXT_KEYS = {"text", "caption", "title"}
SENDS = {"sendMessage", "sendPhoto", "sendVideo", "sendDocument"}
ENTITY_RE = re.compile(r"(?P<command>^/\w+(?:@\w+)?)|(?P<mention>@\w+)")


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def entities(text: str) -> list[dict]:
    """The entities Telegram attaches: bot commands at the start, and @mentions."""
    found = []
    for match in ENTITY_RE.finditer(text):
        kind = "bot_command" if match.group("command") else "mention"
        start = _utf16(text[: match.start()])
        found.append({"type": kind, "offset": start, "length": _utf16(match.group(0))})
    return found


class FakeTelegram:
    def __init__(self, token: str = "123456:test-token"):
        self.token = token
        self.updates: list[dict] = []
        self.calls: list[dict] = []
        self.files: dict[str, bytes] = {}
        self.url = ""
        self._ids = itertools.count(1)
        self._new = asyncio.Event()
        self._polling = asyncio.Event()
        self._runner: web.AppRunner | None = None

    async def start(self, port: int = 0) -> str:
        app = web.Application(client_max_size=50 * 1024 * 1024)
        app.router.add_route("*", "/bot{token}/{method}", self._api)
        app.router.add_get("/file/bot{token}/{path:.+}", self._file)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", port)
        await site.start()
        port = self._runner.addresses[0][1]
        self.url = f"http://127.0.0.1:{port}"
        return self.url

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()

    # What people in the chat do.

    def say(
        self,
        text: str = "",
        chat_id: int = GROUP,
        user: dict = PERSON,
        reply_to: dict | None = None,
        photo: bytes | None = None,
    ) -> dict:
        """Someone sends a message (or a photo with a caption). Returns it, to reply to."""
        message_id = next(self._ids)
        chat = {"id": chat_id, "type": "private" if chat_id > 0 else "supergroup"}
        chat.update({"first_name": user["first_name"]} if chat_id > 0 else {"title": "Test"})
        message = {"message_id": message_id, "date": int(time.time()), "chat": chat}
        message["from"] = user
        key = "caption" if photo is not None else "text"
        if text:
            message[key] = text
            if found := entities(text):
                message["caption_entities" if photo is not None else "entities"] = found
        if photo is not None:
            file_id = f"photo-{message_id}"
            self.files[file_id] = photo
            size = {"file_id": file_id, "file_unique_id": file_id, "file_size": len(photo)}
            message["photo"] = [{**size, "width": 64, "height": 64}]
        if reply_to is not None:
            message["reply_to_message"] = reply_to
        self.updates.append({"update_id": next(self._ids), "message": message})
        self._new.set()
        return message

    # What the bot did.

    def sent(self, *methods: str) -> list[dict]:
        wanted = set(methods) or SENDS
        return [c for c in self.calls if c["method"] in wanted]

    async def wait_sent(self, count: int = 1, *methods: str, timeout: float = 10) -> list[dict]:
        deadline = time.monotonic() + timeout
        while len(self.sent(*methods)) < count:
            if time.monotonic() > deadline:
                raise TimeoutError(f"the bot sent {self.sent(*methods)}, wanted {count}")
            await asyncio.sleep(0.02)
        return self.sent(*methods)

    async def wait_polling(self, timeout: float = 10) -> None:
        await asyncio.wait_for(self._polling.wait(), timeout)

    # The Bot API.

    async def _params(self, request: web.Request) -> dict:
        params = {}
        form = await request.post()
        for key, value in form.items():
            if isinstance(value, web.FileField):
                params[key] = value.file.read()
            elif key in TEXT_KEYS:
                params[key] = value
            else:
                try:
                    params[key] = json.loads(value)
                except ValueError:
                    params[key] = value
        return params

    async def _api(self, request: web.Request) -> web.Response:
        if request.match_info["token"] != self.token:
            body = {"ok": False, "error_code": 401, "description": "Unauthorized"}
            return web.json_response(body, status=401)
        method = request.match_info["method"]
        params = await self._params(request)
        if method == "getUpdates":
            return web.json_response({"ok": True, "result": await self._get_updates(params)})
        self.calls.append({"method": method, **params})
        if method == "getMe":
            result = BOT
        elif method == "deleteWebhook":
            if params.get("drop_pending_updates"):
                self.updates.clear()
            result = True
        elif method == "getFile":
            file_id = params["file_id"]
            result = {
                "file_id": file_id,
                "file_unique_id": file_id,
                "file_size": len(self.files.get(file_id, b"")),
                "file_path": f"photos/{file_id}.jpg",
            }
        elif method in SENDS:
            result = self._bot_message(params)
        else:
            result = True
        return web.json_response({"ok": True, "result": result})

    async def _get_updates(self, params: dict) -> list[dict]:
        self._polling.set()
        offset = int(params.get("offset") or 0)
        self.updates = [u for u in self.updates if u["update_id"] >= offset]
        if not self.updates:
            self._new.clear()
            wait = min(float(params.get("timeout") or 0), 0.5)
            try:
                await asyncio.wait_for(self._new.wait(), wait)
            except TimeoutError:
                return []
        return list(self.updates)

    def _bot_message(self, params: dict) -> dict:
        chat_id = int(params["chat_id"])
        chat = {"id": chat_id, "type": "private" if chat_id > 0 else "supergroup"}
        message = {"message_id": next(self._ids), "date": int(time.time()), "chat": chat}
        message["from"] = BOT
        if params.get("text"):
            message["text"] = params["text"]
        if params.get("caption"):
            message["caption"] = params["caption"]
        return message

    async def _file(self, request: web.Request) -> web.Response:
        if request.match_info["token"] != self.token:
            return web.Response(status=401)
        file_id = request.match_info["path"].rsplit("/", 1)[-1].removesuffix(".jpg")
        if file_id not in self.files:
            return web.Response(status=404)
        return web.Response(body=self.files[file_id], content_type="image/jpeg")
