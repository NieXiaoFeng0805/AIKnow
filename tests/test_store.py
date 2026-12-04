"""存储层与增量索引：schema 约束 + 只重解析变化的文件。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from aiknow.__main__ import main
from ingest.loader import load_file
from ingest.zones import load_zones
from pipeline.sync import sync_zones
from store import db


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _zones(tmp_path: Path):
    _write(tmp_path / "kb/life/a.md", "# 生活\n周末去爬山。")
    (tmp_path / "zones.toml").write_text(
        '[zones.life]\nname = "生活区"\nsources = ["kb/life"]\n', encoding="utf-8"
    )
    return load_zones(tmp_path / "zones.toml")


def test_schema_tables_exist(tmp_path: Path):
    conn = db.connect(tmp_path / "index.db")
    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    conn.close()
    assert {"documents", "chunks", "entities", "relations", "mentions", "cards"} <= names


def test_relation_requires_evidence_chunk(tmp_path: Path):
    conn = db.connect(tmp_path / "index.db")
    conn.execute(
        "INSERT INTO entities (id, zone_id, type, name, normalized_name, updated_at)"
        " VALUES ('e1', 'life', 'person', '张伟', '张伟', '2026-12-02')"
    )
    conn.execute(
        "INSERT INTO entities (id, zone_id, type, name, normalized_name, updated_at)"
        " VALUES ('e2', 'life', 'place', '泰山', '泰山', '2026-12-02')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO relations (id, zone_id, src_id, dst_id, predicate, evidence_chunk_id)"
            " VALUES ('r1', 'life', 'e1', 'e2', '去过', NULL)"
        )
    conn.close()


def test_entity_unique_per_zone_type(tmp_path: Path):
    conn = db.connect(tmp_path / "index.db")
    sql = (
        "INSERT INTO entities (id, zone_id, type, name, normalized_name, updated_at)"
        " VALUES (?, 'life', 'person', '张伟', '张伟', '2026-12-02')"
    )
    conn.execute(sql, ("e1",))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, ("e2",))
    conn.close()


def test_incremental_skips_then_updates_then_removes(tmp_path: Path):
    zones = _zones(tmp_path)
    conn = db.connect(tmp_path / "index.db")

    first = sync_zones(conn, zones, tmp_path)
    assert (first.added, first.skipped) == (1, 0)
    assert db.zone_stats(conn, "life") == (1, 1)

    second = sync_zones(conn, zones, tmp_path)
    assert (second.added, second.skipped) == (0, 1)

    _write(tmp_path / "kb/life/a.md", "# 生活\n改成去海边。")
    third = sync_zones(conn, zones, tmp_path)
    assert (third.updated, third.skipped) == (1, 0)
    text = conn.execute("SELECT text FROM chunks WHERE zone_id = 'life'").fetchone()["text"]
    assert "海边" in text

    (tmp_path / "kb/life/a.md").unlink()
    fourth = sync_zones(conn, zones, tmp_path)
    assert fourth.removed == 1
    assert db.zone_stats(conn, "life") == (0, 0)
    conn.close()


def test_doc_id_stable_across_content_change(tmp_path: Path):
    p = _write(tmp_path / "a.md", "# 标题\n第一版")
    before = load_file(p, "life")
    _write(tmp_path / "a.md", "# 标题\n第二版，内容变了")
    after = load_file(p, "life")
    assert before.doc_id == after.doc_id


def test_cli_index_writes_store(tmp_path: Path, capsys):
    _zones(tmp_path)
    store = tmp_path / "index.db"
    code = main(["index", "--config", str(tmp_path / "zones.toml"), "--store", str(store)])
    out = capsys.readouterr().out
    assert code == 0
    assert "增量: 新增 1" in out
    assert store.exists()

    main(["index", "--config", str(tmp_path / "zones.toml"), "--store", str(store)])
    assert "跳过 1" in capsys.readouterr().out
