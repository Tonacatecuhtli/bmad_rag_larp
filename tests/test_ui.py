"""Tests for ui/app.py — SSE parsing helpers.

Only tests pure/mockable functions (_parse_sse_line, _make_token_generator).
Streamlit widget tests are omitted — fragile for streaming and require a browser-like
runner; manual verification is used for AC1–AC3 / AC4 UI flows.
"""
from __future__ import annotations

import pytest

from ui.app import _make_token_generator, _parse_sse_line


# ── _parse_sse_line ───────────────────────────────────────────────────────────


def test_parse_sse_line_token_event():
    """Valid token data line → parsed dict."""
    line = 'data: {"type": "token", "content": "Die"}'
    result = _parse_sse_line(line)
    assert result == {"type": "token", "content": "Die"}


def test_parse_sse_line_done_event():
    """done event is parsed correctly."""
    result = _parse_sse_line('data: {"type": "done"}')
    assert result == {"type": "done"}


def test_parse_sse_line_citation_event():
    """Citation data line → parsed dict with all citation fields."""
    line = (
        'data: {"type": "citation", "filename": "Codex.pdf", '
        '"page_start": 1, "page_end": 2, "snippet": "...", "web_view_link": "https://x"}'
    )
    result = _parse_sse_line(line)
    assert result is not None
    assert result["type"] == "citation"
    assert result["filename"] == "Codex.pdf"


def test_parse_sse_line_error_event():
    """Error data line → parsed dict."""
    result = _parse_sse_line('data: {"type": "error", "message": "LLM timeout"}')
    assert result == {"type": "error", "message": "LLM timeout"}


def test_parse_sse_line_empty_string_returns_none():
    """Empty string (blank line separator) → None."""
    assert _parse_sse_line("") is None


def test_parse_sse_line_non_data_prefix_returns_none():
    """Lines without 'data: ' prefix → None."""
    assert _parse_sse_line("event: message") is None
    assert _parse_sse_line(": keep-alive") is None
    assert _parse_sse_line("id: 42") is None


def test_parse_sse_line_invalid_json_returns_none():
    """Malformed JSON after 'data: ' → None (no exception)."""
    assert _parse_sse_line("data: not valid json") is None
    assert _parse_sse_line("data: {incomplete") is None


def test_parse_sse_line_non_dict_json_returns_none():
    """Valid JSON that is not a dict (scalar, list) → None (guards AttributeError in generator)."""
    assert _parse_sse_line("data: 42") is None
    assert _parse_sse_line('data: "hello"') is None
    assert _parse_sse_line("data: [1, 2, 3]") is None
    assert _parse_sse_line("data: true") is None


def test_parse_sse_line_empty_data_prefix_returns_none():
    """'data: ' with nothing after → None (empty string is not valid JSON)."""
    assert _parse_sse_line("data: ") is None


# ── _make_token_generator ─────────────────────────────────────────────────────


def test_make_token_generator_yields_token_content():
    """Token events → content strings yielded in order."""
    events = [
        {"type": "token", "content": "Die"},
        {"type": "token", "content": " Magie"},
        {"type": "done"},
    ]
    state = {"citations": [], "error": None}
    result = list(_make_token_generator(events, state))
    assert result == ["Die", " Magie"]


def test_make_token_generator_collects_citations():
    """Citation events are added to state['citations'], not yielded."""
    citation = {
        "type": "citation",
        "filename": "Codex.pdf",
        "page_start": 1,
        "page_end": 2,
        "snippet": "text",
        "web_view_link": "https://x",
    }
    events = [{"type": "token", "content": "Antwort"}, citation, {"type": "done"}]
    state = {"citations": [], "error": None}
    tokens = list(_make_token_generator(events, state))
    assert tokens == ["Antwort"]
    assert len(state["citations"]) == 1
    assert state["citations"][0]["filename"] == "Codex.pdf"


def test_make_token_generator_handles_error_event():
    """Error event → state['error'] populated, error string yielded."""
    events = [{"type": "error", "message": "LLM timeout after 60s"}]
    state = {"citations": [], "error": None}
    tokens = list(_make_token_generator(events, state))
    assert state["error"] == "LLM timeout after 60s"
    assert len(tokens) == 1
    assert "LLM timeout after 60s" in tokens[0]


def test_make_token_generator_ignores_done_event():
    """Done event → nothing yielded, no exception."""
    events = [{"type": "done"}]
    state = {"citations": [], "error": None}
    tokens = list(_make_token_generator(events, state))
    assert tokens == []
    assert state["error"] is None


def test_make_token_generator_empty_content_yields_empty_string():
    """Token event with empty content → empty string yielded (not None)."""
    events = [{"type": "token", "content": ""}]
    state = {"citations": [], "error": None}
    tokens = list(_make_token_generator(events, state))
    assert tokens == [""]


def test_make_token_generator_multiple_citations():
    """Multiple citation events → all collected in state['citations']."""
    events = [
        {"type": "citation", "filename": "A.pdf", "page_start": 1, "page_end": 1,
         "snippet": "x", "web_view_link": "https://a"},
        {"type": "citation", "filename": "B.pdf", "page_start": 2, "page_end": 3,
         "snippet": "y", "web_view_link": "https://b"},
        {"type": "done"},
    ]
    state = {"citations": [], "error": None}
    tokens = list(_make_token_generator(events, state))
    assert tokens == []
    assert len(state["citations"]) == 2
    assert state["citations"][0]["filename"] == "A.pdf"
    assert state["citations"][1]["filename"] == "B.pdf"


def test_make_token_generator_empty_events():
    """Empty event stream → no output, state unchanged."""
    state = {"citations": [], "error": None}
    tokens = list(_make_token_generator([], state))
    assert tokens == []
    assert state == {"citations": [], "error": None}


def test_make_token_generator_mixed_sequence():
    """Realistic full sequence: tokens → citations → done."""
    events = [
        {"type": "token", "content": "Magie "},
        {"type": "token", "content": "ist "},
        {"type": "citation", "filename": "X.pdf", "page_start": 5, "page_end": 5,
         "snippet": "...", "web_view_link": "https://x"},
        {"type": "token", "content": "komplex."},
        {"type": "done"},
    ]
    state = {"citations": [], "error": None}
    tokens = list(_make_token_generator(events, state))
    assert tokens == ["Magie ", "ist ", "komplex."]
    assert len(state["citations"]) == 1
    assert state["error"] is None
