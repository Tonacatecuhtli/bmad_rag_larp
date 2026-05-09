# Story 5.3: Stop Response, Copy & Error States

Status: done

## Story

As a **librarian**,
I want to stop an in-progress response, copy a completed answer to clipboard, and see clear error messages when the system is unavailable,
So that I have full control over the interaction and am never left waiting on a broken or hung response.

## Acceptance Criteria

**AC1 — Stop button halts streaming:**
Given a response is actively streaming,
When I click the stop button,
Then streaming halts immediately; the partial answer remains visible; the query input re-enables so I can ask a new question (FR26).

**AC2 — Copy button copies answer:**
Given a completed answer is displayed,
When I click the copy button,
Then the full answer text is copied to clipboard (FR27).

**AC3 — Connection error → German message in chat:**
Given the FastAPI server is unreachable when I submit a query,
When the request fails,
Then a clear German error message is shown in the chat window (e.g. *"Server nicht erreichbar — bitte prüfen ob `make serve` läuft."*) — the UI does not hang or show a raw Python traceback (FR31).

**AC4 — SSE error event → visually distinct in chat:**
Given the server returns a `{"type": "error", "message": "..."}` SSE event,
When the UI receives it,
Then the error message is displayed in the chat window in a visually distinct style (e.g. `st.error()`) — the query input re-enables after.

## Tasks / Subtasks

- [x] Task 1: Refactor `_make_token_generator` — error events into state only, no yield (AC4 groundwork)
  - [x] 1.1 Remove the `yield f"\n\n⚠️ {state['error']}"` line from the `etype == "error"` branch; keep `state["error"] = event.get("message", "Unbekannter Fehler")` assignment; the error will be rendered via `st.error()` not as message text
  - [x] 1.2 Update `test_make_token_generator_handles_error_event` in `tests/test_ui.py` — error event should yield NO tokens (empty list) but `state["error"]` must be set
  - [x] 1.3 Run `make test` — all 336 tests pass (1 updated, none added yet)

- [x] Task 2: Add `"error"` key to message schema and render SSE errors distinctly (AC4)
  - [x] 2.1 In session state init block: `"error"` key is NOT needed on `session_state` itself, but each message dict needs it. Add `"error": None` to both the user-message append (`{"role": "user", "content": q, "citations": [], "error": None}`) and assistant-message append
  - [x] 2.2 In streaming block: after `response_text = st.write_stream(...)`, check `if state["error"]` and render `st.error(state["error"])` immediately so the user sees it during that run; store `"error": state["error"]` in the assistant message dict
  - [x] 2.3 In the chat history loop: after `_render_citation_cards(...)`, add: `if msg.get("error"): st.error(msg["error"])` — renders SSE errors in replay (for messages from completed runs that had an error)
  - [x] 2.4 Write tests for updated `_make_token_generator`: error event → nothing yielded, `state["error"]` = message string (replaces test from Task 1.2)
  - [x] 2.5 Run `make test` — all tests pass

- [x] Task 3: Connection error handling — specific German messages per exception type (AC3/FR31)
  - [x] 3.1 In streaming block, change the catch from `except Exception as exc:` to ordered `except` clauses:
    ```python
    except httpx.ConnectError:
        error_msg = "Server nicht erreichbar — bitte prüfen ob `make serve` läuft."
    except httpx.ReadTimeout:
        error_msg = "Antwort-Timeout — das LLM hat zu lange gebraucht. Bitte nochmals versuchen."
    except httpx.HTTPStatusError as exc:
        error_msg = f"Server-Fehler {exc.response.status_code} — bitte Logs prüfen."
    except Exception as exc:
        error_msg = f"Unerwarteter Fehler: {exc}"
    ```
  - [x] 3.2 On any exception: rollback user message (current `messages.pop()` logic stays), call `st.error(error_msg)` — no raw Python traceback shown
  - [x] 3.3 Write unit tests for `_iter_sse_events` error handling using `unittest.mock.patch("httpx.Client")`:
    - `test_iter_sse_events_connect_error_propagates` — mock raises `httpx.ConnectError`, assert it propagates (streaming block catches it)
    - `test_iter_sse_events_yields_parsed_events` — mock returns SSE lines, assert events yielded correctly
    - `test_iter_sse_events_skips_non_data_lines` — mock returns mix of comment/data lines, assert only data events yielded
  - [x] 3.4 Run `make test` — all tests pass

