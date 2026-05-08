"""Tests for rag_nord/metadata/store.py — schema, upsert idempotency, atomicity."""
import sqlite3
from dataclasses import replace

import pytest

import rag_nord.metadata.store as store_module
from rag_nord.metadata.store import ChunkRecord, FileRecord


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def tmp_store(tmp_path, monkeypatch):
    """Redirect store DB to a temp path; recreate schema in isolation."""
    test_db = tmp_path / "test_metadata.db"
    monkeypatch.setattr(store_module, "DB_PATH", test_db)
    store_module.init_db()
    return store_module


def make_file(source_file_id="file-001", **kwargs) -> FileRecord:
    defaults = dict(
        source_file_id=source_file_id,
        filename="Codex I.pdf",
        mime_type="application/pdf",
        modified_time="2026-01-01T00:00:00Z",
        folder_path="Regelwerk",
        web_view_link="https://drive.google.com/file/d/file-001/view",
        format_priority=3,
        suppressed=0,
    )
    defaults.update(kwargs)
    return FileRecord(**defaults)


def make_chunk(source_file_id="file-001", chunk_index=0, **kwargs) -> ChunkRecord:
    defaults = dict(
        chunk_id=f"{source_file_id}_{chunk_index:04d}",
        source_file_id=source_file_id,
        filename="Codex I.pdf",
        web_view_link="https://drive.google.com/file/d/file-001/view",
        page_number=1,
        chunk_index=chunk_index,
        token_count=120,
        content_hash="abc123def456" * 4,  # 48-char placeholder hash
        ingest_timestamp="2026-05-06T20:00:00Z",
        chunk_text="Dies ist ein Beispieltext für den ersten Chunk.",
    )
    defaults.update(kwargs)
    return ChunkRecord(**defaults)


# ── Schema tests ──────────────────────────────────────────────────────────────

class TestSchema:
    def test_files_table_exists(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        conn.close()
        assert "files" in tables

    def test_chunks_table_exists(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        conn.close()
        assert "chunks" in tables

    def test_files_columns(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(files)").fetchall()}
        conn.close()
        required = {"source_file_id", "filename", "mime_type", "modified_time",
                    "folder_path", "web_view_link", "format_priority", "suppressed"}
        assert required <= cols

    def test_chunks_columns(self, tmp_store):
        conn = sqlite3.connect(tmp_store.DB_PATH)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(chunks)").fetchall()}
        conn.close()
        required = {"chunk_id", "source_file_id", "filename", "web_view_link",
                    "page_number", "chunk_index", "token_count", "content_hash",
                    "ingest_timestamp", "chunk_text"}
        assert required <= cols

    def test_init_db_is_idempotent(self, tmp_store):
        """Calling init_db() twice must not raise or duplicate tables."""
        tmp_store.init_db()
        tmp_store.init_db()
        conn = sqlite3.connect(tmp_store.DB_PATH)
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        conn.close()
        assert tables.count("files") == 1
        assert tables.count("chunks") == 1


# ── File upsert tests ─────────────────────────────────────────────────────────

class TestUpsertFile:
    def test_insert_file(self, tmp_store):
        tmp_store.upsert_file(make_file())
        conn = sqlite3.connect(tmp_store.DB_PATH)
        rows = conn.execute("SELECT * FROM files").fetchall()
        conn.close()
        assert len(rows) == 1

    def test_upsert_file_no_duplicate(self, tmp_store):
        """Upserting the same source_file_id twice must not create a duplicate row."""
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_file(make_file())
        conn = sqlite3.connect(tmp_store.DB_PATH)
        count = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        conn.close()
        assert count == 1

    def test_upsert_file_updates_fields(self, tmp_store):
        """Second upsert with updated filename must overwrite, not append."""
        tmp_store.upsert_file(make_file(filename="Old Name.pdf"))
        tmp_store.upsert_file(make_file(filename="New Name.pdf"))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT filename FROM files WHERE source_file_id='file-001'").fetchone()
        conn.close()
        assert row[0] == "New Name.pdf"

    def test_upsert_file_preserves_suppressed_flag(self, tmp_store):
        """Re-upserting a suppressed file must NOT reset suppressed back to 0."""
        tmp_store.upsert_file(make_file())
        # Manually suppress the file
        tmp_store.suppress_file("file-001")
        conn = sqlite3.connect(tmp_store.DB_PATH)
        suppressed = conn.execute(
            "SELECT suppressed FROM files WHERE source_file_id='file-001'"
        ).fetchone()[0]
        conn.close()
        assert suppressed == 1, "suppress_file should set suppressed=1"

        # Simulate a re-sync: upsert with updated filename (suppressed=0 in record)
        tmp_store.upsert_file(make_file(filename="Renamed.pdf"))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute(
            "SELECT filename, suppressed FROM files WHERE source_file_id='file-001'"
        ).fetchone()
        conn.close()
        assert row[0] == "Renamed.pdf", "filename should be updated by upsert"
        assert row[1] == 1, "suppressed flag must survive re-sync upsert"

    def test_citation_fields_present(self, tmp_store):
        """web_view_link and filename must be stored correctly for citations."""
        rec = make_file(
            web_view_link="https://drive.google.com/file/d/xyz/view",
            filename="Lore Kompendium.pdf",
        )
        tmp_store.upsert_file(rec)
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute(
            "SELECT filename, web_view_link FROM files WHERE source_file_id='file-001'"
        ).fetchone()
        conn.close()
        assert row[0] == "Lore Kompendium.pdf"
        assert row[1] == "https://drive.google.com/file/d/xyz/view"


# ── Chunk upsert tests ────────────────────────────────────────────────────────

class TestUpsertChunk:
    def test_insert_chunk(self, tmp_store):
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk())
        conn = sqlite3.connect(tmp_store.DB_PATH)
        count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        conn.close()
        assert count == 1

    def test_upsert_chunk_no_duplicate(self, tmp_store):
        """Same (source_file_id, chunk_index) must not create a duplicate row."""
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk(chunk_index=0))
        tmp_store.upsert_chunk(make_chunk(chunk_index=0))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        conn.close()
        assert count == 1

    def test_upsert_chunk_updates_content_hash(self, tmp_store):
        """Re-ingest of same chunk position must update content_hash."""
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk(content_hash="oldhash" * 6))
        tmp_store.upsert_chunk(make_chunk(content_hash="newhash" * 6))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT content_hash FROM chunks").fetchone()
        conn.close()
        assert row[0] == "newhash" * 6

    def test_chunk_citation_fields(self, tmp_store):
        """filename, web_view_link, page_number must all be stored on chunk."""
        tmp_store.upsert_file(make_file())
        chunk = make_chunk(
            page_number=14,
            web_view_link="https://drive.google.com/file/d/file-001/view",
            filename="Codex I.pdf",
        )
        tmp_store.upsert_chunk(chunk)
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute(
            "SELECT filename, web_view_link, page_number FROM chunks"
        ).fetchone()
        conn.close()
        assert row[0] == "Codex I.pdf"
        assert "drive.google.com" in row[1]
        assert row[2] == 14

    def test_chunk_page_number_nullable(self, tmp_store):
        """page_number may be NULL for Google Docs (no page concept)."""
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk(page_number=None))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT page_number FROM chunks").fetchone()
        conn.close()
        assert row[0] is None

    def test_multiple_chunks_different_indexes(self, tmp_store):
        """Different chunk_indexes for same file must all be stored."""
        tmp_store.upsert_file(make_file())
        for i in range(5):
            tmp_store.upsert_chunk(make_chunk(chunk_index=i))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        conn.close()
        assert count == 5

    def test_chunk_text_stored_and_retrieved(self, tmp_store):
        """chunk_text must be persisted and returned correctly."""
        tmp_store.upsert_file(make_file())
        text = "Der Magier wirkte einen mächtigen Zauber."
        tmp_store.upsert_chunk(make_chunk(chunk_text=text))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT chunk_text FROM chunks").fetchone()
        conn.close()
        assert row[0] == text

    def test_chunk_text_updated_on_upsert(self, tmp_store):
        """Re-ingesting the same chunk position must update chunk_text."""
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk(chunk_text="old text"))
        tmp_store.upsert_chunk(make_chunk(chunk_text="new text"))
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT chunk_text FROM chunks").fetchone()
        conn.close()
        assert row[0] == "new text"


