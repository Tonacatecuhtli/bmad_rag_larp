"""Tests for rag_nord/query/retriever.py.

All external dependencies (encoder, chroma, store) are mocked — no real
model or DB is loaded in these tests.
"""
from __future__ import annotations

from unittest.mock import MagicMock, call, patch

import pytest
import structlog.testing

from rag_nord.metadata.store import ChunkRecord
from rag_nord.query.retriever import RetrieveResult, retrieve


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def mock_count_tokens():
    """Patch count_tokens for all tests so no model is loaded.
    Returns 10 by default (well under the 512-token limit).
    Override in individual tests with a higher return_value to test truncation.
    """
    with patch("rag_nord.query.retriever.encoder.count_tokens", return_value=10):
        yield


def _make_chunk_record(**overrides) -> ChunkRecord:
    defaults = dict(
        chunk_id="file_001_0000",
        source_file_id="file_001",
        filename="Codex III.pdf",
        web_view_link="https://drive.google.com/file/d/abc",
        page_number=5,
        chunk_index=0,
        token_count=100,
        content_hash="abc123",
        ingest_timestamp="2026-01-01T00:00:00Z",
        chunk_text="Die Inquisition des Ordensrats tagt im Morgengrauen.",
    )
    defaults.update(overrides)
    return ChunkRecord(**defaults)


def _make_chroma_result(**overrides) -> dict:
    defaults = dict(
        chunk_id="file_001_0000",
        distance=0.15,
        document="Die Inquisition des Ordensrats tagt im Morgengrauen.",
        source_file_id="file_001",
        filename="Codex III.pdf",
        page_number=5,
        chunk_index=0,
        web_view_link="https://drive.google.com/file/d/abc",
    )
    defaults.update(overrides)
    return defaults


# ── AC1: Semantic hit ──────────────────────────────────────────────────────────

