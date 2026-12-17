"""The settings the dashboard edits: read them, check them, and save each one where it will
take effect (config.yaml, or .env when .env already sets it)."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

from ..app import configured_persona
from ..config import (
    ENV_OVERRIDES,
    ConfigError,
    defaults,
    find_config_file,
    load_config,
    merge,
    validate,
)
from ..core.persona import TUNABLE, builtin_persona_names, load_persona
from ..envfile import ENV_FILE, read_env, update_env

# Every setting the dashboard shows, by its place in config.yaml.
FIELDS: tuple[tuple[str, ...], ...] = (
    ("name",),
    ("persona",),
    *(("personality", key) for key in TUNABLE),
    ("provider", "model"),
    ("provider", "image_model"),
    ("provider", "video_model"),
    ("provider", "reasoning_effort"),
    ("provider", "video_seconds"),
    ("provider", "video_resolution"),
    ("features", "web_search"),
    ("features", "x_search"),
    ("features", "images"),
    ("features", "image_edits"),
    ("features", "see_images"),
    ("features", "videos"),
    ("features", "show_sources"),
    ("features", "memory_turns"),
    ("features", "music_links"),
    ("limits", "allowed_chats"),
    ("limits", "user_requests"),
    ("limits", "per_seconds"),
    ("limits", "daily_spend_usd"),
)
ENV_FOR = {keys: name for name, (keys, _) in ENV_OVERRIDES.items()}
HEADER = (
    "# Kit's settings, saved by `kitbot dashboard`. Edit here or there; any setting in\n"
    "# src/kitbot/defaults.yaml may go in this file. Secrets belong in .env, never here.\n"
)


class _Dumper(yaml.SafeDumper):
    pass


def _str(dumper: yaml.SafeDumper, value: str):
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _str)


def get(tree: dict, keys: tuple[str, ...]) -> Any:
    for key in keys:
        if not isinstance(tree, dict):
            return None
        tree = tree.get(key)
    return tree


def put(tree: dict, keys: tuple[str, ...], value: Any) -> None:
    for key in keys[:-1]:
        if not isinstance(tree.get(key), dict):
            tree[key] = {}
        tree = tree[key]
    tree[keys[-1]] = value


def pick(tree: dict) -> dict:
    """Only the dashboard's fields from a settings tree."""
    out: dict = {}
    for keys in FIELDS:
        value = get(tree, keys)
        if value is not None or _has(tree, keys):
            put(out, keys, copy.deepcopy(value))
    return out


def _has(tree: dict, keys: tuple[str, ...]) -> bool:
    for key in keys[:-1]:
        tree = tree.get(key) if isinstance(tree, dict) else None
    return isinstance(tree, dict) and keys[-1] in tree


def env_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ",".join(str(v) for v in value)
    return str(value)


class SettingsStore:
    def __init__(self, config_path: str | None = None, env_path: str | Path = ENV_FILE):
        self.explicit = config_path
        self.env_path = Path(env_path)

    @property
    def config_path(self) -> Path:
        return find_config_file(self.explicit) or Path(self.explicit or "config.yaml")

    def current(self) -> dict:
        """The settings in effect, with the persona's own values filled in where the
        personality section leaves them empty."""
        config = load_config(self.explicit)
        persona = configured_persona(config)
        shown = pick(config)
        for key in TUNABLE:
            put(shown, ("personality", key), getattr(persona, key))
        shown["name"] = config.get("name") or persona.name
        return shown

    def candidate(self, draft: dict) -> dict:
        """The full config these (unsaved) settings would make. Raises ConfigError."""
        config = merge(load_config(self.explicit), pick(draft or {}))
        validate(config)
        try:
            configured_persona(config)
        except Exception as exc:
            raise ConfigError(str(exc)) from None
        return config

    def save(self, draft: dict) -> list[str]:
        """Check and save the settings. Returns where each change went, for the log."""
        draft = pick(draft or {})
        self.candidate(draft)
        was = load_config(self.explicit)["persona"]
        persona = load_persona(get(draft, ("persona",)) or was)
        # When the persona changes, values still equal to the old persona's own follow the
        # new one: they came from the old persona, not from the person.
        old = load_persona(was) if get(draft, ("persona",)) not in (None, was) else persona
        on_file = read_env(self.env_path)
        path = self.config_path
        raw = {}
        if path.exists():
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        env_updates: dict[str, str] = {}
        built_in = defaults()
        for keys in FIELDS:
            if not _has(draft, keys):
                continue
            value = get(draft, keys)
            # Keep the persona's own value as "empty", so changing persona later changes it.
            if keys[0] == "personality" and value in (
                getattr(persona, keys[1]),
                getattr(old, keys[1]),
            ):
                value = None
            if keys == ("name",) and value in (persona.name, old.name):
                value = None
            # Leave Kit's own defaults out, so a newer Kit's defaults (models, say) still apply.
            if value == get(built_in, keys):
                value = None
            env_name = ENV_FOR.get(keys)
            if env_name and (env_name in on_file or os.environ.get(env_name, "").strip()):
                env_updates[env_name] = env_text(value)
            elif value is None:
                _drop(raw, keys)
            else:
                put(raw, keys, value)
        text = HEADER
        if raw:
            text += yaml.dump(raw, Dumper=_Dumper, sort_keys=False, allow_unicode=True)
        tmp = path.with_name(path.name + ".saving")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
        if env_updates:
            update_env(self.env_path, env_updates)
            os.environ.update(env_updates)
        saved = [str(path)] + ([self.env_path.name] if env_updates else [])
        return saved

    def save_secrets(self, values: dict[str, str], allowed: set[str]) -> list[str]:
        """Write the secrets that were filled in to .env. Never returns their values."""
        values = {k: v.strip() for k, v in (values or {}).items() if v and v.strip()}
        unknown = sorted(set(values) - allowed)
        if unknown:
            raise ConfigError(f"not a setting Kit knows: {', '.join(unknown)}")
        if values:
            update_env(self.env_path, values)
            os.environ.update(values)
        return sorted(values)


def _drop(tree: dict, keys: tuple[str, ...]) -> None:
    for key in keys[:-1]:
        tree = tree.get(key)
        if not isinstance(tree, dict):
            return
    tree.pop(keys[-1], None)


def persona_choices(current: str | None) -> list[str]:
    names = builtin_persona_names()
    if current and current not in names:
        names = [current, *names]
    return names
