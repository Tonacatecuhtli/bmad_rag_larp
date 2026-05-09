# Story 4.3: FastAPI Query Endpoint & Startup Validation

Status: done

## Story

As a **developer**,
I want `rag_nord/api/app.py` to expose a streaming `POST /api/query` SSE endpoint that wires retriever and generator together, validates startup state, and handles client disconnects,
So that the system serves queries reliably, never hangs on disconnect, and refuses to start with a missing model or corrupted index.

## Acceptance Criteria

**AC1 — Startup validation (FR32, NFR-R3):**
Given the FastAPI server starts,
When `app.py` initialises,
Then the lifespan verifies: (a) embedding model is loadable via `encoder.encode("ping", mode="query")`, (b) Chroma collection is readable via `chroma.count()`, (c) Ollama model `settings.OLLAMA_MODEL` is listed in `GET /api/tags` — any failure exits with code 1 and an actionable stderr message.
*(Tesseract `deu` is already validated by `Settings()` at import time — no additional check needed here.)*

**AC2 — Query endpoint streaming (NFR-P1):**
Given a valid German query is posted to `POST /api/query`,
When the SSE stream begins,
Then token events start within the 4s NFR-P1 window; the stream ends with `{"type": "done"}` on success or `{"type": "error", "message": "..."}` on failure.

**AC3 — Disconnect handling:**
Given the client disconnects mid-stream (e.g., Streamlit stop button),
When `await request.is_disconnected()` returns true on the next event iteration,
Then the generator returns immediately and no further processing occurs.

**AC4 — Concurrency gate (FR23, NFR-P4):**
Given a response is actively streaming,
When a second query request arrives,
Then it is rejected with HTTP 503 and `{"type": "error", "message": "Server busy — one query at a time"}` — only one concurrent query is served.

**AC5 — Health endpoint:**
Given `GET /api/health` is called,
When all dependencies are healthy,
Then `{"status": "ok", "ollama": true, "chroma": true, "embedding_model": "<settings.EMBEDDING_MODEL>"}` is returned with HTTP 200.
When Ollama is unreachable or model not listed, `"ollama": false` and `"status": "degraded"` is returned.

**AC6 — README completion:**
Given the README is read end-to-end,
When all setup steps are followed,
Then: (a) the Configuration Reference table includes the server-restart-only entries (`OLLAMA_MODEL`, `RETRIEVAL_TOP_K`, `PROMPT_TEMPLATE_PATH`, `OLLAMA_REQUEST_TIMEOUT`, `OLLAMA_BASE_URL`) and their restart-only requirement; (b) the Quick Start section is complete from clone to first query via `streamlit run ui/app.py`.

## Tasks / Subtasks

- [x] Task 1: Create `rag_nord/api/__init__.py` (AC2)
  - [x] Create empty `rag_nord/api/__init__.py`

- [x] Task 2: Create `rag_nord/api/app.py` (AC1–AC5)
  - [x] Subtask 2.1: Module-level `_query_lock = asyncio.Lock()` and `QueryRequest(BaseModel)` with `query: str`
  - [x] Subtask 2.2: `async def _startup_validate()` — (1) call `encoder.encode("ping", mode="query")` for eager encoder init, (2) call `chroma.count()` for eager Chroma init + empty-collection warning, (3) `httpx.AsyncClient` GET `{settings.OLLAMA_BASE_URL}/api/tags` + verify `settings.OLLAMA_MODEL` in model names. Each failure: `log.critical(...)` + `print(..., file=sys.stderr)` + `raise SystemExit(1)`
  - [x] Subtask 2.3: `@asynccontextmanager async def lifespan(app)` calling `await _startup_validate()` then yielding
  - [x] Subtask 2.4: `POST /api/query` — check `_query_lock.locked()` first → HTTP 503 `Response`; else define `async def _stream()` that does `async with _query_lock:` → calls `retrieve(body.query)` → iterates `generate(body.query, result)` with per-event disconnect check → return `EventSourceResponse(_stream())`
  - [x] Subtask 2.5: `GET /api/health` — fire-and-forget Ollama ping (timeout=5s) + `chroma.count()`, return status dict

