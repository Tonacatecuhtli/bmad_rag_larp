---
title: 'Clipboard Copy Fix & Numbered Citation Cards'
type: 'feature'
created: '2026-05-15'
status: 'done'
baseline_commit: 'bc1115a79f5a6ab8a808d61b7c72dc41d05d207b'
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Two UI polish issues: (1) the "📋 Kopieren" button fails silently in many environments because `navigator.clipboard.writeText()` inside a sandboxed `st.components.v1.html` iframe cannot access the system clipboard; (2) citation cards carry no visible number, making it impossible to match in-text `[1]`, `[2]`, … references without manually counting.

**Approach:** (1) Replace the clipboard script with `(window.parent || window).navigator.clipboard.writeText()` (escapes the iframe sandbox) plus a `document.execCommand('copy')` textarea fallback. (2) Add a required `index: int` parameter to `_citation_card_html`; prepend `[N]` to the rendered card; update `_render_citation_cards` to pass 1-based indices (overflow cards continue from where visible cards left off); update all test call sites.

## Boundaries & Constraints

**Always:**
- HTTP-only architecture: `ui/app.py` never imports `rag_nord.*` directly.
- All user-visible text stays in German.
- `finally` block must always reset `streaming=False`, `pending_query=None`, and call `st.rerun()`.

**Ask First:**
- If a third clipboard mechanism (beyond `window.parent.navigator.clipboard` + `execCommand` fallback) seems necessary.
- If the numbered prefix format should differ from `[N]` (e.g. bold, different brackets).

**Never:**
- Import `config.settings` or any `rag_nord.*` in `ui/app.py`.
- Change the SSE event schema or the FastAPI API contract.
- Add server-side changes — this spec is UI-only.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Copy clicked — parent clipboard available | `window.parent.navigator.clipboard.writeText` resolves | Content written to clipboard; toast "✅ Antwort kopiert!" shown | `.catch()` falls through to `execCommand` fallback |
| Copy clicked — clipboard API absent/rejected | `window.parent.navigator.clipboard` absent or promise rejects | Textarea `execCommand('copy')` fallback fires; toast shown | Silent best-effort |
| 1 citation | 1 item in list | Card shows `[1] 📄 …` | — |
| 5 citations | 5 items | Cards `[1]`–`[5]` inline | — |
| 6+ citations | 6+ items | `[1]`–`[5]` inline, overflow cards numbered `[6]+` in expander | — |

</frozen-after-approval>

## Code Map

- `ui/app.py` — entire chat UI; all changes live here
  - `_citation_card_html(c, index)` — add required `index: int` param; prepend `[{index}] ` before `📄` in `parts`
  - `_render_citation_cards` → inner `_render_one(c, index)` — accept and forward `index`; use `enumerate(visible, start=1)` and `enumerate(overflow, start=len(visible)+1)`
  - Copy button block (lines 209–215) — replace `st.components.v1.html` clipboard script with parent-frame + fallback approach
- `tests/test_ui.py` — add `index=1` to all 12 `_citation_card_html(c)` call sites; no assertion changes needed

## Tasks & Acceptance

**Execution:**

- [x] `ui/app.py` — Change `_citation_card_html(c: dict)` signature to `_citation_card_html(c: dict, index: int)`. In the `parts` list, prepend `f"[{index}]"` as the first element (before `"📄"`).

- [x] `ui/app.py` — Update inner `_render_one` in `_render_citation_cards` to accept `index: int` and forward it to `_citation_card_html`. Replace the `for c in visible` loop with `for idx, c in enumerate(visible, start=1): _render_one(c, idx)`. Replace the `for c in overflow` loop with `for idx, c in enumerate(overflow, start=len(visible)+1): _render_one(c, idx)`.

- [x] `ui/app.py` — Replace the `st.components.v1.html` clipboard block with the following JS (preserve the surrounding `if st.button(...)` and `st.toast(...)` calls unchanged):

- [x] `tests/test_ui.py` — Add `index=1` as a keyword argument to every `_citation_card_html(c)` call (12 call sites). No assertion changes required — no existing assertion checks for the absence of a `[1]` prefix.

**Acceptance Criteria:**

- Given a citation list of N items, when rendered in the history loop, then the first card is prefixed `[1]` and numbering continues unbroken across visible and overflow sections.
- Given the copy button is clicked, when `window.parent.navigator.clipboard` is available, then the content is written to the system clipboard and the toast fires.
- Given `make test` is run after changes, then all tests pass.

## Design Notes

**Why `window.parent.navigator.clipboard`?**
`st.components.v1.html` renders in a sandboxed iframe (`allow-scripts` only, no `allow-same-origin`). `navigator.clipboard` inside the iframe lacks clipboard-write permission. Accessing `window.parent.navigator.clipboard` uses the parent Streamlit window's API, which runs in the full localhost document context and is not restricted by the iframe sandbox.

**`execCommand` fallback:**
Deprecated but still functional in all major browsers without Permissions API approval. Sufficient as a last resort for environments where the Clipboard API is blocked.

## Verification

**Commands:**
- `make test` — expected: all tests pass

**Manual checks:**
- Render a response with citations — each card must show `[1]`, `[2]`, etc.
- Click "📋 Kopieren" on any assistant message — paste into another app to confirm the content was written to clipboard.
