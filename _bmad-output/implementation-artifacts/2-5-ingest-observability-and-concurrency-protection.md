# Story 2.5: Ingest Observability & Concurrency Protection

Status: done

## Story

As a **developer**,
I want the ingest scripts to enforce a concurrency lock preventing simultaneous runs and to expose the per-file ingest log and SQLite metadata for inspection and correction,
so that I can safely troubleshoot ingestion failures and maintain corpus integrity without risking index corruption.

## Acceptance Criteria

1. **Given** an ingest run is already in progress (`data/.ingest.lock` exists and is held),
   **When** I run any ingest script (`drive_sync.py`, `convert_and_chunk.py`, or `embed_index.py`),
   **Then** the script prints an actionable error ("Ingest already in progress — remove `data/.ingest.lock` if the previous run has finished") and exits with code 1.

2. **Given** an ingest run completes normally or is interrupted by an exception,
   **When** the script exits,
   **Then** the lock file is always released (`fcntl.flock` in a `try/finally` block) — no orphaned lock after a crash.

3. **Given** a failed or interrupted ingest run,
   **When** I inspect the SQLite metadata store,
   **Then** previously ingested chunks are intact — partial results from the failed run are isolated (per-file error handling, run continues on individual file failure).

4. **Given** I want to inspect dedup decisions,
   **When** I query `data/metadata.db` (e.g., via `sqlite3` CLI or Python),
   **Then** the `chunks` table is queryable by `source_file_id`, `filename`, or `content_hash`; I can `UPDATE` or `DELETE` individual rows to correct dedup errors.

5. **Given** I want filterable ingest output,
   **When** I pipe script output through `grep '"status": "ocr_flagged"'`,
   **Then** only the relevant log entries appear — structlog is configured for JSON output across all scripts.

6. **Given** a full ingest run against 3,000 files,
   **When** any individual file fails,
   **Then** the run continues and logs the failure rather than aborting (NFR-P3).

## Tasks / Subtasks

- [x] Task 1: Create `rag_nord/ingestion/lock.py` — concurrency lock context manager (AC: 1, 2)
  - [x] 1.1 Write failing tests in `tests/test_lock.py` (RED phase): lock acquired successfully, lock collision exits with code 1, lock released in finally block even when exception raised inside context, `data/` directory created if missing
  - [x] 1.2 Implement `acquire_ingest_lock()` context manager using `fcntl.flock(LOCK_EX | LOCK_NB)` on `data/.ingest.lock`; on `BlockingIOError` log error and `sys.exit(1)`; `try/finally` releases lock unconditionally
  - [x] 1.3 Run tests — confirm all pass

- [x] Task 2: Create `rag_nord/logging_config.py` — structlog JSON configuration (AC: 5)
  - [x] 2.1 Write failing test in `tests/test_logging_config.py` (RED phase): after calling `configure_structlog()`, `structlog.is_configured()` returns True; a log event renders as valid JSON with expected fields
  - [x] 2.2 Implement `configure_structlog()` — idempotent, configures `structlog.configure()` with JSON processor chain (add_log_level, TimeStamper ISO, JSONRenderer); safe to call multiple times
  - [x] 2.3 Run tests — confirm all pass

- [x] Task 3: Wire lock + structlog into all three ingest scripts (AC: 1, 2, 5)
  - [x] 3.1 Update `scripts/drive_sync.py` — call `configure_structlog()` at top of `main()`, wrap body with `acquire_ingest_lock()` context manager
  - [x] 3.2 Update `scripts/convert_and_chunk.py` — call `configure_structlog()` at top of `run()`, wrap body with `acquire_ingest_lock()` context manager
  - [x] 3.3 Update `scripts/embed_index.py` — add `main()` function that calls `configure_structlog()` + `acquire_ingest_lock()` and then raises `NotImplementedError`; update `if __name__ == "__main__"` to call `main()`
  - [x] 3.4 Write tests for lock wiring: mock `acquire_ingest_lock` in `test_convert_and_chunk.py` and `test_drive_sync_script.py` to verify it is called

