---
title: 'Chat History Persistence Across Restarts'
type: 'feature'
created: '2026-05-15'
status: 'done'
baseline_commit: '890869cd84a2336f8999982d0166ba98c3737a6e'
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Chat history lives only in `st.session_state` — a page refresh or `make ui` restart wipes all previous questions and answers, forcing the librarian to re-ask anything they want to reference.

**Approach:** On session init, load messages from `data/chat_history.json` if it exists (fall back to `[]` on missing or corrupt file). After every completed interaction, save `st.session_state.messages` to the same file using an atomic write (write to `.tmp`, then `rename()`). Two pure helper functions — `_load_history()` and `_save_history()` — are extracted and unit-tested.

## Boundaries & Constraints

**Always:**
- HTTP-only architecture: `ui/app.py` never imports `rag_nord.*` directly.
- All user-visible text stays in German.
- `finally` block must always reset `streaming=False`, `pending_query=None`, and call `st.rerun()`.
- Save happens in `finally` only — never mid-stream. A crash during streaming drops the in-flight exchange; all prior history is safe.
- Atomic write: write to `data/chat_history.json.tmp`, then `Path.rename()` over the real file.

**Ask First:**
- If a history size cap is wanted (e.g. last N exchanges). Default: uncapped.

**Never:**
- Import `config.settings` or any `rag_nord.*` in `ui/app.py`.
- Write to or read from `data/metadata.db` (corpus DB) — separate file only.
- Add server-side changes — this spec is UI-only.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Fresh start, no history file | `data/chat_history.json` absent | Empty chat, no error | `FileNotFoundError` → `[]` |
| Restart with history | File present and valid | History restored and rendered | — |
| Corrupt / truncated JSON | File present, invalid JSON | Empty chat, no error | `JSONDecodeError` → `[]` |
| Completed interaction | `finally` runs after streaming | File written atomically; tmp file gone | Exceptions from write propagate as-is (disk full etc.) |

</frozen-after-approval>

## Code Map

- `ui/app.py` — all changes here
  - `_load_history()` — new helper: reads `data/chat_history.json`, returns `list[dict]`, swallows `FileNotFoundError` and `JSONDecodeError`
  - `_save_history(messages)` — new helper: atomic write to `data/chat_history.json` via `.tmp` + `rename()`
  - Session state init block (line ~186) — replace `[]` with `_load_history()` for `messages` key
  - `finally` block (line ~311) — call `_save_history(st.session_state.messages)` before `st.rerun()`
- `tests/test_ui.py` — add tests for `_load_history` and `_save_history`

## Tasks & Acceptance

**Execution:**

- [ ] `ui/app.py` — Add `HISTORY_FILE = Path("data/chat_history.json")` constant near the top config block. Add `from pathlib import Path` if not already imported.

- [ ] `ui/app.py` — Add `_load_history() -> list[dict]` helper: `try: return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))` / `except (FileNotFoundError, json.JSONDecodeError): return []`.

- [ ] `ui/app.py` — Add `_save_history(messages: list[dict]) -> None` helper: write `json.dumps(messages, ensure_ascii=False, indent=2)` to `HISTORY_FILE.with_suffix(".json.tmp")`, then call `.rename(HISTORY_FILE)`.

- [ ] `ui/app.py` — In the session state init block, change `st.session_state.messages = []` to `st.session_state.messages = _load_history()`.

- [ ] `ui/app.py` — In the `finally` block, add `_save_history(st.session_state.messages)` immediately before `st.session_state.streaming = False`.

- [ ] `tests/test_ui.py` — Update the import line to include `_load_history, _save_history`. Add `test_load_history_missing_file`, `test_load_history_corrupt_json`, `test_load_history_valid`, `test_save_history_atomic` (verifies file written, tmp gone, content round-trips).

**Acceptance Criteria:**

- Given no `data/chat_history.json` exists, when the UI starts, then the chat is empty and no error is shown.
- Given a valid history file exists, when the UI starts, then prior messages are visible in the chat.
- Given a corrupt history file exists, when the UI starts, then the chat is empty and no error is shown.
- Given a query completes, when `finally` runs, then `data/chat_history.json` exists and `data/chat_history.json.tmp` does not.
- Given `make test` is run, then all tests pass.

## Verification

**Commands:**
- `make test` — expected: all tests pass

**Manual checks:**
- Submit a query, then run `make ui` again — prior messages must appear on reload.
- Delete `data/chat_history.json`, restart — must start fresh with no error.
