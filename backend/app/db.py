"""SQLite persistence layer.

One stdlib-sqlite connection (WAL) behind a re-entrant lock. The service runs as a
single uvicorn worker, so every state-machine transaction is serialized — this is
what makes "exactly one effective controller" and two-party handover race-free.
"""
import sqlite3
import threading
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "meeting.db"
_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  invite_code TEXT NOT NULL UNIQUE,
  host_id TEXT NOT NULL,
  current_deck_id TEXT,
  shared_page INTEGER NOT NULL DEFAULT 1,
  share_rev INTEGER NOT NULL DEFAULT 0,
  control_kind TEXT NOT NULL DEFAULT 'HOST',
  control_user_id TEXT,
  handover_from TEXT,
  handover_to TEXT,
  host_connected INTEGER NOT NULL DEFAULT 1,
  control_alert INTEGER NOT NULL DEFAULT 0,
  host_paused_until REAL NOT NULL DEFAULT 0,
  pinned_deck_id TEXT,
  pinned_page INTEGER,
  pinned_x REAL,
  pinned_y REAL,
  ended INTEGER NOT NULL DEFAULT 0,
  ended_at REAL,
  created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  name TEXT NOT NULL,
  role TEXT NOT NULL,
  status TEXT NOT NULL,
  online INTEGER NOT NULL DEFAULT 0,
  last_seen REAL NOT NULL DEFAULT 0,
  joined_at REAL NOT NULL,
  admitted_at REAL,
  removed_at REAL,
  removed_was TEXT
);
CREATE INDEX IF NOT EXISTS idx_users_meeting ON users(meeting_id);

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  meeting_id TEXT NOT NULL,
  created_at REAL NOT NULL,
  revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_meeting ON sessions(meeting_id);

CREATE TABLE IF NOT EXISTS decks (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL,
  from_transport INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL,
  uploading_user TEXT,
  created_at REAL NOT NULL,
  activated_at REAL
);

CREATE TABLE IF NOT EXISTS slides (
  id TEXT PRIMARY KEY,
  deck_id TEXT NOT NULL,
  page INTEGER NOT NULL,
  kind TEXT NOT NULL,
  content BLOB NOT NULL,
  mime TEXT NOT NULL,
  width INTEGER NOT NULL,
  height INTEGER NOT NULL,
  title TEXT,
  text TEXT,
  UNIQUE(deck_id, page)
);
CREATE INDEX IF NOT EXISTS idx_slides_deck ON slides(deck_id, page);

