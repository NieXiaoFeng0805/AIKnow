"""增量索引：只重新解析内容变了的文件（design-v3 §4 的 hash 列）。

一轮 sync 做三件事：新增/更新（按 hash 判断）、删除（文件没了）、跳过（hash 未变）。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ingest.loader import SUPPORTED_SUFFIXES, load_file
from ingest.zones import Zone
from pipeline.chunker import chunk_document
from store import db


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


@dataclass
class SyncResult:
    added: int = 0
    updated: int = 0
    skipped: int = 0
    removed: int = 0
    missing_dirs: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"新增 {self.added} · 更新 {self.updated} · 跳过 {self.skipped} · 删除 {self.removed}"
        )


def sync_zones(
    conn,
    zones: Mapping[str, Zone],
    base: str | Path = ".",
    force: bool = False,
) -> SyncResult:
    base_path = Path(base)
    result = SyncResult()
    for zone in zones.values():
        keep: set[str] = set()
        scanned = False
        known = db.doc_hashes(conn, zone.zone_id) if not force else {}
        for src in zone.sources:
            root = base_path / src
            if not root.is_dir():
                result.missing_dirs.append(f"{zone.zone_id}: {root}")
                continue
            scanned = True
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
                    continue
                uri = str(path)
                keep.add(uri)
                digest = file_hash(path)
                if known.get(uri) == digest:
                    result.skipped += 1
                    continue
                doc = load_file(path, zone.zone_id)
                chunks = chunk_document(doc)
                db.write_document(conn, doc, chunks, digest)
                if uri in known:
                    result.updated += 1
                else:
                    result.added += 1
        # 目录确实扫过才做删除：目录整体缺失（未挂载/路径写错）时不动库里已有数据
        if scanned:
            result.removed += db.delete_missing(conn, zone.zone_id, keep)
    conn.commit()
    return result
