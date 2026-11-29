"""Simple SQLite-backed chat history."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def _default_path() -> Path:
    base = Path.home() / ".local" / "share" / "ollama-ai-hub"
    base.mkdir(parents=True, exist_ok=True)
    return base / "history.db"


class HistoryStore:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else _default_path()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS chats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    model TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'single',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    agent TEXT,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(chat_id) REFERENCES chats(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id);
                """
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def create_chat(self, title: str, model: str, mode: str = "single") -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO chats (title, model, mode, created_at) VALUES (?,?,?,?)",
                (title[:120], model, mode, self._now()),
            )
            return int(cur.lastrowid)

    def add_message(self, chat_id: int, role: str, content: str,
                    agent: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO messages (chat_id, role, agent, content, created_at) "
                "VALUES (?,?,?,?,?)",
                (chat_id, role, agent, content, self._now()),
            )

    def list_chats(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chats ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_messages(self, chat_id: int) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE chat_id=? ORDER BY id", (chat_id,)
            ).fetchall()
            return [dict(r) for r in rows]