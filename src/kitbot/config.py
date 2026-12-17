"""Configuration: built-in defaults, then config.yaml, then KITBOT_SETTINGS, then environment
variables.

KITBOT_SETTINGS carries a whole config.yaml in one environment variable (as YAML, JSON or
base64), so a hosted copy of the bot needs nothing but environment variables.

Secrets (API keys, bot tokens) are read only from the environment, never from config.yaml.
"""

from __future__ import annotations

import base64
import binascii
import copy
import difflib
import os
import re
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
SETTINGS_ENV = "KITBOT_SETTINGS"
REASONING_EFFORTS = ("none", "low", "medium", "high", "xhigh")
VIDEO_RESOLUTIONS = ("480p", "720p", "1080p")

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
    "KITBOT_NAME": (("name",), str),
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
        if value is None and isinstance(out.get(key), dict):
            continue  # an empty section, such as "limits:" with nothing under it
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = value
    return out


def check_keys(user: dict, known: dict, where: str = "") -> None:
    """Reject settings Kit doesn't know, so a typo can't silently leave a default in place."""
    for key, value in user.items():
        path = f"{where}{key}"
        if path == "platforms.groupme.bots":
            raise ConfigError(
                "GroupMe bot IDs are secrets: move platforms.groupme.bots out of config.yaml "
                "and into GROUPME_BOTS in .env (group_id:bot_id,group_id:bot_id)"
            )
        if key not in known:
            close = difflib.get_close_matches(str(key), [str(k) for k in known], n=1)
            hint = f" (did you mean {where}{close[0]}?)" if close else ""
            raise ConfigError(f"unknown setting '{path}'{hint}")
        if isinstance(value, dict) and isinstance(known[key], dict):
            check_keys(value, known[key], f"{path}.")


def check_types(config: dict, known: dict, where: str = "") -> None:
    """Numbers must be numbers and switches must be true or false."""
    for key, default in known.items():
        path, value = f"{where}{key}", config.get(key)
        if isinstance(default, dict):
            if value is not None and not isinstance(value, dict):
                raise ConfigError(f"'{path}' must be a section of settings")
            check_types(value or {}, default, f"{path}.")
        elif value is None or key == "enabled":
            continue
        elif isinstance(default, bool):
            if not isinstance(value, bool):
                raise ConfigError(f"'{path}' must be true or false, not '{value}'")
        elif isinstance(default, int | float) and not _is_number(value):
            raise ConfigError(f"'{path}' must be a number, not '{value}'")


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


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


BASE64_TEXT = re.compile(r"[A-Za-z0-9+/=\s]+")


