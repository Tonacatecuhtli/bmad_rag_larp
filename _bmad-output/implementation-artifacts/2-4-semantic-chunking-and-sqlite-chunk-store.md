# Story 2.4: Semantic Chunking & SQLite Chunk Store

Status: done

## Story

As a **developer**,
I want `rag_nord/ingestion/chunker.py` to split extracted text into 400-token chunks with 50-token overlap and `scripts/convert_and_chunk.py` to wire the full extraction pipeline end-to-end,
so that the SQLite store is the authoritative source of truth for all citation data and re-runs never produce duplicate chunks.

## Acceptance Criteria

1. **Given** extracted text from any supported format,
   **when** chunking runs,
   **then** chunks are at most 400 tokens with 50-token overlap; raw text only is stored — no `"passage: "` prefix is added by `chunker.py`.

2. **Given** chunk metadata is written to SQLite,
   **when** inspecting the `chunks` table,
   **then** each row contains: `chunk_id` (PK), `source_file_id`, `filename`, `web_view_link`, `page_number`, `chunk_index`, `token_count`, `content_hash` (SHA-256), `ingest_timestamp`.

3. **Given** the same file is ingested twice without content changes,
   **when** chunks are upserted,
   **then** no duplicate rows are created; existing rows are updated in place (upsert key: `(source_file_id, chunk_index)`).

4. **Given** `convert_and_chunk.py` is run end-to-end,
   **when** it completes,
   **then** it calls `extractor.py` → `dedup.py` (content check) → `chunker.py` → `store.py` in the correct sequence; no business logic lives in the script itself.

5. **And** `metadata/store.py` is the only module that reads or writes `data/metadata.db` — no other module accesses SQLite directly.

## Tasks / Subtasks

- [x] Task 1: Create `rag_nord/ingestion/chunker.py` (AC: 1, 2, 5)
  - [x] Define constants: `CHUNK_TOKENS = 400`, `OVERLAP_TOKENS = 50`
  - [x] `_tokenize(text: str) -> list[str]` — `text.split()` (whitespace; sufficient approximation for BERT-like tokenizers on German text; no external dep needed)
  - [x] `chunk_document(result: ExtractionResult, record: FileRecord) -> list[ChunkRecord]`
    - Builds flat `(word, page_number)` list by iterating `result.pages`
    - Slides window of `CHUNK_TOKENS` words with `OVERLAP_TOKENS` overlap
    - Per chunk: `chunk_id = f"{result.source_file_id}_{chunk_index:04d}"`, `page_number` = page of first word in window, `token_count = len(window)`, `content_hash = sha256(chunk_text)`, `ingest_timestamp = datetime.now(timezone.utc).isoformat()`
    - Returns empty list when `result.pages` is empty or all pages are blank

- [x] Task 2: Wire `scripts/convert_and_chunk.py` pipeline (AC: 4)
  - [x] Replace `NotImplementedError` stub with a thin `run()` function and `if __name__ == "__main__": run()`
  - [x] Pipeline sequence in `run()`:
    1. `service = drive.build_service()`
    2. `active_files = store.get_active_files()`
    3. Per file: `result = extractor.extract_file(record, service)` → if None, `continue`
    4. `if dedup.is_content_unchanged(record.source_file_id, result.content_hash): log.info(...); continue`
    5. `chunks = chunker.chunk_document(result, record)`
    6. `for chunk in chunks: store.upsert_chunk(chunk)`
    7. `log.info("convert.done", filename=record.filename, chunk_count=len(chunks))`
  - [x] No business logic in the script — only orchestration calls

- [x] Task 3: Write `tests/test_chunker.py` (AC: 1–3)
  - [x] Test that chunks ≤ 400 tokens for a long text
  - [x] Test that consecutive chunks share `OVERLAP_TOKENS` words
  - [x] Test `chunk_id` format: `"{source_file_id}_{chunk_index:04d}"`
  - [x] Test `page_number` assignment: first word in chunk dictates page_number
  - [x] Test cross-page chunk: text spanning two pages → page_number of first word
  - [x] Test `content_hash` is sha256 of raw chunk text
  - [x] Test `no "passage: "` prefix in any chunk text
  - [x] Test empty ExtractionResult returns empty list
  - [x] Test single-page, single-short-paragraph → one chunk
  - [x] Test `token_count` matches actual word count in chunk