@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_semantic_hit_returns_chunks(mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1, 0.2, 0.3]
    mock_chroma_query.return_value = [_make_chroma_result()]

    result = retrieve("Was ist der Codex?")

    assert isinstance(result, RetrieveResult)
    assert len(result.chunks) == 1
    assert result.fallback_used is False
    assert result.no_match is False


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_semantic_hit_uses_query_mode(mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [_make_chroma_result()]

    retrieve("Was ist der Codex?")

    mock_encode.assert_called_once_with("Was ist der Codex?", mode="query")


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_semantic_hit_does_not_call_fallback(mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [_make_chroma_result()]

    retrieve("Was ist der Codex?")

    mock_search.assert_not_called()


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_semantic_hit_uses_retrieval_top_k(mock_encode, mock_chroma_query, mock_search):
    from config.settings import settings

    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [_make_chroma_result()]

    retrieve("test")

    mock_chroma_query.assert_called_once_with([0.1], n_results=settings.RETRIEVAL_TOP_K)


# ── AC2: Fallback trigger ──────────────────────────────────────────────────────

@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_fallback_triggered_when_semantic_empty(mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    mock_search.return_value = [_make_chunk_record()]

    result = retrieve("Gawan")

    assert result.fallback_used is True
    assert result.no_match is False
    assert len(result.chunks) == 1
    mock_search.assert_called_once()


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_fallback_result_dict_shape(mock_encode, mock_chroma_query, mock_search):
    """Fallback result dicts must match Chroma result shape."""
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    record = _make_chunk_record()
    mock_search.return_value = [record]

    result = retrieve("Gawan")

    chunk = result.chunks[0]
    assert chunk["chunk_id"] == record.chunk_id
    assert chunk["distance"] is None
    assert chunk["document"] == record.chunk_text
    assert chunk["source_file_id"] == record.source_file_id
    assert chunk["filename"] == record.filename
    assert chunk["page_number"] == record.page_number
    assert chunk["chunk_index"] == record.chunk_index
    assert chunk["web_view_link"] == record.web_view_link


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_fallback_web_view_link_none_becomes_empty_string(mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    record = _make_chunk_record(web_view_link=None)
    mock_search.return_value = [record]

    result = retrieve("test")

    assert result.chunks[0]["web_view_link"] == ""


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_fallback_uses_retrieval_top_k(mock_encode, mock_chroma_query, mock_search):
    from config.settings import settings

    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    mock_search.return_value = [_make_chunk_record()]

    retrieve("Gawan")

    mock_search.assert_called_once_with("Gawan", limit=settings.RETRIEVAL_TOP_K)


# ── AC3: No-match ──────────────────────────────────────────────────────────────

@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_no_match_when_both_empty(mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    mock_search.return_value = []

    result = retrieve("xyzzy_nonexistent_term")

    assert result.no_match is True
    assert result.chunks == []
    assert result.fallback_used is True


# ── AC4: Query length validation ───────────────────────────────────────────────

@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_query_too_long_raises_before_encode(mock_encode, mock_chroma_query, mock_search):
    from config.settings import settings

    long_query = "a" * (settings.QUERY_MAX_LEN + 1)

    with pytest.raises(ValueError, match="exceeds limit"):
        retrieve(long_query)

    mock_encode.assert_not_called()
    mock_chroma_query.assert_not_called()
    mock_search.assert_not_called()


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_query_at_exact_max_len_passes(mock_encode, mock_chroma_query, mock_search):
    from config.settings import settings

    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [_make_chroma_result()]

    exact_query = "a" * settings.QUERY_MAX_LEN
    result = retrieve(exact_query)  # must not raise

    assert result is not None
    mock_encode.assert_called_once()


# ── Mode guard: passage NEVER used ────────────────────────────────────────────

@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_passage_mode_never_used(mock_encode, mock_chroma_query, mock_search):
    """encoder.encode must never be called with mode='passage' in the retriever."""
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    mock_search.return_value = []

    retrieve("test query")

    for c in mock_encode.call_args_list:
        assert c.kwargs.get("mode") != "passage" or c.args[1:2] != ("passage",), (
            "encoder.encode was called with mode='passage' — only 'query' is valid in retriever"
        )
    # More direct assertion: the one call must have mode="query"
    mock_encode.assert_called_once_with("test query", mode="query")


# ── Structlog events ───────────────────────────────────────────────────────────

@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_structlog_semantic_hit_events(mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [_make_chroma_result()]

    with structlog.testing.capture_logs() as cap:
        retrieve("Was ist der Codex?")

    events = [e["event"] for e in cap]
    assert "retriever.query" in events
    assert "retriever.semantic_hit" in events
    assert "retriever.fallback_triggered" not in events


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_structlog_fallback_events(mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    mock_search.return_value = [_make_chunk_record()]

    with structlog.testing.capture_logs() as cap:
        retrieve("Gawan")

    events = [e["event"] for e in cap]
    assert "retriever.fallback_triggered" in events
    assert "retriever.fallback_hit" in events
    assert "retriever.semantic_hit" not in events


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_structlog_no_match_event(mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    mock_search.return_value = []

    with structlog.testing.capture_logs() as cap:
        retrieve("xyzzy_nonexistent")

    events = [e["event"] for e in cap]
    assert "retriever.no_match" in events


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_structlog_query_len_logged(mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [_make_chroma_result()]

    query = "Was ist der Codex?"
    with structlog.testing.capture_logs() as cap:
        retrieve(query)

    query_log = next(e for e in cap if e["event"] == "retriever.query")
    assert query_log["query_len"] == len(query)


# ── New patch tests ────────────────────────────────────────────────────────────

@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_empty_query_raises_before_encode(mock_encode, mock_chroma_query, mock_search):
    with pytest.raises(ValueError, match="empty"):
        retrieve("")
    mock_encode.assert_not_called()


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_whitespace_only_query_raises(mock_encode, mock_chroma_query, mock_search):
    with pytest.raises(ValueError, match="empty"):
        retrieve("   ")
    mock_encode.assert_not_called()


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_semantic_web_view_link_none_normalised(mock_encode, mock_chroma_query, mock_search):
    """web_view_link=None in Chroma result must become '' in returned chunk."""
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [_make_chroma_result(web_view_link=None)]

    result = retrieve("Was ist der Codex?")

    assert result.chunks[0]["web_view_link"] == ""


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_fallback_page_number_none_becomes_minus_one(mock_encode, mock_chroma_query, mock_search):
    """page_number=None in SQLite ChunkRecord must become -1 in the returned chunk dict."""
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    record = _make_chunk_record(page_number=None)
    mock_search.return_value = [record]

    result = retrieve("test")

    assert result.chunks[0]["page_number"] == -1


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_multiword_fallback_splits_and_deduplicates(mock_encode, mock_chroma_query, mock_search):
    """Multi-word query: each word > 2 chars triggers one search_chunks_by_text call;
    duplicate chunk_ids across words are deduplicated."""
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []

    shared = _make_chunk_record(chunk_id="file_001_0000")
    unique = _make_chunk_record(chunk_id="file_001_0001")
    # "Gawan" returns shared; "Ordensburg" returns shared + unique
    mock_search.side_effect = [
        [shared],
        [shared, unique],
    ]

    result = retrieve("Gawan Ordensburg")

    assert mock_search.call_count == 2
    assert len(result.chunks) == 2  # deduplicated: shared + unique
    ids = {c["chunk_id"] for c in result.chunks}
    assert ids == {"file_001_0000", "file_001_0001"}


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_multiword_fallback_skips_short_words(mock_encode, mock_chroma_query, mock_search):
    """Words of 2 chars or fewer are skipped in the per-word fallback search."""
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    mock_search.return_value = [_make_chunk_record()]

    # "im" (2 chars) and "an" (2 chars) should be skipped; only "Gawan" searched
    retrieve("Gawan im an")

    mock_search.assert_called_once_with("Gawan", limit=pytest.approx(10, abs=100))


# ── Token truncation warning ───────────────────────────────────────────────────

@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
@patch("rag_nord.query.retriever.encoder.count_tokens", return_value=10)
def test_no_truncation_flag_when_under_limit(mock_ct, mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [_make_chroma_result()]

    result = retrieve("Kurze Anfrage")

    assert result.query_truncated is False


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
@patch("rag_nord.query.retriever.encoder.count_tokens", return_value=600)
def test_truncation_flag_set_when_over_limit(mock_ct, mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [_make_chroma_result()]

    result = retrieve("Sehr langer Query")

    assert result.query_truncated is True


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
@patch("rag_nord.query.retriever.encoder.count_tokens", return_value=600)
def test_truncation_flag_propagates_through_fallback_path(mock_ct, mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    mock_search.return_value = [_make_chunk_record()]

    result = retrieve("Langer Fallback")

    assert result.query_truncated is True
    assert result.fallback_used is True


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
@patch("rag_nord.query.retriever.encoder.count_tokens", return_value=600)
def test_truncation_flag_propagates_through_no_match_path(mock_ct, mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = []
    mock_search.return_value = []

    result = retrieve("Langer Query ohne Treffer")

    assert result.query_truncated is True
    assert result.no_match is True


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
@patch("rag_nord.query.retriever.encoder.count_tokens", return_value=600)
def test_truncation_warning_logged(mock_ct, mock_encode, mock_chroma_query, mock_search):
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [_make_chroma_result()]

    with structlog.testing.capture_logs() as cap:
        retrieve("Sehr langer Query")

    events = [e["event"] for e in cap]
    assert "retriever.query_truncated" in events
    warn_log = next(e for e in cap if e["event"] == "retriever.query_truncated")
    assert warn_log["token_count"] == 600


# ── Distance threshold filtering ───────────────────────────────────────────────

@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_distance_threshold_filters_results_within_threshold(mock_encode, mock_chroma_query, mock_search):
    """Chunks within the threshold are returned; those beyond are dropped."""
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [
        _make_chroma_result(chunk_id="a", distance=0.2),
        _make_chroma_result(chunk_id="b", distance=0.7),  # beyond default 0.5 threshold
    ]

    result = retrieve("Gute Anfrage")

    assert result.no_match is False
    assert result.fallback_used is False
    assert len(result.chunks) == 1
    assert result.chunks[0]["chunk_id"] == "a"


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_distance_threshold_all_exceeded_triggers_fallback(mock_encode, mock_chroma_query, mock_search):
    """When all semantic results exceed the threshold, the fallback path is tried."""
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [
        _make_chroma_result(chunk_id="a", distance=0.8),
        _make_chroma_result(chunk_id="b", distance=0.9),
    ]
    mock_search.return_value = [_make_chunk_record()]

    result = retrieve("Unbekannte Anfrage")

    assert result.fallback_used is True
    assert result.no_match is False


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_distance_threshold_all_exceeded_fallback_empty_is_no_match(mock_encode, mock_chroma_query, mock_search):
    """When threshold filters out everything and fallback also finds nothing → no_match."""
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [
        _make_chroma_result(chunk_id="a", distance=0.8),
    ]
    mock_search.return_value = []

    result = retrieve("Komplett unbekannt")

    assert result.no_match is True


@patch("rag_nord.query.retriever.store.search_chunks_by_text")
@patch("rag_nord.query.retriever.chroma.query")
@patch("rag_nord.query.retriever.encoder.encode")
def test_distance_threshold_logs_when_exceeded(mock_encode, mock_chroma_query, mock_search):
    """A distance_threshold_exceeded log event is emitted when all results are filtered."""
    mock_encode.return_value = [0.1]
    mock_chroma_query.return_value = [
        _make_chroma_result(chunk_id="a", distance=0.9),
    ]
    mock_search.return_value = []

    with structlog.testing.capture_logs() as cap:
        retrieve("Weit entfernte Anfrage")

    assert any(e["event"] == "retriever.distance_threshold_exceeded" for e in cap)
