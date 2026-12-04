"""门户用户与权限存储（SQLite）。

首次启动时若 portal_users 为空，从 config.json 的 users / permissions 导入；
之后一切增删改都走管理接口，config.json 不再作为用户数据源。
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import Config
from .security import hash_password

_SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_users (
    username TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    disabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portal_permissions (
    username TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    PRIMARY KEY (username, agent_id)
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class PortalUser:
    username: str
    name: str
    password_hash: str
    role: str
    created_at: str
    updated_at: str
    disabled: bool = False


class UserStore:
    def __init__(self, path: Path, config: Config) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            # 兼容旧库：补充 disabled 列
            columns = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(portal_users)")
            }
            if "disabled" not in columns:
                self._conn.execute(
                    "ALTER TABLE portal_users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0"
                )
            self._conn.commit()
        self._seed_if_empty(config)

    def _seed_if_empty(self, config: Config) -> None:
        with self._lock:
            count = self._conn.execute("SELECT COUNT(*) FROM portal_users").fetchone()[0]
        if count > 0:
            return
        if not config.users:
            raise RuntimeError(
                "用户表为空，且 config.json 未提供 users。"
                "请在 config.json 中保留至少一个 users 条目用于初始化管理员。"
            )

        agent_ids = [agent.id for agent in config.agents]
        now = _now()
        with self._lock:
            for user in config.users:
                # plain: 前缀仅在初始化时兼容，导入后统一存哈希
                password_hash = (
                    user.password
                    if user.password.startswith("pbkdf2_")
                    else hash_password(user.password.removeprefix("plain:"))
                )
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO portal_users
                        (username, name, password_hash, role, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (user.username, user.name, password_hash, user.role, now, now),
                )
                permission = config.permissions.get(user.username, [])
                if permission == "*":
                    permitted = agent_ids
                else:
                    permitted = [agent_id for agent_id in permission if agent_id in agent_ids]
                for agent_id in permitted:
                    self._conn.execute(
                        "INSERT OR IGNORE INTO portal_permissions (username, agent_id) VALUES (?, ?)",
                        (user.username, agent_id),
                    )
            self._conn.commit()

    # ---------------- 查询 ----------------

    def get(self, username: str) -> PortalUser | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM portal_users WHERE username = ?", (username,)
            ).fetchone()
        return self._to_user(row)

    def list_users(self) -> list[PortalUser]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM portal_users ORDER BY username"
            ).fetchall()
        return [self._to_user(row) for row in rows]

    def permissions_for(self, username: str) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT agent_id FROM portal_permissions WHERE username = ? ORDER BY agent_id",
                (username,),
            ).fetchall()
        return [row["agent_id"] for row in rows]

    def count_admins(self) -> int:
        with self._lock:
            return int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM portal_users WHERE role = 'admin'"
                ).fetchone()[0]
            )

    # ---------------- 写入 ----------------

    def create(
        self,
        *,
        username: str,
        name: str,
        password: str,
        role: str,
    ) -> PortalUser:
        now = _now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO portal_users
                    (username, name, password_hash, role, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (username, name, hash_password(password), role, now, now),
            )
            self._conn.commit()
        user = self.get(username)
        assert user is not None
        return user

    def update(
        self,
        username: str,
        *,
        name: str | None = None,
        password: str | None = None,
        role: str | None = None,
        disabled: bool | None = None,
    ) -> PortalUser | None:
        assignments: list[str] = []
        params: list[object] = []
        if name is not None:
            assignments.append("name = ?")
            params.append(name)
        if password is not None:
            assignments.append("password_hash = ?")
            params.append(hash_password(password))
        if role is not None:
            assignments.append("role = ?")
            params.append(role)
        if disabled is not None:
            assignments.append("disabled = ?")
            params.append(int(disabled))
        if not assignments:
            return self.get(username)

        assignments.append("updated_at = ?")
        params.append(_now())
        params.append(username)
        with self._lock:
            cursor = self._conn.execute(
                f"UPDATE portal_users SET {', '.join(assignments)} WHERE username = ?",
                params,
            )
            self._conn.commit()
        return self.get(username) if cursor.rowcount else None

    def delete(self, username: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM portal_users WHERE username = ?", (username,)
            )
            self._conn.execute(
                "DELETE FROM portal_permissions WHERE username = ?", (username,)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def set_permissions(self, username: str, agent_ids: list[str]) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM portal_permissions WHERE username = ?", (username,)
            )
            for agent_id in dict.fromkeys(agent_ids):
                self._conn.execute(
                    "INSERT INTO portal_permissions (username, agent_id) VALUES (?, ?)",
                    (username, agent_id),
                )
            self._conn.commit()

    def migrate_permissions(self, agent_id: str, aliases: list[str]) -> None:
        """Agent ID 变更后，把历史别名上的权限迁移到当前 ID。"""
        if not aliases:
            return
        placeholders = ",".join("?" for _ in aliases)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT DISTINCT username FROM portal_permissions WHERE agent_id IN ({placeholders})",
                aliases,
            ).fetchall()
            for row in rows:
                self._conn.execute(
                    "INSERT OR IGNORE INTO portal_permissions (username, agent_id) VALUES (?, ?)",
                    (row["username"], agent_id),
                )
            self._conn.execute(
                f"DELETE FROM portal_permissions WHERE agent_id IN ({placeholders})",
                aliases,
            )
            self._conn.commit()

    @staticmethod
    def _to_user(row: sqlite3.Row | None) -> PortalUser | None:
        if row is None:
            return None
        return PortalUser(
            username=row["username"],
            name=row["name"],
            password_hash=row["password_hash"],
            role=row["role"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            disabled=bool(row["disabled"]),
        )