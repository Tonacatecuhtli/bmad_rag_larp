# Story 4.1: Retriever — Semantic Search & Fallback

Status: done

## Story

As a **developer**,
I want `rag_nord/query/retriever.py` to encode a query at request time and retrieve the top-K most relevant chunks from Chroma, with automatic fallback to full-text substring search for invented vocabulary terms,
So that queries always return results (or explicit null) even when semantic retrieval fails for proper nouns with no prior embedding anchor.

## Acceptance Criteria

**AC1 — Semantic retrieval (FR16):**
Given a German query string,
When `retriever.retrieve(query)` is called,
Then `encoder.encode(query, mode="query")` produces the query vector and Chroma returns the top-`settings.RETRIEVAL_TOP_K` chunks ranked by cosine similarity.

**AC2 — Substring fallback (FR17):**
Given a query containing an invented proper noun that returns zero semantic results,
When retrieval runs,
Then fallback substring search is executed against `metadata/store.py` (full-text scan of chunk content); results are returned with a flag indicating fallback was used.

**AC3 — Explicit no-match (FR20):**
Given neither semantic nor fallback retrieval finds any matching content,
When retrieval returns,
Then an empty result set is returned with a clear no-match signal — never a hallucinated result.

**AC4 — Query length validation (FR22):**
Given a query exceeding `settings.QUERY_MAX_LEN`,
When it reaches the retriever,
Then it is rejected with a `ValueError` before any embedding is computed.

## Tasks / Subtasks

- [x] Task 1: Add `QUERY_MAX_LEN` to `config/settings.py` (AC4)
  - [x] Add `QUERY_MAX_LEN: int = 2000` after `RETRIEVAL_TOP_K`

- [x] Task 2: Add `search_chunks_by_text()` to `rag_nord/metadata/store.py` (AC2)
  - [x] New function: `search_chunks_by_text(search_text: str, limit: int = 10) -> list[ChunkRecord]`
  - [x] SQL: `SELECT * FROM chunks WHERE lower(chunk_text) LIKE lower(?) LIMIT ?` with `f"%{search_text}%"`
  - [x] Return list of `ChunkRecord` constructed from rows (same pattern as `get_all_chunks()`)

- [x] Task 3: Create `rag_nord/query/retriever.py` (AC1–AC4)
  - [x] Define `RetrieveResult` dataclass with `chunks: list[dict]`, `fallback_used: bool = False`, `no_match: bool = False`
  - [x] Implement `retrieve(query_text: str) -> RetrieveResult`
  - [x] Validate `len(query_text) > settings.QUERY_MAX_LEN` → raise `ValueError` with human-readable message
  - [x] Encode: `encoder.encode(query_text, mode="query")` — never `mode="passage"`
  - [x] Semantic: `chroma.query(vector, n_results=settings.RETRIEVAL_TOP_K)`
  - [x] If semantic hits: return `RetrieveResult(chunks=semantic_results)`
  - [x] If semantic empty: call `store.search_chunks_by_text(query_text, limit=settings.RETRIEVAL_TOP_K)`
  - [x] If fallback hits: convert `ChunkRecord` list to dict list (matching Chroma result shape), return `RetrieveResult(chunks=..., fallback_used=True)`
  - [x] If both empty: return `RetrieveResult(no_match=True)`
  - [x] Log `retriever.query` (query_len), `retriever.semantic_hit` (count), `retriever.fallback_triggered`, `retriever.fallback_hit` (count), `retriever.no_match` — all via structlog named fields, never `print()`

- [x] Task 4: Create `tests/test_retriever.py` (AC1–AC4)
  - [x] Mock `encoder.encode`, `chroma.query`, `store.search_chunks_by_text` in all tests
  - [x] Test semantic hit: encode called with `mode="query"`, chroma returns results → no fallback, `fallback_used=False`
  - [x] Test fallback trigger: chroma returns `[]` → `search_chunks_by_text` called → results with `fallback_used=True`
  - [x] Test no-match: both return empty → `RetrieveResult(no_match=True, chunks=[])`
  - [x] Test query too long: `len(query_text) > QUERY_MAX_LEN` → `ValueError` before encode is called
  - [x] Test query at exactly `QUERY_MAX_LEN`: passes without error
  - [x] Test `mode="passage"` is NEVER passed to `encoder.encode` (mock assertion)
  - [x] Test fallback dict shape matches Chroma result shape: chunk_id, distance, document, source_file_id, filename, page_number, chunk_index, web_view_link
  - [x] Test structlog events emitted (use `structlog.testing.capture_logs`)

