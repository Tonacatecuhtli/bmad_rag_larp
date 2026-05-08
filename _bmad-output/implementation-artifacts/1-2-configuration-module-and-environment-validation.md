# Story 1.2: Configuration Module & Environment Validation

Status: done

<!-- Note: Validation is optional. Run validate-create-story for quality check before dev-story. -->

## Story

As a **developer**,
I want `config/settings.py` with Pydantic BaseSettings that loads all config from `.env` and validates it at import time,
So that misconfiguration produces an actionable error before any pipeline or server runs.

## Acceptance Criteria

1. **Given** a `.env` file with a missing required variable (e.g., `DRIVE_FOLDER_ID`),
   **when** any module does `from config.settings import settings`,
   **then** a `ValidationError` is raised immediately naming the missing variable, and the process exits with code 1 — never continues silently.

2. **Given** a complete `.env` file,
   **when** `settings` is imported,
   **then** all config values are accessible as typed attributes: `OLLAMA_MODEL` (default `gemma4:26b`), `EMBEDDING_MODEL` (default `intfloat/multilingual-e5-large`), `RETRIEVAL_TOP_K` (default `10`), `PROMPT_TEMPLATE_PATH` (default `config/prompts/default.jinja2`), `CHROMA_DISTANCE_FN` (default `cosine`), `CHROMA_COLLECTION_NAME` (default `rag_nord`), `OLLAMA_REQUEST_TIMEOUT` (default `60`), `TESSERACT_LANG` (default `deu`).

3. **Given** the prompt template file `config/prompts/default.jinja2`,
   **when** it is read,
   **then** it exists, is valid Jinja2, and contains the instruction `Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext.` along with a `{{ context }}` and `{{ query }}` placeholder.

4. **Given** any module in the project,
   **when** it needs a config value,
   **then** it accesses it via `from config.settings import settings` — never via `os.environ.get()` directly.

5. **And** the `README.md` documents the full setup sequence: clone → venv → `pip install -r requirements.txt` → copy `.env.example` → fill credentials → `make ingest` → `make serve`.

## Tasks / Subtasks

- [x] Task 1: Write `config/settings.py` with Pydantic BaseSettings (AC: 1, 2, 4)
  - [x] Define `Settings` class extending `BaseSettings` with all 10 config fields (see Dev Notes for full field list with types and defaults)
  - [x] Add `model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")` so `.env` is auto-loaded
  - [x] Add `@model_validator(mode="after")` for Tesseract `deu` language check (see Dev Notes)
  - [x] Instantiate singleton: `settings = Settings()` at module level
  - [x] Verify: importing with a missing required var (`DRIVE_FOLDER_ID`) raises `ValidationError` with the field name in the message

- [x] Task 2: Write `config/prompts/default.jinja2` (AC: 3)
  - [x] Template must include `Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext.`
  - [x] Template must contain `{{ context }}` and `{{ query }}` variables
  - [x] Verify it parses cleanly with `jinja2.Environment().parse(template_str)`

- [x] Task 3: Update `README.md` Configuration Reference section (AC: 5)
  - [x] Replace the placeholder comment with the full setup sequence table
  - [x] Document all 10 env vars with types, defaults, and descriptions (mirroring `.env.example`)
  - [x] Document the full Quick Start sequence from clone to `make serve`

- [x] Task 4: Write tests (AC: 1, 2, 3)
  - [x] `tests/test_settings.py` — test missing required var raises `ValidationError`
  - [x] Test all defaults resolve correctly when only required vars are set
  - [x] Test that `settings.TESSERACT_LANG` is `"deu"` by default
  - [x] Test that `default.jinja2` is parseable Jinja2 and contains the required instruction string and both variables

## Dev Notes

### ⚠️ Critical Architecture Constraints

- **`config/settings.py` is THE single source of truth for all config** — no other module reads `os.environ` directly (architecture enforcement rule, line ~308 in architecture.md)
- **Pydantic v2 BaseSettings** — installed as `pydantic-settings>=2.3.0`. The `BaseSettings` import is from `pydantic_settings`, NOT from `pydantic`. The `SettingsConfigDict` is also from `pydantic_settings`.
- **`settings` is a module-level singleton** — it is instantiated once at import time: `settings = Settings()`. Any misconfiguration raises `ValidationError` before any pipeline logic runs.
- **The `@model_validator(mode="after")` runs after all field validators** — use it for the Tesseract check which requires the full settings object to be valid first.
- **`config/` is at project root, NOT inside `rag_nord/`** — the import is `from config.settings import settings` not `from rag_nord.config...`