- [x] Task 4: Add per-file error isolation to `scripts/convert_and_chunk.py` (AC: 3, 6)
  - [x] 4.1 Write failing test: when `extractor.extract_file()` raises an unexpected exception for one file, the script continues processing remaining files and logs `status="error"` (RED phase)
  - [x] 4.2 Wrap the per-file loop body in `try/except Exception as exc: log.error("convert.error", filename=..., error=str(exc), status="error"); continue`
  - [x] 4.3 Run full test suite — confirm 0 regressions

- [x] Task 5: Verify SQLite queryability (AC: 4)
  - [x] 5.1 Write a documentation test (or confirm via existing store tests) that `chunks` table has `source_file_id`, `filename`, `content_hash` columns — no code changes needed if already in place
  - [x] 5.2 Add a brief README note on how to query/correct the metadata store (one-liner examples)

- [x] Task 6: Run full regression suite and update sprint status (AC: all)
  - [x] 6.1 Run all 129+ existing tests plus new tests — confirm 0 failures
  - [x] 6.2 Mark story `review` in sprint-status.yaml

## Dev Notes

### Architecture Context

**Concurrency lock requirement (FR35 / Gap 1 from architecture review):**
> "Lock file path: `data/.ingest.lock`. Acquire at start of `scripts/drive_sync.py`; release on completion or exception. `scripts/convert_and_chunk.py` and `scripts/embed_index.py` also check for lock presence before running. Use Python `fcntl.flock` (Unix) or a simple pid-file pattern. If lock exists: print actionable error and exit code 1."

[Source: `_bmad-output/planning-artifacts/architecture.md` § Gap 1 — FR35]

**Structlog JSON output requirement:**
> "structlog (structured JSON output). Per-file ingest log (FR33) requires filterable, parseable output — `{"status": "ocr_flagged", "file": "...", "confidence": 0.43}` entries that Lars can grep/filter by status."

[Source: `_bmad-output/planning-artifacts/architecture.md` § Decision 6: Logging]

**Enforcement rule from architecture:**
> "Log via structlog with named fields — never `print()`"

[Source: `_bmad-output/planning-artifacts/architecture.md` § Enforcement Summary]

### Implementation Spec: `rag_nord/ingestion/lock.py`

```python
import contextlib
import fcntl
import sys
from pathlib import Path

import structlog

LOCK_FILE = Path("data/.ingest.lock")
log = structlog.get_logger()

@contextlib.contextmanager
def acquire_ingest_lock():
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd = LOCK_FILE.open("w")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fd.close()
        log.error(
            "ingest.lock_collision",
            status="error",
            message="Ingest already in progress — remove data/.ingest.lock if the previous run has finished",
        )
        sys.exit(1)
    try:
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        fd.close()
```

**Critical test strategy for lock:** `fcntl.flock` must be mocked — tests cannot actually compete for file locks. Use `unittest.mock.patch("rag_nord.ingestion.lock.fcntl.flock")` to simulate both success and `BlockingIOError`.

**Important:** `sys.exit(1)` inside `acquire_ingest_lock` — test this with `pytest.raises(SystemExit) as exc_info` and assert `exc_info.value.code == 1`.

### Implementation Spec: `rag_nord/logging_config.py`

```python
import structlog

_configured = False

def configure_structlog() -> None:
    global _configured
    if _configured:
        return
    structlog.configure(
        processors=[
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(0),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
    )
    _configured = True
```

**Note:** `structlog.is_configured()` alone is NOT a reliable test guard — use the module-level `_configured` flag. Tests must reset `_configured = False` between test runs (use monkeypatch or direct assignment in teardown).

**JSON output will look like:**
```json
{"level": "info", "timestamp": "2024-01-01T00:00:00Z", "event": "convert.done", "filename": "Lore.pdf", "chunk_count": 12}
{"level": "error", "timestamp": "2024-01-01T00:00:01Z", "event": "ingest.lock_collision", "status": "error", "message": "Ingest already in progress..."}
```

### Implementation Spec: Script Updates