## Dev Notes

### New Files

```
rag_nord/query/retriever.py    ← NEW (this story)
tests/test_retriever.py        ← NEW (this story)
```

### Updated Files

```
config/settings.py             ← add QUERY_MAX_LEN
rag_nord/metadata/store.py     ← add search_chunks_by_text()
```

### `retriever.py` Full Implementation

```python
# rag_nord/query/retriever.py
from __future__ import annotations

from dataclasses import dataclass, field

import structlog

from config.settings import settings
from rag_nord.embeddings import encoder
from rag_nord.index import chroma
from rag_nord.metadata import store

log = structlog.get_logger()


@dataclass
class RetrieveResult:
    chunks: list[dict] = field(default_factory=list)
    fallback_used: bool = False
    no_match: bool = False


def retrieve(query: str) -> RetrieveResult:
    """Retrieve top-K chunks for a query string.

    Semantic search via Chroma (primary). Substring search via SQLite
    (fallback when semantic returns nothing). Explicit no-match when both fail.

    Raises:
        ValueError: If query exceeds settings.QUERY_MAX_LEN (FR22).
    """
    if len(query) > settings.QUERY_MAX_LEN:
        raise ValueError(
            f"Query length {len(query)} exceeds limit {settings.QUERY_MAX_LEN}. "
            "Shorten your query and try again."
        )

    log.info("retriever.query", query_len=len(query))

    vector = encoder.encode(query, mode="query")
    semantic_results = chroma.query(vector, n_results=settings.RETRIEVAL_TOP_K)

    if semantic_results:
        log.info("retriever.semantic_hit", count=len(semantic_results))
        return RetrieveResult(chunks=semantic_results)

    log.info("retriever.fallback_triggered")
    fallback_records = store.search_chunks_by_text(query, limit=settings.RETRIEVAL_TOP_K)

    if fallback_records:
        log.info("retriever.fallback_hit", count=len(fallback_records))
        chunks = [
            {
                "chunk_id": c.chunk_id,
                "distance": None,
                "document": c.chunk_text,
                "source_file_id": c.source_file_id,
                "filename": c.filename,
                "page_number": c.page_number,
                "chunk_index": c.chunk_index,
                "web_view_link": c.web_view_link or "",
            }
            for c in fallback_records
        ]
        return RetrieveResult(chunks=chunks, fallback_used=True)

    log.info("retriever.no_match")
    return RetrieveResult(no_match=True)
```

### `store.py` Addition

```python
def search_chunks_by_text(query: str, limit: int = 10) -> list[ChunkRecord]:
    """Case-insensitive substring search across all chunk_text values.

    Fallback retrieval path for FR17 — used when semantic search returns
    no results (invented proper nouns with no embedding anchor).
    Returns up to ``limit`` results; order is undefined (SQLite scan order).
    """
    with _get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM chunks WHERE lower(chunk_text) LIKE lower(?) LIMIT ?",
            (f"%{query}%", limit),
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
```

### `settings.py` Addition

Add after `RETRIEVAL_TOP_K`:
```python
QUERY_MAX_LEN: int = 2000
```

### Chroma Result Shape (Established in Story 3.2)

`chroma.query()` returns `list[dict]` where each dict contains:
```python
{
    "chunk_id": str,
    "distance": float,     # cosine distance (lower = more similar)
    "document": str,       # raw chunk text
    "source_file_id": str,
    "filename": str,
    "page_number": int | None,
    "chunk_index": int,
    "web_view_link": str,
}
```
Fallback results MUST use the same shape (`distance=None` for fallback since no distance is computed).

### Architecture Invariants (MUST NOT VIOLATE)

- `encoder.encode(query, mode="query")` — ALWAYS `mode="query"` in retriever. `mode="passage"` is only for corpus ingestion in `embed_index.py`
- `retriever.py` never imports `chromadb` directly — calls `chroma.query()` only
- `retriever.py` never imports `sqlite3` directly — calls `store.search_chunks_by_text()` only
- Config access: `from config.settings import settings` — never `os.environ`
- No `print()` — structlog only

