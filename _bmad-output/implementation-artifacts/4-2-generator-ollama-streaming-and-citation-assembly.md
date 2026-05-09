# Story 4.2: Generator — Ollama Streaming & Citation Assembly

Status: done

## Story

As a **developer**,
I want `rag_nord/query/generator.py` to assemble a Jinja2 prompt from retrieved chunks, stream the Ollama response token-by-token, and emit typed SSE events for tokens, citations, and errors,
So that the librarian sees a progressively built German prose answer with citations sourced exclusively from chunk metadata — never from LLM output.

## Acceptance Criteria

**AC1 — Jinja2 prompt assembly (FR18):**
Given retrieved chunks and a query,
When `generator.generate()` is called,
Then the prompt is assembled from `settings.PROMPT_TEMPLATE_PATH` (Jinja2) with `{{ context }}` and `{{ query }}` filled; no prompt string literals exist in `generator.py`.

**AC2 — Token streaming (FR19):**
Given the Ollama stream is active,
When each token arrives,
Then a `{"type": "token", "content": "..."}` SSE event dict is yielded immediately.

**AC3 — Citation assembly from metadata only (FR21):**
Given retrieved chunks contain source metadata,
When generation completes,
Then citations are assembled from chunk metadata only (`filename`, `page_start`, `page_end`, `snippet`, `web_view_link`) and yielded as `{"type": "citation", ...}` event dicts — never from anything the LLM produced.

**AC4 — Null result handling (FR20):**
Given neither semantic nor fallback retrieval found content (`result.no_match is True`),
When `generate()` is called,
Then the response yields a single `{"type": "token", "content": "Diese Information ist im Korpus nicht vorhanden."}` event followed by `{"type": "done"}` — no citations, no Ollama call.

**AC5 — Timeout handling (NFR-I2, FR31):**
Given the Ollama request exceeds `settings.OLLAMA_REQUEST_TIMEOUT`,
When `httpx.ReadTimeout` fires,
Then a `{"type": "error", "message": "LLM timeout after {N}s"}` event is yielded and generation stops; the request does not hang.

## Tasks / Subtasks

- [x] Task 1: Add `OLLAMA_BASE_URL` to `config/settings.py` (AC2, AC5)
  - [x] Add `OLLAMA_BASE_URL: str = "http://localhost:11434"` after `OLLAMA_REQUEST_TIMEOUT`

- [x] Task 2: Create `rag_nord/query/generator.py` (AC1–AC5)
  - [x] Implement `_get_template() -> jinja2.Template` with module-level cache
  - [x] Implement `_format_context(chunks: list[dict]) -> str` (numbered list with filename + page)
  - [x] Implement `_build_citations(chunks: list[dict]) -> list[dict]` (dedup by chunk_id, 200-char snippet)
  - [x] Implement `generate(query_text: str, result: RetrieveResult) -> AsyncGenerator[dict, None]`
    - [x] Null-result fast path (AC4)
    - [x] Jinja2 render (AC1)
    - [x] httpx streaming to Ollama `/api/generate` (AC2)
    - [x] Catch `httpx.ReadTimeout` → error event (AC5)
    - [x] Yield citation events after streaming (AC3)
    - [x] Yield `{"type": "done"}` as final event

- [x] Task 3: Create `tests/test_generator.py` (AC1–AC5)
  - [x] Test null result path (no Ollama call, German message, no citations, done event)
  - [x] Test token streaming (mock httpx stream, verify token events in order)
  - [x] Test citation shape (filename, page_start, page_end, snippet, web_view_link)
  - [x] Test citation deduplication (same chunk_id only cited once)
  - [x] Test timeout (mock ReadTimeout, verify error event)
  - [x] Test prompt template rendering (verify context + query substitution, no literals in generator)
  - [x] Test done event is always the last event
  - [x] Test structlog events emitted

### Review Findings

