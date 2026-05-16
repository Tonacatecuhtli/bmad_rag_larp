"""SQLite metadata store — sole owner of data/metadata.db.

All other modules must use the public functions in this module.
No other module may import sqlite3 or hold a DB connection directly.
"""
import contextlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import structlog

log = structlog.get_logger()


# ── DB path ───────────────────────────────────────────────────────────────────

DB_PATH = Path("data/metadata.db")


def _ensure_data_dir() -> Path:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return DB_PATH


# ── Connection context manager ────────────────────────────────────────────────

@contextlib.contextmanager
def _get_connection():
    """Context-managed SQLite connection: commits on success, rolls back on error."""
    conn = sqlite3.connect(_ensure_data_dir())
    conn.row_factory = sqlite3.Row
    # Enforce foreign key constraints
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Schema ────────────────────────────────────────────────────────────────────

def init_db() -> None:
    """Create tables if they don't exist. Idempotent — safe to call multiple times."""
    with _get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS files (
                source_file_id   TEXT PRIMARY KEY,
                filename         TEXT NOT NULL,
                mime_type        TEXT NOT NULL,
                modified_time    TEXT NOT NULL,
                folder_path      TEXT NOT NULL,
                web_view_link    TEXT,
                format_priority  INTEGER NOT NULL DEFAULT 3,
                suppressed       INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chunks (
                chunk_id          TEXT PRIMARY KEY,
                source_file_id    TEXT NOT NULL,
                filename          TEXT NOT NULL,
                web_view_link     TEXT,
                page_number       INTEGER,
                chunk_index       INTEGER NOT NULL,
                token_count       INTEGER NOT NULL,
                content_hash      TEXT NOT NULL,
                ingest_timestamp  TEXT NOT NULL,
                chunk_text        TEXT NOT NULL DEFAULT '',
                UNIQUE (source_file_id, chunk_index),
                FOREIGN KEY (source_file_id) REFERENCES files(source_file_id)
            )
        """)
        # Migration: add chunk_text column to existing databases that predate this field.
        try:
            conn.execute("ALTER TABLE chunks ADD COLUMN chunk_text TEXT NOT NULL DEFAULT ''")
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc):
                raise
        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id          TEXT PRIMARY KEY,
                title       TEXT,
                created_at  TEXT NOT NULL,
                updated_at  TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversation_messages (
                id              TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                role            TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content         TEXT NOT NULL,
                citations       TEXT,
                created_at      TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            )
        """)


# ── Data records ──────────────────────────────────────────────────────────────

@dataclass
class FileRecord:
    source_file_id: str    # Drive's stable file ID (PK) — survives renames
    filename: str          # Current filename (updated on rename)
    mime_type: str         # e.g. "application/pdf"
    modified_time: str     # ISO 8601 string from Drive API
    folder_path: str       # Human-readable path, e.g. "Regelwerk/Kapitel 1"
    web_view_link: Optional[str]  # Drive URL used in citations; None if unavailable
    format_priority: int   # 1=Google Doc, 2=DOCX, 3=PDF — used by dedup
    suppressed: int        # 0=active, 1=suppressed by dedup (lower priority dup)


@dataclass
class ChunkRecord:
    chunk_id: str              # Unique ID, e.g. f"{source_file_id}_{chunk_index:04d}"
    source_file_id: str        # FK → files.source_file_id
    filename: str              # Denormalized for fast citation display
    web_view_link: Optional[str]   # Denormalized for citations; None if unavailable
    page_number: Optional[int] # None for Google Docs (no page concept)
    chunk_index: int           # 0-based index within the file
    token_count: int           # Token count of this chunk
    content_hash: str          # SHA-256 of raw chunk text (for dedup)
    ingest_timestamp: str      # ISO 8601 UTC string
    chunk_text: str            # Raw text of this chunk (never prefixed)


# ── Public API ────────────────────────────────────────────────────────────────

