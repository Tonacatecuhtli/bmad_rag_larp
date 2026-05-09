# Story 5.1: Chat Query Input & Streaming Answer Display

Status: done

## Story

As a **librarian**,
I want a Streamlit chat interface where I can type a German query and watch the answer stream word by word,
So that I have real-time feedback the system is working and can read the answer as it builds.

## Acceptance Criteria

**AC1 — Chat input visible and focused on load:**
Given I open the Streamlit UI in a desktop browser (Chrome, Firefox, or Safari),
When the page loads,
Then a chat input field is visible and ready for a German query.

**AC2 — Streaming token display:**
Given I submit a query,
When the SSE stream begins,
Then tokens appear in the chat window progressively using `st.write_stream` — the first words are visible within the 4s NFR-P1 window.

**AC3 — Input disabled during streaming:**
Given a response is actively streaming,
When I look at the query input,
Then it is disabled — I cannot submit a second query until the current one finishes or is stopped.

**AC4 — Graceful null response:**
Given the corpus contains no answer for my query,
When the response completes,
Then a clear German statement appears (e.g. *"Ich habe keine passenden Informationen im Korpus gefunden."*) — never a confident-sounding empty result (FR20).

## Tasks / Subtasks

- [x] Task 1: Implement `ui/app.py` — full Streamlit chat UI (AC1–AC4)
  - [x] 1.1 Session state initialization (`messages`, `streaming`, `pending_query`)
  - [x] 1.2 `_parse_sse_line(line)` — pure SSE line parser (testable, no httpx)
  - [x] 1.3 `_iter_sse_events(query_text)` — httpx streaming client, yields parsed event dicts
  - [x] 1.4 `_make_token_generator(events, state)` — converts event dicts → string generator for `st.write_stream`; populates `state["citations"]` and `state["error"]`
  - [x] 1.5 Chat history rendering loop
  - [x] 1.6 `st.chat_input` with `disabled=st.session_state.get("streaming", False)`
  - [x] 1.7 Pending-query streaming flow (set `pending_query` + `streaming=True` → `st.rerun()` → stream → reset flags)
  - [x] 1.8 Append assistant response + citations to `st.session_state.messages`
- [x] Task 2: Add `ui` Makefile target (AC: docs/runbook)
  - [x] 2.1 Add `ui: ## Start Streamlit chat UI on port 8501` target to `Makefile`
- [x] Task 3: Write unit tests for SSE parsing helpers (AC1–AC4)
  - [x] 3.1 Create `tests/test_ui.py` — tests for `_parse_sse_line` and `_make_token_generator`
- [x] Task 4: Update README with `make ui` runbook entry

### Review Findings

- [x] [Review][Patch] Non-dict JSON payload causes AttributeError — `_parse_sse_line` returns any parsed JSON value (e.g. `42`, `"hello"`, `[1]`) when the `data:` line contains a scalar/array; `_iter_sse_events` yields it (not None); `_make_token_generator` calls `.get("type")` on a non-dict → `AttributeError` propagates through `st.write_stream` [ui/app.py:_parse_sse_line]
- [x] [Review][Patch] Streaming exception leaves `streaming=True` → UI hard-lock + infinite crash-rerun — cleanup (`streaming=False`, `pending_query=None`) is only on the happy path; any `httpx.ConnectError`, `ReadTimeout`, or `HTTPStatusError` bypasses it; Streamlit auto-reruns on unhandled exceptions, re-entering the streaming block indefinitely [ui/app.py:streaming block]
- [x] [Review][Patch] User message appended before streaming → unbounded duplicates on crash-rerun — each crash-rerun iteration appends another user message to `st.session_state.messages` before re-crashing; history silently grows [ui/app.py:streaming block]
- [x] [Review][Defer] `_iter_sse_events` has zero test coverage [tests/test_ui.py] — deferred, pre-existing; spec says skip httpx mocking; Story 5.3 adds try/except + integration testing
- [x] [Review][Defer] Error text yielded into `response_text` stored in message history [ui/app.py:_make_token_generator] — deferred, pre-existing; Story 5.3 owns proper error display separation

