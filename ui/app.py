"""Streamlit librarian chat UI — Rag Nord LARP Wissenssuche.

Communicates with the FastAPI query server via HTTP SSE — never imports rag_nord.* directly.

Architecture constraints:
- HTTP only to api/app.py — no rag_nord.* imports
- No config.settings import (Tesseract validators fail outside API process)
- Use httpx for SSE streaming (already in requirements)
- Story scope: 5.1 = input + streaming tokens; 5.2 = citation cards; 5.3 = stop/copy/errors
"""
from __future__ import annotations

import html as _html
import json
from collections.abc import Generator, Iterable

import httpx
import streamlit as st

# ── Config ────────────────────────────────────────────────────────────────────

API_BASE_URL = "http://localhost:8000"
QUERY_ENDPOINT = f"{API_BASE_URL}/api/query"

# ── SSE helpers ───────────────────────────────────────────────────────────────


def _parse_sse_line(line: str) -> dict | None:
    """Parse a single SSE data line into a dict.

    Returns None for blank lines, non-data lines, or invalid JSON.
    Never raises — malformed lines are silently skipped.
    """
    if not line.startswith("data: "):
        return None
    payload = line[6:]
    if not payload:
        return None
    try:
        result = json.loads(payload)
    except json.JSONDecodeError:
        return None
    # Guard: only yield dict events — scalar/array payloads (e.g. data: 42) would
    # cause AttributeError when _make_token_generator calls event.get("type").
    if not isinstance(result, dict):
        return None
    return result


def _iter_sse_events(query_text: str) -> Generator[dict, None, None]:
    """Stream SSE events from /api/query. Yields parsed event dicts.

    Raises httpx.HTTPError on connection failure or non-2xx response.
    Story 5.3 wraps this in try/except for user-visible error handling.
    """
    with httpx.Client(timeout=httpx.Timeout(connect=5, read=90, write=5, pool=5)) as client:
        with client.stream("POST", QUERY_ENDPOINT, json={"query": query_text}) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                event = _parse_sse_line(line)
                if event is not None:
                    yield event


def _make_token_generator(
    events: Iterable[dict],
    state: dict,
) -> Generator[str, None, None]:
    """Convert SSE event dicts into a string generator for st.write_stream.

    Side effects on state dict (mutated in place):
      state["citations"] — list of citation event dicts (for Story 5.2)
      state["error"]     — error message string, or None

    Yields token content strings. Citation and done events are consumed
    silently. Error events emit a visible warning string.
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
        # "done" — stream ends naturally; nothing to yield


# ── Citation card helpers ─────────────────────────────────────────────────────


def _citation_card_html(c: dict) -> str:
    """Return the markdown/HTML string for a single citation card.

    Pure function — no Streamlit calls. Handles all missing/None fields gracefully.
    Drive link rendered as target="_blank" anchor; Drive handles permission errors (FR29).
    """
    filename = _html.escape(c.get("filename") or "Unbekannte Datei")
    page_start = c.get("page_start")
    page_end = c.get("page_end")
    url = _html.escape(c.get("web_view_link") or "", quote=True)

    if page_start is not None and page_end is not None and page_start <= page_end:
        page_label = (
            f"S.&nbsp;{page_start}"
            if page_start == page_end
            else f"S.&nbsp;{page_start}–{page_end}"
        )
    else:
        page_label = ""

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




st.set_page_config(
    page_title="Rag Nord — LARP Wissenssuche",
    page_icon="📚",
    layout="centered",
)
st.title("📚 Rag Nord Wissenssuche")

# Session state initialisation — keys only created if missing
if "messages" not in st.session_state:
    # Each entry: {"role": "user"|"assistant", "content": str, "citations": list}
    # Story 5.2 renders citation cards from entries["citations"]
    st.session_state.messages = []
if "streaming" not in st.session_state:
    st.session_state.streaming = False
if "pending_query" not in st.session_state:
    st.session_state.pending_query = None

# ── Chat history ──────────────────────────────────────────────────────────────

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.write(msg["content"])
        if msg["role"] == "assistant":
            _render_citation_cards(msg.get("citations", []))

# ── Query input ───────────────────────────────────────────────────────────────

query = st.chat_input(
    "Deine Frage auf Deutsch...",
    disabled=st.session_state.streaming,
)

# User submitted a new query → store as pending and rerun with input disabled
if query:
    st.session_state.pending_query = query
    st.session_state.streaming = True
    st.rerun()

# ── Streaming ─────────────────────────────────────────────────────────────────

if st.session_state.streaming and st.session_state.pending_query:
    q = st.session_state.pending_query
    try:
        # Append and render user message inside try so duplicates can't accumulate
        # across crash-reruns (finally always clears the pending state).
        st.session_state.messages.append({"role": "user", "content": q, "citations": []})
        with st.chat_message("user"):
            st.write(q)

        # Stream assistant response
        state: dict = {"citations": [], "error": None}
        events = _iter_sse_events(q)
        with st.chat_message("assistant"):
            response_text = st.write_stream(_make_token_generator(events, state))

        # Persist completed response + citations (Story 5.2 renders citations from here)
        st.session_state.messages.append({
            "role": "assistant",
            "content": response_text or "",
            "citations": state["citations"],
        })
    except Exception as exc:
        # Remove the orphaned user message that was already appended
        if st.session_state.messages and st.session_state.messages[-1]["role"] == "user":
            st.session_state.messages.pop()
        st.error(f"Verbindungsfehler: {exc}")
    finally:
        # Always reset streaming flags — prevents UI hard-lock on any exception
        st.session_state.streaming = False
        st.session_state.pending_query = None
        st.rerun()
