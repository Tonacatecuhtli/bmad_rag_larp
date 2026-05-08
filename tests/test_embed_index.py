"""Tests for scripts/embed_index.py — mocked encoder, store, chroma."""
from __future__ import annotations

import importlib
from unittest.mock import MagicMock, call, patch

import pytest

# embed_index lives in scripts/, not in a package — import via importlib
import scripts.embed_index as embed_mod
from rag_nord.metadata.store import ChunkRecord


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_chunk(chunk_id: str = "file-001_0000",
                chunk_text: str = "Hallo Welt",
                filename: str = "Codex.pdf") -> ChunkRecord:
    return ChunkRecord(
        chunk_id=chunk_id,
        source_file_id="file-001",
        filename=filename,
        web_view_link="https://drive.google.com/file/d/file-001/view",
        page_number=1,
        chunk_index=0,
        token_count=2,
        content_hash="abc" * 16,
        ingest_timestamp="2026-05-08T20:00:00Z",
        chunk_text=chunk_text,
    )


# ── AC1: Every chunk embedded and upserted ────────────────────────────────────

class TestEmbedAll:
    def test_every_chunk_is_upserted(self):
        """embed_index must call chroma.upsert once per chunk in SQLite."""
        chunks = [_make_chunk(f"file-001_{i:04d}", f"text {i}") for i in range(3)]
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma:
            mock_store.get_all_chunks.return_value = chunks
            mock_enc.encode.return_value = [0.1, 0.2, 0.3, 0.4]
            embed_mod.run()
        assert mock_chroma.upsert.call_count == 3

    def test_encode_called_with_passage_mode(self):
        """encoder.encode must be called with mode='passage' for every chunk."""
        chunk = _make_chunk(chunk_text="Regelwerk Eintrag")
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma:
            mock_store.get_all_chunks.return_value = [chunk]
            mock_enc.encode.return_value = [0.1, 0.2]
            embed_mod.run()
        mock_enc.encode.assert_called_once_with("Regelwerk Eintrag", mode="passage")

    def test_upsert_called_with_chunk_id(self):
        """chroma.upsert must receive the chunk_id as first argument."""
        chunk = _make_chunk(chunk_id="file-001_0042")
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma:
            mock_store.get_all_chunks.return_value = [chunk]
            mock_enc.encode.return_value = [0.5, 0.5]
            embed_mod.run()
        args = mock_chroma.upsert.call_args
        assert args[1]["chunk_id"] == "file-001_0042" or args[0][0] == "file-001_0042"

    def test_upsert_passes_vector_from_encoder(self):
        """Vector passed to chroma.upsert must be the one returned by encoder."""
        chunk = _make_chunk()
        expected_vector = [0.11, 0.22, 0.33]
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma:
            mock_store.get_all_chunks.return_value = [chunk]
            mock_enc.encode.return_value = expected_vector
            embed_mod.run()
        args = mock_chroma.upsert.call_args
        assert args[1].get("vector") == expected_vector or args[0][1] == expected_vector

    def test_upsert_passes_chunk_text_as_document(self):
        """chunk_text must be passed as document to chroma.upsert."""
        chunk = _make_chunk(chunk_text="Das ist ein Test")
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma:
            mock_store.get_all_chunks.return_value = [chunk]
            mock_enc.encode.return_value = [0.1]
            embed_mod.run()
        args = mock_chroma.upsert.call_args
        # document kwarg or positional arg 3
        called_kwargs = args[1]
        called_args = args[0]
        doc = called_kwargs.get("document", called_args[3] if len(called_args) > 3 else None)
        assert doc == "Das ist ein Test"

    def test_upsert_metadata_contains_required_fields(self):
        """metadata dict must contain source_file_id, filename, page_number, chunk_index, web_view_link."""
        chunk = _make_chunk()
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma:
            mock_store.get_all_chunks.return_value = [chunk]
            mock_enc.encode.return_value = [0.1]
            embed_mod.run()
        args = mock_chroma.upsert.call_args
        metadata = args[1].get("metadata", args[0][2] if len(args[0]) > 2 else None)
        assert metadata is not None
        for field in ("source_file_id", "filename", "page_number", "chunk_index", "web_view_link"):
            assert field in metadata, f"Missing metadata field: {field}"


