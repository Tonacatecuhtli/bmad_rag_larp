"""Tests for rag_nord/ingestion/chunker.py — pure functions, no I/O."""
from __future__ import annotations

import hashlib

import pytest

from rag_nord.ingestion.chunker import CHUNK_TOKENS, OVERLAP_TOKENS, chunk_document
from rag_nord.ingestion.extractor import ExtractionResult, PageText
from rag_nord.metadata.store import FileRecord


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_record(source_file_id: str = "f001",
                 web_view_link: str = "https://drive.google.com/file/f001") -> FileRecord:
    return FileRecord(
        source_file_id=source_file_id,
        filename="Codex.pdf",
        mime_type="application/pdf",
        modified_time="2024-01-01T00:00:00Z",
        folder_path="/LARP",
        web_view_link=web_view_link,
        format_priority=3,
        suppressed=False,
    )


def _make_result(pages: list[PageText],
                 source_file_id: str = "f001",
                 filename: str = "Codex.pdf") -> ExtractionResult:
    return ExtractionResult(
        source_file_id=source_file_id,
        filename=filename,
        pages=pages,
        content_hash="aabbcc",
        ocr_flagged=False,
    )


def _words(n: int, prefix: str = "word") -> str:
    return " ".join(f"{prefix}{i}" for i in range(n))


# ── Constants sanity ──────────────────────────────────────────────────────────

def test_constants_are_correct():
    assert CHUNK_TOKENS == 400
    assert OVERLAP_TOKENS == 50


# ── Empty / blank input ───────────────────────────────────────────────────────

def test_empty_pages_returns_empty_list():
    result = _make_result([])
    chunks = chunk_document(result, _make_record())
    assert chunks == []


def test_blank_text_returns_empty_list():
    pages = [PageText(page_number=1, text="   \n  ")]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    assert chunks == []


# ── Short text → single chunk ─────────────────────────────────────────────────

def test_short_text_produces_one_chunk():
    pages = [PageText(page_number=1, text="Hallo Welt")]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    assert len(chunks) == 1
    assert chunks[0].chunk_index == 0
    assert chunks[0].token_count == 2
    assert chunks[0].chunk_text == "Hallo Welt"


def test_single_chunk_token_count_matches_word_count():
    words = _words(50)
    pages = [PageText(page_number=1, text=words)]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    assert len(chunks) == 1
    assert chunks[0].token_count == 50


# ── Multiple chunks from long text ────────────────────────────────────────────

def test_long_text_produces_multiple_chunks():
    # 460 words → chunk 0: 400 words, chunk 1: 110 words (460 - (400-50))
    words = _words(460)
    pages = [PageText(page_number=1, text=words)]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    assert len(chunks) == 2
    assert chunks[0].token_count == 400
    assert chunks[1].token_count == 110


def test_exactly_400_words_produces_two_chunks():
    # Step = 400 - 50 = 350. idx=0 → chunk(400 words), idx=350 → chunk(50 words overlap)
    words = _words(400)
    pages = [PageText(page_number=1, text=words)]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    assert len(chunks) == 2
    assert chunks[0].token_count == 400
    assert chunks[1].token_count == 50


def test_401_words_produces_two_chunks():
    words = _words(401)
    pages = [PageText(page_number=1, text=words)]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    assert len(chunks) == 2
    # Second chunk: 401 - (400 - 50) = 51 words
    assert chunks[1].token_count == 51


def test_chunk_indices_are_sequential():
    words = _words(800)
    pages = [PageText(page_number=1, text=words)]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    for i, chunk in enumerate(chunks):
        assert chunk.chunk_index == i


# ── chunk_id format ───────────────────────────────────────────────────────────

def test_chunk_id_format():
    words = _words(10)
    pages = [PageText(page_number=1, text=words)]
    result = _make_result(pages, source_file_id="abc123")
    chunks = chunk_document(result, _make_record(source_file_id="abc123"))
    assert chunks[0].chunk_id == "abc123_0000"


def test_chunk_id_zero_padded_to_4_digits():
    words = _words(800)
    pages = [PageText(page_number=1, text=words)]
    result = _make_result(pages, source_file_id="x")
    chunks = chunk_document(result, _make_record(source_file_id="x"))
    assert chunks[0].chunk_id == "x_0000"
    assert chunks[1].chunk_id == "x_0001"


# ── Field propagation ─────────────────────────────────────────────────────────

