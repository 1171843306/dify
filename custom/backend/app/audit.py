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
CREATE INDEX IF NOT EXISTS idx_audit_conversation_id ON audit(conversation_id);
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

    def latest_conversation_id(self, *, username: str, agent_ids: list[str]) -> str:
        """该用户在这些 Agent（含历史别名）下最近一次有记录的会话 ID。"""
        if not agent_ids:
            return ""
        placeholders = ",".join("?" for _ in agent_ids)
        with self._lock:
            row = self._conn.execute(
                f"""
                SELECT conversation_id FROM audit
                WHERE username = ? AND agent_id IN ({placeholders}) AND conversation_id != ''
                ORDER BY id DESC LIMIT 1
                """,
                (username, *agent_ids),
            ).fetchone()
        return row[0] if row else ""

    def list_conversation(
        self,
        *,
        username: str,
        agent_ids: list[str],
        conversation_id: str,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """按时间正序返回某用户在某 Agent 下、某会话内的问答记录（用于刷新后恢复对话）。"""
        if not agent_ids:
            return []
        placeholders = ",".join("?" for _ in agent_ids)
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT ts, query, answer, total_tokens, latency_ms, aborted
                FROM audit
                WHERE username = ? AND agent_id IN ({placeholders}) AND conversation_id = ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (username, *agent_ids, conversation_id, limit),
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["aborted"] = bool(data["aborted"])
        return data

    # ---------------- 会话维度（审计页） ----------------

    @staticmethod
    def _group_key_sql(alias: str = "") -> str:
        prefix = f"{alias}." if alias else ""
        return (
            f"CASE WHEN {prefix}conversation_id = '' "
            f"THEN 'row:' || {prefix}id ELSE {prefix}conversation_id END"
        )

    def list_conversations(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        username: str | None = None,
        agent_ids: list[str] | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """按 conversation_id 聚合审计记录，一个会话一行。

        没有 conversation_id 的记录（如上游连接失败）用 "row:<id>" 作为独立分组，
        保证它们仍然出现在审计列表里。
        """
        conditions: list[str] = []
        params: list[Any] = []
        if username:
            conditions.append("username = ?")
            params.append(username)
        if agent_ids:
            placeholders = ",".join("?" for _ in agent_ids)
            conditions.append(f"agent_id IN ({placeholders})")
            params.extend(agent_ids)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        group_expr = self._group_key_sql()
        group_expr_latest = self._group_key_sql("a2")

        with self._lock:
            total = self._conn.execute(
                f"SELECT COUNT(DISTINCT {group_expr}) FROM audit {where}",
                params,
            ).fetchone()[0]
            rows = self._conn.execute(
                f"""
                SELECT
                    group_key AS conversation_id,
                    username, user_name, agent_id, agent_name,
                    MIN(ts) AS started_at,
                    MAX(ts) AS last_at,
                    COUNT(*) AS turns,
                    SUM(COALESCE(total_tokens, 0)) AS total_tokens,
                    (
                        SELECT a2.query FROM audit a2
                        WHERE {group_expr_latest} = group_key
                        ORDER BY a2.id DESC LIMIT 1
                    ) AS last_query,
                    (
                        SELECT a2.aborted FROM audit a2
                        WHERE {group_expr_latest} = group_key
                        ORDER BY a2.id DESC LIMIT 1
                    ) AS last_aborted
                FROM (
                    SELECT *, {group_expr} AS group_key
                    FROM audit
                    {where}
                )
                GROUP BY group_key
                ORDER BY MAX(id) DESC
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            ).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            data["last_aborted"] = bool(data["last_aborted"])
            result.append(data)
        return result, int(total)

    def conversation_turns(self, group_key: str, limit: int = 500) -> list[dict[str, Any]]:
        """会话内的完整问答（按时间正序）；group_key 为 "row:<id>" 时只返回单条。"""
        base = """
            SELECT ts, username, user_name, agent_id, agent_name,
                   query, answer, conversation_id, total_tokens, latency_ms, aborted
            FROM audit
        """
        if group_key.startswith("row:"):
            try:
                row_id = int(group_key[len("row:") :])
            except ValueError:
                return []
            sql = base + " WHERE id = ?"
            params: tuple[Any, ...] = (row_id,)
        else:
            sql = base + " WHERE conversation_id = ? ORDER BY id ASC LIMIT ?"
            params = (group_key, limit)

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            data["aborted"] = bool(data["aborted"])
            result.append(data)
        return result