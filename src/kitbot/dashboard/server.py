"""`kitbot dashboard`: a page on this computer for setting Kit up, trying it, running it and
putting it online.

It listens on 127.0.0.1 only. Every API call needs the random token printed when it starts
(the page receives it in the address's #fragment, which browsers never send to a server),
and requests naming any other host are refused, so other web pages can't reach it.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import secrets
import signal
import sys
import time
import webbrowser
from collections import deque
from importlib import resources
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .. import hosting, running
from ..app import configured_persona
from ..config import (
    PLATFORM_SECRETS,
    REASONING_EFFORTS,
    VIDEO_RESOLUTIONS,
    ConfigError,
    load_config,
    platform_status,
)
from ..core.bot import Bot, Features
from ..core.limits import Limits
from ..core.memory import Memory
from ..core.message import Image, IncomingMessage, Picture
from ..core.persona import TUNABLE, PersonaError, load_persona
from ..providers import ProviderError, build_provider
from .settings import SettingsStore, persona_choices

log = logging.getLogger("kitbot.dashboard")

DEFAULT_PORT = 8765
LOG_LINES = 500
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class BotRunner:
    """Runs `kitbot run` as a child process and keeps the end of its log."""

    def __init__(self, config_path: str | None = None):
        self.config_path = config_path
        self.proc: asyncio.subprocess.Process | None = None
        self.lines: deque[tuple[int, str]] = deque(maxlen=LOG_LINES)
        self.count = 0
        self.started_at: float | None = None
        self.exit_code: int | None = None
        self._reader: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    def note(self, text: str) -> None:
        self.count += 1
        self.lines.append((self.count, text))

    async def start(self) -> None:
        if self.running:
            return
        args = [sys.executable, "-m", "kitbot"]
        if self.config_path:
            args += ["--config", self.config_path]
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        env.pop("PORT", None)  # the health check is for hosts, not this computer
        self.proc = await asyncio.create_subprocess_exec(
            *args,
            "run",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )
        self.started_at, self.exit_code = time.time(), None
        self.note("-- starting Kit --")
        self._reader = asyncio.create_task(self._read(self.proc))

    async def _read(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        async for raw in proc.stdout:
            self.note(raw.decode("utf-8", "replace").rstrip())
        self.exit_code = await proc.wait()
        self.note(f"-- Kit stopped (exit code {self.exit_code}) --")

    async def stop(self) -> None:
        proc = self.proc
        if proc is None or proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            proc.send_signal(signal.SIGINT)
        try:
            await asyncio.wait_for(proc.wait(), timeout=10)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
        if self._reader:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._reader, timeout=2)

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    def since(self, after: int) -> list[dict]:
        return [{"n": n, "text": text} for n, text in self.lines if n > after]


class _Problems(logging.Handler):
    """Collects the warnings logged while the test chat answers, so the page can say why a
    reply failed. Provider errors never include the prompt, so they're safe to show."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


class TestChat:
    """The dashboard's own chat with Kit, using the settings on the page, saved or not.
    It counts against a daily cap of its own, set from the page's cap."""

    def __init__(self) -> None:
        self.memory = Memory(6)
        self.limits = Limits(allowed_chats=["console:dashboard"])
        self.bot: Bot | None = None
        self.key: str | None = None

    async def reply(self, config: dict, text: str, picture: Image | None) -> dict:
        key = json.dumps(
            {k: config.get(k) for k in ("name", "persona", "personality", "provider", "features")},
            sort_keys=True,
            default=str,
        )
        if key != self.key or self.bot is None:
            if self.bot is not None:
                await self.bot.aclose()
            feats = config["features"]
            self.memory.max_turns = max(0, int(feats.get("memory_turns", 6)))
            self.bot = Bot(
                configured_persona(config),
                build_provider(config["provider"]),
                self.memory,
                self.limits,
                Features(
                    web_search=bool(feats.get("web_search")),
                    x_search=bool(feats.get("x_search")),
                    images=bool(feats.get("images")),
                    show_sources=bool(feats.get("show_sources", True)),
                    max_sources=int(feats.get("max_sources", 3)),
                    image_edits=bool(feats.get("image_edits")),
                    see_images=bool(feats.get("see_images")),
                    videos=bool(feats.get("videos")),
                ),
            )
            self.key = key
        self.limits.daily_spend_usd = float(config["limits"].get("daily_spend_usd") or 0)
        pictures = ()
        if picture is not None:

            async def fetch() -> Image:
                return picture

            pictures = (Picture(fetch),)
        msg = IncomingMessage(
            platform="console",
            chat_id="dashboard",
            user_id="you",
            user_name="You",
            text=text,
            is_direct=True,
            pictures=pictures,
        )
        before = self.limits.spent_today
        problems = _Problems()
        logger = logging.getLogger("kitbot")
        logger.addHandler(problems)
        try:
            reply = await self.bot.handle(msg)
        finally:
            logger.removeHandler(problems)
        out: dict[str, Any] = {
            "text": reply.text if reply else "",
            "cost": round(self.limits.spent_today - before, 5),
            "spent_today": round(self.limits.spent_today, 5),
        }
        if problems.messages:
            out["detail"] = problems.messages[-1]
        if reply and reply.image:
            out["image"] = reply.image.data_uri() if reply.image.data else reply.image.url
        if reply and reply.video:
            video = reply.video
            out["video"] = (
                f"data:{video.mime_type};base64,{base64.b64encode(video.data).decode()}"
                if video.data
                else video.url
            )
        return out

    def forget(self) -> None:
        self.memory.forget("console:dashboard")

    async def aclose(self) -> None:
        if self.bot is not None:
            await self.bot.aclose()


