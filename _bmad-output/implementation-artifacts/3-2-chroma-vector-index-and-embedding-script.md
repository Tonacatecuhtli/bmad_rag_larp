# Story 3.2: Chroma Vector Index & Embedding Script

Status: done

## Story

As a **developer**,
I want `rag_nord/index/chroma.py` to manage a cosine-similarity Chroma collection and `scripts/embed_index.py` to embed all chunks from SQLite and upsert them into Chroma,
So that the vector index is populated and ready for semantic search, and can be fully rebuilt from SQLite without re-syncing Drive.

## Acceptance Criteria

**AC1** — Given `embed_index.py` is run against a populated SQLite store, when it completes, then every chunk in SQLite has a corresponding vector in the Chroma collection identified by `chunk_id`.

**AC2** — Given the Chroma collection is created, when inspecting its metadata, then it uses `metadata={"hnsw:space": settings.CHROMA_DISTANCE_FN}` (default `"cosine"`) — never hardcoded; collection name is `settings.CHROMA_COLLECTION_NAME` (never hardcoded).

**AC3** — Given `embed_index.py` is run twice on the same unchanged corpus, when it completes the second time, then vectors are upserted (not duplicated); the collection contains the same number of vectors as after the first run.

**AC4** — Given the Chroma index is deleted, when `embed_index.py` is re-run against the existing SQLite store, then the full index is reconstructed from SQLite metadata without re-syncing from Drive (NFR-R2). This requires chunk text to live in SQLite.

**AC5** — Given any module in the codebase, then `index/chroma.py` is the only module that reads or writes `data/chroma/` — no other module touches Chroma directly.

**AC6** — Given the README, when I inspect it, then the `Configuration Reference` section contains a pipeline runbook table showing which variables require which ingest steps to re-run.

## Tasks / Subtasks

- [x] Task 0: Add `chunk_text` to SQLite schema — prerequisite for AC4 (AC1, AC3, AC4)
  - [x] Add `chunk_text TEXT NOT NULL DEFAULT ''` column to `chunks` table in `store.py` `init_db()`
  - [x] Add `chunk_text: str` field to `ChunkRecord` dataclass in `store.py`
  - [x] Update `upsert_chunk()` SQL in `store.py` to persist `chunk_text`
  - [x] Add `get_all_chunks() -> list[ChunkRecord]` to `store.py`
  - [x] Update `chunker.py`: populate `chunk_text=" ".join(window)` in `ChunkRecord` construction
  - [x] Update `tests/test_store.py`: add `chunk_text` to all `ChunkRecord` fixtures
  - [x] Update `tests/test_chunker.py`: add `chunk_text` to all `ChunkRecord` assertions
  - [x] Write migration: `ALTER TABLE chunks ADD COLUMN chunk_text TEXT NOT NULL DEFAULT ''` (add to `init_db()` as idempotent DDL)

- [x] Task 1: Create `rag_nord/index/chroma.py` (AC2, AC5)
  - [x] Module-level `_collection: Collection | None = None` lazy singleton
  - [x] `_get_collection()` → calls `chromadb.PersistentClient(path="data/chroma")` then `get_or_create_collection(name=settings.CHROMA_COLLECTION_NAME, metadata={"hnsw:space": settings.CHROMA_DISTANCE_FN})`, caches globally, logs `chroma.open` with `collection=` field
  - [x] `upsert(chunk_id: str, vector: list[float], metadata: dict, document: str) -> None` — calls `collection.upsert(ids=[chunk_id], embeddings=[vector], metadatas=[metadata], documents=[document])`
  - [x] `query(vector: list[float], n_results: int) -> list[dict]` — calls `collection.query(query_embeddings=[vector], n_results=n_results, include=["metadatas","documents","distances"])` and returns flat list of result dicts
  - [x] `count() -> int` — `collection.count()` (used in tests and health check)
  - [x] All paths from `data/chroma/` — `Path("data/chroma")` like `store.py` uses `Path("data/metadata.db")`

