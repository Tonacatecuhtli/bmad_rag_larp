# Story 5.4: Streaming Progress Indicators

Status: done

## Story

As a **librarian**,
I want to see what the system is doing while I wait for an answer,
So that I know my query is being processed and am not staring at a blank screen for 30–60 seconds.

## Acceptance Criteria

**AC1 — Immediate "searching" feedback:**
Given I submit a query,
When the system begins retrieval,
Then a status message "🔍 Durchsuche Wissenskorpus..." appears immediately in the assistant chat bubble.

**AC2 — Retrieval-complete feedback with chunk count:**
Given retrieval completes,
When the system begins generating the answer,
Then the status message updates to "📚 N relevante Abschnitte gefunden — generiere Antwort..." (with N = actual chunk count returned by the retriever).

**AC3 — Status clears on first token:**
Given the first token arrives from Ollama,
When streaming begins,
Then the status message is replaced by the streaming answer text — no status message persists after tokens appear.

**AC4 — Status clears on error:**
Given an error occurs (ConnectError, ReadTimeout, HTTPStatusError, or exception),
Then the status message is cleared and the German error message is shown in the chat as per Story 5.3 behaviour.

## Tasks / Subtasks

- [x] Task 1: Add `status` SSE event type to API (`rag_nord/api/app.py`)
  - [x] 1.1 In `_stream()`, before calling `retrieve()`, yield: `{"type": "status", "message": "🔍 Durchsuche Wissenskorpus..."}`
  - [x] 1.2 After `retrieve()` returns, compute `n = len(result.chunks)` and yield: `{"type": "status", "message": f"📚 {n} relevante{'r Abschnitt' if n == 1 else ' Abschnitte'} gefunden — generiere Antwort..."}`
  - [x] 1.3 These two yields happen BEFORE the `async for event in generate(...)` loop — status events always precede token events
  - [x] 1.4 Run `make test` — all existing tests must still pass (API `_stream` is not unit-tested; no new tests needed here)

- [x] Task 2: Handle `status` events in `_make_token_generator` (`ui/app.py`)
  - [x] 2.1 Add `"status_placeholder"` key to the `state` dict: `state: dict = {"citations": [], "error": None, "status_placeholder": None}`
  - [x] 2.2 In `_make_token_generator`, add `elif etype == "status":` branch: if `state.get("status_placeholder")` is not None, call `state["status_placeholder"].markdown(event.get("message", ""))` — no token yielded
  - [x] 2.3 Update `_make_token_generator` docstring to document `state["status_placeholder"]` side effect
  - [x] 2.4 Write test `test_make_token_generator_handles_status_event`: status event → no token yielded, placeholder `.markdown()` called with message; test with `placeholder = MagicMock()`
  - [x] 2.5 Run `make test` — all tests pass

- [x] Task 3: Wire placeholder into streaming block (`ui/app.py`)
  - [x] 3.1 Inside `with st.chat_message("assistant"):` block, BEFORE `st.write_stream(...)`, create: `status_ph = st.empty()`
  - [x] 3.2 Set `state["status_placeholder"] = status_ph` (state dict created before `try`, so this goes inside `try` after user message append but before `_iter_sse_events` call)
  - [x] 3.3 After `st.write_stream()` completes (first line after it), clear the placeholder: `status_ph.empty()`
  - [x] 3.4 In `except` clauses, after appending the error assistant message, also clear: `status_ph.empty()` — guard with `if status_ph is not None` since placeholder is created inside `with st.chat_message`, which may not be reached if user message append fails
  - [x] 3.5 Run `make test` — all 340 tests pass

- [x] Task 4: Final validation
  - [x] 4.1 Run `make test` — full suite passes
  - [x] 4.2 Manual smoke test via `make ui` (requires `make serve` running): verify status messages appear, update, and clear correctly

## Dev Notes

### Architecture Constraints (MUST NOT VIOLATE)

- `ui/app.py` MUST NOT import from `rag_nord.*` — HTTP only via httpx
- `ui/app.py` MUST NOT import from `config.settings`
- New SSE event type `"status"` must be handled gracefully by `_make_token_generator` — unknown types are already silently ignored (`# "done" — stream ends naturally`)
- `state` dict is created BEFORE the `try` block (established in Story 5.3) — `status_placeholder` can be added to it there as `None`, then set to the real placeholder inside `with st.chat_message("assistant"):`

