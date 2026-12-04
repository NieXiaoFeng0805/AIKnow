"""SQLite 读写：建库、文档/切块落库、增量比对。

设计要点：
- documents.id 只由 (zone_id, uri) 决定，内容改动不会换 id（否则旧行会留尸）
- documents.hash 存文件内容 sha256，增量索引只看它
- relations 必须有 evidence_chunk_id（schema 层非空），没证据的关系不许入库
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ingest.model import Document
from pipeline.chunker import Chunk

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
DEFAULT_DB = Path("data/index/index.db")


def now_iso() -> str:
    return datetime.now(UTC).astimezone().isoformat(timespec="seconds")


def connect(path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    _migrate(conn)
    conn.commit()


def _migrate(conn: sqlite3.Connection) -> None:
    """老库补列：只做向后兼容的最小改动。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(documents)")}
    if "text" not in cols:
        conn.execute("ALTER TABLE documents ADD COLUMN text TEXT NOT NULL DEFAULT ''")


@dataclass(frozen=True)
class SyncPlan:
    action: str  # added | updated | skipped


def doc_hashes(conn: sqlite3.Connection, zone_id: str) -> dict[str, str]:
    """该区已入库的 uri -> 内容 hash。"""
    rows = conn.execute("SELECT uri, hash FROM documents WHERE zone_id = ?", (zone_id,))
    return {r["uri"]: r["hash"] for r in rows}


def write_document(
    conn: sqlite3.Connection, doc: Document, chunks: list[Chunk], digest: str
) -> None:
    meta = dict(doc.meta)
    conn.execute(
        """
        INSERT INTO documents (id, zone_id, source_type, uri, title, hash, fetched_at, meta, text)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title,
            hash = excluded.hash,
            fetched_at = excluded.fetched_at,
            meta = excluded.meta,
            source_type = excluded.source_type,
            text = excluded.text
        """,
        (
            doc.doc_id,
            doc.zone_id,
            doc.source_type,
            doc.path,
            doc.title,
            digest,
            now_iso(),
            json.dumps(meta, ensure_ascii=False),
            doc.text,
        ),
    )
    conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc.doc_id,))
    conn.executemany(
        """
        INSERT INTO chunks (id, doc_id, zone_id, seq, text, heading_path, start, end, kind)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                c.chunk_id,
                c.doc_id,
                c.zone_id,
                i,
                c.text,
                json.dumps(list(c.heading_path), ensure_ascii=False),
                c.start,
                c.end,
                c.kind,
            )
            for i, c in enumerate(chunks)
        ],
    )


def delete_missing(conn: sqlite3.Connection, zone_id: str, keep_uris: set[str]) -> int:
    rows = conn.execute("SELECT id, uri FROM documents WHERE zone_id = ?", (zone_id,)).fetchall()
    doomed = [r["id"] for r in rows if r["uri"] not in keep_uris]
    conn.executemany("DELETE FROM documents WHERE id = ?", [(d,) for d in doomed])
    return len(doomed)


def zone_stats(conn: sqlite3.Connection, zone_id: str) -> tuple[int, int]:
    docs = conn.execute("SELECT COUNT(*) FROM documents WHERE zone_id = ?", (zone_id,)).fetchone()[
        0
    ]
    chunks = conn.execute("SELECT COUNT(*) FROM chunks WHERE zone_id = ?", (zone_id,)).fetchone()[0]
    return int(docs), int(chunks)