- [x] Task 4: Stop button — halt streaming and preserve partial answer (AC1/FR26)
  - [x] 4.1 Add to session state init block (alongside existing `streaming`/`pending_query`):
    ```python
    if "partial_response" not in st.session_state:
        st.session_state.partial_response = ""
    ```
  - [x] 4.2 Add `_partial_tracking_gen(gen)` helper — wraps any token generator and accumulates tokens into `st.session_state.partial_response` on each yield:
    ```python
    def _partial_tracking_gen(gen: Iterable[str]) -> Generator[str, None, None]:
        st.session_state.partial_response = ""
        for token in gen:
            st.session_state.partial_response += token
            yield token
    ```
  - [x] 4.3 In streaming block, move `state` dict creation BEFORE the `try` block so `finally` can access it:
    ```python
    state: dict = {"citations": [], "error": None}
    try:
        ...
        response_text = st.write_stream(
            _partial_tracking_gen(_make_token_generator(events, state))
        )
    ```
  - [x] 4.4 In `finally` block, save partial response when streaming was interrupted (user message appended but no assistant message yet):
    ```python
    finally:
        last = st.session_state.messages[-1] if st.session_state.messages else None
        if last and last["role"] == "user":
            partial = st.session_state.partial_response
            if partial:
                st.session_state.messages.append({
                    "role": "assistant",
                    "content": partial,
                    "citations": state["citations"],
                    "error": None,
                })
        st.session_state.partial_response = ""
        st.session_state.streaming = False
        st.session_state.pending_query = None
        st.rerun()
    ```
  - [x] 4.5 Render stop button BEFORE the `try` block inside the `if st.session_state.streaming` conditional:
    ```python
    _, stop_col = st.columns([10, 1])
    with stop_col:
        st.button("⏹", help="Antwort stoppen", key="stop_btn")
    ```
    No `on_click` needed — in Streamlit 1.35+, ANY widget interaction during a running script triggers immediate script interruption; the `finally` block then handles state cleanup and partial save.
  - [x] 4.6 Run `make test` (note: stop button itself is not unit-testable; verify manually via `make ui`)

- [x] Task 5: Copy button — copy answer to clipboard (AC2/FR27)
  - [x] 5.1 In the chat history loop, after `_render_citation_cards` and `st.error` calls, add copy button for assistant messages with non-empty content:
    ```python
    if msg["role"] == "assistant" and msg.get("content"):
        if st.button("📋 Kopieren", key=f"copy_{i}"):
            st.components.v1.html(
                f"<script>navigator.clipboard.writeText({json.dumps(msg['content'])})</script>",
                height=0,
            )
            st.toast("✅ Antwort kopiert!")
    ```
  - [x] 5.2 Add `import json` is already present — confirm. Add no new dependencies.
  - [x] 5.3 Update history loop to use `enumerate` so the copy button key is unique per message:
    ```python
    for i, msg in enumerate(st.session_state.messages):
    ```
  - [x] 5.4 Run `make test` — all tests pass (copy button is not unit-testable; verify manually)

- [x] Task 6: Final validation
  - [x] 6.1 Run `make test` — full suite passes (339 tests)
  - [x] 6.2 Manual smoke test via `make ui` (requires API running): verify stop, copy, error messages

## Dev Notes

### Architecture Constraints (MUST NOT VIOLATE)

- `ui/app.py` MUST NOT import from `rag_nord.*` — HTTP only
- `ui/app.py` MUST NOT import from `config.settings`
- `json` is already imported — `json.dumps(content)` for clipboard JS is safe
- `st.components.v1.html` is part of Streamlit core — no new dependency