def test_source_file_id_propagated():
    pages = [PageText(page_number=1, text="Hallo")]
    result = _make_result(pages, source_file_id="drive-id-99")
    record = _make_record(source_file_id="drive-id-99")
    chunks = chunk_document(result, record)
    assert chunks[0].source_file_id == "drive-id-99"


def test_filename_propagated():
    pages = [PageText(page_number=1, text="Hallo")]
    result = _make_result(pages, filename="Regelwerk.pdf")
    chunks = chunk_document(result, _make_record())
    assert chunks[0].filename == "Regelwerk.pdf"


def test_web_view_link_from_record():
    pages = [PageText(page_number=1, text="Hallo")]
    result = _make_result(pages)
    record = _make_record(web_view_link="https://drive.google.com/file/xyz")
    chunks = chunk_document(result, record)
    assert chunks[0].web_view_link == "https://drive.google.com/file/xyz"


# ── page_number tracking ──────────────────────────────────────────────────────

def test_page_number_from_first_word_of_chunk():
    page1 = PageText(page_number=1, text=_words(300, "p1"))
    page2 = PageText(page_number=2, text=_words(200, "p2"))
    result = _make_result([page1, page2])
    chunks = chunk_document(result, _make_record())
    # Chunk 0 starts at word 0 (page 1)
    assert chunks[0].page_number == 1
    # Chunk 1 starts at word 350: 300 p1-words + 50 p2-words → page 2
    assert chunks[1].page_number == 2


def test_page_number_none_for_docx():
    pages = [PageText(page_number=None, text=_words(10))]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    assert chunks[0].page_number is None


def test_cross_page_chunk_gets_first_word_page():
    # chunk starts on page 1 but spans into page 2
    page1 = PageText(page_number=1, text=_words(380, "p1"))
    page2 = PageText(page_number=2, text=_words(100, "p2"))
    result = _make_result([page1, page2])
    chunks = chunk_document(result, _make_record())
    # Chunk 0: words 0–399 → first word is page 1
    assert chunks[0].page_number == 1
    # Chunk 1: starts at word 350 (page 1), 380-350=30 words from page 1 then page 2
    assert chunks[1].page_number == 1


# ── content_hash ──────────────────────────────────────────────────────────────

def test_content_hash_is_doc_level_hash():
    """All chunks carry the source document hash, not a per-chunk hash.

    This allows dedup.is_content_unchanged() to detect re-ingestion of
    unchanged documents by comparing against the stored chunk content_hash.
    """
    text = "Hallo Welt Regelwerk"
    pages = [PageText(page_number=1, text=text)]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    # Must equal the document-level hash carried on ExtractionResult
    assert chunks[0].content_hash == result.content_hash
    # Must NOT equal the old per-chunk sha256
    assert chunks[0].content_hash != hashlib.sha256(text.encode()).hexdigest()


def test_all_chunks_share_doc_hash():
    """Multi-chunk documents: every chunk carries the same document hash."""
    words = _words(460)
    pages = [PageText(page_number=1, text=words)]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    assert len(chunks) > 1, "test requires multiple chunks"
    assert all(c.content_hash == result.content_hash for c in chunks)


# ── No "passage: " prefix ─────────────────────────────────────────────────────

def test_no_passage_prefix_in_chunk_id():
    pages = [PageText(page_number=1, text="some content here")]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    assert not chunks[0].chunk_id.startswith("passage:")


def test_content_hash_not_of_prefixed_text():
    text = "Hallo Welt"
    pages = [PageText(page_number=1, text=text)]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    # Hash must NOT be derived from a "passage: " prefixed string
    wrong_hash = hashlib.sha256(f"passage: {text}".encode()).hexdigest()
    assert chunks[0].content_hash != wrong_hash
    # And it must equal the document-level hash
    assert chunks[0].content_hash == result.content_hash


# ── ingest_timestamp ──────────────────────────────────────────────────────────

def test_ingest_timestamp_is_iso8601_string():
    pages = [PageText(page_number=1, text="Hallo")]
    result = _make_result(pages)
    chunks = chunk_document(result, _make_record())
    ts = chunks[0].ingest_timestamp
    assert isinstance(ts, str)
    assert "T" in ts  # ISO 8601 separator
    assert len(ts) > 10


# ── Multi-page, multi-chunk ───────────────────────────────────────────────────

def test_multi_page_words_concatenated_correctly():
    page1 = PageText(page_number=1, text="alpha beta")
    page2 = PageText(page_number=2, text="gamma delta")
    result = _make_result([page1, page2])
    chunks = chunk_document(result, _make_record())
    # All 4 words in one chunk
    assert len(chunks) == 1
    assert chunks[0].token_count == 4