- [x] Task 2: Create `scripts/embed_index.py` (AC1, AC3)
  - [x] Replace `raise NotImplementedError(...)` with real implementation
  - [x] Call `store.init_db()`, `store.get_all_chunks()`
  - [x] For each `ChunkRecord`: call `encoder.encode(chunk.chunk_text, mode="passage")` → `chroma.upsert(chunk.chunk_id, vector, metadata, chunk.chunk_text)`
  - [x] Metadata dict to pass to Chroma: `{"source_file_id": ..., "filename": ..., "page_number": ..., "chunk_index": ..., "web_view_link": ...}` — all fields needed by retriever (Story 4.1)
  - [x] Log `embed.start` with `chunk_count=`, `embed.done` with `chunk_count=`, `embed.chunk` per chunk with `chunk_id=` and `filename=`
  - [x] Structlog + lock already set up in stub — preserve that scaffolding

- [x] Task 3: Create `tests/test_chroma.py` (AC2, AC3, AC5)
  - [x] Use `tmp_path` fixture for isolated Chroma directory per test — patch `rag_nord.index.chroma._collection = None` in autouse fixture
  - [x] Test collection created with correct cosine metadata
  - [x] Test upsert + count roundtrip
  - [x] Test upsert idempotency (same chunk_id upserted twice → count stays 1)
  - [x] Test query returns results sorted by distance
  - [x] Test `CHROMA_COLLECTION_NAME` is read from settings (never hardcoded)
  - [x] Test `CHROMA_DISTANCE_FN` is read from settings

- [x] Task 4: Create `tests/test_embed_index.py` (AC1, AC3)
  - [x] Mock `store.get_all_chunks()`, `encoder.encode()`, `chroma.upsert()`
  - [x] Test every chunk from SQLite is embedded and upserted
  - [x] Test embed_index respects ingest lock (cannot run twice concurrently)
  - [x] Test empty SQLite (no chunks) → no upsert calls, no crash
  - [x] Test structlog events: `embed.start`, `embed.chunk`, `embed.done`

- [x] Task 5: Update `README.md` — Configuration Reference table (AC6)
  - [x] Add or extend `Configuration Reference` section with the pipeline runbook table

## Dev Notes

### Critical Prerequisite: `chunk_text` Missing from SQLite Schema

**This is the most important discovery for this story.** The current `chunks` table and `ChunkRecord` dataclass have NO `chunk_text` column. The architecture (line 392) states "Store raw text in SQLite, never prefixed text" and NFR-R2 requires the index to be fully reconstructible from SQLite alone — but that's impossible if chunk text isn't stored there.

Task 0 MUST be completed before Tasks 1–2 compile. The changes cascade:

```
store.py (ChunkRecord.chunk_text field + upsert_chunk SQL + get_all_chunks)
  → chunker.py (populate chunk_text in ChunkRecord construction)
  → test_store.py (add chunk_text to all fixtures)
  → test_chunker.py (add chunk_text to all ChunkRecord assertions)
```

The migration path for existing `data/metadata.db` (2,068 files synced, 0 chunks yet — `convert_and_chunk.py` has NOT been run):
```sql
ALTER TABLE chunks ADD COLUMN chunk_text TEXT NOT NULL DEFAULT '';
```
Add this as an idempotent `try/except` inside `init_db()` so existing DBs are migrated automatically on first use.

### Chroma Architecture Invariants (from architecture.md §Decision 3)

```
MUST: metadata={"hnsw:space": "cosine"}   # L2 on normalized e5-large → wrong ranking, silent
MUST: collection name from settings.CHROMA_COLLECTION_NAME  # never "rag_nord" literal
MUST: chroma.py is sole owner of data/chroma/ — no other module touches Chroma directly
```

### Chromadb 1.5.9 API (verified against installed version)

```python
import chromadb

client = chromadb.PersistentClient(path="data/chroma")
collection = client.get_or_create_collection(
    name=settings.CHROMA_COLLECTION_NAME,
    metadata={"hnsw:space": settings.CHROMA_DISTANCE_FN}
)

# Upsert
collection.upsert(
    ids=["chunk_id_0001"],
    embeddings=[[0.1, 0.2, ...]],   # list[float] from encoder.encode()
    metadatas=[{"source_file_id": "...", "filename": "...", ...}],
    documents=["raw chunk text"],
)

# Query (for retriever in Story 4.1)
results = collection.query(
    query_embeddings=[[0.1, 0.2, ...]],
    n_results=10,
    include=["metadatas", "documents", "distances"],
)
# results["ids"], results["distances"], results["metadatas"], results["documents"]

# Count
collection.count()  # → int
```

