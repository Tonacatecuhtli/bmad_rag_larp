.PHONY: help setup ingest serve ui test eval

.DEFAULT_GOAL := help

export PYTHONPATH := $(CURDIR)

setup: ## Install macOS dependencies and Python requirements for local development
	@command -v brew >/dev/null || { echo "Homebrew is required. Install it first: https://brew.sh"; exit 1; }
	@brew install tesseract tesseract-lang
	@if [ ! -d .venv ]; then python3 -m venv .venv; fi
	@. .venv/bin/activate && pip install -r requirements.txt

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

ingest: ## Sync Drive → extract+chunk → embed into Chroma (sequential, exits on failure)
	python scripts/drive_sync.py && \
	python scripts/convert_and_chunk.py && \
	python scripts/embed_index.py

serve: ## Start FastAPI query server on port 8000 (do not run concurrently with ingest)
	uvicorn rag_nord.api.app:app --host 0.0.0.0 --port 8000 --reload

ui: ## Start Streamlit chat UI on port 8501 (requires 'make serve' running)
	@test -x .venv/bin/python || { echo "Run make setup first"; exit 1; }
	@.venv/bin/python -m streamlit run ui/app.py

test: ## Run pytest test suite
	pytest tests/

eval: ## Run ground-truth retrieval evaluation (launch gate: recall@5 >= 0.80)
	python scripts/eval_retrieval.py
