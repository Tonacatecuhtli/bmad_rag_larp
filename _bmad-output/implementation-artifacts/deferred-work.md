# Deferred Work

## Deferred from: quick-dev chat-history-persistence (2026-05-15)

- **Unbounded history growth** — `_save_history` writes the full message list on every interaction; no cap. Acceptable for a single librarian at current usage; add a rolling window (e.g. last 200 messages) if the file grows unwieldy.
- **`HISTORY_FILE` is CWD-relative** — same accepted pattern as `DB_PATH`, `CHROMA_DIR`, etc.; defer to deployment hardening story.
- **Multi-tab race** — two concurrent browser sessions both read/write `chat_history.json`; last writer wins. Single-user local tool; acceptable for now.

## Deferred from: quick-dev clipboard-fix-and-numbered-citations (2026-05-15)

- **Clipboard `fb()` fallback unguarded against null `document.body`** — in `ui/app.py`'s clipboard script, `fb()` calls `document.body.appendChild()` without guarding for null; a `try/catch` inside `fb()` would prevent a silent failure if the Streamlit iframe body is ever unavailable. Low risk in practice.
- **Clipboard script has no unit test** — the `json.dumps + replace` XSS mitigation and the `fb()` fallback path are untested. Not feasible to test via `test_ui.py` without a browser harness, but worth noting for a future E2E pass.

## Deferred from: quick-dev stop-button-503-recovery (2026-05-15)

~~- **"Kopieren" clipboard copy doesn't work**~~ ✅ Fixed in quick-dev clipboard-fix-and-numbered-citations (2026-05-15)
~~- **Numbered source list**~~ ✅ Fixed in quick-dev clipboard-fix-and-numbered-citations (2026-05-15)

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

## Deferred from: code review of 3-2-chroma-vector-index-and-embedding-script (2026-05-08)

- `get_all_chunks()` loads entire corpus into memory with `fetchall()` — for large corpora this will OOM; fix is to yield rows in batches [`rag_nord/metadata/store.py` get_all_chunks()] — acceptable for current corpus size
- Migrated rows get `chunk_text=''`; empty text produces embeddings of only the passage prefix — add a skip/warn guard in `run()` for empty chunk_text [`store.py` migration, `embed_index.py`] — production DB currently has 0 chunks; will be populated fresh by convert_and_chunk
- `_collection` lazy singleton has no threading lock — two simultaneous callers can open two `PersistentClient` instances on the same directory [`rag_nord/index/chroma.py`] — current use is single-threaded; revisit in Story 4 (query API)
- `CHROMA_DIR = Path("data/chroma")` is CWD-relative — running from a non-project-root directory silently creates a shadow collection [`rag_nord/index/chroma.py`] — pre-existing pattern from `store.py` DB_PATH; defer to deployment story
- `encoder.encode()` failure mid-loop leaves Chroma partially indexed with no recovery path — no per-chunk error isolation or embedded-flag in SQLite [`embed_index.py`] — re-run is idempotent via upsert
- `INSERT OR REPLACE` in `upsert_chunk()` deletes and reinserts rows, would cascade-delete any FK-dependent table [`store.py`] — pre-existing; no FK-dependent table exists yet
- `store.init_db()` called outside lock in `main()` rather than inside `run()` — spec Task 2 says `run()` should call `init_db()`; functionally equivalent due to module-level auto-init [`embed_index.py`]
- `query()` silently returns fewer results than `n_results` when collection size < n_results with no signal to caller [`rag_nord/index/chroma.py`] — Story 4 retriever can handle variable-length results
- `chunk_text` has no upper-bound size guard before SQLite write — chunker's sliding window bounds tokens; direct DB writes are internal only
- `_model` singleton in `encoder.py` has the same TOCTOU threading race as `_collection` — pre-existing issue not introduced by this story

## Deferred from: code review of 4-2-generator-ollama-streaming-and-citation-assembly (2026-05-09)

