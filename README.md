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
streamlit run ui/app.py
```

## Configuration Reference

> ⚙️ Full configuration reference added in Story 1.2.

See `.env.example` for all available environment variables and their defaults.

## Development

```bash
make test   # run test suite
make eval   # run ground-truth retrieval evaluation
```