class Dashboard:
    def __init__(self, config_path: str | None = None, port: int = DEFAULT_PORT):
        self.port = port
        self.token = secrets.token_urlsafe(24)
        self.store = SettingsStore(config_path)
        self.runner = BotRunner(config_path)
        self.chat = TestChat()
        self.deploy: hosting.Deploy | None = None
        self.deploy_note = ""

    def secret_names(self) -> list[str]:
        config = load_config(self.store.explicit)
        return [*hosting.secret_names(config), hosting.RENDER_KEY_ENV]

    def outside(self) -> list[running.Copy]:
        """Chat apps that a Kit started elsewhere (a terminal, another dashboard) is answering
        on from this folder."""
        ours = self.runner.proc.pid if self.runner.running and self.runner.proc else None
        return [c for c in running.running() if c.pid != ours]

    def bot_state(self) -> dict:
        return {
            "running": self.runner.running,
            "started_at": self.runner.started_at,
            "exit_code": self.runner.exit_code,
            "outside": [c.as_dict() for c in self.outside()],
        }

    def outside_error(self) -> ConfigError | None:
        outside = self.outside()
        if not outside or self.runner.running:
            return None
        return ConfigError(
            "Kit is already running outside the dashboard on "
            + ", ".join(c.describe() for c in outside)
            + ". Stop that copy first (Ctrl+C in its terminal), or every message gets two "
            "answers."
        )

    def state(self) -> dict:
        config = load_config(self.store.explicit)
        settings = self.store.current()
        return {
            "settings": settings,
            "personas": persona_choices(config.get("persona")),
            "persona_name": load_persona(config.get("persona")).name,
            "persona_values": persona_values(config.get("persona")),
            "provider_kind": config["provider"]["kind"],
            "efforts": list(REASONING_EFFORTS),
            "resolutions": list(VIDEO_RESOLUTIONS),
            "secrets": {n: bool(os.environ.get(n, "").strip()) for n in self.secret_names()},
            "platforms": platform_status(config),
            "platform_secrets": {p: list(names) for p, names in PLATFORM_SECRETS.items()},
            "bot": self.bot_state(),
            "render_service": hosting.service_name(),
            "config_path": str(self.store.config_path),
            "test_spent_today": round(self.chat.limits.spent_today, 5),
        }

    async def models(self) -> dict:
        config = load_config(self.store.explicit)
        provider = config["provider"]
        if provider["kind"] != "xai":
            return {}
        key = os.environ.get(provider.get("api_key_env") or "XAI_API_KEY", "").strip()
        if not key:
            return {}
        base = (provider.get("base_url") or "https://api.x.ai/v1").rstrip("/")
        out: dict[str, list[str]] = {}
        async with httpx.AsyncClient(
            timeout=15, headers={"Authorization": f"Bearer {key}"}
        ) as http:
            for kind, path in (
                ("chat", "/language-models"),
                ("image", "/image-generation-models"),
                ("video", "/video-generation-models"),
            ):
                try:
                    response = await http.get(base + path)
                    response.raise_for_status()
                    items = response.json().get("models") or []
                except (httpx.HTTPError, ValueError):
                    continue
                out[kind] = sorted(str(m.get("id")) for m in items if m.get("id"))
        return out


