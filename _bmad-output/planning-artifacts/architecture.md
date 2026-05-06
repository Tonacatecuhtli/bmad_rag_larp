---
stepsCompleted: [1, 2, 3, 4, 5, 6, 7, 8]
inputDocuments:
  - _bmad-output/planning-artifacts/prd.md
  - _bmad-output/planning-artifacts/rag_nord_product_brief.md
workflowType: 'architecture'
project_name: 'bmad_rag_larp'
user_name: 'Max'
date: '2026-05-05'
lastStep: 8
status: 'complete'
completedAt: '2026-05-06'
---

# Architecture Decision Document

_This document builds collaboratively through step-by-step discovery. Sections are appended as we work through each architectural decision together._

## Project Context Analysis

### Requirements Overview

**Functional Requirements (39 FRs across 8 capability areas):**

| Area | FRs | Architectural weight |
|---|---|---|
| Document Ingestion | FR1–FR4 | Drive API integration, format dedup logic, recursive traversal |
| Text Extraction & Processing | FR5–FR11 | Multi-format pipeline, German OCR, chunking, sha256 content hashing |
| Indexing & Embeddings | FR12–FR14 | Configurable model, Chroma disk-backed index, multilingual embeddings |
| Query & Retrieval | FR15–FR23 | Semantic search + fallback full-text, streaming LLM, citation assembly |
| Citation & Answer Presentation | FR24–FR29 | Rich citation UI, Drive links, stop/copy, overflow behavior |
| Reliability & Error Handling | FR31–FR32 | Startup validation, LLM error states |
| Corpus Management & Observability | FR33–FR36 | Ingest log, metadata inspection, concurrency lock |
| Configuration & Setup | FR37–FR39 | Clone-to-query < 30 min, env-var config, ground-truth test suite |

**Non-Functional Requirements (11 NFRs):**
- **Performance:** ≤4s first token on M1; overnight full ingest; single concurrent user
- **Reliability:** Idempotent ingest; SQLite as source of truth; vector index reconstructible from SQLite; partial-failure isolation
- **Integration:** Drive API exponential backoff; Ollama configurable timeout (default 60s); offline embedding cache
- **Security:** Credentials in `.env` / gitignored; fully local; no auth boundary

**Scale & Complexity:**

- Primary domain: Python pipeline + SPA web frontend
- Complexity level: **High**
- Estimated architectural components: **8** (Drive sync, doc processing, embedding/indexing, SQLite metadata store, Chroma vector index, FastAPI query server, Web UI, test harness)

### Technical Constraints & Dependencies

| Constraint | Implication |
|---|---|
| Mac M1 / Apple Silicon, **32GB unified memory** | Comfortable headroom for larger Ollama models (e.g. Llama 3 70B quantized) alongside Chroma + sentence-transformers simultaneously |
| Ollama (local LLM) | Streaming HTTP inference; model pulled locally; network-free post-setup |
| Chroma (vector DB) | Disk-backed embedded mode; single-process; no server needed for MVP |
| sentence-transformers | Downloaded once, cached offline for all subsequent runs |
| Google Drive API | OAuth2; rate limits at 3K+ files → exponential backoff required; Docs export endpoint |
| ~3,000 files → 20K–60K vectors | Chroma embedded handles this comfortably |
| Solo developer + AI pair programming | Architecture must be explicit and consistent enough for LLM-generated code to stay coherent |
| German corpus + invented vocabulary | Fallback full-text search is first-class, not optional |

### Cross-Cutting Concerns Identified

1. **Citation provenance chain** — `webViewLink + filename + page_number` must flow intact: Drive metadata → SQLite → chunk metadata → retrieved results → LLM prompt → displayed citation. Any break produces wrong attributions (critical failure per success criteria)
2. **German language end-to-end** — affects OCR config (Tesseract `-l deu`), embedding model selection (multilingual), LLM system prompt, and response language
3. **Deduplication logic** — format priority (Doc > DOCX > PDF) applied first, then modifiedTime + sha256 within the same tier; must be a single authoritative code path used by all pipeline stages
4. **Ingest idempotency & atomicity** — re-runs must produce identical state; partial failure must not corrupt the existing index; SQLite is the rollback anchor
5. **Fallback retrieval** — invented vocabulary terms trigger full-text substring search when semantic retrieval yields no results; query-time concern at the FastAPI layer
6. **Startup state validation** — LLM model, embedding model, vector store consistency, and Drive credentials validated before serving first query (FR32, NFR-R3)
7. **Concurrency control** — single ingest process at a time (FR35); UI blocks new queries during active streaming (FR23)

