"""Tests for scripts/convert_and_chunk.py — orchestration logic, all mocked."""
from __future__ import annotations

from contextlib import nullcontext
from unittest.mock import MagicMock, call, patch

import pytest

import scripts.convert_and_chunk as script_mod
from rag_nord.ingestion.extractor import ExtractionResult, PageText
from rag_nord.metadata.store import FileRecord


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_record(source_file_id: str = "f001", filename: str = "Doc.pdf") -> FileRecord:
    return FileRecord(
        source_file_id=source_file_id,
        filename=filename,
        mime_type="application/pdf",
        modified_time="2024-01-01T00:00:00Z",
        folder_path="/LARP",
        web_view_link="https://drive.google.com/file/f001",
        format_priority=3,
        suppressed=False,
    )


def _make_extraction(source_file_id: str = "f001",
                     content_hash: str = "newhash") -> ExtractionResult:
    return ExtractionResult(
        source_file_id=source_file_id,
        filename="Doc.pdf",
        pages=[PageText(page_number=1, text="Hallo Welt")],
        content_hash=content_hash,
        ocr_flagged=False,
    )


# ── run() pipeline flow ───────────────────────────────────────────────────────

class TestRunPipeline:
    def _patch_all(self, active_files=None, extraction=None,
                   content_unchanged=False, chunks=None):
        """Return a dict of patches covering all external calls in run()."""
        if active_files is None:
            active_files = [_make_record()]
        if extraction is None:
            extraction = _make_extraction()
        if chunks is None:
            from rag_nord.metadata.store import ChunkRecord
            from datetime import datetime, timezone
            import hashlib
            chunks = [ChunkRecord(
                chunk_id="f001_0000", source_file_id="f001", filename="Doc.pdf",
                web_view_link="https://x", page_number=1, chunk_index=0,
                token_count=2, content_hash=hashlib.sha256(b"Hallo Welt").hexdigest(),
                ingest_timestamp=datetime.now(timezone.utc).isoformat(),
                chunk_text="Hallo Welt",
            )]
        return {
            "build_service": patch.object(script_mod, "build_service",
                                          return_value=MagicMock()),
            "get_active_files": patch.object(script_mod.store, "get_active_files",
                                             return_value=active_files),
            "dedup_files": patch.object(script_mod.dedup, "dedup_files",
                                        side_effect=lambda files: files),
            "extract_file": patch.object(script_mod.extractor, "extract_file",
                                         return_value=extraction),
            "is_content_unchanged": patch.object(script_mod.dedup,
                                                  "is_content_unchanged",
                                                  return_value=content_unchanged),
            "chunk_document": patch.object(script_mod.chunker, "chunk_document",
                                           return_value=chunks),
            "upsert_chunk": patch.object(script_mod.store, "upsert_chunk"),
            "acquire_ingest_lock": patch.object(script_mod, "acquire_ingest_lock",
                                                return_value=nullcontext()),
            "configure_structlog": patch.object(script_mod, "configure_structlog"),
        }

    def test_calls_build_service(self):
        patches = self._patch_all()
        with patches["build_service"] as mock_svc, \
             patches["get_active_files"], patches["dedup_files"], \
             patches["extract_file"], \
             patches["is_content_unchanged"], patches["chunk_document"], \
             patches["upsert_chunk"], patches["acquire_ingest_lock"], \
             patches["configure_structlog"]:
            script_mod.run()
        mock_svc.assert_called_once()

    def test_calls_extract_file_per_record(self):
        records = [_make_record("a"), _make_record("b")]
        patches = self._patch_all(active_files=records,
                                   extraction=_make_extraction())
        with patches["build_service"], \
             patches["get_active_files"], \
             patches["dedup_files"], \
             patches["extract_file"] as mock_extract, \
             patches["is_content_unchanged"], \
             patches["chunk_document"], \
             patches["upsert_chunk"], \
             patches["acquire_ingest_lock"], \
             patches["configure_structlog"]:
            script_mod.run()
        assert mock_extract.call_count == 2

    def test_skips_file_when_extract_returns_none(self):
        with patch.object(script_mod, "build_service", return_value=MagicMock()), \
             patch.object(script_mod.store, "get_active_files",
                          return_value=[_make_record()]), \
             patch.object(script_mod.dedup, "dedup_files", side_effect=lambda f: f), \
             patch.object(script_mod.extractor, "extract_file", return_value=None), \
             patch.object(script_mod.dedup, "is_content_unchanged"), \
             patch.object(script_mod.chunker, "chunk_document") as mock_chunk, \
             patch.object(script_mod.store, "upsert_chunk"), \
             patch.object(script_mod, "acquire_ingest_lock", return_value=nullcontext()), \
             patch.object(script_mod, "configure_structlog"):
            script_mod.run()
        mock_chunk.assert_not_called()

    def test_skips_chunking_when_content_unchanged(self):
        patches = self._patch_all(content_unchanged=True)
        with patches["build_service"], patches["get_active_files"], \
             patches["dedup_files"], \
             patches["extract_file"], patches["is_content_unchanged"], \
             patches["chunk_document"] as mock_chunk, \
             patches["upsert_chunk"], patches["acquire_ingest_lock"], \
             patches["configure_structlog"]:
            script_mod.run()
        mock_chunk.assert_not_called()

    def test_upserts_all_chunks(self):
        from rag_nord.metadata.store import ChunkRecord
        from datetime import datetime, timezone
        import hashlib
        chunks = [
            ChunkRecord("f001_0000", "f001", "Doc.pdf", "https://x",
                        1, 0, 5, hashlib.sha256(b"a").hexdigest(),
                        datetime.now(timezone.utc).isoformat(), "text a"),
            ChunkRecord("f001_0001", "f001", "Doc.pdf", "https://x",
                        1, 1, 5, hashlib.sha256(b"b").hexdigest(),
                        datetime.now(timezone.utc).isoformat(), "text b"),
        ]
        patches = self._patch_all(chunks=chunks)
        with patches["build_service"], patches["get_active_files"], \
             patches["dedup_files"], \
             patches["extract_file"], patches["is_content_unchanged"], \
             patches["chunk_document"], \
             patches["upsert_chunk"] as mock_upsert, \
             patches["acquire_ingest_lock"], patches["configure_structlog"]:
            script_mod.run()
        assert mock_upsert.call_count == 2

    def test_dedup_check_uses_content_hash_from_extraction(self):
        extraction = _make_extraction(content_hash="specific-hash-xyz")
        patches = self._patch_all(extraction=extraction)
        with patches["build_service"], patches["get_active_files"], \
             patches["dedup_files"], \
             patches["extract_file"], \
             patches["is_content_unchanged"] as mock_dedup, \
             patches["chunk_document"], patches["upsert_chunk"], \
             patches["acquire_ingest_lock"], patches["configure_structlog"]:
            script_mod.run()
        mock_dedup.assert_called_once_with("f001", "specific-hash-xyz")

    def test_no_business_logic_in_script(self):
        """Script module should only import and orchestrate — no SQLite, no file I/O."""
        import inspect
        source = inspect.getsource(script_mod)
        assert "sqlite3" not in source
        assert 'passage: ' not in source


