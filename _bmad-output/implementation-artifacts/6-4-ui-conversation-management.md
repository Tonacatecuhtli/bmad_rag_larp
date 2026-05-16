# Story 6.4: UI Conversation Management

Status: done

## Story

As a **librarian**,
I want a sidebar showing my past conversations with options to start a new one, resume an old one, or delete one,
so that I can organise my research sessions and return to a previous topic without losing my work.

## Acceptance Criteria

1. **Given** the Streamlit app loads for the first time (no conversations in SQLite),
   **When** the page renders,
   **Then** a new conversation is automatically created via `store.create_conversation()` and becomes the active session; the sidebar shows it with the placeholder title "Neue Unterhaltung".

2. **Given** the sidebar is visible,
   **When** I look at it,
   **Then** a "➕ Neue Unterhaltung" button is visible at the top, followed by a list of past conversations each showing its title (or "Neue Unterhaltung" if `NULL`) and creation date, ordered newest first (by `updated_at DESC` — this is the order `store.list_conversations()` already returns).

3. **Given** I click "➕ Neue Unterhaltung",
   **When** the page reruns,
   **Then** a new conversation is created and becomes the active session; the chat area is empty; the old conversation remains in the sidebar with its messages intact.

4. **Given** I click a past conversation in the sidebar list,
   **When** the page reruns,
   **Then** that conversation becomes active; its full message history is loaded via `store.get_conversation_messages()` and displayed in the chat area in chronological order, including citation cards rendered via `_render_citation_cards()`.

5. **Given** a conversation has at least one user message and the first message is being saved,
   **When** the user turn is persisted,
   **Then** `store.update_conversation_title()` is called with the first 60 characters of the user message (`.strip()[:60]`); the sidebar title updates on the next rerun.

6. **Given** I click the delete icon (🗑️) next to a conversation,
   **When** the icon is clicked,
   **Then** an inline confirmation widget appears in the sidebar (use `st.session_state` flag per conversation id; render a `st.warning` + "Ja, löschen" button); deletion only executes after confirmation.

7. **Given** I confirm deletion of the **active** conversation,
   **When** `store.delete_conversation()` completes,
   **Then** a new empty conversation is created and activated automatically; the deleted conversation no longer appears in the sidebar.

8. **Given** I confirm deletion of a **non-active** conversation,
   **When** `store.delete_conversation()` completes,
   **Then** the active conversation and chat area are unchanged; the deleted entry disappears from the sidebar.

9. **Given** `data/chat_history.json` exists on first load,
   **When** `store.migrate_chat_history_json()` is called during session initialisation,
   **Then** the legacy messages are imported as "Importierte Unterhaltung" and the JSON file is renamed to `chat_history.json.migrated`; function is a no-op if the file does not exist (already implemented in 6-1).

## Tasks / Subtasks

- [x] Task 1: Replace JSON persistence with SQLite store in `ui/app.py` (AC: 1, 9)
  - [x] Add `from rag_nord.metadata import store` import (this is the one allowed internal import for the UI layer — it hits the data layer directly, not rag_nord.api)
  - [x] On app start: call `store.init_db()` then `store.migrate_chat_history_json()` (no-op if already migrated)
  - [x] Remove `_load_history()`, `_save_history()`, and the `HISTORY_FILE` constant (no longer needed)
  - [x] Remove the `import os` inside `_save_history` (was a local import)
  - [x] Initialise `st.session_state.active_conversation_id` on first load: call `store.list_conversations()` and use the first entry's `id` if any exist; else call `store.create_conversation()` and use the new id

- [x] Task 2: Build the sidebar (AC: 2, 3, 4, 6, 7, 8)
  - [x] Add `with st.sidebar:` block above the chat history render loop
  - [x] Render "➕ Neue Unterhaltung" button at the top; on click: `store.create_conversation()` → set `st.session_state.active_conversation_id` → clear `st.session_state.messages` → `st.rerun()`
  - [x] Call `store.list_conversations()` to get all conversations; iterate and render each as a row with:
    - A button with label = `title or "Neue Unterhaltung"` + creation date; on click: set active id, load messages via `store.get_conversation_messages()` (convert to UI message format), rerun
    - A 🗑️ delete button; on click: set `st.session_state[f"confirm_delete_{conv_id}"] = True`; rerun
    - If `st.session_state.get(f"confirm_delete_{conv_id}")`: render `st.warning("Unterhaltung löschen?")` + "Ja, löschen" button; on confirm: call `store.delete_conversation(conv_id)`; if `conv_id == active_id` create new active convo; clear confirm flag; rerun
  - [x] Highlight the active conversation visually (e.g. bold label or `st.markdown` with `**...**`)