**`scripts/drive_sync.py`** — minimal change, add 2 imports + 2 calls:
```python
from rag_nord.ingestion.lock import acquire_ingest_lock
from rag_nord.logging_config import configure_structlog

def main() -> None:
    configure_structlog()
    with acquire_ingest_lock():
        service = build_service()
        records = sync_drive(service)
        ...
```

**`scripts/convert_and_chunk.py`** — same pattern + per-file try/except:
```python
from rag_nord.ingestion.lock import acquire_ingest_lock
from rag_nord.logging_config import configure_structlog

def run() -> None:
    configure_structlog()
    with acquire_ingest_lock():
        service = build_service()
        active_files = store.get_active_files()
        log.info("convert.start", file_count=len(active_files))

        for record in active_files:
            try:
                result = extractor.extract_file(record, service)
                if result is None:
                    continue
                if dedup.is_content_unchanged(record.source_file_id, result.content_hash):
                    log.info("convert.skipped", filename=record.filename, reason="content unchanged")
                    continue
                chunks = chunker.chunk_document(result, record)
                for chunk in chunks:
                    store.upsert_chunk(chunk)
                log.info("convert.done", filename=record.filename, chunk_count=len(chunks))
            except Exception as exc:
                log.error("convert.error", filename=record.filename, error=str(exc), status="error")
```

**`scripts/embed_index.py`** — promote stub to a `main()` function with lock:
```python
from rag_nord.ingestion.lock import acquire_ingest_lock
from rag_nord.logging_config import configure_structlog

def main() -> None:
    configure_structlog()
    with acquire_ingest_lock():
        raise NotImplementedError("Story 3.2: Chroma Vector Index & Embedding Script")

if __name__ == "__main__":
    main()
```

### Testing Patterns

All existing scripts tested via `unittest.mock.patch`. Test lock wiring by patching `acquire_ingest_lock` as a no-op context manager:

```python
from contextlib import nullcontext
patch("scripts.convert_and_chunk.acquire_ingest_lock", return_value=nullcontext())
```

For per-file error isolation test — raise `RuntimeError` from `extractor.extract_file` on first call, succeed on second; verify second file is processed and `log.error` is called with `status="error"`.

For structlog test — use `structlog.testing.capture_logs()` context manager to capture bound log events as dicts and assert on their fields.

### SQLite Queryability (AC 4) — Already Satisfied

`store.py` creates the `chunks` table with `source_file_id`, `filename`, `content_hash` columns. No code changes required. This AC is satisfied by existing implementation. Task 5.1 is a verification test only.

Useful one-liners to document in README:
```bash
# List all files with chunk counts
sqlite3 data/metadata.db "SELECT filename, COUNT(*) FROM chunks GROUP BY filename"
# Find all OCR-flagged chunks
sqlite3 data/metadata.db "SELECT DISTINCT filename FROM chunks WHERE ocr_flagged = 1"
# Delete chunks for a file (force re-ingest)
sqlite3 data/metadata.db "DELETE FROM chunks WHERE source_file_id = 'YOUR_FILE_ID'"
```

### What Must NOT Change

- `ChunkRecord`, `FileRecord` schemas in `store.py` — do NOT modify
- `extractor.py`, `chunker.py`, `dedup.py`, `drive.py` — no changes needed
- Existing log event names (`convert.done`, `convert.skipped`, etc.) — preserve exactly
- `config/settings.py` — no changes needed (lock path is hardcoded, not configurable)

### Previous Story Learnings (2.4)

- `_patch_all(param=None)` sentinel anti-pattern — use explicit mocks when testing None return values
- `contextlib.nullcontext()` is the correct way to mock context managers in tests
- `patch.object(mod, "settings", mock_settings)` pattern works for Pydantic BaseSettings mocking
- `sys.exit()` calls must be tested with `pytest.raises(SystemExit)`

### Project Structure Notes

New files:
- `rag_nord/ingestion/lock.py` — NEW
- `rag_nord/logging_config.py` — NEW (note: top-level `rag_nord/` not a subpackage)
- `tests/test_lock.py` — NEW
- `tests/test_logging_config.py` — NEW
- `tests/test_drive_sync_script.py` — NEW (tests for scripts/drive_sync.py lock wiring)

