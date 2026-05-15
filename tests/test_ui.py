"""Tests for ui/app.py — SSE parsing helpers and citation card HTML.

Only tests pure/mockable functions (_parse_sse_line, _make_token_generator,
_citation_card_html, _iter_sse_events). Streamlit widget tests are omitted — fragile
for streaming and require a browser-like runner; manual verification is used for AC UI flows.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx
import pytest

from ui.app import _citation_card_html, _iter_sse_events, _load_history, _make_token_generator, _parse_sse_line, _save_history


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
    """Error event → state['error'] populated, NO tokens yielded (rendered via st.error)."""
    events = [{"type": "error", "message": "LLM timeout after 60s"}]
    state = {"citations": [], "error": None}
    tokens = list(_make_token_generator(events, state))
    assert state["error"] == "LLM timeout after 60s"
    assert tokens == []  # error rendered via st.error(), not as streamed text


def test_make_token_generator_handles_status_event():
    """Status event → no token yielded, placeholder.markdown() called with message, message accumulated in state."""
    placeholder = MagicMock()
    events = [{"type": "status", "message": "🔍 Durchsuche Wissenskorpus..."}]
    state = {"citations": [], "error": None, "status_placeholder": placeholder}
    tokens = list(_make_token_generator(events, state))
    assert tokens == []
    placeholder.markdown.assert_called_once_with("🔍 Durchsuche Wissenskorpus...")
    assert state["status_messages"] == ["🔍 Durchsuche Wissenskorpus..."]


def test_make_token_generator_accumulates_multiple_status_messages():
    """Multiple status events → all accumulated; placeholder updated with full joined text each time."""
    placeholder = MagicMock()
    events = [
        {"type": "status", "message": "🔍 Durchsuche Wissenskorpus..."},
        {"type": "status", "message": "📚 3 relevante gefunden — generiere Antwort..."},
    ]
    state = {"citations": [], "error": None, "status_placeholder": placeholder}
    tokens = list(_make_token_generator(events, state))
    assert tokens == []
    assert state["status_messages"] == [
        "🔍 Durchsuche Wissenskorpus...",
        "📚 3 relevante gefunden — generiere Antwort...",
    ]
    assert placeholder.markdown.call_count == 2
    placeholder.markdown.assert_called_with(
        "🔍 Durchsuche Wissenskorpus...\n\n📚 3 relevante gefunden — generiere Antwort..."
    )


def test_make_token_generator_clears_status_on_first_token():
    """First token clears the status placeholder and sets it to None (prevents double-clear)."""
    placeholder = MagicMock()
    events = [
        {"type": "status", "message": "🔍 Suche..."},
        {"type": "token", "content": "Hallo"},
        {"type": "token", "content": " Welt"},
    ]
    state = {"citations": [], "error": None, "status_placeholder": placeholder}
    tokens = list(_make_token_generator(events, state))
    assert tokens == ["Hallo", " Welt"]
    placeholder.empty.assert_called_once()
    assert state["status_placeholder"] is None  # nulled after first clear
    assert state["status_messages"] == ["🔍 Suche..."]


def test_make_token_generator_handles_status_event_no_placeholder():
    """Status event with no placeholder → no token yielded, no error, message still accumulated."""
    events = [{"type": "status", "message": "🔍 Searching..."}]
    state = {"citations": [], "error": None, "status_placeholder": None}
    tokens = list(_make_token_generator(events, state))
    assert tokens == []
    assert state["status_messages"] == ["🔍 Searching..."]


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

# ── _citation_card_html ───────────────────────────────────────────────────────


def test_citation_card_html_all_fields():
    """All fields present → HTML anchor with filename, page range."""
    c = {
        "type": "citation",
        "filename": "Codex III.pdf",
        "page_start": 14,
        "page_end": 15,
        "snippet": "Die Magie...",
        "web_view_link": "https://drive.google.com/file/d/abc/view",
    }
    html = _citation_card_html(c, index=1)
    assert "Codex III.pdf" in html
    assert 'href="https://drive.google.com/file/d/abc/view"' in html
    assert 'target="_blank"' in html
    assert "14" in html
    assert "15" in html


def test_citation_card_html_page_start_equals_end():
    """page_start == page_end → 'S. N' (not 'S. N–N')."""
    c = {"filename": "A.pdf", "page_start": 7, "page_end": 7, "web_view_link": "https://x"}
    html = _citation_card_html(c, index=1)
    assert "7" in html
    # Should not show a range like "7–7"
    assert "7–7" not in html


def test_citation_card_html_page_range():
    """page_start != page_end → 'S. N–M' range."""
    c = {"filename": "B.pdf", "page_start": 3, "page_end": 5, "web_view_link": "https://x"}
    html = _citation_card_html(c, index=1)
    assert "3" in html
    assert "5" in html


def test_citation_card_html_no_web_view_link():
    """Missing web_view_link → plain text filename, no <a> tag."""
    c = {"filename": "Kein Link.pdf", "page_start": 1, "page_end": 1}
    html = _citation_card_html(c, index=1)
    assert "Kein Link.pdf" in html
    assert "<a" not in html


def test_citation_card_html_empty_web_view_link():
    """Empty string web_view_link → plain text filename, no <a> tag."""
    c = {"filename": "Leer.pdf", "page_start": 1, "page_end": 2, "web_view_link": ""}
    html = _citation_card_html(c, index=1)
    assert "Leer.pdf" in html
    assert "<a" not in html


def test_citation_card_html_missing_page_numbers():
    """page_start/page_end absent → no page label in output."""
    c = {"filename": "NoPg.pdf", "web_view_link": "https://x"}
    html = _citation_card_html(c, index=1)
    assert "NoPg.pdf" in html
    # No 'S.' prefix if pages unknown
    assert "S." not in html


def test_citation_card_html_missing_filename():
    """filename absent → fallback 'Unbekannte Datei'."""
    c = {"page_start": 1, "page_end": 2, "web_view_link": "https://x"}
    html = _citation_card_html(c, index=1)
    assert "Unbekannte Datei" in html


def test_citation_card_html_empty_dict():
    """Empty dict → returns a non-empty string without raising."""
    html = _citation_card_html({}, index=1)
    assert isinstance(html, str)
    assert len(html) > 0


def test_citation_card_html_filename_html_escaped():
    """filename with HTML special chars is escaped — no raw HTML injected."""
    c = {"filename": "<script>alert(1)</script>.pdf", "web_view_link": "https://x"}
    html = _citation_card_html(c, index=1)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_citation_card_html_filename_ampersand_escaped():
    """filename with '&' is HTML-escaped to '&amp;'."""
    c = {"filename": "Budget & Planung.pdf", "web_view_link": "https://x"}
    html = _citation_card_html(c, index=1)
    assert "Budget &amp; Planung.pdf" in html
    assert "Budget & Planung" not in html


def test_citation_card_html_url_quote_escaped():
    """url with double-quote is attribute-escaped — no attribute boundary break."""
    c = {"filename": "X.pdf", "web_view_link": 'https://drive.google.com/?q="evil"'}
    html = _citation_card_html(c, index=1)
    assert '"evil"' not in html
    assert "&quot;" in html


def test_citation_card_html_inverted_page_range_suppressed():
    """page_start > page_end → page label suppressed (no nonsensical range rendered)."""
    c = {"filename": "X.pdf", "page_start": 10, "page_end": 3, "web_view_link": "https://x"}
    html = _citation_card_html(c, index=1)
    assert "S." not in html



# ── _load_history / _save_history ────────────────────────────────────────────


def test_load_history_missing_file(tmp_path, monkeypatch):
    """Missing file → returns empty list, no exception."""
    import ui.app as app_module
    monkeypatch.setattr(app_module, "HISTORY_FILE", tmp_path / "chat_history.json")
    assert app_module._load_history() == []


def test_load_history_corrupt_json(tmp_path, monkeypatch):
    """Corrupt JSON → returns empty list, no exception."""
    import ui.app as app_module
    f = tmp_path / "chat_history.json"
    f.write_text("not valid json{{{", encoding="utf-8")
    monkeypatch.setattr(app_module, "HISTORY_FILE", f)
    assert app_module._load_history() == []


def test_load_history_non_list_json(tmp_path, monkeypatch):
    """Valid JSON but not a list (e.g. a dict) → returns empty list."""
    import ui.app as app_module
    f = tmp_path / "chat_history.json"
    f.write_text('{"role": "user"}', encoding="utf-8")
    monkeypatch.setattr(app_module, "HISTORY_FILE", f)
    assert app_module._load_history() == []


def test_load_history_valid(tmp_path, monkeypatch):
    """Valid JSON → returns parsed list."""
    import json
    import ui.app as app_module
    messages = [{"role": "user", "content": "Hallo", "citations": []}]
    f = tmp_path / "chat_history.json"
    f.write_text(json.dumps(messages), encoding="utf-8")
    monkeypatch.setattr(app_module, "HISTORY_FILE", f)
    assert app_module._load_history() == messages


def test_save_history_atomic(tmp_path, monkeypatch):
    """Save writes correct content, tmp file is removed after rename."""
    import json
    import ui.app as app_module
    dest = tmp_path / "chat_history.json"
    monkeypatch.setattr(app_module, "HISTORY_FILE", dest)
    messages = [{"role": "assistant", "content": "Straße", "citations": []}]
    app_module._save_history(messages)
    assert dest.exists()
    assert not (tmp_path / "chat_history.json.tmp").exists()
    assert json.loads(dest.read_text(encoding="utf-8")) == messages


# ── _iter_sse_events ──────────────────────────────────────────────────────────


def _make_mock_httpx_client(lines: list[str]):
    """Helper: build a mock httpx.Client that returns the given SSE lines."""
    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.iter_lines.return_value = iter(lines)
    mock_response.__enter__ = lambda s: s
    mock_response.__exit__ = MagicMock(return_value=False)

    mock_stream_ctx = MagicMock()
    mock_stream_ctx.__enter__ = lambda s: mock_response
    mock_stream_ctx.__exit__ = MagicMock(return_value=False)

    mock_client = MagicMock()
    mock_client.stream.return_value = mock_stream_ctx
    mock_client.__enter__ = lambda s: s
    mock_client.__exit__ = MagicMock(return_value=False)
    return mock_client


def test_iter_sse_events_yields_parsed_events():
    """Mock SSE lines → parsed event dicts yielded in order."""
    lines = [
        'data: {"type": "token", "content": "Hallo"}',
        "",
        'data: {"type": "done"}',
    ]
    with patch("ui.app.httpx.Client", return_value=_make_mock_httpx_client(lines)):
        events = list(_iter_sse_events("Test"))
    assert events == [{"type": "token", "content": "Hallo"}, {"type": "done"}]


def test_iter_sse_events_skips_non_data_lines():
    """Comment lines and blank lines are silently skipped."""
    lines = [
        ": keep-alive",
        "",
        'data: {"type": "token", "content": "Hallo"}',
        "id: 1",
        'data: {"type": "done"}',
    ]
    with patch("ui.app.httpx.Client", return_value=_make_mock_httpx_client(lines)):
        events = list(_iter_sse_events("Test"))
    assert len(events) == 2
    assert events[0]["type"] == "token"
    assert events[1]["type"] == "done"


def test_iter_sse_events_connect_error_propagates():
    """httpx.ConnectError propagates so the streaming block can catch it."""
    mock_client = MagicMock()
    mock_client.__enter__ = MagicMock(side_effect=httpx.ConnectError("refused"))
    mock_client.__exit__ = MagicMock(return_value=False)
    with patch("ui.app.httpx.Client", return_value=mock_client):
        with pytest.raises(httpx.ConnectError):
            list(_iter_sse_events("Test"))
