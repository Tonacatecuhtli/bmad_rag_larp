"""Tests for rag_nord/query/generator.py.

All external dependencies (httpx, Jinja2 template loading) are mocked.
No real Ollama server or model is required.
"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import structlog.testing

from rag_nord.query.generator import (
    _build_citations,
    _format_context,
    _NO_ANSWER_SENTINEL,
    generate,
)
from rag_nord.query.retriever import RetrieveResult


# ── Fixtures & helpers ────────────────────────────────────────────────────────

def _make_chunk(**overrides) -> dict:
    defaults = dict(
        chunk_id="file_001_0000",
        source_file_id="file_001",
        filename="Codex III.pdf",
        web_view_link="https://drive.google.com/file/d/abc",
        page_number=5,
        chunk_index=0,
        distance=0.15,
        document="Die Inquisition des Ordensrats tagt im Morgengrauen.",
    )
    defaults.update(overrides)
    return defaults


def _make_stream_mock(lines: list[str]):
    """Build a mock for httpx.AsyncClient used as a double context manager:
    `async with AsyncClient(...) as client:  async with client.stream(...) as resp:`
    """
    mock_response = AsyncMock()
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=False)
    mock_response.raise_for_status = MagicMock()

    async def _aiter_lines():
        for line in lines:
            yield line

    mock_response.aiter_lines = _aiter_lines

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.stream = MagicMock(return_value=mock_response)
    return mock_client


OLLAMA_LINES = [
    '{"response": "Die", "done": false}',
    '{"response": " Inquisition", "done": false}',
    '{"response": "", "done": true}',
]

OLLAMA_CHAT_LINES = [
    '{"message": {"role": "assistant", "content": "Die"}, "done": false}',
    '{"message": {"role": "assistant", "content": " Inquisition"}, "done": false}',
    '{"message": {"role": "assistant", "content": ""}, "done": true}',
]

# Patch target: where AsyncClient is *used*, not defined.
_HTTPX_PATCH = "rag_nord.query.generator.httpx.AsyncClient"


# ── AC4: Null result fast path ────────────────────────────────────────────────

@patch(_HTTPX_PATCH)
async def test_no_match_yields_german_message_then_done(mock_client_cls):
    result = RetrieveResult(no_match=True)
    events = [e async for e in generate("Was ist der Codex?", result)]
    assert events[0] == {"type": "token", "content": _NO_ANSWER_SENTINEL}
    assert events[-1] == {"type": "done"}


@patch(_HTTPX_PATCH)
async def test_no_match_does_not_call_ollama(mock_client_cls):
    result = RetrieveResult(no_match=True)
    _ = [e async for e in generate("test", result)]
    mock_client_cls.assert_not_called()


@patch(_HTTPX_PATCH)
async def test_no_match_yields_no_citations(mock_client_cls):
    result = RetrieveResult(no_match=True)
    events = [e async for e in generate("test", result)]
    assert not any(e["type"] == "citation" for e in events)


# ── AC2: Token streaming ──────────────────────────────────────────────────────

@patch(_HTTPX_PATCH)
async def test_token_events_in_order(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("Was ist der Codex?", result)]
    token_events = [e for e in events if e["type"] == "token"]
    assert [e["content"] for e in token_events] == ["Die", " Inquisition"]


@patch(_HTTPX_PATCH)
async def test_empty_response_tokens_not_yielded(mock_client_cls):
    """Lines with response="" (the done line) must not produce token events."""
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    token_contents = [e["content"] for e in events if e["type"] == "token"]
    assert "" not in token_contents


@patch(_HTTPX_PATCH)
async def test_done_event_is_last(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    assert events[-1] == {"type": "done"}


@patch(_HTTPX_PATCH)
async def test_done_event_always_last_when_no_citations(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    result = RetrieveResult(chunks=[])
    events = [e async for e in generate("test", result)]
    assert events[-1] == {"type": "done"}


# ── AC3: Citation assembly ────────────────────────────────────────────────────

@patch(_HTTPX_PATCH)
async def test_citation_shape(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    chunk = _make_chunk()
    result = RetrieveResult(chunks=[chunk])
    events = [e async for e in generate("test", result)]
    citations = [e for e in events if e["type"] == "citation"]
    assert len(citations) == 1
    c = citations[0]
    assert c["filename"] == chunk["filename"]
    assert c["page_start"] == chunk["page_number"]
    assert c["page_end"] == chunk["page_number"]
    assert c["snippet"] == chunk["document"][:200]
    assert c["web_view_link"] == chunk["web_view_link"]


@patch(_HTTPX_PATCH)
async def test_citations_come_after_all_tokens(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    last_token_idx = max(i for i, e in enumerate(events) if e["type"] == "token")
    first_citation_idx = next(i for i, e in enumerate(events) if e["type"] == "citation")
    assert last_token_idx < first_citation_idx


@patch(_HTTPX_PATCH)
async def test_citation_deduplication(mock_client_cls):
    """Duplicate chunk_ids must produce only one citation."""
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    chunk = _make_chunk()
    result = RetrieveResult(chunks=[chunk, chunk])  # same chunk_id twice
    events = [e async for e in generate("test", result)]
    citations = [e for e in events if e["type"] == "citation"]
    assert len(citations) == 1


@patch(_HTTPX_PATCH)
async def test_multiple_distinct_citations(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    chunk_a = _make_chunk(chunk_id="a", filename="A.pdf", page_number=1, document="text A")
    chunk_b = _make_chunk(chunk_id="b", filename="B.pdf", page_number=2, document="text B")
    result = RetrieveResult(chunks=[chunk_a, chunk_b])
    events = [e async for e in generate("test", result)]
    citations = [e for e in events if e["type"] == "citation"]
    assert len(citations) == 2
    assert citations[0]["filename"] == "A.pdf"
    assert citations[1]["filename"] == "B.pdf"


@patch(_HTTPX_PATCH)
async def test_citation_snippet_truncated_at_200(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    long_doc = "x" * 500
    chunk = _make_chunk(document=long_doc)
    result = RetrieveResult(chunks=[chunk])
    events = [e async for e in generate("test", result)]
    citation = next(e for e in events if e["type"] == "citation")
    assert len(citation["snippet"]) == 200


@patch(_HTTPX_PATCH)
async def test_google_doc_page_number_minus_one_preserved(mock_client_cls):
    """page_number=-1 (Google Docs) must pass through unchanged to citations."""
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    chunk = _make_chunk(page_number=-1)
    result = RetrieveResult(chunks=[chunk])
    events = [e async for e in generate("test", result)]
    citation = next(e for e in events if e["type"] == "citation")
    assert citation["page_start"] == -1
    assert citation["page_end"] == -1


# ── AC5: Timeout handling ──────────────────────────────────────────────────────

@patch(_HTTPX_PATCH)
async def test_timeout_yields_error_event(mock_client_cls):
    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.stream = MagicMock(side_effect=httpx.ReadTimeout("timed out"))
    mock_client_cls.return_value = mock_client

    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    assert len(events) == 1
    assert events[0]["type"] == "error"
    assert "timeout" in events[0]["message"].lower()


@patch(_HTTPX_PATCH)
async def test_timeout_error_message_contains_seconds(mock_client_cls):
    from config.settings import settings

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.stream = MagicMock(side_effect=httpx.ReadTimeout("timed out"))
    mock_client_cls.return_value = mock_client

    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    assert str(settings.OLLAMA_REQUEST_TIMEOUT) in events[0]["message"]


@patch(_HTTPX_PATCH)
async def test_generic_exception_yields_error_event(mock_client_cls):
    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.stream = MagicMock(side_effect=RuntimeError("connection refused"))
    mock_client_cls.return_value = mock_client

    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    assert events[0]["type"] == "error"
    assert "connection refused" in events[0]["message"]


# ── AC1: Prompt assembly ──────────────────────────────────────────────────────

def test_format_context_includes_filename_and_page():
    chunk = _make_chunk(filename="Codex III.pdf", page_number=5, document="Textinhalt hier.")
    result = _format_context([chunk])
    assert "Codex III.pdf" in result
    assert "Seite 5" in result
    assert "Textinhalt hier." in result


def test_format_context_omits_page_for_google_doc():
    chunk = _make_chunk(filename="Regelwerk.gdoc", page_number=-1, document="Inhalt.")
    result = _format_context([chunk])
    assert "Regelwerk.gdoc" in result
    assert "Seite" not in result


def test_format_context_numbered():
    chunks = [
        _make_chunk(chunk_id="a", filename="A.pdf", document="Text A"),
        _make_chunk(chunk_id="b", filename="B.pdf", document="Text B"),
    ]
    result = _format_context(chunks)
    assert "[1]" in result
    assert "[2]" in result


@patch(_HTTPX_PATCH)
async def test_prompt_contains_query_and_context(mock_client_cls):
    """Verify the rendered prompt is passed to Ollama with query and context substituted."""
    captured = {}

    mock_response = AsyncMock()
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=False)
    mock_response.raise_for_status = MagicMock()

    async def _aiter_lines():
        yield '{"response": "Antwort.", "done": true}'

    mock_response.aiter_lines = _aiter_lines

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    def _capture_stream(method, url, json, **kwargs):
        captured["prompt"] = json.get("prompt", "")
        return mock_response

    mock_client.stream = MagicMock(side_effect=_capture_stream)
    mock_client_cls.return_value = mock_client

    chunk = _make_chunk(filename="Codex.pdf", document="Der Ordenskodex regelt...")
    result = RetrieveResult(chunks=[chunk])
    _ = [e async for e in generate("Was ist der Kodex?", result)]

    assert "Was ist der Kodex?" in captured["prompt"]
    assert "Codex.pdf" in captured["prompt"]


# ── Structlog events ───────────────────────────────────────────────────────────

@patch(_HTTPX_PATCH)
async def test_structlog_start_event(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    result = RetrieveResult(chunks=[_make_chunk()])
    with structlog.testing.capture_logs() as cap:
        _ = [e async for e in generate("test", result)]
    assert any(e["event"] == "generator.start" for e in cap)


@patch(_HTTPX_PATCH)
async def test_structlog_stream_complete_event(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    result = RetrieveResult(chunks=[_make_chunk()])
    with structlog.testing.capture_logs() as cap:
        _ = [e async for e in generate("test", result)]
    assert any(e["event"] == "generator.stream_complete" for e in cap)


@patch(_HTTPX_PATCH)
async def test_structlog_no_match_event(mock_client_cls):
    result = RetrieveResult(no_match=True)
    with structlog.testing.capture_logs() as cap:
        _ = [e async for e in generate("test", result)]
    assert any(e["event"] == "generator.no_match" for e in cap)


# ── Sentinel suppression: citations hidden when LLM signals "not found" ───────

def _make_sentinel_mock():
    """Return a stream mock whose LLM response is exactly the no-answer sentinel."""
    sentinel_json = json.dumps(_NO_ANSWER_SENTINEL)
    sentinel_lines = [
        f'{{"response": {sentinel_json}, "done": false}}',
        '{"response": "", "done": true}',
    ]
    return _make_stream_mock(sentinel_lines)


@patch(_HTTPX_PATCH)
async def test_sentinel_response_suppresses_citations(mock_client_cls):
    """When LLM returns the exact not-found sentinel, no citation events are emitted."""
    mock_client_cls.return_value = _make_sentinel_mock()
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("Was ist X?", result)]
    assert not any(e["type"] == "citation" for e in events)


@patch(_HTTPX_PATCH)
async def test_sentinel_response_still_yields_token_and_done(mock_client_cls):
    """Sentinel suppression must not swallow the token or done events."""
    mock_client_cls.return_value = _make_sentinel_mock()
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("Was ist X?", result)]
    assert any(e["type"] == "token" for e in events)
    assert events[-1] == {"type": "done"}


@patch(_HTTPX_PATCH)
async def test_normal_response_still_emits_citations(mock_client_cls):
    """A non-sentinel LLM response must still produce citation events."""
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    assert any(e["type"] == "citation" for e in events)


@patch(_HTTPX_PATCH)
async def test_partial_sentinel_does_not_suppress_citations(mock_client_cls):
    """A response that contains the sentinel mid-text must NOT suppress citations."""
    mid_text = json.dumps(f"Hinweis: {_NO_ANSWER_SENTINEL} Aber hier ist mehr.")
    partial_lines = [
        f'{{"response": {mid_text}, "done": false}}',
        '{"response": "", "done": true}',
    ]
    mock_client_cls.return_value = _make_stream_mock(partial_lines)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    assert any(e["type"] == "citation" for e in events)


@patch(_HTTPX_PATCH)
async def test_structlog_timeout_warning(mock_client_cls):
    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.stream = MagicMock(side_effect=httpx.ReadTimeout("timed out"))
    mock_client_cls.return_value = mock_client

    result = RetrieveResult(chunks=[_make_chunk()])
    with structlog.testing.capture_logs() as cap:
        _ = [e async for e in generate("test", result)]
    assert any(e["event"] == "generator.timeout" for e in cap)


@patch(_HTTPX_PATCH)
async def test_structlog_query_truncated_warning(mock_client_cls):
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_LINES)
    result = RetrieveResult(chunks=[_make_chunk()], query_truncated=True)
    with structlog.testing.capture_logs() as cap:
        _ = [e async for e in generate("test", result)]
    assert any(e["event"] == "generator.query_truncated_input" for e in cap)


# ── AC5 (extended): Timeout variants & in-stream errors ──────────────────────

@patch(_HTTPX_PATCH)
async def test_connect_timeout_yields_friendly_message(mock_client_cls):
    """httpx.ConnectTimeout (base TimeoutException) must produce the same friendly message as ReadTimeout."""
    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.stream = MagicMock(side_effect=httpx.ConnectTimeout("connect timed out"))
    mock_client_cls.return_value = mock_client

    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    assert events[0]["type"] == "error"
    assert "timeout" in events[0]["message"].lower()


@patch(_HTTPX_PATCH)
async def test_ollama_in_stream_error_body_yields_error_event(mock_client_cls):
    """{"error": "..."} in NDJSON stream must surface as an error event, not silent success."""
    mock_client_cls.return_value = _make_stream_mock(['{"error": "model not found"}'])
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    assert events[-1]["type"] == "error"
    assert "model not found" in events[-1]["message"]


@patch(_HTTPX_PATCH)
async def test_stream_without_done_signal_yields_error_event(mock_client_cls):
    """Stream that closes without {"done": true} must yield an error (truncated response)."""
    no_done_lines = [
        '{"response": "Die", "done": false}',
        '{"response": " Inquisition", "done": false}',
    ]
    mock_client_cls.return_value = _make_stream_mock(no_done_lines)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result)]
    assert events[-1]["type"] == "error"
    assert "truncated" in events[-1]["message"].lower()


# ── _build_citations unit tests ────────────────────────────────────────────────

def test_build_citations_returns_correct_type():
    chunk = _make_chunk()
    citations = _build_citations([chunk])
    assert all(c["type"] == "citation" for c in citations)


def test_build_citations_deduplicates():
    chunk = _make_chunk()
    citations = _build_citations([chunk, chunk])
    assert len(citations) == 1


def test_build_citations_empty_chunks():
    assert _build_citations([]) == []


# ── Story 6-2: History / chat mode ────────────────────────────────────────────

_HISTORY = [
    {"role": "user", "content": "Was ist Magie?"},
    {"role": "assistant", "content": "Magie ist eine Kraft..."},
]


def _make_capturing_stream_mock(lines: list[str], capture: dict):
    """Like _make_stream_mock but also records the URL and request JSON."""
    mock_response = AsyncMock()
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=False)
    mock_response.raise_for_status = MagicMock()

    async def _aiter_lines():
        for line in lines:
            yield line

    mock_response.aiter_lines = _aiter_lines

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    def _capture_stream(method, url, json, **kwargs):
        capture["url"] = url
        capture["json"] = json
        return mock_response

    mock_client.stream = MagicMock(side_effect=_capture_stream)
    return mock_client


@patch(_HTTPX_PATCH)
async def test_history_absent_uses_generate_endpoint(mock_client_cls):
    """No history → Ollama /api/generate endpoint."""
    capture = {}
    mock_client_cls.return_value = _make_capturing_stream_mock(OLLAMA_LINES, capture)
    result = RetrieveResult(chunks=[_make_chunk()])
    _ = [e async for e in generate("test", result)]
    assert capture["url"].endswith("/api/generate")


@patch(_HTTPX_PATCH)
async def test_history_empty_list_uses_generate_endpoint(mock_client_cls):
    """Explicitly empty history list → /api/generate (AC3 non-regression)."""
    capture = {}
    mock_client_cls.return_value = _make_capturing_stream_mock(OLLAMA_LINES, capture)
    result = RetrieveResult(chunks=[_make_chunk()])
    _ = [e async for e in generate("test", result, history=[])]
    assert capture["url"].endswith("/api/generate")


@patch(_HTTPX_PATCH)
async def test_history_present_uses_chat_endpoint(mock_client_cls):
    """Non-empty history → Ollama /api/chat endpoint."""
    capture = {}
    mock_client_cls.return_value = _make_capturing_stream_mock(OLLAMA_CHAT_LINES, capture)
    result = RetrieveResult(chunks=[_make_chunk()])
    _ = [e async for e in generate("Und die Kosten?", result, history=_HISTORY)]
    assert capture["url"].endswith("/api/chat")


@patch(_HTTPX_PATCH)
async def test_history_present_messages_structure(mock_client_cls):
    """Messages array = [system, *history, user_query]."""
    capture = {}
    mock_client_cls.return_value = _make_capturing_stream_mock(OLLAMA_CHAT_LINES, capture)
    result = RetrieveResult(chunks=[_make_chunk()])
    _ = [e async for e in generate("Und die Kosten?", result, history=_HISTORY)]
    messages = capture["json"]["messages"]
    assert len(messages) == len(_HISTORY) + 2  # system + history turns + user query
    assert messages[0]["role"] == "system"
    assert messages[1] == _HISTORY[0]
    assert messages[2] == _HISTORY[1]
    assert messages[-1] == {"role": "user", "content": "Und die Kosten?"}


@patch(_HTTPX_PATCH)
async def test_history_present_system_message_contains_context(mock_client_cls):
    """System message content must contain the formatted chunk context."""
    capture = {}
    mock_client_cls.return_value = _make_capturing_stream_mock(OLLAMA_CHAT_LINES, capture)
    chunk = _make_chunk(filename="Codex.pdf", document="Der Ordenskodex regelt...")
    result = RetrieveResult(chunks=[chunk])
    _ = [e async for e in generate("Und die Kosten?", result, history=_HISTORY)]
    system_content = capture["json"]["messages"][0]["content"]
    assert "Codex.pdf" in system_content
    assert "Der Ordenskodex regelt..." in system_content


@patch(_HTTPX_PATCH)
async def test_history_present_token_extraction_uses_message_content(mock_client_cls):
    """Chat-format token extraction reads data['message']['content']."""
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_CHAT_LINES)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result, history=_HISTORY)]
    token_events = [e for e in events if e["type"] == "token"]
    assert [e["content"] for e in token_events] == ["Die", " Inquisition"]


@patch(_HTTPX_PATCH)
async def test_history_present_done_event_last(mock_client_cls):
    """Chat path still ends with a done event."""
    mock_client_cls.return_value = _make_stream_mock(OLLAMA_CHAT_LINES)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result, history=_HISTORY)]
    assert events[-1] == {"type": "done"}


@patch(_HTTPX_PATCH)
async def test_no_match_fast_path_unaffected_by_history(mock_client_cls):
    """no_match=True → fast path regardless of history; Ollama never called."""
    result = RetrieveResult(no_match=True)
    events = [e async for e in generate("test", result, history=_HISTORY)]
    mock_client_cls.assert_not_called()
    assert events[0] == {"type": "token", "content": _NO_ANSWER_SENTINEL}
    assert events[-1] == {"type": "done"}


@patch(_HTTPX_PATCH)
async def test_chat_null_message_field_does_not_crash(mock_client_cls):
    """Ollama /api/chat done frame with explicit null 'message' must not AttributeError."""
    null_message_lines = [
        '{"message": {"role": "assistant", "content": "Antwort"}, "done": false}',
        '{"message": null, "done": true}',
    ]
    mock_client_cls.return_value = _make_stream_mock(null_message_lines)
    result = RetrieveResult(chunks=[_make_chunk()])
    events = [e async for e in generate("test", result, history=_HISTORY)]
    token_events = [e for e in events if e["type"] == "token"]
    assert [e["content"] for e in token_events] == ["Antwort"]
    assert events[-1] == {"type": "done"}