## Dev Notes

### Overview

Story 5.1 implements the full Streamlit SPA in `ui/app.py` — currently a 3-line stub. The UI connects to the FastAPI server (`http://localhost:8000`) via HTTP SSE using `httpx`. It streams tokens progressively via `st.write_stream`, disables the input during streaming, and stores citation events in session_state for Story 5.2 to render.

Story 5.1 scope: **query input + streaming tokens + disabled input + null message pass-through**.
Story 5.2 scope: citation cards.
Story 5.3 scope: stop button, copy button, connection-error states.

### Architecture Constraints (MUST NOT VIOLATE)

- `ui/app.py` MUST NOT import from `rag_nord.*` — communicates via HTTP only
- `ui/app.py` MUST NOT import from `config.settings` — settings module loads Tesseract validators which fail outside the API process context. Use the module constant `API_BASE_URL = "http://localhost:8000"` hardcoded.
- Use `httpx` for HTTP/SSE (already in `requirements.txt`); do NOT add `sseclient`, `requests`, or `aiohttp`
- Log via structlog in `rag_nord.*` modules only; `ui/app.py` may use `st.error` for user-visible errors
- Encoder prefix scanner does NOT scan `ui/` — no restriction on string content in `ui/app.py`

### SSE Event Schema (from FastAPI)

The `sse-starlette` library on the server emits events as:
```
data: {"type":"token","content":"Die Inquisition..."}

data: {"type":"citation","filename":"Codex III.pdf","page_start":14,"page_end":15,"snippet":"...","web_view_link":"https://..."}

data: {"type":"done"}

data: {"type":"error","message":"LLM timeout after 60s"}

```
Each event is separated by a blank line. Lines start with `"data: "` prefix. Parse with:
```python
def _parse_sse_line(line: str) -> dict | None:
    if not line.startswith("data: "):
        return None
    try:
        return json.loads(line[6:])
    except json.JSONDecodeError:
        return None
```

### httpx SSE Streaming

```python
API_BASE_URL = "http://localhost:8000"
QUERY_ENDPOINT = f"{API_BASE_URL}/api/query"

def _iter_sse_events(query_text: str):
    """Stream SSE events from /api/query. Yields parsed event dicts."""
    with httpx.Client(timeout=90) as client:
        with client.stream("POST", QUERY_ENDPOINT, json={"query": query_text}) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                event = _parse_sse_line(line)
                if event is not None:
                    yield event
```

Timeout of 90s gives the API enough time for gemma4:26b cold start (up to 90s) + inference.
`raise_for_status()` will raise `httpx.HTTPStatusError` on 4xx/5xx — Story 5.3 wraps this in try/except.

### Token Generator for st.write_stream

Separate `_make_token_generator` from `_iter_sse_events` so it can be unit-tested without httpx mocking:

```python
def _make_token_generator(events, state: dict):
    """Convert SSE event dicts → string generator for st.write_stream.

    Populates state["citations"] with citation events.
    Populates state["error"] with error message string (or None).
    """
    for event in events:
        etype = event.get("type")
        if etype == "token":
            yield event.get("content", "")
        elif etype == "citation":
            state["citations"].append(event)
        elif etype == "error":
            state["error"] = event.get("message", "Unbekannter Fehler")
            yield f"\n\n⚠️ {state['error']}"
        # "done" — stream ends naturally
```

### Streamlit Session State Design

```python
# Init at top of script — only runs when key is missing
if "messages" not in st.session_state:
    st.session_state.messages = []     # list of {"role", "content", "citations"}
if "streaming" not in st.session_state:
    st.session_state.streaming = False
if "pending_query" not in st.session_state:
    st.session_state.pending_query = None
```

`messages` entries:
```python
{"role": "user", "content": "Was ist Magie?", "citations": []}
{"role": "assistant", "content": "Magie ist...", "citations": [<citation_event_dicts>]}
```
Story 5.2 will iterate `msg["citations"]` and render citation cards below assistant messages.

### Disabled Input During Streaming — Pending Query Pattern