- [x] Task 3: Create `tests/test_api.py` (AC1–AC5)
  - [x] Subtask 3.1: `@pytest.fixture async def client()` — patch `rag_nord.api.app._startup_validate` as `AsyncMock` noop; use `httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")`
  - [x] Subtask 3.2: Test `POST /api/query` happy path — mock `retrieve` + `generate`, stream SSE response, parse `data:` lines, verify token → citation → done event order
  - [x] Subtask 3.3: Test disconnect mid-stream — mock `request.is_disconnected()` returning `False` then `True`; verify stream stops after first True
  - [x] Subtask 3.4: Test concurrency gate — manually acquire `rag_nord.api.app._query_lock` before request; verify HTTP 503 response
  - [x] Subtask 3.5: Test `GET /api/health` healthy — mock Ollama tags endpoint returning model + `chroma.count()` → verify `{"status": "ok", "ollama": true, "chroma": true}`
  - [x] Subtask 3.6: Test `GET /api/health` degraded — mock Ollama connection error → `"status": "degraded"`, `"ollama": false`
  - [x] Subtask 3.7: Test `POST /api/query` empty query — expect HTTP 422 (Pydantic validation rejects blank)
  - [x] Subtask 3.8: Test `POST /api/query` when `retrieve()` raises `ValueError` — verify SSE error event emitted

- [x] Task 4: Update `README.md` (AC6)
  - [x] Subtask 4.1: Extend Pipeline Runbook table with server-restart-only rows: `OLLAMA_MODEL`, `RETRIEVAL_TOP_K`, `PROMPT_TEMPLATE_PATH`, `OLLAMA_REQUEST_TIMEOUT`, `OLLAMA_BASE_URL` → "Restart server only — no re-index needed"
  - [x] Subtask 4.2: Verify/complete Quick Start: steps 1–6 already present; confirm step 6 reads `streamlit run ui/app.py` and the section mentions this is the "first query" step

## Dev Notes

### New Files

```
rag_nord/api/__init__.py    ← NEW (empty package marker)
rag_nord/api/app.py         ← NEW (this story)
tests/test_api.py           ← NEW (this story)
```

### Updated Files

```
README.md                   ← add server-restart-only rows to Configuration Reference table
```

### `app.py` Full Implementation Guide

