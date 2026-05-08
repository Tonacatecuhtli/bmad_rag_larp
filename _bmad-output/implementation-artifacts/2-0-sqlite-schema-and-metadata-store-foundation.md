# Story 2.0: SQLite Schema & Metadata Store Foundation

Status: done
So that all subsequent ingestion stories can write to the database through a single, architecture-compliant module without touching SQLite directly.

## Acceptance Criteria

1. **Given** the project is set up (Epic 1 complete),
   **when** `store.py` is imported,
   **then** it creates `data/metadata.db` (and `data/` if absent) with:
   - `files` table: `source_file_id` (PK), `filename`, `mime_type`, `modified_time`, `folder_path`, `web_view_link`, `format_priority`, `suppressed` (boolean/INTEGER)
   - `chunks` table: `chunk_id` (PK), `source_file_id`, `filename`, `web_view_link`, `page_number`, `chunk_index`, `token_count`, `content_hash` (SHA-256), `ingest_timestamp`

2. **Given** a file record is upserted via `store.upsert_file(record)`,
   **when** the same `source_file_id` is upserted again with updated fields,
   **then** the existing row is updated in place — no duplicate rows are created.

3. **Given** a chunk record is upserted via `store.upsert_chunk(chunk)`,
   **when** the same `(source_file_id, chunk_index)` key is upserted again,
   **then** the existing row is updated in place — no duplicate chunks are created (NFR-R1).

4. **Given** any module in the project needs to read or write `data/metadata.db`,
   **when** it does so,
   **then** it calls functions in `rag_nord/metadata/store.py` — no other module contains SQLite connection or cursor code.

5. **And** `store.py` uses a context-managed connection that always commits or rolls back atomically — a failed upsert does not leave the database in a partially written state (NFR-R4).

## Tasks / Subtasks

- [x] Task 1: Write `rag_nord/metadata/store.py` (AC: 1, 2, 3, 4, 5)
  - [x] Define `FileRecord` and `ChunkRecord` dataclasses (typed, no raw dicts passed between modules)
  - [x] `_get_db_path()` helper — returns `Path("data/metadata.db")`, creates `data/` if absent
  - [x] `init_db()` — creates `files` and `chunks` tables if not exist (idempotent, safe to call on every import)
  - [x] `upsert_file(record: FileRecord)` — `INSERT OR REPLACE` into `files` keyed on `source_file_id`
  - [x] `upsert_chunk(chunk: ChunkRecord)` — `INSERT OR REPLACE` into `chunks` keyed on `(source_file_id, chunk_index)` via unique constraint
  - [x] Context-managed connection helper `_get_connection()` using `contextlib.contextmanager` — commits on success, rolls back on exception
  - [x] Call `init_db()` at module level so schema is guaranteed on first import

- [x] Task 2: Write `tests/test_store.py` (AC: 1, 2, 3, 5)
  - [x] Test schema: both tables exist with all required columns after import
  - [x] Test `upsert_file` idempotency: second upsert with same `source_file_id` updates, not duplicates
  - [x] Test `upsert_chunk` idempotency: same `(source_file_id, chunk_index)` updates in place
  - [x] Test all citation provenance fields present in chunks table (`filename`, `web_view_link`, `page_number`)
  - [x] Test atomicity: if upsert raises mid-transaction, no partial write remains
  - [x] Use a temp file (`tmp_path` fixture) for `metadata.db` — never touch `data/metadata.db` in tests

## Dev Notes

### ⚠️ Critical Architecture Constraints

- **`metadata/store.py` is the sole owner of `data/metadata.db`** — no other module may import `sqlite3` or hold a connection directly (architecture boundary, line ~500 in architecture.md)
- **Raw text stored in SQLite — never prefixed** — `chunker.py` (Story 2.4) will store raw chunk text; `encoder.py` (Story 3.1) applies `"passage: "` prefix at encode time only. `store.py` must never touch prefixes.
- **Citation provenance chain is critical** — `web_view_link + filename + page_number` must be intact in every chunk record; any missing field means the librarian can't open the source document
- **`source_file_id` is Drive's stable file ID** — never use `filename` as a dedup key; files can be renamed without losing their chunk history
- **Upsert key for chunks:** `(source_file_id, chunk_index)` — a unique constraint on these two columns enables `INSERT OR REPLACE` to update rather than append
- **`suppressed` field** in `files` table is an INTEGER (0/1) used by Story 2.2 dedup logic — store.py defines the schema, dedup.py will read/write it