### Key Imports Established by Previous Stories

```python
from config.settings import settings          # settings.RETRIEVAL_TOP_K, settings.QUERY_MAX_LEN
from rag_nord.embeddings import encoder        # encoder.encode(text, mode="query")
from rag_nord.index import chroma              # chroma.query(vector, n_results)
from rag_nord.metadata import store            # store.search_chunks_by_text(query, limit)
```

### Testing Pattern (from Stories 3.1, 3.2)

Use `@patch` / `MagicMock` to mock all external dependencies. Never call real encoder or Chroma in unit tests.

```python
# Patch targets (module where they are *used*, not defined)
@patch("rag_nord.query.retriever.encoder.encode")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.store.search_chunks_by_text")
def test_semantic_hit(mock_search, mock_chroma_query, mock_encode):
    mock_encode.return_value = [0.1, 0.2]
    mock_chroma_query.return_value = [{"chunk_id": "x", "distance": 0.1, ...}]
    result = retriever.retrieve("Was ist der Codex?")
    assert not result.fallback_used
    assert not result.no_match
    mock_encode.assert_called_once_with("Was ist der Codex?", mode="query")
    mock_search.assert_not_called()
```

For structlog assertion:
```python
import structlog.testing
with structlog.testing.capture_logs() as cap:
    retriever.retrieve("test query")
assert any(e["event"] == "retriever.semantic_hit" for e in cap)
```

### Deferred Work from Story 3.2 — NOW RELEVANT

The code review of 3.2 explicitly deferred: "`_collection` lazy singleton has no threading lock — revisit in Story 4 (query API)". This story (4.1) is the retriever only; the threading concern applies to `chroma.py` and is relevant when the FastAPI app (Story 4.3) is introduced. It remains deferred here but call it out explicitly in your completion notes so Story 4.3's dev agent knows to address it.

### Project Structure Notes

- `rag_nord/query/__init__.py` already exists (empty) — no change needed
- `rag_nord/query/retriever.py` is a new file in the existing `query/` package
- Test file `tests/test_retriever.py` follows the same `tests/test_<module>.py` convention as all existing test files

### References

- Story 4.1 ACs — [Source: `_bmad-output/planning-artifacts/epics.md` line 471]
- Architecture §Query path data flow — [Source: `_bmad-output/planning-artifacts/architecture.md` line 530]
- Architecture §Encoder prefix boundary — [Source: `_bmad-output/planning-artifacts/architecture.md` line 219]
- Architecture §Fallback retrieval — [Source: `_bmad-output/planning-artifacts/architecture.md` line 67]
- Architecture §Naming patterns — [Source: `_bmad-output/planning-artifacts/architecture.md` line 280]
- `chroma.query()` return shape — [Source: `rag_nord/index/chroma.py`]
- `ChunkRecord` dataclass — [Source: `rag_nord/metadata/store.py`]
- `settings.RETRIEVAL_TOP_K` — [Source: `config/settings.py` line 35]
- Story 3.2 mock patterns — [Source: `_bmad-output/implementation-artifacts/3-2-chroma-vector-index-and-embedding-script.md`]
- Deferred: `_collection` threading lock → Story 4.3 — [Source: `_bmad-output/implementation-artifacts/deferred-work.md`]

### Review Findings

- [x] [Review][Patch] Full query string passed to fallback defeats FR17 intent — split `query_text` by whitespace, run `search_chunks_by_text` once per word (skip words ≤ 2 chars), return deduped union ordered by first occurrence. [`rag_nord/query/retriever.py`, `rag_nord/metadata/store.py`]

- [x] [Review][Patch] LIKE metacharacter injection in `search_chunks_by_text` — `%` and `_` in `search_text` are not escaped before building `f"%{search_text}%"`. A query containing `%` matches every row; `_` matches any character. Fix: escape LIKE metacharacters before interpolation (e.g. `search_text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")` and append `ESCAPE '\\'` to the SQL). [`rag_nord/metadata/store.py`]

- [x] [Review][Patch] Empty query string bypasses length guard — `len("") = 0` is not `> 2000`, so an empty string passes validation, gets encoded, and in the fallback path `LIKE '%%'` matches every chunk. Fix: add `if not query_text.strip(): raise ValueError("Query must not be empty.")` before the length check. [`rag_nord/query/retriever.py`]

