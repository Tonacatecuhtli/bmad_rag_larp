# Story 5.2: Citation Cards & Drive Links

Status: done

## Story

As a **librarian**,
I want citation cards to appear below the completed answer — one per source chunk — showing filename, page range, snippet, and a clickable Drive link,
So that I can verify every claim against its original document in one click without searching manually.

## Acceptance Criteria

**AC1 — Citation card per source chunk:**
Given the answer has finished streaming,
When citation events were received,
Then one citation card is rendered per source chunk showing: `filename`, `page_start–page_end`, text `snippet`, and a clickable `web_view_link` that opens the Drive document in a new tab (FR24, FR25).

**AC2 — Relevance order with overflow control:**
Given multiple citations are returned,
When they are displayed,
Then they appear in relevance order (as returned by the retriever); if more than 5 citations are returned, the first 5 are shown with a collapsed "show more" control (FR28).

**AC3 — Drive link inaccessibility is handled by Drive, not the UI:**
Given a citation's Drive link is inaccessible or permission-denied,
When the librarian clicks it,
Then the link opens in a new tab and Drive handles the error — the Rag Nord UI does not crash or show an unhandled exception; the citation card itself remains visible (FR29).

**AC4 — No citations → no citation section:**
Given the retrieval found no results,
When the response completes,
Then no citation cards are rendered — only the graceful null message from Story 5.1.

**AC5 — README note:**
The README states: *"Citation links open the source document in Google Drive — ensure you are signed into a Google account with access to the corpus folder."*

## Tasks / Subtasks

- [x] Task 1: Add `_citation_card_html(c)` pure helper to `ui/app.py` (AC1, AC3)
  - [x] 1.1 Implement `_citation_card_html(c: dict) -> str` — returns markdown/HTML for one citation card; handles missing fields gracefully; `web_view_link` rendered as `<a target="_blank" rel="noopener noreferrer">` anchor; page range formatted as `S. N–M` (or `S. N` if start==end); returns non-empty string even when all fields are absent
  - [x] 1.2 Implement `_render_citation_cards(citations: list[dict]) -> None` — calls `_citation_card_html` per card; shows first 5 inline; wraps overflow in `st.expander("Weitere N Quellen anzeigen")`; calls `st.caption(snippet)` below each card; returns immediately if citations is empty
- [x] Task 2: Wire citation card rendering into chat history loop (AC1, AC2, AC4)
  - [x] 2.1 In the chat history loop in `ui/app.py`, replace the `# Story 5.2: citation card rendering inserted here` comment with a call to `_render_citation_cards(msg["citations"])` — only for `role == "assistant"` messages (user messages have `citations: []` and the function handles empty lists gracefully)
- [x] Task 3: Write unit tests for `_citation_card_html` (AC1, AC3)
  - [x] 3.1 Add tests to `tests/test_ui.py` covering: all fields present, missing `web_view_link`, missing page numbers, `page_start == page_end`, `page_start != page_end`, empty citations list, multiple citations, snippet absent
- [x] Task 4: Update README with citation link note (AC5)
  - [x] 4.1 Add a note under the Development section or the quick-start section: *"Citation links open the source document in Google Drive — ensure you are signed into a Google account with access to the corpus folder."*

### Review Findings

- [x] [Review][Patch] `msg["citations"]` hard-key crashes on pre-5.2 sessions — `_render_citation_cards(msg["citations"])` raises `KeyError` for any assistant message stored before 5.2 deployment (Streamlit preserves session_state across hot-reloads); fix: `msg.get("citations", [])` [ui/app.py:history loop]
- [x] [Review][Patch] `filename` not HTML-escaped before `unsafe_allow_html` injection — a filename like `Budget & Planung.pdf` corrupts HTML; adversarial filenames (`<script>…`) execute in browser; fix: `html.escape(filename)` [ui/app.py:_citation_card_html]
- [x] [Review][Patch] `url` not attribute-escaped in `href="{url}"` — a double-quote in the URL breaks the attribute boundary (attribute injection); fix: `html.escape(url, quote=True)` [ui/app.py:_citation_card_html]
- [x] [Review][Patch] `page_start > page_end` renders inverted nonsensical range — no guard; fix: add `page_start <= page_end` condition [ui/app.py:_citation_card_html]
- [x] [Review][Defer] `st.caption` renders Markdown — snippet containing bracket/link syntax becomes a live external URL [ui/app.py:_render_citation_cards] — deferred, pre-existing; LARP corpus documents are controlled content; harden in Story 5.3 if needed
- [x] [Review][Defer] Only one of `page_start`/`page_end` present → silent page info loss [ui/app.py:_citation_card_html] — deferred, pre-existing; API schema guarantees both or neither; partial delivery is a server-side bug outside story scope

