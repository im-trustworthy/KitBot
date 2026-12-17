"""Running Kit on a host: everything a hosted copy needs, as environment variables, and
shipping them to Render.

A hosted Kit is configured with environment variables only: KITBOT_SETTINGS carries the
settings (what config.yaml holds here), and the secrets travel as they are. Any host that
runs a Docker image and takes environment variables works the same way.
"""

from __future__ import annotations

import asyncio
import copy
import os
from dataclasses import dataclass
from pathlib import Path

import httpx

from .config import (
    ENV_OVERRIDES,
    PLATFORM_SECRETS,
    SETTINGS_ENV,
    defaults,
    encode_settings,
    load_config,
)
from .core.persona import TUNABLE, builtin_persona_names, load_persona

RENDER_API = "https://api.render.com/v1"
RENDER_KEY_ENV = "RENDER_API_KEY"
RENDER_SERVICE_ENV = "RENDER_SERVICE"
DEFAULT_SERVICE = "kitbot"
# Settings that only mean something on this computer.
LOCAL_ONLY = (("features", "memory_path"),)
DEPLOY_DONE = {"live"}
DEPLOY_FAILED = {"build_failed", "update_failed", "canceled", "deactivated", "pre_deploy_failed"}


class HostingError(Exception):
    """A problem shipping to a host, safe to show: never includes a secret."""


def changed(config: dict, base: dict) -> dict:
    """The parts of ``config`` that differ from ``base``."""
    out = {}
    for key, value in config.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            inner = changed(value, base[key])
            if inner:
                out[key] = inner
        elif value != base.get(key):
            out[key] = copy.deepcopy(value)
    return out


def portable_settings(config: dict) -> dict:
    """The settings that make this Kit what it is, ready for another machine: what differs
    from the built-in defaults, with a persona file folded in, since the file stays here."""
    config = copy.deepcopy(config)
    persona_ref = str(config.get("persona") or "default")
    if persona_ref not in builtin_persona_names():
        persona = load_persona(persona_ref)
        personality = config.setdefault("personality", {})
        for key in TUNABLE:
            if personality.get(key) is None:
                personality[key] = getattr(persona, key)
        config["persona"] = "default"
        config["name"] = config.get("name") or persona.name
    for path in LOCAL_ONLY:
        node = config
        for key in path[:-1]:
            node = node.get(key) or {}
        node.pop(path[-1], None)
    return changed(config, defaults())


def secret_names(config: dict) -> list[str]:
    names = [config["provider"].get("api_key_env") or "XAI_API_KEY"]
    for platform_names in PLATFORM_SECRETS.values():
        names += [n for n in platform_names if n not in names]
    extra = ("GROUPME_BOT_ID", "GROUPME_BOTS", "GROUPME_ACCESS_TOKEN")
    names += [n for n in extra if n not in names]
    return names


def host_env(config_path: str | None = None, environ: dict[str, str] | None = None) -> dict:
    """Every environment variable a hosted copy of this Kit needs: KITBOT_SETTINGS, the
    secrets that are set, and any setting .env overrides (so the host's copies of those,
    if any, match)."""
    environ = os.environ if environ is None else environ
    config = load_config(config_path, environ)
    env = {SETTINGS_ENV: encode_settings(portable_settings(config))}
    for name in secret_names(config):
        if environ.get(name, "").strip():
            env[name] = environ[name].strip()
    for name in ENV_OVERRIDES:
        if environ.get(name, "").strip() and name != "KITBOT_MEMORY_PATH":
            env[name] = environ[name].strip()
    return env


def env_block(env: dict[str, str]) -> str:
    """The variables as NAME=value lines, the format most hosts accept in bulk."""
    return "".join(f"{name}={value}\n" for name, value in env.items())


@dataclass
class Deploy:
    service_id: str
    deploy_id: str
    dashboard_url: str
    status: str