def create_app(dash: Dashboard) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        await dash.runner.stop()
        await dash.chat.aclose()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    hosts = {f"127.0.0.1:{dash.port}", f"localhost:{dash.port}"}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host") not in hosts:
            return JSONResponse({"error": "wrong host"}, status_code=403)
        if request.url.path.startswith("/api/"):
            given = request.headers.get("x-kit-token", "")
            if not secrets.compare_digest(given, dash.token):
                return JSONResponse({"error": "missing or wrong token"}, status_code=401)
        return await call_next(request)

    @app.exception_handler(ConfigError)
    @app.exception_handler(PersonaError)
    @app.exception_handler(hosting.HostingError)
    async def bad_settings(request: Request, exc: Exception):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.get("/", response_class=HTMLResponse)
    async def page() -> str:
        return resources.files("kitbot.dashboard").joinpath("index.html").read_text("utf-8")

    @app.get("/api/state")
    async def state():
        return dash.state()

    @app.get("/api/models")
    async def models():
        return await dash.models()

    @app.post("/api/settings")
    async def save(request: Request):
        body = await request.json()
        saved = dash.store.save(body.get("settings") or {})
        restarted = dash.runner.running
        if restarted:
            await dash.runner.restart()
        log.info("settings saved to %s", ", ".join(saved))
        return {**dash.state(), "saved": saved, "restarted": restarted}

    @app.post("/api/secrets")
    async def save_secrets(request: Request):
        body = await request.json()
        saved = dash.store.save_secrets(body.get("values") or {}, set(dash.secret_names()))
        if body.get("render_service") is not None:
            from ..envfile import update_env

            name = str(body["render_service"]).strip()
            update_env(dash.store.env_path, {hosting.RENDER_SERVICE_ENV: name})
            os.environ[hosting.RENDER_SERVICE_ENV] = name
        if saved and dash.runner.running:
            await dash.runner.restart()
        return {**dash.state(), "saved": saved}

    @app.post("/api/test")
    async def test(request: Request):
        body = await request.json()
        config = dash.store.candidate(body.get("settings") or {})
        picture = None
        if body.get("picture"):
            picture = decode_picture(str(body["picture"]))
        try:
            return await dash.chat.reply(config, str(body.get("text") or "").strip(), picture)
        except ProviderError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/test/forget")
    async def forget():
        dash.chat.forget()
        return {"ok": True}

    @app.post("/api/bot/start")
    async def start():
        problem = dash.outside_error()
        if problem:
            raise problem
        await dash.runner.start()
        return dash.bot_state()

    @app.post("/api/bot/stop")
    async def stop():
        await dash.runner.stop()
        return dash.bot_state()

    @app.get("/api/bot/log")
    async def bot_log(after: int = 0):
        bot = dash.bot_state()
        return {
            "lines": dash.runner.since(after),
            "running": bot["running"],
            "outside": bot["outside"],
        }

    @app.post("/api/host/env")
    async def host_env():
        env = hosting.host_env(dash.store.explicit)
        return {"block": hosting.env_block(env), "names": list(env)}

    @app.post("/api/host/render")
    async def ship(request: Request):
        body = await request.json()
        name = str(body.get("service") or "").strip() or hosting.service_name()
        env = hosting.host_env(dash.store.explicit)
        render = hosting.Render(os.environ.get(hosting.RENDER_KEY_ENV, "").strip())
        try:
            dash.deploy = await render.ship(name, env)
        finally:
            await render.aclose()
        return {"status": dash.deploy.status, "url": dash.deploy.dashboard_url, "sent": list(env)}

    @app.get("/api/host/render/status")
    async def ship_status():
        if dash.deploy is None or not dash.deploy.deploy_id:
            return {"status": dash.deploy.status if dash.deploy else "none"}
        render = hosting.Render(os.environ.get(hosting.RENDER_KEY_ENV, "").strip())
        try:
            dash.deploy.status = await render.deploy_status(
                dash.deploy.service_id, dash.deploy.deploy_id
            )
        finally:
            await render.aclose()
        return {"status": dash.deploy.status, "url": dash.deploy.dashboard_url}

    return app


def persona_values(current: str | None) -> dict:
    """Each persona's own name and personality, so the page can show a persona's values as
    soon as it is picked."""
    out = {}
    for ref in persona_choices(current):
        try:
            persona = load_persona(ref)
        except PersonaError:
            continue
        out[ref] = {"name": persona.name, **{k: getattr(persona, k) for k in TUNABLE}}
    return out


def decode_picture(data_uri: str) -> Image:
    header, _, payload = data_uri.partition(",")
    mime = header.removeprefix("data:").split(";")[0] or "image/jpeg"
    if mime not in ("image/jpeg", "image/png", "image/webp"):
        raise ConfigError("send a JPEG, PNG or WebP picture")
    data = base64.b64decode(payload)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ConfigError("that picture is over 20 MB")
    return Image(data=data, mime_type=mime)


def free_port(start: int) -> int:
    import socket

    for port in range(start, start + 20):
        with socket.socket() as sock:
            # As uvicorn does, so a port the last dashboard just closed can be used again.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise OSError(f"no free port between {start} and {start + 19}")


def run_dashboard(
    config_path: str | None = None, port: int = DEFAULT_PORT, open_browser: bool = True
) -> int:
    import uvicorn

    try:
        load_config(config_path)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    port = free_port(port)
    dash = Dashboard(config_path, port)
    app = create_app(dash)
    url = f"http://127.0.0.1:{port}/#token={dash.token}"
    print(f"Kit's dashboard is open at {url}", flush=True)
    print("It's only reachable from this computer. Press Ctrl+C here to close it.", flush=True)
    if open_browser:
        webbrowser.open(url)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    )
    server.run()
    return 0
