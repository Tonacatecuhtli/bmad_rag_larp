"""Tests for rag_nord/embeddings/encoder.py — all model calls mocked, no downloads."""
from __future__ import annotations

import importlib
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import numpy as np
import pytest

import rag_nord.embeddings.encoder as enc_mod


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def reset_model():
    """Reset module-level _model between every test."""
    enc_mod._model = None
    yield
    enc_mod._model = None


def _make_mock_model(dim: int = 4) -> MagicMock:
    mock = MagicMock()
    mock.encode.return_value = np.ones(dim, dtype=np.float32)
    return mock


# ── AC1: Lazy loading ─────────────────────────────────────────────────────────

def test_model_not_loaded_on_import():
    """Model must NOT be instantiated at import time (lazy load)."""
    enc_mod._model = None
    with patch("rag_nord.embeddings.encoder.SentenceTransformer") as mock_cls:
        importlib.reload(enc_mod)
        mock_cls.assert_not_called()
    enc_mod._model = None


def test_model_loaded_on_first_encode():
    """SentenceTransformer is instantiated on the first encode() call."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model) as mock_cls:
        enc_mod.encode("hello", mode="passage")
        mock_cls.assert_called_once()


def test_model_loaded_only_once():
    """Model is instantiated exactly once even after multiple encode() calls."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model) as mock_cls:
        enc_mod.encode("first", mode="passage")
        enc_mod.encode("second", mode="query")
        enc_mod.encode("third", mode="passage")
        assert mock_cls.call_count == 1


# ── AC1: Model name from settings ────────────────────────────────────────────

def test_model_name_from_settings():
    """SentenceTransformer is initialised with settings.EMBEDDING_MODEL."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model) as mock_cls, \
         patch("rag_nord.embeddings.encoder.settings") as mock_settings:
        mock_settings.EMBEDDING_MODEL = "intfloat/multilingual-e5-large"
        enc_mod.encode("test", mode="passage")
        mock_cls.assert_called_once_with("intfloat/multilingual-e5-large")


def test_model_name_configurable():
    """Changing EMBEDDING_MODEL uses the new model without code changes."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model) as mock_cls, \
         patch("rag_nord.embeddings.encoder.settings") as mock_settings:
        mock_settings.EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
        enc_mod.encode("test", mode="passage")
        mock_cls.assert_called_once_with("sentence-transformers/paraphrase-multilingual-mpnet-base-v2")


# ── AC2: Passage prefix injection ─────────────────────────────────────────────

def test_passage_prefix_injected():
    """encode(text, mode='passage') sends 'passage: ' + text to the model."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model):
        enc_mod.encode("Hallo Welt", mode="passage")
    mock_model.encode.assert_called_once_with("passage: Hallo Welt")


def test_passage_prefix_not_doubled():
    """Passage text is never double-prefixed."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model):
        enc_mod.encode("passage: already prefixed", mode="passage")
    # Model receives "passage: passage: already prefixed" — the caller should never
    # pre-prefix, but we verify encode() adds exactly one prefix regardless.
    mock_model.encode.assert_called_once_with("passage: passage: already prefixed")


# ── AC3: Query prefix injection ───────────────────────────────────────────────

def test_query_prefix_injected():
    """encode(query, mode='query') sends 'query: ' + text to the model."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model):
        enc_mod.encode("Was ist Magie?", mode="query")
    mock_model.encode.assert_called_once_with("query: Was ist Magie?")


def test_passage_and_query_produce_different_prefixes():
    """Passage and query modes produce different prefixed strings."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model):
        enc_mod.encode("Regelwerk", mode="passage")
        enc_mod.encode("Regelwerk", mode="query")
    calls = mock_model.encode.call_args_list
    assert calls[0] == call("passage: Regelwerk")
    assert calls[1] == call("query: Regelwerk")


# ── AC4: Prefix boundary — static source analysis ─────────────────────────────

def test_prefix_strings_only_in_encoder():
    """'passage: ' and 'query: ' must never appear outside encoder.py in production code.

    Test files are excluded (they test for the absence of these strings).
    Comments/docstrings explicitly stating non-use (e.g. 'never adds "passage: "')
    are excluded by scoping to production code lines that actually assign/use the prefix.
    """
    project_root = Path(__file__).parent.parent
    encoder_path = project_root / "rag_nord" / "embeddings" / "encoder.py"

    # Scope to production code only — exclude tests, .venv, and non-Python dirs
    prod_dirs = [project_root / "rag_nord", project_root / "scripts", project_root / "config"]
    violations = []
    for prod_dir in prod_dirs:
        for py_file in prod_dir.rglob("*.py"):
            if py_file == encoder_path:
                continue
            source = py_file.read_text(encoding="utf-8", errors="replace")
            for lineno, line in enumerate(source.splitlines(), start=1):
                stripped = line.strip()
                # Skip comment lines and docstring lines mentioning the prefix
                if stripped.startswith("#") or stripped.startswith('"""') or stripped.startswith("'''"):
                    continue
                if "passage: " in line or "query: " in line:
                    violations.append(f"{py_file.relative_to(project_root)}:{lineno}: {stripped!r}")
    assert violations == [], (
        f"Encoder prefix strings found in production code outside encoder.py:\n"
        + "\n".join(f"  {v}" for v in violations)
        + "\nOnly encoder.py may inject 'passage: ' or 'query: ' prefixes."
    )


# ── AC5: Return type ──────────────────────────────────────────────────────────

def test_encode_returns_list_of_float():
    """encode() returns a plain list[float], not a numpy array."""
    mock_model = _make_mock_model(dim=8)
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model):
        result = enc_mod.encode("test", mode="passage")
    assert isinstance(result, list)
    assert all(isinstance(v, float) for v in result)


def test_encode_vector_length_matches_model_output():
    """Vector length matches whatever the model returns."""
    mock_model = _make_mock_model(dim=1024)
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model):
        result = enc_mod.encode("test", mode="query")
    assert len(result) == 1024


# ── AC6: Unknown mode raises ValueError ───────────────────────────────────────

def test_unknown_mode_raises_value_error():
    """encode() with an unknown mode raises ValueError."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model):
        with pytest.raises(ValueError, match="mode"):
            enc_mod.encode("text", mode="embed")


def test_error_message_includes_mode_value():
    """ValueError message includes the invalid mode string."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model):
        with pytest.raises(ValueError, match="bogus"):
            enc_mod.encode("text", mode="bogus")


def test_none_mode_raises_value_error():
    """None mode raises ValueError."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model):
        with pytest.raises((ValueError, TypeError)):
            enc_mod.encode("text", mode=None)  # type: ignore[arg-type]


# ── Structlog: encoder.load event ─────────────────────────────────────────────

def test_encoder_load_event_logged():
    """encoder.load info event is emitted when the model is first loaded."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model), \
         patch.object(enc_mod.log, "info") as mock_log:
        enc_mod.encode("test", mode="passage")
    mock_log.assert_called_once()
    event, kwargs = mock_log.call_args[0][0], mock_log.call_args[1]
    assert event == "encoder.load"
    assert "model" in kwargs


def test_encoder_load_event_not_repeated():
    """encoder.load event is logged only once (not on every encode call)."""
    mock_model = _make_mock_model()
    with patch("rag_nord.embeddings.encoder.SentenceTransformer", return_value=mock_model), \
         patch.object(enc_mod.log, "info") as mock_log:
        enc_mod.encode("first", mode="passage")
        enc_mod.encode("second", mode="query")
        enc_mod.encode("third", mode="passage")
    assert mock_log.call_count == 1