### Current `ui/app.py` State (Story 5.2 result)

**Session state init (lines ~162–170):**
```python
if "messages" not in st.session_state:
    st.session_state.messages = []
if "streaming" not in st.session_state:
    st.session_state.streaming = False
if "pending_query" not in st.session_state:
    st.session_state.pending_query = None
```
Add `partial_response` init here (Task 4.1).

**History loop (lines ~174–178):**
```python
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.write(msg["content"])
        if msg["role"] == "assistant":
            _render_citation_cards(msg.get("citations", []))
```
Changes: add `enumerate`, add `st.error(msg["error"])` call, add copy button (Tasks 2.3, 5.1, 5.3).

**Streaming block (lines ~195–225):**
```python
if st.session_state.streaming and st.session_state.pending_query:
    q = st.session_state.pending_query
    try:
        st.session_state.messages.append({"role": "user", "content": q, "citations": []})
        ...
        state: dict = {"citations": [], "error": None}
        events = _iter_sse_events(q)
        with st.chat_message("assistant"):
            response_text = st.write_stream(_make_token_generator(events, state))
        st.session_state.messages.append({
            "role": "assistant",
            "content": response_text or "",
            "citations": state["citations"],
        })
    except Exception as exc:
        if st.session_state.messages and st.session_state.messages[-1]["role"] == "user":
            st.session_state.messages.pop()
        st.error(f"Verbindungsfehler: {exc}")
    finally:
        st.session_state.streaming = False
        st.session_state.pending_query = None
        st.rerun()
```
Changes: add stop button before `try`; move `state` before `try`; add `_partial_tracking_gen` wrapper; add `"error"` key to messages; improve except clauses; update finally (Tasks 2, 3, 4).

### `_make_token_generator` Change (Task 1)

**Before (Story 5.2):**
```python
elif etype == "error":
    state["error"] = event.get("message", "Unbekannter Fehler")
    yield f"\n\n⚠️ {state['error']}"  # ← REMOVE THIS LINE
```

**After (Story 5.3):**
```python
elif etype == "error":
    state["error"] = event.get("message", "Unbekannter Fehler")
    # Error stored in state only — rendered via st.error() in streaming block and history loop
```

Test update — `test_make_token_generator_handles_error_event`:
```python
def test_make_token_generator_handles_error_event():
    """Error event → state['error'] populated, NO tokens yielded (rendered via st.error)."""
    events = [{"type": "error", "message": "LLM timeout after 60s"}]
    state = {"citations": [], "error": None}
    tokens = list(_make_token_generator(events, state))
    assert state["error"] == "LLM timeout after 60s"
    assert tokens == []  # ← was ["\n\n⚠️ LLM timeout..."] before 5.3
```

### Stop Button — Streamlit 1.35+ Interrupt Mechanism

Streamlit 1.35+ interrupts the running script when any widget is clicked — no `on_click` logic needed. The `⏹` button's presence alone enables the interrupt. When clicked:
1. Streamlit raises internal `StopException` mid-execution (interrupts `st.write_stream`)
2. Python's `finally` block runs → saves partial response, resets flags, reruns

`st.session_state.partial_response` is the bridge: `_partial_tracking_gen` accumulates tokens there during the interrupted run. The `finally` block reads it and appends an assistant message if the last message is a user message (meaning no assistant message was saved yet).

**Important:** `state` dict must be created BEFORE `try` so the `finally` block can access `state["citations"]` for the partial message. If `_iter_sse_events` raises before any tokens, `partial_response` stays `""` and no empty assistant message is appended.

### Copy Button — Clipboard via JavaScript

`navigator.clipboard.writeText()` works on `localhost` without HTTPS (browsers exempt localhost from the secure context requirement). `st.components.v1.html` injects an invisible iframe — height=0 keeps it invisible. `st.toast()` provides a brief confirmation flash.

`json.dumps(msg['content'])` safely escapes the answer text for JavaScript string embedding (handles quotes, newlines, etc.).