- Mid-stream error events (JSONDecodeError or partial ReadTimeout) can follow token events — JSONDecodeError requires malformed Ollama NDJSON (essentially impossible on localhost); partial-stream ReadTimeout after tokens is unfixable without buffering the whole response, which defeats streaming [`generator.py:125–133`]
- `page_start`/`page_end` always equal to `page_number` — multi-page chunks misrepresented; data model only stores a single `page_number` per chunk; fix requires schema change upstream [`generator.py:69–70`]
- Raw exception message from generic `except Exception` handler forwarded to SSE client without sanitization — needs a project-wide error-message strategy [`generator.py:147`]
- `_template_cache` module-level global not async-safe on concurrent cold-start coroutines — same race pattern as `_model` singleton in `encoder.py`; revisit in concurrency story 4-3 [`generator.py:29–41`]


## Deferred from: code review of 4-3-fastapi-query-endpoint-and-startup-validation (2026-05-09)

- Ollama model name exact-match may false-negative for tagless names — `"llama3"` vs `"llama3:latest"` causes startup abort and permanent `ollama: false` in health despite model being available [`app.py:83, 162`] — current model `gemma4:26b` is fully tagged; add `:latest` normalization if tagless names are needed
- Abandoned `generate()` generator holds open Ollama HTTP connection until GC after client disconnect — `aclose()` scheduled at GC time, not eagerly; repeated disconnects can exhaust Ollama's connection pool [`app.py:145`] — inherent async generator lifecycle limitation; add explicit `aclose()` call on generator in a future hardening pass
- Encoder absence invisible to `/api/health` — health endpoint checks only Ollama and Chroma; post-startup encoder failure (OOM eviction) goes undetected while `/api/query` silently fails [`app.py:155–178`] — add an encoder probe (e.g. `encoder.encode("ping", mode="query")`) to health in a future hardening pass
- Queued disconnected client executes full `retrieve()`+`generate()` pipeline after lock is released — request that blocks on the lock, disconnects, then unblocks will run `retrieve()` before `is_disconnected()` is checked [`app.py:136`] — consequence of the concurrency gate design; check `is_disconnected()` before `retrieve()` in a future hardening pass

- ~~`QUERY_MAX_LEN=2000` chars may exceed e5-large's 512-token limit for long German compound sentences — sentence-transformers silently truncates. Pre-existing from story 3.1 deferred work. Deferred — typical LARP queries are well under 512 tokens; add token-count guard in a future hardening pass.~~ **Addressed (2026-05-09):** `encoder.count_tokens()` added; `RetrieveResult.query_truncated` flag surfaced on every return path; `retriever.query_truncated` structlog warning emitted with `token_count` / `max_tokens` fields. Story 5.1 (UI) should check `result.query_truncated` and show a banner to the librarian (e.g. *"Deine Anfrage wurde gekürzt — versuche sie zu verkürzen"*).

## Deferred from: code review of 4-4-ground-truth-evaluation-harness (2026-05-09)

- Unhandled `retrieve()` exceptions crash evaluation mid-run — spec explicitly permits ValueError to propagate ("developer error"); other runtime exceptions (DB unavailable, network error) also produce tracebacks; acceptable for a dev CLI tool [`scripts/eval_retrieval.py`]
- `expected_source_files: []` silently counts as a miss — `bool(set() & top5)` is always False for an empty expected set; unlikely in a librarian-maintained file, no spec constraint covering it [`scripts/eval_retrieval.py:evaluate()`]

## Deferred from: code review of 5-1-chat-query-input-and-streaming-answer-display (2026-05-09)

- `_iter_sse_events` has zero unit test coverage — spec explicitly said to skip httpx mocking; Story 5.3 adds try/except around this function and is the right place to add respx-mocked tests [`tests/test_ui.py`]
- Error text yielded by `_make_token_generator` stored as assistant message content in `st.session_state.messages` — interim pattern; Story 5.3 owns proper error display/separation [`ui/app.py:_make_token_generator`]

