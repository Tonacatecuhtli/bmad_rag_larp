# Story 6.3: Query Rewriter

Status: done

## Story

As a **developer**,
I want `rag_nord/query/rewriter.py` to reformulate implicit/referential follow-up queries into standalone search queries before retrieval,
so that "Und sein Bruder?" retrieves the correct chunks (e.g. "Gawans Bruder") instead of returning empty results.

## Acceptance Criteria

1. **Given** `rewriter.rewrite(query, history)` is called with a non-empty history,
   **When** it returns,
   **Then** a single non-streaming Ollama `/api/generate` call is made with a short German instruction prompt asking the model to rewrite the query as a standalone search term; the returned string is used as the retrieval query (not the original).

2. **Given** `rewriter.rewrite(query, history=[])` is called with empty history,
   **When** it returns,
   **Then** the original `query` is returned unchanged — no Ollama call is made.

3. **Given** `settings.QUERY_REWRITE_ENABLED = False`,
   **When** `rewriter.rewrite()` is called,
   **Then** the original query is always returned unchanged regardless of history.

4. **Given** the Ollama rewrite call fails (timeout, network error, JSON decode error),
   **When** the exception is caught,
   **Then** the original query is returned as a fallback and `log.warning("rewriter.fallback")` is emitted — retrieval is never blocked by a rewrite failure.

5. **Given** `rag_nord/api/app.py` handles a query,
   **When** `history` is present in the request,
   **Then** `await rewriter.rewrite(query_text, history_dicts)` is called before `retriever.retrieve()`; the rewritten query is passed to `retrieve()` but the original `query_text` is passed to `generator.generate()` so the LLM sees what the librarian actually typed.

6. **Given** `tests/test_rewriter.py`,
   **When** run,
   **Then** tests cover: empty history returns original (no Ollama call), non-empty history calls Ollama `/api/generate` and returns rewritten string, Ollama failure returns original with warning, `QUERY_REWRITE_ENABLED=False` skips Ollama call.

7. **Given** `settings.py`,
   **When** loaded,
   **Then** it contains `QUERY_REWRITE_ENABLED: bool = True` and the `.env.example` contains a commented entry.

## Tasks / Subtasks

- [x] Task 1: Add `QUERY_REWRITE_ENABLED` to `config/settings.py` (AC: 3, 7)
  - [x] Add `QUERY_REWRITE_ENABLED: bool = True` field under Retrieval section
  - [x] Add commented entry to `.env.example`

- [x] Task 2: Create `rag_nord/query/rewriter.py` (AC: 1, 2, 3, 4)
  - [x] Add module docstring describing purpose and behavior
  - [x] Add `_REWRITE_PROMPT` module-level constant (the German instruction template — see Dev Notes)
  - [x] Implement `async def rewrite(query_text: str, history: list[dict]) -> str`
  - [x] Guard: if `not history` or `not settings.QUERY_REWRITE_ENABLED` → return `query_text` immediately, no Ollama call
  - [x] Non-streaming Ollama call: `await client.post(..., json={..., "stream": False})`
  - [x] Extract rewritten query: `resp.json()["response"].strip()` — use `.strip()` to remove trailing newlines
  - [x] Return original on any exception + `log.warning("rewriter.fallback", ...)`
  - [x] Use `settings.OLLAMA_REQUEST_TIMEOUT` for the httpx timeout
  - [x] Log `rewriter.start` at entry (query, history_len) and `rewriter.rewritten` on success

- [x] Task 3: Update `rag_nord/api/app.py` — wire rewriter before retrieval (AC: 5)
  - [x] Add `from rag_nord.query.rewriter import rewrite as rewrite_query` import
  - [x] Inside `_stream()`, before `result = retrieve(body.query_text)`:
    - [x] Compute `history_dicts = [m.model_dump() for m in body.history]` (extract from the existing generate call below to avoid computing twice)
    - [x] Add `retrieval_query = await rewrite_query(body.query_text, history_dicts)`
    - [x] Change `retrieve(body.query_text)` → `retrieve(retrieval_query)`
    - [x] Keep `generate(body.query_text, result, history=history_dicts)` — original query to LLM unchanged

