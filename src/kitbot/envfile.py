"""Reading and editing the .env file without ever printing what's in it."""

from __future__ import annotations

import os
import re
from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = ".env"
ENV_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)")
PLAIN_VALUE = re.compile(r"[\w@%+=:,./-]*")


def read_env(path: str | Path = ENV_FILE) -> dict[str, str]:
    """The values .env sets, as python-dotenv reads them (the last line for a name wins)."""
    if not Path(path).exists():
        return {}
    return {k: v or "" for k, v in dotenv_values(path, interpolate=False).items()}


def env_quote(value: str) -> str:
    if PLAIN_VALUE.fullmatch(value):
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def update_env(path: str | Path, values: dict[str, str]) -> None:
    """Set each name in .env. A name keeps the place of its first line, and later lines with
    the same name are dropped, since they would win. Other lines and comments stay as they
    are. The file holds secrets, so it is left readable by its owner only."""
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out: list[str] = []
    written: set[str] = set()
    for line in lines:
        match = ENV_LINE.match(line)
        name = match.group(1) if match else None
        if name not in values:
            out.append(line)
        elif name not in written:
            out.append(f"{name}={env_quote(values[name])}")
            written.add(name)
    out += [f"{n}={env_quote(v)}" for n, v in values.items() if n not in written]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.chmod(path, 0o600)


def add_allowed_chat(path: str | Path, chat: str) -> bool:
    """Add one chat to KITBOT_ALLOWED_CHATS. False if it was already there."""
    current = read_env(path).get("KITBOT_ALLOWED_CHATS", "")
    chats = [c.strip() for c in current.split(",") if c.strip()]
    if chat in chats:
        return False
    update_env(path, {"KITBOT_ALLOWED_CHATS": ",".join([*chats, chat])})
    return True


def env_file_warnings(path: str | Path = ENV_FILE) -> list[str]:
    """Warn about names set twice in .env, where the last line silently wins. Never shows
    values, only whether the line that wins is empty."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    seen: dict[str, list[tuple[int, bool]]] = {}
    for number, line in enumerate(lines, 1):
        match = ENV_LINE.match(line)
        if not match or line.lstrip().startswith("#"):
            continue
        filled = bool(match.group(2).strip().strip("'\""))
        seen.setdefault(match.group(1), []).append((number, filled))
    warnings = []
    for name, uses in seen.items():
        if len(uses) < 2:
            continue
        where = ", ".join(str(n) for n, _ in uses)
        last_line, last_filled = uses[-1]
        if not last_filled and any(filled for _, filled in uses):
            warnings.append(
                f"{name} is in {path} more than once (lines {where}), and the last one "
                f"(line {last_line}) is empty, so your value is ignored. Delete line {last_line}."
            )
        else:
            warnings.append(
                f"{name} is in {path} more than once (lines {where}); line {last_line} wins."
            )
    return warnings