def upsert_file(record: FileRecord) -> None:
    """Insert or update a file metadata record keyed on source_file_id.

    On conflict, updates all mutable metadata fields but intentionally
    preserves the existing ``suppressed`` flag so dedup decisions survive
    subsequent sync runs.
    """
    with _get_connection() as conn:
        conn.execute(
            """INSERT INTO files
               (source_file_id, filename, mime_type, modified_time,
                folder_path, web_view_link, format_priority, suppressed)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(source_file_id) DO UPDATE SET
                   filename        = excluded.filename,
                   mime_type       = excluded.mime_type,
                   modified_time   = excluded.modified_time,
                   folder_path     = excluded.folder_path,
                   web_view_link   = excluded.web_view_link,
                   format_priority = excluded.format_priority""",
            (
                record.source_file_id,
                record.filename,
                record.mime_type,
                record.modified_time,
                record.folder_path,
                record.web_view_link,
                record.format_priority,
                record.suppressed,
            ),
        )


def upsert_chunk(chunk: ChunkRecord) -> None:
    """Insert or replace a chunk record keyed on (source_file_id, chunk_index)."""
    with _get_connection() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO chunks
               (chunk_id, source_file_id, filename, web_view_link,
                page_number, chunk_index, token_count, content_hash,
                ingest_timestamp, chunk_text)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                chunk.chunk_id,
                chunk.source_file_id,
                chunk.filename,
                chunk.web_view_link,
                chunk.page_number,
                chunk.chunk_index,
                chunk.token_count,
                chunk.content_hash,
                chunk.ingest_timestamp,
                chunk.chunk_text,
            ),
        )


def get_active_files() -> list[FileRecord]:
    """Return all file records where suppressed=0."""
    with _get_connection() as conn:
        rows = conn.execute("SELECT * FROM files WHERE suppressed=0").fetchall()
    return [FileRecord(
        source_file_id=row["source_file_id"],
        filename=row["filename"],
        mime_type=row["mime_type"],
        modified_time=row["modified_time"],
        folder_path=row["folder_path"],
        web_view_link=row["web_view_link"],
        format_priority=row["format_priority"],
        suppressed=row["suppressed"],
    ) for row in rows]


def suppress_file(source_file_id: str) -> None:
    """Mark a file record as suppressed (suppressed=1). Idempotent."""
    with _get_connection() as conn:
        cursor = conn.execute(
            "UPDATE files SET suppressed=1 WHERE source_file_id=?",
            (source_file_id,),
        )
    if cursor.rowcount == 0:
        log.warning("suppress_file.not_found", source_file_id=source_file_id)


def chunk_exists_with_hash(source_file_id: str, content_hash: str) -> bool:
    """Return True if ≥1 chunk exists for source_file_id with matching content_hash."""
    with _get_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE source_file_id=? AND content_hash=?",
            (source_file_id, content_hash),
        ).fetchone()
    return row[0] > 0


def get_all_chunks() -> list[ChunkRecord]:
    """Return all chunk records ordered by chunk_id.

    Used by embed_index.py to drive the embedding loop. Every chunk returned
    carries its raw ``chunk_text`` so the caller can pass it to ``encoder.encode``
    without re-reading any files from disk.
    """
    with _get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM chunks ORDER BY chunk_id"
        ).fetchall()
    return [ChunkRecord(
        chunk_id=row["chunk_id"],
        source_file_id=row["source_file_id"],
        filename=row["filename"],
        web_view_link=row["web_view_link"],
        page_number=row["page_number"],
        chunk_index=row["chunk_index"],
        token_count=row["token_count"],
        content_hash=row["content_hash"],
        ingest_timestamp=row["ingest_timestamp"],
        chunk_text=row["chunk_text"],
    ) for row in rows]



def search_chunks_by_text(search_text: str, limit: int = 10) -> list[ChunkRecord]:
    """Case-insensitive substring search across all chunk_text values.

    Fallback retrieval path for FR17 — used when semantic search returns
    no results (invented proper nouns with no embedding anchor).
    LIKE metacharacters in ``search_text`` are escaped so user input is
    treated as a literal substring, never as a wildcard pattern.
    Returns up to ``limit`` results; order is undefined (SQLite scan order).
    """
    escaped = search_text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    with _get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM chunks WHERE lower(chunk_text) LIKE lower(?) ESCAPE '\\' LIMIT ?",
            (f"%{escaped}%", limit),
        ).fetchall()
    return [ChunkRecord(
        chunk_id=row["chunk_id"],
        source_file_id=row["source_file_id"],
        filename=row["filename"],
        web_view_link=row["web_view_link"],
        page_number=row["page_number"],
        chunk_index=row["chunk_index"],
        token_count=row["token_count"],
        content_hash=row["content_hash"],
        ingest_timestamp=row["ingest_timestamp"],
        chunk_text=row["chunk_text"],
    ) for row in rows]



