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

---

## Group C — Stories 2-2 through 2-5 (reviewed 2026-05-08)

| ID | Story | Finding | Risk | Recommended Action |
|----|-------|---------|------|-------------------|
| GC-D1 | 2-2 | `dedup_files()` does not persist suppression to DB — `FileRecord.suppressed` only updated in memory for single run | Low | Call `store.suppress_file()` per suppressed file in `convert_and_chunk.py`; add test |
| GC-D2 | 2-3 | `_download_binary` does not validate Content-Type against expected MIME — wrong file type silently stored | Low | Add MIME header check after download; log warning and delete if mismatch |
| GC-D3 | 2-4 | `chunk_document` does not guard against empty `result.pages` input | Negligible | Covered by P5 (extractor returns None for 0-page docs); add defensive assert if desired |
| GC-D4 | 2-5 | `LOCK_FILE` path hardcoded as `data/.ingest.lock` — not configurable via `Settings` | Low | Add `INGEST_LOCK_FILE: Path = Path("data/.ingest.lock")` to `Settings` |

---

## Deferred from: code review of 3-1-multilingual-encoder-module (2026-05-08)

- Silent token truncation for inputs >512 tokens — sentence-transformers silently truncates; mitigated by 400-token chunk limit < 512 max sequence length; revisit if chunk size is increased
- Empty/whitespace-only text produces meaningless embeddings — no guard in encoder.encode(); caller (embed_index.py) should filter before calling
- .tolist() not guarded against non-ndarray return — sentence-transformers always returns ndarray; no production risk; guard if library is changed
- No device/trust_remote_code pinning in SentenceTransformer() — local offline M1 pipeline; revisit if deployment target changes
- mode case sensitivity not documented — callers use string literals; document if mode becomes configurable
- AC2 SQLite raw-text guarantee not end-to-end tested — verify in Story 3.2 review that embed_index.py never writes prefixed text to SQLite
- Double-prefix inputs produce degraded embeddings — caller contract documented; consider adding a runtime guard (startswith check) in a future hardening pass