## Starter Template Evaluation

### Primary Technology Domain

Python application — pipeline scripts + FastAPI backend + Streamlit SPA. No JS/TS starter applies.

### Starter Options Considered

- **cookiecutter-data-science v2.3.0 (`ccds`):** Rejected — notebook/data-exploration structure (`notebooks/`, `data/raw/`, `models/`, `reports/`) does not fit a production pipeline + web server.
- **Custom structure (selected):** Define layout directly as the first implementation story using modern Python packaging standards.

### Selected Starter: Custom Python project structure

**Rationale:** No existing template matches the pipeline-scripts + FastAPI + Streamlit + vector DB + SQLite combination. A custom structure mirrors natural pipeline stages as discrete importable modules and directly supports the clone-to-first-query <30 min goal (FR37).

**Initialization Command:**

```bash
mkdir rag_nord && cd rag_nord
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # fill in Drive credentials + model names
```

**Project Structure:**

```
rag_nord/
├── .env.example                  # credential template (no secrets committed)
├── .gitignore
├── requirements.txt              # pip install -r for quick setup
├── README.md
├── Makefile                      # make ingest / make serve / make test
│
├── config/
│   ├── settings.py               # Pydantic BaseSettings (all env/config)
│   └── prompts/
│       └── default.jinja2        # versioned LLM prompt template
│
├── scripts/                      # runnable pipeline entry points
│   ├── drive_sync.py
│   ├── convert_and_chunk.py
│   ├── embed_index.py
│   └── eval_retrieval.py         # ground-truth evaluation harness
│
├── rag_nord/                     # importable package
│   ├── ingestion/
│   │   ├── drive.py              # Drive API client
│   │   ├── extractor.py          # PDF/DOCX/Docs extraction + OCR
│   │   ├── chunker.py            # semantic chunking (raw text only, no prefix)
│   │   └── dedup.py              # format priority + sha256 dedup
│   ├── metadata/
│   │   └── store.py              # SQLite metadata store (source of truth)
│   ├── index/
│   │   └── chroma.py             # Chroma vector index wrapper
│   ├── embeddings/
│   │   └── encoder.py            # e5-large: sole prefix injector
│   ├── query/
│   │   ├── retriever.py          # semantic search + substring fallback
│   │   └── generator.py          # Ollama streaming wrapper
│   └── api/
│       └── app.py                # FastAPI SSE endpoint
│
├── ui/
│   └── app.py                    # Streamlit SPA
│
├── data/                         # gitignored runtime data
│   ├── corpus/                   # downloaded Drive files
│   ├── chroma/                   # Chroma disk-backed index
│   └── metadata.db               # SQLite store
│
└── tests/
    ├── ground_truth/
    │   └── ground_truth.jsonl    # (question, expected_source_files) pairs
    └── test_retrieval.py
```

**Note:** Project initialization using this structure should be the first implementation story.


## Core Architectural Decisions

### Already Decided (from PRD / product brief)

| Decision | Choice |
|---|---|
| Language | Python 3.11+ |
| LLM runtime | Ollama (local HTTP streaming) |
| Vector DB | Chroma (embedded, disk-backed) |
| Embeddings library | sentence-transformers |
| Query API | FastAPI |
| Metadata store | SQLite |
| OCR engine | Tesseract `-l deu` / `deu+eng` |
| PDF extraction | PyMuPDF + pdfminer fallback |
| DOCX extraction | python-docx |
| Drive client | google-api-python-client |
| Deployment | Local Mac M1 32GB unified memory |
| Authentication | None — private local network (NFR-S3) |

### Decision 1: UI Framework

**Decision:** Streamlit
**Rationale:** `st.chat_message` + `st.write_stream` + markdown/HTML rendering gives control needed for FR24 (filename + page + snippet per chunk), FR26 (stop button), FR27 (copy to clipboard). Gradio citation rendering is markdown-only — insufficient for interactive Drive link display.

### Decision 2: Default LLM Model

**Decision:** `gemma4:26b` (configurable via `OLLAMA_MODEL` env var)
**Rationale:** Mixture-of-Experts architecture (~3.8B active params/token) — fast local inference. 256K context window handles large retrieved chunk batches without overflow. 86.3% MMMLU score — strong German language capability. ~18GB fits on 32GB M1. Apache 2.0 license.
**Affects:** FR18, FR19, NFR-P1, NFR-I2

### Decision 3: Default Embedding Model

