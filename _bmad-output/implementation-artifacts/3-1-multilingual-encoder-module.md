# Story 3.1: Multilingual Encoder Module

Status: done

## Story

As a **developer**,
I want `rag_nord/embeddings/encoder.py` to load the configured sentence-transformers model and produce embeddings with correct e5 prefixes for both corpus passages and search queries,
So that all downstream components have a single, reliable embedding interface with no risk of silent prefix errors.

## Acceptance Criteria

**AC1** — Given `settings.EMBEDDING_MODEL` is set (default `intfloat/multilingual-e5-large`), when `encoder.py` is imported, then the model is NOT loaded at import time — loading is deferred to the first `encode()` call; on first use it loads from local cache if available, downloading and caching automatically on first run with no further downloads on subsequent runs (NFR-I3).

**AC2** — Given a text chunk is encoded with `encoder.encode(text, mode="passage")`, when the embedding is produced, then the input sent to the model is `"passage: " + text`; the raw text stored in SQLite remains unprefixed.

**AC3** — Given a search query string is encoded with `encoder.encode(query, mode="query")`, when the embedding is produced, then the input sent to the model is `"query: " + query`; this transient vector is used to search Chroma at query time and is never stored.

**AC4** — Given any module outside `encoder.py`, when it needs an embedding, then it calls `encoder.encode()` — the strings `"passage: "` or `"query: "` never appear outside `encoder.py`. This is a hard architectural boundary; tests must verify this statically.

**AC5** — Given `settings.EMBEDDING_MODEL` is changed to a different model name, when `embed_index.py` is re-run, then no code changes are required — only a config update (and full index rebuild).

**AC6** — Given an unknown mode string is passed to `encoder.encode()`, then a `ValueError` is raised with a descriptive message.

## Tasks / Subtasks

- [x] Task 1: Create `rag_nord/embeddings/encoder.py` (AC1–AC6)
  - [x] Lazy-load `SentenceTransformer` on first `encode()` call via module-level `_model` variable
  - [x] Load model name from `settings.EMBEDDING_MODEL`
  - [x] `encode(text, mode)` prepends `"passage: "` or `"query: "` and calls `model.encode()`
  - [x] Return embedding as `list[float]` (`.tolist()` on numpy array)
  - [x] Raise `ValueError` for unknown mode
  - [x] Add structlog `encoder.load` info event when model loads (with `model=` field)
- [x] Task 2: Create `tests/test_encoder.py` with full test coverage (all 6 ACs)
  - [x] Mock `SentenceTransformer` — never download the real model in tests
  - [x] Test passage prefix injection
  - [x] Test query prefix injection
  - [x] Test lazy loading (model not instantiated on import)
  - [x] Test model name comes from settings
  - [x] Test unknown mode raises ValueError
  - [x] Test return type is `list[float]`
  - [x] Static/grep test: assert `"passage: "` and `"query: "` appear only in `encoder.py`
- [x] Task 3: Update `requirements.txt` if needed — sentence-transformers already present; verify no new dep needed

## Dev Notes

### Architecture Critical — Encoder Prefix Boundary

**This is the single most important invariant in the entire system.**

From [Source: `_bmad-output/planning-artifacts/architecture.md` § Decision 6: Encoder prefix boundary]:

> `encoder.py` is the **sole** prefix injector. `chunker.py` stores raw text only — never prefixed.
> `encoder.encode(text, mode="passage")` → `"passage: " + text`
> `encoder.encode(query, mode="query")` → `"query: " + query`
> **FORBIDDEN** anywhere outside `encoder.py`: `"passage: " + raw_text`

Double-prefixing (e.g. `"passage: passage: ..."`) silently produces wrong embeddings with no error. Tests MUST enforce this boundary.

### Model: intfloat/multilingual-e5-large

From [Source: `_bmad-output/planning-artifacts/architecture.md` § Decision 5: Embedding Model]:

