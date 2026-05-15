# Story 6.5: Context Slider & History Wiring

Status: done

## Story

As a **librarian**,
I want a sidebar slider that controls how many previous messages are included when I send a new query,
So that I can tune how much context the system uses — from fully stateless (0) to deep multi-turn (up to 10).

## Acceptance Criteria

1. **AC1:** Given the sidebar is visible, When I look below the conversation list, Then a slider labelled "Kontext: N vorherige Nachrichten" is shown with range 0–10 and a default of `settings.UI_CONTEXT_WINDOW_DEFAULT` (default: 3); the current value N is displayed in the label.

2. **AC2:** Given I set the slider to N > 0 and submit a query, When the API request is assembled, Then the last N messages from the active conversation (alternating user/assistant turns, most recent last) are included as `history` in the `POST /api/query` body.

3. **AC3:** Given I set the slider to 0 and submit a query, When the API request is assembled, Then `history` is an empty list `[]`; the query is fully stateless — no rewriting, no LLM history.

4. **AC4:** Given the active conversation has fewer messages than N, When the API request is assembled, Then all available messages are included (no error, no padding).

5. **AC5:** Given a response completes successfully, When the assistant message is saved to SQLite, Then `store.append_message()` is called for both the user turn and the assistant turn with their respective content and citations. (Note: this is already done in 6-4 — just verify it's preserved.)

6. **AC6:** Given the app is reloaded or the conversation is switched, When the slider value is read, Then it resets to `settings.UI_CONTEXT_WINDOW_DEFAULT` — slider position is not persisted across page loads or conversation switches.

7. **AC7:** `settings.py` gains `UI_CONTEXT_WINDOW_DEFAULT: int = 3` with `.env.example` entry (default commented out).

## Tasks / Subtasks

- [x] Task 1: Add `UI_CONTEXT_WINDOW_DEFAULT` to settings (AC: 7)
  - [x] Add `UI_CONTEXT_WINDOW_DEFAULT: int = 3` to `config/settings.py` Web UI section, after `UI_PAGE_TITLE`
  - [x] Add `#UI_CONTEXT_WINDOW_DEFAULT=3` commented entry to `.env.example` Web UI section

- [x] Task 2: Add `_build_history()` helper to `ui/app.py` (AC: 2, 3, 4)
  - [x] Add pure function `_build_history(messages: list[dict], n: int) -> list[dict]` after `_delete_conversation`
  - [x] Returns `[]` if `n <= 0` or messages empty
  - [x] Returns last `n` messages (or all if fewer than n) as `[{"role": ..., "content": ...}]` dicts (strip UI-only keys)

- [x] Task 3: Update `_iter_sse_events` to accept and forward `history` (AC: 2, 3)
  - [x] Change signature to `_iter_sse_events(query_text: str, history: list[dict] | None = None)`
  - [x] Change POST body from `{"query": query_text}` to `{"query": query_text, "history": history or []}`

- [x] Task 4: Add slider to sidebar and initialize session state (AC: 1, 6)
  - [x] In session state init block, add: `if "context_window_n" not in st.session_state: st.session_state.context_window_n = settings.UI_CONTEXT_WINDOW_DEFAULT`
  - [x] After the conversation-list for-loop in `with st.sidebar:`, add `st.divider()` and `st.slider(f"Kontext: {n} vorherige Nachrichten", ...)` with `key="context_window_n"`, range 0–10
  - [x] On conversation switch (sidebar click AND "➕ Neue Unterhaltung"): add `st.session_state.pop("context_window_n", None)` before `st.rerun()` to reset slider to default

- [x] Task 5: Wire history into streaming call (AC: 2, 3, 4)
  - [x] Capture `history = _build_history(st.session_state.messages, context_n)` BEFORE the `try` block (before user message is appended) — `context_n` comes from the sidebar slider
  - [x] Change `events = _iter_sse_events(q)` to `events = _iter_sse_events(q, history)`

- [x] Task 6: Tests in `tests/test_ui.py` and `tests/test_settings.py` (AC: 1–4, 6, 7)
  - [x] Import `_build_history` from `ui.app`
  - [x] Add `class TestBuildHistory` with 7 tests: empty messages, n=0, n<0, n>len, n<len (last N), strips UI-only keys, n==len
  - [x] Add `test_iter_sse_events_sends_history_in_request` verifying POST body includes `history` key
  - [x] Add `test_iter_sse_events_empty_history_by_default` verifying default empty history
  - [x] Add `assert s.UI_CONTEXT_WINDOW_DEFAULT == 3` to `tests/test_settings.py::TestDefaults::test_all_defaults_correct`

## Dev Notes

### Architecture Constraints (must follow)
- `ui/app.py` communicates with `api/app.py` via HTTP only for queries. The ONE allowed internal import is `rag_nord.metadata.store` (data layer). All other `rag_nord.*` imports are prohibited.
- Never use `os.environ` directly — all config via `from config.settings import settings`.
- No `pytest-mock` / `mocker` — use `unittest.mock.patch` context managers only.

### API Contract (READ ONLY — already implemented in 6-2)
```
POST /api/query
Body: {"query": "...", "history": [{"role": "user"|"assistant", "content": "..."}, ...]}
```
- `history` is optional (defaults to `[]`)
- The API's `HistoryMessage` model: `role: Literal["user", "assistant"]`, `content: str`
- History is used by the rewriter (story 6-3) and the generator (story 6-2)

### Slider Behavior Detail
The slider key `"context_window_n"` in Streamlit session state:
- Initialized to `settings.UI_CONTEXT_WINDOW_DEFAULT` on first use per session (via the `if not in st.session_state` guard)
- Fresh page load = new Streamlit session = key not in state = defaults applied ✓
- Conversation switch: explicitly `st.session_state.pop("context_window_n", None)` before `st.rerun()` resets to default ✓
- Streamlit `st.slider` with `key="context_window_n"` reads from/writes to `st.session_state.context_window_n` automatically

The dynamic label pattern:
```python
# In sidebar, after conversation list:
st.divider()
n = st.session_state.context_window_n  # read current value for label
context_n = st.slider(
    f"Kontext: {n} vorherige Nachrichten",
    min_value=0,
    max_value=10,
    key="context_window_n",
)
```
Note: label shows the value from the PREVIOUS rerun (one step behind). This is normal Streamlit behavior for key-bound widgets and is acceptable.

### History Capture Timing
`_build_history` must be called BEFORE the user message is appended in the `try` block.
Current code order in streaming block:
```python
state: dict = {...}
is_first_message = len(store.get_conversation_messages(...)) == 0
# <<< history = _build_history(st.session_state.messages, context_n) GOES HERE >>>
try:
    st.session_state.messages.append({"role": "user", ...})   # user msg appended inside try
    ...
    events = _iter_sse_events(q, history)  # uses history captured BEFORE append
```
This ensures history = the prior exchanges (not including the current query being sent).

### `_build_history` Design
```python
def _build_history(messages: list[dict], n: int) -> list[dict]:
    """Return the last n messages as API history dicts (role + content only).

    If n <= 0 or messages is empty, returns [].
    If len(messages) < n, returns all messages (no padding).
    Strips UI-only keys (citations, error, status_messages).
    """
    if n <= 0:
        return []
    tail = messages[-n:]
    return [{"role": m["role"], "content": m["content"]} for m in tail]
```

### `_iter_sse_events` Updated Signature
```python
def _iter_sse_events(query_text: str, history: list[dict] | None = None) -> Generator[dict, None, None]:
    ...
    with client.stream("POST", QUERY_ENDPOINT, json={"query": query_text, "history": history or []}) as response:
```
The `| None = None` default ensures existing call sites (tests etc.) don't break.

### Test Patterns from Existing Tests (follow these exactly)
```python
_STORE = "rag_nord.metadata.store"  # already defined at top of test file
_UI_APP = "ui.app"  # for patching httpx

# Existing iter_sse test pattern (from test_ui.py):
def test_iter_sse_events_yields_parsed_events():
    mock_response = MagicMock()
    mock_response.iter_lines.return_value = [
        'data: {"type": "token", "content": "Die"}',
        'data: {"type": "done"}',
    ]
    mock_response.__enter__ = MagicMock(return_value=mock_response)
    mock_response.__exit__ = MagicMock(return_value=False)
    mock_client = MagicMock()
    mock_client.stream.return_value = mock_response
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    with patch("ui.app.httpx.Client", return_value=mock_client):
        result = list(_iter_sse_events("test query"))
    assert {"type": "token", "content": "Die"} in result
```

For the new history test:
```python
def test_iter_sse_events_sends_history_in_request():
    mock_response = MagicMock()
    mock_response.iter_lines.return_value = ['data: {"type": "done"}']
    mock_response.__enter__ = MagicMock(return_value=mock_response)
    mock_response.__exit__ = MagicMock(return_value=False)
    mock_client = MagicMock()
    mock_client.stream.return_value = mock_response
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    history = [{"role": "user", "content": "Vorherige Frage"}]
    with patch("ui.app.httpx.Client", return_value=mock_client):
        list(_iter_sse_events("neue Frage", history))
    mock_client.stream.assert_called_once_with(
        "POST",
        "http://localhost:8000/api/query",
        json={"query": "neue Frage", "history": history},
    )
```

### Settings Test — `test_all_defaults_correct` Update Required
`tests/test_settings.py` has a `TestDefaults.test_all_defaults_correct` test. After adding `UI_CONTEXT_WINDOW_DEFAULT`, add this assertion to that test:
```python
assert s.UI_CONTEXT_WINDOW_DEFAULT == 3
```
The test currently ends with `assert s.UI_PAGE_TITLE == "Rag Nord — LARP Wissenssuche"` — add the new assert directly after it.

### Previous Story Learnings (from 6-4 review)
- `is_first_message` must use DB state, not session state (already fixed in 6-4 patches)
- All test mocking uses `unittest.mock.patch` — no `pytest-mock`
- The `_STORE = "rag_nord.metadata.store"` constant is used in all store mock patches
- When adding new helper functions to `ui/app.py`, add them in the "Store / conversation helpers" section (after `_delete_conversation`)

## File List (expected changes)
- `config/settings.py` — add `UI_CONTEXT_WINDOW_DEFAULT: int = 3`
- `.env.example` — add commented `#UI_CONTEXT_WINDOW_DEFAULT=3`
- `ui/app.py` — add `_build_history()`, update `_iter_sse_events`, add slider, wire history
- `tests/test_ui.py` — add `TestBuildHistory` class + `test_iter_sse_events_sends_history_in_request`
- `tests/test_settings.py` — add `assert s.UI_CONTEXT_WINDOW_DEFAULT == 3` to `test_all_defaults_correct`

### Review Findings

- [x] [Review][Patch] P1: Add `Field(ge=0, le=10)` to `UI_CONTEXT_WINDOW_DEFAULT` — field has no range validator; setting `UI_CONTEXT_WINDOW_DEFAULT=11` in `.env` initialises `context_window_n=11`, causing Streamlit to raise `StreamlitAPIException: Slider value 11 is out of range [0, 10]` and crash the app on every load. [config/settings.py:56]
- [x] [Review][Patch] P2: Pop `context_window_n` on active-conversation deletion — `confirm_delete` branch sets a new active id and reruns but never pops `context_window_n`; slider does not reset to default after deleting the active conversation, violating AC6. [ui/app.py: confirm-delete branch]
- [x] [Review][Patch] P3: Filter error turns from `_build_history` — all four `except` handlers append `{"role": "assistant", "content": "", "error": "..."}` messages to session state; `_build_history` includes these empty-content turns in API history, producing phantom empty assistant turns that confuse the rewriter and LLM. Filter with `if not m.get("error")`. [ui/app.py:88]
- [x] [Review][Patch] P4: Add role guard in `_build_history` — `m["role"]` is forwarded to the API without validation; `HistoryMessage` accepts only `Literal["user", "assistant"]` and returns HTTP 422 on any other value (e.g. from DB corruption or future roles). Filter with `if m["role"] in ("user", "assistant")`. [ui/app.py:88]
- [x] [Review][Defer] D1: No content-length cap on history payload — `context_n=10` with long assistant responses could produce a very large POST body and trigger a write-timeout or server 413. Acceptable for single-user LARP deployment; revisit if response lengths grow significantly. [ui/app.py:392] — deferred, low-risk for single-user deployment

### Debug Log
| Task | Issue | Resolution |
|------|-------|------------|

### Completion Notes
All 6 tasks implemented. 447 tests passing (9 new), 1 pre-existing failure unchanged (local .env overrides `OLLAMA_REQUEST_TIMEOUT` and `UI_PAGE_TITLE`).

- `UI_CONTEXT_WINDOW_DEFAULT: int = 3` added to `config/settings.py` and `.env.example`
- `_build_history()` pure helper added after `_delete_conversation` in `ui/app.py`
- `_iter_sse_events` updated to accept optional `history` parameter (backwards compatible)
- Slider rendered in sidebar below conversation list with dynamic label showing current N
- `context_window_n` reset via `pop()` on new conversation and conversation switch
- History captured before user message appended in streaming try block
- 7 `TestBuildHistory` tests + 2 `_iter_sse_events` history tests added
- `test_settings.py::test_all_defaults_correct` updated to assert `UI_CONTEXT_WINDOW_DEFAULT == 3`

### Change Log
- Added `UI_CONTEXT_WINDOW_DEFAULT: int = 3` to `config/settings.py` (2026-05-15)
- Added `#UI_CONTEXT_WINDOW_DEFAULT=3` to `.env.example` (2026-05-15)
- Added `_build_history()` to `ui/app.py` (2026-05-15)
- Updated `_iter_sse_events()` signature with optional `history` param; POST body now always includes `history` key (2026-05-15)
- Added context slider to sidebar with session state reset on conversation switch (2026-05-15)
- Wired `_build_history` + history into streaming call (2026-05-15)
- Added 9 new tests to `tests/test_ui.py` and updated `tests/test_settings.py` (2026-05-15)