CREATE TABLE IF NOT EXISTS markers (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  deck_id TEXT NOT NULL,
  page INTEGER NOT NULL,
  note TEXT NOT NULL,
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_markers_user ON markers(meeting_id, user_id);

CREATE TABLE IF NOT EXISTS handovers (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  from_user_id TEXT NOT NULL,
  to_user_id TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at REAL NOT NULL,
  resolved_at REAL
);

CREATE TABLE IF NOT EXISTS transfers (
  meeting_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  deck_id TEXT NOT NULL,
  mode TEXT NOT NULL,
  loaded_pages TEXT NOT NULL,
  ready INTEGER NOT NULL DEFAULT 0,
  queue TEXT NOT NULL DEFAULT '[]',
  cancelled INTEGER NOT NULL DEFAULT 0,
  paused_until REAL NOT NULL DEFAULT 0,
  updated_at REAL NOT NULL,
  PRIMARY KEY (meeting_id, user_id, deck_id)
);

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- ============================================================
-- Anonymous in-meeting questionnaire (限会匿名问卷)
--
-- Two separated ends (see app/polls.py):
--   * poll_identities is the IDENTITY end: one random acceptance token per
--     frozen-qualified participant per question, tied to the real account only
--     here. It records participation (claimed_at) but NEVER options.
--   * poll_answers is the ANSWER end: only the random token + choices. It has
--     NO user_id / name / account column, so the answer store itself cannot
--     name a person. The token is the only conceptual join and no ordinary
--     host/business API ever exposes that join.
-- ============================================================
CREATE TABLE IF NOT EXISTS polls (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  title TEXT NOT NULL,
  kind TEXT NOT NULL,                    -- SINGLE | MULTI
  options_json TEXT NOT NULL,           -- frozen [{id,text}] at open
  protocol TEXT NOT NULL DEFAULT 'LIVE',-- only the live-revision protocol is shipped
  threshold INTEGER NOT NULL DEFAULT 5, -- minimum valid answers before any count is published
  window_seconds INTEGER NOT NULL DEFAULT 120,
  status TEXT NOT NULL,                 -- DRAFT | OPEN | CLOSED | WITHDRAWN
  roster_size INTEGER NOT NULL DEFAULT 0,
  opens_at REAL NOT NULL,               -- qualification freeze + window start
  deadline_at REAL NOT NULL,            -- opens_at + window_seconds
  closes_at REAL,
  withdrawn_at REAL,
  created_by TEXT NOT NULL,
  reopen_of TEXT,
  version INTEGER NOT NULL DEFAULT 0,   -- latest published summary version (0 = none)
  earliest_result_at REAL,              -- first moment threshold was met
  revision_count INTEGER NOT NULL DEFAULT 0, -- published revisions after version 1
  final_at REAL,
  created_at REAL NOT NULL,
  UNIQUE(meeting_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_polls_meeting ON polls(meeting_id);

CREATE TABLE IF NOT EXISTS poll_identities (
  id TEXT PRIMARY KEY,
  poll_id TEXT NOT NULL,
  meeting_id TEXT NOT NULL,
  user_id TEXT NOT NULL,                -- real account; identity end only
  token TEXT NOT NULL UNIQUE,           -- per-question random acceptance identity
  slot INTEGER NOT NULL,
  claimed_at REAL,                      -- when the member fetched/revealed the token
  created_at REAL NOT NULL,
  UNIQUE(poll_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_poll_ident_poll ON poll_identities(poll_id);

CREATE TABLE IF NOT EXISTS poll_answers (
  id TEXT PRIMARY KEY,                  -- receipt id
  poll_id TEXT NOT NULL,
  token TEXT NOT NULL,                  -- random number only (no account here)
  choices_json TEXT NOT NULL,
  choice_sig TEXT NOT NULL,
  submitted_at REAL NOT NULL,
  version_after INTEGER NOT NULL DEFAULT 0,
  UNIQUE(poll_id, token)                -- one answer slot per identity: replay never recounts
);
CREATE INDEX IF NOT EXISTS idx_poll_answers_poll ON poll_answers(poll_id);

CREATE TABLE IF NOT EXISTS poll_versions (
  id TEXT PRIMARY KEY,
  poll_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  at REAL NOT NULL,
  valid_count INTEGER NOT NULL,
  unanswered_count INTEGER NOT NULL,
  selection_total INTEGER NOT NULL,
  counts_json TEXT NOT NULL,            -- per-option selection counts for this revision
  threshold_met INTEGER NOT NULL,
  phase TEXT NOT NULL,                  -- CURRENT | FINAL
  UNIQUE(poll_id, version)
);
CREATE INDEX IF NOT EXISTS idx_poll_versions_poll ON poll_versions(poll_id);
"""


def connect(path: Path | None = None, reset: bool = False) -> None:
    global _conn, DB_PATH
    if path is not None:
        DB_PATH = Path(path)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    _conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.executescript(SCHEMA)
    if reset:
        for table in ("poll_versions", "poll_answers", "poll_identities", "polls",
                      "markers", "handovers", "transfers", "slides", "decks", "sessions",
                      "users", "meetings", "meta"):
            _conn.execute(f"DELETE FROM {table}")
        _conn.commit()


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def q(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    with _lock:
        cur = _conn.execute(sql, params)  # type: ignore[union-attr]
        rows = cur.fetchall()
        cur.close()
        return rows


def q1(sql: str, params: tuple = ()) -> sqlite3.Row | None:
    rows = q(sql, params)
    return rows[0] if rows else None


def ex(sql: str, params: tuple = ()) -> None:
    with _lock:
        _conn.execute(sql, params)  # type: ignore[union-attr]


def exmany(sql: str, seq: list[tuple]) -> None:
    with _lock:
        _conn.executemany(sql, seq)  # type: ignore[union-attr]


def commit() -> None:
    with _lock:
        _conn.commit()  # type: ignore[union-attr]


def rollback() -> None:
    with _lock:
        if _conn is not None:
            _conn.rollback()