- [x] Task 3: Replace in-memory `messages` loading with SQLite-backed loading (AC: 4)
  - [x] On session init (when `active_conversation_id` is first set): load `store.get_conversation_messages(active_conversation_id)` and convert to UI message format
  - [x] Message format mapping: SQLite row `{"role", "content", "citations", ...}` → UI dict `{"role": ..., "content": ..., "citations": ..., "error": None, "status_messages": []}`
  - [x] When switching conversations (Task 2 sidebar click): replace `st.session_state.messages` with fresh load from store

- [x] Task 4: Persist new messages to SQLite (AC: 5)
  - [x] After streaming completes successfully, call `store.append_message(active_conv_id, "user", q, citations=[])` for the user turn
  - [x] Call `store.append_message(active_conv_id, "assistant", response_text, citations=state["citations"])` for the assistant turn
  - [x] If this is the first user message in the conversation (i.e. `len(st.session_state.messages) == 0` before append): call `store.update_conversation_title(active_conv_id, q.strip()[:60])`
  - [x] Remove the old `_save_history()` call from the streaming `finally` block
  - [x] Keep `st.session_state.messages` in sync (append the two dicts) so the chat re-renders correctly without a full store reload

- [x] Task 5: Tests for new UI logic in `tests/test_ui.py` (AC: 1–9)
  - [x] Confirm `tests/test_ui.py` exists; if not create it
  - [x] Test: first load with empty store → `create_conversation()` called, `active_conversation_id` set
  - [x] Test: first load with existing conversations → first conversation from `list_conversations()` is used
  - [x] Test: "Neue Unterhaltung" action → new conv created, messages cleared
  - [x] Test: switching conversation → `get_conversation_messages()` called, messages replaced
  - [x] Test: title update on first message → `update_conversation_title()` called with `q.strip()[:60]`
  - [x] Test: title NOT updated on second+ message
  - [x] Test: delete active convo → new convo created and activated
  - [x] Test: delete non-active convo → active id unchanged
  - [x] Test: migration called on init, no-op on second call

## Dev Notes

### Architecture Constraints (must follow)
- `ui/app.py` communicates with `api/app.py` via HTTP only **for queries**. The ONE exception is the data layer: `ui/app.py` directly imports `rag_nord.metadata.store` to read/write conversation persistence. This is by design — the store is a shared local data layer, not a remote service. [Source: planning-artifacts/architecture.md — HTTP-only boundary applies to the query path]
- Never use `os.environ` directly — all config via `from config.settings import settings`. [Source: architecture.md]
- `store.init_db()` is idempotent — safe to call on every app start. [Source: 6-1-sqlite-conversation-store.md AC9]

### Current `ui/app.py` State (what this story changes)
The current file uses JSON file persistence (`data/chat_history.json`) via `_load_history()` / `_save_history()`. Story 6-4 **replaces** this entirely with SQLite via the store module. Key existing session state keys:
- `messages` — list of UI message dicts; **keep**, but now loaded from SQLite on init/switch
- `streaming` — bool; **keep unchanged**
- `pending_query` — str|None; **keep unchanged**
- `partial_response` — str; **keep unchanged**

New session state keys to add:
- `active_conversation_id` — str UUID of the current conversation
- `confirm_delete_{conv_id}` — bool flag per conversation (transient, per-session)

### Functions to Remove
- `_load_history()` — replaced by `store.get_conversation_messages()`
- `_save_history()` — replaced by `store.append_message()`
- `HISTORY_FILE` constant — no longer needed