**Pinned:** `chromadb>=0.5.0,<2.0.0` (requirements.txt). The 1.x API is confirmed working. Do NOT use 0.5.x API patterns (e.g. `chromadb.Client()` — deprecated).

### chroma.py Implementation Pattern

```python
# rag_nord/index/chroma.py
from __future__ import annotations
from pathlib import Path
import chromadb
import structlog
from config.settings import settings

log = structlog.get_logger()
CHROMA_DIR = Path("data/chroma")
_collection = None

def _get_collection():
    global _collection
    if _collection is None:
        client = chromadb.PersistentClient(path=str(CHROMA_DIR))
        _collection = client.get_or_create_collection(
            name=settings.CHROMA_COLLECTION_NAME,
            metadata={"hnsw:space": settings.CHROMA_DISTANCE_FN},
        )
        log.info("chroma.open", collection=settings.CHROMA_COLLECTION_NAME,
                 distance_fn=settings.CHROMA_DISTANCE_FN)
    return _collection

def upsert(chunk_id: str, vector: list[float], metadata: dict, document: str) -> None:
    _get_collection().upsert(ids=[chunk_id], embeddings=[vector],
                              metadatas=[metadata], documents=[document])

def query(vector: list[float], n_results: int) -> list[dict]:
    col = _get_collection()
    raw = col.query(query_embeddings=[vector], n_results=n_results,
                    include=["metadatas", "documents", "distances"])
    results = []
    for i, chunk_id in enumerate(raw["ids"][0]):
        results.append({
            "chunk_id": chunk_id,
            "distance": raw["distances"][0][i],
            "document": raw["documents"][0][i],
            **(raw["metadatas"][0][i] or {}),
        })
    return results

def count() -> int:
    return _get_collection().count()
```

### embed_index.py Flow

```python
# scripts/embed_index.py
from rag_nord.embeddings import encoder
from rag_nord.index import chroma
from rag_nord.metadata import store

def main():
    configure_structlog()
    with acquire_ingest_lock():
        store.init_db()
        chunks = store.get_all_chunks()
        log.info("embed.start", chunk_count=len(chunks))
        for chunk in chunks:
            vector = encoder.encode(chunk.chunk_text, mode="passage")
            chroma.upsert(
                chunk_id=chunk.chunk_id,
                vector=vector,
                metadata={
                    "source_file_id": chunk.source_file_id,
                    "filename": chunk.filename,
                    "page_number": chunk.page_number,
                    "chunk_index": chunk.chunk_index,
                    "web_view_link": chunk.web_view_link or "",
                },
                document=chunk.chunk_text,
            )
            log.info("embed.chunk", chunk_id=chunk.chunk_id, filename=chunk.filename)
        log.info("embed.done", chunk_count=len(chunks))
```

### Testing Strategy

