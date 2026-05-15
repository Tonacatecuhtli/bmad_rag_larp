---
title: 'Stop Button & 503 Error Recovery'
type: 'bugfix'
created: '2026-05-15'
status: 'done'
baseline_commit: '1c53e6863a237ea5e674bf5228e71b91fda5388a'
context: []
---

<frozen-after-approval reason="human-owned intent — renegotiated 2026-05-15 after review loop">

## Intent

**Problem:** Two bugs in the chat UI: (1) when any HTTP error (e.g. 503) occurs, the user's question is silently removed from chat history — the librarian sees only an error message with no context about what caused it; (2) the ⏹ stop button does not work reliably — the original code calls `st.rerun()` before the streaming try-block, which correctly aborts a pending stream, but that early exit was not clearly understood and risks being broken.

**Approach:** (1) Remove the `messages.pop()` calls in all `except` handlers — keep the user message visible and display the error as an assistant reply beneath it. (2) Confirm and preserve the existing pre-stream `st.rerun()` in the stop handler. True mid-stream interruption is not possible in Streamlit's synchronous single-threaded model (`st.write_stream()` blocks the script thread; button clicks are only processed on the next run, by which time `finally` has already reset `streaming=False`). No new mechanism is introduced.

## Boundaries & Constraints

**Always:**
- HTTP-only architecture: `ui/app.py` never imports `rag_nord.*` directly.
- All user-visible text stays in German.
- `finally` block must always reset `streaming=False`, `pending_query=None`, and call `st.rerun()`.
- The stop button must keep its early `st.rerun()` — this is the only mechanism that prevents an HTTP request from firing after a stop click.

**Ask First:**
- If a new exception type is discovered that isn't covered by the existing `except` ladder, ask before adding it.

**Never:**
- Import `config.settings` or any `rag_nord.*` in `ui/app.py`.
- Change the SSE event schema or the FastAPI API contract.
- Add server-side changes — this spec is UI-only.
- Remove or replace the early `st.rerun()` in the stop handler.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| 503 from server | Query sent, server returns HTTP 503 | User message stays visible; assistant reply shows "Server-Fehler 503 — bitte Logs prüfen." in `st.error()` style; chat input re-enables | `except httpx.HTTPStatusError` |
| ConnectError | Query sent, FastAPI not running | User message stays; assistant reply shows "Server nicht erreichbar — bitte prüfen ob `make serve` läuft." | `except httpx.ConnectError` |
| Stop clicked (any timing) | User clicks ⏹ | On the next script run where `streaming=True` and stop_clicked=True: early `st.rerun()` fires before HTTP request; stream never starts; chat input re-enables | Early `st.rerun()` in stop handler |

</frozen-after-approval>

## Code Map

- `ui/app.py` — entire chat UI; all changes live here
  - `except` ladder (ConnectError / ReadTimeout / HTTPStatusError / Exception) — remove `messages.pop()` from all four branches
  - stop-button block — keep the early `st.rerun()` exactly as-is (no change needed)

## Tasks & Acceptance

**Execution:**

- [x] `ui/app.py` — In all four `except` branches (ConnectError, ReadTimeout, HTTPStatusError, bare Exception): remove the `if messages[-1]["role"] == "user": messages.pop()` block. The user message stays in history. The error assistant message appended by each branch is unchanged.

**Acceptance Criteria:**

- Given a 503 from the server, when the error is displayed, then the user's original question is still visible above the error reply.
- Given the chat input was disabled during streaming, when any error occurs and `finally` runs, then the chat input re-enables on the next render.
- Given `make test` is run, then all existing tests pass (no new tests needed — the change is a deletion with no new logic).

## Spec Change Log

**Loop 1 (2026-05-15):** Review found two bad_spec/intent_gap issues: (a) Tasks spec said to remove `st.rerun()` from stop handler, causing the HTTP request to fire on every stop click (bad_spec); (b) AC3 described a `_partial_tracking_gen` stop-flag mechanism that is dead code in Streamlit's synchronous model — `stop_requested` can never be True while `st.write_stream()` blocks (intent_gap). Human confirmed: pre-stream cancellation via `st.rerun()` is sufficient; true mid-stream abort is out of scope. Code reverted. Spec renegotiated: approach #2 and AC3 updated to reflect pre-stream-only stop; `stop_requested` mechanism and its tests removed entirely. KEEP: `messages.pop()` removal from all four except branches (AC1 satisfied and correct).

## Design Notes

**Why keep user message on error?**
The librarian cannot diagnose a 503 without knowing what query triggered it. Keeping the message is the minimum viable paper trail.

**Why can't the stop button interrupt an active stream?**
Streamlit executes one script run per session at a time. Once `st.write_stream()` starts blocking, no new run can begin until it completes or raises. A button click during streaming is queued and only processed on the NEXT run — by which time `finally` has reset `streaming=False`, so the streaming block never re-executes. The early `st.rerun()` in the stop handler handles the only reachable case: where the stop click arrives on a run where `streaming=True` but `st.write_stream()` has not yet started.

## Verification

**Commands:**
- `make test` -- expected: all existing tests pass

**Manual checks:**
- Stop `make serve`, submit a query in the UI — user question must stay visible with a German "Server nicht erreichbar" error below it.
- Start `make serve`, submit a query, click ⏹ before the response starts — input re-enables with no assistant message.


<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Two bugs in the chat UI: (1) when any HTTP error (e.g. 503) occurs, the user's question is silently removed from chat history — the librarian sees only an error message with no context about what caused it; (2) the ⏹ stop button cannot interrupt an active stream — it is checked before `st.write_stream()` starts, so a click during streaming is processed only after the run completes and `finally` has already reset `streaming=False`, causing the click to be silently ignored.