# ── Lock wiring tests ─────────────────────────────────────────────────────────

class TestLockWiring:
    def test_run_acquires_lock(self):
        """run() calls acquire_ingest_lock()."""
        with patch.object(script_mod, "acquire_ingest_lock") as mock_lock, \
             patch.object(script_mod, "configure_structlog"), \
             patch.object(script_mod, "build_service", return_value=MagicMock()), \
             patch.object(script_mod.store, "get_active_files", return_value=[]), \
             patch.object(script_mod.dedup, "dedup_files", side_effect=lambda f: f):
            mock_lock.return_value = nullcontext()
            script_mod.run()
        mock_lock.assert_called_once()

    def test_run_configures_structlog(self):
        """run() calls configure_structlog()."""
        with patch.object(script_mod, "acquire_ingest_lock", return_value=nullcontext()), \
             patch.object(script_mod, "configure_structlog") as mock_configure, \
             patch.object(script_mod, "build_service", return_value=MagicMock()), \
             patch.object(script_mod.store, "get_active_files", return_value=[]), \
             patch.object(script_mod.dedup, "dedup_files", side_effect=lambda f: f):
            script_mod.run()
        mock_configure.assert_called_once()


# ── Per-file error isolation tests ───────────────────────────────────────────

class TestPerFileErrorIsolation:
    def test_run_continues_after_extract_exception(self):
        """Exception from extract_file for one file does not abort the run."""
        records = [_make_record("bad"), _make_record("good")]
        extraction_good = _make_extraction(source_file_id="good")

        def extract_side_effect(record, service):
            if record.source_file_id == "bad":
                raise RuntimeError("simulated extraction failure")
            return extraction_good

        from rag_nord.metadata.store import ChunkRecord
        from datetime import datetime, timezone
        import hashlib
        chunks = [ChunkRecord(
            "good_0000", "good", "Doc.pdf", "https://x",
            1, 0, 2, hashlib.sha256(b"x").hexdigest(),
            datetime.now(timezone.utc).isoformat(), "text x",
        )]

        with patch.object(script_mod, "acquire_ingest_lock", return_value=nullcontext()), \
             patch.object(script_mod, "configure_structlog"), \
             patch.object(script_mod, "build_service", return_value=MagicMock()), \
             patch.object(script_mod.store, "get_active_files", return_value=records), \
             patch.object(script_mod.dedup, "dedup_files", side_effect=lambda f: f), \
             patch.object(script_mod.extractor, "extract_file",
                          side_effect=extract_side_effect), \
             patch.object(script_mod.dedup, "is_content_unchanged", return_value=False), \
             patch.object(script_mod.chunker, "chunk_document", return_value=chunks), \
             patch.object(script_mod.store, "upsert_chunk") as mock_upsert:
            script_mod.run()  # must not raise

        mock_upsert.assert_called_once()  # good file was processed

    def test_run_logs_error_on_exception(self):
        """Per-file exception logs status='error' with filename and error message."""
        records = [_make_record("bad")]

        with patch.object(script_mod, "acquire_ingest_lock", return_value=nullcontext()), \
             patch.object(script_mod, "configure_structlog"), \
             patch.object(script_mod, "build_service", return_value=MagicMock()), \
             patch.object(script_mod.store, "get_active_files", return_value=records), \
             patch.object(script_mod.dedup, "dedup_files", side_effect=lambda f: f), \
             patch.object(script_mod.extractor, "extract_file",
                          side_effect=RuntimeError("boom")), \
             patch.object(script_mod.log, "error") as mock_log_error:
            script_mod.run()

        mock_log_error.assert_called_once()
        kwargs = mock_log_error.call_args[1]
        assert kwargs.get("status") == "error"
        assert kwargs.get("filename") == "Doc.pdf"
        assert "boom" in kwargs.get("error", "")

    def test_run_does_not_raise_on_chunk_exception(self):
        """Exception from chunk_document does not abort the run."""
        with patch.object(script_mod, "acquire_ingest_lock", return_value=nullcontext()), \
             patch.object(script_mod, "configure_structlog"), \
             patch.object(script_mod, "build_service", return_value=MagicMock()), \
             patch.object(script_mod.store, "get_active_files",
                          return_value=[_make_record()]), \
             patch.object(script_mod.dedup, "dedup_files", side_effect=lambda f: f), \
             patch.object(script_mod.extractor, "extract_file",
                          return_value=_make_extraction()), \
             patch.object(script_mod.dedup, "is_content_unchanged", return_value=False), \
             patch.object(script_mod.chunker, "chunk_document",
                          side_effect=RuntimeError("chunking failed")), \
             patch.object(script_mod.store, "upsert_chunk"):
            script_mod.run()  # must not raise