**Decision:** `intfloat/multilingual-e5-large` (configurable via `EMBEDDING_MODEL` env var)
**Rationale:** Current SOTA for multilingual semantic search including German. Starting with e5-large avoids a full index rebuild when upgrading later. ~1.2GB RAM — negligible on 32GB M1. **Max sequence length: 512 tokens** (constrains chunk size). e5 format requires `"passage: "` prefix on corpus chunks and `"query: "` prefix on queries — enforced exclusively in `encoder.py`.
**Affects:** FR13, FR16, chunking strategy

### Decision 4: Chunk Size & Overlap

**Decision:** 400-token chunks, 50-token overlap
**Rationale:** e5-large's 512-token max is the binding constraint. 400 content tokens + `"passage: "` prefix + special tokens ≈ 407 tokens (~100 tokens headroom). 50-token overlap preserves context at paragraph boundaries. ~300 words per chunk gives precise-enough page range attribution for FR24.
**Affects:** FR11, FR24, embedding pipeline performance

### Decision 5: Package Management

**Decision:** pip + `requirements.txt`
**Rationale:** Minimises setup friction for clone-to-first-query <30 min goal (FR37). Solo internal tool — Poetry's locking benefits don't outweigh added setup steps.

### Decision 6: Logging

**Decision:** structlog (structured JSON output)
**Rationale:** Per-file ingest log (FR33) requires filterable, parseable output — `{"status": "ocr_flagged", "file": "...", "confidence": 0.43}` entries that Lars can grep/filter by status. Structured output also supports future observability.
**Affects:** FR33, FR34, developer experience

### Decision 7: Config Management

**Decision:** Pydantic BaseSettings
**Rationale:** Validates all required env vars at process startup with typed errors. Auto-loads `.env`. Implements FR32/NFR-R3 startup validation — missing model or credential raises an actionable error before the first query is served.
**Affects:** FR32, FR38, NFR-R3

### Decision 8: Retrieval Config

**Decision:** `RETRIEVAL_TOP_K` and `PROMPT_TEMPLATE_PATH` as config variables in `settings.py`
**Rationale:** Top-K chunk count and prompt template path are retrieval quality levers that must be tunable without code changes (consistent with FR12/FR38 philosophy). Defaults: `RETRIEVAL_TOP_K=10`, `PROMPT_TEMPLATE_PATH=config/prompts/default.jinja2`.
**Affects:** FR16, FR18, retrieval quality tuning

### Architecture Constraints (from party mode review)

**1. Encoder prefix boundary**
`encoder.py` is the **sole** prefix injector. `chunker.py` stores raw text only — never prefixed. `encoder.encode(text, mode="passage")` prepends `"passage: "`; `encoder.encode(query, mode="query")` prepends `"query: "`. Double-prefixing produces wrong embeddings silently.

**2. SQLite schema & upsert strategy**
Minimum columns: `chunk_id` (PK), `source_file_id`, `filename`, `web_view_link`, `page_number`, `chunk_index`, `token_count`, `content_hash` (SHA-256), `ingest_timestamp`. Upsert keyed on `(source_file_id, chunk_index)` — re-sync of an updated file replaces existing rows rather than appending, preventing duplicate chunks with stale citations.

**3. Chroma distance function**
Must use cosine similarity (not default L2) for e5-large normalized embeddings:
```python
collection = client.get_or_create_collection(
    name="rag_nord",
    metadata={"hnsw:space": "cosine"}
)
```
`CHROMA_DISTANCE_FN = "cosine"` in `settings.py`. L2 on normalized vectors produces subtly wrong ranking with no error.

**4. SSE stream cancellation & timeout**
FastAPI SSE generator must poll `await request.is_disconnected()` on every token iteration — Streamlit stop button sends a client disconnect that must propagate back to the Ollama stream. `OLLAMA_REQUEST_TIMEOUT` (default: 60s) must be explicit in `settings.py` — gemma4:26b cold start can take 30–90s; default httpx timeout is 5s.

**5. Tesseract language validation at startup**
`config/settings.py` `@model_validator` must verify `"deu"` is in `pytesseract.get_languages()`. Tesseract silently falls back to English OCR if `deu` pack is missing — produces garbage output with no error.

**6. Prompt template versioning**
LLM prompt lives at `config/prompts/default.jinja2`, loaded via `settings.PROMPT_TEMPLATE_PATH`. Must include: *"Antworte auf Deutsch. Zitiere nur Quellen aus dem Kontext."* String literals in `generator.py` are invisible in git diffs and untestable.