### `FileRecord` and `ChunkRecord` — Complete Field Specifications

```python
from dataclasses import dataclass
from typing import Optional

@dataclass
class FileRecord:
    source_file_id: str       # Drive's stable file ID (PK) — survives renames
    filename: str             # Current filename (may change on rename)
    mime_type: str            # e.g. "application/pdf"
    modified_time: str        # ISO 8601 string from Drive API
    folder_path: str          # Human-readable path string, e.g. "Regelwerk/Kapitel 1"
    web_view_link: str        # Drive URL for citations
    format_priority: int      # 1=Google Doc, 2=DOCX, 3=PDF (used by dedup)
    suppressed: int           # 0=active, 1=suppressed by dedup (lower priority duplicate)

@dataclass
class ChunkRecord:
    chunk_id: str             # Unique ID, e.g. f"{source_file_id}_{chunk_index:04d}"
    source_file_id: str       # FK → files.source_file_id
    filename: str             # Denormalized for fast citation display
    web_view_link: str        # Denormalized for citations
    page_number: Optional[int]  # None for Google Docs (no page concept)
    chunk_index: int          # 0-based index within the file
    token_count: int          # Number of tokens in this chunk
    content_hash: str         # SHA-256 of raw chunk text (for dedup, Story 2.2)
    ingest_timestamp: str     # ISO 8601 UTC string, set at ingest time
```

### `store.py` — Implementation Pattern

```python
import sqlite3
import contextlib
from pathlib import Path
from config.settings import settings  # not used in 2.0, but import pattern established

DB_PATH = Path("data/metadata.db")

def _ensure_data_dir() -> Path:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return DB_PATH

@contextlib.contextmanager
def _get_connection():
    conn = sqlite3.connect(_ensure_data_dir())
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def init_db() -> None:
    with _get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS files (
                source_file_id  TEXT PRIMARY KEY,
                filename        TEXT NOT NULL,
                mime_type       TEXT NOT NULL,
                modified_time   TEXT NOT NULL,
                folder_path     TEXT NOT NULL,
                web_view_link   TEXT NOT NULL,
                format_priority INTEGER NOT NULL DEFAULT 3,
                suppressed      INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS chunks (
                chunk_id        TEXT PRIMARY KEY,
                source_file_id  TEXT NOT NULL,
                filename        TEXT NOT NULL,
                web_view_link   TEXT NOT NULL,
                page_number     INTEGER,
                chunk_index     INTEGER NOT NULL,
                token_count     INTEGER NOT NULL,
                content_hash    TEXT NOT NULL,
                ingest_timestamp TEXT NOT NULL,
                UNIQUE (source_file_id, chunk_index),
                FOREIGN KEY (source_file_id) REFERENCES files(source_file_id)
            );
        """)

# Call at module level — schema guaranteed on first import
init_db()
```

> **`conn.executescript()`** runs SQL with implicit transaction handling. For individual upserts, use `conn.execute()` within `_get_connection()` context so the contextmanager controls commit/rollback.

### Upsert Pattern

```python
def upsert_file(record: FileRecord) -> None:
    with _get_connection() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO files
               (source_file_id, filename, mime_type, modified_time,
                folder_path, web_view_link, format_priority, suppressed)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (record.source_file_id, record.filename, record.mime_type,
             record.modified_time, record.folder_path, record.web_view_link,
             record.format_priority, record.suppressed),
        )
```

`INSERT OR REPLACE` on a PRIMARY KEY conflict deletes the old row and inserts the new one — effectively an upsert. The unique constraint on `(source_file_id, chunk_index)` in chunks enables the same pattern for chunk records.

### Testing Pattern — Use `tmp_path` to Isolate DB

```python
import pytest
from pathlib import Path
import rag_nord.metadata.store as store_module

@pytest.fixture
def tmp_store(tmp_path, monkeypatch):
    """Redirect store DB to a temporary path for test isolation."""
    test_db = tmp_path / "test_metadata.db"
    monkeypatch.setattr(store_module, "DB_PATH", test_db)
    store_module.init_db()  # recreate schema in temp path
    return store_module
```

> **Critical:** Do NOT let tests write to `data/metadata.db`. Always patch `DB_PATH` via `monkeypatch.setattr`.