**Approach:** (1) Remove the `messages.pop()` calls in all `except` handlers — keep the user message visible and display the error as an assistant reply beneath it. (2) Lift the stop-button state check *inside* the generator so it can abort token delivery mid-stream; route the stop path through `finally` for consistent state reset.

## Boundaries & Constraints

**Always:**
- HTTP-only architecture: `ui/app.py` never imports `rag_nord.*` directly.
- All user-visible text stays in German.
- `finally` block must always reset `streaming=False`, `pending_query=None`, and call `st.rerun()`.
- Partial response (interrupted by stop) must still be persisted so the librarian can read what was delivered.

**Ask First:**
- If a new exception type is discovered that isn't covered by the existing `except` ladder, ask before adding it.

**Never:**
- Import `config.settings` or any `rag_nord.*` in `ui/app.py`.
- Change the SSE event schema or the FastAPI API contract.
- Add server-side changes — this spec is UI-only.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| 503 from server | Query sent, server returns HTTP 503 | User message stays visible; assistant reply shows "Server-Fehler 503 — bitte Logs prüfen." in `st.error()` style; chat input re-enables | `except httpx.HTTPStatusError` |
| ConnectError | Query sent, FastAPI not running | User message stays; assistant reply shows "Server nicht erreichbar — bitte prüfen ob `make serve` läuft." | `except httpx.ConnectError` |
| Stop clicked before first token | User clicks ⏹ before any token arrives | Streaming aborts; user message stays visible; no assistant message appended (nothing partial to save); chat input re-enables | `finally` handles cleanup |
| Stop clicked mid-stream | User clicks ⏹ after some tokens delivered | Streaming aborts; user message stays; partial response persisted as assistant message; chat input re-enables | `_partial_tracking_gen` + `finally` |
| Stop clicked, stream already done | Click registered after `st.write_stream()` returns | Completed response saved normally; stop flag is a no-op | stop flag cleared in `finally` |

</frozen-after-approval>

## Code Map

- `ui/app.py` — entire chat UI; all changes live here
  - `_partial_tracking_gen()` — wraps token generator; needs stop-flag check added between yields
  - `except` ladder (ConnectError / ReadTimeout / HTTPStatusError / Exception) — remove `messages.pop()` from all four branches
  - stop-button block — move check into generator layer rather than early-exit before the try block
- `tests/test_ui.py` — unit tests for pure helpers; add tests for stop-flag behaviour in `_partial_tracking_gen`

## Tasks & Acceptance

**Execution:**

- [ ] `ui/app.py` — Add `stop_requested` boolean key to session-state init block alongside existing `streaming`/`pending_query`/`partial_response`.

- [ ] `ui/app.py` — In `_partial_tracking_gen`, check `st.session_state.get("stop_requested")` between every token yield; if True, return early (stops the generator, causes `st.write_stream()` to finish the current run naturally and fall into `finally`).

- [ ] `ui/app.py` — In the stop-button handler (the `if stop_clicked:` block), replace the current early `st.rerun()` with `st.session_state.stop_requested = True` and remove the early `st.rerun()`. The `finally` block already handles the rerun; triggering it here would race with streaming. Keep `streaming=False` and `pending_query=None` assignments so the button still works when clicked before streaming starts.

- [ ] `ui/app.py` — In `finally`, add `st.session_state.stop_requested = False` to reset the flag each run.

- [ ] `ui/app.py` — In all four `except` branches (ConnectError, ReadTimeout, HTTPStatusError, bare Exception): remove the `if messages[-1]["role"] == "user": messages.pop()` block. The user message stays in history. The error assistant message appended by each branch is unchanged.

- [ ] `tests/test_ui.py` — Add `test_partial_tracking_gen_stops_on_flag`: create a mock generator yielding several tokens; set `st.session_state.stop_requested = True` mid-way (monkeypatching `st.session_state`); assert iteration stops and only pre-flag tokens are yielded.

- [ ] `tests/test_ui.py` — Add `test_partial_tracking_gen_no_stop_flag`: flag absent or False; assert all tokens from source generator are yielded.

**Acceptance Criteria:**

- Given a 503 from the server, when the error is displayed, then the user's original question is still visible above the error reply.
- Given the chat input was disabled during streaming, when any error occurs and `finally` runs, then the chat input re-enables on the next render.
- Given the user clicks ⏹ mid-stream, when the stop flag is checked in `_partial_tracking_gen`, then the generator stops; partial text (if any) is persisted as an assistant message.
- Given the user clicks ⏹ before any token arrives, when `finally` runs, then no empty assistant message is appended (existing `if partial:` guard covers this).
- Given `make test` is run, then all existing tests pass and the two new `_partial_tracking_gen` tests pass.

## Design Notes

**Why keep user message on error?**
The librarian cannot diagnose a 503 without knowing what query triggered it. Keeping the message is the minimum viable paper trail.

## Verification

**Commands:**
- `make test` -- expected: all existing tests pass (no new tests)

**Manual checks:**
- Stop `make serve`, submit a query in the UI — user question must stay visible with a German "Server nicht erreichbar" error below it.
- Start `make serve`, open `make ui`, submit a query, click ⏹ before the response starts — input re-enables with no assistant message.

## Suggested Review Order

- All four error handlers: `messages.pop()` removed — user message now preserved on any HTTP error.
  [`app.py:271`](../../ui/app.py#L271)

- Error appended as assistant reply directly below the preserved user message.
  [`app.py:274`](../../ui/app.py#L274)
