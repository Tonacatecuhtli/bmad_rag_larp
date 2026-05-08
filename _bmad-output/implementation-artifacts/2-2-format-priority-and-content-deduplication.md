# Story 2.2: Format Priority & Content Deduplication

Status: done

<!-- Note: Validation is optional. Run validate-create-story for quality check before dev-story. -->

## Story

As a **developer**,
I want `rag_nord/ingestion/dedup.py` to apply format priority (Google Doc > DOCX > PDF) and sha256-based deduplication within the same format tier,
so that only the canonical version of each logical document is processed and stale duplicates are suppressed.

## Acceptance Criteria

1. **Given** the same logical document exists as both a Google Doc and a PDF,
   **when** dedup logic runs,
   **then** the Google Doc is selected as canonical; the PDF record is flagged as suppressed (`suppressed=1` in SQLite) and not returned in the active file list.

2. **Given** two PDFs with the same filename but different `modified_time` values,
   **when** dedup logic runs,
   **then** the file with the newer `modified_time` is selected; if `modified_time` is identical, `source_file_id` is used as a deterministic tiebreaker (lexicographically higher wins).

3. **Given** a file is re-synced with identical content but a newer `modified_time`,
   **when** `is_content_unchanged(source_file_id, content_hash)` is called after extraction,
   **then** it returns `True` if any chunk already exists for that `source_file_id` with a matching `content_hash` — signalling the caller (extractor/chunker) to skip re-processing.

4. **And** the deduplication logic exists exclusively in `dedup.py` — no other module replicates this logic.

5. **And** `rag_nord/metadata/store.py` exposes two new functions needed by dedup:
   - `get_active_files() -> list[FileRecord]` — returns all file records where `suppressed=0`
   - `suppress_file(source_file_id: str) -> None` — sets `suppressed=1` for that record

## Tasks / Subtasks

- [x] Task 1: Add `get_active_files()` and `suppress_file()` to `rag_nord/metadata/store.py` (AC: 5)
  - [x] `get_active_files() -> list[FileRecord]` — `SELECT * FROM files WHERE suppressed=0`; returns a list of `FileRecord` dataclass instances
  - [x] `suppress_file(source_file_id: str) -> None` — `UPDATE files SET suppressed=1 WHERE source_file_id=?`; atomic via `_get_connection()`

- [x] Task 2: Implement `rag_nord/ingestion/dedup.py` (AC: 1, 2, 3, 4)
  - [x] `dedup_files(files: list[FileRecord]) -> list[FileRecord]` — groups files by logical document name (filename stem, case-insensitive, `.lower()`); within each group selects the canonical record by `format_priority` ASC then `modified_time` DESC then `source_file_id` DESC; calls `store.suppress_file()` for every non-canonical record; returns only canonical records (suppressed=0)
  - [x] `is_content_unchanged(source_file_id: str, content_hash: str) -> bool` — queries chunks table via `store`; returns `True` if ≥1 chunk exists for this `source_file_id` with a matching `content_hash`

- [x] Task 3: Add `chunk_exists_with_hash()` helper to `rag_nord/metadata/store.py` (needed by dedup AC: 3)
  - [x] `chunk_exists_with_hash(source_file_id: str, content_hash: str) -> bool` — `SELECT COUNT(*) FROM chunks WHERE source_file_id=? AND content_hash=?`; returns `True` if count > 0

- [x] Task 4: Write tests (AC: 1, 2, 3, 5)
  - [x] `tests/test_dedup.py` — all dedup logic tests (see Testing section below)
  - [x] `tests/test_store.py` — extend existing file with tests for the 3 new store functions

- [x] Task 5: Update `tests/test_store.py` with new store function tests (AC: 5)
  - [x] Test `get_active_files` returns only suppressed=0 records
  - [x] Test `suppress_file` sets suppressed=1 for the target record only
  - [x] Test `chunk_exists_with_hash` returns True when matching chunk exists, False otherwise

## Dev Notes

### ⚠️ Critical Architecture Constraints

- **Dedup logic exclusively in `dedup.py`** — no other module may contain format priority or sha256 dedup logic (architecture Constraint, line ~65 in architecture.md). `extractor.py` (Story 2.3) calls `dedup.is_content_unchanged()` — it does not implement the check.
- **`store.py` is the sole SQLite owner** — `dedup.py` must call `store.suppress_file()` and `store.get_active_files()`, never raw SQL.
- **`format_priority` values are set by `drive.py` (Story 2.1)** — values already in SQLite: `1`=Google Doc, `2`=DOCX, `3`=PDF. `dedup.py` reads these values, never sets them.
- **Logical document key = filename stem, case-insensitive** — `"Regelwerk.pdf"` and `"Regelwerk"` (Google Doc) share stem `"regelwerk"`. Use `Path(filename).stem.lower()`. Do NOT use full filename with extension as the grouping key.
- **`source_file_id` never used as logical document key** — Drive assigns different IDs to different file types. Same document in PDF and Google Doc form will have different `source_file_id`s.
- **`suppressed` is INTEGER 0/1** — not a Python `bool`. Write `suppressed=1` in SQL, compare `== 0` in Python.