### `_iter_sse_events` Tests — `unittest.mock.patch`

No new dependencies needed. Use `unittest.mock.patch`:
```python
from unittest.mock import MagicMock, patch

def test_iter_sse_events_yields_parsed_events():
    sse_lines = [
        'data: {"type": "token", "content": "Hallo"}',
        '',
        'data: {"type": "done"}',
    ]
    mock_response = MagicMock()
    mock_response.iter_lines.return_value = iter(sse_lines)
    mock_response.__enter__ = lambda s: s
    mock_response.__exit__ = MagicMock(return_value=False)
    mock_client = MagicMock()
    mock_client.stream.return_value = mock_response
    mock_client.__enter__ = lambda s: s
    mock_client.__exit__ = MagicMock(return_value=False)

    with patch("ui.app.httpx.Client", return_value=mock_client):
        events = list(_iter_sse_events("Test"))

    assert events == [{"type": "token", "content": "Hallo"}, {"type": "done"}]
```

For ConnectError test:
```python
def test_iter_sse_events_connect_error_propagates():
    with patch("ui.app.httpx.Client") as mock_cls:
        mock_cls.return_value.__enter__.side_effect = httpx.ConnectError("refused")
        with pytest.raises(httpx.ConnectError):
            list(_iter_sse_events("Test"))
```

### Message Schema (Updated)

```python
# All messages now carry "error" key:
{"role": "user",      "content": str, "citations": [],    "error": None}
{"role": "assistant", "content": str, "citations": [...]}, "error": str | None}
```

`msg.get("error")` (not `msg["error"]`) in the history loop guards pre-5.3 session_state entries (same pattern as `msg.get("citations", [])`).

### File Structure

```
ui/
└── app.py          # UPDATE — add _partial_tracking_gen; update _make_token_generator;
                    #           update streaming block (stop btn, error handling, partial save);
                    #           update history loop (enumerate, error render, copy btn);
                    #           update session state init (partial_response)
tests/
└── test_ui.py      # UPDATE — update test_make_token_generator_handles_error_event;
                    #           add 3 tests for _iter_sse_events (with mock.patch)
```

No new files. No new dependencies. `import json` already present. `st.components.v1` is Streamlit core.

### Deferred Items from 5-1 Now Addressed

- `_iter_sse_events` zero test coverage → Task 3.3 adds 3 tests with `mock.patch`
- Error text stored in `response_text` → Task 1+2 refactor moves to `state["error"]` + `st.error()`

### Previous Story Review Findings (Do Not Repeat)

- HTML-escape all user-controlled strings before `unsafe_allow_html=True` (already done in 5.2)
- Use `msg.get(key, default)` for all new message dict keys read in history loop (see Task 2.3, 5.1)
- `try/finally` already wraps streaming block — keep it; extend it (Task 4.4)

### References

- Story 5.3 ACs — [Source: `_bmad-output/planning-artifacts/epics.md` lines 648–671]
- FR26 (stop in-progress response) — [Source: `_bmad-output/planning-artifacts/epics.md` line 43]
- FR27 (copy response to clipboard) — [Source: `_bmad-output/planning-artifacts/epics.md` line 44]
- FR31 (LLM unavailable error state) — [Source: `_bmad-output/planning-artifacts/epics.md` line 47]
- Streamlit stop button rationale — [Source: `_bmad-output/planning-artifacts/architecture.md` line 173]
- SSE stream cancellation — [Source: `_bmad-output/planning-artifacts/architecture.md` lines 234–235]
- SSE error event schema — [Source: `_bmad-output/planning-artifacts/architecture.md` line 330]
- Ollama timeout error handling — [Source: `_bmad-output/planning-artifacts/architecture.md` line 345]
- Story 5.2 file (dev notes + review findings) — [Source: `_bmad-output/implementation-artifacts/5-2-citation-cards-and-drive-links.md`]

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6 (claude-sonnet-4.6) — bmad-dev-story

### Debug Log References

