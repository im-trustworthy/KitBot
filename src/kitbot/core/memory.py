"""Short-term memory: the last few triggered exchanges in each chat.

Only messages that triggered the bot, and the bot's replies to them, are kept. Nothing is
written to disk unless a SQLite path is configured.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Exchange:
    user_name: str
    user_text: str
    bot_text: str


class Memory:
    def __init__(self, max_turns: int = 6):
        self.max_turns = max(0, max_turns)
        self._chats: dict[str, deque[Exchange]] = defaultdict(lambda: deque(maxlen=self.max_turns))

    def history(self, chat_key: str) -> list[Exchange]:
        if self.max_turns == 0:
            return []
        return list(self._chats.get(chat_key, ()))

    def add(self, chat_key: str, exchange: Exchange) -> None:
        if self.max_turns == 0:
            return
        self._chats[chat_key].append(exchange)

    def forget(self, chat_key: str) -> None:
        self._chats.pop(chat_key, None)


class SqliteMemory(Memory):
    """The same memory, kept in a SQLite file so it survives restarts."""

    def __init__(self, path: str | Path, max_turns: int = 6):
        super().__init__(max_turns)
        path = Path(path).expanduser()
        if not path.exists():
            # Memory holds chat text: keep the file readable by this user only.
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self._db = sqlite3.connect(str(path))
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS exchanges (chat TEXT, at REAL, user_name TEXT, "
            "user_text TEXT, bot_text TEXT)"
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS exchanges_chat ON exchanges (chat, at)")
        self._db.commit()

    def history(self, chat_key: str) -> list[Exchange]:
        if self.max_turns == 0:
            return []
        rows = self._db.execute(
            "SELECT user_name, user_text, bot_text FROM exchanges WHERE chat = ? "
            "ORDER BY rowid DESC LIMIT ?",
            (chat_key, self.max_turns),
        ).fetchall()
        return [Exchange(*row) for row in reversed(rows)]

    def add(self, chat_key: str, exchange: Exchange) -> None:
        if self.max_turns == 0:
            return
        self._db.execute(
            "INSERT INTO exchanges VALUES (?, ?, ?, ?, ?)",
            (chat_key, time.time(), exchange.user_name, exchange.user_text, exchange.bot_text),
        )
        self._db.execute(
            "DELETE FROM exchanges WHERE chat = ? AND rowid NOT IN "
            "(SELECT rowid FROM exchanges WHERE chat = ? ORDER BY rowid DESC LIMIT ?)",
            (chat_key, chat_key, self.max_turns),
        )
        self._db.commit()

    def forget(self, chat_key: str) -> None:
        self._db.execute("DELETE FROM exchanges WHERE chat = ?", (chat_key,))
        self._db.commit()