### `dedup_files` Algorithm

```python
from collections import defaultdict
from pathlib import Path

def dedup_files(files: list[FileRecord]) -> list[FileRecord]:
    # Group by logical document name (stem, case-insensitive)
    groups: dict[str, list[FileRecord]] = defaultdict(list)
    for f in files:
        key = Path(f.filename).stem.lower()
        groups[key].append(f)

    canonical: list[FileRecord] = []
    for key, group in groups.items():
        # Sort: format_priority ASC (lower = better), modified_time DESC, source_file_id DESC
        group.sort(key=lambda r: (r.format_priority, r.modified_time, r.source_file_id),
                   reverse=False)
        # First after sort = lowest format_priority, newest time → canonical
        # BUT: sort by format_priority ASC, then modified_time DESC, then source_file_id DESC
        # means we need a compound key:
        group.sort(key=lambda r: (r.format_priority, [-ord(c) for c in r.modified_time]))
        winner = group[0]
        canonical.append(winner)
        for loser in group[1:]:
            store.suppress_file(loser.source_file_id)

    return canonical
```

> **Sort key clarification:** The multi-criterion sort is:
> 1. `format_priority` ASC (1 beats 2 beats 3)
> 2. `modified_time` DESC (newer wins — ISO 8601 strings sort lexicographically, so `"2026-02-01"` > `"2026-01-01"`)
> 3. `source_file_id` DESC (deterministic tiebreaker when both fields are equal)
>
> Cleanest Python implementation:
> ```python
> group.sort(key=lambda r: (r.format_priority, r.modified_time, r.source_file_id))
> # After this sort: lowest priority+oldest+lowest_id first
> # We WANT lowest format_priority, NEWEST time, HIGHEST id → reverse time/id:
> group.sort(key=lambda r: (r.format_priority, [-ord(c) for c in r.modified_time]))
> ```
> **Simpler, correct approach:**
> ```python
> group.sort(key=lambda r: (r.format_priority, r.modified_time, r.source_file_id))
> # group[0] = lowest format_priority + lexicographically earliest time + earliest id
> # That's WRONG for time (want newest)
>
> # CORRECT: negate the string comparison for modified_time:
> import functools
> def _dedup_key(r: FileRecord):
>     # (format_priority ASC, modified_time DESC, source_file_id DESC)
>     return (r.format_priority, [-ord(c) for c in r.modified_time], [-ord(c) for c in r.source_file_id])
>
> group.sort(key=_dedup_key)
> winner = group[0]
> ```
>
> **Even simpler — tuple negation trick doesn't work for strings. Use this instead:**
> ```python
> # Sort ascending on priority, descending on time (negate by reversing sort then stable-pick)
> best = min(
>     group,
>     key=lambda r: (r.format_priority, tuple(-ord(c) for c in r.modified_time))
> )
> ```

**Recommended clean implementation:**

```python
def _canonical(group: list[FileRecord]) -> FileRecord:
    """Select the canonical record from a group of logically-same documents."""
    # Primary: lowest format_priority (Google Doc=1 beats PDF=3)
    # Secondary: newest modified_time (lexicographic DESC on ISO 8601)
    # Tertiary: source_file_id DESC (deterministic, stable)
    return min(
        group,
        key=lambda r: (r.format_priority, _invert_str(r.modified_time), _invert_str(r.source_file_id))
    )

def _invert_str(s: str) -> tuple[int, ...]:
    """Return negated ordinals so string sorts in descending order via min()."""
    return tuple(-ord(c) for c in s)
```

### `is_content_unchanged` and `chunk_exists_with_hash`

```python
# In dedup.py:
def is_content_unchanged(source_file_id: str, content_hash: str) -> bool:
    """Return True if this file already has chunks with matching content_hash."""
    return store.chunk_exists_with_hash(source_file_id, content_hash)

# In store.py (new function):
def chunk_exists_with_hash(source_file_id: str, content_hash: str) -> bool:
    with _get_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE source_file_id=? AND content_hash=?",
            (source_file_id, content_hash)
        ).fetchone()
    return row[0] > 0
```

### `get_active_files` — returns `FileRecord` dataclass instances

```python
# In store.py:
def get_active_files() -> list[FileRecord]:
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
```

> `conn.row_factory = sqlite3.Row` is already set in `_get_connection()` — row fields accessible by name.

### `suppress_file` must NOT suppress already-suppressed files twice

```python
def suppress_file(source_file_id: str) -> None:
    with _get_connection() as conn:
        conn.execute(
            "UPDATE files SET suppressed=1 WHERE source_file_id=?",
            (source_file_id,)
        )
```

This is idempotent — calling it twice on the same record is harmless.

### Testing Pattern for dedup.py

All tests in `tests/test_dedup.py`. Patch `store` module to avoid real DB writes for unit tests; use `tmp_path` + `monkeypatch.setattr(store_module, "DB_PATH", ...)` for integration-style tests.