## Dev Notes

### Overview

Story 5.2 adds citation card rendering to `ui/app.py`. The data is already collected:
- `_make_token_generator` already populates `state["citations"]` with raw citation event dicts during streaming
- Each completed message in `st.session_state.messages` already has a `citations: list` key
- The history loop already has `# Story 5.2: citation card rendering inserted here`

This story is purely additive: new helpers + one line in the history loop. **No changes to SSE parsing, session state schema, or streaming flow.**

### Architecture Constraints (MUST NOT VIOLATE)

- `ui/app.py` MUST NOT import from `rag_nord.*` — HTTP only
- `ui/app.py` MUST NOT import from `config.settings`
- Use `unsafe_allow_html=True` in `st.markdown` for Drive link anchor — architecture explicitly says "markdown/HTML rendering gives control needed for FR24/FR25" [Source: architecture.md §Web UI Framework Rationale]
- Drive link inaccessibility is handled by Drive, not by Rag Nord (FR29) — implement as plain HTML anchor, no pre-validation or try/except on the URL
- Encoder prefix scanner does NOT scan `ui/` — no restrictions on string content in `ui/app.py`

### Citation Event Schema (from FastAPI/generator.py)

```json
{
  "type": "citation",
  "filename": "Codex III.pdf",
  "page_start": 14,
  "page_end": 15,
  "snippet": "Die Inquisition regelt alle Streitigkeiten...",
  "web_view_link": "https://drive.google.com/file/d/.../view"
}
```

All fields can theoretically be absent or None (defensive rendering required). `page_start` and `page_end` are integers or None.

### Existing `ui/app.py` Structure (Story 5.1 result)

Current state of the chat history loop — citation rendering goes at the marked comment:

```python
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.write(msg["content"])
        # Story 5.2: citation card rendering inserted here  ← REPLACE THIS
```

Replace the comment with:
```python
        if msg["role"] == "assistant":
            _render_citation_cards(msg["citations"])
```

`msg["citations"]` is always a list (initialized as `[]` in both user and assistant entries), so no `get()` guard needed.

### Implementation: Pure Helper `_citation_card_html`

Extract the HTML-building logic into a pure function so it's testable without Streamlit:

```python
def _citation_card_html(c: dict) -> str:
    """Return the markdown/HTML string for a single citation card.

    Pure function — no Streamlit calls. Handles all missing/None fields gracefully.
    """
    filename = c.get("filename") or "Unbekannte Datei"
    page_start = c.get("page_start")
    page_end = c.get("page_end")
    url = c.get("web_view_link") or ""

    # Page range label
    if page_start is not None and page_end is not None:
        page_label = (
            f"S.&nbsp;{page_start}"
            if page_start == page_end
            else f"S.&nbsp;{page_start}–{page_end}"
        )
    else:
        page_label = ""

    # Drive link — opens in new tab; Drive handles permission errors (FR29)
    if url:
        name_part = (
            f'<a href="{url}" target="_blank" rel="noopener noreferrer">{filename}</a>'
        )
    else:
        name_part = filename

    parts = ["📄", name_part]
    if page_label:
        parts.append(f"({page_label})")
    return " ".join(parts)
```

### Implementation: Streamlit Renderer `_render_citation_cards`

```python
def _render_citation_cards(citations: list[dict]) -> None:
    """Render citation cards below an assistant message.

    Shows first 5 inline; wraps overflow in a collapsed expander (FR28).
    No-op if citations is empty (AC4).
    """
    if not citations:
        return

    def _render_one(c: dict) -> None:
        st.markdown(_citation_card_html(c), unsafe_allow_html=True)
        snippet = c.get("snippet")
        if snippet:
            st.caption(f'"{snippet}"')

    visible = citations[:5]
    overflow = citations[5:]

    for c in visible:
        _render_one(c)

    if overflow:
        with st.expander(f"Weitere {len(overflow)} Quellen anzeigen"):
            for c in overflow:
                _render_one(c)
```

### Test Coverage Strategy

Only `_citation_card_html` is unit-testable without Streamlit. Import it as:
```python
from ui.app import _citation_card_html
```

