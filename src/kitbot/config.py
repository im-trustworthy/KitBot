"""Configuration: built-in defaults, then config.yaml, then environment variables.

Secrets (API keys, bot tokens) are read only from the environment, never from config.yaml.
"""

from __future__ import annotations

import copy
import os
from importlib import resources
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    pass


PLATFORM_SECRETS: dict[str, tuple[str, ...]] = {
    "telegram": ("TELEGRAM_BOT_TOKEN",),
    "discord": ("DISCORD_BOT_TOKEN",),
    "slack": ("SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"),
    "groupme": ("GROUPME_CALLBACK_SECRET",),
}
PLATFORMS = tuple(PLATFORM_SECRETS)

TRUE = {"1", "true", "yes", "on"}
FALSE = {"0", "false", "no", "off", ""}


def _bool(value: str) -> bool:
    v = value.strip().lower()
    if v in TRUE:
        return True
    if v in FALSE:
        return False
    raise ConfigError(f"expected true or false, got '{value}'")


def _list(value: str) -> list[str]:
    return [item.strip() for item in value.replace("\n", ",").split(",") if item.strip()]


ENV_OVERRIDES: dict[str, tuple[tuple[str, ...], Any]] = {
    "KITBOT_PERSONA": (("persona",), str),
    "KITBOT_PROVIDER": (("provider", "kind"), str),
    "KITBOT_MODEL": (("provider", "model"), str),
    "KITBOT_IMAGE_MODEL": (("provider", "image_model"), str),
    "KITBOT_BASE_URL": (("provider", "base_url"), str),
    "KITBOT_API_KEY_ENV": (("provider", "api_key_env"), str),
    "KITBOT_ALLOWED_CHATS": (("limits", "allowed_chats"), _list),
    "KITBOT_DAILY_SPEND_USD": (("limits", "daily_spend_usd"), float),
    "KITBOT_USER_REQUESTS": (("limits", "user_requests"), int),
    "KITBOT_WEB_SEARCH": (("features", "web_search"), _bool),
    "KITBOT_X_SEARCH": (("features", "x_search"), _bool),
    "KITBOT_IMAGES": (("features", "images"), _bool),
    "KITBOT_MEMORY_TURNS": (("features", "memory_turns"), int),
    "KITBOT_MEMORY_PATH": (("features", "memory_path"), str),
    "KITBOT_MUSIC_LINKS": (("features", "music_links"), _bool),
    "KITBOT_LOG_LEVEL": (("logging", "level"), str),
    "KITBOT_LOG_CONTENT": (("logging", "log_content"), _bool),
    "PORT": (("platforms", "groupme", "port"), int),
}


def defaults() -> dict:
    text = resources.files("kitbot").joinpath("defaults.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)


def merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = value
    return out


def find_config_file(explicit: str | None = None) -> Path | None:
    if explicit:
        path = Path(explicit).expanduser()
        if not path.exists():
            raise ConfigError(f"config file not found: {path}")
        return path
    env = os.environ.get("KITBOT_CONFIG")
    if env:
        return find_config_file(env)
    local = Path("config.yaml")
    return local if local.exists() else None


def load_config(explicit: str | None = None, environ: dict[str, str] | None = None) -> dict:
    environ = os.environ if environ is None else environ
    config = defaults()
    path = find_config_file(explicit)
    if path:
        try:
            user = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
        if not isinstance(user, dict):
            raise ConfigError(f"{path}: expected a mapping at the top level")
        config = merge(config, user)
        persona = str(config.get("persona") or "")
        if persona.endswith((".yaml", ".yml")) and not Path(persona).is_absolute():
            candidate = path.parent / persona
            if candidate.exists():
                config["persona"] = str(candidate)

    for name, (keys, cast) in ENV_OVERRIDES.items():
        raw = environ.get(name)
        if raw is None or raw.strip() == "":
            continue
        try:
            value = cast(raw)
        except (ConfigError, ValueError) as exc:
            raise ConfigError(f"{name}: {exc}") from exc
        node = config
        for key in keys[:-1]:
            node = node.setdefault(key, {})
        node[keys[-1]] = value
    validate(config)
    return config


def validate(config: dict) -> None:
    provider = config.get("provider") or {}
    if provider.get("kind") not in ("xai", "openai_compat"):
        raise ConfigError("provider.kind must be xai or openai_compat")
    if not provider.get("model"):
        raise ConfigError("provider.model is required")
    limits = config.get("limits") or {}
    if not isinstance(limits.get("allowed_chats", []), list):
        raise ConfigError("limits.allowed_chats must be a list")
    for name in config.get("platforms") or {}:
        if name not in PLATFORMS:
            raise ConfigError(f"unknown platform '{name}' (known: {', '.join(PLATFORMS)})")


def platform_status(config: dict, environ: dict[str, str] | None = None) -> dict[str, str]:
    """Each platform's state: 'on', 'off', or 'missing <VAR>' when on but lacking a secret."""
    environ = os.environ if environ is None else environ
    status = {}
    for name, secrets in PLATFORM_SECRETS.items():
        setting = str((config.get("platforms") or {}).get(name, {}).get("enabled", "auto")).lower()
        missing = [s for s in secrets if not environ.get(s)]
        if name == "groupme" and not missing:
            bots = (config["platforms"].get("groupme") or {}).get("bots") or {}
            if not bots and not environ.get("GROUPME_BOT_ID"):
                missing = ["GROUPME_BOT_ID"]
        if setting in ("false", "off", "no"):
            status[name] = "off"
        elif not missing:
            status[name] = "on"
        elif setting in ("true", "on", "yes"):
            status[name] = "missing " + ", ".join(missing)
        else:
            status[name] = "off"
    return status