## Deferred from: code review of 5-3-stop-response-copy-and-error-states (2026-05-09)

- `test_iter_sse_events_connect_error_propagates` mocks `httpx.Client.__enter__` for ConnectError — the real ConnectError fires on `client.stream().__enter__()`, not `Client.__enter__()`; test validates error propagation but doesn't exercise the true production path [`tests/test_ui.py`]
- `partial_response` save in `finally` is dead code for caught network exceptions (ConnectError, ReadTimeout, HTTPStatusError, Exception) — all except branches pop user message before `finally` checks `last["role"] == "user"`; partial save only fires for `StopException` (stop button) which is the primary intended use case [`ui/app.py:finally`]

- `st.caption` renders Markdown — a snippet containing `[text](url)` syntax becomes a live clickable link; LARP corpus is controlled content so risk is minimal; harden with `st.text` or markdown-escaping in Story 5.3 [`ui/app.py:_render_citation_cards`]
- Only one of `page_start`/`page_end` present → the available page number is silently dropped; API schema guarantees both or neither so this is a server-side bug scenario; guard can be added as a minor hardening pass [`ui/app.py:_citation_card_html`]

## Deferred from: code review of 6-1-sqlite-conversation-store (2026-05-15)

- **Non-deterministic message ordering for same-microsecond timestamps** — `ORDER BY created_at ASC` has no tiebreaker column; two rapid `append_message` calls sharing the same timestamp produce undefined ordering. Requires schema change (e.g. adding a `sequence INTEGER` column or using `ROWID` in `ORDER BY`). [rag_nord/metadata/store.py:get_conversation_messages]
- **`update_conversation_title` has no not-found log warning** — inconsistent with `suppress_file`, which logs a warning when `rowcount == 0`. Low priority quality improvement for consistency. [rag_nord/metadata/store.py:update_conversation_title]

## Deferred from: code review of 6-2-api-history-support-and-chat-mode (2026-05-15)

- **Jinja2 `autoescape=False` SSTI via corpus content** — `_get_template()` and `_get_chat_template()` both use `autoescape=False`, meaning Jinja2 syntax embedded in indexed corpus chunks would be evaluated as template code. Pre-existing in the generate path; not introduced by story 6-2. Fix requires either `autoescape=True` (breaks `{{ }}` variables) or using `jinja2.Markup` / `escape()` on the context variable before rendering.
- **Context window overflow silently truncates RAG system message** — When history + context + query exceed the model's context window (gemma4:26b default: ~8192 tokens), Ollama silently truncates from the beginning of the prompt, which is the system message carrying the RAG grounding context. The model then answers from parametric memory while still emitting corpus citations — worst-case hallucination. Mitigation: add `MAX_HISTORY_TURNS` setting (Stories 6-4/6-5 context slider is the planned surface).

## Deferred from: code review of 6-3-query-rewriter (2026-05-15)

- **Double-entry risk if caller includes current user turn as last history item** — `history[-6:]` is formatted into `history_text`, then the same query is appended as `"Aktuelle Frage: {query}"`. If the caller mistakenly includes the in-flight query as the last history turn, it appears twice in the prompt. By AC5 contract, `history` contains only prior turns; this is a caller-contract responsibility. [rag_nord/query/rewriter.py:48-53]

## Deferred from: code review of 6-4-ui-conversation-management (2026-05-15)

- `migrate_chat_history_json()` called on every Streamlit rerun — safe for now but a backup restore of `chat_history.json` would silently re-run migration and insert a duplicate conversation. Consider guarding with a session_state one-time flag.
- Markdown rendering of user-supplied conversation title in `st.button` label — crafted first message could spoof adjacent controls. No real attack surface in single-user local deployment; revisit if multi-user mode is ever added.

## Deferred from: code review of 6-5-context-slider-and-history-wiring (2026-05-15)

- No content-length cap on history payload — context_n=10 with long responses could produce a large POST body causing write-timeout or server 413. Acceptable for single-user LARP deployment; revisit if response lengths grow.
