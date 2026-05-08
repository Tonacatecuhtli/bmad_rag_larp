"""Tests for rag_nord/ingestion/dedup.py — format priority, modified_time, tiebreaker, content hash."""
from unittest.mock import patch

import pytest

import rag_nord.metadata.store as store_mod
from rag_nord.metadata.store import FileRecord


# ── Test helpers ──────────────────────────────────────────────────────────────

def make_file(
    source_file_id,
    filename,
    mime="application/pdf",
    modified_time="2026-01-01T00:00:00.000Z",
    format_priority=3,
    suppressed=0,
):
    return FileRecord(
        source_file_id=source_file_id,
        filename=filename,
        mime_type=mime,
        modified_time=modified_time,
        folder_path="/",
        web_view_link=f"https://drive.google.com/file/d/{source_file_id}/view",
        format_priority=format_priority,
        suppressed=suppressed,
    )


# ── Format priority tests ─────────────────────────────────────────────────────

class TestFormatPriority:
    def test_google_doc_wins_over_pdf(self):
        from rag_nord.ingestion import dedup as dedup_mod
        gdoc = make_file("g1", "Regelwerk", "application/vnd.google-apps.document",
                         format_priority=1)
        pdf  = make_file("p1", "Regelwerk.pdf", "application/pdf", format_priority=3)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([gdoc, pdf])
        assert len(result) == 1
        assert result[0].source_file_id == "g1"
        mock_store.suppress_file.assert_called_once_with("p1")

    def test_google_doc_wins_over_docx(self):
        from rag_nord.ingestion import dedup as dedup_mod
        gdoc = make_file("g1", "Codex",
                         "application/vnd.google-apps.document", format_priority=1)
        docx = make_file("d1", "Codex.docx",
                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                         format_priority=2)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([gdoc, docx])
        assert result[0].source_file_id == "g1"
        mock_store.suppress_file.assert_called_once_with("d1")

    def test_docx_wins_over_pdf(self):
        from rag_nord.ingestion import dedup as dedup_mod
        docx = make_file("d1", "Lore.docx",
                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                         format_priority=2)
        pdf  = make_file("p1", "Lore.pdf", "application/pdf", format_priority=3)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([docx, pdf])
        assert result[0].source_file_id == "d1"
        mock_store.suppress_file.assert_called_once_with("p1")

    def test_all_three_formats_google_doc_wins(self):
        from rag_nord.ingestion import dedup as dedup_mod
        gdoc = make_file("g1", "Charter",
                         "application/vnd.google-apps.document", format_priority=1)
        docx = make_file("d1", "Charter.docx",
                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                         format_priority=2)
        pdf  = make_file("p1", "Charter.pdf", "application/pdf", format_priority=3)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([gdoc, docx, pdf])
        assert len(result) == 1
        assert result[0].source_file_id == "g1"
        assert mock_store.suppress_file.call_count == 2

    def test_single_file_no_suppression(self):
        from rag_nord.ingestion import dedup as dedup_mod
        pdf = make_file("p1", "Solo.pdf", "application/pdf", format_priority=3)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([pdf])
        assert len(result) == 1
        mock_store.suppress_file.assert_not_called()

    def test_empty_list_returns_empty(self):
        from rag_nord.ingestion import dedup as dedup_mod
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([])
        assert result == []
        mock_store.suppress_file.assert_not_called()


# ── Modified time tiebreaker tests ────────────────────────────────────────────

class TestModifiedTimeTiebreaker:
    def test_newer_modified_time_wins_same_format(self):
        from rag_nord.ingestion import dedup as dedup_mod
        older = make_file("p1", "Rules.pdf", modified_time="2025-01-01T00:00:00.000Z",
                          format_priority=3)
        newer = make_file("p2", "Rules.pdf", modified_time="2026-06-01T00:00:00.000Z",
                          format_priority=3)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([older, newer])
        assert len(result) == 1
        assert result[0].source_file_id == "p2"
        mock_store.suppress_file.assert_called_once_with("p1")

    def test_format_priority_trumps_modified_time(self):
        """A newer PDF must lose to an older Google Doc."""
        from rag_nord.ingestion import dedup as dedup_mod
        gdoc = make_file("g1", "Codex",
                         "application/vnd.google-apps.document",
                         modified_time="2020-01-01T00:00:00.000Z", format_priority=1)
        pdf  = make_file("p1", "Codex.pdf",
                         modified_time="2026-12-31T23:59:59.000Z", format_priority=3)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([gdoc, pdf])
        assert result[0].source_file_id == "g1"

    def test_identical_modified_time_source_file_id_tiebreaker(self):
        """When modified_time is equal, higher source_file_id wins deterministically."""
        from rag_nord.ingestion import dedup as dedup_mod
        f1 = make_file("zzz-file", "Annex.pdf",
                       modified_time="2026-01-01T00:00:00.000Z", format_priority=3)
        f2 = make_file("aaa-file", "Annex.pdf",
                       modified_time="2026-01-01T00:00:00.000Z", format_priority=3)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([f1, f2])
        assert len(result) == 1
        # Higher source_file_id wins ("zzz" > "aaa")
        assert result[0].source_file_id == "zzz-file"
        mock_store.suppress_file.assert_called_once_with("aaa-file")