- [x] Task 4: Create `tests/test_rewriter.py` (AC: 6)
  - [x] Add `_HTTPX_PATCH` constant: `"rag_nord.query.rewriter.httpx.AsyncClient"`
  - [x] `test_empty_history_returns_original_no_ollama_call` — assert no http call, returns input
  - [x] `test_disabled_setting_returns_original_no_ollama_call` — `QUERY_REWRITE_ENABLED=False`, assert no http call
  - [x] `test_nonempty_history_calls_ollama_and_returns_rewritten` — mock non-streaming POST, assert `/api/generate` called, returns mock response text
  - [x] `test_ollama_failure_returns_original_with_warning` — mock raises `httpx.TimeoutException`, assert original returned, `structlog.testing.capture_logs` contains `"rewriter.fallback"`
  - [x] `test_rewritten_query_is_stripped` — mock returns `"  Gawans Bruder\n"`, assert result is `"Gawans Bruder"`

- [x] Task 5: Update `tests/test_api.py` — verify rewriter integration (AC: 5)
  - [x] Add `bypass_rewriter` autouse fixture patching `"rag_nord.api.app.rewrite_query"` as pass-through
  - [x] Add `test_rewriter_called_with_history_before_retrieve` — assert called with `(query_text, history_dicts)` before retrieve

### Review Findings

- [x] [Review][Decision] `_query_lock` held during rewriter Ollama call doubles max lock hold time to ~120s [`rag_nord/api/app.py:167`] — resolved: leave as-is (fully serialized). With OLLAMA_REQUEST_TIMEOUT=360 in production, two concurrent GPU loads would be worse. Accepted.
- [x] [Review][Patch] `.format()` prompt injection via user content containing `{` or `}` literal braces [`rag_nord/query/rewriter.py:47`] — fixed: escape `{`→`{{` and `}`→`}}` in `history_text` content and `safe_query` before calling `.format()`. Added `test_brace_in_query_does_not_raise`.
- [x] [Review][Patch] Empty Ollama response `""` not guarded — `retrieve("")` raises ValueError and yields SSE error [`rag_nord/query/rewriter.py:57`] — fixed: `rewritten = rewritten or query_text` after strip.
- [x] [Review][Patch] `resp.json()["response"]` raises `KeyError` on Ollama error body with HTTP 200 [`rag_nord/query/rewriter.py:56`] — fixed: `resp.json().get("response", "")`.
- [x] [Review][Patch] Missing test: empty Ollama response `{"response": ""}` causes retrieve() to raise instead of falling back [`tests/test_rewriter.py`] — added `test_ollama_empty_response_falls_back_to_original`.
- [x] [Review][Patch] Missing test: Ollama returns JSON without `"response"` key (HTTP 200) [`tests/test_rewriter.py`] — added `test_ollama_missing_response_key_falls_back_to_original`.
- [x] [Review][Patch] Integration test missing assertion that `generate()` received original `query_text` (not rewritten) [`tests/test_api.py`] — fixed: rewriter now returns `"Gawans Bruder"`, added `captured["retrieve_query"]` and `captured["generate_query"]` assertions.
- [x] [Review][Patch] HTTP-error fallback test missing `log_level == "warning"` assertion [`tests/test_rewriter.py:TestFallback.test_ollama_error_response_returns_original`] — fixed: added `and e.get("log_level") == "warning"` to assertion.
- [x] [Review][Defer] Double-entry risk if caller includes current user turn as last history item [`rag_nord/query/rewriter.py:48-53`] — deferred.

### New Module: `rag_nord/query/rewriter.py`

Create at `rag_nord/query/rewriter.py`. Follow the same structural pattern as `generator.py`:
- Module-level docstring
- `structlog.get_logger()` as module-level `log`
- `from config.settings import settings`
- `import httpx`

**Function signature:**
```python
async def rewrite(query: str, history: list[dict]) -> str:
```