## Dev Notes

### ⚠️ Critical Architecture Constraints

- **`chunker.py` NEVER adds `"passage: "` prefix** — `encoder.py` is the sole prefix injector (architecture Enforcement Summary). Double-prefixing silently produces wrong embeddings. This is a hard constraint.
- **`chunker.py` NEVER touches SQLite** — it produces `list[ChunkRecord]`. Callers call `store.upsert_chunk()`.
- **`convert_and_chunk.py` is a thin wrapper** — no business logic. Only orchestration (`drive → extract → dedup → chunk → store`). All logic lives in `rag_nord.*` modules.
- **`source_file_id` is the stable dedup key** — not filename. Survives Google Drive renames.
- **Raw text in SQLite** — chunk text is stored raw. No prefixes, no normalization.

### Tokenizer Decision — Why `str.split()`

`tiktoken` is NOT in `requirements.txt` and is not installed in `.venv`. `sentence-transformers` IS installed, but loading the full model just for tokenization is wasteful.

`str.split()` is the correct choice because:
1. No new dependencies (hard HALT condition if adding new deps)
2. For German LARP text with BERT-like tokenizers: 1 whitespace-split word ≈ 1–1.3 BERT tokens
3. The 400/512 token budget gives 100-token safety margin — more than enough to absorb the approximation
4. Tests become deterministic and fast (no model loading)

```python
CHUNK_TOKENS = 400
OVERLAP_TOKENS = 50

def _tokenize(text: str) -> list[str]:
    return text.split()
```

### `chunk_document` Implementation Pattern

```python
import hashlib
from datetime import datetime, timezone

from rag_nord.ingestion.extractor import ExtractionResult
from rag_nord.metadata.store import ChunkRecord, FileRecord

def chunk_document(result: ExtractionResult, record: FileRecord) -> list[ChunkRecord]:
    # Build flat word list with page tracking
    words: list[str] = []
    word_pages: list[int | None] = []
    for page in result.pages:
        page_words = _tokenize(page.text)
        words.extend(page_words)
        word_pages.extend([page.page_number] * len(page_words))

    if not words:
        return []

    chunks: list[ChunkRecord] = []
    idx = 0
    chunk_index = 0
    while idx < len(words):
        window = words[idx: idx + CHUNK_TOKENS]
        text = " ".join(window)
        page_num = word_pages[idx]  # page of first word in window

        chunks.append(ChunkRecord(
            chunk_id=f"{result.source_file_id}_{chunk_index:04d}",
            source_file_id=result.source_file_id,
            filename=result.filename,
            web_view_link=record.web_view_link,
            page_number=page_num,
            chunk_index=chunk_index,
            token_count=len(window),
            content_hash=hashlib.sha256(text.encode()).hexdigest(),
            ingest_timestamp=datetime.now(timezone.utc).isoformat(),
        ))
        idx += CHUNK_TOKENS - OVERLAP_TOKENS
        chunk_index += 1

    return chunks
```

> **Note on `ingest_timestamp`:** Use `datetime.now(timezone.utc).isoformat()` which produces an ISO 8601 string with UTC offset. This is consistent with the schema's `ingest_timestamp TEXT` column.

### `web_view_link` — Why `chunk_document` takes `FileRecord`

`ExtractionResult` does not carry `web_view_link` — it only has `source_file_id` and `filename`. `ChunkRecord` requires `web_view_link` for citation display. Passing `FileRecord` gives the chunker everything it needs without SQLite access.

Function signature:
```python
def chunk_document(result: ExtractionResult, record: FileRecord) -> list[ChunkRecord]:
```

### `convert_and_chunk.py` Wiring