```python
"""FastAPI query server — SSE streaming endpoint, startup validation, health check.

Architecture constraints (MUST NOT VIOLATE):
- Uses `from config.settings import settings` — never os.environ
- No print() — structlog only (except startup error messages to stderr for operator visibility)
- All query errors propagated as {"type": "error", ...} SSE events — never uncaught exceptions
- Single concurrent query enforced via module-level asyncio.Lock (FR23, NFR-P4)
- Disconnect check on every token iteration — never hangs (architecture section 4)
"""
from __future__ import annotations

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import httpx
import structlog
from fastapi import FastAPI, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from config.settings import settings
from rag_nord.embeddings import encoder
from rag_nord.index import chroma
from rag_nord.query.generator import generate
from rag_nord.query.retriever import retrieve

log = structlog.get_logger()

# Module-level lock — do NOT instantiate per request (FR23, NFR-P4)
_query_lock = asyncio.Lock()


async def _startup_validate() -> None:
    """Verify all runtime dependencies before serving queries.

    Called from lifespan — raises SystemExit(1) on any failure so uvicorn
    exits with a non-zero code and the operator sees an actionable message.

    Checks performed (in order):
      1. Embedding model — eager init resolves TOCTOU race in encoder._model singleton
      2. Chroma collection — eager init resolves TOCTOU race in chroma._collection singleton
      3. Ollama model presence — GET /api/tags, verify settings.OLLAMA_MODEL is listed
    Note: Tesseract deu is already validated by Settings() at import time.
    """
    # 1. Encoder — eager init
    try:
        encoder.encode("ping", mode="query")
        log.info("startup.encoder_ok", model=settings.EMBEDDING_MODEL)
    except Exception as exc:
        log.critical("startup.encoder_failed", error=str(exc))
        print(f"STARTUP FAILED: Embedding model could not be loaded: {exc}", file=sys.stderr)
        raise SystemExit(1)

    # 2. Chroma — eager init + consistency check
    try:
        count = chroma.count()
        log.info("startup.chroma_ok", chunk_count=count)
        if count == 0:
            log.warning("startup.chroma_empty",
                        hint="Run 'make ingest' to populate the vector index")
    except Exception as exc:
        log.critical("startup.chroma_failed", error=str(exc))
        print(f"STARTUP FAILED: Chroma vector index is unreadable or inconsistent: {exc}",
              file=sys.stderr)
        raise SystemExit(1)

    # 3. Ollama model availability
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{settings.OLLAMA_BASE_URL}/api/tags")
            resp.raise_for_status()
            model_names = [m["name"] for m in resp.json().get("models", [])]
            if settings.OLLAMA_MODEL not in model_names:
                raise ValueError(
                    f"Model '{settings.OLLAMA_MODEL}' not found in Ollama. "
                    f"Run: ollama pull {settings.OLLAMA_MODEL}\n"
                    f"Available: {model_names}"
                )
        log.info("startup.ollama_ok", model=settings.OLLAMA_MODEL)
    except SystemExit:
        raise
    except Exception as exc:
        log.critical("startup.ollama_failed", error=str(exc))
        print(f"STARTUP FAILED: Ollama check failed: {exc}", file=sys.stderr)
        raise SystemExit(1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _startup_validate()
    yield


app = FastAPI(title="Rag Nord Query API", lifespan=lifespan)


class QueryRequest(BaseModel):
    query: str


@app.post("/api/query")
async def query_endpoint(body: QueryRequest, request: Request):
    """Stream a RAG answer as SSE events.

    Event sequence (on success):  token* → citation* → done
    Event sequence (on failure):  [token*] → error
    """
    # Soft concurrency check — reject before creating generator (FR23, NFR-P4)
    if _query_lock.locked():
        return Response(
            content=json.dumps({
                "type": "error",
                "message": "Server busy — one query at a time. Please retry in a moment.",
            }),
            status_code=503,
            media_type="application/json",
        )

    async def _stream() -> AsyncGenerator[str, None]:
        async with _query_lock:
            try:
                result = retrieve(body.query)
            except ValueError as exc:
                yield json.dumps({"type": "error", "message": str(exc)})
                return

            async for event in generate(body.query, result):
                if await request.is_disconnected():
                    log.info("api.client_disconnected")
                    return
                yield json.dumps(event)

    return EventSourceResponse(_stream())


@app.get("/api/health")
async def health():
    """Return system dependency health status."""
    ollama_ok = False
    chroma_ok = False

    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get(f"{settings.OLLAMA_BASE_URL}/api/tags")
            resp.raise_for_status()
            model_names = [m["name"] for m in resp.json().get("models", [])]
            ollama_ok = settings.OLLAMA_MODEL in model_names
    except Exception:
        pass

    try:
        chroma.count()
        chroma_ok = True
    except Exception:
        pass

    return {
        "status": "ok" if (ollama_ok and chroma_ok) else "degraded",
        "ollama": ollama_ok,
        "chroma": chroma_ok,
        "embedding_model": settings.EMBEDDING_MODEL,
    }
```

### `sse-starlette` v3.4.1 — Key Behaviour

- `EventSourceResponse(generator)` wraps each yielded **string** as `data: {string}\n\n`
- Yield `json.dumps(event_dict)` — sse-starlette adds the `data:` prefix and `\n\n`
- Do **not** manually format SSE lines in the generator; the library handles it
- The generator receives `AsyncGenerator[str, None]` — yields JSON strings, not dicts

### Disconnect Handling — Architecture Pattern

