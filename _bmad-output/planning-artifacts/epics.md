---
stepsCompleted: ['step-01-validate-prerequisites', 'step-02-design-epics', 'step-03-create-stories', 'step-04-final-validation', 'epic-6-added-2026-05-15']
inputDocuments:
  - _bmad-output/planning-artifacts/prd.md
  - _bmad-output/planning-artifacts/architecture.md
---

# Rag Nord - Epic Breakdown

## Overview

This document provides the complete epic and story breakdown for Rag Nord, decomposing the requirements from the PRD and Architecture into implementable stories.

## Requirements Inventory

### Functional Requirements

FR1: Developer can sync all files from a Google Drive folder tree, including all nested subfolders recursively
FR2: System processes only supported file types (Google Docs, DOCX, PDF) during sync; all other file types are silently skipped
FR3: System captures Drive metadata for each synced file (fileId, filename, mimeType, modifiedTime, folder path, webViewLink)
FR4: System resolves format conflicts for the same logical document by applying format priority: Google Doc > DOCX > PDF
FR5: System extracts text from PDF files using text-layer extraction with Tesseract OCR fallback for scanned pages
FR6: System extracts text from DOCX files
FR7: System exports Google Docs as plain text via Drive API
FR8: System performs German-language OCR on scanned pages, with support for mixed German/English pages
FR9: System computes a sha256 content hash for each extracted document for deduplication
FR10: System deduplicates documents with the same logical name within the same format tier using modifiedTime and sha256
FR11: System chunks extracted text into semantic segments and stores chunk metadata (fileId, filename, page_start, page_end, sha256, snippet)
FR12: Developer can configure the embedding model via environment variable or config file without code changes
FR13: System computes embeddings for all chunks using the configured multilingual model
FR14: System stores embeddings in a disk-backed vector index
FR15: Librarian can submit a natural-language query in German
FR16: System retrieves the top-K most semantically relevant chunks for a given query
FR17: System ensures queries containing proper nouns or invented vocabulary are never silently failed, using full-text fallback search when semantic retrieval yields no results
FR18: System generates a grounded answer by combining retrieved chunks with a locally-running LLM
FR19: System streams the generated response progressively so the librarian sees tokens building in real time
FR20: System returns the closest matching content with citations alongside a clear statement that no direct answer was found, when the corpus contains no exact match
FR21: System assembles citations exclusively from retrieved chunk metadata, never from LLM-generated content
FR22: System enforces query input length limits to prevent LLM context overflow
FR23: System blocks a new query submission while a response is actively streaming, or requires the librarian to stop the current response first
FR24: Librarian can view citations alongside each answer, showing filename, page range, and text snippet per cited chunk
FR25: Librarian can open the source document directly from a citation link (Google Drive webViewLink)
FR26: Librarian can stop an in-progress response generation
FR27: Librarian can copy a response to clipboard
FR28: Citation display defines behavior when multiple citations are returned (count, ordering, overflow handling)
FR29: System handles inaccessible or permission-denied Drive citation links gracefully
FR31: System displays a clear error state when the LLM is unavailable or times out during response generation
FR32: System validates required local models (LLM, embedding) are present at startup and provides actionable error if missing; also validates Tesseract "deu" language pack presence
FR33: Developer can view a per-file ingest status log showing success, OCR-flagged, or skipped status for each processed file
FR34: Developer can inspect and manually correct per-file dedup entries in the metadata store
FR35: System prevents concurrent ingest runs and surfaces a clear error if re-triggered while a run is in progress (via data/.ingest.lock)
FR37: Developer can install and run the full system from a GitHub clone in under 30 minutes using documented setup steps
FR38: Developer can configure Drive credentials, embedding model, and LLM model via environment variables or a config file
FR39: Developer can run the ground-truth test suite to validate retrieval quality against known query/answer pairs (launch gate: recall@5 ≥ 0.80)
FR40: Librarian can start a new conversation from the UI, clearing the active session without losing previous conversations
FR41: The system persists all conversations in SQLite; each conversation has an auto-generated title derived from the first 1–5 messages (heuristic: first 60 characters of the first user message, extended with keywords from messages 2–5 if available)
FR42: Librarian can view a list of past conversations in the UI sidebar, identified by auto-generated title and creation timestamp, and select any to resume
FR43: Resuming a conversation displays its full message history; new queries sent in a resumed conversation send only the last N messages to the LLM (N controlled by context slider); full history is display-only
FR44: Librarian can delete individual conversations from the history list; deletion is permanent after an in-UI confirmation step

*(Growth — out of scope for MVP: FR30 multi-turn session context; FR36 incremental sync; FR40–FR44 conversation management)*

### NonFunctional Requirements

NFR-P1: Time to first token ≤ 4s on Mac M1 hardware for typical queries (≤ 500 chars, corpus ≤ 60K chunks)
NFR-P2: Streaming response begins within the 4s window; total response time is model-dependent and communicated via visible progress
NFR-P3: Full corpus ingest (3,000 files) completes within a single overnight run without manual intervention
NFR-P4: System is optimised for single concurrent user; no multi-user throughput requirement
NFR-R1: Ingest is idempotent — re-running on unchanged files produces no duplicate chunks or metadata entries
NFR-R2: The SQLite metadata store is the source of truth; the vector index is fully reconstructible from it without re-syncing from Drive
NFR-R3: System detects and reports vector store inconsistency at startup rather than serving silently incorrect results
NFR-R4: A failed or interrupted ingest run does not corrupt the existing index; partial results are isolated or rolled back
NFR-I1: Drive API sync retries with exponential backoff on rate limit or transient errors (using google.api_core.retry.Retry); sync progress is resumable on interruption
NFR-I2: Ollama requests time out after a configurable duration (default: 60s) with a clear user-facing error rather than hanging indefinitely
NFR-I3: Embedding model is downloaded automatically on first run and cached locally for all subsequent offline use
NFR-S1: Drive API credentials are stored in a local .env file excluded from version control via .gitignore; the repository contains no secrets
NFR-S2: All corpus data and embeddings remain local; no outbound network calls occur except Drive API sync and model downloads
NFR-S3: The web UI requires no authentication — explicitly scoped to a private local network and not designed as a security boundary

### Additional Requirements

*(Architecture technical requirements that directly affect implementation)*