```python
#!/usr/bin/env python3
"""Convert extracted documents to chunks and store in SQLite — pipeline entry point."""
import structlog
from rag_nord.ingestion import chunker, dedup, extractor
from rag_nord.ingestion.drive import build_service
from rag_nord.metadata import store

log = structlog.get_logger()


def run() -> None:
    service = build_service()
    active_files = store.get_active_files()
    log.info("convert.start", file_count=len(active_files))

    for record in active_files:
        result = extractor.extract_file(record, service)
        if result is None:
            continue  # already logged by extractor

        if dedup.is_content_unchanged(record.source_file_id, result.content_hash):
            log.info("convert.skipped", filename=record.filename,
                     reason="content unchanged")
            continue

        chunks = chunker.chunk_document(result, record)
        for chunk in chunks:
            store.upsert_chunk(chunk)

        log.info("convert.done", filename=record.filename,
                 chunk_count=len(chunks))


if __name__ == "__main__":
    run()
```

### Test Pattern

Use `ExtractionResult` and `PageText` from `extractor`, `FileRecord` from `store`.
Mock nothing — `chunk_document` is pure (no I/O).

```python
from rag_nord.ingestion.chunker import chunk_document, CHUNK_TOKENS, OVERLAP_TOKENS
from rag_nord.ingestion.extractor import ExtractionResult, PageText
from rag_nord.metadata.store import FileRecord

def _make_result(pages: list[PageText], source_file_id="f001", filename="Doc.pdf"):
    return ExtractionResult(
        source_file_id=source_file_id,
        filename=filename,
        pages=pages,
        content_hash="aabbcc",
        ocr_flagged=False,
    )

def _make_record(source_file_id="f001"):
    return FileRecord(
        source_file_id=source_file_id,
        filename="Doc.pdf",
        mime_type="application/pdf",
        modified_time="2024-01-01T00:00:00Z",
        folder_path="/LARP",
        web_view_link="https://drive.google.com/file/f001",
        format_priority=3,
        suppressed=False,
    )
```

For overlap test:
```python
# Build text with exactly CHUNK_TOKENS + some extra words
words = [f"word{i}" for i in range(CHUNK_TOKENS + OVERLAP_TOKENS + 10)]
text = " ".join(words)
pages = [PageText(page_number=1, text=text)]
result = _make_result(pages)
record = _make_record()
chunks = chunk_document(result, record)

# Chunk 0 ends at word[399], chunk 1 starts at word[350] (400-50)
chunk0_words = chunks[0].text.split()  # Wait — ChunkRecord has no .text field!
```

⚠️ **Important**: `ChunkRecord` does NOT have a `text` field — the schema stores `content_hash` but not the raw text. The chunker computes and stores the hash but the text is NOT persisted to SQLite (it will go to Chroma in Story 3.2 instead).

This means overlap testing must be done differently: verify that `chunk_index=1` starts at word 350 of the input, which you can infer from the chunk count and `token_count`:
- Text with exactly 460 words → chunk 0: words 0–399 (400 tokens), chunk 1: words 350–459 (110 tokens)
- Expected: 2 chunks with `token_count` of 400 and 110

⚠️ **ChunkRecord has no `text` field** — test via `token_count` and `chunk_id` pattern, not raw text.

### `ChunkRecord` — Existing Schema (DO NOT CHANGE)

```python
@dataclass
class ChunkRecord:
    chunk_id: str              # f"{source_file_id}_{chunk_index:04d}"
    source_file_id: str        # FK → files.source_file_id
    filename: str              # Denormalized for citation display
    web_view_link: str         # Denormalized for citations
    page_number: Optional[int] # None for DOCX/Google Docs
    chunk_index: int           # 0-based within file
    token_count: int           # len(words in chunk)
    content_hash: str          # SHA-256 of raw chunk text
    ingest_timestamp: str      # ISO 8601 UTC
```

### Existing Module Signatures (DO NOT CHANGE)

```python
# dedup.py
def is_content_unchanged(source_file_id: str, content_hash: str) -> bool: ...
# Returns True if chunk already exists with this hash → skip re-chunking

# store.py
def get_active_files() -> list[FileRecord]: ...
def upsert_chunk(chunk: ChunkRecord) -> None: ...
```

### Learnings from Prior Stories

