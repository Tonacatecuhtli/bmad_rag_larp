---
stepsCompleted: ['step-01-init', 'step-02-discovery', 'step-02b-vision', 'step-02c-executive-summary']
inputDocuments:
  - _bmad-output/planning-artifacts/rag_nord_product_brief.md
documentCounts:
  briefs: 1
  research: 0
  brainstorming: 0
  projectDocs: 0
workflowType: 'prd'
classification:
  projectType: web_app
  domain: specialized-corpus
  complexity: high
  projectContext: greenfield
  uiDecisions:
    primaryInterface: web_ui (Streamlit or Gradio)
    terminalInterface: dev-only
    citationModel: verify (read-only Google Drive webViewLink)
  metadataSchema:
    - source_url
    - file_name
    - page_number
    - modified_time
---

# Product Requirements Document - bmad_rag_larp

**Author:** Max
**Date:** 2026-04-30

## Executive Summary

Rag Nord is a private, locally-executed lore retrieval system for LARP communities. It enables librarians and players to ask natural-language questions about campaign lore and receive grounded, citation-backed answers sourced directly from the community's own document corpus — replacing manual search and memory with accurate, verifiable responses.

**Target users:** Librarians (primary) — responsible for continuity and lore arbitration. Developers (secondary) — responsible for deployment and reindexing.

**Problem solved:** LARP communities accumulate hundreds of heterogeneous documents (PDFs, Google Docs, chronicles, session notes) containing invented vocabulary, proper nouns, and narrative references that standard search engines cannot semantically match. Continuity questions currently require manual document search or rely on human memory — both slow and error-prone.

**Core constraint:** All computation runs locally on Mac M1 hardware (Ollama + Chroma). No cloud services, no data leaves the machine.

### What Makes This Special

Standard RAG systems are tuned for general-domain corpora. Rag Nord is designed for **specialized, invented-vocabulary corpora** — where embedding models have no prior anchor for domain terms. The system compensates through precise chunking, citation metadata preservation, and a fallback full-text substring search for terms too unique to retrieve semantically.

The key differentiator is **citation-first output**: every answer includes clickable Google Drive source links (filename + page range + snippet), enabling librarians to verify claims directly against the canonical document in one click. Trustworthiness is the product. Accuracy and citations matter more than speed.

**Why this works:** Ingestion pipeline quality (OCR, deduplication, chunk boundary preservation) determines answer quality. The query API is simple — the pipeline is the product.

## Project Classification

- **Project Type:** Web application — Streamlit/Gradio chat UI + FastAPI query backend + ingestion pipeline
- **Domain:** Specialized-corpus (domain-specific invented vocabulary, precision-over-recall retrieval)
- **Complexity:** High — OCR pipeline, multi-format deduplication, citation metadata schema, vector indexing, local LLM integration
- **Context:** Greenfield
