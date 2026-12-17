"""Which chat apps a Kit is already answering on from this folder.

A running Kit holds a lock for each chat app it serves, in `.kitbot/` beside `.env`. A second
copy then refuses to start instead of answering every message twice, and the dashboard and
the MCP tools can see a Kit that was started in a terminal. The operating system releases a
lock when its process ends, however it ends. On Windows copies aren't tracked.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None

LOCK_DIR = ".kitbot"


@dataclass(frozen=True)
class Copy:
    """A chat app that a running Kit is answering on."""

    platform: str
    pid: int | None
    started: float | None

    @property
    def since(self) -> str | None:
        return time.strftime("%H:%M", time.localtime(self.started)) if self.started else None

    def describe(self) -> str:
        details = [f"process {self.pid}"] if self.pid else []
        details += [f"since {self.since}"] if self.since else []
        return f"{self.platform} ({', '.join(details)})" if details else self.platform

    def as_dict(self) -> dict:
        return {"chat_app": self.platform, "process": self.pid, "since": self.since}


class Claim:
    """The locks this Kit holds. Released by `release()`, or by the system when it exits."""

    def __init__(self, files: list | None = None):
        self.files = files or []

    def release(self) -> None:
        for f in self.files:
            with contextlib.suppress(OSError):
                fcntl.flock(f, fcntl.LOCK_UN)
            f.close()
        self.files = []


def _lock_dir(folder: str | Path | None) -> Path:
    return Path(folder or Path.cwd()) / LOCK_DIR


def _read(platform: str, f) -> Copy:
    f.seek(0)
    parts = f.read().split()
    try:
        return Copy(platform, int(parts[0]), float(parts[1]))
    except (IndexError, ValueError):
        return Copy(platform, None, None)


def claim(platforms: list[str], folder: str | Path | None = None) -> tuple[Claim, list[Copy]]:
    """Lock each chat app for this process. If another Kit already answers on any of them,
    nothing is locked and those copies are returned instead."""
    if fcntl is None or not platforms:
        return Claim(), []
    root = _lock_dir(folder)
    try:
        root.mkdir(exist_ok=True)
    except OSError:
        return Claim(), []  # a read-only folder, as in a host's image: nothing to share it with
    held, taken = [], []
    for platform in platforms:
        # "a+" so opening never wipes the details another copy wrote.
        f = open(root / f"{platform}.lock", "a+", encoding="utf-8")  # noqa: SIM115
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            taken.append(_read(platform, f))
            f.close()
            continue
        held.append(f)
    if taken:
        Claim(held).release()
        return Claim(), taken
    now = time.time()
    for f in held:
        f.seek(0)
        f.truncate()
        f.write(f"{os.getpid()} {now:.0f}\n")
        f.flush()
    return Claim(held), []


def running(folder: str | Path | None = None) -> list[Copy]:
    """The chat apps a Kit is answering on from this folder right now, by any process."""
    if fcntl is None:
        return []
    root = _lock_dir(folder)
    if not root.is_dir():
        return []
    copies = []
    for path in sorted(root.glob("*.lock")):
        try:
            with open(path, "a+", encoding="utf-8") as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except OSError:
                    copies.append(_read(path.stem, f))
                    continue
                fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            continue
    return copies


async def stop(
    copies: list[Copy], folder: str | Path | None = None, timeout: float = 10.0
) -> list[Copy]:
    """Ask the Kits behind these copies to stop, as Ctrl+C in their terminal would. Returns
    the chat apps still answered when the time is up."""
    pids = {c.pid for c in copies if c.pid and c.pid != os.getpid()}
    for pid in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGINT)
    deadline = time.monotonic() + timeout
    while True:
        left = [c for c in running(folder) if c.pid in pids]
        if not left or time.monotonic() >= deadline:
            return left
        await asyncio.sleep(0.2)
