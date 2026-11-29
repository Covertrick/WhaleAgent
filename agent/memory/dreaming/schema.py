"""Dreaming 存储 schema（S1/S2 子集）。

只创建新表；不触碰旧表。所有查询按 ``tenant_id + owner_id`` 过滤。
"""

from __future__ import annotations

from agent.db import connect as db_connect

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS transcript_events (
  event_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  owner_id TEXT NOT NULL,
  session_id TEXT NOT NULL DEFAULT '',
  run_id TEXT NOT NULL DEFAULT '',
  seq INTEGER NOT NULL DEFAULT 0,
  event_type TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT '',
  content TEXT NOT NULL DEFAULT '',
  ts TEXT NOT NULL,
  channel TEXT NOT NULL DEFAULT '',
  source_kind TEXT NOT NULL,
  source_ref TEXT NOT NULL DEFAULT '',
  payload_hash TEXT NOT NULL DEFAULT '',
  related_task_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tr_owner_ts
  ON transcript_events(tenant_id, owner_id, ts);

CREATE TABLE IF NOT EXISTS notes (
  note_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  owner_id TEXT NOT NULL,
  scope TEXT NOT NULL DEFAULT 'user',
  type TEXT NOT NULL DEFAULT 'experience',
  content TEXT NOT NULL,
  confidence REAL NOT NULL DEFAULT 0.5,
  importance REAL NOT NULL DEFAULT 0.5,
  status TEXT NOT NULL DEFAULT 'CANDIDATE',
  source_incomplete INTEGER NOT NULL DEFAULT 0,
  supersedes TEXT NOT NULL DEFAULT '',
  superseded_by TEXT NOT NULL DEFAULT '',
  valid_from TEXT NOT NULL DEFAULT '',
  valid_until TEXT NOT NULL DEFAULT '',
  access_count INTEGER NOT NULL DEFAULT 0,
  last_accessed_at TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_owner_status
  ON notes(tenant_id, owner_id, status);

CREATE TABLE IF NOT EXISTS note_sources (
  note_id TEXT NOT NULL,
  event_id TEXT NOT NULL,
  quoted_text TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(note_id, event_id)
);

CREATE TABLE IF NOT EXISTS dreaming_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS note_snapshots (
  version TEXT NOT NULL,
  note_id TEXT NOT NULL,
  status TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  superseded_by TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(version, note_id)
);

CREATE TABLE IF NOT EXISTS memory_versions (
  version TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  note_count INTEGER NOT NULL DEFAULT 0,
  dream_id TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'published'
);

CREATE TABLE IF NOT EXISTS memory_pointers (
  tenant_id TEXT NOT NULL DEFAULT 'default',
  owner_id TEXT NOT NULL,
  current_version TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(tenant_id, owner_id)
);

CREATE TABLE IF NOT EXISTS injected_versions (
  version_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  token_count INTEGER NOT NULL DEFAULT 0,
  note_ids TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dreams (
  dream_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  input_version TEXT NOT NULL DEFAULT '',
  output_version TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'candidate',
  manifest_json TEXT NOT NULL DEFAULT '{}',
  started_at TEXT NOT NULL DEFAULT '',
  finished_at TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS representations (
  rep_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL DEFAULT 'default',
  owner_id TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'project',
  title TEXT NOT NULL DEFAULT '',
  path TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 1,
  stale INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL DEFAULT '',
  UNIQUE(tenant_id, owner_id, path)
);

CREATE TABLE IF NOT EXISTS representation_sources (
  rep_id TEXT NOT NULL,
  note_id TEXT NOT NULL,
  PRIMARY KEY(rep_id, note_id)
);

CREATE TABLE IF NOT EXISTS injected_runs (
  run_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  version_id TEXT NOT NULL DEFAULT '',
  token_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS injected_items (
  version_id TEXT NOT NULL,
  note_id TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  score REAL NOT NULL DEFAULT 0,
  PRIMARY KEY(version_id, note_id)
);

CREATE TABLE IF NOT EXISTS dream_changes (
  dream_id TEXT NOT NULL,
  entity_kind TEXT NOT NULL DEFAULT 'note',
  entity_id TEXT NOT NULL,
  change TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  source_event_ids TEXT NOT NULL DEFAULT ''
);
"""

NOTE_STATUS = ("CANDIDATE", "VERIFIED", "STALE", "SUPERSEDED", "DISPUTED", "ARCHIVED")


def connect(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = db_connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def session(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    """提交并**关闭**连接——sqlite3 的 with 语义只提交不关闭，Windows 会锁文件。"""
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