# ── Logical document grouping tests ──────────────────────────────────────────

class TestLogicalGrouping:
    def test_different_stems_not_grouped(self):
        """Files with different stems are independent — both survive."""
        from rag_nord.ingestion import dedup as dedup_mod
        f1 = make_file("f1", "Alpha.pdf", format_priority=3)
        f2 = make_file("f2", "Beta.pdf", format_priority=3)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([f1, f2])
        assert len(result) == 2
        mock_store.suppress_file.assert_not_called()

    def test_stem_matching_is_case_insensitive(self):
        """'Regelwerk.pdf' and 'regelwerk' (Google Doc) share stem 'regelwerk'."""
        from rag_nord.ingestion import dedup as dedup_mod
        gdoc = make_file("g1", "Regelwerk",
                         "application/vnd.google-apps.document", format_priority=1)
        pdf  = make_file("p1", "REGELWERK.pdf", "application/pdf", format_priority=3)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([gdoc, pdf])
        assert len(result) == 1
        assert result[0].source_file_id == "g1"

    def test_dedup_across_multiple_groups(self):
        """Two groups, each with a winner — returns 2 canonical files."""
        from rag_nord.ingestion import dedup as dedup_mod
        gdoc_a = make_file("g1", "Alpha",
                           "application/vnd.google-apps.document", format_priority=1)
        pdf_a  = make_file("p1", "Alpha.pdf", "application/pdf", format_priority=3)
        gdoc_b = make_file("g2", "Beta",
                           "application/vnd.google-apps.document", format_priority=1)
        pdf_b  = make_file("p2", "Beta.pdf", "application/pdf", format_priority=3)
        with patch.object(dedup_mod, "store") as mock_store:
            result = dedup_mod.dedup_files([gdoc_a, pdf_a, gdoc_b, pdf_b])
        assert len(result) == 2
        ids = {r.source_file_id for r in result}
        assert ids == {"g1", "g2"}
        assert mock_store.suppress_file.call_count == 2


# ── is_content_unchanged tests ────────────────────────────────────────────────

class TestIsContentUnchanged:
    def test_returns_true_when_chunk_exists(self):
        from rag_nord.ingestion import dedup as dedup_mod
        with patch.object(dedup_mod, "store") as mock_store:
            mock_store.chunk_exists_with_hash.return_value = True
            result = dedup_mod.is_content_unchanged("file-1", "abc123hash")
        assert result is True
        mock_store.chunk_exists_with_hash.assert_called_once_with("file-1", "abc123hash")

    def test_returns_false_when_no_matching_chunk(self):
        from rag_nord.ingestion import dedup as dedup_mod
        with patch.object(dedup_mod, "store") as mock_store:
            mock_store.chunk_exists_with_hash.return_value = False
            result = dedup_mod.is_content_unchanged("file-1", "newhash")
        assert result is False


# ── store.get_active_files tests ──────────────────────────────────────────────

class TestGetActiveFiles:
    @pytest.fixture
    def tmp_store(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store_mod, "DB_PATH", tmp_path / "meta.db")
        store_mod.init_db()
        return store_mod

    def _insert(self, store, source_file_id, suppressed=0):
        store.upsert_file(FileRecord(
            source_file_id=source_file_id,
            filename=f"{source_file_id}.pdf",
            mime_type="application/pdf",
            modified_time="2026-01-01T00:00:00.000Z",
            folder_path="/",
            web_view_link="https://drive.google.com/file/d/x/view",
            format_priority=3,
            suppressed=suppressed,
        ))

    def test_returns_only_active_files(self, tmp_store):
        self._insert(tmp_store, "active-1", suppressed=0)
        self._insert(tmp_store, "active-2", suppressed=0)
        self._insert(tmp_store, "suppressed-1", suppressed=1)
        result = tmp_store.get_active_files()
        ids = {r.source_file_id for r in result}
        assert ids == {"active-1", "active-2"}

    def test_returns_file_records(self, tmp_store):
        self._insert(tmp_store, "file-1")
        result = tmp_store.get_active_files()
        assert len(result) == 1
        assert isinstance(result[0], FileRecord)

    def test_empty_when_all_suppressed(self, tmp_store):
        self._insert(tmp_store, "sup-1", suppressed=1)
        result = tmp_store.get_active_files()
        assert result == []

    def test_empty_table_returns_empty_list(self, tmp_store):
        result = tmp_store.get_active_files()
        assert result == []


