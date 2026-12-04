-- AIKnow 存储层（对齐 docs/design-v3.md §4；先单机 SQLite，字段与 PostgreSQL 版一致）

CREATE TABLE IF NOT EXISTS documents (
    id          TEXT PRIMARY KEY,              -- 稳定：hash(zone_id, uri)
    zone_id     TEXT NOT NULL,
    source_type TEXT NOT NULL,
    uri         TEXT NOT NULL,
    title       TEXT NOT NULL,
    hash        TEXT NOT NULL,                 -- 文件内容 sha256，用于增量
    fetched_at  TEXT NOT NULL,                 -- 抓取时间
    meta        TEXT NOT NULL DEFAULT '{}',    -- JSON：作者时间/解析后端/大小等
    text        TEXT NOT NULL DEFAULT '',      -- 解析后的 Markdown（抽屉直接读，不再重解析 PDF）
    UNIQUE (zone_id, uri)
);

CREATE TABLE IF NOT EXISTS chunks (
    id           TEXT PRIMARY KEY,
    doc_id       TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    zone_id      TEXT NOT NULL,
    seq          INTEGER NOT NULL,
    text         TEXT NOT NULL,
    heading_path TEXT NOT NULL DEFAULT '[]',   -- JSON 数组
    start        INTEGER NOT NULL,
    end          INTEGER NOT NULL,
    kind         TEXT NOT NULL DEFAULT 'text'
);
CREATE INDEX IF NOT EXISTS idx_chunks_zone ON chunks(zone_id);
CREATE INDEX IF NOT EXISTS idx_chunks_doc  ON chunks(doc_id);

CREATE TABLE IF NOT EXISTS entities (
    id              TEXT PRIMARY KEY,
    zone_id         TEXT NOT NULL,
    type            TEXT NOT NULL,
    name            TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL,
    UNIQUE (zone_id, type, normalized_name)    -- 实体唯一键（design-v3 §4）
);

CREATE TABLE IF NOT EXISTS relations (
    id                TEXT PRIMARY KEY,
    zone_id           TEXT NOT NULL,
    src_id            TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    dst_id            TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    predicate         TEXT NOT NULL,
    confidence        REAL NOT NULL DEFAULT 0.0,
    evidence_chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    valid_from        TEXT,
    valid_to          TEXT
);

CREATE TABLE IF NOT EXISTS mentions (
    chunk_id  TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    PRIMARY KEY (chunk_id, entity_id)
);

CREATE TABLE IF NOT EXISTS cards (
    id         TEXT PRIMARY KEY,
    zone_id    TEXT NOT NULL,
    doc_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id   TEXT REFERENCES chunks(id) ON DELETE SET NULL,
    title      TEXT NOT NULL,
    summary    TEXT NOT NULL,
    points     TEXT NOT NULL DEFAULT '[]',     -- JSON 数组：3 条要点
    tags       TEXT NOT NULL DEFAULT '[]',
    model      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cards_zone ON cards(zone_id);