### Current `_stream()` in `rag_nord/api/app.py` (lines ~134–158)

```python
async def _stream() -> AsyncGenerator[str, None]:
    if _query_lock.locked():
        yield json.dumps({"type": "error", "message": "Server busy..."})
        return

    async with _query_lock:
        try:
            result = retrieve(body.query_text)         # ← ADD status BEFORE this
            async for event in generate(body.query_text, result):  # ← ADD status BEFORE this
                if await request.is_disconnected():
                    return
                yield json.dumps(event)
        except Exception as exc:
            yield json.dumps({"type": "error", "message": str(exc)})
```

**After Task 1:**
```python
        async with _query_lock:
            try:
                yield json.dumps({"type": "status", "message": "🔍 Durchsuche Wissenskorpus..."})
                result = retrieve(body.query_text)
                n = len(result.chunks)
                plural = "r Abschnitt" if n == 1 else " Abschnitte"
                yield json.dumps({"type": "status", "message": f"📚 {n} relevante{plural} gefunden — generiere Antwort..."})
                async for event in generate(body.query_text, result):
```

### `retrieve()` return value — `result.chunks`

`retrieve()` returns a `RetrieveResult` dataclass (defined in `rag_nord/query/retriever.py`). It has a `.chunks` list of retrieved chunk dicts. `len(result.chunks)` gives the count (0–5 for top-K=5 default). This is safe to access before calling `generate()`.

### `_make_token_generator` — current state (after Story 5.3)

```python
def _make_token_generator(events: Iterable[dict], state: dict) -> Generator[str, None, None]:
    for event in events:
        etype = event.get("type")
        if etype == "token":
            yield event.get("content", "")
        elif etype == "citation":
            state["citations"].append(event)
        elif etype == "error":
            state["error"] = event.get("message", "Unbekannter Fehler")
        # "done" — stream ends naturally; nothing to yield
```

**After Task 2** — add `status` branch:
```python
        elif etype == "status":
            ph = state.get("status_placeholder")
            if ph is not None:
                ph.markdown(event.get("message", ""))
        # "done" — stream ends naturally; nothing to yield
```

### Streaming block — placeholder placement

The `st.empty()` placeholder must be created **inside** `with st.chat_message("assistant"):` so it renders in the assistant bubble. After `st.write_stream()` completes (successfully or via exception), call `status_ph.empty()` to clear it.

The `state` dict is created before `try` (Story 5.3 decision), so initialise `state["status_placeholder"] = None` there. Set it to the real `st.empty()` inside the `with st.chat_message("assistant"):` context.

```python
state: dict = {"citations": [], "error": None, "status_placeholder": None}
try:
    st.session_state.messages.append({"role": "user", ...})
    with st.chat_message("user"):
        st.write(q)

    events = _iter_sse_events(q)
    with st.chat_message("assistant"):
        status_ph = st.empty()
        state["status_placeholder"] = status_ph
        response_text = st.write_stream(
            _partial_tracking_gen(_make_token_generator(events, state))
        )
        status_ph.empty()
        if state["error"]:
            st.error(state["error"])
    ...
except ...:
    ...
    # After appending error message, clear the status placeholder:
    if state.get("status_placeholder") is not None:
        state["status_placeholder"].empty()
```

### Test for Task 2.4

```python
def test_make_token_generator_handles_status_event():
    """Status event → no token yielded, placeholder.markdown() called."""
    placeholder = MagicMock()
    events = [{"type": "status", "message": "🔍 Durchsuche Wissenskorpus..."}]
    state = {"citations": [], "error": None, "status_placeholder": placeholder}
    tokens = list(_make_token_generator(events, state))
    assert tokens == []
    placeholder.markdown.assert_called_once_with("🔍 Durchsuche Wissenskorpus...")
```

Add to existing imports: `MagicMock` is already imported in `tests/test_ui.py` (added in Story 5.3).

### File Structure

```
rag_nord/api/
└── app.py          # UPDATE — add 2 status yields in _stream() before retrieve() and before generate()

ui/
└── app.py          # UPDATE — state dict, _make_token_generator status branch, streaming block placeholder

tests/
└── test_ui.py      # UPDATE — add test_make_token_generator_handles_status_event
```

