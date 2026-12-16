"""Guards against strangers and runaway costs: chat allowlist, per-user rate limit, daily cap."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from datetime import UTC, datetime

from .message import IncomingMessage

ALWAYS_ALLOWED_PLATFORMS = {"console"}


class Limits:
    def __init__(
        self,
        allowed_chats: Iterable[str] = (),
        user_requests: int = 5,
        per_seconds: float = 60.0,
        daily_spend_usd: float = 2.0,
        clock: Callable[[], float] = time.time,
    ):
        chats = {c.strip() for c in allowed_chats if c and c.strip()}
        self.allow_all = "*" in chats
        self.allowed_chats = chats - {"*"}
        self.user_requests = user_requests
        self.per_seconds = per_seconds
        self.daily_spend_usd = daily_spend_usd
        self._clock = clock
        self._requests: dict[str, deque[float]] = defaultdict(deque)
        self._day = self._today()
        self._spent = 0.0

    def chat_allowed(self, msg: IncomingMessage) -> bool:
        if self.allow_all or msg.platform in ALWAYS_ALLOWED_PLATFORMS:
            return True
        return any(key in self.allowed_chats for key in msg.allowlist_keys())

    def take_user_slot(self, user_key: str) -> bool:
        """Count one request for this user; return False if they are over the limit."""
        if self.user_requests <= 0:
            return True
        now = self._clock()
        window = self._requests[user_key]
        while window and now - window[0] >= self.per_seconds:
            window.popleft()
        if len(window) >= self.user_requests:
            return False
        window.append(now)
        return True

    def seconds_until_slot(self, user_key: str) -> int:
        window = self._requests.get(user_key)
        if not window:
            return 0
        return max(1, int(self.per_seconds - (self._clock() - window[0]) + 0.999))

    def budget_left(self) -> bool:
        self._roll_day()
        return self.daily_spend_usd <= 0 or self._spent < self.daily_spend_usd

    def record_spend(self, usd: float | None) -> None:
        self._roll_day()
        if usd:
            self._spent += usd

    @property
    def spent_today(self) -> float:
        self._roll_day()
        return self._spent

    def _today(self) -> str:
        return datetime.fromtimestamp(self._clock(), UTC).strftime("%Y-%m-%d")

    def _roll_day(self) -> None:
        today = self._today()
        if today != self._day:
            self._day, self._spent = today, 0.0