- [x] [Review][Defer] F2: Mid-stream errors (JSONDecodeError, partial ReadTimeout) yield `{"type": "error"}` after token events — JSONDecodeError requires malformed Ollama NDJSON (essentially impossible on localhost); partial-stream ReadTimeout is unfixable without buffering (defeats streaming) [generator.py:125–133] — deferred, pre-existing
- [x] [Review][Patch] F1: `_format_context`, `_get_template().render()`, `_build_citations` called outside try/except — any KeyError/TemplateNotFound/TypeError escapes the generator without an error event [generator.py:111–112, 151]
- [x] [Review][Patch] F3: Ollama in-stream `{"error": "..."}` NDJSON body silently produces a token-free success — `data.get("response","")` returns "" and loop falls through to `done` [generator.py:129–132]
- [x] [Review][Patch] F4: `httpx.ConnectTimeout`/`WriteTimeout`/`PoolTimeout` fall through to generic `except Exception` — catch `httpx.TimeoutException` (base class) for a consistent user-facing message [generator.py:137]
- [x] [Review][Patch] F5: Stream closing without a `{"done": true}` line is indistinguishable from success — truncated response delivered as complete; no flag to detect premature close [generator.py:125–133]
- [x] [Review][Defer] F6: `page_start`/`page_end` always equal to `page_number` — multi-page chunks misrepresented; data model only stores a single `page_number` [generator.py:69–70] — deferred, pre-existing data model limitation
- [x] [Review][Defer] F8: Raw exception message from `except Exception` handler forwarded to SSE client without sanitization [generator.py:147] — deferred, pre-existing pattern; needs a project-wide error-message strategy
- [x] [Review][Defer] F9: `_template_cache` module-level global not async-safe on concurrent cold-start coroutines [generator.py:29–41] — deferred, pre-existing pattern (same as `_model` in encoder.py); revisit in concurrency story 4-3

## Dev Notes

### New Files

```
rag_nord/query/generator.py     ← NEW (this story)
tests/test_generator.py         ← NEW (this story)
```

### Updated Files

```
config/settings.py              ← add OLLAMA_BASE_URL
```

### `settings.py` Addition

Add after `OLLAMA_REQUEST_TIMEOUT`:
```python
OLLAMA_BASE_URL: str = "http://localhost:11434"
```

### `generator.py` Full Implementation

```python
"""Generator — Jinja2 prompt assembly, Ollama streaming, SSE event emission.

This module is the sole owner of Ollama communication. It never imports
chromadb, sqlite3, or encoder — those are handled upstream by retriever.py.

SSE event schema (dicts, not strings — FastAPI app serialises):
  {"type": "token",    "content": "..."}                               # one per token
  {"type": "citation", "filename": "...", "page_start": N,             # one per source chunk
                        "page_end": N, "snippet": "...", "web_view_link": "..."}
  {"type": "done"}                                                     # always last
  {"type": "error",   "message": "..."}                               # replaces done on failure
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import AsyncGenerator

import httpx
import jinja2
import structlog

from config.settings import settings
from rag_nord.query.retriever import RetrieveResult

log = structlog.get_logger()

_SNIPPET_MAX_CHARS = 200
_template_cache: jinja2.Template | None = None


def _get_template() -> jinja2.Template:
    global _template_cache
    if _template_cache is None:
        path = Path(settings.PROMPT_TEMPLATE_PATH)
        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(path.parent)),
            autoescape=False,
        )
        _template_cache = env.get_template(path.name)
    return _template_cache


def _format_context(chunks: list[dict]) -> str:
    """Format retrieved chunks into a numbered context block for the prompt."""
    parts = []
    for i, chunk in enumerate(chunks, start=1):
        page = chunk.get("page_number")
        if page is not None and page != -1:
            header = f"[{i}] {chunk['filename']} (Seite {page})"
        else:
            header = f"[{i}] {chunk['filename']}"
        parts.append(f"{header}\n{chunk['document']}")
    return "\n\n".join(parts)


def _build_citations(chunks: list[dict]) -> list[dict]:
    """Build citation event dicts from chunk metadata — never from LLM output (FR21)."""
    seen: set[str] = set()
    citations = []
    for chunk in chunks:
        cid = chunk["chunk_id"]
        if cid in seen:
            continue
        seen.add(cid)
        citations.append({
            "type": "citation",
            "filename": chunk["filename"],
            "page_start": chunk["page_number"],
            "page_end": chunk["page_number"],
            "snippet": chunk["document"][:_SNIPPET_MAX_CHARS],
            "web_view_link": chunk["web_view_link"],
        })
    return citations


async def generate(query: str, result: RetrieveResult) -> AsyncGenerator[dict, None]:
    """Stream an Ollama response for the query and assembled context.

    Yields SSE event dicts in order:
      token events (one per Ollama token) → citation events → done event.
    On error: yields a single error event instead of done.

    No Ollama call is made when result.no_match is True (fast null path).

    Args:
        query: The raw German query string.
        result: Output from retriever.retrieve() — chunks + flags.

    Yields:
        SSE event dicts. Always ends with {"type": "done"} or {"type": "error", ...}.
    """
    log.info(
        "generator.start",
        fallback_used=result.fallback_used,
        no_match=result.no_match,
        query_truncated=result.query_truncated,
        chunk_count=len(result.chunks),
    )
    if result.query_truncated:
        log.warning("generator.query_truncated_input")

    # AC4: null-result fast path — no Ollama call
    if result.no_match:
        log.info("generator.no_match")
        yield {"type": "token", "content": "Diese Information ist im Korpus nicht vorhanden."}
        yield {"type": "done"}
        return

    # AC1: render prompt
    context_str = _format_context(result.chunks)
    prompt = _get_template().render(context=context_str, query=query)

    # AC2 + AC5: stream from Ollama via httpx
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.OLLAMA_REQUEST_TIMEOUT)
        ) as client:
            async with client.stream(
                "POST",
                f"{settings.OLLAMA_BASE_URL}/api/generate",
                json={"model": settings.OLLAMA_MODEL, "prompt": prompt, "stream": True},
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    token = data.get("response", "")
                    if token:
                        yield {"type": "token", "content": token}
                    if data.get("done"):
                        break

        log.info("generator.stream_complete")

    except httpx.ReadTimeout:
        log.warning(
            "generator.timeout",
            model=settings.OLLAMA_MODEL,
            timeout=settings.OLLAMA_REQUEST_TIMEOUT,
        )
        yield {"type": "error", "message": f"LLM timeout after {settings.OLLAMA_REQUEST_TIMEOUT}s"}
        return
    except Exception as exc:
        log.exception("generator.error", error=str(exc))
        yield {"type": "error", "message": str(exc)}
        return

    # AC3: emit citations after stream completes — metadata only, never LLM output
    for citation in _build_citations(result.chunks):
        yield citation

    yield {"type": "done"}
```

