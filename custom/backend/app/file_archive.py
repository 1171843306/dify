"""AI 生成文件的本地归档索引。

Dify 的文件下载链接带一次性签名（timestamp/nonce/sign），首次下载后即失效。
门户在文件首次出现/下载时把文件留档到本地，并用本表按 source_path 建立索引，
后续无论从对话还是日志点击，都优先由本地留档直接返回。
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS archived_files (
    source_path TEXT PRIMARY KEY,
    local_path TEXT NOT NULL,
    filename TEXT NOT NULL,
    content_type TEXT,
    size INTEGER NOT NULL,
    username TEXT,
    saved_at TEXT NOT NULL
);
"""


@dataclass
class ArchivedFile:
    source_path: str
    local_path: str
    filename: str
    content_type: str | None
    size: int
    username: str | None
    saved_at: str


class FileArchiveStore:
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def get(self, source_path: str) -> ArchivedFile | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM archived_files WHERE source_path = ?", (source_path,)
            ).fetchone()
        return self._to_entry(row)

    def put(
        self,
        *,
        source_path: str,
        local_path: str,
        filename: str,
        content_type: str | None,
        size: int,
        username: str | None,
        saved_at: str,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO archived_files
                    (source_path, local_path, filename, content_type, size, username, saved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_path) DO UPDATE SET
                    local_path = excluded.local_path,
                    filename = excluded.filename,
                    content_type = excluded.content_type,
                    size = excluded.size,
                    username = excluded.username,
                    saved_at = excluded.saved_at
                """,
                (source_path, local_path, filename, content_type, size, username, saved_at),
            )
            self._conn.commit()

    @staticmethod
    def _to_entry(row: sqlite3.Row | None) -> ArchivedFile | None:
        if row is None:
            return None
        return ArchivedFile(
            source_path=row["source_path"],
            local_path=row["local_path"],
            filename=row["filename"],
            content_type=row["content_type"],
            size=int(row["size"]),
            username=row["username"],
            saved_at=row["saved_at"],
        )