Key test cases to cover:
- All fields present → HTML has `<a>` tag, filename, page range, snippet handled by caller
- `web_view_link` absent/None → plain text filename (no `<a>`)
- `page_start == page_end` → `S. 14` (not `S. 14–14`)
- `page_start != page_end` → `S. 14–15`
- `page_start` or `page_end` is None → no page label in output
- `filename` absent → "Unbekannte Datei"
- Empty dict `{}` → returns a non-empty string (no crash)
- `web_view_link` present but empty string `""` → plain text (no `<a>`)

`_render_citation_cards` is Streamlit-only — skip unit tests per project convention (same as AppTest — fragile for streaming/rendering; manual verification used for AC1–AC4 UI flows).

### Session State Schema (unchanged from Story 5.1)

```python
# messages entry
{"role": "user"|"assistant", "content": str, "citations": list[dict]}
```

`citations` is always a list. User messages have `citations: []`. Story 5.2 reads but never writes session state.

### File Structure

```
ui/
└── app.py          # UPDATE — add _citation_card_html, _render_citation_cards; wire into history loop
README.md           # UPDATE — add citation Drive link note
tests/
└── test_ui.py      # UPDATE — add tests for _citation_card_html (import it alongside existing imports)
```

### Previous Story Intelligence (5.1)

From Story 5.1 review + patches:
- `_parse_sse_line` now returns `None` for non-dict JSON (guards against AttributeError) — no change needed in 5.2
- Streaming block uses `try/finally` — state cleanup always runs — no change in 5.2
- `msg["citations"]` in history loop is always a `list` — initialized in both the user-message append and assistant-message append. No `.get()` guard needed.
- Import pattern: `from ui.app import _citation_card_html` works because `PYTHONPATH := $(CURDIR)` in Makefile
- 324 tests currently passing — new tests must not regress

### References

- Story 5.2 ACs — [Source: `_bmad-output/planning-artifacts/epics.md` lines 622–646]
- FR24 (filename + page + snippet per citation card) — [Source: `_bmad-output/planning-artifacts/epics.md` line 41]
- FR25 (Drive webViewLink opens source document) — [Source: `_bmad-output/planning-artifacts/epics.md` line 42]
- FR28 (citation overflow: first 5 + show more) — [Source: `_bmad-output/planning-artifacts/epics.md` line 45]
- FR29 (graceful Drive inaccessibility — UI renders link, Drive handles error) — [Source: `_bmad-output/planning-artifacts/epics.md` line 46]
- HTML/Markdown rendering rationale — [Source: `_bmad-output/planning-artifacts/architecture.md` §Web UI Framework Rationale line 173]
- SSE citation event schema — [Source: `_bmad-output/planning-artifacts/architecture.md` §API Response Formats line 328]
- Citation provenance chain — [Source: `_bmad-output/planning-artifacts/architecture.md` §Critical Design Decisions line 63]
- Story 5.1 file (dev notes + review findings) — [Source: `_bmad-output/implementation-artifacts/5-1-chat-query-input-and-streaming-answer-display.md`]

## Dev Agent Record

### Agent Model Used

Claude Sonnet 4.6 (claude-sonnet-4.6) — bmad-dev-story

### Debug Log References

- `_citation_card_html` is a pure function with no Streamlit dependency — imported directly in tests without needing AppTest runner.
- `st.markdown(..., unsafe_allow_html=True)` required for `<a target="_blank">` Drive links per architecture rationale.
- `_render_citation_cards` delegates snippet rendering to `st.caption` (separate call) so snippet is visually distinct from the title line.
- History loop guard `if msg["role"] == "assistant"` is explicit for clarity — user messages have `citations: []` and the function handles empty lists too.

### Completion Notes List

- Task 1: Added `_citation_card_html` (pure, testable) and `_render_citation_cards` (Streamlit renderer with 5-item overflow via `st.expander`) to `ui/app.py`.
- Task 2: Replaced `# Story 5.2` comment in history loop with `_render_citation_cards(msg["citations"])` call.
- Task 3: Added 8 unit tests for `_citation_card_html` to `tests/test_ui.py` — all edge cases covered.
- Task 4: Added citation Drive link note to README Development section.
- Full suite: **332 tests passing** (+8 new), 0 failures.

### File List

- `ui/app.py` (modified — added `_citation_card_html`, `_render_citation_cards`; wired into history loop)
- `tests/test_ui.py` (modified — added 8 tests for `_citation_card_html`)
- `README.md` (modified — citation Drive link note added)

### Change Log

- 2026-05-09: Story 5.2 implemented — citation cards with Drive links, page ranges, snippets, 5-item overflow expander. 8 new tests. 332 total tests passing.