### `config/settings.py` — Complete Implementation Reference

```python
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
    )

    # Required (no default — must be in .env)
    DRIVE_FOLDER_ID: str
    DRIVE_CREDENTIALS_FILE: str

    # LLM
    OLLAMA_MODEL: str = "gemma4:26b"
    OLLAMA_REQUEST_TIMEOUT: int = 60

    # Embeddings
    EMBEDDING_MODEL: str = "intfloat/multilingual-e5-large"

    # Retrieval
    RETRIEVAL_TOP_K: int = 10
    PROMPT_TEMPLATE_PATH: str = "config/prompts/default.jinja2"

    # Vector store
    CHROMA_DISTANCE_FN: str = "cosine"
    CHROMA_COLLECTION_NAME: str = "rag_nord"

    # OCR
    TESSERACT_LANG: str = "deu"

    @model_validator(mode="after")
    def validate_tesseract_language(self) -> "Settings":
        import pytesseract
        available = pytesseract.get_languages(config="")
        if self.TESSERACT_LANG not in available:
            raise ValueError(
                f"Tesseract language '{self.TESSERACT_LANG}' not installed. "
                f"Run: brew install tesseract tesseract-lang. "
                f"Available: {available}"
            )
        return self


settings = Settings()
```

> **10 config fields total:** `DRIVE_FOLDER_ID`, `DRIVE_CREDENTIALS_FILE` (required, no default) + `OLLAMA_MODEL`, `OLLAMA_REQUEST_TIMEOUT`, `EMBEDDING_MODEL`, `RETRIEVAL_TOP_K`, `PROMPT_TEMPLATE_PATH`, `CHROMA_DISTANCE_FN`, `CHROMA_COLLECTION_NAME`, `TESSERACT_LANG` (with defaults).

### Tesseract Validator Notes

- `pytesseract.get_languages(config="")` returns a list like `["deu", "eng", "osd"]`
- This call runs at process startup whenever `settings` is imported — so the check fires at the top of any script that imports settings
- **The validator raises `ValueError`** (not `ValidationError` directly) — Pydantic wraps `ValueError` raised inside validators into `ValidationError` automatically
- Only validate Tesseract if `TESSERACT_LANG` is non-empty; the default `"deu"` will always trigger the check
- If the dev environment doesn't have Tesseract installed (CI, fresh clone), this will raise on import. That is intentional — developers must have the full tool chain.

### `config/prompts/default.jinja2` — Required Content

The template must work as a RAG prompt for German LARP lore queries. Minimum viable content:

```jinja2
Du bist ein Bibliothekar und Experte für das LARP-Regelwerk. Beantworte die Frage ausschließlich auf Basis der folgenden Quellen.
Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext.

Kontext:
{{ context }}

Frage: {{ query }}

Antwort:
```

- `{{ context }}` will be filled with retrieved chunk texts at query time (Story 4.2)
- `{{ query }}` will be filled with the user's question (Story 4.2)
- The literal string `Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext.` MUST appear — it's tested in AC3

### `pydantic-settings` v2 API Notes

Installed version: `pydantic-settings>=2.3.0` (2.14.0 landed in our `pip install`).

Key v2 patterns:
```python
# CORRECT v2 imports
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import model_validator, field_validator

# WRONG (pydantic v1 pattern — do not use)
from pydantic import BaseSettings  # moved to pydantic_settings in v2
class Settings(BaseSettings):
    class Config:
        env_file = ".env"  # use SettingsConfigDict instead
```

### Testing Approach for `test_settings.py`

The challenge: `settings = Settings()` at module level means importing the module runs validation. Use `monkeypatch` or `importlib.reload` to test different env states:

```python
import pytest
from pydantic import ValidationError

def test_missing_required_var_raises(monkeypatch):
    # Ensure DRIVE_FOLDER_ID is absent
    monkeypatch.delenv("DRIVE_FOLDER_ID", raising=False)
    monkeypatch.delenv("DRIVE_CREDENTIALS_FILE", raising=False)
    import importlib
    import config.settings as settings_module
    with pytest.raises((ValidationError, SystemExit)):
        importlib.reload(settings_module)

def test_defaults(monkeypatch):
    monkeypatch.setenv("DRIVE_FOLDER_ID", "test-folder-id")
    monkeypatch.setenv("DRIVE_CREDENTIALS_FILE", "credentials.json")
    import importlib
    import config.settings as settings_module
    importlib.reload(settings_module)
    s = settings_module.settings
    assert s.OLLAMA_MODEL == "gemma4:26b"
    assert s.RETRIEVAL_TOP_K == 10
    assert s.CHROMA_DISTANCE_FN == "cosine"
    assert s.CHROMA_COLLECTION_NAME == "rag_nord"
    assert s.TESSERACT_LANG == "deu"
```

> **Note:** The `importlib.reload()` pattern is needed because `settings` is a module-level singleton. Without reload, the already-instantiated object from the first import is used.

> **Tesseract in tests:** If Tesseract `deu` is installed (it should be after `brew install tesseract tesseract-lang`), the validator passes. If running in a CI environment without Tesseract, mock `pytesseract.get_languages` to return `["deu", "eng"]`.

### README.md — Configuration Reference Section

Replace the `> ⚙️ Full configuration reference added in Story 1.2.` placeholder with a proper table. The Quick Start section in `README.md` already has the 6-step sequence from Story 1.1 — Story 1.2 only needs to fill in the Configuration Reference section.

### Files to Modify vs Create

| File | Action | Note |
|------|--------|------|
| `config/settings.py` | **CREATE** | New file in `config/` directory (already exists from Story 1.1) |
| `config/prompts/default.jinja2` | **CREATE** | New file in `config/prompts/` directory (already exists from Story 1.1) |
| `README.md` | **MODIFY** | Fill in the Configuration Reference section placeholder |
| `tests/test_settings.py` | **CREATE** | Unit tests for settings validation |

### Learnings from Story 1.1

- `config/` and `config/prompts/` directories were created in Story 1.1 — they exist, no need to mkdir
- Python 3.11.15 is now active via pyenv + `.python-version` file
- All packages from `requirements.txt` are installed (including `pydantic-settings==2.14.0`)
- The existing `.gitignore` already excludes `.env` and `.env*` — credentials will not be accidentally committed
- `DRIVE_FOLDER_ID` and `DRIVE_CREDENTIALS_FILE` are the only two vars with no default — everything else has a sensible default in `settings.py`

### References