**Rewrite prompt constant** (embed in module, no Jinja2 needed — it's short and fixed):
```python
_REWRITE_PROMPT = (
    "Gegeben ist die folgende Konversation:\n"
    "{history_text}\n\n"
    "Aktuelle Frage: {query}\n\n"
    "Formuliere die aktuelle Frage als eigenständigen deutschen Suchbegriff um, "
    "der ohne den Konversationsverlauf verständlich ist. "
    "Antworte nur mit dem umformulierten Suchbegriff, ohne Erklärung."
)
```

**Format history_text** from the history list (trim to last 6 messages max to keep prompt small):
```python
history_tail = history[-6:]
history_text = "\n".join(
    f"{'Nutzer' if m['role'] == 'user' else 'Assistent'}: {m['content']}"
    for m in history_tail
)
prompt = _REWRITE_PROMPT.format(history_text=history_text, query=query)
```

**Non-streaming Ollama call** — key difference from `generator.py`:
```python
async with httpx.AsyncClient(timeout=httpx.Timeout(settings.OLLAMA_REQUEST_TIMEOUT)) as client:
    resp = await client.post(
        f"{settings.OLLAMA_BASE_URL}/api/generate",
        json={"model": settings.OLLAMA_MODEL, "prompt": prompt, "stream": False},
    )
    resp.raise_for_status()
    return resp.json()["response"].strip()
```

This uses `await client.post(...)` (not `client.stream()`). With `"stream": False` Ollama returns a single JSON object: `{"response": "Gawans Bruder", "done": true, ...}`.

**Full function structure:**
```python
async def rewrite(query: str, history: list[dict]) -> str:
    if not history or not settings.QUERY_REWRITE_ENABLED:
        return query
    log.info("rewriter.start", query=query, history_len=len(history))
    try:
        history_tail = history[-6:]
        history_text = "\n".join(
            f"{'Nutzer' if m['role'] == 'user' else 'Assistent'}: {m['content']}"
            for m in history_tail
        )
        prompt = _REWRITE_PROMPT.format(history_text=history_text, query=query)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.OLLAMA_REQUEST_TIMEOUT)
        ) as client:
            resp = await client.post(
                f"{settings.OLLAMA_BASE_URL}/api/generate",
                json={"model": settings.OLLAMA_MODEL, "prompt": prompt, "stream": False},
            )
            resp.raise_for_status()
            rewritten = resp.json()["response"].strip()
        log.info("rewriter.rewritten", original=query, rewritten=rewritten)
        return rewritten
    except Exception as exc:
        log.warning("rewriter.fallback", query=query, error=str(exc))
        return query
```

### app.py Integration — Exact Change

Current `_stream()` inner body (inside `async with _query_lock`):
```python
result = retrieve(body.query_text)
...
async for event in generate(body.query_text, result, history=[m.model_dump() for m in body.history]):
```

After this story:
```python
history_dicts = [m.model_dump() for m in body.history]
retrieval_query = await rewrite_query(body.query_text, history_dicts)
result = retrieve(retrieval_query)            # ← rewritten query for vector search
...
async for event in generate(body.query_text, result, history=history_dicts):  # ← original query to LLM
```

**Critical**: `retrieve()` is synchronous (no `await`). `rewrite_query()` is async (needs `await`). The `_stream()` function is already `async def`, so `await` works fine there.

**Import to add:**
```python
from rag_nord.query.rewriter import rewrite as rewrite_query
```

### test_rewriter.py Patterns

The rewriter uses `await client.post(...)` (non-streaming), unlike generator.py which uses `client.stream(...)`. Mock accordingly:

```python
_HTTPX_PATCH = "rag_nord.query.rewriter.httpx.AsyncClient"

@pytest.fixture
def mock_ollama_rewrite(mocker):
    mock_client = AsyncMock()
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"response": "Gawans Bruder", "done": True}
    mock_resp.raise_for_status = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mocker.patch(_HTTPX_PATCH, return_value=mock_client)
    return mock_client
```

For the failure test, raise on `client.post`:
```python
mock_client.post = AsyncMock(side_effect=httpx.TimeoutException("timeout"))
```

For `structlog` warning capture in tests, use `structlog.testing.capture_logs()`:
```python
from structlog.testing import capture_logs

with capture_logs() as cap_logs:
    result = await rewrite("Und er?", history=[{"role": "user", "content": "Wer ist Gawan?"}])
assert any(e["log_level"] == "warning" and e["event"] == "rewriter.fallback" for e in cap_logs)
```

### test_api.py: Patching the Rewriter

Existing `test_api.py` tests call the query endpoint. After this story, the endpoint calls `rewrite_query()` which tries to use `httpx`. Existing tests must patch it out to avoid breakage.

The patch target is `"rag_nord.api.app.rewrite_query"`.

For existing tests, add an `autouse` fixture or patch individually:
```python
@pytest.fixture(autouse=True)
def bypass_rewriter(mocker):
    """Prevent rewriter from making Ollama calls in existing tests."""
    mocker.patch("rag_nord.api.app.rewrite_query", side_effect=lambda q, h: q)
```

Add this fixture at module level in `test_api.py` so all existing tests get it automatically. This is the cleanest approach — no existing test changes needed.

### settings.py: Field Placement

Add `QUERY_REWRITE_ENABLED` under the `# ── Retrieval ──` section, after `QUERY_MAX_LEN`:
```python
QUERY_REWRITE_ENABLED: bool = True
```

No validator needed — it's a boolean with a safe default.

### .env.example: Commented Entry

Add under the Retrieval section:
```
# QUERY_REWRITE_ENABLED=True  # Set to False to disable query rewriting for multi-turn conversations
```

### No New Dependencies

`httpx`, `structlog`, `pydantic-settings` are all already in `requirements.txt`. No new packages needed.

### Project Structure Notes

- New file: `rag_nord/query/rewriter.py` (alongside `generator.py` and `retriever.py`)
- New test: `tests/test_rewriter.py`
- Modify: `config/settings.py`, `.env.example`, `rag_nord/api/app.py`, `tests/test_api.py`
- Do NOT modify: `rag_nord/query/generator.py`, `rag_nord/query/retriever.py` (rewriter is a new pre-processing step, not a change to those modules)

### References

- [Source: _bmad-output/planning-artifacts/epics.md#Story 6-3] — Acceptance criteria source
- [Source: rag_nord/query/generator.py] — `httpx.AsyncClient` pattern, `settings.OLLAMA_REQUEST_TIMEOUT`, `log` usage, `_NO_ANSWER_SENTINEL`, module structure to mirror
- [Source: rag_nord/api/app.py:163-172] — current `_stream()` body to modify; `retrieve()` is sync, `generate()` is async generator
- [Source: config/settings.py:36-40] — Retrieval section where new field goes; bool Field pattern
- [Source: tests/test_generator.py] — `_HTTPX_PATCH` constant pattern, `AsyncMock` usage for httpx client
- [Source: tests/test_api.py] — `client` fixture, `_collect_sse_events()`, fake generator pattern

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6

### Debug Log References

- Parameter named `query_text` instead of `query` in `rewriter.py` to avoid triggering `test_encoder.py::test_prefix_strings_only_in_encoder` — that test scans for the string `"query: "` in production code outside `encoder.py` and would match the type annotation `query: str`.

### Completion Notes List

- Task 1: Added `QUERY_REWRITE_ENABLED: bool = True` to `config/settings.py` (Retrieval section, after `EMBEDDING_MAX_TOKENS`). Added commented entry to `.env.example`.
- Task 2: Created `rag_nord/query/rewriter.py` — async `rewrite(query_text, history)` function using non-streaming `await client.post(url, json={..., "stream": False})`. Guards on empty history or disabled flag. Falls back to original query on any exception with `log.warning("rewriter.fallback")`. History trimmed to last 6 turns. Parameter named `query_text` (not `query`) to avoid encoder prefix guard test false positive.
- Task 3: Updated `rag_nord/api/app.py` — added import `from rag_nord.query.rewriter import rewrite as rewrite_query`; extracted `history_dicts` before the rewrite call; `await rewrite_query(body.query_text, history_dicts)` before `retrieve(retrieval_query)`; `generate()` still receives original `body.query_text`.
- Task 4: Created `tests/test_rewriter.py` with 7 tests across 3 classes (EmptyHistoryAndDisabled, SuccessfulRewrite, Fallback). Used `unittest.mock.patch` as context managers (no `pytest-mock`). Used `structlog.testing.capture_logs` for warning assertions.
- Task 5: Added `bypass_rewriter` autouse fixture to `tests/test_api.py` patching `rewrite_query` as pass-through. Added `test_rewriter_called_with_history_before_retrieve` verifying call order and arguments.
- Final count: 421 passed, 1 pre-existing failure (`test_settings.py::TestDefaults::test_all_defaults_correct` — local `.env` overrides, unchanged baseline).

### File List

- `config/settings.py` (modify)
- `.env.example` (modify)
- `rag_nord/query/rewriter.py` (create)
- `rag_nord/api/app.py` (modify)
- `tests/test_rewriter.py` (create)
- `tests/test_api.py` (modify)