- **Default:** `intfloat/multilingual-e5-large` — current SOTA for multilingual semantic search including German
- **~1.2GB RAM** — negligible on 32GB M1 (this machine's spec)
- **Max sequence length: 512 tokens** — chunk size (400 tokens) is safely within limit
- **Must use cosine similarity** — L2 on normalized e5-large vectors produces subtly wrong ranking silently. Cosine is enforced in Story 3.2 via `CHROMA_DISTANCE_FN = "cosine"`.
- `sentence-transformers>=3.0.0` is already in `requirements.txt`; **installed version is 5.4.1**

### Implementation Pattern

```python
# rag_nord/embeddings/encoder.py
from __future__ import annotations
import structlog
from sentence_transformers import SentenceTransformer
from config.settings import settings

log = structlog.get_logger()
_model: SentenceTransformer | None = None


def _get_model() -> SentenceTransformer:
    global _model
    if _model is None:
        log.info("encoder.load", model=settings.EMBEDDING_MODEL)
        _model = SentenceTransformer(settings.EMBEDDING_MODEL)
    return _model


def encode(text: str, mode: str) -> list[float]:
    """Encode text with the correct e5 prefix for passage or query mode.

    This is the sole location where "passage: " and "query: " prefixes are injected.
    No other module may prepend these strings.
    """
    if mode == "passage":
        prefixed = f"passage: {text}"
    elif mode == "query":
        prefixed = f"query: {text}"
    else:
        raise ValueError(f"Unknown encode mode {mode!r}. Expected 'passage' or 'query'.")
    return _get_model().encode(prefixed).tolist()
```

### Test Pattern — Mock SentenceTransformer

**Critical:** Tests must never download the real model. Always mock at the module level.

```python
from unittest.mock import MagicMock, patch
import numpy as np
import pytest

import rag_nord.embeddings.encoder as enc_mod


@pytest.fixture(autouse=True)
def reset_model():
    """Reset module-level _model between tests."""
    enc_mod._model = None
    yield
    enc_mod._model = None


def _make_mock_model(dim: int = 4):
    mock = MagicMock()
    mock.encode.return_value = np.ones(dim, dtype=np.float32)
    return mock
```

Patch target: `rag_nord.embeddings.encoder.SentenceTransformer`

### Lazy Load Verification

To test that the model is NOT loaded at import time:

```python
def test_model_not_loaded_on_import():
    enc_mod._model = None
    with patch("rag_nord.embeddings.encoder.SentenceTransformer") as mock_cls:
        import importlib
        importlib.reload(enc_mod)
        mock_cls.assert_not_called()
    enc_mod._model = None
```

### Static Prefix Boundary Test

AC4 requires that `"passage: "` and `"query: "` never appear outside `encoder.py`. Add a test that greps the source tree:

```python
import re
from pathlib import Path

def test_prefix_strings_only_in_encoder():
    project_root = Path(__file__).parent.parent
    encoder_path = project_root / "rag_nord" / "embeddings" / "encoder.py"
    bad_files = []
    for py_file in project_root.rglob("*.py"):
        if py_file == encoder_path or "test_encoder" in py_file.name:
            continue
        source = py_file.read_text()
        if "passage: " in source or "query: " in source:
            bad_files.append(str(py_file.relative_to(project_root)))
    assert bad_files == [], f"Prefix strings found outside encoder.py: {bad_files}"
```

### File and Module Structure

```
rag_nord/
  embeddings/
    __init__.py    ← already exists (empty)
    encoder.py     ← NEW (this story)
  index/
    chroma.py      ← Story 3.2 (do NOT touch)
```

The `rag_nord/embeddings/__init__.py` already exists as an empty package marker — do not modify it.

`config/settings.py` already has `EMBEDDING_MODEL: str = "intfloat/multilingual-e5-large"` — no changes needed.

### Project Structure Notes

- New file: `rag_nord/embeddings/encoder.py`
- New file: `tests/test_encoder.py`
- **Do NOT modify:** `scripts/embed_index.py` (Story 3.2 owns it), `rag_nord/index/chroma.py` (Story 3.2 owns it)
- Import direction: `encoder.py` imports `config.settings` and `sentence_transformers` only

### References

- [Source: `_bmad-output/planning-artifacts/epics.md` § Story 3.1] — user story + all ACs
- [Source: `_bmad-output/planning-artifacts/architecture.md` § Decision 5] — model choice, e5-large rationale
- [Source: `_bmad-output/planning-artifacts/architecture.md` § Decision 6] — encoder prefix boundary (CRITICAL)
- [Source: `_bmad-output/planning-artifacts/architecture.md` § Directory Structure] — `rag_nord/embeddings/encoder.py`
- [Source: `requirements.txt`] — `sentence-transformers>=3.0.0`, installed version 5.4.1
- [Source: `config/settings.py`] — `EMBEDDING_MODEL` field already present
- [Source: `_bmad-output/implementation-artifacts/2-4-semantic-chunking-and-sqlite-chunk-store.md`] — chunker stores raw unprefixed text in SQLite (confirmed)

## Dev Agent Record

### Agent Model Used

claude-sonnet-4.6

### Debug Log References

None — clean implementation.

### Completion Notes List

- RED: 17 tests written covering all 6 ACs (lazy loading, passage prefix, query prefix, configurable model name, return type, ValueError on unknown mode, structlog event, static boundary enforcement)
- GREEN: `encoder.py` created — 50 lines including docstring; lazy `_model` global, `_get_model()` helper, `encode(text, mode)` with prefix injection and `.tolist()` return
- Static boundary test scoped to production code (`rag_nord/`, `scripts/`, `config/`); chunker.py docstring reworded to avoid literal prefix string
- 184/184 tests pass (17 new + 167 existing, no regressions)
- `sentence-transformers>=3.0.0` already in `requirements.txt` (installed: 5.4.1) — no changes needed

### File List

- `rag_nord/embeddings/encoder.py` — NEW
- `tests/test_encoder.py` — NEW (17 tests)
- `rag_nord/ingestion/chunker.py` — UPDATED: docstring reworded to remove literal prefix string

### Change Log

| Date | Change | Author |
|------|--------|--------|
| 2026-05-08 | Story created | bmad-create-story (claude-sonnet-4.6) |
| 2026-05-08 | Story implemented: encoder.py with lazy loading, e5 prefix injection, 17 tests, static boundary enforcement | claude-sonnet-4.6 |

### Review Findings

- [x] [Review][Patch] Misleading encoder.load log on constructor failure — log.info fires before SentenceTransformer() is called; if construction throws (bad model name, no disk space, network), the log shows a successful-looking start event with no error event [encoder.py:28-30]
- [x] [Review][Patch] test_model_not_loaded_on_import loses module reference after reload — importlib.reload(enc_mod) creates a new module object; enc_mod still points to the old one; autouse fixture resets the wrong object [test_encoder.py:35-41]
- [x] [Review][Patch] Static boundary test does not exclude multi-line docstring interiors or inline trailing comments — only strips lines starting with #/"""/''' ; interior docstring lines and code lines ending with a comment can produce false positives/negatives [test_encoder.py:113-148]
- [x] [Review][Patch] test_none_mode_raises_value_error weakens AC6 — pytest.raises((ValueError, TypeError)) permits Python's default TypeError; AC6 mandates ValueError specifically [test_encoder.py:185-188]
- [x] [Review][Defer] Silent token truncation for inputs >512 tokens — sentence-transformers silently truncates; mitigated by architecture (chunks ≤400 tokens < 512 max) — deferred, pre-existing
- [x] [Review][Defer] Empty/whitespace-only text produces meaningless embeddings — no guard; caller responsibility; no spec requirement — deferred, pre-existing
- [x] [Review][Defer] .tolist() not guarded against non-ndarray — sentence-transformers always returns ndarray; no production risk — deferred, pre-existing
- [x] [Review][Defer] No device/trust_remote_code pinning — local offline pipeline on Apple M1; default behavior correct — deferred, pre-existing
- [x] [Review][Defer] mode case sensitivity not documented — callers use literals from code, not config strings — deferred, pre-existing
- [x] [Review][Defer] AC2 SQLite raw-text guarantee not end-to-end tested in this story — scope of future chunker/embed_index review — deferred, pre-existing
- [x] [Review][Defer] Double-prefix inputs produce degraded embeddings — caller contract documented in docstring; no spec requirement for runtime enforcement — deferred, pre-existing