### Store API (already implemented in 6-1, do not re-implement)
```python
from rag_nord.metadata import store

store.init_db()                                          # idempotent
store.migrate_chat_history_json()                       # no-op if no legacy file
store.create_conversation() -> str                       # returns UUID
store.list_conversations() -> list[dict]                 # [{id, title, created_at, updated_at}, ...] newest first
store.get_conversation_messages(conv_id) -> list[dict]   # [{id, conversation_id, role, content, citations: list, created_at}, ...]
store.append_message(conv_id, role, content, citations=None) -> str
store.update_conversation_title(conv_id, title) -> None
store.delete_conversation(conv_id) -> None               # CASCADE, no-op if not found
```

### Message Format Mapping
SQLite row → UI message dict:
```python
# store returns:
{"id": "...", "conversation_id": "...", "role": "user"|"assistant",
 "content": "...", "citations": [...],  "created_at": "..."}

# UI expects:
{"role": "user"|"assistant", "content": "...", "citations": [...],
 "error": None, "status_messages": []}
```
Discard `id`, `conversation_id`, `created_at` when converting. Always supply `error: None` and `status_messages: []` defaults.

### Sidebar Layout Pattern (Streamlit)
```python
with st.sidebar:
    st.header("Unterhaltungen")
    if st.button("➕ Neue Unterhaltung"):
        ...
    for conv in store.list_conversations():
        col1, col2 = st.columns([8, 1])
        with col1:
            label = conv["title"] or "Neue Unterhaltung"
            date_str = conv["created_at"][:10]  # "YYYY-MM-DD"
            is_active = conv["id"] == st.session_state.active_conversation_id
            display = f"**{label}**\n{date_str}" if is_active else f"{label}\n{date_str}"
            if st.button(display, key=f"conv_{conv['id']}"):
                ...
        with col2:
            if st.button("🗑️", key=f"del_{conv['id']}"):
                st.session_state[f"confirm_delete_{conv['id']}"] = True
                st.rerun()
        if st.session_state.get(f"confirm_delete_{conv['id']}"):
            st.warning("Unterhaltung löschen?")
            if st.button("Ja, löschen", key=f"confirm_{conv['id']}"):
                ...
```

### Title Update Logic
Only update title on the **first** message of the conversation. Use the pre-append length:
```python
is_first_message = len(st.session_state.messages) == 0
# ... after successful streaming ...
store.append_message(active_id, "user", q, citations=[])
if is_first_message:
    store.update_conversation_title(active_id, q.strip()[:60])
store.append_message(active_id, "assistant", response_text, citations=state["citations"])
```

### Testing Approach
- `tests/test_ui.py` must mock `rag_nord.metadata.store` functions using `unittest.mock.patch`
- No `pytest-mock` / `mocker` — use `unittest.mock.patch` context managers (same pattern as test_rewriter.py)
- Do NOT call `streamlit` directly in tests — test the helper functions and logic functions, not the Streamlit rendering
- If logic is complex enough to need isolation, extract small pure functions (e.g. `_to_ui_messages(rows: list[dict]) -> list[dict]`)
- Existing test patterns: `tests/test_store.py` for store; `tests/test_api.py` for API patterns

### No-Regression Checklist
The following must still work after this story:
- Stop button during streaming (uses `st.session_state.streaming`)
- Copy button on assistant messages (uses `msg["content"]`)
- Citation cards render (uses `msg["citations"]` and `_render_citation_cards()`)
- Error display on assistant messages (uses `msg["error"]`)
- Status messages display (uses `msg["status_messages"]`)
- `st.chat_input` disabled while streaming
- All error handlers in the streaming block (httpx errors → German user messages)

### Learnings from Story 6-3 (apply here)
- No `pytest-mock` in this project — all patching via `unittest.mock.patch`
- `AsyncMock` for async functions; regular `MagicMock` for sync
- `structlog.testing.capture_logs()` available for log assertions if needed
- Keep imports of `rag_nord.*` out of UI layer **except** `rag_nord.metadata.store` (data layer exception)

### Project Structure Notes
- `ui/app.py` — UPDATE (primary file for this story)
- `rag_nord/metadata/store.py` — READ ONLY (all functions already implemented in 6-1)
- `tests/test_ui.py` — CREATE (new test file)
- No API changes required in this story (history wiring to API is story 6-5)

