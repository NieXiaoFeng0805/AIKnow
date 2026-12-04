"""命令行：aiknow ask "问题" --zone life / aiknow serve。

分区驱动（docs/design-v3 §10）：ask 必须带 --zone；跨区必须显式 --zones。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ingest.zones import DEFAULT_ZONES_FILE, Zone, load_zones, require_zone
from pipeline.sync import sync_zones
from retrieval.index import Hit, KnowledgeIndex
from store import db as store_db


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        default=DEFAULT_ZONES_FILE,
        help=f"分区注册表（默认 {DEFAULT_ZONES_FILE}）",
    )


def _load(config: str) -> tuple[dict[str, Zone], Path] | None:
    try:
        zones = load_zones(config)
    except (FileNotFoundError, ValueError) as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return None
    return zones, Path(config).resolve().parent


def _print_hits(hits: list[Hit], tag_zone: bool) -> None:
    for i, hit in enumerate(hits, 1):
        tag = f"[{hit.zone_id}] " if tag_zone else ""
        print(f"[{i}] {tag}score={hit.score:.3f}  {hit.citation()}")
        heading = " > ".join(hit.chunk.heading_path)
        if heading:
            print(f"    章节: {heading}")
        print(f"    {hit.chunk.text[:160].replace(chr(10), ' ')}")


def _resolve_store(config_path: str, store_arg: str | None) -> Path:
    """索引库默认放配置文件同级的 data/index/index.db（换目录不会串库）。"""
    if store_arg:
        return Path(store_arg).expanduser()
    return Path(config_path).resolve().parent / store_db.DEFAULT_DB


def _open_index(zones: dict[str, Zone], config_path: str, store_arg: str | None) -> KnowledgeIndex:
    """有索引库就读库（PDF 重解析太慢），否则退回扫描文件。"""
    store_file = _resolve_store(config_path, store_arg)
    if store_file.is_file():
        conn = store_db.connect(store_file)
        try:
            return KnowledgeIndex.from_store(conn)
        finally:
            conn.close()
    return KnowledgeIndex.from_zones(zones, str(store_file.parent))


def _cmd_index(zones: dict[str, Zone], base: Path, args: argparse.Namespace) -> int:
    if args.zone is not None:
        try:
            require_zone(zones, args.zone)
        except ValueError as exc:
            print(f"配置错误: {exc}", file=sys.stderr)
            return 2
        zones = {args.zone: zones[args.zone]}

    conn = store_db.connect(_resolve_store(args.config, args.store))
    try:
        result = sync_zones(conn, zones, base, force=args.force)
        total_docs = total_chunks = 0
        for zone in zones.values():
            docs, chunks = store_db.zone_stats(conn, zone.zone_id)
            total_docs += docs
            total_chunks += chunks
            print(f"{zone.zone_id:<8}{zone.name}: 文档 {docs} 篇，切块 {chunks} 个")
        print(f"合计: 文档 {total_docs} 篇，切块 {total_chunks} 个")
        print(f"增量: {result.summary()}")
        if result.missing_dirs:
            print("缺目录（未扫描）: " + "；".join(result.missing_dirs), file=sys.stderr)
    finally:
        conn.close()
    return 0


def _cmd_ask(zones: dict[str, Zone], base: Path, args: argparse.Namespace) -> int:
    wanted = [z.strip() for z in (args.zones or "").split(",") if z.strip()]
    cross = bool(wanted)
    if cross is False and not args.zone:
        print("必须指定 --zone（跨区检索用 --zones life,work）", file=sys.stderr)
        return 2
    if not cross:
        wanted = [args.zone]
    for zone_id in wanted:
        try:
            require_zone(zones, zone_id)
        except ValueError as exc:
            print(f"配置错误: {exc}", file=sys.stderr)
            return 2

    index = _open_index(zones, args.config, args.store)
    try:
        hits = index.search(
            args.question,
            zone=None if cross else args.zone,
            k=args.k,
            since=args.since,
            zones=wanted if cross else None,
        )
    except ValueError as exc:
        print(f"参数错误: {exc}", file=sys.stderr)
        return 2
    if not hits:
        print("没有命中任何证据。")
        return 1
    _print_hits(hits, tag_zone=cross)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aiknow", description="本地知识库检索（分区驱动）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    ask = sub.add_parser("ask", help="在指定分区内检索证据")
    ask.add_argument("question", help="问题")
    ask.add_argument("--zone", help="分区 id（必填；跨区用 --zones）")
    ask.add_argument("--zones", help="跨区检索，逗号分隔，例如 life,work")
    ask.add_argument("--since", help="只看该日期（YYYY-MM-DD）之后的文档")
    ask.add_argument("-k", type=int, default=5, help="返回条数")
    ask.add_argument("--store", default=None, help="索引库路径（存在则直接读库）")
    _add_common(ask)

    index = sub.add_parser("index", help="增量建索引（落 SQLite）并按分区统计")
    index.add_argument("--zone", help="只索引该分区")
    index.add_argument("--store", default=None, help="索引库路径（默认 <配置目录>/data/index/index.db）")
    index.add_argument("--force", action="store_true", help="忽略 hash，全部重新解析")
    _add_common(index)

    live = sub.add_parser("serve", help="起本地页面（分区检索）")
    live.add_argument("--store", default=None, help="索引库路径（存在则直接读库）")
    live.add_argument("--host", default="127.0.0.1", help="监听地址（默认只本机）")
    live.add_argument("--port", type=int, default=8000, help="端口（默认 8000）")
    live.add_argument("--open", action="store_true", help="启动后打开浏览器")
    _add_common(live)

    args = parser.parse_args(argv)
    if args.cmd == "serve":
        from aiknow.serve import serve

        store_path = _resolve_store(args.config, args.store)
        return serve(args.config, args.host, args.port, args.open, store_path)

    loaded = _load(args.config)
    if loaded is None:
        return 2
    zones, base = loaded
    if args.cmd == "index":
        return _cmd_index(zones, base, args)
    return _cmd_ask(zones, base, args)


if __name__ == "__main__":
    sys.exit(main())