- **No starter template:** Project structure is custom-defined; initialization is the first implementation story
- **Implementation sequence (hard dependencies):** config/settings.py → metadata/store.py → ingestion modules → embeddings/encoder.py → index/chroma.py → scripts → query/retriever.py + generator.py → api/app.py → ui/app.py
- **Encoder prefix boundary:** encoder.py is the sole prefix injector. chunker.py stores raw text only — never prefixed. Double-prefixing silently produces wrong embeddings.
- **SQLite schema:** Minimum columns: chunk_id (PK), source_file_id, filename, web_view_link, page_number, chunk_index, token_count, content_hash (SHA-256), ingest_timestamp. Upsert keyed on (source_file_id, chunk_index).
- **Chroma distance function:** Must use cosine similarity (hnsw:space: cosine) — L2 on normalized vectors produces subtly wrong ranking with no error.
- **SSE stream cancellation:** FastAPI SSE generator must poll await request.is_disconnected() on every token iteration. OLLAMA_REQUEST_TIMEOUT explicit in settings.py (default: 60s).
- **Tesseract startup validation:** settings.py @model_validator must verify "deu" is in pytesseract.get_languages() — Tesseract silently falls back to English OCR if deu pack is missing.
- **Prompt template versioning:** LLM prompt lives at config/prompts/default.jinja2, loaded via settings.PROMPT_TEMPLATE_PATH. Must include: "Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext."
- **Ground-truth harness launch gate:** recall@5 ≥ 0.80; verifies both answer quality AND citation accuracy (correct filename — wrong filename means librarian can't open the source).
- **Process separation (memory ceiling):** Ingest scripts and query server must NOT run concurrently. ~32GB M1 approaches ceiling during gemma4:26b + e5-large + Chroma + FastAPI + Streamlit concurrent load.
- **Drive sync cadence:** Upsert keyed on source_file_id (Drive stable ID) — renames update filename without losing chunk history.
- **Concurrency lock mechanism (FR35):** Lock file at data/.ingest.lock using Python fcntl.flock (Unix) or pid-file. All three ingest scripts check/acquire lock.
- **Drive backoff (NFR-I1):** Use google.api_core.retry.Retry (transitive dep of google-api-python-client — zero extra deps). Wrap all Drive API calls in drive.py with Retry(predicate=retry.if_transient_error, deadline=300.0).
- **Makefile targets:** make ingest = drive_sync.py → convert_and_chunk.py → embed_index.py (sequential, exit-on-failure); make serve = uvicorn rag_nord.api.app:app --host 0.0.0.0 --port 8000; make test; make eval
- **.gitignore minimum entries:** data/, .env, __pycache__/, .venv/, *.pyc
- **Configuration variables:** OLLAMA_MODEL (default: gemma4:26b), EMBEDDING_MODEL (default: intfloat/multilingual-e5-large), RETRIEVAL_TOP_K (default: 10), PROMPT_TEMPLATE_PATH, CHROMA_DISTANCE_FN (cosine), CHROMA_COLLECTION_NAME (default: rag_nord), OLLAMA_REQUEST_TIMEOUT (default: 60s), TESSERACT_LANG
- **SSE event schema:** Typed event objects: {type: token, content}, {type: citation, filename, page_start, page_end, snippet, web_view_link}, {type: done}, {type: error, message}
- **Chunk size:** 400-token chunks, 50-token overlap (e5-large 512-token max constraint)
- **Module import direction (one-way):** scripts/ imports from rag_nord.*; ui/app.py communicates with api/app.py via HTTP only — no direct Python imports

### UX Design Requirements

*(No UX Design document present — Streamlit SPA with best-effort semantic HTML)*

### FR Coverage Map

```
FR1:  Epic 2 — Drive recursive sync
FR2:  Epic 2 — Ignore Excel/Sheets
FR3:  Epic 2 — Capture Drive metadata
FR4:  Epic 2 — Format priority dedup (Doc > DOCX > PDF)
FR5:  Epic 2 — PDF text extraction + OCR fallback
FR6:  Epic 2 — DOCX text extraction
FR7:  Epic 2 — Google Docs plain-text export
FR8:  Epic 2 — German OCR (Tesseract -l deu / deu+eng)
FR9:  Epic 2 — sha256 content hash
FR10: Epic 2 — modifiedTime + sha256 dedup within format tier
FR11: Epic 2 — Semantic chunking + chunk metadata in SQLite
FR12: Epic 3 — Configurable embedding model via env var
FR13: Epic 3 — Compute multilingual embeddings
FR14: Epic 3 — Store vectors in Chroma disk-backed index
FR15: Epic 4 — Submit German natural-language query
FR16: Epic 4 — Retrieve top-K semantic chunks
FR17: Epic 4 — Full-text fallback for invented vocabulary
FR18: Epic 4 — Grounded answer via local LLM
FR19: Epic 4 — Streaming response (tokens)
FR20: Epic 4 — Graceful null / no-match response
FR21: Epic 4 — Citations from chunk metadata only (never LLM)
FR22: Epic 4 — Query input length limits
FR23: Epic 4 — Block new query during active stream
FR24: Epic 5 — Citation display (filename + page + snippet)
FR25: Epic 5 — Drive webViewLink opens source document
FR26: Epic 5 — Stop in-progress response
FR27: Epic 5 — Copy response to clipboard
FR28: Epic 5 — Citation overflow / ordering behaviour
FR29: Epic 5 — Graceful handling of inaccessible Drive links
FR31: Epic 4 — LLM unavailable / timeout error state
FR32: Epic 4 — Startup validation (models + Tesseract deu)
FR33: Epic 2 — Per-file ingest status log
FR34: Epic 2 — Inspect and correct dedup entries in SQLite
FR35: Epic 2 — Concurrency lock (data/.ingest.lock)
FR37: Epic 1 — Clone-to-query < 30 min setup
FR38: Epic 1 — Configure via env vars / config file
FR39: Epic 4 — Ground-truth test suite (recall@5 ≥ 0.80)
FR30: Epic 6 — Multi-turn context: query rewriting + history to Ollama /api/chat + context window slider
FR40: Epic 6 — New conversation button
FR41: Epic 6 — SQLite conversation persistence + auto-title
FR42: Epic 6 — Sidebar conversation list + resume
FR43: Epic 6 — Resume displays full history; LLM receives last N turns per slider
FR44: Epic 6 — Delete conversation with confirmation
```

## Epic List

### Epic 1: Project Foundation & Developer Setup
A developer can clone the repository, install dependencies, configure credentials, and have a verified working project structure with all tooling in place — ready for pipeline work to begin.
**FRs covered:** FR37, FR38
**NFRs:** NFR-S1, NFR-S2, NFR-S3
**Architecture deliverables:** Custom project structure, `config/settings.py` (Pydantic BaseSettings + startup validators), `.env.example`, `.gitignore`, `requirements.txt`, `README.md`, `Makefile`, prompt template, `__init__.py` files

### Epic 2: Corpus Ingestion Pipeline
A developer can sync documents from Google Drive, extract and chunk text (including German OCR), deduplicate across formats and versions, and have all chunks tracked in SQLite — with a full per-file ingest log and concurrency protection.
**FRs covered:** FR1, FR2, FR3, FR4, FR5, FR6, FR7, FR8, FR9, FR10, FR11, FR33, FR34, FR35
**NFRs:** NFR-I1, NFR-R1, NFR-R4, NFR-P3

### Epic 3: Embedding & Vector Index
A developer can embed all chunked documents using the configured multilingual model and store vectors in a Chroma index — with the embedding model switchable via config and the index fully reconstructible from SQLite.
**FRs covered:** FR12, FR13, FR14
**NFRs:** NFR-I3, NFR-R2

### Epic 4: Query API & RAG Engine
A librarian can submit a German natural-language query and receive a grounded, citation-backed streaming answer via the FastAPI endpoint — with fallback full-text search for invented vocabulary, graceful null responses, LLM error handling, and a passing ground-truth test suite (recall@5 ≥ 0.80).
**FRs covered:** FR15, FR16, FR17, FR18, FR19, FR20, FR21, FR22, FR23, FR31, FR32, FR39
**NFRs:** NFR-P1, NFR-P2, NFR-I2, NFR-R3

### Epic 5: Librarian Chat Interface
A librarian can use the Streamlit web UI to submit queries, read streaming answers with clickable citation cards (filename + page + snippet + Drive link), stop in-progress responses, copy answers, and see graceful null or error states.
**FRs covered:** FR24, FR25, FR26, FR27, FR28, FR29
**NFRs:** NFR-P4

### Epic 6: Multi-Turn Conversation & Session Management
A librarian can have multi-turn conversations where follow-up questions with pronouns and implicit references are understood, previous conversations are persisted and resumable from a sidebar, and a context slider controls how many prior turns the LLM sees.
**FRs covered:** FR30, FR40, FR41, FR42, FR43, FR44
**NFRs:** NFR-P1, NFR-P4

<!-- Repeat for each epic in epics_list (N = 1, 2, 3...) -->

## Epic 1: Project Foundation & Developer Setup

A developer can clone the repository, install dependencies, configure credentials, and have a verified working project structure with all tooling in place — ready for pipeline work to begin.

### Story 1.1: Project Scaffold & Tooling

As a **developer**,
I want the complete project directory structure, dependency list, Makefile, README, and version control configuration in the repository,
So that I can clone it and have a working Python environment with all tooling in under 30 minutes.

**Acceptance Criteria:**

**Given** a fresh GitHub clone,
**When** I run `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`,
**Then** all dependencies install cleanly with no errors or version conflicts.

**Given** the repository root,
**When** I inspect the directory tree,
**Then** all directories and files defined in the architecture exist: `config/`, `config/prompts/`, `scripts/`, `rag_nord/` (with all sub-packages and `__init__.py` files), `ui/`, `data/` (gitignored), `tests/`, `tests/ground_truth/`.

**Given** the `.env.example` file,
**When** I copy it to `.env`,
**Then** all required configuration variables are present with placeholder values and inline comments describing each (Drive credentials, model names, retrieval params, paths).

**Given** the `.gitignore`,
**When** I check its contents,
**Then** it excludes at minimum: `data/`, `.env`, `__pycache__/`, `.venv/`, `*.pyc`.

**Given** the `Makefile`,
**When** I run `make` or `make help`,
**Then** the four targets `ingest`, `serve`, `test`, and `eval` are shown with descriptions; `make ingest` chains `drive_sync.py → convert_and_chunk.py → embed_index.py` sequentially with exit-on-failure.

### Story 1.2: Configuration Module & Environment Validation

As a **developer**,
I want `config/settings.py` with Pydantic BaseSettings that loads all config from `.env` and validates it at import time,
So that misconfiguration produces an actionable error before any pipeline or server runs.

**Acceptance Criteria:**

**Given** a `.env` file with a missing required variable (e.g., `DRIVE_FOLDER_ID`),
**When** any module does `from config.settings import settings`,
**Then** a `ValidationError` is raised immediately naming the missing variable, and the process exits with code 1 — never continues silently.

**Given** a complete `.env` file,
**When** `settings` is imported,
**Then** all config values are accessible as typed attributes: `OLLAMA_MODEL` (default `gemma4:26b`), `EMBEDDING_MODEL` (default `intfloat/multilingual-e5-large`), `RETRIEVAL_TOP_K` (default `10`), `PROMPT_TEMPLATE_PATH` (default `config/prompts/default.jinja2`), `CHROMA_DISTANCE_FN` (default `cosine`), `CHROMA_COLLECTION_NAME` (default `rag_nord`), `OLLAMA_REQUEST_TIMEOUT` (default `60`), `TESSERACT_LANG` (default `deu`).

**Given** the prompt template file `config/prompts/default.jinja2`,
**When** it is read,
**Then** it exists, is valid Jinja2, and contains the instruction `Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext.` along with a `{{ context }}` and `{{ query }}` placeholder.

**Given** any module in the project,
**When** it needs a config value,
**Then** it accesses it via `from config.settings import settings` — never via `os.environ.get()` directly.

**And** the `README.md` documents the full setup sequence: clone → venv → `pip install -r requirements.txt` → copy `.env.example` → fill credentials → `make ingest` → `make serve`.

## Epic 2: Corpus Ingestion Pipeline

A developer can sync documents from Google Drive, extract and chunk text (including German OCR), deduplicate across formats and versions, and have all chunks tracked in SQLite — with a full per-file ingest log and concurrency protection.

### Story 2.0: SQLite Schema & Metadata Store Foundation

As a **developer**,
I want `rag_nord/metadata/store.py` to exist with the full SQLite schema and upsert functions for both file records and chunk records,
So that all subsequent ingestion stories can write to the database through a single, architecture-compliant module without touching SQLite directly.

**Acceptance Criteria:**

**Given** the project is set up (Epic 1 complete),
**When** `store.py` is imported,
**Then** it creates `data/metadata.db` (and the `data/` directory if absent) with the `files` table containing: `source_file_id` (PK), `filename`, `mime_type`, `modified_time`, `folder_path`, `web_view_link`, `format_priority`, `suppressed` (boolean); and the `chunks` table containing: `chunk_id` (PK), `source_file_id`, `filename`, `web_view_link`, `page_number`, `chunk_index`, `token_count`, `content_hash` (SHA-256), `ingest_timestamp`.

**Given** a file record is upserted via `store.upsert_file(record)`,
**When** the same `source_file_id` is upserted again with updated fields,
**Then** the existing row is updated in place — no duplicate rows are created.

**Given** a chunk record is upserted via `store.upsert_chunk(chunk)`,
**When** the same `(source_file_id, chunk_index)` key is upserted again,
**Then** the existing row is updated in place — no duplicate chunks are created (NFR-R1).

**Given** any module in the project needs to read or write `data/metadata.db`,
**When** it does so,
**Then** it calls functions in `rag_nord/metadata/store.py` — no other module contains SQLite connection or cursor code.

**And** `store.py` uses a context-managed connection that always commits or rolls back atomically — a failed upsert does not leave the database in a partially written state (NFR-R4).

### Story 2.1: Drive File Discovery & Metadata Capture

As a **developer**,
I want `scripts/drive_sync.py` to recursively traverse the configured Drive folder tree, capture metadata for all supported files, and persist file records to SQLite,
So that I have a complete, structured inventory of the corpus before any text extraction begins.

**Acceptance Criteria:**

**Given** a configured `DRIVE_FOLDER_ID` and valid OAuth credentials,
**When** I run `python scripts/drive_sync.py`,
**Then** all files in the folder tree (including nested subfolders) are discovered and their metadata recorded in SQLite: `source_file_id`, `filename`, `mime_type`, `modified_time`, `folder_path`, `web_view_link`.

**Given** the Drive folder contains any file,
**When** sync runs,
**Then** only files matching the supported mime types (Google Docs: `application/vnd.google-apps.document`, DOCX: `application/vnd.openxmlformats-officedocument.wordprocessingml.document`, PDF: `application/pdf`) are recorded; all other types are silently skipped with no error.

**Given** the Drive API returns a rate-limit error (HTTP 429),
**When** sync is in progress,
**Then** the call is retried with exponential backoff via `google.api_core.retry.Retry` (deadline 300s); sync does not abort on transient errors.

**Given** sync has already run and no files have changed,
**When** sync runs again,
**Then** existing SQLite file records are upserted (keyed on `source_file_id`) — no duplicates are created; a renamed file updates `filename` without losing its record.

**And** all Drive API calls go through `rag_nord/ingestion/drive.py`; `scripts/drive_sync.py` is a thin CLI wrapper with no business logic.

**And** the README `Configuration Reference` section is updated to document: changing `DRIVE_FOLDER_ID` requires re-running the full pipeline (`drive_sync.py → convert_and_chunk.py → embed_index.py`).

### Story 2.2: Format Priority & Content Deduplication

As a **developer**,
I want `rag_nord/ingestion/dedup.py` to apply format priority (Google Doc > DOCX > PDF) and sha256-based deduplication within the same format tier,
So that only the canonical version of each logical document is processed and stale duplicates are suppressed.

**Acceptance Criteria:**

**Given** the same logical document exists as both a Google Doc and a PDF,
**When** dedup logic runs,
**Then** the Google Doc is selected as canonical; the PDF record is flagged as suppressed and not passed to extraction.

**Given** two PDFs with the same filename but different `modified_time` values,
**When** dedup logic runs,
**Then** the file with the newer `modified_time` is selected; if `modified_time` is identical, the sha256 hash is used as tiebreaker.

**Given** a file is re-synced with identical content but a newer `modified_time`,
**When** sha256 comparison runs,
**Then** the existing chunk records are preserved (content unchanged); no re-extraction is triggered.

**And** the deduplication logic exists exclusively in `dedup.py` — no other module replicates this logic.

### Story 2.3: Text Extraction — PDF, DOCX, Google Docs & German OCR

As a **developer**,
I want `rag_nord/ingestion/extractor.py` to extract text from PDFs (text-layer first, Tesseract OCR fallback), DOCX files, and Google Docs exports — with German-language OCR and a structured per-file ingest log,
So that all supported documents have their text extracted and every outcome (success, OCR-flagged, skipped) is observable.

**Acceptance Criteria:**

**Given** a PDF with a readable text layer,
**When** extraction runs,
**Then** text is extracted via PyMuPDF without invoking Tesseract; page boundaries are preserved.

**Given** a PDF with scanned pages (no text layer),
**When** extraction runs,
**Then** Tesseract is invoked with `TESSERACT_LANG` (default `deu`); mixed German/English pages use `deu+eng`.

**Given** a DOCX file,
**When** extraction runs,
**Then** text is extracted via `python-docx` with paragraph structure preserved.

**Given** a Google Doc file record in SQLite,
**When** extraction runs,
**Then** plain text is exported via the Drive API export endpoint.

**Given** any file that fails extraction (e.g., corrupt PDF, OCR confidence below threshold),
**When** extraction is attempted,
**Then** a structured log entry is emitted via structlog: `{"status": "ocr_flagged" | "skipped", "filename": "...", "reason": "..."}` — the failure does not abort the full ingest run.

**Given** a successfully extracted file,
**When** extraction completes,
**Then** a structured log entry is emitted: `{"status": "success", "filename": "...", "chunk_count": N}`.

**And** the README `Configuration Reference` section is updated to document: changing `TESSERACT_LANG` requires re-running `convert_and_chunk.py → embed_index.py`.

### Story 2.4: Semantic Chunking & SQLite Chunk Store

As a **developer**,
I want `rag_nord/ingestion/chunker.py` to split extracted text into 400-token chunks with 50-token overlap and `rag_nord/metadata/store.py` to persist all chunk metadata via idempotent upserts,
So that the SQLite store is the authoritative source of truth for all citation data and re-runs never produce duplicate chunks.

**Acceptance Criteria:**

**Given** extracted text from any supported format,
**When** chunking runs,
**Then** chunks are at most 400 tokens with 50-token overlap; raw text only is stored — no `"passage: "` prefix is added by `chunker.py`.

**Given** chunk metadata is written to SQLite,
**When** inspecting the `chunks` table,
**Then** each row contains: `chunk_id` (PK), `source_file_id`, `filename`, `web_view_link`, `page_number`, `chunk_index`, `token_count`, `content_hash` (SHA-256), `ingest_timestamp`.

**Given** the same file is ingested twice without content changes,
**When** chunks are upserted,
**Then** no duplicate rows are created; existing rows are updated in place (upsert key: `(source_file_id, chunk_index)`).

**Given** `convert_and_chunk.py` is run end-to-end,
**When** it completes,
**Then** it calls `extractor.py` → `chunker.py` → `dedup.py` → `store.py` in the correct sequence; no business logic lives in the script itself.

**And** `metadata/store.py` is the only module that reads or writes `data/metadata.db` — no other module accesses SQLite directly.

### Story 2.5: Ingest Observability & Concurrency Protection

As a **developer**,
I want the ingest scripts to enforce a concurrency lock preventing simultaneous runs and to expose the per-file ingest log and SQLite metadata for inspection and correction,
So that I can safely troubleshoot ingestion failures and maintain corpus integrity without risking index corruption.

**Acceptance Criteria:**

**Given** an ingest run is already in progress (`data/.ingest.lock` exists),
**When** I run any ingest script (`drive_sync.py`, `convert_and_chunk.py`, or `embed_index.py`),
**Then** the script prints an actionable error ("Ingest already in progress — remove `data/.ingest.lock` if the previous run has finished") and exits with code 1.

**Given** an ingest run completes normally or is interrupted by an exception,
**When** the script exits,
**Then** the lock file is always released (using `fcntl.flock` in a `try/finally` block) — no orphaned lock after a crash.

**Given** a failed or interrupted ingest run,
**When** I inspect the SQLite metadata store,
**Then** previously ingested chunks are intact — partial results from the failed run are isolated or rolled back.

**Given** I want to inspect dedup decisions,
**When** I query `data/metadata.db` directly (e.g., via `sqlite3` CLI or a Python one-liner),
**Then** the `chunks` table is queryable by `source_file_id`, `filename`, or `content_hash`; I can `UPDATE` or `DELETE` individual rows to correct dedup errors.

**And** ingest log output (structlog JSON) can be filtered by `status` field (e.g., `grep '"status": "ocr_flagged"'`) to identify all flagged files from a single run.

**And** a full ingest run against a corpus of 3,000 files completes within a single overnight run (≤ 8 hours) without requiring manual intervention — if any individual file fails, the run continues and logs the failure rather than aborting (NFR-P3).

## Epic 3: Embedding & Vector Index

A developer can embed all chunked documents using the configured multilingual model and store vectors in a Chroma index — with the embedding model switchable via config and the index fully reconstructible from SQLite.

### Story 3.1: Multilingual Encoder Module

As a **developer**,
I want `rag_nord/embeddings/encoder.py` to load the configured sentence-transformers model and produce embeddings with correct e5 prefixes for both corpus passages and search queries,
So that all downstream components have a single, reliable embedding interface with no risk of silent prefix errors.

**Acceptance Criteria:**

**Given** `settings.EMBEDDING_MODEL` is set (default `intfloat/multilingual-e5-large`),
**When** `encoder.py` is imported,
**Then** the model is loaded from local cache if available; on first run it is downloaded and cached automatically — no further downloads on subsequent runs (NFR-I3).

**Given** a text chunk is encoded with `encoder.encode(text, mode="passage")`,
**When** the embedding is produced,
**Then** the input sent to the model is `"passage: " + text`; the raw text stored in SQLite remains unprefixed.

**Given** a search query string is encoded with `encoder.encode(query, mode="query")`,
**When** the embedding is produced,
**Then** the input sent to the model is `"query: " + query`; this transient vector is used to search Chroma at query time and is never stored.

**Given** any module outside `encoder.py`,
**When** it needs an embedding,
**Then** it calls `encoder.encode()` — the strings `"passage: "` or `"query: "` never appear outside `encoder.py`.

**And** changing `settings.EMBEDDING_MODEL` to a different model name requires no code changes — only a config update and index rebuild (documented in the Configuration Reference).

### Story 3.2: Chroma Vector Index & Embedding Script

As a **developer**,
I want `rag_nord/index/chroma.py` to manage a cosine-similarity Chroma collection and `scripts/embed_index.py` to embed all chunks from SQLite and upsert them into Chroma,
So that the vector index is populated and ready for semantic search, and can be fully rebuilt from SQLite without re-syncing Drive.

**Acceptance Criteria:**

**Given** `embed_index.py` is run against a populated SQLite store,
**When** it completes,
**Then** every chunk in SQLite has a corresponding vector in the Chroma collection, identified by `chunk_id`.

**Given** the Chroma collection is created,
**When** inspecting its metadata,
**Then** it uses `metadata={"hnsw:space": "cosine"}` — never the default L2 distance; collection name is `settings.CHROMA_COLLECTION_NAME` (never hardcoded).

**Given** `embed_index.py` is run twice on the same unchanged corpus,
**When** it completes the second time,
**Then** vectors are upserted (not duplicated); the collection contains the same number of vectors as after the first run.

**Given** the Chroma index is deleted,
**When** `embed_index.py` is re-run against the existing SQLite store,
**Then** the full index is reconstructed from SQLite metadata without re-syncing from Drive (NFR-R2).

**And** `index/chroma.py` is the only module that reads or writes `data/chroma/` — no other module touches Chroma directly.

**And** the README `Configuration Reference` section is updated with the pipeline runbook entries for all index-affecting variables:

| Config variable | Change requires |
|---|---|
| `DRIVE_FOLDER_ID` | Full pipeline: `drive_sync.py → convert_and_chunk.py → embed_index.py` |
| `TESSERACT_LANG` | `convert_and_chunk.py → embed_index.py` |
| `EMBEDDING_MODEL` | `embed_index.py` only (old vectors incompatible with new model's space) |
| `CHROMA_COLLECTION_NAME` | `embed_index.py` only (new empty collection created) |
| `CHROMA_DISTANCE_FN` | `embed_index.py` only |

## Epic 4: Query API & RAG Engine

A librarian can submit a German natural-language query and receive a grounded, citation-backed streaming answer via the FastAPI endpoint — with fallback full-text search for invented vocabulary, graceful null responses, LLM error handling, startup validation, and a passing ground-truth test suite (recall@5 ≥ 0.80).

### Story 4.1: Retriever — Semantic Search & Fallback

As a **developer**,
I want `rag_nord/query/retriever.py` to encode a query at request time and retrieve the top-K most relevant chunks from Chroma, with automatic fallback to full-text substring search for invented vocabulary terms,
So that queries always return results (or explicit null) even when semantic retrieval fails for proper nouns with no prior embedding anchor.

**Acceptance Criteria:**

**Given** a German query string,
**When** `retriever.retrieve(query)` is called,
**Then** `encoder.encode(query, mode="query")` produces the query vector and Chroma returns the top-`settings.RETRIEVAL_TOP_K` chunks ranked by cosine similarity.

**Given** a query containing an invented proper noun that returns zero semantic results,
**When** retrieval runs,
**Then** fallback substring search is executed against `metadata/store.py` (full-text scan of chunk content); results are returned with a flag indicating fallback was used.

**Given** neither semantic nor fallback retrieval finds any matching content,
**When** retrieval returns,
**Then** an empty result set is returned with a clear no-match signal — never a hallucinated result.

**Given** a query exceeding the configured input length limit,
**When** it reaches the retriever,
**Then** it is rejected with a clear error before any embedding is computed (FR22).

### Story 4.2: Generator — Ollama Streaming & Citation Assembly

As a **developer**,
I want `rag_nord/query/generator.py` to assemble a Jinja2 prompt from retrieved chunks, stream the Ollama response token-by-token, and emit typed SSE events for tokens, citations, and errors,
So that the librarian sees a progressively built German prose answer with citations sourced exclusively from chunk metadata — never from LLM output.

**Acceptance Criteria:**

**Given** retrieved chunks and a query,
**When** `generator.generate()` is called,
**Then** the prompt is assembled from `settings.PROMPT_TEMPLATE_PATH` (Jinja2) with `{{ context }}` and `{{ query }}` filled; no prompt string literals exist in `generator.py`.

**Given** the Ollama stream is active,
**When** each token arrives,
**Then** a `{"type": "token", "content": "..."}` SSE event is yielded immediately — streaming begins within the 4s NFR-P1 window.

**Given** retrieved chunks contain source metadata,
**When** generation completes,
**Then** citations are assembled from chunk metadata only (`filename`, `page_start`, `page_end`, `snippet`, `web_view_link`) and emitted as `{"type": "citation", ...}` SSE events — never from anything the LLM produced (FR21).

**Given** neither semantic nor fallback retrieval found content,
**When** generation runs,
**Then** the response clearly states in German that no answer was found in the corpus — no confident-sounding null result (FR20).

**Given** the Ollama request exceeds `settings.OLLAMA_REQUEST_TIMEOUT` (default 60s),
**When** the timeout fires,
**Then** a `{"type": "error", "message": "LLM timeout after 60s"}` SSE event is emitted; the request does not hang indefinitely (NFR-I2, FR31).

### Story 4.3: FastAPI Query Endpoint & Startup Validation

As a **developer**,
I want `rag_nord/api/app.py` to expose a streaming `POST /api/query` SSE endpoint that wires retriever and generator together, validates startup state, and handles client disconnects,
So that the system serves queries reliably, never hangs on disconnect, and refuses to start with a missing model or corrupted index.

**Acceptance Criteria:**

**Given** the FastAPI server starts,
**When** `app.py` initialises,
**Then** Pydantic startup validators verify: Ollama model is reachable, embedding model is loaded, Tesseract `deu` language pack is present, and Chroma collection is consistent — any failure exits with code 1 and an actionable message (FR32, NFR-R3).

**Given** a valid German query is posted to `POST /api/query`,
**When** the SSE stream begins,
**Then** token events start within the 4s NFR-P1 window; the stream ends with `{"type": "done"}` on success or `{"type": "error", "message": "..."}` on failure.

**Given** the client disconnects mid-stream (e.g., Streamlit stop button),
**When** `await request.is_disconnected()` returns true on the next token iteration,
**Then** the Ollama stream is cancelled immediately and no further processing occurs.

**Given** a response is actively streaming,
**When** a second query request arrives,
**Then** it is rejected with a clear error — only one concurrent query is served (FR23, NFR-P4).

**Given** `GET /api/health` is called,
**When** all dependencies are healthy,
**Then** `{"status": "ok", "ollama": true, "chroma": true, "embedding_model": "..."}` is returned.

**And** the README `Configuration Reference` section is completed with the full pipeline runbook, adding the server-restart-only entries to the table started in Story 3.2:

| Config variable | Change requires |
|---|---|
| `DRIVE_FOLDER_ID` | Full pipeline: `drive_sync.py → convert_and_chunk.py → embed_index.py` |
| `TESSERACT_LANG` | `convert_and_chunk.py → embed_index.py` |
| `EMBEDDING_MODEL` | `embed_index.py` only (old vectors incompatible with new model's space) |
| `CHROMA_COLLECTION_NAME` | `embed_index.py` only (new empty collection created) |
| `CHROMA_DISTANCE_FN` | `embed_index.py` only |
| `OLLAMA_MODEL`, `RETRIEVAL_TOP_K`, `PROMPT_TEMPLATE_PATH`, `OLLAMA_REQUEST_TIMEOUT` | Restart server only — no re-index needed |

**And** when the README is read end-to-end, all steps are fully documented in sequence: clone → venv → `pip install -r requirements.txt` → copy `.env.example` → fill credentials → `make ingest` → `make serve` → first query; and the complete Configuration Reference table (all variables, all change requirements) is present and accurate.

### Story 4.4: Ground-Truth Evaluation Harness

As a **developer**,
I want `scripts/eval_retrieval.py` and `tests/ground_truth/ground_truth.jsonl` to provide a runnable evaluation harness that measures retrieval recall against known query/answer pairs,
So that I have an objective launch gate (recall@5 ≥ 0.80) that proves the system works on real lore questions before it is handed to librarians.

**Acceptance Criteria:**

**Given** `tests/ground_truth/ground_truth.jsonl` is committed to the repository,
**When** `scripts/eval_retrieval.py` is run,
**Then** it checks whether each expected source file appears in the top-5 retrieved chunks for its question and reports recall@5 per query and overall.

**Given** the overall recall@5 score is ≥ 0.80,
**When** eval completes,
**Then** the harness exits with code 0 — launch gate passes.

**Given** the overall recall@5 score is < 0.80,
**When** eval completes,
**Then** the harness exits with code 1 and lists the failing queries — MVP is not declared complete until this passes.

**Given** `make eval` is run,
**When** it completes,
**Then** it calls `scripts/eval_retrieval.py` and surfaces the pass/fail result clearly.

**Given** a developer opens `tests/ground_truth/` for the first time,
**When** they inspect the directory,
**Then** a companion `ground_truth.example.jsonl` file exists with 2–3 clearly labelled placeholder entries illustrating the exact format: `{"question": "Was ist die Definition von Magie ohne Einschränkung?", "expected_source_files": ["Inquisitionscodex_Band_III.pdf"]}`.

**And** the README documents the authoring process: who writes queries (librarians with domain knowledge), what makes a good adversarial entry (invented vocabulary, proper nouns, multi-hop questions), and how to run `make eval` to score retrieval quality.

## Epic 5: Librarian Chat Interface

A librarian can use the Streamlit web UI to submit queries, read streaming answers with clickable citation cards (filename + page + snippet + Drive link), stop in-progress responses, copy answers, and see graceful null or error states.

### Story 5.1: Chat Query Input & Streaming Answer Display

As a **librarian**,
I want a Streamlit chat interface where I can type a German query and watch the answer stream word by word,
So that I have real-time feedback the system is working and can read the answer as it builds.

**Acceptance Criteria:**

**Given** I open the Streamlit UI in a desktop browser (Chrome, Firefox, or Safari),
**When** the page loads,
**Then** a chat input field is visible and focused, ready for a German query.

**Given** I submit a query,
**When** the SSE stream begins,
**Then** tokens appear in the chat window progressively using `st.write_stream` — the first words are visible within the 4s NFR-P1 window.

**Given** a response is actively streaming,
**When** I look at the query input,
**Then** it is disabled — I cannot submit a second query until the current one finishes or is stopped.

**Given** the corpus contains no answer for my query,
**When** the response completes,
**Then** a clear German statement appears (e.g. *"Ich habe keine passenden Informationen im Korpus gefunden."*) — never a confident-sounding empty result (FR20).

### Story 5.2: Citation Cards & Drive Links

As a **librarian**,
I want citation cards to appear below the completed answer — one per source chunk — showing filename, page range, snippet, and a clickable Drive link,
So that I can verify every claim against its original document in one click without searching manually.

**Acceptance Criteria:**

**Given** the answer has finished streaming,
**When** citation events are received,
**Then** one citation card is rendered per source chunk showing: `filename`, `page_start–page_end`, text `snippet`, and a clickable `web_view_link` that opens the Drive document in a new tab (FR24, FR25).

**Given** multiple citations are returned,
**When** they are displayed,
**Then** they appear in relevance order (as returned by the retriever); if more than 5 citations are returned, the first 5 are shown with a collapsed "show more" control (FR28).

**Given** a citation's Drive link is inaccessible or permission-denied,
**When** the librarian clicks it,
**Then** the link opens in a new tab and Drive handles the error — the Rag Nord UI does not crash or show an unhandled exception; the citation card itself remains visible (FR29).

**Given** the retrieval found no results,
**When** the response completes,
**Then** no citation cards are rendered — only the graceful null message from Story 5.1.

**And** the README notes: *"Citation links open the source document in Google Drive — ensure you are signed into a Google account with access to the corpus folder."*

### Story 5.3: Stop Response, Copy & Error States

As a **librarian**,
I want to stop an in-progress response, copy a completed answer to clipboard, and see clear error messages when the system is unavailable,
So that I have full control over the interaction and am never left waiting on a broken or hung response.

**Acceptance Criteria:**

**Given** a response is actively streaming,
**When** I click the stop button,
**Then** streaming halts immediately; the partial answer remains visible; the query input re-enables so I can ask a new question (FR26).

**Given** a completed answer is displayed,
**When** I click the copy button,
**Then** the full answer text is copied to clipboard (FR27).

**Given** the FastAPI server is unreachable when I submit a query,
**When** the request fails,
**Then** a clear error message is shown in the chat window (e.g. *"Server nicht erreichbar — bitte prüfen ob `make serve` läuft."*) — the UI does not hang or show a raw Python traceback (FR31).

**Given** the server returns a `{"type": "error", "message": "..."}` SSE event,
**When** the UI receives it,
**Then** the error message is displayed in the chat window in a visually distinct style (e.g. red/warning colour) — the query input re-enables after.

### Story 5.4: Streaming Progress Indicators

As a **librarian**,
I want to see what the system is doing while I wait for an answer,
So that I know my query is being processed and am not staring at a blank screen for 30–60 seconds.

**Acceptance Criteria:**

**Given** I submit a query,
**When** the system begins retrieval,
**Then** a status message "🔍 Durchsuche Wissenskorpus..." appears immediately in the assistant chat bubble.

**Given** retrieval completes,
**When** the system begins generating the answer,
**Then** the status message updates to "📚 N relevante Abschnitte gefunden — generiere Antwort..." (with N = actual chunk count).

**Given** the first token arrives from Ollama,
**When** streaming begins,
**Then** the status message is replaced by the streaming answer text — no status message persists after tokens appear.

**Given** an error occurs (connection, timeout, server),
**Then** the status message is cleared and the German error message is shown in the chat (as per Story 5.3 behaviour).

## Epic 6: Multi-Turn Conversation & Session Management

A librarian can have multi-turn conversations where follow-up questions using pronouns or implicit references (e.g. "Und sein Bruder?") are correctly resolved via query rewriting before retrieval, previous conversations are persisted in SQLite and resumable from a sidebar, and a context slider controls how many prior turns influence each new answer.

### Story 6-1: SQLite Conversation Store

As a **developer**,
I want a `conversations` and `conversation_messages` schema in `data/metadata.db` with full CRUD in `rag_nord/metadata/store.py`,
So that all conversations and their messages are durably persisted and all other Epic 6 stories have a stable data layer to build on.

**Acceptance Criteria:**

**Given** `store.init_db()` is called on a fresh database,
**When** the schema is applied,
**Then** two new tables exist: `conversations` (id TEXT PK, title TEXT, created_at TEXT, updated_at TEXT) and `conversation_messages` (id TEXT PK, conversation_id TEXT FK→conversations.id ON DELETE CASCADE, role TEXT CHECK(role IN ('user','assistant')), content TEXT, citations TEXT, created_at TEXT).

**Given** `store.create_conversation()` is called,
**When** it returns,
**Then** a new row exists in `conversations` with a UUID id, a NULL or empty title, and the current UTC timestamp in both `created_at` and `updated_at`.

**Given** `store.append_message(conversation_id, role, content, citations=None)` is called,
**When** the message is stored,
**Then** a new row exists in `conversation_messages`; citations are stored as a JSON string (or NULL); `conversations.updated_at` is updated to the current UTC timestamp.

**Given** `store.update_conversation_title(conversation_id, title)` is called,
**When** it returns,
**Then** the `conversations.title` column holds the new value and `updated_at` is refreshed.

**Given** `store.list_conversations()` is called,
**When** it returns,
**Then** a list of `(id, title, created_at, updated_at)` rows is returned ordered by `updated_at DESC`.

**Given** `store.get_conversation_messages(conversation_id)` is called,
**When** it returns,
**Then** all messages for that conversation are returned as a list of dicts ordered by `created_at ASC`; `citations` field is deserialized from JSON (empty list if NULL).

**Given** `store.delete_conversation(conversation_id)` is called,
**When** it returns,
**Then** the conversation row and all its messages are removed (CASCADE); no error if id not found.

**Given** `data/chat_history.json` exists when the app starts for the first time after this story ships,
**When** `store.migrate_chat_history_json()` is called,
**Then** the JSON messages are imported as a single conversation titled "Importierte Unterhaltung" and `chat_history.json` is renamed to `chat_history.json.migrated`; the function is a no-op if the file does not exist.

**And** all new store functions have unit tests in `tests/test_store.py` covering the happy path and the delete/cascade behavior.

### Story 6-2: API History Support & Chat Mode

As a **developer**,
I want `POST /api/query` to accept an optional `history` array and `rag_nord/query/generator.py` to use Ollama's `/api/chat` endpoint,
So that the LLM can produce coherent follow-up answers that reference prior turns without hallucinating context it was never given.

**Acceptance Criteria:**

**Given** a `POST /api/query` request body `{"query": "...", "history": [{"role": "user", "content": "..."}, {"role": "assistant", "content": "..."}]}`,
**When** the endpoint receives the request,
**Then** `history` is passed through to `generator.generate()` alongside `query_text` and `result`; the field is optional and defaults to `[]`.

**Given** `generator.generate(query_text, result, history=[])` is called with a non-empty history,
**When** the Ollama request is assembled,
**Then** the request goes to `/api/chat` (not `/api/generate`) with a `messages` array structured as: system message (prompt template rendered with context), followed by interleaved `history` turns, followed by the current user query.

**Given** `generator.generate()` is called with `history=[]`,
**When** the Ollama request is assembled,
**Then** behaviour is identical to the current story 4.2 implementation — no regression.

**Given** a new `config/prompts/chat_system.jinja2` system prompt template,
**When** loaded via a new `settings.CHAT_SYSTEM_PROMPT_PATH` (default: `config/prompts/chat_system.jinja2`),
**Then** it renders with `{{ context }}` filled from retrieved chunks; the template instructs the LLM to answer in German and cite only from the provided context.

**Given** the Ollama `/api/chat` stream returns tokens,
**When** they are processed,
**Then** the existing SSE event schema is preserved unchanged — `{type: token}`, `{type: citation}`, `{type: done}`, `{type: error}`; UI receives the same events as before (no UI changes required in this story).

**And** `tests/test_generator.py` is updated to cover the history-present and history-absent paths with a mocked Ollama client.

### Story 6-3: Query Rewriter

As a **developer**,
I want `rag_nord/query/rewriter.py` to reformulate implicit/referential follow-up queries into standalone search queries before retrieval,
So that "Und sein Bruder?" retrieves the correct chunks (e.g. "Gawans Bruder") instead of returning empty results.

**Acceptance Criteria:**

**Given** `rewriter.rewrite(query, history)` is called with a non-empty history,
**When** it returns,
**Then** a single non-streaming Ollama `/api/generate` call is made with a short German instruction prompt asking the model to rewrite the query as a standalone search term; the returned string is used as the retrieval query (not the original).

**Given** `rewriter.rewrite(query, history=[])` is called with empty history,
**When** it returns,
**Then** the original `query` is returned unchanged — no Ollama call is made.

**Given** `settings.QUERY_REWRITE_ENABLED = False`,
**When** `rewriter.rewrite()` is called,
**Then** the original query is always returned unchanged regardless of history.

**Given** the Ollama rewrite call fails (timeout, error),
**When** the exception is caught,
**Then** the original query is returned as a fallback and a `log.warning("rewriter.fallback")` is emitted — retrieval is never blocked by a rewrite failure.

**Given** `rag_nord/api/app.py` handles a query,
**When** `history` is present in the request,
**Then** `rewriter.rewrite(query_text, history)` is called before `retriever.retrieve()`; the rewritten query is passed to `retrieve()` but the original `query_text` is passed to `generator.generate()` so the LLM sees what the librarian actually typed.

**And** `tests/test_rewriter.py` covers: empty history returns original, non-empty history calls Ollama and returns rewritten string, Ollama failure returns original with warning.

**And** `settings.py` gains `QUERY_REWRITE_ENABLED: bool = True` with `.env.example` entry.

### Story 6-4: UI Conversation Management

As a **librarian**,
I want a sidebar showing my past conversations with options to start a new one, resume an old one, or delete one,
So that I can organise my research sessions and return to a previous topic without losing my work.

**Acceptance Criteria:**

**Given** the Streamlit app loads for the first time (no conversations in SQLite),
**When** the page renders,
**Then** a new conversation is automatically created in SQLite and becomes the active session; the sidebar shows it with a placeholder title "Neue Unterhaltung".

**Given** the sidebar is visible,
**When** I look at it,
**Then** a "➕ Neue Unterhaltung" button is visible at the top, followed by a list of past conversations showing title and creation date, newest first.

**Given** I click "➕ Neue Unterhaltung",
**When** the page reruns,
**Then** a new conversation is created and activated; the chat area is empty; the old conversation remains in the sidebar list with its messages intact.

**Given** I click a past conversation in the sidebar list,
**When** the page reruns,
**Then** that conversation becomes active; its full message history is displayed in the chat area in chronological order, including citation cards.

**Given** a conversation has at least one user message,
**When** the first message is saved,
**Then** `store.update_conversation_title()` is called with the first 60 characters of the first user message (stripped of whitespace); the sidebar title updates on the next rerun.

**Given** I click the delete icon (🗑️) next to a conversation,
**When** the icon is clicked,
**Then** a confirmation widget appears inline in the sidebar (e.g. an expander or a `st.warning` with a "Ja, löschen" button); deletion only executes after confirmation.

**Given** I confirm deletion of the active conversation,
**When** the deletion completes,
**Then** a new empty conversation is created and activated automatically; the deleted conversation no longer appears in the sidebar.

**Given** I confirm deletion of a non-active conversation,
**When** the deletion completes,
**Then** the active conversation and chat area are unchanged; the deleted entry disappears from the sidebar list.

### Story 6-5: Context Slider & History Wiring

As a **librarian**,
I want a sidebar slider that controls how many previous messages are included when I send a new query,
So that I can tune how much context the system uses — from fully stateless (0) to deep multi-turn (up to 10).

**Acceptance Criteria:**

**Given** the sidebar is visible,
**When** I look below the conversation list,
**Then** a slider labelled "Kontext: N vorherige Nachrichten" is shown with range 0–10 and a default of `settings.UI_CONTEXT_WINDOW_DEFAULT` (default: 3); the current value N is displayed in the label.

**Given** I set the slider to N > 0 and submit a query,
**When** the API request is assembled,
**Then** the last N messages from the active conversation (alternating user/assistant turns, most recent last) are included as `history` in the `POST /api/query` body.

**Given** I set the slider to 0 and submit a query,
**When** the API request is assembled,
**Then** `history` is an empty list `[]`; the query is fully stateless — no rewriting, no LLM history.

**Given** the active conversation has fewer messages than N,
**When** the API request is assembled,
**Then** all available messages are included (no error, no padding).

**Given** a response completes successfully,
**When** the assistant message is saved to SQLite,
**Then** `store.append_message()` is called for both the user turn and the assistant turn with their respective content and citations.

**Given** the app is reloaded or the conversation is resumed,
**When** the slider value is read,
**Then** it resets to `settings.UI_CONTEXT_WINDOW_DEFAULT` — slider position is not persisted across page loads.

**And** `settings.py` gains `UI_CONTEXT_WINDOW_DEFAULT: int = 3` with `.env.example` entry (default commented out).