# ── AC3: Idempotency via upsert ───────────────────────────────────────────────

class TestIdempotency:
    def test_no_prefix_injected_into_chunk_text(self):
        """embed_index must pass raw chunk_text to encoder, never pre-prefixed."""
        chunk = _make_chunk(chunk_text="raw text without prefix")
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma:
            mock_store.get_all_chunks.return_value = [chunk]
            mock_enc.encode.return_value = [0.1]
            embed_mod.run()
        text_arg = mock_enc.encode.call_args[0][0]
        assert not text_arg.startswith("passage: "), (
            "embed_index must NOT prepend 'passage: ' — that is encoder.py's job"
        )


# ── Empty corpus ──────────────────────────────────────────────────────────────

class TestEmptyCorpus:
    def test_empty_chunks_no_upsert_calls(self):
        """When SQLite has no chunks, chroma.upsert must never be called."""
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma:
            mock_store.get_all_chunks.return_value = []
            embed_mod.run()
        mock_chroma.upsert.assert_not_called()

    def test_empty_chunks_no_crash(self):
        """Empty corpus must complete without raising any exception."""
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma:
            mock_store.get_all_chunks.return_value = []
            embed_mod.run()  # must not raise


# ── Structlog events ──────────────────────────────────────────────────────────

class TestStructlogEvents:
    def test_embed_start_event_logged(self):
        """embed.start event must be logged with chunk_count field."""
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma, \
             patch.object(embed_mod.log, "info") as mock_log:
            mock_store.get_all_chunks.return_value = []
            embed_mod.run()
        events = [c[0][0] for c in mock_log.call_args_list]
        assert "embed.start" in events

    def test_embed_done_event_logged(self):
        """embed.done event must be logged after processing all chunks."""
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma, \
             patch.object(embed_mod.log, "info") as mock_log:
            mock_store.get_all_chunks.return_value = []
            embed_mod.run()
        events = [c[0][0] for c in mock_log.call_args_list]
        assert "embed.done" in events

    def test_embed_chunk_event_logged_per_chunk(self):
        """embed.chunk event must be logged once per chunk processed."""
        chunks = [_make_chunk(f"f-{i:03d}", f"text {i}") for i in range(3)]
        with patch("scripts.embed_index.store") as mock_store, \
             patch("scripts.embed_index.encoder") as mock_enc, \
             patch("scripts.embed_index.chroma") as mock_chroma, \
             patch.object(embed_mod.log, "info") as mock_log:
            mock_store.get_all_chunks.return_value = chunks
            mock_enc.encode.return_value = [0.1]
            embed_mod.run()
        chunk_events = [c for c in mock_log.call_args_list if c[0][0] == "embed.chunk"]
        assert len(chunk_events) == 3


# ── Ingest lock concurrency ───────────────────────────────────────────────────

class TestIngestLock:
    def test_main_exits_when_lock_already_held(self, tmp_path, monkeypatch):
        """main() must exit with code 1 if the ingest lock is already held by another process."""
        import fcntl
        import rag_nord.ingestion.lock as lock_mod

        lock_file = tmp_path / ".ingest.lock"
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(lock_mod, "LOCK_FILE", lock_file)

        # Hold the lock ourselves — simulates a concurrent ingest run
        fd = lock_file.open("w")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with patch("scripts.embed_index.configure_structlog"), \
                 patch("scripts.embed_index.store") as mock_store:
                mock_store.init_db.return_value = None
                with pytest.raises(SystemExit) as exc_info:
                    embed_mod.main()
            assert exc_info.value.code == 1
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            fd.close()
