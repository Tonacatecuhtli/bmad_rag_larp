# Rag Nord Librarian Chatbot — Product Brief

Date: 2026-04-27
Author: Max (project)

Overview

This project builds a private, local chatbot that provides citation-aware conversational QA over a Google Drive collection of LARP stories and notes. The target users are librarians and developers who need precise, provenance-backed answers for queries that often include invented or highly specific vocabulary.

Users & Primary Use Case

- Users: Librarians (primary) and devs (secondary).
- Core use-case: Ask a question to the chatbot; the system finds all related files and snippets across the collection and returns an answer with top-K citations (filename + page range + snippet).

Problem Statement

Drive's native search lacks reliable semantic matching for small documents and invented terminology. The collection is heterogeneous (PDFs, Google Docs, duplicates across formats) and contains many short files plus some long ones (up to ~400 pages). Requirements: local-only execution (Ollama + local vector DB), deduplication / freshness control, fast retrieval, and clear provenance.

Success Criteria (MVP)

- Accurate retrieval for queries containing domain-specific and made-up terms.
- Responses include top-K citations with snippets and page ranges.
- Reasonable latency (2–4s per query on Mac M1 for typical queries).
- Deduplication: prefer newest by `modifiedTime`, verify by content `sha256`.

Scale & Constraints

- ~3,000 files total; most 1–10 pages, some up to 400 pages.
- Manual-sync workflow (user triggers reindex).
- Mac M1 with 32GB RAM; Ollama runs locally.

High-level Design

1. Ingest
   - Export Google Docs as text via Drive API; download PDFs via Drive API.
   - Save raw files and Drive metadata (`fileId`, `filename`, `mimeType`, `modifiedTime`).

2. Normalize & Extract
   - Extract text with PyMuPDF / pdfminer; use Tesseract OCR for scanned pages.
   - Normalize whitespace and metadata.

3. Deduplicate & Freshness
   - Compute `sha256(normalize(text))` for each file.
   - If the same logical filename appears in multiple formats, prefer the file with newer `modifiedTime`; if equal, prefer based on `sha256` or file size.
   - Store metadata in a small SQLite table for incremental reindexing.

4. Chunking
   - Semantic chunks ~700–900 tokens, overlap ~150 tokens.
   - Store chunk metadata: `fileId`, `filename`, `page_start`, `page_end`, `sha256`, `modifiedTime`, snippet.

5. Embeddings & Index
   - Prototype: `sentence-transformers` (`all-MiniLM-L6-v2`) + Chroma (disk-backed).
   - Alternative: switch to Ollama embeddings or migrate index to Qdrant/FAISS for scale.

6. Retrieval & RAG
   - Retrieve top-K (5–10) chunks by similarity.
   - Re-rank by metadata signals when needed (modifiedTime, exact-match boost).
   - Assemble prompt + citations and call Ollama locally to generate final answers.

Key Features

- Citation-first output: filename + page range + snippet for each cited chunk.
- Deduplication and canonicalization across formats.
- Incremental re-indexing based on `modifiedTime` / `sha256`.
- Fallback full-text substring search for very unique invented words.

Operational Notes & Risks

- Very large files generate many chunks — implement per-file summary + on-demand deep index to reduce upfront vector count for huge docs.
- Scanned PDFs require OCR; track confidence and flag low-confidence pages.
- Monitor vector store size (embedding dim × vector count) and plan migration to Qdrant if needed.

Minimal MVP Deliverables

- `scripts/drive_sync.py` — list and export/download Drive files and save metadata.
- `scripts/convert_and_chunk.py` — extract text, OCR where necessary, chunk and compute sha256.
- `scripts/embed_index.py` — compute embeddings and upsert to Chroma.
- `server/app.py` — FastAPI RAG endpoint that queries Chroma and calls Ollama.
- `requirements.txt` and this product brief (`_bmad-output/planning-artifacts/rag_nord_product_brief.md`).

Next Steps

1. Stage 2 — Contextual discovery: scan a representative sample (50–100 files) to validate extraction quality and dedupe rules.
2. Scaffold the scripts listed above and run an end-to-end test on the sample.
3. Iterate chunk size, overlap and ranking heuristics based on test queries.

If you want, I will now scaffold the prototype files (`scripts/*`, `server/app.py`, `requirements.txt`) and run Stage 2 on a sample export you provide.
