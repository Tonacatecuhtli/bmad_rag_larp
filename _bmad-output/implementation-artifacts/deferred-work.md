# Deferred Work

## Deferred from: code review of 1-2-configuration-module-and-environment-validation (2026-05-08)

- `DRIVE_CREDENTIALS_FILE` existence not validated at startup [`config/settings.py:22`] — Drive auth validation is story 2-1's concern.
- `OLLAMA_REQUEST_TIMEOUT` not wired to any call site in this diff [`config/settings.py:27`] — Will be applied in the query/API story.
- `.env` path resolved relative to CWD — running scripts from non-root directory silently skips `.env` [`config/settings.py:14`] — Makefile always runs from project root; acceptable for now.
- `pytesseract.get_languages()` result is process-wide cached via `@run_once` — test isolation for Tesseract validator is incomplete when monkeypatching — test infra concern for a future hardening pass.