# ── Conversation API ──────────────────────────────────────────────────────────

def create_conversation() -> str:
    """Create a new conversation and return its UUID."""
    conv_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    with _get_connection() as conn:
        conn.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, NULL, ?, ?)",
            (conv_id, now, now),
        )
    return conv_id


def append_message(
    conversation_id: str,
    role: str,
    content: str,
    citations: Optional[list] = None,
) -> str:
    """Append a message to a conversation; refresh conversation updated_at. Returns message UUID."""
    msg_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    citations_json = json.dumps(citations) if citations is not None else None
    with _get_connection() as conn:
        conn.execute(
            """INSERT INTO conversation_messages
               (id, conversation_id, role, content, citations, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (msg_id, conversation_id, role, content, citations_json, now),
        )
        conn.execute(
            "UPDATE conversations SET updated_at=? WHERE id=?",
            (now, conversation_id),
        )
    return msg_id


def update_conversation_title(conversation_id: str, title: str) -> None:
    """Set the title of a conversation and refresh updated_at."""
    now = datetime.now(timezone.utc).isoformat()
    with _get_connection() as conn:
        conn.execute(
            "UPDATE conversations SET title=?, updated_at=? WHERE id=?",
            (title, now, conversation_id),
        )


def list_conversations() -> list[dict]:
    """Return all conversations ordered by updated_at DESC."""
    with _get_connection() as conn:
        rows = conn.execute(
            "SELECT id, title, created_at, updated_at FROM conversations ORDER BY updated_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def get_conversation_messages(conversation_id: str) -> list[dict]:
    """Return all messages for a conversation ordered by created_at ASC.

    The ``citations`` field is deserialized from JSON to a Python list;
    NULL citations become an empty list.
    """
    with _get_connection() as conn:
        rows = conn.execute(
            """SELECT id, conversation_id, role, content, citations, created_at
               FROM conversation_messages
               WHERE conversation_id=?
               ORDER BY created_at ASC""",
            (conversation_id,),
        ).fetchall()
    result = []
    for row in rows:
        msg = dict(row)
        msg["citations"] = json.loads(msg["citations"]) if msg["citations"] else []
        result.append(msg)
    return result


def delete_conversation(conversation_id: str) -> None:
    """Delete a conversation and all its messages (CASCADE). No-op if not found."""
    with _get_connection() as conn:
        conn.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))


def migrate_chat_history_json() -> None:
    """Import legacy data/chat_history.json into the conversations table.

    Each entry in the JSON list must have ``role`` and ``content`` keys.
    ``citations`` is preserved if present. The file is renamed to
    ``chat_history.json.migrated`` on success. No-op if the file does not exist
    or if the JSON root is not a list.

    All DB writes occur in a single transaction — the operation is atomic.
    """
    chat_path = Path("data/chat_history.json")
    if not chat_path.exists():
        return

    try:
        entries = json.loads(chat_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        log.warning(
            "store.migration_skipped",
            reason="chat_history.json contains invalid JSON",
            error=str(exc),
        )
        chat_path.rename(chat_path.with_suffix(".json.broken"))
        return

    if not isinstance(entries, list):
        log.warning(
            "store.migration_skipped",
            reason="chat_history.json root is not a list",
            type=type(entries).__name__,
        )
        return

    conv_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    with _get_connection() as conn:
        conn.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (conv_id, "Importierte Unterhaltung", now, now),
        )
        for entry in entries:
            msg_id = str(uuid.uuid4())
            msg_time = datetime.now(timezone.utc).isoformat()
            citations = entry.get("citations")
            citations_json = json.dumps(citations) if citations is not None else None
            conn.execute(
                """INSERT INTO conversation_messages
                   (id, conversation_id, role, content, citations, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (msg_id, conv_id, entry.get("role", "user"), entry.get("content", ""), citations_json, msg_time),
            )

    chat_path.rename(chat_path.with_suffix(".json.migrated"))
    log.info("store.migration_complete", message_count=len(entries))


# ── Module-level init — schema guaranteed on first import ─────────────────────
init_db()