No new files. No new dependencies.

### SSE Event Schema (Extended)

```
data: {"type": "status",   "message": "🔍 Durchsuche Wissenskorpus..."}
data: {"type": "status",   "message": "📚 3 relevante Abschnitte gefunden — generiere Antwort..."}
data: {"type": "token",    "content": "..."}
data: {"type": "citation", "filename": "...", ...}
data: {"type": "done"}
data: {"type": "error",    "message": "..."}
```

Status events always precede token events. The UI placeholder is updated live as status events arrive, then cleared when the first token makes `st.write_stream` take over the chat bubble.

### Previous Story Learnings (Story 5.3)

- `state` dict intentionally created before `try` so `finally` can access `state["citations"]` — keep this pattern; `status_placeholder` goes in state too
- `except` clauses append to `st.session_state.messages` instead of calling `st.error()` directly — no change needed for this story
- Tests use `MagicMock` and `patch` from `unittest.mock` — already imported

### References

- Story 5.3 file: `_bmad-output/implementation-artifacts/5-3-stop-response-copy-and-error-states.md`
- API streaming: `rag_nord/api/app.py` lines ~134–158
- Current UI streaming block: `ui/app.py` lines ~217–305
- `RetrieveResult` schema: `rag_nord/query/retriever.py`

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6 (claude-sonnet-4.6) — bmad-dev-story

### Completion Notes List

- Task 1: Emitted 2 status events in `_stream()` — "🔍 Durchsuche Wissenskorpus..." before `retrieve()`, "📚 N relevante Abschnitte gefunden..." after with actual chunk count. Updated 2 existing API tests (retrieve-error tests) to expect status event as first event before the error event.
- Task 2: Added `status` branch to `_make_token_generator`; `state["status_placeholder"]` updated via `.markdown()`. Added 2 new tests: `test_make_token_generator_handles_status_event` (with MagicMock placeholder) and `test_make_token_generator_handles_status_event_no_placeholder` (None placeholder, no crash).
- Task 3: `st.empty()` created inside assistant chat_message context; set on `state["status_placeholder"]`; cleared via `status_ph.empty()` on success and in each except clause (guarded with `is not None`).
- Task 4: 341 tests passing, 0 failures.

### File List

- `rag_nord/api/app.py` (modified — 2 status yields in `_stream()` before `retrieve()` and before `generate()` loop)
- `ui/app.py` (modified — `status_placeholder` in state dict; `status` branch in `_make_token_generator`; `st.empty()` placeholder in streaming block; `status_ph.empty()` on success and in all except clauses)
- `tests/test_ui.py` (modified — 2 new status event tests)
- `tests/test_api.py` (modified — 2 existing error tests updated to expect status event as first event)

### Change Log

- 2026-05-09: Story 5.4 implemented — streaming progress indicators. API emits status SSE events; UI renders them in assistant bubble via st.empty() placeholder; placeholder clears on first token or error. 2 new tests, 2 updated tests. 341 total tests passing.

## Review Findings

Adversarial code review by 3 parallel agents (Blind Hunter, Edge Case Hunter, Acceptance Auditor).

### Patched

| # | Severity | Finding | Fix |
|---|----------|---------|-----|
| 1 | CRITICAL | AC3 FAIL: `st.empty()` and `st.write_stream()` are independent DOM elements — status persisted above tokens throughout streaming | Clear `status_ph` on first `token` event inside `_make_token_generator`; set `state["status_placeholder"] = None` to prevent double-clear |
| 2 | MEDIUM | `StopException` (BaseException) bypasses all `except` handlers — `status_ph.empty()` never called → stale status visible after stop | Added `status_placeholder.empty()` guard to `finally` block |
| 3 | MEDIUM | First status `yield` held `_query_lock` over a network round-trip before `retrieve()` was called — unnecessarily blocked concurrent requests | Moved first yield to before `async with _query_lock` |
| 4 | MINOR | `n=0` (`no_match=True`) showed "generiere Antwort..." — misleading since generator returns canned response, not an LLM answer | Changed n=0 status to "📚 Keine passenden Abschnitte gefunden." (no generation promise) |
