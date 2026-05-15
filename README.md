# Rag Nord

A private, locally-executed German-language LARP lore retrieval system. Ask questions in natural language and get cited answers from your LARP corpus — all running offline on an Apple Silicon Mac via Ollama.

## Prerequisites

- Python 3.11+ via [pyenv](https://github.com/pyenv/pyenv) (a `.python-version` file is included — pyenv will auto-select 3.11)
  ```bash
  brew install pyenv
  pyenv install 3.11
  # then cd into the repo — pyenv auto-activates 3.11
  ```
- [Ollama](https://ollama.ai) installed and running locally
- Tesseract OCR with German language pack: `brew install tesseract tesseract-lang`
- Google Cloud project with Drive API enabled (for corpus sync)

## Quick Start

```bash
# 1. Clone and set up Python environment
git clone <repo-url>
cd bmad_rag_larp
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Configure environment
cp .env.example .env
# Edit .env: set DRIVE_FOLDER_ID and DRIVE_CREDENTIALS_FILE at minimum

# 3. Pull the LLM model
ollama pull gemma4:26b

# 4. Sync corpus, extract, chunk, and embed
make ingest

# 5. Start the query server
make serve

# 6. Open the chat UI (in a separate terminal)
make ui
```

## Configuration Reference

Copy `.env.example` to `.env` and fill in the required values:

```bash
cp .env.example .env
# Edit .env — at minimum set DRIVE_FOLDER_ID and DRIVE_CREDENTIALS_FILE
```

| Variable | Required | Default | Description |
|---|---|---|---|
| `DRIVE_FOLDER_ID` | ✅ | — | Google Drive folder ID (from URL: `.../folders/<ID>`). ⚠️ Changing this requires re-running the full pipeline: `drive_sync.py → convert_and_chunk.py → embed_index.py` |
| `DRIVE_CREDENTIALS_FILE` | ✅ | — | Path to OAuth2 credentials JSON from Google Cloud Console |
| `OLLAMA_MODEL` | | `gemma4:26b` | Ollama model name — pull first: `ollama pull gemma4:26b` |
| `OLLAMA_REQUEST_TIMEOUT` | | `60` | Request timeout in seconds (cold start can take 30–90s) |
| `EMBEDDING_MODEL` | | `intfloat/multilingual-e5-large` | sentence-transformers model (auto-downloaded on first run) |
| `RETRIEVAL_TOP_K` | | `10` | Number of top-K chunks to retrieve per query |
| `PROMPT_TEMPLATE_PATH` | | `config/prompts/default.jinja2` | Path to Jinja2 prompt template |
| `CHROMA_DISTANCE_FN` | | `cosine` | Chroma HNSW distance function — must be `cosine` |
| `CHROMA_COLLECTION_NAME` | | `rag_nord` | Chroma collection name |
| `TESSERACT_LANG` | | `deu` | Tesseract OCR language code. **Changing this requires re-running `convert_and_chunk.py → embed_index.py`** to re-extract and re-embed all documents. |

### Pipeline Runbook

Which ingest steps must be re-run when a config variable changes:

| Config variable | Change requires |
|---|---|
| `DRIVE_FOLDER_ID` | Full pipeline: `drive_sync.py → convert_and_chunk.py → embed_index.py` |
| `TESSERACT_LANG` | `convert_and_chunk.py → embed_index.py` |
| `EMBEDDING_MODEL` | `embed_index.py` only — old vectors are incompatible with a new model's embedding space |
| `CHROMA_COLLECTION_NAME` | `embed_index.py` only — a new empty collection is created |
| `CHROMA_DISTANCE_FN` | `embed_index.py` only — existing collection must be rebuilt with the new distance function |
| `OLLAMA_MODEL` | Restart server only — no re-index needed (`ollama pull <model>` first) |
| `RETRIEVAL_TOP_K` | Restart server only — no re-index needed |
| `PROMPT_TEMPLATE_PATH` | Restart server only — no re-index needed |
| `OLLAMA_REQUEST_TIMEOUT` | Restart server only — no re-index needed |
| `OLLAMA_BASE_URL` | Restart server only — no re-index needed |

> **Note:** All config is validated at process startup via Pydantic. Missing required variables raise an actionable error before any pipeline logic runs.

## Adapting to a Different Corpus

This system is designed to be reused for any document corpus. The two things you'll want to change are the **corpus source** and the **chatbot personality**.

### Changing the corpus

1. Create a new Google Drive folder and upload your documents
2. Update `.env`:
   - `DRIVE_FOLDER_ID` — the new folder's ID from the Drive URL
   - `TESSERACT_LANG` — OCR language code(s), e.g. `eng`, `eng+deu` (see `tesseract --list-langs`)
3. Re-run the full pipeline: `make ingest`

### Changing the chatbot personality

The bot's voice, language, and fallback phrasing live in a single Jinja2 template:

```
config/prompts/default.jinja2   ← current: German LARP librarian
config/prompts/shadowrun.jinja2 ← ready to use: English Shadowrun archivist
```

The template receives two variables:
- `{{ context }}` — the retrieved text chunks, injected automatically
- `{{ query }}` — the user's question

To switch personality, set `PROMPT_TEMPLATE_PATH` in `.env`:

```bash
# Switch to the Shadowrun archivist persona
PROMPT_TEMPLATE_PATH=config/prompts/shadowrun.jinja2
```

No re-indexing needed — just restart the server (`make serve`).

To create your own persona, copy an existing template and edit the system instruction at the top. The `{{ context }}` and `{{ query }}` placeholders must remain.

## Development

```bash
make test   # run test suite
make eval   # run ground-truth retrieval evaluation
make ui     # start Streamlit chat UI on http://localhost:8501 (requires make serve)
```

> **Citation links** open the source document in Google Drive — ensure you are signed into a Google account with access to the corpus folder.

### Ground-Truth Evaluation

`make eval` runs `scripts/eval_retrieval.py` against `tests/ground_truth/ground_truth.jsonl`.
The launch gate is **recall@5 ≥ 0.80** — exit code 0 means MVP is ready for librarians.

**Who writes the queries:** Librarians with corpus domain knowledge. Each entry is a question
a librarian would actually ask, paired with the filename(s) that should surface in the top-5 results.

**What makes a good adversarial entry:**
- Invented LARP vocabulary unique to your corpus (proper names, invented spells, faction names)
- Proper nouns for characters, locations, or artefacts
- Multi-hop questions that require the right source file to be retrievable
- Procedural questions ("Wie wird X durchgeführt?") tied to specific rulebook sections

**Format** — one JSON object per line in `tests/ground_truth/ground_truth.jsonl`:
```json
{"question": "Was ist die Definition von Magie ohne Einschränkung?", "expected_source_files": ["Inquisitionscodex_Band_III.pdf"]}
```

`expected_source_files` must exactly match the `filename` as stored in the metadata database.
See `tests/ground_truth/ground_truth.example.jsonl` for annotated placeholder entries.

**To add new entries:**
1. Identify a question where you know which source document(s) should appear in the top-5
2. Confirm the exact filename: `sqlite3 data/metadata.db "SELECT DISTINCT filename FROM chunks"`
3. Append the entry to `tests/ground_truth/ground_truth.jsonl` and run `make eval`

## Corpus Management

### Inspecting & correcting the metadata store

The SQLite metadata store lives at `data/metadata.db`. You can query or correct it directly:

```bash
# List all ingested files with their chunk counts
sqlite3 data/metadata.db "SELECT filename, COUNT(*) as chunks FROM chunks GROUP BY filename ORDER BY chunks DESC"

# Find all OCR-flagged files
sqlite3 data/metadata.db "SELECT DISTINCT filename FROM chunks WHERE ocr_flagged = 1"

# Find chunks by content hash (useful for dedup debugging)
sqlite3 data/metadata.db "SELECT filename, chunk_index FROM chunks WHERE content_hash = 'HASH'"

# Force re-ingest of a specific file (delete its chunks, then re-run convert_and_chunk.py)
sqlite3 data/metadata.db "DELETE FROM chunks WHERE source_file_id = 'YOUR_FILE_ID'"
```

### Filtering ingest log output

Ingest scripts emit structured JSON logs. Filter by `status` field:

```bash
# Show only OCR-flagged files from a run
python scripts/convert_and_chunk.py 2>&1 | grep '"status": "ocr_flagged"'

# Show only errors
python scripts/convert_and_chunk.py 2>&1 | grep '"status": "error"'
```

### Concurrency lock

Only one ingest script can run at a time. The lock file is at `data/.ingest.lock`.
If a run is aborted and leaves a stale lock:

```bash
rm data/.ingest.lock
```