class Render:
    """The few Render API calls shipping needs: find a service, set its variables, deploy."""

    def __init__(self, api_key: str, client: httpx.AsyncClient | None = None):
        if not api_key:
            raise HostingError(
                f"{RENDER_KEY_ENV} is not set. Create one in Render under Account Settings > "
                "API Keys and add it to .env (or paste it in the dashboard)."
            )
        self.client = client or httpx.AsyncClient(base_url=RENDER_API, timeout=30)
        self.client.headers["Authorization"] = f"Bearer {api_key}"
        self.client.headers["Accept"] = "application/json"

    async def aclose(self) -> None:
        await self.client.aclose()

    async def _call(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = await self.client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise HostingError(f"couldn't reach Render ({type(exc).__name__})") from None
        if response.status_code == 401:
            raise HostingError(f"Render didn't accept {RENDER_KEY_ENV}; check the key")
        return response

    async def find_service(self, name: str) -> dict:
        response = await self._call("GET", "/services", params={"name": name, "limit": 20})
        if response.status_code != 200:
            raise HostingError(f"Render answered {response.status_code} listing services")
        for item in response.json():
            service = item.get("service") or item
            if service.get("name") == name:
                return service
        raise HostingError(
            f"No Render service named {name!r}. Create it first with the Blueprint "
            "(docs/hosting.md), or set the service name to the one you made."
        )

    async def set_env(self, service_id: str, env: dict[str, str]) -> None:
        for name, value in env.items():
            response = await self._call(
                "PUT", f"/services/{service_id}/env-vars/{name}", json={"value": value}
            )
            if response.status_code not in (200, 201):
                raise HostingError(f"Render answered {response.status_code} setting {name}")

    async def deploy(self, service_id: str) -> dict:
        # deploy_only restarts the last build with the new variables, which takes seconds;
        # a service that has never built needs a full build instead.
        response = await self._call(
            "POST", f"/services/{service_id}/deploys", json={"deployMode": "deploy_only"}
        )
        if response.status_code not in (200, 201, 202):
            response = await self._call("POST", f"/services/{service_id}/deploys", json={})
        if response.status_code not in (200, 201, 202):
            raise HostingError(f"Render answered {response.status_code} starting a deploy")
        return response.json() if response.content else {}

    async def deploy_status(self, service_id: str, deploy_id: str) -> str:
        response = await self._call("GET", f"/services/{service_id}/deploys/{deploy_id}")
        if response.status_code != 200:
            raise HostingError(f"Render answered {response.status_code} reading the deploy")
        return str(response.json().get("status") or "unknown")

    async def ship(self, service_name: str, env: dict[str, str]) -> Deploy:
        service = await self.find_service(service_name)
        await self.set_env(service["id"], env)
        started = await self.deploy(service["id"])
        return Deploy(
            service_id=service["id"],
            deploy_id=str(started.get("id") or ""),
            dashboard_url=str(service.get("dashboardUrl") or ""),
            status=str(started.get("status") or "queued"),
        )

    async def wait(self, deploy: Deploy, timeout: float = 900, every: float = 5) -> str:
        """Wait until the deploy is live or has failed; returns its last status."""
        if not deploy.deploy_id:
            return deploy.status
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        status = deploy.status
        while status not in DEPLOY_DONE | DEPLOY_FAILED and loop.time() < deadline:
            await asyncio.sleep(every)
            status = await self.deploy_status(deploy.service_id, deploy.deploy_id)
        return status


def service_name(environ: dict[str, str] | None = None) -> str:
    environ = os.environ if environ is None else environ
    return environ.get(RENDER_SERVICE_ENV, "").strip() or DEFAULT_SERVICE


async def ship_to_render(
    config_path: str | None = None,
    name: str | None = None,
    wait: bool = True,
    say=print,
    client: httpx.AsyncClient | None = None,
) -> int:
    """`kitbot ship`: send this Kit's settings and secrets to its Render service and
    redeploy it."""
    try:
        env = host_env(config_path)
        render = Render(os.environ.get(RENDER_KEY_ENV, "").strip(), client)
    except HostingError as exc:
        say(f"error: {exc}")
        return 2
    name = name or service_name()
    try:
        say(f"Sending {len(env)} settings to the Render service {name!r}...")
        deploy = await render.ship(name, env)
        say(f"Deploy started. Watch it at {deploy.dashboard_url or 'the Render dashboard'}")
        if not wait:
            return 0
        status = await render.wait(deploy)
    except HostingError as exc:
        say(f"error: {exc}")
        return 1
    finally:
        await render.aclose()
    if status in DEPLOY_DONE:
        say("Live. Kit is running on Render with these settings.")
        return 0
    say(f"The deploy ended as {status!r}. Its logs are in the Render dashboard.")
    return 1


def write_env_file(path: str | Path, env: dict[str, str]) -> Path:
    """Save the variables for `docker run --env-file`, readable by the owner only."""
    path = Path(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(env_block(env))
    return path