Streamlit renders the script top-to-bottom in a single run. To visually disable the input BEFORE streaming starts, use a `st.rerun()` trick:

```python
# Step 1: render input (disabled if streaming in progress)
query = st.chat_input(
    "Deine Frage auf Deutsch...",
    disabled=st.session_state.streaming,
)

# Step 2: if user submitted → save to pending and trigger rerun with streaming=True
if query:
    st.session_state.pending_query = query
    st.session_state.streaming = True
    st.rerun()

# Step 3: if there's a pending query → execute stream
if st.session_state.streaming and st.session_state.pending_query:
    q = st.session_state.pending_query

    # Add user message to history immediately
    st.session_state.messages.append({"role": "user", "content": q, "citations": []})
    with st.chat_message("user"):
        st.write(q)

    # Stream the response
    state = {"citations": [], "error": None}
    events = _iter_sse_events(q)  # Story 5.3 wraps this in try/except
    with st.chat_message("assistant"):
        response_text = st.write_stream(_make_token_generator(events, state))

    # Store assistant response with citations (5.2 will render them)
    st.session_state.messages.append({
        "role": "assistant",
        "content": response_text or "",
        "citations": state["citations"],
    })

    # Reset streaming state
    st.session_state.streaming = False
    st.session_state.pending_query = None
    st.rerun()
```

After the final `st.rerun()`, the script runs fresh with `streaming=False` and input re-enabled, displaying the completed conversation.

### Chat History Display

Render history at the top of the script, BEFORE the chat_input and streaming logic:

```python
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.write(msg["content"])
        # Story 5.2 will add citation card rendering here
```

### Graceful Null Response (FR20 / AC4)

This is handled entirely by the API layer (generator.py). When `retrieve()` returns `no_match=True`, the LLM prompt produces a null message in German (e.g. "Ich habe keine passenden Informationen im Korpus gefunden."). These arrive as normal `{"type":"token"}` events. The UI renders them identically to a normal answer — no special UI logic needed. AC4 is verified by end-to-end manual testing.

### Makefile Target

Add to `Makefile` (after the `serve` target):
```makefile
ui: ## Start Streamlit chat UI on port 8501 (requires 'make serve' running)
	streamlit run ui/app.py
```

### README Update

Add to the Pipeline Runbook table under Development (after `make serve`):

| Command | Description |
|---|---|
| `make ui` | Start Streamlit chat UI on http://localhost:8501 |

Or add a note: "Open the chat interface: `make ui` (requires `make serve` running in a separate terminal)."

### Tests (`tests/test_ui.py`)

Only test pure/mockable functions. Do NOT test Streamlit widget state with AppTest (fragile for streaming).

Key test cases:
- `test_parse_sse_line_token` — `"data: {\"type\":\"token\",\"content\":\"Die\"}"` → `{"type":"token","content":"Die"}`
- `test_parse_sse_line_non_data_line` — `""` or `"event: message"` → `None`
- `test_parse_sse_line_invalid_json` — `"data: not_json"` → `None`
- `test_make_token_generator_yields_token_content` — token events → string output
- `test_make_token_generator_collects_citations` — citation events → `state["citations"]`
- `test_make_token_generator_handles_error` — error event → `state["error"]` set + error string yielded
- `test_make_token_generator_ignores_done` — done event → nothing yielded, no exception
- `test_make_token_generator_empty_content` — `{"type":"token","content":""}` → `""` yielded (not None)

For `_iter_sse_events`, skip unit tests or use `respx`/`unittest.mock` to mock httpx — the pure helper tests give enough coverage.

### Test Import Path

`ui/app.py` is not under `rag_nord/` or `scripts/`, so importing from tests requires:
```python
from ui.app import _parse_sse_line, _make_token_generator
```
This works because `Makefile` sets `PYTHONPATH := $(CURDIR)` which `pytest.ini` picks up.

### Encoder Prefix Scanner

The `test_prefix_strings_only_in_encoder` scanner scans `rag_nord/`, `scripts/`, and `config/`. It does NOT scan `ui/`. No restrictions apply to `ui/app.py`.