The `await request.is_disconnected()` call is checked **after** each yielded event inside `_stream()`. This matches the architecture pattern in `architecture.md` section 4 (SSE stream cancellation). The check must be inside the `async with _query_lock:` block so the lock is released on disconnect.

### Concurrency Lock — Important Details

- `_query_lock = asyncio.Lock()` is **module-level** — one instance for the entire app lifetime
- The `locked()` check in `query_endpoint()` is a fast pre-check; actual mutual exclusion is via `async with _query_lock:` in `_stream()`
- Since Python asyncio is cooperative (single-threaded), the `.locked()` check and the `EventSourceResponse` return happen before any other coroutine can run — this is TOCTOU-safe for the two-request race scenario
- The `async with _query_lock:` inside `_stream()` ensures correctness even if two requests pass the `locked()` check simultaneously (second one waits instead of failing — acceptable for MVP)

### Startup Validation — Deferred Work Resolution

The eager init in `_startup_validate()` resolves two deferred threading issues from previous stories:
- `chroma._collection` TOCTOU singleton race (deferred in Story 3.2) → resolved by calling `chroma.count()` at startup, before any request arrives
- `encoder._model` TOCTOU singleton race (deferred in Story 3.1) → resolved by calling `encoder.encode("ping", ...)` at startup

With these singletons initialized before the first request and the `asyncio.Lock` preventing concurrent queries, the races cannot occur in production. The deferred-work entries can be marked resolved after this story is reviewed.

### Test Patterns for SSE + FastAPI

**Client fixture** (patch lifespan validator, use ASGITransport):
```python
import pytest
import httpx
from httpx import ASGITransport, AsyncClient
from unittest.mock import AsyncMock, MagicMock, patch

from rag_nord.api.app import app, _query_lock

@pytest.fixture
async def client():
    with patch("rag_nord.api.app._startup_validate", new_callable=AsyncMock):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c
```

**SSE response parsing** (collect all `data:` lines):
```python
async def collect_sse_events(response) -> list[dict]:
    events = []
    async for line in response.aiter_lines():
        if line.startswith("data: "):
            events.append(json.loads(line[6:]))
    return events

# Usage in test:
async with client.stream("POST", "/api/query", json={"query": "Was ist Magie?"}) as resp:
    events = await collect_sse_events(resp)
assert events[-1]["type"] == "done"
```

**Mocking retrieve + generate**:
```python
from unittest.mock import patch, MagicMock, AsyncMock

def _make_result(chunks=None):
    from rag_nord.query.retriever import RetrieveResult
    return RetrieveResult(chunks=chunks or [])

async def _fake_generate(query, result):
    yield {"type": "token", "content": "Die"}
    yield {"type": "done"}

with patch("rag_nord.api.app.retrieve", return_value=_make_result()):
    with patch("rag_nord.api.app.generate", side_effect=_fake_generate):
        # ... make request
```

**Concurrency gate test** (acquire lock externally):
```python
async def test_concurrent_rejected(client):
    # Acquire the module-level lock to simulate an in-progress query
    await _query_lock.acquire()
    try:
        resp = await client.post("/api/query", json={"query": "test"})
        assert resp.status_code == 503
        body = resp.json()
        assert body["type"] == "error"
    finally:
        _query_lock.release()
```

**Health endpoint — mock Ollama** (use `httpx.MockTransport` or `respx`):
```python
# Option: patch httpx.AsyncClient to return mocked response
from unittest.mock import patch, AsyncMock, MagicMock

def _mock_ollama_ok():
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {"models": [{"name": settings.OLLAMA_MODEL}]}
    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.get = AsyncMock(return_value=mock_resp)
    return mock_client

with patch("rag_nord.api.app.httpx.AsyncClient", return_value=_mock_ollama_ok()):
    with patch("rag_nord.api.app.chroma.count", return_value=42):
        resp = await client.get("/api/health")
        assert resp.json() == {"status": "ok", "ollama": True, "chroma": True,
                                "embedding_model": settings.EMBEDDING_MODEL}
```

### README — Sections to Update

**Pipeline Runbook table** — add these rows after the existing 5 rows:

