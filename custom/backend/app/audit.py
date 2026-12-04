"""审计存储：SQLite（标准库 sqlite3）。记录问答全文、token 用量与耗时。"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    username TEXT NOT NULL,
    user_name TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    agent_name TEXT NOT NULL,
    query TEXT NOT NULL,
    answer TEXT NOT NULL DEFAULT '',
    conversation_id TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT '',
    total_tokens INTEGER,
    latency_ms INTEGER NOT NULL,
    aborted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts);
CREATE INDEX IF NOT EXISTS idx_audit_username ON audit(username);
CREATE INDEX IF NOT EXISTS idx_audit_conversation
    ON audit(username, agent_id, conversation_id);
"""


@dataclass
class AuditEntry:
    ts: str
    username: str
    user_name: str
    agent_id: str
    agent_name: str
    query: str
    answer: str
    conversation_id: str
    message_id: str
    total_tokens: int | None
    latency_ms: int
    aborted: bool


class AuditStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def add(self, entry: AuditEntry) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit (
                    ts, username, user_name, agent_id, agent_name,
                    query, answer, conversation_id, message_id,
                    total_tokens, latency_ms, aborted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.ts,
                    entry.username,
                    entry.user_name,
                    entry.agent_id,
                    entry.agent_name,
                    entry.query,
                    entry.answer,
                    entry.conversation_id,
                    entry.message_id,
                    entry.total_tokens,
                    entry.latency_ms,
                    int(entry.aborted),
                ),
            )
            self._conn.commit()

    def list(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        username: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        where = "WHERE username = ?" if username else ""
        where_params: tuple[Any, ...] = (username,) if username else ()
        with self._lock:
            total = self._conn.execute(
                f"SELECT COUNT(*) FROM audit {where}", where_params
            ).fetchone()[0]
            rows = self._conn.execute(
                f"SELECT * FROM audit {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                (*where_params, limit, offset),
            ).fetchall()
        return [self._row_to_dict(row) for row in rows], int(total)

    def latest_conversation_id(self, *, username: str, agent_id: str) -> str:
        """该用户在该 Agent 下最近一次有记录的会话 ID。"""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT conversation_id FROM audit
                WHERE username = ? AND agent_id = ? AND conversation_id != ''
                ORDER BY id DESC LIMIT 1
                """,
                (username, agent_id),
            ).fetchone()
        return row[0] if row else ""

    def list_conversation(
        self,
        *,
        username: str,
        agent_id: str,
        conversation_id: str,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """按时间正序返回某用户在某 Agent 下、某会话内的问答记录（用于刷新后恢复对话）。"""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT ts, query, answer, total_tokens, latency_ms, aborted
                FROM audit
                WHERE username = ? AND agent_id = ? AND conversation_id = ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (username, agent_id, conversation_id, limit),
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["aborted"] = bool(data["aborted"])
        return data