**7. Ground-truth evaluation harness**
`tests/ground_truth/ground_truth.jsonl` — one JSON object per line: `{"question": "...", "expected_source_files": ["...", "..."]}`. `scripts/eval_retrieval.py` checks whether expected files appear in top-K retrieved chunks. **Launch gate threshold: recall@5 ≥ 0.80.** Harness must verify both answer quality AND citation accuracy (correct filename — wrong filename means librarian can't open the source).

**8. Memory ceiling — process separation**
gemma4:26b (~18GB) + e5-large (~1.2GB) + Chroma + FastAPI + Streamlit + macOS overhead approaches 32GB during concurrent load. **Ingest scripts and the query server must not run concurrently.** `scripts/` are offline-only pipeline tools; `rag_nord/api/app.py` is the online serving process.

**9. Drive sync cadence**
Sync runs a few times per year; corpus is primarily additive (new files, rare updates, no deletions). Dedup strategy: format priority (Doc > DOCX > PDF) first, then `(modifiedTime, sha256)` within same format tier. Rename handling: upsert keyed on `source_file_id` (Drive's stable file ID) — renames update `filename` without losing chunk history.

### Deferred Decisions

| Decision | Deferred to | Rationale |
|---|---|---|
| Cross-encoder reranker (top-20 → top-5) | Growth | +200ms latency, meaningful precision gain for invented vocab — not blocking for MVP |
| Hybrid BM25 + semantic search | Vision | FR17 substring fallback covers exact-match case for MVP |
| SQLite FTS5 trigram fuzzy search | Growth | Solves spelling variants (Gawan/Gavan); zero extra deps; low complexity |
| Model-index mismatch detection | Growth | Manual process acceptable at current sync cadence |
| Incremental Drive sync (delta only) | Growth | Full re-sync acceptable at current sync cadence |

### Decision Impact Analysis

**Implementation Sequence (hard dependencies):**
1. `config/settings.py` — everything imports this; startup validators run first
2. `rag_nord/metadata/store.py` — ingestion pipeline depends on schema
3. `rag_nord/ingestion/` modules — Drive → extract → chunk → dedup
4. `rag_nord/embeddings/encoder.py` — e5-large with prefix injection
5. `rag_nord/index/chroma.py` — cosine collection, depends on encoder
6. `scripts/` — wire above into runnable pipeline steps
7. `rag_nord/query/retriever.py + generator.py` — semantic search + Ollama
8. `rag_nord/api/app.py` — FastAPI SSE, disconnect polling, timeout
9. `ui/app.py` — Streamlit SPA, last to build

**Cross-Component Dependencies:**
- Citation provenance: `web_view_link + filename + page_number` must survive intact from Drive API → SQLite → chunk metadata → retrieved results → LLM prompt context → displayed citation. Any break = wrong attribution (critical failure per success criteria).
- Prefix convention: `encoder.py` applies prefixes; no other module touches them. Inconsistency silently degrades retrieval quality.
- Single config source: `settings.py` is the only place `OLLAMA_MODEL`, `EMBEDDING_MODEL`, `RETRIEVAL_TOP_K`, `PROMPT_TEMPLATE_PATH`, `CHROMA_DISTANCE_FN`, and `OLLAMA_REQUEST_TIMEOUT` are defined. No hardcoded values elsewhere.


## Implementation Patterns & Consistency Rules

### Naming Patterns

**Python code — `snake_case` throughout:**
- Functions: `get_chunk_metadata()`, `embed_passage()`, `stream_response()`
- Variables: `source_file_id`, `web_view_link`, `chunk_index`
- Files: `drive.py`, `store.py`, `encoder.py`
- SQLite columns: `source_file_id`, `web_view_link`, `ingest_timestamp`

No camelCase anywhere in Python code or SQLite schemas.

**Config keys — `UPPER_SNAKE_CASE`:**
`OLLAMA_MODEL`, `EMBEDDING_MODEL`, `RETRIEVAL_TOP_K`, `OLLAMA_REQUEST_TIMEOUT`, `CHROMA_DISTANCE_FN`, `CHROMA_COLLECTION_NAME`, `PROMPT_TEMPLATE_PATH`, `TESSERACT_LANG`

**FastAPI endpoints — kebab-case, resource nouns:**
`POST /api/query`, `GET /api/health`, `GET /api/ingest-status`

**Chroma collection name:** Controlled exclusively by `settings.CHROMA_COLLECTION_NAME` (default: `"rag_nord"`). Never hardcoded. Enables multi-corpus deployments on the same machine without collection collision.

### Structure Patterns

**Module import direction (one-way only):**
- `scripts/` imports from `rag_nord.*` — never the reverse
- `rag_nord.*` modules never import from `scripts/`
- `ui/app.py` communicates with `rag_nord/api/app.py` via HTTP only — no direct Python imports

**Config access — always via settings:**
```python
# CORRECT
from config.settings import settings
model_name = settings.OLLAMA_MODEL

# FORBIDDEN
import os
model_name = os.environ.get("OLLAMA_MODEL")
```

**No business logic in `scripts/`** — scripts are thin CLI wrappers calling `rag_nord.*` functions.

**Test location:** `tests/` at project root. Ground-truth evaluation in `tests/ground_truth/`. Unit tests as `tests/test_<module>.py`.

### API Response Formats

**Query SSE stream — typed event objects:**
```json
{"type": "token", "content": "Die Inquisition..."}
{"type": "citation", "filename": "Codex III.pdf", "page_start": 14, "page_end": 15, "snippet": "...", "web_view_link": "https://drive.google.com/..."}
{"type": "done"}
{"type": "error", "message": "LLM timeout after 60s"}
```

**Health check:**
```json
{"status": "ok", "ollama": true, "chroma": true, "embedding_model": "intfloat/multilingual-e5-large"}
```

No envelope wrapper (`{"data": ..., "error": ...}` style) — direct typed event objects only.

### Error Handling Patterns

- **Startup:** Pydantic `ValidationError` with actionable message → process exits code 1, never continues silently
- **Ingest:** Caught per-file, logged via structlog with `status` field. Single file failure never aborts the full run
- **Query:** All errors propagated as `{"type": "error", "message": "..."}` SSE event; Streamlit displays in chat
- **Ollama timeout:** `httpx.ReadTimeout` → error SSE event with human-readable message; never hangs

### Process Patterns

**Encoder prefix — `encoder.py` is sole injector:**
```python
# CORRECT
encoder.encode(text, mode="passage")   # → "passage: " + text
encoder.encode(query, mode="query")    # → "query: " + query

# FORBIDDEN anywhere outside encoder.py
"passage: " + text
```

**Ingest idempotency:** Every operation is an upsert, never an append. Chunk upsert key: `(source_file_id, chunk_index)`. File metadata upsert key: `source_file_id` (Drive's stable file ID — survives renames).

**Logging — always structured:**
```python
# CORRECT
log.info("file_ingested", filename="Codex III.pdf", status="success", chunk_count=22)

# FORBIDDEN
print(f"Ingested {filename}")
```

**SSE generator — always disconnect-aware:**
```python
async for token in ollama_stream:
    if await request.is_disconnected():
        break
    yield f"data: {json.dumps({'type': 'token', 'content': token})}\n\n"
```

### Reusability Pattern

The architecture is corpus-agnostic. To deploy against a different knowledge corpus (pen & paper rulebooks, adventure logs, etc.):
1. Clone the repository
2. Update `.env`: new `DRIVE_FOLDER_ID`, `CHROMA_COLLECTION_NAME`, `TESSERACT_LANG`
3. Write a corpus-specific `config/prompts/default.jinja2` (adjust language instruction)
4. Run ingest scripts against the new corpus

The `rag_nord/` package name is cosmetic — renaming is optional.

### Enforcement Summary

**All AI agents MUST:**
- Use `from config.settings import settings` — never `os.environ`
- Store raw text in SQLite, never prefixed text
- Use `metadata={"hnsw:space": "cosine"}` when creating Chroma collection
- Log via structlog with named fields — never `print()`
- Emit `{"type": "error", ...}` SSE — never uncaught exceptions in generators
- Use `source_file_id` as dedup key — never filename alone
- Reference `settings.CHROMA_COLLECTION_NAME` — never hardcode `"rag_nord"`

**Anti-patterns:**
- `"gemma4:26b"` hardcoded anywhere outside `settings.py`
- `"passage: " + raw_text` outside `encoder.py`
- `client.get_or_create_collection("rag_nord")` without cosine metadata
- Any `print()` in production code paths


## Project Structure & Boundaries

### Complete Project Directory Structure

```
rag_nord/
├── .env.example
├── .gitignore
├── requirements.txt
├── README.md
├── Makefile                          # make ingest / make serve / make test / make eval
│
├── config/
│   ├── settings.py                   # Pydantic BaseSettings — single config source
│   └── prompts/
│       └── default.jinja2            # versioned LLM prompt template
│
├── scripts/                          # thin CLI entry points
│   ├── drive_sync.py                 # FR1–FR3
│   ├── convert_and_chunk.py          # FR5–FR11
│   ├── embed_index.py                # FR13–FR14
│   └── eval_retrieval.py             # FR39, ground-truth harness
│
├── rag_nord/
│   ├── __init__.py
│   ├── ingestion/
│   │   ├── __init__.py
│   │   ├── drive.py                  # FR1–FR3: Drive API, recursive traversal, metadata
│   │   ├── extractor.py              # FR5–FR8: PDF/DOCX/Docs extraction, OCR
│   │   ├── chunker.py                # FR11: semantic chunking (raw text, no prefix)
│   │   └── dedup.py                  # FR4, FR9–FR10: format priority + sha256 dedup
│   ├── metadata/
│   │   ├── __init__.py
│   │   └── store.py                  # NFR-R1–R2: SQLite, upsert, citation provenance
│   ├── index/
│   │   ├── __init__.py
│   │   └── chroma.py                 # FR14: Chroma collection (cosine), persist/load
│   ├── embeddings/
│   │   ├── __init__.py
│   │   └── encoder.py                # FR13: e5-large, sole prefix injector
│   ├── query/
│   │   ├── __init__.py
│   │   ├── retriever.py              # FR16–FR17: semantic search + substring fallback
│   │   └── generator.py              # FR18–FR19: Ollama streaming, prompt assembly
│   └── api/
│       ├── __init__.py
│       └── app.py                    # FR15, FR19–FR23, FR31: FastAPI SSE endpoint
│
├── ui/
│   └── app.py                        # FR24–FR29, FR31: Streamlit SPA
│
├── data/                             # gitignored
│   ├── corpus/                       # downloaded Drive files
│   ├── chroma/                       # Chroma disk-backed index
│   └── metadata.db                   # SQLite metadata store
│
└── tests/
    ├── ground_truth/
    │   └── ground_truth.jsonl        # FR39: (question, expected_source_files) pairs
    ├── test_encoder.py               # prefix injection boundary tests
    ├── test_store.py                 # upsert correctness, citation field presence
    ├── test_retriever.py             # semantic + fallback coverage
    └── test_api.py                   # SSE disconnect, timeout, error events
```

### Requirements to Structure Mapping

| FR Category | FRs | Primary files |
|---|---|---|
| Document Ingestion | FR1–FR4 | `ingestion/drive.py`, `ingestion/dedup.py`, `scripts/drive_sync.py` |
| Text Extraction & Processing | FR5–FR11 | `ingestion/extractor.py`, `ingestion/chunker.py`, `metadata/store.py` |
| Indexing & Embeddings | FR12–FR14 | `embeddings/encoder.py`, `index/chroma.py`, `scripts/embed_index.py` |
| Query & Retrieval | FR15–FR23 | `query/retriever.py`, `query/generator.py`, `api/app.py` |
| Citation & Presentation | FR24–FR29 | `ui/app.py`, `api/app.py` (SSE citation events) |
| Reliability & Error Handling | FR31–FR32 | `config/settings.py` (startup validation), `api/app.py` |
| Corpus Management | FR33–FR36 | `metadata/store.py`, `scripts/drive_sync.py`, structlog throughout |
| Configuration & Setup | FR37–FR39 | `requirements.txt`, `README.md`, `scripts/eval_retrieval.py` |

### Architectural Boundaries

**Offline pipeline (ingest mode) — LLM must NOT be loaded:**
```
drive_sync.py → ingestion/drive.py → metadata/store.py
convert_and_chunk.py → ingestion/{extractor,chunker,dedup}.py → metadata/store.py
embed_index.py → embeddings/encoder.py → index/chroma.py
```

**Online server (serve mode) — no ingest scripts running:**
```
ui/app.py ──HTTP──► api/app.py ──► query/retriever.py ──► index/chroma.py
                                └──► query/generator.py ──► Ollama HTTP
```

**Data ownership boundaries:**
- `metadata/store.py` — sole owner of `data/metadata.db`; no other module reads/writes SQLite directly
- `index/chroma.py` — sole owner of `data/chroma/`; no other module touches Chroma directly
- `config/settings.py` — sole reader of `.env`; no other module calls `os.environ` directly

**External integration points:**

| Integration | Module | Protocol |
|---|---|---|
| Google Drive API | `ingestion/drive.py` | HTTPS (OAuth2) |
| Ollama | `query/generator.py` | HTTP streaming (`/api/generate`) |
| sentence-transformers | `embeddings/encoder.py` | Local file cache after first download |
| Tesseract | `ingestion/extractor.py` | subprocess via pytesseract |

### Data Flow

**Ingest path:**
```
Google Drive
  → drive.py (download + metadata capture)
  → metadata/store.py (file record upsert by source_file_id)
  → extractor.py (text extraction + OCR)
  → chunker.py (400-token chunks, raw text only)
  → dedup.py (format priority + sha256)
  → metadata/store.py (chunk record upsert: source_file_id, filename,
                        web_view_link, page_number, chunk_index,
                        token_count, content_hash, ingest_timestamp)
  → encoder.py ("passage: " + text → embedding vector)
  → chroma.py (upsert vector + chunk_id metadata, cosine collection)
```

**Query path:**
```
Streamlit ui/app.py (German query text)
  → POST /api/query (FastAPI)
  → retriever.py: encoder.py("query: " + query) → chroma.py top-K
                  fallback: substring search in metadata/store.py (FR17)
  → generator.py: chunks + default.jinja2 → Ollama /api/generate stream
  → SSE stream: {"type":"token", "content":"..."} per token
                {"type":"citation", "filename":"...", "page_start":N,
                 "page_end":N, "snippet":"...", "web_view_link":"..."} per source
                {"type":"done"} or {"type":"error", "message":"..."}
  → Streamlit renders streaming tokens + citation cards with Drive links
```


## Architecture Validation Results

### Coherence Validation ✅

**Decision Compatibility:**
All technology choices are mutually compatible. Python 3.11+, FastAPI, Pydantic v2 BaseSettings, sentence-transformers (e5-large), Chroma embedded, structlog, and google-api-python-client form a coherent stack with no version conflicts. Ollama's HTTP streaming integrates naturally with FastAPI async SSE. Chroma embedded mode aligns with the single-process offline pipeline model.

**Pattern Consistency:**
Naming conventions (snake_case / UPPER_SNAKE_CASE / kebab-case) are consistently applied across all code domains. The encoder prefix boundary, settings-only config access, and structured-logging patterns are mutually reinforcing and free of contradiction.

**Structure Alignment:**
Import direction is strictly one-way (scripts → rag_nord; ui → api via HTTP only). Data ownership boundaries are clean: store.py owns SQLite, chroma.py owns the vector index, settings.py owns .env. Offline/online process separation enforces the memory ceiling constraint (Decision 8 / Constraint 8).

### Requirements Coverage Validation ✅

**Functional Requirements Coverage:**

| FR Category | FRs | Architectural Support |
|---|---|---|
| Document Ingestion | FR1–FR4 | `ingestion/drive.py`, `ingestion/dedup.py`, `scripts/drive_sync.py` |
| Text Extraction & Processing | FR5–FR11 | `ingestion/extractor.py`, `ingestion/chunker.py`, `metadata/store.py` |
| Indexing & Embeddings | FR12–FR14 | `embeddings/encoder.py`, `index/chroma.py`, `scripts/embed_index.py` |
| Query & Retrieval | FR15–FR23 | `query/retriever.py`, `query/generator.py`, `api/app.py` |
| Citation & Presentation | FR24–FR29 | `ui/app.py`, SSE citation events |
| Reliability & Error Handling | FR31–FR32 | `config/settings.py` startup validators, error SSE events |
| Corpus Management | FR33–FR36 | structlog throughout, `metadata/store.py`, Makefile concurrency |
| Configuration & Setup | FR37–FR39 | `requirements.txt`, `settings.py`, `scripts/eval_retrieval.py` |

Note: FR30 is intentionally absent from the PRD (deleted during requirements refinement); no gap.

**Non-Functional Requirements Coverage:**
- **Performance (NFR-P1–P3):** gemma4:26b (~18GB, fast MoE inference), explicit `OLLAMA_REQUEST_TIMEOUT`, Chroma cosine retrieval, single-user constraint all addressed.
- **Reliability (NFR-R1–R3):** Idempotent upserts keyed on source_file_id, SQLite as rollback anchor, Pydantic startup validation enforced.
- **Integration (NFR-I1–I3):** Drive backoff resolved (see Gap 2 below), Ollama timeout in settings, sentence-transformers offline cache.
- **Security (NFR-S1–S3):** `.env`/gitignored credentials, fully local execution, no auth boundary needed.

### Implementation Readiness Validation ✅

**Decision Completeness:**
All 8 explicit decisions include rationale and FR/NFR impact tracing. The 9 architecture constraints are phrased as enforceable rules with CORRECT/FORBIDDEN code examples. Deferred decisions document their rationale, preventing agents from re-litigating them during implementation.

**Structure Completeness:**
Complete directory tree with FR annotations per file. Requirements-to-structure mapping table covers all FR categories. All `__init__.py` files shown. Data flow diagrams cover both ingest and query paths.

**Pattern Completeness:**
Error handling covers all four paths (startup, ingest, query, timeout). SSE event schema is fully typed with four event types. Enforcement summary provides a clear anti-pattern checklist for AI agents.

### Gap Analysis Results

**Important Gaps (resolved below — incorporate into first implementation story):**

**Gap 1 — FR35 Concurrency lock mechanism**
The architecture asserts "single ingest process at a time" but did not define the runtime enforcement mechanism. Resolution:
- Lock file path: `data/.ingest.lock`
- Acquire at start of `scripts/drive_sync.py`; release on completion or exception
- `scripts/convert_and_chunk.py` and `scripts/embed_index.py` also check for lock presence before running
- Use Python `fcntl.flock` (Unix) or a simple pid-file pattern
- If lock exists: print actionable error and exit code 1

**Gap 2 — NFR-I1 Drive exponential backoff library**
The constraint table flagged backoff as required at 3K+ files but no library was prescribed. Resolution: use `google.api_core.retry.Retry` (already a transitive dependency of google-api-python-client — zero additional deps). Wrap all Drive API calls in `drive.py` with `Retry(predicate=retry.if_transient_error, deadline=300.0)`.

**Nice-to-Have Gaps:**

**Gap 3 — Makefile target bodies implied, not stated**
`make ingest` = `drive_sync.py → convert_and_chunk.py → embed_index.py` (sequential, exit-on-failure). `make serve` = `uvicorn rag_nord.api.app:app --host 0.0.0.0 --port 8000`.

**Gap 4 — `.gitignore` minimum entries not specified**
Required entries: `data/`, `.env`, `__pycache__/`, `.venv/`, `*.pyc`. Prevents accidental credential or vector-index commits.

### Validation Issues Addressed

No critical issues found. The two important gaps (FR35 lock mechanism, NFR-I1 backoff library) are resolved above with specific implementation guidance ready to be incorporated into Story 1 (project scaffold).

### Architecture Completeness Checklist

**Requirements Analysis**
- [x] Project context thoroughly analyzed
- [x] Scale and complexity assessed
- [x] Technical constraints identified
- [x] Cross-cutting concerns mapped

**Architectural Decisions**
- [x] Critical decisions documented with versions
- [x] Technology stack fully specified
- [x] Integration patterns defined
- [x] Performance considerations addressed

**Implementation Patterns**
- [x] Naming conventions established
- [x] Structure patterns defined
- [x] Communication patterns specified
- [x] Process patterns documented

**Project Structure**
- [x] Complete directory structure defined
- [x] Component boundaries established
- [x] Integration points mapped
- [x] Requirements to structure mapping complete

### Architecture Readiness Assessment

**Overall Status:** READY FOR IMPLEMENTATION

**Confidence Level:** High — all 16 checklist items confirmed; no critical gaps; two important gaps resolved with specific guidance above.

**Key Strengths:**
- Exceptionally precise encoder prefix boundary (Constraint 1) prevents the most common embedding quality bug
- Citation provenance chain explicitly traced end-to-end — the most critical correctness requirement
- Startup validation via Pydantic catches missing deps/credentials before the first query
- Deferred decisions documented with rationale, preventing scope creep during implementation
- Corpus-agnostic reusability pattern supports future LARP corpora without rework

**Areas for Future Enhancement:**
- Cross-encoder reranker (top-20 → top-5) for precision gain on invented vocabulary
- SQLite FTS5 trigram fuzzy search for spelling variants (Gawan/Gavan)
- Incremental Drive sync (delta only) once sync cadence increases
- Hybrid BM25 + semantic search for stronger exact-match recall

### Implementation Handoff

**AI Agent Guidelines:**
- Follow all architectural decisions exactly as documented
- Use implementation patterns consistently across all components
- Respect project structure and data ownership boundaries
- Refer to this document for all architectural questions — do not infer undocumented decisions

**First Implementation Priority:**
```bash
mkdir rag_nord && cd rag_nord
python3 -m venv .venv && source .venv/bin/activate
# Implement config/settings.py first — everything depends on it
```
Story 1: Project scaffold + `config/settings.py` with all env vars, validators (including Tesseract `deu` check), startup validation, and lock file mechanism.