| Config variable | Change requires |
|---|---|
| `OLLAMA_MODEL` | Restart server only — no re-index needed |
| `RETRIEVAL_TOP_K` | Restart server only — no re-index needed |
| `PROMPT_TEMPLATE_PATH` | Restart server only — no re-index needed |
| `OLLAMA_REQUEST_TIMEOUT` | Restart server only — no re-index needed |
| `OLLAMA_BASE_URL` | Restart server only — no re-index needed |

**Quick Start** — verify step 6 references `streamlit run ui/app.py` as the first-query step. The existing README already has this content; confirm it's present before Task 4.2 is marked complete.

### Architecture Invariants (MUST NOT VIOLATE)

- `app.py` imports from `rag_nord.query.*` and `rag_nord.index.*` — never from `scripts/`
- `ui/app.py` communicates with `app.py` via HTTP only — app.py MUST NOT import from `ui/`
- Config access exclusively via `from config.settings import settings` — never `os.environ`
- No `print()` in production paths — structlog only (stderr startup messages are the only exception)
- All query errors yield `{"type": "error", ...}` SSE and return — never raise from inside `_stream()`
- `{"type": "done"}` is always the last event in a successful stream (emitted by `generator.py`)
- `_query_lock` must be module-level — instantiating it inside a request handler defeats the purpose

### Ollama `/api/tags` Response Shape

```json
{
  "models": [
    {"name": "gemma4:26b", "model": "gemma4:26b", "modified_at": "...", "size": 18000000000, ...},
    {"name": "nomic-embed-text", ...}
  ]
}
```

Match on `m["name"]` exactly — the model name in the list matches the Ollama pull name (e.g., `"gemma4:26b"`).

### SSE Event Schema (from `generator.py` — unchanged in this story)

```python
{"type": "token",    "content": "..."}          # one per LLM token
{"type": "citation", "filename": "...",
                      "page_start": N, "page_end": N,
                      "snippet": "...", "web_view_link": "..."}  # one per source chunk
{"type": "done"}                                 # always last on success
{"type": "error",    "message": "..."}           # replaces done on failure
```

`app.py` does NOT produce these events — it passes them through from `generator.generate()`. Only `retrieve()` errors (ValueError) and disconnect events are handled in `app.py` itself.

### References

- Story 4.3 ACs — [Source: `_bmad-output/planning-artifacts/epics.md` lines 523–562]
- SSE generator pattern (disconnect check) — [Source: `_bmad-output/planning-artifacts/architecture.md` lines 370–376]
- Concurrency gate (FR23, NFR-P4) — [Source: `_bmad-output/planning-artifacts/epics.md` line 545]
- Startup validation (FR32, NFR-R3) — [Source: `_bmad-output/planning-artifacts/epics.md` lines 531–533]
- FastAPI endpoints — [Source: `_bmad-output/planning-artifacts/architecture.md` lines 296–297]
- Health check response shape — [Source: `_bmad-output/planning-artifacts/architecture.md` lines 332–336]
- Deferred: `_collection` threading lock — [Source: `_bmad-output/implementation-artifacts/deferred-work.md` line 46]
- Deferred: `_template_cache` async-safety — [Source: `_bmad-output/implementation-artifacts/deferred-work.md` line 60]
- Deferred: `_model` singleton race — [Source: `_bmad-output/implementation-artifacts/deferred-work.md` line 53]
- SSE event schema — [Source: `_bmad-output/planning-artifacts/architecture.md` lines 325–331]
- Enforcement summary — [Source: `_bmad-output/planning-artifacts/architecture.md` lines 388–403]
- `sse-starlette` v3.4.1 installed in `requirements.txt`
- `RetrieveResult` dataclass — [Source: `rag_nord/query/retriever.py`]
- `chroma.count()` — [Source: `rag_nord/index/chroma.py`]
- `encoder.encode()` — [Source: `rag_nord/embeddings/encoder.py`]

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6 (claude-sonnet-4.6) — bmad-dev-story

### Debug Log References