Modified files:
- `scripts/drive_sync.py` — add lock + configure_structlog
- `scripts/convert_and_chunk.py` — add lock + configure_structlog + per-file try/except
- `scripts/embed_index.py` — promote stub to main() + add lock
- `tests/test_convert_and_chunk.py` — add per-file error isolation test + lock wiring test
- `README.md` — add SQLite query one-liners under corpus management section

### References

- [Source: `_bmad-output/planning-artifacts/architecture.md` § Gap 1 — FR35] — lock file path and mechanism
- [Source: `_bmad-output/planning-artifacts/architecture.md` § Decision 6: Logging] — structlog JSON
- [Source: `_bmad-output/planning-artifacts/epics.md` § Story 2.5] — all 6 acceptance criteria
- [Source: `scripts/convert_and_chunk.py`] — existing loop structure being modified
- [Source: `scripts/drive_sync.py`] — existing main() being modified

## Dev Agent Record

### Agent Model Used

claude-sonnet-4.6

### Debug Log References

None — clean implementation, no debugging needed.

### Completion Notes List

- Task 1: `rag_nord/ingestion/lock.py` — 9 tests covering happy path, lock collision (sys.exit(1)), crash safety (finally release), and non-release on failed acquire. All use `patch.object(lock_mod.fcntl, "flock")` — no real file locking in tests.
- Task 2: `rag_nord/logging_config.py` — 7 tests. Module-level `_configured` flag used for idempotency (more reliable than `structlog.is_configured()`). `setup_function()` resets flag + `structlog.reset_defaults()` between tests.
- Task 3: All 3 scripts updated. `drive_sync.py` and `convert_and_chunk.py` call `configure_structlog()` then wrap body in `acquire_ingest_lock()`. `embed_index.py` promoted from bare `if __name__ == "__main__"` to a `main()` function with lock.
- Task 4: Per-file `try/except Exception` added to `convert_and_chunk.py` loop. Logs `status="error"` with filename and error string. Run never aborts on individual file failure.
- Task 5: SQLite columns verified via Python assertion (no new production code needed). README updated with query one-liners and concurrency lock documentation.
- Task 6: 153/153 tests pass. +24 new tests total.

### File List

- `rag_nord/ingestion/lock.py` — NEW
- `rag_nord/logging_config.py` — NEW
- `tests/test_lock.py` — NEW (9 tests)
- `tests/test_logging_config.py` — NEW (7 tests)
- `tests/test_drive_sync_script.py` — NEW (3 tests)
- `scripts/drive_sync.py` — UPDATED: added lock + configure_structlog
- `scripts/convert_and_chunk.py` — UPDATED: added lock + configure_structlog + per-file try/except
- `scripts/embed_index.py` — UPDATED: promoted to main() with lock
- `tests/test_convert_and_chunk.py` — UPDATED: added lock/structlog mocking to _patch_all + 5 new tests
- `README.md` — UPDATED: added Corpus Management section

## Change Log

| Date | Change | Author |
|------|--------|--------|
| 2026-05-06 | Story created | bmad-create-story |
| 2026-05-06 | Story implemented: lock, logging config, script updates, per-file error isolation, README | claude-sonnet-4.6 |

## Review Findings

**Reviewed:** 2026-05-08 (Group C adversarial review — Blind Hunter, Edge Case Hunter, Acceptance Auditor)

### Patches Applied

| # | Finding | Fix |
|---|---------|-----|
| P3 | `LOCK_FILE.open("w")` not wrapped — OSError (e.g. permissions) would propagate unhandled | Wrapped in `try/except OSError` with structured log + `sys.exit(1)` |
| P4 | fd leak if `flock(LOCK_UN)` raises — `fd.close()` in `finally` would be skipped | Changed to nested `try/finally`: outer `finally` wraps `flock(LOCK_UN)` in its own `try`, inner `finally` always calls `fd.close()` |

### Deferred

| # | Finding | Reason |
|---|---------|--------|
| D4 | `LOCK_FILE` path is hardcoded (`data/.ingest.lock`) — not configurable via `Settings` | Low impact; lock file location is an ops detail. Deferred to `deferred-work.md`. |