### File Structure

```
ui/
└── app.py          # UPDATE — replace 3-line stub with full Streamlit SPA
Makefile            # UPDATE — add `ui` target
README.md           # UPDATE — add make ui to runbook
tests/
└── test_ui.py      # NEW — unit tests for SSE parsing helpers
```

### Previous Story Intelligence (4-4)

Story 4-4 established the ground-truth evaluation harness — no direct code overlap with 5-1. Key learnings that apply here:
- `load_ground_truth()` now raises `ValueError` (not sys.exit) — pattern: library functions raise, entry points print+exit. Apply this to `_parse_sse_line` (returns None, no raise) and `_iter_sse_events` (let httpx exceptions propagate — Story 5.3 catches them).
- Tests import from `ui.app` via `PYTHONPATH := $(CURDIR)` — same pattern works.
- 307 tests currently passing — new tests must not regress.

### SSE Streaming Library Note

`sse-starlette` (server side) formats events as `data: <json>\n\n`. `httpx` client reads these as line-by-line text via `iter_lines()`. Each `data:` line contains one complete JSON object. No `sseclient` library needed.

### References

- Story 5.1 ACs — [Source: `_bmad-output/planning-artifacts/epics.md` lines 598–621]
- Streamlit decision — [Source: `_bmad-output/planning-artifacts/architecture.md` §Web UI Framework]
- SSE event schema — [Source: `_bmad-output/planning-artifacts/architecture.md` §API Response Formats]
- ui/app.py HTTP-only constraint — [Source: `_bmad-output/planning-artifacts/architecture.md` §Import Rules]
- NFR-P1 (≤4s first token) — [Source: `_bmad-output/planning-artifacts/epics.md` §Epic 5]
- FR20 (graceful null) — [Source: `_bmad-output/planning-artifacts/epics.md` lines 618–621]
- FR23 (block concurrent query) — [Source: `_bmad-output/planning-artifacts/epics.md`]
- `httpx>=0.27.0` — [Source: `requirements.txt` line 15]
- `streamlit>=1.40.0` — [Source: `requirements.txt` line 7]
- FastAPI app (SSE endpoint, event schema) — [Source: `rag_nord/api/app.py`]
- PYTHONPATH — [Source: `Makefile` line 6]

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6 (claude-sonnet-4.6) — bmad-dev-story

### Debug Log References

- `ui/app.py` imports `httpx` (sync client) for SSE — works with Streamlit's single-threaded execution during `st.write_stream()`.
- `_make_token_generator` takes `Iterable[dict]` (not `str`) so it's testable without httpx mocking.
- `_parse_sse_line` returns `None` for invalid/non-data lines — no exception ever raised.
- `httpx.Timeout(connect=5, read=90, ...)` — generous read timeout for gemma4:26b cold start.
- Tests import via `from ui.app import ...` — works because `PYTHONPATH := $(CURDIR)` in Makefile.

### Completion Notes List

- Task 1: Implemented `ui/app.py` — full Streamlit SPA with session state, pending-query pattern for disabled input, SSE streaming via httpx, `st.write_stream` token display, citations stored in session_state for Story 5.2.
- Task 2: Added `ui` target to Makefile: `streamlit run ui/app.py` on port 8501.
- Task 3: Created `tests/test_ui.py` — 16 tests covering `_parse_sse_line` (8 cases) and `_make_token_generator` (8 cases). All pass.
- Task 4: Updated README — `make ui` added to quick-start sequence and Development command block.
- Full suite: **323 tests passing** (16 new), 0 failures.

### File List

- `ui/app.py` (modified — stub replaced with full Streamlit SPA implementation)
- `tests/test_ui.py` (created — 16 unit tests for SSE parsing helpers)
- `Makefile` (modified — `ui` target added)
- `README.md` (modified — `make ui` added to quick-start and Development section)

### Change Log

- 2026-05-09: Story 5.1 implemented — Streamlit chat UI with SSE streaming, pending-query pattern, disabled input during streaming, citation collection for Story 5.2. 16 new tests. 323 total tests passing.