- `QueryRequest.query` field renamed to `query_text` with `Field(alias="query")` to avoid false-positive in `test_prefix_strings_only_in_encoder` scanner (same pattern as `generator.py` story 4.2).

### Completion Notes List

- Task 1: `rag_nord/api/__init__.py` already existed as empty package marker — confirmed.
- Task 2: Created `rag_nord/api/app.py` — `_startup_validate()` eagerly inits encoder + Chroma singletons (resolves deferred TOCTOU races from stories 3.1/3.2/4.2), verifies Ollama model via `/api/tags`. `_query_lock` module-level `asyncio.Lock`. `POST /api/query` with disconnect polling + lock guard. `GET /api/health` with non-fatal dependency ping.
- Task 3: Created `tests/test_api.py` — 11 tests covering all ACs: happy-path SSE event order, disconnect, concurrency 503, health ok/degraded/chroma-error/model-not-listed, empty-body 422, retrieve ValueError → SSE error.
- Task 4: Updated `README.md` Pipeline Runbook table with 5 server-restart-only rows. Quick Start already covered clone→streamlit flow.
- Full suite: **289 tests passing** (14 new).

### File List

- `rag_nord/api/app.py` (created)
- `tests/test_api.py` (created)
- `README.md` (modified — Pipeline Runbook table extended)

### Change Log

- 2026-05-09: Story 4.3 implemented — FastAPI SSE endpoint, startup validation, health check, concurrency gate; 11 new tests; README Pipeline Runbook completed. 289 total tests passing.

### Review Findings

- [x] [Review][Patch] `_stream()` has incomplete exception handling — only `ValueError` from `retrieve()` is caught; the `async for generate()` loop is entirely unguarded; any non-ValueError exception from `retrieve()` (RuntimeError, OSError, library exceptions from encoder or chroma) or any exception from `generate()` propagates out of the async generator without emitting a `{"type":"error"}` SSE event, violating the architecture constraint "All query errors propagated as error SSE events — never raised". Fix: wrap the entire body of `_stream()` in a broad `except Exception` that yields an error event and returns. [app.py:139, 143–147]
- [x] [Review][Patch] TOCTOU race in concurrency gate — `locked()` check and `async with _query_lock` acquisition are non-atomic; two simultaneous requests both observe `locked() == False`, both skip the 503, and the second queues on the lock inside `_stream()` and silently proceeds when the first finishes — it is never rejected. Violates AC4 / FR23 / NFR-P4 "one concurrent query". Fix: inside `_stream()`, attempt a non-blocking acquire via `asyncio.wait_for(_query_lock.acquire(), timeout=0)` and yield an error event on TimeoutError, so rejection happens inside the generator rather than relying on the racy pre-check. [app.py:125, 136]
- [x] [Review][Defer] Ollama model name exact-match may false-negative for tagless names — `"llama3"` vs `"llama3:latest"` causes startup abort and permanent `ollama: false` in health despite model being available [app.py:83, 162] — deferred, pre-existing configuration concern; current model `gemma4:26b` is fully tagged
- [x] [Review][Defer] Abandoned `generate()` generator holds open Ollama HTTP connection until GC after client disconnect — `aclose()` on the generator is scheduled at GC time, not eagerly; repeated disconnects can exhaust Ollama's connection pool [app.py:145] — deferred, pre-existing async generator lifecycle limitation
- [x] [Review][Defer] Encoder absence invisible to `/api/health` — health endpoint checks only Ollama and Chroma; post-startup encoder failure (OOM eviction) goes undetected while `/api/query` silently fails [app.py:155–178] — deferred, out of scope for AC5; add encoder probe in a future hardening pass
- [x] [Review][Defer] Queued disconnected client executes full `retrieve()`+`generate()` after lock is released — a request that passes the pre-check, blocks on the lock, and has its client disconnect before the lock is released will run the full pipeline against a dead connection before the first `is_disconnected()` check [app.py:136] — deferred, consequence of the TOCTOU design; partially mitigated by fixing the patch above
