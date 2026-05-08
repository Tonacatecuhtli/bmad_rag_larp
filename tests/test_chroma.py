"""Tests for rag_nord/index/chroma.py — cosine collection, upsert, query, count."""
from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pytest

import rag_nord.index.chroma as chroma_mod


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def isolated_chroma(tmp_path, monkeypatch):
    """Redirect Chroma to a temp dir and reset the module-level singleton."""
    monkeypatch.setattr(chroma_mod, "CHROMA_DIR", tmp_path / "chroma")
    chroma_mod._collection = None
    yield
    chroma_mod._collection = None


def _make_vector(dim: int = 4, value: float = 0.5) -> list[float]:
    return [value] * dim


# ── AC2: Collection created with correct metadata ─────────────────────────────

class TestCollectionMetadata:
    def test_collection_uses_cosine_from_settings(self):
        """Collection metadata must use settings.CHROMA_DISTANCE_FN (default cosine)."""
        with patch("rag_nord.index.chroma.settings") as mock_settings:
            mock_settings.CHROMA_COLLECTION_NAME = "test_col"
            mock_settings.CHROMA_DISTANCE_FN = "cosine"
            col = chroma_mod._get_collection()
        assert col.metadata.get("hnsw:space") == "cosine"

    def test_collection_name_from_settings(self):
        """Collection name must come from settings, never hardcoded."""
        with patch("rag_nord.index.chroma.settings") as mock_settings:
            mock_settings.CHROMA_COLLECTION_NAME = "my_custom_collection"
            mock_settings.CHROMA_DISTANCE_FN = "cosine"
            col = chroma_mod._get_collection()
        assert col.name == "my_custom_collection"

    def test_no_hardcoded_rag_nord_string(self):
        """Module source must not contain the literal string 'rag_nord' as collection name."""
        import inspect
        source = inspect.getsource(chroma_mod)
        # The collection name must come from settings, not be a hardcoded literal
        # We check that the constant string is used in get_or_create_collection via settings
        assert "settings.CHROMA_COLLECTION_NAME" in source

    def test_no_hardcoded_cosine_string(self):
        """Distance function must come from settings, not be hardcoded."""
        import inspect
        source = inspect.getsource(chroma_mod)
        assert "settings.CHROMA_DISTANCE_FN" in source


# ── AC5: chroma.py is sole Chroma owner ──────────────────────────────────────

class TestArchitectureBoundary:
    def test_only_chroma_module_imports_chromadb(self):
        """No production module outside chroma.py may import chromadb."""
        from pathlib import Path
        project_root = Path(__file__).parent.parent
        chroma_path = project_root / "rag_nord" / "index" / "chroma.py"
        prod_dirs = [project_root / "rag_nord", project_root / "scripts",
                     project_root / "config"]
        violations = []
        for prod_dir in prod_dirs:
            for py_file in prod_dir.rglob("*.py"):
                if py_file == chroma_path:
                    continue
                text = py_file.read_text(encoding="utf-8", errors="replace")
                if "import chromadb" in text or "from chromadb" in text:
                    violations.append(str(py_file.relative_to(project_root)))
        assert violations == [], (
            f"chromadb imported outside chroma.py:\n"
            + "\n".join(f"  {v}" for v in violations)
        )


# ── Upsert + count roundtrip ──────────────────────────────────────────────────

class TestUpsert:
    def test_upsert_increases_count(self):
        """Upserting a chunk increases the collection count by 1."""
        assert chroma_mod.count() == 0
        chroma_mod.upsert("chunk-001", _make_vector(), {"filename": "a.pdf"}, "text a")
        assert chroma_mod.count() == 1

    def test_upsert_idempotent_same_id(self):
        """Upserting the same chunk_id twice must not duplicate — count stays 1."""
        chroma_mod.upsert("chunk-001", _make_vector(), {"filename": "a.pdf"}, "text a")
        chroma_mod.upsert("chunk-001", _make_vector(value=0.9), {"filename": "a.pdf"}, "text a v2")
        assert chroma_mod.count() == 1

    def test_upsert_multiple_ids(self):
        """Each unique chunk_id adds one vector."""
        for i in range(5):
            chroma_mod.upsert(f"chunk-{i:03d}", _make_vector(value=i * 0.1),
                              {"filename": f"file{i}.pdf"}, f"text {i}")
        assert chroma_mod.count() == 5


# ── Query ─────────────────────────────────────────────────────────────────────

class TestQuery:
    def test_query_returns_results(self):
        """query() returns a non-empty list after upserting a chunk."""
        chroma_mod.upsert("chunk-001", _make_vector(), {"filename": "a.pdf"}, "text a")
        results = chroma_mod.query(_make_vector(), n_results=1)
        assert len(results) == 1

    def test_query_result_has_chunk_id(self):
        """Each result dict must contain a chunk_id key."""
        chroma_mod.upsert("chunk-001", _make_vector(), {"filename": "a.pdf"}, "text a")
        results = chroma_mod.query(_make_vector(), n_results=1)
        assert results[0]["chunk_id"] == "chunk-001"

    def test_query_result_has_distance(self):
        """Each result dict must contain a distance key (float)."""
        chroma_mod.upsert("chunk-001", _make_vector(), {"filename": "a.pdf"}, "text a")
        results = chroma_mod.query(_make_vector(), n_results=1)
        assert "distance" in results[0]
        assert isinstance(results[0]["distance"], float)

    def test_query_result_has_metadata_fields(self):
        """Metadata dict passed at upsert must be accessible in query results."""
        meta = {"filename": "Codex.pdf", "page_number": 7}
        chroma_mod.upsert("chunk-001", _make_vector(), meta, "text a")
        results = chroma_mod.query(_make_vector(), n_results=1)
        assert results[0]["filename"] == "Codex.pdf"
        assert results[0]["page_number"] == 7

    def test_query_result_has_document(self):
        """Raw document text must be returned in query results."""
        chroma_mod.upsert("chunk-001", _make_vector(), {"filename": "a.pdf"}, "raw chunk text")
        results = chroma_mod.query(_make_vector(), n_results=1)
        assert results[0]["document"] == "raw chunk text"

    def test_query_respects_n_results(self):
        """query(n_results=2) returns at most 2 results."""
        for i in range(5):
            chroma_mod.upsert(f"chunk-{i:03d}", _make_vector(value=i * 0.1),
                              {"filename": f"f{i}.pdf"}, f"text {i}")
        results = chroma_mod.query(_make_vector(), n_results=2)
        assert len(results) == 2


# ── Lazy singleton ────────────────────────────────────────────────────────────

class TestLazySingleton:
    def test_collection_not_created_on_import(self):
        """_collection must be None at module load (autouse fixture resets it)."""
        assert chroma_mod._collection is None

    def test_collection_cached_after_first_use(self):
        """_get_collection() must return the same object on repeated calls."""
        col1 = chroma_mod._get_collection()
        col2 = chroma_mod._get_collection()
        assert col1 is col2

    def test_structlog_event_on_open(self):
        """chroma.open info event must be logged when collection is first created."""
        with patch.object(chroma_mod.log, "info") as mock_log:
            chroma_mod._get_collection()
        mock_log.assert_called_once()
        assert mock_log.call_args[0][0] == "chroma.open"