# ── get_all_chunks tests ──────────────────────────────────────────────────────

class TestGetAllChunks:
    def test_get_all_chunks_empty(self, tmp_store):
        """Returns empty list when no chunks exist."""
        result = tmp_store.get_all_chunks()
        assert result == []

    def test_get_all_chunks_returns_all(self, tmp_store):
        """Returns one ChunkRecord per row in chunks table."""
        tmp_store.upsert_file(make_file())
        for i in range(3):
            tmp_store.upsert_chunk(make_chunk(chunk_index=i,
                                              chunk_text=f"chunk text {i}"))
        chunks = tmp_store.get_all_chunks()
        assert len(chunks) == 3

    def test_get_all_chunks_preserves_chunk_text(self, tmp_store):
        """chunk_text field must survive the round-trip through SQLite."""
        tmp_store.upsert_file(make_file())
        text = "Regelwerk Kapitel Drei"
        tmp_store.upsert_chunk(make_chunk(chunk_text=text))
        chunks = tmp_store.get_all_chunks()
        assert chunks[0].chunk_text == text

    def test_get_all_chunks_returns_chunk_records(self, tmp_store):
        """Each item in the list is a ChunkRecord with all expected fields."""
        from rag_nord.metadata.store import ChunkRecord
        tmp_store.upsert_file(make_file())
        tmp_store.upsert_chunk(make_chunk())
        chunks = tmp_store.get_all_chunks()
        assert isinstance(chunks[0], ChunkRecord)
        assert chunks[0].chunk_id == "file-001_0000"
        assert chunks[0].source_file_id == "file-001"


# ── Atomicity tests ───────────────────────────────────────────────────────────

class TestAtomicity:
    def test_rollback_on_exception(self, tmp_store):
        """A forced exception inside _get_connection must roll back the write."""
        with pytest.raises(RuntimeError):
            with tmp_store._get_connection() as conn:
                conn.execute(
                    "INSERT INTO files (source_file_id, filename, mime_type, "
                    "modified_time, folder_path, web_view_link, format_priority, suppressed) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("file-forced", "Forced.pdf", "application/pdf",
                     "2026-01-01T00:00:00Z", "Root", "https://example.com", 3, 0),
                )
                raise RuntimeError("forced rollback")

        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute(
            "SELECT source_file_id FROM files WHERE source_file_id='file-forced'"
        ).fetchone()
        conn.close()
        assert row is None, "Rolled-back write must not persist"


# ── suppress_file tests ───────────────────────────────────────────────────────

class TestSuppressFile:
    def test_suppress_file_sets_flag(self, tmp_store):
        tmp_store.upsert_file(make_file())
        tmp_store.suppress_file("file-001")
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT suppressed FROM files WHERE source_file_id='file-001'").fetchone()
        conn.close()
        assert row[0] == 1

    def test_suppress_file_unknown_id_logs_warning(self, tmp_store):
        """suppress_file on a non-existent ID must log a warning, not raise."""
        from unittest.mock import patch
        with patch.object(tmp_store, "log") as mock_log:
            tmp_store.suppress_file("does-not-exist")
        mock_log.warning.assert_called_once()