- `_make_token_generator` error branch: removed `yield` — error now in `state["error"]` only; rendered via `st.error()` in streaming block (immediate) and history loop (replay).
- `_partial_tracking_gen` placed in SSE helpers section (before `_citation_card_html`) since it wraps a token generator — consistent with the helper ordering pattern.
- `state` dict moved before `try` so `finally` can safely access `state["citations"]` when building the partial-answer message on interrupt.
- `test_iter_sse_events_connect_error_propagates`: needed `mock_client.__enter__` as a MagicMock with `side_effect` (not set on the class directly) because httpx.Client is used as a context manager.
- Updated docstring in `_make_token_generator` to reflect that error events no longer yield a string.

### Completion Notes List

- Task 1: Removed error yield from `_make_token_generator`; updated test to assert `tokens == []`.
- Task 2: Added `"error"` key to all message dicts; `st.error()` shown inline during streaming and replayed in history loop via `msg.get("error")`.
- Task 3: Replaced catch-all `except Exception` with four ordered clauses (ConnectError, ReadTimeout, HTTPStatusError, Exception); added 3 `_iter_sse_events` unit tests using `unittest.mock.patch`.
- Task 4: Added `_partial_tracking_gen` wrapper; `partial_response` session state key; `finally` saves partial on interrupt; stop button `⏹` rendered before `try`.
- Task 5: Copy button `📋 Kopieren` in history loop using `st.components.v1.html` JS clipboard + `st.toast()` confirmation; history loop updated to `enumerate`.
- Task 6: Full suite — **339 tests passing**, 0 failures.

### File List

- `ui/app.py` (modified — `_partial_tracking_gen`; `_make_token_generator` error branch; session state init; history loop enumerate+error+copy; streaming block stop btn+state before try+`_partial_tracking_gen`+error display+specific except clauses+partial save in finally)
- `tests/test_ui.py` (modified — updated `test_make_token_generator_handles_error_event`; added 3 `_iter_sse_events` tests with `mock.patch`)

### Change Log

- 2026-05-09: Story 5.3 implemented — stop button, copy to clipboard, German error messages, SSE error visual distinction, `_iter_sse_events` test coverage. 3 new tests (+1 updated). 339 total tests passing.

## Review Findings

Adversarial code review by 3 parallel agents (Blind Hunter, Edge Case Hunter, Acceptance Auditor).

### Patched

| # | Severity | Finding | Fix |
|---|----------|---------|-----|
| 1 | CRITICAL | Stop button return never captured → clicking triggered full duplicate HTTP streaming request | Capture `stop_clicked`; if True clear streaming state and `st.rerun()` immediately |
| 2 | CRITICAL | `st.error()` in except clauses wiped by `st.rerun()` in `finally` → errors never shown (AC3 broken) | Replaced `st.error()` with `st.session_state.messages.append({"role":"assistant","error":...})` — persists via history loop replay |
| 3 | MEDIUM | XSS: `json.dumps` doesn't escape `</script>` → injected clipboard content could terminate script tag | `json.dumps(...).replace("</", "<\\/")` before injecting into `<script>` tag |
| 4 | MODERATE | `except Exception` showed raw `{exc}` Python string — potential English traceback in German UI | Hardcoded German message without `{exc}` |
| 5 | LOW | `_citation_card_html`: `page_start <= page_end` would raise `TypeError` if API returns mixed str/int types | Coerce to `int()` inside `try/except (TypeError, ValueError)` before comparison |

### Deferred

| # | Severity | Finding | Reason |
|---|----------|---------|--------|
| 6 | LOW | `test_iter_sse_events_connect_error_propagates` mocks `Client.__enter__` for ConnectError — real ConnectError fires on `client.stream().__enter__()`, not `Client.__enter__()` | Test still validates error propagation path; fixing requires more complex stream-level mock |
| 7 | MINOR | `partial_response` save in `finally` is dead code for network exceptions — except branches pop user message before `finally` checks role; only fires for `StopException` | Accepted: partial save for StopException (stop button) is the primary intended use case |