- [x] [Review][Patch] `QUERY_MAX_LEN` missing `Field(gt=0)` Pydantic constraint — `RETRIEVAL_TOP_K` uses `Field(default=10, gt=0)` but `QUERY_MAX_LEN: int = 2000` is a bare annotation. A misconfigured `QUERY_MAX_LEN=0` makes every non-empty query raise `ValueError` at runtime with no startup-time signal. Fix: `QUERY_MAX_LEN: int = Field(default=2000, gt=0)`. [`config/settings.py`]

- [x] [Review][Patch] `fallback_used` not surfaced in no-match path when fallback was triggered — fallback fires (`retriever.fallback_triggered` logged) but `RetrieveResult(no_match=True)` returns `fallback_used=False`. AC2 requires the fallback flag to be surfaced. Fix: return `RetrieveResult(no_match=True, fallback_used=True)` after the fallback search finds nothing. [`rag_nord/query/retriever.py`]

- [x] [Review][Patch] `web_view_link` type inconsistency between retrieval paths — semantic path returns `None` (raw from Chroma metadata) while fallback path normalises to `""`. Fix: normalise in the semantic return path: wrap each semantic result with `r["web_view_link"] = r.get("web_view_link") or ""`. [`rag_nord/query/retriever.py`]

- [x] [Review][Patch] `page_number` sentinel mismatch between paths — `embed_index.py` stores `page_number` in Chroma as `-1` when `None` (Google Docs). Fallback path passes `c.page_number` directly, which can be `None`. Fix: `"page_number": c.page_number if c.page_number is not None else -1` in the fallback dict. [`rag_nord/query/retriever.py`]

- [x] [Review][Patch] Unhandled `ChromaDB InvalidArgumentError` when collection has fewer vectors than `RETRIEVAL_TOP_K` — ChromaDB raises `InvalidArgumentError` when `n_results > collection.count()`. This propagates uncaught through `retrieve()`, bypassing the fallback path entirely. Fix: wrap `chroma.query(...)` in a try/except for this error and treat it as an empty result to trigger fallback. [`rag_nord/query/retriever.py`]

- [x] [Review][Defer] `QUERY_MAX_LEN=2000` chars may exceed e5-large's 512-token limit for long German compound sentences — sentence-transformers silently truncates. Pre-existing acknowledged issue from story 3.1 deferred work ("Silent token truncation for inputs >512 tokens"). Deferred — typical LARP queries are well under 512 tokens; add token-count guard in future hardening pass.

### Agent Model Used

Claude Sonnet 4.6 (claude-sonnet-4.6) — bmad-dev-story

### Debug Log References

- `test_prefix_strings_only_in_encoder` false-positive: `query: str` type annotation matched the prefix-injection pattern guard. Fixed by renaming parameters to `query_text` (retriever) and `search_text` (store).

### Completion Notes List

- Task 1: Added `QUERY_MAX_LEN: int = 2000` to `config/settings.py` after `RETRIEVAL_TOP_K`.
- Task 2: Added `search_chunks_by_text(search_text, limit)` to `store.py` — case-insensitive LIKE scan, same `ChunkRecord` construction pattern as `get_all_chunks()`.
- Task 3: Created `rag_nord/query/retriever.py` — `RetrieveResult` dataclass + `retrieve()` function. Semantic path via `chroma.query()`, fallback via `store.search_chunks_by_text()`, explicit no-match when both empty. Query length validated before any embedding (FR22). All structlog events named.
- Task 4: Created `tests/test_retriever.py` with 17 tests — all external deps mocked. Covers all 4 ACs, mode guard, fallback dict shape, `web_view_link=None` → `""`, structlog event assertions.
- All 236 tests pass (219 pre-existing + 17 new). No regressions.
- Note for Story 4.3 dev agent: `_collection` threading lock in `chroma.py` remains deferred — revisit when FastAPI introduces concurrent request handling.

### File List

- `config/settings.py` — added `QUERY_MAX_LEN: int = 2000`
- `rag_nord/metadata/store.py` — added `search_chunks_by_text()`
- `rag_nord/query/retriever.py` — NEW: `RetrieveResult` dataclass + `retrieve()` function
- `tests/test_retriever.py` — NEW: 17 tests for retriever.py