# ── store.suppress_file tests ─────────────────────────────────────────────────

class TestSuppressFile:
    @pytest.fixture
    def tmp_store(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store_mod, "DB_PATH", tmp_path / "meta.db")
        store_mod.init_db()
        return store_mod

    def _insert(self, store, source_file_id, suppressed=0):
        store.upsert_file(FileRecord(
            source_file_id=source_file_id,
            filename=f"{source_file_id}.pdf",
            mime_type="application/pdf",
            modified_time="2026-01-01T00:00:00.000Z",
            folder_path="/",
            web_view_link="https://drive.google.com/file/d/x/view",
            format_priority=3,
            suppressed=suppressed,
        ))

    def test_suppress_sets_flag(self, tmp_store):
        import sqlite3
        self._insert(tmp_store, "file-1", suppressed=0)
        tmp_store.suppress_file("file-1")
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT suppressed FROM files WHERE source_file_id='file-1'").fetchone()
        conn.close()
        assert row[0] == 1

    def test_suppress_only_affects_target(self, tmp_store):
        import sqlite3
        self._insert(tmp_store, "file-1")
        self._insert(tmp_store, "file-2")
        tmp_store.suppress_file("file-1")
        conn = sqlite3.connect(tmp_store.DB_PATH)
        row = conn.execute("SELECT suppressed FROM files WHERE source_file_id='file-2'").fetchone()
        conn.close()
        assert row[0] == 0

    def test_suppress_is_idempotent(self, tmp_store):
        self._insert(tmp_store, "file-1")
        tmp_store.suppress_file("file-1")
        tmp_store.suppress_file("file-1")  # no error


# ── store.chunk_exists_with_hash tests ───────────────────────────────────────

class TestChunkExistsWithHash:
    @pytest.fixture
    def tmp_store(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store_mod, "DB_PATH", tmp_path / "meta.db")
        store_mod.init_db()
        return store_mod

    def test_returns_false_when_no_chunks(self, tmp_store):
        assert tmp_store.chunk_exists_with_hash("file-1", "somehash") is False

    def test_returns_true_when_chunk_matches(self, tmp_store):
        from rag_nord.metadata.store import ChunkRecord
        tmp_store.upsert_file(FileRecord(
            source_file_id="file-1", filename="f.pdf", mime_type="application/pdf",
            modified_time="2026-01-01T00:00:00.000Z", folder_path="/",
            web_view_link="https://example.com", format_priority=3, suppressed=0,
        ))
        tmp_store.upsert_chunk(ChunkRecord(
            chunk_id="file-1_0000", source_file_id="file-1",
            filename="f.pdf", web_view_link="https://example.com",
            page_number=1, chunk_index=0, token_count=100,
            content_hash="deadbeef" * 8,
            ingest_timestamp="2026-01-01T00:00:00Z",
            chunk_text="test text",
        ))
        assert tmp_store.chunk_exists_with_hash("file-1", "deadbeef" * 8) is True

    def test_returns_false_for_different_hash(self, tmp_store):
        from rag_nord.metadata.store import ChunkRecord
        tmp_store.upsert_file(FileRecord(
            source_file_id="file-1", filename="f.pdf", mime_type="application/pdf",
            modified_time="2026-01-01T00:00:00.000Z", folder_path="/",
            web_view_link="https://example.com", format_priority=3, suppressed=0,
        ))
        tmp_store.upsert_chunk(ChunkRecord(
            chunk_id="file-1_0000", source_file_id="file-1",
            filename="f.pdf", web_view_link="https://example.com",
            page_number=1, chunk_index=0, token_count=100,
            content_hash="oldhash" * 8,
            ingest_timestamp="2026-01-01T00:00:00Z",
            chunk_text="test text",
        ))
        assert tmp_store.chunk_exists_with_hash("file-1", "newhash" * 8) is False

    def test_returns_false_for_different_source_file_id(self, tmp_store):
        from rag_nord.metadata.store import ChunkRecord
        tmp_store.upsert_file(FileRecord(
            source_file_id="file-1", filename="f.pdf", mime_type="application/pdf",
            modified_time="2026-01-01T00:00:00.000Z", folder_path="/",
            web_view_link="https://example.com", format_priority=3, suppressed=0,
        ))
        tmp_store.upsert_chunk(ChunkRecord(
            chunk_id="file-1_0000", source_file_id="file-1",
            filename="f.pdf", web_view_link="https://example.com",
            page_number=1, chunk_index=0, token_count=100,
            content_hash="matchhash" * 6,
            ingest_timestamp="2026-01-01T00:00:00Z",
            chunk_text="test text",
        ))
        assert tmp_store.chunk_exists_with_hash("other-file", "matchhash" * 6) is False