def parse_settings(text: str, source: str) -> dict:
    """Read a config.yaml's worth of settings from YAML, JSON or base64-encoded YAML."""
    text = text.strip()
    if text and BASE64_TEXT.fullmatch(text):
        # A YAML or JSON mapping has a colon, braces or comments; base64 has none of those.
        try:
            text = base64.b64decode(text, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError) as exc:
            raise ConfigError(f"{source}: expected YAML, JSON or base64") from exc
    unclear = ConfigError(f"{source}: expected YAML, JSON or base64")
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        if ":" not in text:
            raise unclear from None
        raise ConfigError(f"{source}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        if ":" not in text:
            raise unclear
        raise ConfigError(f"{source}: expected a mapping at the top level")
    try:
        check_keys(data, defaults())
    except ConfigError as exc:
        raise ConfigError(f"{source}: {exc}") from None
    return data


def encode_settings(settings: dict) -> str:
    """The value of KITBOT_SETTINGS for these settings: base64, so any host's environment
    editor takes it as one line."""
    text = yaml.safe_dump(settings, sort_keys=False, allow_unicode=True)
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def load_config(explicit: str | None = None, environ: dict[str, str] | None = None) -> dict:
    environ = os.environ if environ is None else environ
    config = defaults()
    path = find_config_file(explicit)
    if path:
        user = parse_settings(path.read_text(encoding="utf-8"), str(path))
        config = merge(config, user)
        persona = str(config.get("persona") or "")
        if persona.endswith((".yaml", ".yml")) and not Path(persona).is_absolute():
            candidate = path.parent / persona
            if candidate.exists():
                config["persona"] = str(candidate)
    if (environ.get(SETTINGS_ENV) or "").strip():
        config = merge(config, parse_settings(environ[SETTINGS_ENV], SETTINGS_ENV))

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


CHAT_ID = re.compile(r"[a-z]+:\S+")


def validate(config: dict) -> None:
    from .core.persona import NAME_RE

    check_types(config, defaults())
    name = config.get("name")
    if name is not None and not NAME_RE.fullmatch(" ".join(str(name).split())):
        raise ConfigError(
            f"name '{name}' won't work: use 2 to 32 letters, digits, spaces, hyphens or "
            "apostrophes, starting with a letter"
        )
    personality = config.get("personality") or {}
    for key in ("temperature", "top_p", "max_reply_chars"):
        value = personality.get(key)
        if value is not None and not _is_number(value):
            raise ConfigError(f"'personality.{key}' must be a number, not '{value}'")
    if personality.get("system_prompt") is not None and not isinstance(
        personality["system_prompt"], str
    ):
        raise ConfigError("'personality.system_prompt' must be text")
    if personality.get("trigger_anywhere") not in (None, True, False):
        raise ConfigError("'personality.trigger_anywhere' must be true or false")
    provider = config.get("provider") or {}
    effort = provider.get("reasoning_effort")
    if effort is not None and str(effort) not in REASONING_EFFORTS:
        raise ConfigError(
            f"provider.reasoning_effort must be one of {', '.join(REASONING_EFFORTS)}, "
            "or empty for the model's default"
        )
    seconds = provider.get("video_seconds")
    if seconds is not None and not 1 <= seconds <= 15:
        raise ConfigError("provider.video_seconds must be between 1 and 15")
    if provider.get("video_resolution") not in (None, *VIDEO_RESOLUTIONS):
        raise ConfigError(
            f"provider.video_resolution must be one of {', '.join(VIDEO_RESOLUTIONS)}"
        )
    if provider.get("kind") not in ("xai", "openai_compat"):
        raise ConfigError("provider.kind must be xai or openai_compat")
    if not provider.get("model"):
        raise ConfigError("provider.model is required")
    limits = config.get("limits") or {}
    chats = limits.get("allowed_chats", [])
    if not isinstance(chats, list):
        raise ConfigError("limits.allowed_chats must be a list")
    for chat in chats:
        chat = str(chat)
        if chat == "*":
            continue
        if not CHAT_ID.fullmatch(chat):
            raise ConfigError(
                f"allowed chat '{chat}' isn't one chat ID: write each as platform:id, such as "
                "telegram:-1001234567890, and separate several with commas"
            )
        if chat.split(":", 1)[0] not in PLATFORMS:
            raise ConfigError(
                f"allowed chat '{chat}' starts with an unknown platform "
                f"(known: {', '.join(PLATFORMS)})"
            )
    for name in config.get("platforms") or {}:
        if name not in PLATFORMS:
            raise ConfigError(f"unknown platform '{name}' (known: {', '.join(PLATFORMS)})")


def platform_secrets(name: str, environ: dict[str, str]) -> tuple[list[str], list[str]]:
    """The secrets a platform needs, split into (set, missing)."""
    needed = list(PLATFORM_SECRETS[name])
    if name == "groupme":
        bot = "GROUPME_BOTS" if environ.get("GROUPME_BOTS") else "GROUPME_BOT_ID"
        needed.append(bot)
    have = [s for s in needed if environ.get(s)]
    return have, [s for s in needed if s not in have]


def platform_status(config: dict, environ: dict[str, str] | None = None) -> dict[str, str]:
    """Each platform's state: 'on', 'off', or 'missing <VAR>' when it is turned on, or some of
    its secrets are set, but one is missing."""
    environ = os.environ if environ is None else environ
    status = {}
    for name in PLATFORM_SECRETS:
        section = (config.get("platforms") or {}).get(name) or {}
        setting = str(section.get("enabled", "auto")).lower()
        have, missing = platform_secrets(name, environ)
        if setting in ("false", "off", "no"):
            status[name] = "off"
        elif not missing:
            status[name] = "on"
        elif setting in ("true", "on", "yes") or have:
            status[name] = "missing " + ", ".join(missing)
        else:
            status[name] = "off"
    return status