### References
- [Source: planning-artifacts/epics.md — Story 6-4 AC block, lines 819–858]
- [Source: planning-artifacts/epics.md — Story 6-5 preview for context slider, lines 859–892]
- [Source: planning-artifacts/prd.md — FR40–FR44 multi-turn/session requirements]
- [Source: planning-artifacts/architecture.md — Streamlit UI patterns, HTTP-only boundary]
- [Source: implementation-artifacts/6-1-sqlite-conversation-store.md — store API contract]
- [Source: ui/app.py — current session_state keys, message format, streaming block]
- [Source: rag_nord/metadata/store.py — exact function signatures, lines 291–395]

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6

### Completion Notes List

- Replaced JSON file persistence (`_load_history`/`_save_history`) with SQLite via `rag_nord.metadata.store` (all CRUD from 6-1)
- Added `_to_ui_messages()`, `_get_or_create_initial_conversation()`, `_persist_exchange()`, `_delete_conversation()` — all pure/testable helpers
- Sidebar with "➕ Neue Unterhaltung" button, conversation list (newest first), bold highlight for active, 🗑️ delete with inline `st.warning` confirmation
- `store.init_db()` + `store.migrate_chat_history_json()` called on every app start (both idempotent/no-op)
- `is_first_message` captured before user message is appended to correctly trigger title update only on first turn
- Tests updated in `tests/test_ui.py`: removed 5 old `_load_history`/`_save_history` tests; added 4 new test classes covering all helper functions (26 new tests)
- 438 tests passing, 1 pre-existing failure (`test_settings.py` — local `.env` overrides)

### File List

- `ui/app.py` (UPDATE)
- `tests/test_ui.py` (UPDATE)

### Review Findings

- [x] [Review][Patch] P1: Persist user message in except branches — `_persist_exchange` is only called on the happy path; all four `except` blocks (ConnectError, ReadTimeout, HTTPStatusError, Exception) append user+error messages to session_state but never write them to SQLite. After page reload both messages vanish — regression vs old `_save_history` in `finally`. [ui/app.py:391-437]
- [x] [Review][Patch] P2: Persist partial streaming response in `finally` block — the `finally` block detects a dangling user message after stop/crash and appends a partial assistant message to session_state but never calls `_persist_exchange`. Messages are lost on reload. [ui/app.py:442-453]
- [x] [Review][Patch] P3: Fix `is_first_message` — computed as `len(st.session_state.messages) == 0` before the try block; if an error occurs on the very first send, session_state accumulates messages while the DB stays empty. Next genuine send computes `False`, so `update_conversation_title` is never called. Should be derived from DB state (e.g., check `store.get_conversation_messages` count), not session_state. [ui/app.py:362]
- [x] [Review][Patch] P4: Add Cancel button to delete confirmation and guard stale flags — `confirm_delete_{conv_id}` is set on 🗑️ click and only cleared on confirmed deletion; there is no cancel path, so the warning re-renders indefinitely. Add an "Abbrechen" button that deletes the key. [ui/app.py:286-299]
- [x] [Review][Patch] P5: Handle malformed JSON and missing keys in `migrate_chat_history_json` — `json.loads()` on malformed JSON raises `JSONDecodeError` (not caught) and bare dict subscripts on entries missing `role`/`content` raise `KeyError` before the file is renamed; both result in an infinite crash loop on every app start. Wrap the body in try/except and rename/skip the file on any parse error. [rag_nord/metadata/store.py:388-417]
- [x] [Review][Patch] P6: Show `updated_at` instead of `created_at` in sidebar — `date_str = conv["created_at"][:10]` shows creation date while the list is ordered by `updated_at DESC`; a recently-active old conversation appears at the top but shows a stale date, misleading the librarian. [ui/app.py: sidebar loop]
- [x] [Review][Defer] D1: `migrate_chat_history_json()` called on every Streamlit rerun — current impl is safe (early-exits when file absent) but a backup restore of `chat_history.json` would silently re-run migration and create a duplicate conversation. Low probability in this single-user LARP context; acceptable for now. [ui/app.py:241] — deferred, low-risk for single-user deployment
- [x] [Review][Defer] D2: Markdown rendering of user-supplied title in `st.button` label — crafted first message could visually spoof adjacent controls. No real attack surface in a single-user local app; user controls their own titles. [ui/app.py: sidebar loop] — deferred, no meaningful attack surface in deployment context