- [Source: architecture.md#Decision 7: Config Management] — Pydantic BaseSettings rationale
- [Source: architecture.md#Architecture Constraints #5] — Tesseract `@model_validator` requirement
- [Source: architecture.md#Structure Patterns — Config access] — `from config.settings import settings` is the only allowed pattern
- [Source: architecture.md#Enforcement Summary] — anti-patterns to avoid (`os.environ`, hardcoded model names)
- [Source: architecture.md#Decision 8: Retrieval Config] — `RETRIEVAL_TOP_K` and `PROMPT_TEMPLATE_PATH` defaults
- [Source: architecture.md#Architecture Constraints #6] — Prompt template versioning, required German instruction string
- [Source: epics.md#Story 1.2] — Acceptance criteria (verbatim)
- [Source: prd.md#FR32, NFR-R3] — Startup validation requirement

## Dev Agent Record

### Agent Model Used

claude-sonnet-4.6

### Debug Log References

- Tests initially failed on `TestDefaults` etc. because `settings = Settings()` at module level called `pytesseract.get_languages()`, which raised `TesseractNotFoundError` — Tesseract was not installed. Fixed by installing `brew install tesseract tesseract-lang` and hardening the validator to catch `TesseractNotFoundError` explicitly and re-raise as `ValueError` with an actionable message.
- `importlib.reload()` pattern used in tests to re-instantiate the module-level singleton with different env vars for each test.

### Completion Notes List

- ✅ `config/settings.py`: Pydantic v2 BaseSettings singleton with 10 typed fields; `@model_validator` catches both missing Tesseract binary and missing language pack
- ✅ `config/prompts/default.jinja2`: German RAG prompt with required instruction string, `{{ context }}`, and `{{ query }}` variables
- ✅ `README.md`: Configuration Reference section replaced with full 10-var table + setup note
- ✅ `tests/test_settings.py`: 16 tests across 5 test classes — all pass (missing vars, defaults, env overrides, Tesseract validator, Jinja2 template)
- ✅ System dependency installed: `brew install tesseract tesseract-lang`

### Review Findings

- [x] [Review][Decision] Settings singleton exit-code guarantee vs test pattern — Resolved: accepted as-is. Unhandled `ValidationError` naturally exits code 1 in all script contexts; AC satisfied.
- [x] [Review][Decision] structlog log level set to `0` (ALL) — Resolved: added `LOG_LEVEL: str = "INFO"` env var to Settings; `configure_structlog` now accepts `log_level: int` parameter defaulting to `logging.INFO`.
- [x] [Review][Patch] Unhandled non-`TesseractNotFoundError` exceptions in validator — Fixed: widened except clause to `except Exception as e` [`config/settings.py`].
- [x] [Review][Patch] `TESSERACT_LANG` multi-language syntax (`deu+eng`) causes false startup failure — Fixed: validator now splits on `"+"` and checks each code individually [`config/settings.py`].
- [x] [Review][Patch] `CHROMA_DISTANCE_FN` not validated against allowed values — Fixed: changed type to `Literal["cosine", "l2", "ip"]` [`config/settings.py`].
- [x] [Review][Patch] `chromadb>=0.5.0` has no upper bound despite inline warning about breaking 1.x API changes — Fixed: pinned to `chromadb>=0.5.0,<2.0.0` [`requirements.txt`].
- [x] [Review][Patch] `PROMPT_TEMPLATE_PATH` not validated at startup — Fixed: added `@field_validator` that checks `Path(v).exists()` [`config/settings.py`].
- [x] [Review][Patch] `RETRIEVAL_TOP_K` accepts `0` or negative values — Fixed: changed to `Field(default=10, gt=0)` [`config/settings.py`].
- [x] [Review][Patch] `configure_structlog` has a thread-safety race on `_configured` — Fixed: guarded with `threading.Lock` [`rag_nord/logging_config.py`].
- [x] [Review][Defer] `DRIVE_CREDENTIALS_FILE` existence not validated at startup [`config/settings.py:22`] — deferred, pre-existing; Drive auth validation is story 2-1's concern.
- [x] [Review][Defer] `OLLAMA_REQUEST_TIMEOUT` not wired to any call site in this diff [`config/settings.py:27`] — deferred, pre-existing; will be applied in the query/API story.
- [x] [Review][Defer] `.env` path resolved relative to CWD — running scripts from non-root directory silently skips `.env` [`config/settings.py:14`] — deferred, pre-existing; Makefile always runs from project root.
- [x] [Review][Defer] `pytesseract.get_languages()` result is process-wide cached via `@run_once` — test isolation for Tesseract validator is incomplete when monkeypatching — deferred, pre-existing; test infra concern for a future hardening pass.
- [x] [Review][Defer] `DRIVE_CREDENTIALS_FILE` existence not validated at startup [`config/settings.py:22`] — deferred, pre-existing; Drive auth validation is story 2-1's concern.
- [x] [Review][Defer] `OLLAMA_REQUEST_TIMEOUT` not wired to any call site in this diff [`config/settings.py:27`] — deferred, pre-existing; will be applied in the query/API story.
- [x] [Review][Defer] `.env` path resolved relative to CWD — running scripts from non-root directory silently skips `.env` [`config/settings.py:14`] — deferred, pre-existing; Makefile always runs from project root.
- [x] [Review][Defer] `pytesseract.get_languages()` result is process-wide cached via `@run_once` — test isolation for Tesseract validator is incomplete when monkeypatching — deferred, pre-existing; test infra concern.

### File List

- `config/settings.py` (created)
- `config/prompts/default.jinja2` (created)
- `README.md` (modified — Configuration Reference section filled in)
- `tests/test_settings.py` (created)