**chroma.py tests** — use real Chroma with `tmp_path` to avoid mocking the DB internals (Chroma doesn't mock cleanly):
```python
@pytest.fixture(autouse=True)
def reset_collection(tmp_path, monkeypatch):
    import rag_nord.index.chroma as chroma_mod
    monkeypatch.setattr(chroma_mod, "CHROMA_DIR", tmp_path / "chroma")
    chroma_mod._collection = None
    yield
    chroma_mod._collection = None
```

**embed_index.py tests** — mock all three dependencies:
```python
@patch("scripts.embed_index.store.get_all_chunks")
@patch("scripts.embed_index.encoder.encode")
@patch("scripts.embed_index.chroma.upsert")
```

### Existing Files Being Updated

**`rag_nord/metadata/store.py`** (UPDATE):
- `ChunkRecord` dataclass: add `chunk_text: str` as last field
- `init_db()`: add `chunk_text TEXT NOT NULL DEFAULT ''` with `ALTER TABLE` migration guard
- `upsert_chunk()`: include `chunk_text` in INSERT OR REPLACE columns/values
- New function: `get_all_chunks() -> list[ChunkRecord]` — SELECT * FROM chunks

**`rag_nord/ingestion/chunker.py`** (UPDATE):
- In `chunk_document()`, `ChunkRecord(...)` constructor: add `chunk_text=" ".join(window)`
- This is the only change needed — ChunkRecord gains the field, chunker already has `window`

**`scripts/embed_index.py`** (UPDATE — replace stub):
- Preserve existing: `acquire_ingest_lock`, `configure_structlog`, `if __name__ == "__main__": main()`
- Replace: `raise NotImplementedError(...)` with full implementation

### PYTHONPATH Requirement

Running scripts requires `PYTHONPATH=.` since there's no `setup.py` or `pyproject.toml`:
```bash
PYTHONPATH=. python scripts/embed_index.py
```
Tests run correctly without this because `pytest.ini` or the test runner sets the path.

### Architecture Compliance Checklist

- [ ] `chroma.py` is the only file that imports `chromadb` — verified by test or grep
- [ ] No `"rag_nord"` string literal in `chroma.py` — must use `settings.CHROMA_COLLECTION_NAME`
- [ ] No `"cosine"` string literal in `chroma.py` — must use `settings.CHROMA_DISTANCE_FN`
- [ ] `encoder.encode()` called with `mode="passage"` in embed_index — never `mode="query"`
- [ ] `encoder.py` is sole prefix injector — `embed_index.py` passes raw `chunk.chunk_text`, never prepends `"passage: "` itself

### Project Structure Notes

New file placement follows architecture §Directory Structure:
```
rag_nord/
  index/
    __init__.py   ← exists (empty)
    chroma.py     ← NEW (this story)
```
`data/chroma/` is in `.gitignore` (alongside `data/`). No git tracking needed.

### References

- Architecture §Decision 3: Chroma distance function — [Source: `_bmad-output/planning-artifacts/architecture.md` line 224]
- Architecture §Decision 6: Encoder prefix boundary — [Source: `_bmad-output/planning-artifacts/architecture.md` line 219]
- Architecture §SQLite schema — [Source: `_bmad-output/planning-artifacts/architecture.md` line 221]
- Architecture §"Store raw text in SQLite" — [Source: `_bmad-output/planning-artifacts/architecture.md` line 392]
- NFR-R2: Vector index reconstructible from SQLite — [Source: `_bmad-output/planning-artifacts/epics.md`]
- Epic 3 Story 3.2 ACs — [Source: `_bmad-output/planning-artifacts/epics.md` line 431]
- Chromadb 1.5.9 — installed version, verified via `python3 -c "import chromadb; print(chromadb.__version__)"`
- Previous story (3.1) patterns: lazy singleton `_model`, structlog named fields, mock-all-tests approach

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6 (claude-sonnet-4.6) — bmad-dev-story

### Debug Log References

### Completion Notes List

- Task 0: Added `chunk_text TEXT NOT NULL DEFAULT ''` to chunks schema with idempotent ALTER TABLE migration. Updated `ChunkRecord` dataclass, `upsert_chunk()`, and added `get_all_chunks()`. Updated `chunker.py` to populate `chunk_text`. Fixed all existing test helpers in `test_store.py`, `test_chunker.py`, `test_convert_and_chunk.py`, `test_dedup.py`.
- Task 1: Created `rag_nord/index/chroma.py` — lazy `_collection` singleton, `_get_collection()`, `upsert()`, `query()`, `count()`. Reads collection name and distance fn exclusively from settings.
- Task 2: Replaced `NotImplementedError` stub in `scripts/embed_index.py` with full implementation — `run()` fetches all chunks, encodes each with `mode="passage"`, upserts to Chroma with citation metadata and raw document text.
- Task 3: Created `tests/test_chroma.py` — 17 tests using real Chroma with `tmp_path` isolation.
- Task 4: Created `tests/test_embed_index.py` — 12 tests with fully mocked store/encoder/chroma.
- Task 5: Added Pipeline Runbook table to `README.md` Configuration Reference section.
- All 219 tests pass (up from 184).

### File List

- `rag_nord/metadata/store.py` — added `chunk_text` field to `ChunkRecord`, updated `init_db()` schema + migration, `upsert_chunk()`, added `get_all_chunks()`
- `rag_nord/ingestion/chunker.py` — added `chunk_text=text` to `ChunkRecord` construction
- `rag_nord/index/chroma.py` — NEW: Chroma collection wrapper
- `scripts/embed_index.py` — replaced NotImplementedError stub with full implementation
- `tests/test_chroma.py` — NEW: 17 tests for chroma.py
- `tests/test_embed_index.py` — NEW: 12 tests for embed_index.py
- `tests/test_store.py` — updated `make_chunk()` and `test_chunks_columns`, added `TestGetAllChunks`
- `tests/test_chunker.py` — added `chunk_text` assertion to `test_short_text_produces_one_chunk`
- `tests/test_convert_and_chunk.py` — updated 3 `ChunkRecord` constructions to include `chunk_text`
- `tests/test_dedup.py` — updated 3 `ChunkRecord` constructions to include `chunk_text`
- `README.md` — added Pipeline Runbook table to Configuration Reference section

### Review Findings

- [x] [Review][Patch] Migration `except Exception: pass` swallows real DB errors — fix: catch only `sqlite3.OperationalError`, re-raise unless message contains `"duplicate column name"` [`rag_nord/metadata/store.py` lines 79–83]
- [x] [Review][Patch] `page_number=None` passed raw to Chroma metadata for Google Docs chunks — Chroma API requires `str|int|float|bool`; fix: `chunk.page_number if chunk.page_number is not None else -1` [`scripts/embed_index.py` run()]
- [x] [Review][Patch] Missing ingest-lock concurrency test — spec (Task 4) explicitly requires "Test embed_index respects ingest lock (cannot run twice concurrently)" but `test_embed_index.py` has no such test [`tests/test_embed_index.py`]
- [x] [Review][Defer] `get_all_chunks()` loads entire corpus into memory with `fetchall()` — for large corpora this will OOM; fix is to yield rows in batches [`rag_nord/metadata/store.py` get_all_chunks()] — deferred, acceptable for current corpus size
- [x] [Review][Defer] Migrated rows get `chunk_text=''`; empty text produces embeddings of only the passage prefix — add a skip/warn guard in `run()` for empty chunk_text [`rag_nord/metadata/store.py` migration, `scripts/embed_index.py`] — deferred, production DB currently has 0 chunks
- [x] [Review][Defer] `_collection` lazy singleton has no threading lock — two simultaneous callers can open two `PersistentClient` instances on the same directory [`rag_nord/index/chroma.py` lines 24–35] — deferred, current use is single-threaded; revisit in Story 4 (query API)
- [x] [Review][Defer] `CHROMA_DIR = Path("data/chroma")` is CWD-relative — running from a non-project-root directory silently creates a shadow collection [`rag_nord/index/chroma.py` line 18] — deferred, pre-existing pattern from `store.py` DB_PATH
- [x] [Review][Defer] `encoder.encode()` failure mid-loop leaves Chroma partially indexed with no recovery path — no per-chunk error isolation or embedded-flag in SQLite [`scripts/embed_index.py` lines 22–36] — deferred, re-run is idempotent via upsert
- [x] [Review][Defer] `INSERT OR REPLACE` in `upsert_chunk()` deletes and reinserts rows, would cascade-delete any FK-dependent table — should use `INSERT … ON CONFLICT DO UPDATE` [`rag_nord/metadata/store.py` upsert_chunk] — deferred, pre-existing; no FK-dependent table exists yet
- [x] [Review][Defer] `store.init_db()` called outside lock in `main()` rather than inside `run()` — spec Task 2 says `run()` should call `init_db()`; current placement is before the lock but store already auto-inits at import [`scripts/embed_index.py`] — deferred, functionally equivalent due to module-level init_db()
- [x] [Review][Defer] `query()` silently returns fewer results than `n_results` when collection size < n_results with no signal to caller [`rag_nord/index/chroma.py` query()] — deferred, Story 4 retriever can handle variable-length results
- [x] [Review][Defer] `chunk_text` has no upper-bound size guard before SQLite write — deferred, chunker's sliding window bounds tokens; direct DB writes are internal only
- [x] [Review][Defer] `_model` singleton in `encoder.py` has the same TOCTOU threading race — deferred, pre-existing issue not introduced by this story
