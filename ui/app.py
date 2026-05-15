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
from pathlib import Path

import httpx
import streamlit as st

# ── Config ────────────────────────────────────────────────────────────────────

API_BASE_URL = "http://localhost:8000"
QUERY_ENDPOINT = f"{API_BASE_URL}/api/query"
HISTORY_FILE = Path("data/chat_history.json")

# ── History persistence helpers ───────────────────────────────────────────────


def _load_history() -> list[dict]:
    """Load chat history from disk. Returns [] on missing, corrupt, or invalid file."""
    try:
        result = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return result if isinstance(result, list) else []
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save_history(messages: list[dict]) -> None:
    """Atomically write chat history to disk."""
    import os
    tmp = HISTORY_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, HISTORY_FILE)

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
      state["citations"]          — list of citation event dicts (for Story 5.2)
      state["error"]              — error message string, or None
      state["status_messages"]    — list of all status message strings (accumulated, preserved)
      state["status_placeholder"] — if not None, updated with all accumulated status messages

    Yields token content strings. Citation, status, and done events are consumed
    silently (status events update the placeholder instead). Error events are stored
    in state["error"] and rendered via st.error() in the streaming block and history loop.
    """
    for event in events:
        etype = event.get("type")
        if etype == "token":
            ph = state.get("status_placeholder")
            if ph is not None:
                ph.empty()
                state["status_placeholder"] = None  # prevent double-clear
            yield event.get("content", "")
        elif etype == "citation":
            state["citations"].append(event)
        elif etype == "error":
            state["error"] = event.get("message", "Unbekannter Fehler")
            # Error stored in state only — rendered via st.error() in streaming block and history loop
        elif etype == "status":
            msgs = state.setdefault("status_messages", [])
            msgs.append(event.get("message", ""))
            ph = state.get("status_placeholder")
            if ph is not None:
                ph.markdown("\n\n".join(msgs))
        # "done" — stream ends naturally; nothing to yield


# ── Citation card helpers ─────────────────────────────────────────────────────


def _partial_tracking_gen(gen: Iterable[str]) -> Generator[str, None, None]:
    """Wrap a token generator to track partial response in session state.

    Allows the finally block to save a partial answer when streaming is
    interrupted (e.g. via Streamlit's stop button).
    """
    st.session_state.partial_response = ""
    for token in gen:
        st.session_state.partial_response += token
        yield token


def _citation_card_html(c: dict, index: int) -> str:
    """Return the markdown/HTML string for a single citation card.

    Pure function — no Streamlit calls. Handles all missing/None fields gracefully.
    Drive link rendered as target="_blank" anchor; Drive handles permission errors (FR29).
    """
    filename = _html.escape(c.get("filename") or "Unbekannte Datei")
    page_start = c.get("page_start")
    page_end = c.get("page_end")
    url = _html.escape(c.get("web_view_link") or "", quote=True)

    page_label = ""
    if page_start is not None and page_end is not None:
        try:
            ps, pe = int(page_start), int(page_end)
            if ps <= pe:
                page_label = f"S.&nbsp;{ps}" if ps == pe else f"S.&nbsp;{ps}–{pe}"
        except (TypeError, ValueError):
            pass

    if url:
        name_part = (
            f'<a href="{url}" target="_blank" rel="noopener noreferrer">{filename}</a>'
        )
    else:
        name_part = filename

    parts = [f"[{index}]", "📄", name_part]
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

    def _render_one(c: dict, index: int) -> None:
        st.markdown(_citation_card_html(c, index), unsafe_allow_html=True)
        snippet = c.get("snippet")
        if snippet:
            st.caption(f'"{snippet}"')

    visible = citations[:5]
    overflow = citations[5:]

    for idx, c in enumerate(visible, start=1):
        _render_one(c, idx)

    if overflow:
        with st.expander(f"Weitere {len(overflow)} Quellen anzeigen"):
            for idx, c in enumerate(overflow, start=len(visible) + 1):
                _render_one(c, idx)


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
    st.session_state.messages = _load_history()
if "streaming" not in st.session_state:
    st.session_state.streaming = False
if "pending_query" not in st.session_state:
    st.session_state.pending_query = None
if "partial_response" not in st.session_state:
    st.session_state.partial_response = ""

# ── Chat history ──────────────────────────────────────────────────────────────

for i, msg in enumerate(st.session_state.messages):
    with st.chat_message(msg["role"]):
        for sm in msg.get("status_messages", []):
            st.caption(sm)
        st.write(msg["content"])
        if msg["role"] == "assistant":
            _render_citation_cards(msg.get("citations", []))
            if msg.get("error"):
                st.error(msg["error"])
            if msg.get("content"):
                if st.button("📋 Kopieren", key=f"copy_{i}"):
                    safe_content = json.dumps(msg["content"]).replace("</", "<\\/")
                    st.components.v1.html(
                        f"""<script>(function(){{
    var text={safe_content};
    function fb(t){{
        var a=document.createElement('textarea');
        a.value=t;a.style.cssText='position:fixed;top:0;left:0;opacity:0;';
        document.body.appendChild(a);a.focus();a.select();
        try{{document.execCommand('copy');}}catch(e){{}}
        document.body.removeChild(a);
    }}
    try{{
        var cb=(window.parent||window).navigator.clipboard;
        if(cb&&cb.writeText){{cb.writeText(text).catch(function(){{fb(text);}});}}
        else{{fb(text);}}
    }}catch(e){{fb(text);}}
}})();</script>""",
                        height=0,
                    )
                    st.toast("✅ Antwort kopiert!")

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

    _, stop_col = st.columns([10, 1])
    with stop_col:
        stop_clicked = st.button("⏹", help="Antwort stoppen", key="stop_btn")
    if stop_clicked:
        st.session_state.streaming = False
        st.session_state.pending_query = None
        st.rerun()

    state: dict = {"citations": [], "error": None, "status_placeholder": None, "status_messages": []}
    try:
        # Append and render user message inside try so duplicates can't accumulate
        # across crash-reruns (finally always clears the pending state).
        st.session_state.messages.append({"role": "user", "content": q, "citations": [], "error": None})
        with st.chat_message("user"):
            st.write(q)

        # Stream assistant response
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

        # Persist completed response + citations + error
        st.session_state.messages.append({
            "role": "assistant",
            "content": response_text or "",
            "citations": state["citations"],
            "error": state["error"],
            "status_messages": state["status_messages"],
        })
    except httpx.ConnectError:
        if state.get("status_placeholder") is not None:
            state["status_placeholder"].empty()
        st.session_state.messages.append({
            "role": "assistant",
            "content": "",
            "citations": [],
            "error": "Server nicht erreichbar — bitte prüfen ob `make serve` läuft.",
            "status_messages": state.get("status_messages", []),
        })
    except httpx.ReadTimeout:
        if state.get("status_placeholder") is not None:
            state["status_placeholder"].empty()
        st.session_state.messages.append({
            "role": "assistant",
            "content": "",
            "citations": [],
            "error": "Antwort-Timeout — das LLM hat zu lange gebraucht. Bitte nochmals versuchen.",
            "status_messages": state.get("status_messages", []),
        })
    except httpx.HTTPStatusError as exc:
        if state.get("status_placeholder") is not None:
            state["status_placeholder"].empty()
        st.session_state.messages.append({
            "role": "assistant",
            "content": "",
            "citations": [],
            "error": f"Server-Fehler {exc.response.status_code} — bitte Logs prüfen.",
            "status_messages": state.get("status_messages", []),
        })
    except Exception:
        if state.get("status_placeholder") is not None:
            state["status_placeholder"].empty()
        st.session_state.messages.append({
            "role": "assistant",
            "content": "",
            "citations": [],
            "error": "Unerwarteter Fehler — bitte Logs prüfen.",
            "status_messages": state.get("status_messages", []),
        })
    finally:
        # Clear status placeholder for StopException path (BaseException — not caught by except clauses)
        if state.get("status_placeholder") is not None:
            state["status_placeholder"].empty()
        # Save partial response if streaming was interrupted (user msg appended but no assistant yet)
        last = st.session_state.messages[-1] if st.session_state.messages else None
        if last and last["role"] == "user":
            partial = st.session_state.partial_response
            if partial:
                st.session_state.messages.append({
                    "role": "assistant",
                    "content": partial,
                    "citations": state["citations"],
                    "error": None,
                    "status_messages": state.get("status_messages", []),
                })
        st.session_state.partial_response = ""
        # Always reset streaming flags — prevents UI hard-lock on any exception
        _save_history(st.session_state.messages)
        st.session_state.streaming = False
        st.session_state.pending_query = None
        st.rerun()
