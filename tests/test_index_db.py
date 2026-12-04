"""从 SQLite 装载索引 + 参考文献块过滤。"""

from __future__ import annotations

from pathlib import Path

from ingest.zones import load_zones
from pipeline.chunker import Chunk
from pipeline.sync import sync_zones
from retrieval.index import KnowledgeIndex, looks_like_references
from store import db


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _zones(tmp_path: Path):
    _write(tmp_path / "kb/study/paper.md", "# 论文\nGraphRAG 用社区摘要回答全局问题。")
    _write(tmp_path / "kb/work/note.md", "# 笔记\n部署时把端口改成 8080。")
    (tmp_path / "zones.toml").write_text(
        '[zones.study]\nname = "学习区"\nsources = ["kb/study"]\n\n'
        '[zones.work]\nname = "工作区"\nsources = ["kb/work"]\n',
        encoding="utf-8",
    )
    return load_zones(tmp_path / "zones.toml")


def test_from_store_searches_with_zone_isolation(tmp_path: Path):
    zones = _zones(tmp_path)
    conn = db.connect(tmp_path / "index.db")
    sync_zones(conn, zones, tmp_path)
    index = KnowledgeIndex.from_store(conn)
    conn.close()

    assert sorted(index.zone_ids) == ["study", "work"]
    study_hits = index.search("社区摘要", "study", k=5)
    assert study_hits and {h.zone_id for h in study_hits} == {"study"}
    assert all("8080" not in h.chunk.text for h in study_hits)


def test_from_store_keeps_citation_info(tmp_path: Path):
    zones = _zones(tmp_path)
    conn = db.connect(tmp_path / "index.db")
    sync_zones(conn, zones, tmp_path)
    index = KnowledgeIndex.from_store(conn)
    conn.close()
    hit = index.search("端口", "work", k=1)[0]
    assert "note.md" in hit.chunk.meta["source"]
    assert hit.chunk.meta["title"] == "笔记"


def test_reference_chunks_are_filtered_by_default():
    refs = Chunk(
        chunk_id="c1",
        doc_id="d1",
        text="社区摘要 相关文献：arXiv preprint arXiv:2301.00001. et al. vol. 12, "
        "pp. 1-10. doi:10.1/x",
        heading_path=("References",),
        zone_id="study",
    )
    body = Chunk(
        chunk_id="c2",
        doc_id="d1",
        text="GraphRAG 用社区摘要回答全局问题，成本更高。",
        heading_path=("方法",),
        zone_id="study",
    )
    index = KnowledgeIndex([refs, body])
    assert looks_like_references(refs)
    assert not looks_like_references(body)
    assert {h.chunk.chunk_id for h in index.search("社区摘要", "study")} == {"c2"}
    assert "c1" in {h.chunk.chunk_id for h in index.search("社区摘要", "study", include_refs=True)}