### Atomicity Test Pattern

```python
def test_failed_upsert_leaves_no_partial_write(tmp_store, tmp_path):
    """A upsert that raises mid-way should not leave partial data."""
    # Insert a valid record first
    tmp_store.upsert_file(make_file_record("file-1"))

    # Now attempt an invalid upsert (constraint violation or forced exception)
    with pytest.raises(Exception):
        with tmp_store._get_connection() as conn:
            conn.execute("INSERT INTO files (source_file_id) VALUES (?)", ("file-2",))
            raise RuntimeError("forced rollback")

    # Verify "file-2" was not committed
    import sqlite3
    conn = sqlite3.connect(tmp_store.DB_PATH)
    rows = conn.execute("SELECT source_file_id FROM files").fetchall()
    conn.close()
    assert not any(r[0] == "file-2" for r in rows)
```

### Learnings from Story 1.1 / 1.2

- `rag_nord/metadata/__init__.py` is empty — created in Story 1.1; no changes needed
- `data/` directory and `data/.gitkeep` exist from Story 1.1; `data/metadata.db` is gitignored
- `from config.settings import settings` pattern is the only allowed env access — `store.py` itself doesn't need settings in Story 2.0 but should still import via that pattern for any future config needs
- All snake_case: `source_file_id`, `web_view_link`, `ingest_timestamp` (architecture naming rule, no camelCase)

### References

- [Source: architecture.md#Architecture Constraint 2] — SQLite schema minimum columns, upsert key `(source_file_id, chunk_index)`
- [Source: architecture.md#Data Ownership Boundaries] — `metadata/store.py` is sole SQLite owner
- [Source: architecture.md#Data Flow — Ingest path] — store.py called twice per file: file record then chunk records
- [Source: architecture.md#Ingest idempotency] — upsert strategy, never append
- [Source: architecture.md#Decision Impact Analysis] — `store.py` is dependency #2 in hard sequence
- [Source: epics.md#Story 2.0] — Acceptance criteria (verbatim)
- [Source: prd.md#NFR-R1] — Idempotent upserts
- [Source: prd.md#NFR-R4] — Atomic transactions (context-managed connection)

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6

### Debug Log References

No blockers; clean TDD implementation.

### Completion Notes List

- RED: 16 tests written covering schema, file/chunk upserts, citation fields, page_number nullable, atomicity — all confirmed failing before implementation
- GREEN: `rag_nord/metadata/store.py` created with `FileRecord`/`ChunkRecord` dataclasses, `_get_connection()` context manager, `init_db()` (idempotent), `upsert_file()`, `upsert_chunk()`, module-level `init_db()` call
- 16/16 new tests pass; 32/32 total tests pass (no regressions)
- Architecture boundary enforced: only `store.py` imports `sqlite3`
- `UNIQUE (source_file_id, chunk_index)` constraint on chunks table enables `INSERT OR REPLACE` idempotency
- Citation provenance fields (`filename`, `web_view_link`, `page_number`) denormalized onto chunk rows for fast retrieval

### File List

- `rag_nord/metadata/store.py` (new)
- `tests/test_store.py` (new)

### Change Log

- 2025-07-04: Story 2.0 implemented — SQLite schema + metadata store (Claude Sonnet 4.6)

## Review Findings

- [x] [Review][Patch] `executescript()` implicit COMMIT voids rollback — replaced with two individual `conn.execute()` calls [store.py:init_db]
- [x] [Review][Patch] `web_view_link TEXT NOT NULL` — changed to nullable `TEXT` in schema; `Optional[str]` on dataclasses [store.py:init_db]
- [x] [Review][Patch] `upsert_file` resets `suppressed=1→0` on every sync — changed to `INSERT … ON CONFLICT DO UPDATE` preserving `suppressed` [store.py:upsert_file]
- [x] [Review][Patch] `suppress_file` silent no-op on unknown ID — added `cursor.rowcount == 0` warning [store.py:suppress_file]
- [x] [Review][Defer] Module-level `init_db()` runs on every import — same pattern as `settings = Settings()` (accepted in story 1-2 review); defer to pipeline-startup refactor
- [x] [Review][Defer] `DB_PATH` CWD-relative — same pattern as `.env` path (accepted in story 1-2 review); defer to deployment story