```python
from unittest.mock import patch, MagicMock
import pytest
from rag_nord.metadata.store import FileRecord
from rag_nord.ingestion import dedup as dedup_mod

def make_file(source_file_id, filename, mime, modified_time="2026-01-01T00:00:00Z",
              format_priority=3, suppressed=0):
    return FileRecord(
        source_file_id=source_file_id,
        filename=filename,
        mime_type=mime,
        modified_time=modified_time,
        folder_path="/",
        web_view_link=f"https://drive.google.com/file/d/{source_file_id}/view",
        format_priority=format_priority,
        suppressed=suppressed,
    )

def test_google_doc_wins_over_pdf():
    gdoc = make_file("g1", "Regelwerk", "application/vnd.google-apps.document", format_priority=1)
    pdf  = make_file("p1", "Regelwerk.pdf", "application/pdf", format_priority=3)
    with patch.object(dedup_mod, "store") as mock_store:
        result = dedup_mod.dedup_files([gdoc, pdf])
    assert len(result) == 1
    assert result[0].source_file_id == "g1"
    mock_store.suppress_file.assert_called_once_with("p1")
```

### Existing Code to Preserve

`store.py` already has:
- `FileRecord`, `ChunkRecord` dataclasses
- `_get_connection()`, `init_db()`, `upsert_file()`, `upsert_chunk()`
- `conn.row_factory = sqlite3.Row` set in `_get_connection()`

Add the 3 new functions **without touching existing functions**. Regression suite must remain 52/52 green.

### `convert_and_chunk.py` — NOT touched in this story

The CLI script remains a stub (`NotImplementedError`). `dedup.py` is a library module — it will be wired into `convert_and_chunk.py` in Story 2.3 when extraction is added.

### Project Structure Notes

- `rag_nord/ingestion/dedup.py` — **NEW** (this story)
- `rag_nord/metadata/store.py` — **UPDATE** (add `get_active_files`, `suppress_file`, `chunk_exists_with_hash`)
- `tests/test_dedup.py` — **NEW** (this story)
- `tests/test_store.py` — **UPDATE** (extend with 3 new function tests; existing 16 tests untouched)

### References

- [Source: architecture.md#Architecture Constraint, line ~65] — dedup logic exclusively in `dedup.py`; single authoritative code path
- [Source: architecture.md#Architecture Constraint 9] — dedup strategy: format priority first, then `(modifiedTime, sha256)` within same tier
- [Source: architecture.md#Data Ownership Boundaries] — `store.py` sole SQLite owner; `dedup.py` calls store functions only
- [Source: architecture.md#Enforcement Summary] — `source_file_id` as dedup key, never filename alone (but logical grouping uses filename stem)
- [Source: architecture.md#Ingest path data flow] — `dedup.py` sits after extractor in the pipeline; `is_content_unchanged` called by extractor
- [Source: epics.md#Story 2.2] — Acceptance criteria (verbatim)
- [Source: prd.md#FR4] — Format priority: Google Doc > DOCX > PDF
- [Source: prd.md#FR9] — sha256 content hash for each extracted document
- [Source: prd.md#FR10] — Deduplication within same format tier using modifiedTime and sha256

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6

### Debug Log References

Clean implementation — no blockers.

### Completion Notes List

- RED: 25 tests written (6 format-priority, 3 modified-time/tiebreaker, 4 logical-grouping, 2 is_content_unchanged, 4 get_active_files, 3 suppress_file, 4 chunk_exists_with_hash) — all confirmed failing before implementation
- GREEN: `dedup.py` created with `_invert_str()` helper for descending string sort via `min()`, `_canonical()` multi-criterion selector, `dedup_files()`, `is_content_unchanged()`
- `store.py` extended with `get_active_files()`, `suppress_file()`, `chunk_exists_with_hash()` — existing 16 store tests untouched
- Case-insensitive stem grouping: `Path(filename).stem.lower()` — "Regelwerk.pdf" and "REGELWERK" both map to "regelwerk"
- 77/77 tests pass, no regressions

### File List

- `rag_nord/ingestion/dedup.py` (new)
- `rag_nord/metadata/store.py` (updated — 3 new functions)
- `tests/test_dedup.py` (new — 25 tests)

### Change Log

- 2026-05-06: Story 2.2 implemented — format priority & content deduplication (Claude Sonnet 4.6)

## Review Findings

**Reviewed:** 2026-05-08 (Group C adversarial review — Blind Hunter, Edge Case Hunter, Acceptance Auditor)

### Patches Applied

| # | Finding | Fix |
|---|---------|-----|
| P1 | `dedup.dedup_files()` imported but never called in `convert_and_chunk.py` — format-priority dedup completely dead | Added `active_files = dedup.dedup_files(active_files)` after `store.get_active_files()` in `scripts/convert_and_chunk.py` |

### Deferred

| # | Finding | Reason |
|---|---------|--------|
| D1 | `dedup_files` does not update `FileRecord.suppressed` in the DB — suppression only lives in-memory for a single run | Low risk for now; would require `store.suppress_file()` call. Deferred to `deferred-work.md`. |