### Test Pattern — Mocking httpx Async Stream

`pytest-asyncio` is already in requirements. Use `@pytest.mark.asyncio`.

Mocking the httpx context-manager chain:

```python
import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch
import httpx

def _make_stream_mock(lines: list[str]):
    """Build a mock for httpx.AsyncClient.stream() context manager."""
    mock_response = AsyncMock()
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=False)
    mock_response.raise_for_status = MagicMock()

    async def _aiter_lines():
        for line in lines:
            yield line

    mock_response.aiter_lines = _aiter_lines

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.stream = MagicMock(return_value=mock_response)
    return mock_client


OLLAMA_LINES = [
    '{"response": "Die", "done": false}',
    '{"response": " Inquisition", "done": false}',
    '{"response": "", "done": true}',
]


@pytest.mark.asyncio
@patch("rag_nord.query.generator.httpx.AsyncClient")
async def test_token_events(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("Was ist der Codex?", result)]
    token_events = [e for e in events if e["type"] == "token"]
    assert [e["content"] for e in token_events] == ["Die", " Inquisition"]
```

Key mock target: `rag_nord.query.generator.httpx.AsyncClient` (where it is *used*, not defined).

### Citation Field Mapping

| Citation field | Source |
|---|---|
| `filename` | `chunk["filename"]` |
| `page_start` | `chunk["page_number"]` (may be `-1` for Google Docs — no page info) |
| `page_end` | `chunk["page_number"]` (same — one page per chunk) |
| `snippet` | `chunk["document"][:200]` |
| `web_view_link` | `chunk["web_view_link"]` (always `""` for normalized fallback chunks) |

`page_number = -1` is the sentinel from `embed_index.py` for Google Docs chunks (established in Story 3.2 review). Story 5.2 UI should not display a page range when `page_start == -1`.

### Context String Format

The `{{ context }}` variable passed to the Jinja2 template is a plain multi-paragraph string:
```
[1] Codex III.pdf (Seite 5)
Die Inquisition des Ordensrats tagt im Morgengrauen...

[2] Ordensbuch.pdf
Die Ritter des Nordlichts schworen...
```

For Google Docs chunks (page = -1), the page annotation is omitted. This format is readable to the LLM and maps citation numbers back to sources — even though citations are built from metadata, not from LLM output.

### The Jinja2 Template (Already Exists)

`config/prompts/default.jinja2` already exists. Do **not** create or modify it. Contents:
```jinja
Du bist ein Bibliothekar und Experte für das LARP-Regelwerk von Rag Nord. Beantworte die Frage ausschließlich auf Basis der folgenden Quellen aus dem Korpus.
Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext.
Wenn die Antwort nicht im Kontext enthalten ist, antworte: "Diese Information ist im Korpus nicht vorhanden."

Kontext:
{{ context }}

Frage: {{ query }}

Antwort:
```

The `validate_prompt_template_exists` validator in `settings.py` already checks the template file exists at startup.

### Architecture Invariants (MUST NOT VIOLATE)

- `generator.py` NEVER imports `chromadb`, `sqlite3`, or `encoder` — all upstream of this module
- No prompt string literals in `generator.py` — only Jinja2 template rendering
- Citations assembled from `chunk["filename"]`, `chunk["page_number"]`, `chunk["document"][:200]`, `chunk["web_view_link"]` — never from parsed LLM output
- Config access: `from config.settings import settings` — never `os.environ`
- No `print()` — structlog only
- Error states yield `{"type": "error", ...}` and return — never raise from a generator
- `{"type": "done"}` is always the final event in a successful flow

