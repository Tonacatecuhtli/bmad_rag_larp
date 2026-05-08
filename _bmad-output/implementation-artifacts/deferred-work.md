# Deferred Work

## Deferred from: code review of 1-2-configuration-module-and-environment-validation (2026-05-08)

- `DRIVE_CREDENTIALS_FILE` existence not validated at startup [`config/settings.py:22`] — Drive auth validation is story 2-1's concern.
- `OLLAMA_REQUEST_TIMEOUT` not wired to any call site in this diff [`config/settings.py:27`] — Will be applied in the query/API story.
- `.env` path resolved relative to CWD — running scripts from non-root directory silently skips `.env` [`config/settings.py:14`] — Makefile always runs from project root; acceptable for now.
- `pytesseract.get_languages()` result is process-wide cached via `@run_once` — test isolation for Tesseract validator is incomplete when monkeypatching — test infra concern for a future hardening pass.

## Deferred from: code review of 2-0 and 2-1 (2026-05-08)

- Module-level `init_db()` runs on every import [`store.py:184`] — same pattern as `settings = Settings()` (accepted in 1-2 review); defer to pipeline-startup refactor story.
- `DB_PATH = Path("data/metadata.db")` CWD-relative [`store.py:15`] — same pattern as `.env` (accepted in 1-2 review); defer to deployment story.
- `TOKEN_PATH = "token.json"` CWD-relative [`drive.py:28`] — same pattern; defer to deployment story.
- `download_binary` loads full file into memory before writing [`drive.py:download_binary`] — streaming optimization; no correctness issue at current corpus sizes.
- No connection pool / thread-local handling [`store.py:_get_connection`] — concurrent ingestion not in scope until Epic 4+.
- `INSERT OR REPLACE` on `chunks` changes rowid [`store.py:upsert_chunk`] — no table currently FK-references `chunk_id`; revisit when chunk reference tables are added in Epic 3.