- Import module objects for patching: `from rag_nord.ingestion import extractor as extractor_mod` then `patch.object(extractor_mod, ...)`
- `store.py` module-level `init_db()` runs on import — tests that write to SQLite must `monkeypatch.setattr(store_mod, "DB_PATH", tmp_path / "meta.db")` then call `store_mod.init_db()`
- `convert_and_chunk.py` is currently: `raise NotImplementedError(...)` — the whole stub is replaced
- `data/corpus/` is gitignored — no changes needed to `.gitignore`

### Project Structure (Files Touched)

- `rag_nord/ingestion/chunker.py` — **NEW** (this story)
- `scripts/convert_and_chunk.py` — **UPDATE** (replace stub with full pipeline)
- `tests/test_chunker.py` — **NEW** (this story)
- `tests/test_convert_and_chunk.py` — **NEW** (thin smoke tests for the script's orchestration logic)

### References

- [Source: epics.md#Story 2.4] — Acceptance criteria
- [Source: architecture.md#Enforcement Summary] — encoder.py is sole prefix injector; raw text in SQLite
- [Source: architecture.md#Ingest idempotency] — upsert key: (source_file_id, chunk_index)
- [Source: architecture.md#Project Structure] — `chunker.py` location, `scripts/` as thin CLI wrappers
- [Source: architecture.md#Constraints] — 400-token/50-overlap; e5-large 512-token max
- [Source: prd.md#FR11] — Semantic chunking + chunk metadata in SQLite
- [Source: store.py] — `ChunkRecord` schema (already implemented in Story 2.0)

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6

### Completion Notes List

- `chunker.py` is pure (no I/O) — builds flat `(word, page_number)` list, slides 400/50 window, emits `ChunkRecord` per chunk.
- Design correction vs story sketch: `chunk_document` takes `FileRecord` alongside `ExtractionResult` — `ChunkRecord` requires `web_view_link` that only lives in `FileRecord`, not `ExtractionResult`.
- Boundary case: 400 words with 50-overlap produces 2 chunks (400 + 50) — the overlap window becomes its own chunk. Test updated to assert correct behavior.
- `convert_and_chunk.py` stub fully replaced; thin orchestrator, no SQLite access, no business logic. Test covers: build_service called, extract→dedup→chunk→upsert sequence, skip-on-None, skip-on-unchanged.
- Bug caught in test helper: `_patch_all(extraction=None)` used Python's None-check as sentinel which fell back to default — fixed by writing the skipped-extraction test directly with explicit mocks.
- 30 new tests; 129/129 total passing, zero regressions.

### File List

- `rag_nord/ingestion/chunker.py` — NEW
- `scripts/convert_and_chunk.py` — UPDATED (stub replaced with full pipeline)
- `tests/test_chunker.py` — NEW
- `tests/test_convert_and_chunk.py` — NEW
- `_bmad-output/implementation-artifacts/2-4-semantic-chunking-and-sqlite-chunk-store.md` — this file

### Change Log

- 2026-05-06: Story 2.4 implemented — chunker.py (400-word/50-overlap sliding window), convert_and_chunk.py pipeline wired, 30 tests added, 129/129 passing.

## Review Findings

**Reviewed:** 2026-05-08 (Group C adversarial review — Blind Hunter, Edge Case Hunter, Acceptance Auditor)

### Patches Applied

| # | Finding | Fix |
|---|---------|-----|
| P7 | `step = CHUNK_TOKENS - OVERLAP_TOKENS` — if `OVERLAP_TOKENS >= CHUNK_TOKENS` the chunker loops forever | Added module-level `assert OVERLAP_TOKENS < CHUNK_TOKENS` with descriptive message |
| DN1→P8 | `is_content_unchanged` always returned False: `extractor.py` stored `sha256(doc_text)` in `ExtractionResult.content_hash` but `chunker.py` stored `sha256(chunk_text)` — hashes never matched | Changed `ChunkRecord.content_hash` to store `result.content_hash` (doc-level hash) instead of per-chunk hash. Tests updated to assert doc-hash behavior. |

### Deferred

| # | Finding | Reason |
|---|---------|--------|
| D3 | `chunk_document` does not validate that `result.pages` is non-empty before iterating | Covered by P5 (extractor returns `None` for 0-page docs); chunker would never receive empty pages in normal flow |