### Key Imports Established by Previous Stories

```python
from config.settings import settings           # .OLLAMA_MODEL, .OLLAMA_BASE_URL, .OLLAMA_REQUEST_TIMEOUT,
                                               # .PROMPT_TEMPLATE_PATH, .RETRIEVAL_TOP_K
from rag_nord.query.retriever import RetrieveResult   # the output of 4.1
```

### RetrieveResult Shape (from Story 4.1)

```python
@dataclass
class RetrieveResult:
    chunks: list[dict] = field(default_factory=list)
    fallback_used: bool = False     # True = word-split fallback was triggered
    no_match: bool = False          # True = both semantic + fallback found nothing
    query_truncated: bool = False   # True = token count > EMBEDDING_MAX_TOKENS (512)
```

Each `chunk` dict:
```python
{
    "chunk_id":       str,           # e.g. "file_001_0000"
    "distance":       float | None,  # None for fallback chunks
    "document":       str,           # raw chunk text
    "source_file_id": str,
    "filename":       str,           # e.g. "Codex III.pdf"
    "page_number":    int,           # -1 for Google Docs, ≥0 for PDFs/DOCX
    "chunk_index":    int,
    "web_view_link":  str,           # always "" if None (normalised in 4.1)
}
```

### Ollama HTTP API

Endpoint: `POST {OLLAMA_BASE_URL}/api/generate`
Request body: `{"model": "gemma4:26b", "prompt": "...", "stream": true}`
Response: NDJSON stream. Each line is a JSON object:
- Active token: `{"model": "...", "response": "token_text", "done": false, ...}`
- Final: `{"model": "...", "response": "", "done": true, ...}`

Timeout exception: `httpx.ReadTimeout` (from `httpx` directly — same package the `ollama` SDK uses internally).

### `query_truncated` Handling

If `result.query_truncated is True`, the embedding used for semantic retrieval was silently truncated at 512 tokens. This doesn't change the generation flow — just log a warning (`generator.query_truncated_input`) so it's visible in observability. The warning is already emitted upstream by `retriever.py`.

### Deferred Work from Previous Stories — Still Deferred

- `_collection` threading lock in `chroma.py` — deferred to Story 4.3 (FastAPI concurrency control)
- Token truncation UX banner — deferred to Story 5.1 (`result.query_truncated` is already in `RetrieveResult`)

### References

- Story 4.2 ACs — [Source: `_bmad-output/planning-artifacts/epics.md` line 495]
- SSE event schema — [Source: `_bmad-output/planning-artifacts/architecture.md` line 325]
- Architecture SSE generator pattern — [Source: `_bmad-output/planning-artifacts/architecture.md` line 370]
- Prompt template versioning — [Source: `_bmad-output/planning-artifacts/architecture.md` line 241]
- FR21 citation provenance — [Source: `_bmad-output/planning-artifacts/architecture.md` line 63]
- NFR-I2 Ollama timeout — [Source: `_bmad-output/planning-artifacts/epics.md` line 69]
- Enforcement summary — [Source: `_bmad-output/planning-artifacts/architecture.md` line 388]
- `config/prompts/default.jinja2` — already exists, do not recreate
- `RetrieveResult` dataclass — [Source: `rag_nord/query/retriever.py`]
- `page_number = -1` sentinel — [Source: `_bmad-output/implementation-artifacts/deferred-work.md` (3.2 review)]
- Ollama httpx timeout — [Source: `config/settings.py` OLLAMA_REQUEST_TIMEOUT comment]

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6 (claude-sonnet-4.6) — bmad-create-story

### Debug Log References

### Completion Notes List

- Task 1: Added `OLLAMA_BASE_URL: str = "http://localhost:11434"` to `config/settings.py`
- Task 2: Created `rag_nord/query/generator.py` — Jinja2 prompt assembly, httpx NDJSON streaming, citation assembly from chunk metadata, timeout handling, structlog events. Parameter renamed to `query_text` to avoid false-positive in encoder prefix guard test.
- Task 3: Created `tests/test_generator.py` — 28 async tests covering all 5 ACs. Timeout tests use `MagicMock(side_effect=...)` (not `AsyncMock`) because `client.stream()` is called synchronously before the async context manager protocol begins.
- Created `pytest.ini` with `asyncio_mode = auto` (no prior pytest config existed).
- Full suite: **275 tests passing**.

### File List

- `rag_nord/query/generator.py` (created)
- `tests/test_generator.py` (created)
- `pytest.ini` (created)
- `config/settings.py` (modified — OLLAMA_BASE_URL added)

### Change Log

- 2025-05-09: Story 4.2 implemented — generator.py (Ollama streaming + Jinja2 + citations), 28 tests, pytest.ini. 275 total tests passing.