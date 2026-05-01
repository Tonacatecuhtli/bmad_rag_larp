---
stepsCompleted: ['step-01-init', 'step-02-discovery', 'step-02b-vision', 'step-02c-executive-summary', 'step-03-success', 'step-04-journeys']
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
  corpusLanguage: primarily German (some mixed German/English)
  queryLanguage: German
  embeddingModel: configurable (switchable for testing different multilingual/German models)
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

## Success Criteria

### User Success

A librarian can complete a multi-step lore research task — finding a definition *and* supporting historical examples — within a single Rag Nord session during preparation, replacing a workflow that currently requires manually searching 3–10 Drive documents over 15–30 minutes.

The "done" feeling: *walking into the throne room with a sourced argument they trust* — where trust means every claim can be traced to a specific document and page, verified before the session begins.

**Trust threshold:** A librarian should stop trusting Rag Nord if they encounter a single factually-opposite answer that passes undetected into their argument. Minor omissions or imprecision are tolerable; invented or contradicted facts are not.

**Graceful uncertainty:** When the corpus contains no answer, Rag Nord says so clearly ("I couldn't find a definition of this term in the corpus"). A confident-sounding null result is a critical failure.

**Trust affordance:** Every answer must display citations prominently and legibly alongside the claim — filename, page range, and snippet — in a format the librarian can write down or screenshot during prep. This is not a growth feature; it is what makes the answer usable.

### Business Success

In 6 months: librarians default to Rag Nord for pre-session lore research instead of manual Drive search. The specific replaced workflow: *definition lookup → historical evidence gathering → argument preparation*. A single successful end-to-end use of this workflow (real session, real question, real argument) is proof of concept.

### Technical Success

- Retrieval works for invented vocabulary: faction names, magic classifications, Inquisition rulings, proper nouns with no prior semantic anchor
- Hallucination floor: minor embellishment tolerable; factually-opposite content = critical failure
- Citation attribution: wrong filename and wrong page are distinct failure modes — wrong filename means the librarian can't open the source; wrong page means they open the right doc and can't find the passage. Both erode trust; wrong filename erodes it faster
- Latency: ≤ 4s **to first token** on Mac M1; streaming feedback during generation is preferred over a blank wait — users will accept longer total response time if they see progress
- Deduplication: newest `modifiedTime` wins, verified by `sha256`
- Ingest transparency: per-file ingest error log (success / OCR-flagged / skipped) so failed ingestion is distinguishable from retrieval failure

### Measurable Outcomes

| Outcome | Target |
|---|---|
| Multi-step lore research task (definition + 3 examples) | < 5 min (baseline: time one real librarian task manually first) |
| Factually-opposite hallucination rate | 0 in ground-truth test suite (10–15 adversarial queries written by librarians) |
| Citation accuracy — correct filename | ≥ 95% of cited chunks |
| Citation accuracy — correct page range | ≥ 95% of cited chunks |
| Latency to first token (typical query) | ≤ 4s on Mac M1 |
| Dedup correctness | 100% (newest modifiedTime wins) |
| Onboarding: time to first working query from GitHub clone | < 30 min (Python env or Docker) |

## Product Scope

### MVP — Minimum Viable Product

- `scripts/drive_sync.py` — list, export/download Drive files, save metadata
- `scripts/convert_and_chunk.py` — text extraction, OCR (Tesseract with `-l deu` / `deu+eng` for mixed pages), chunking, sha256; with explicit handling for OCR failure modes (flag, don't silently skip)
- `scripts/embed_index.py` — compute embeddings (multilingual sentence-transformers, e.g. `paraphrase-multilingual-MiniLM-L12-v2`), upsert to Chroma
- `server/app.py` — FastAPI RAG endpoint with streaming support (Chroma → Ollama → citations, streamed to client)
- Web UI (Streamlit or Gradio) — chat interface with prominent citation display (filename + page + snippet per claim)
- **Ingest error log** — per-file status file (success / OCR-flagged / skipped); not a dashboard, just a file
- **Ground-truth test suite** — 10–15 query/answer pairs against known corpus content, written with librarian input, run before any "it works" declaration
- **Fallback full-text substring search** — for invented proper nouns, faction names, and place names that have no semantic anchor in any embedding model (affects all invented vocabulary regardless of language; especially acute for German invented compound words)
- **Embedding model config** — configurable via env var or config file; easily switchable between multilingual models (e.g. `paraphrase-multilingual-MiniLM-L12-v2`, `multilingual-e5-large`, German-specific models) to test retrieval quality without code changes
- **Setup** — Python virtualenv + `requirements.txt` (or Docker) so any developer can clone and run from GitHub in < 30 min

### Growth Features (Post-MVP)

- Incremental reindex (delta sync by `modifiedTime` / `sha256`, not full rebuild)
- Per-file summary + on-demand deep index for large docs — performance optimization; large docs work in MVP at ingest cost
- Multi-turn session context (remember earlier queries within a prep session)
- Panel/side-by-side UI layout for research workflows (known UX debt vs. chat paradigm)
- Upgrade embedding model to `multilingual-e5-large` for improved retrieval quality if baseline proves insufficient

### Vision (Future)

- Argument drafting assistance — suggest structure from gathered evidence
- Confidence scoring visible to user (flag low-confidence or low-coverage citations)
- Multi-corpus support (separate campaign settings)
- OCR confidence flagging on scanned/poor-quality pages
- **Invented-vocabulary retrieval improvement** — if substring fallback proves insufficient, explore domain adaptation options: hybrid BM25 + semantic search, corpus-specific embedding fine-tuning, or a curated glossary of faction names / places / terms injected at query time to anchor semantic search on otherwise opaque tokens

## User Journeys

> **Language note:** The corpus is primarily in German. Librarians query in German by default. The system must handle German text end-to-end: OCR, chunking, embedding, retrieval, and LLM response generation. Query language is configurable for testing.

### Journey 1 — The Librarian: Argument in the Dark (Happy Path)

**Persona: Mira, Chronistin (Chronicle Keeper)**
Mira has been the faction librarian for two years. She knows the lore better than anyone — which means she also knows exactly how much she *doesn't* know. The corpus has grown to over 600 documents: session chronicles, Inquisition rulings, trade agreements, battle reports, all in German. Most of it she hasn't read in months.

It's Thursday evening. The session is Saturday afternoon. She's just been told her faction needs to argue before the king that the "Undead Flesh" faction's magic is "ohne Einschränkung" (without restraint) — a legal distinction with real in-game consequences. If the argument is weak, the king dismisses it. If it's sourced, it becomes court record.

**Opening Scene:** Mira opens Rag Nord in her browser. She types in German: *"Was ist die Definition der Inquisition für Magie ohne Einschränkung?"*

**Rising Action:** Within seconds the first tokens stream in. Rag Nord surfaces a passage from *Inquisitionscodex, Band III, S. 14*: a formal definition citing three conditions. The citation is right there — document name and page number. She writes it down.

She follows up: *"Finde historische Beispiele für Magie, die als ohne Einschränkung eingestuft wurde, im Zusammenhang mit Nekromantie oder Untoten."* Rag Nord returns four examples — two from session chronicles, one from a tribunal record, one from a faction treaty. Each with source and page. She reviews them, picks the three strongest, and writes her argument outline.

**Climax:** Forty minutes of work. She has a sourced, structured argument she trusts — not because she hopes the sources are right, but because she's verified them herself before Saturday.

**Resolution:** Mira walks into the throne room with a folder of notes. Her argument holds. The king rules in her faction's favour.

*Revealed requirements: German-language natural-language query, multi-turn follow-up, streaming response, prominent citation display (document + page + snippet), results trustworthy enough to verify without always opening the source.*

---

### Journey 2 — The Librarian: The Gap in the Record (Edge Case)

**Persona: Mira, same Thursday — different question**

A second task: someone wants to know whether the city of Vaelthar was ever formally declared neutral territory.

**Opening Scene:** She types: *"Wurde Vaelthar jemals offiziell zum neutralen Territorium erklärt? Was ist die rechtliche Grundlage?"*

**Rising Action:** Rag Nord returns results — but they're thin. Two passing mentions of Vaelthar; no formal declaration. The response says clearly: *"Ich habe Verweise auf Vaelthar in Handelsverhandlungen (Chronik XII, S. 3) und einer Fraktionskarte gefunden, aber kein Dokument im Korpus belegt eine formelle Neutralitätserklärung."*

**Climax:** This is valuable. Mira now knows either the declaration doesn't exist in the corpus, or it wasn't ingested. She tells her faction: *we have no legal ground here, don't bring this argument.* She flags it to Lars.

**What a confident hallucination would have cost:** Mira walks into court citing an invented declaration. The opposing faction asks for the source. There is none. Her argument collapses and her character's reputation suffers. The graceful null result is not a failure — it is the feature.

**Resolution:** Lars checks the ingest error log. The Vaelthar documents were OCR-flagged as low confidence. He re-runs with corrected settings. Next session, the corpus is complete.

*Revealed requirements: graceful null/unknown response in German, confidence signalling, ingest error log, feedback loop between librarian and developer.*

---

### Journey 3 — The Developer: Day One (Setup & First Ingest)

**Persona: Lars, Campaign Developer**
Lars maintains the tech infrastructure. He's comfortable with Python and the terminal but not a ML engineer.

**Opening Scene:** Lars clones Rag Nord from GitHub on his Mac M1. Opens the README.

**Rising Action:** `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`. Dependencies install cleanly. He creates `.env` with Drive API credentials and the embedding model config (e.g. `EMBEDDING_MODEL=paraphrase-multilingual-MiniLM-L12-v2`), runs `scripts/drive_sync.py`. It lists 3,200 files and begins downloading. He runs `scripts/convert_and_chunk.py` — Tesseract configured with `-l deu`. Ingest log: 3,104 success, 87 OCR-flagged, 9 skipped. He runs `scripts/embed_index.py` with the multilingual model. Chroma index written to disk.

**Climax:** He opens the web UI. Types the first ground-truth test query in German. The answer comes back with a citation in German. He verifies it against the source. It matches.

**Resolution:** Lars messages the librarians: "Rag Nord läuft. Probiert es aus." Setup time: under 45 minutes from clone to first verified query.

*Revealed requirements: clear README, single-command install, German OCR config, multilingual embedding model config, ingest error log, ground-truth test queries.*

---

### Journey 4 — The Developer: The Missing Document (Reindex & Troubleshoot)

**Persona: Lars, three weeks after launch**

A librarian messages: *"Ich habe nach dem Thornwall-Abkommen gesucht und nichts gefunden. Ich weiß, dass wir dieses Dokument haben."*

**Opening Scene:** Lars checks the Drive sync log. The document was added five days ago — after the last ingest.

**Rising Action:** Lars runs `scripts/drive_sync.py --incremental`. 14 new/modified files picked up. He processes the delta. The Thornwall Accord: 22 pages, clean German PDF, processes successfully. He runs `scripts/embed_index.py --update` to upsert without rebuilding the full index.

**Second scenario:** A librarian reports stale results — old version of a faction treaty still appearing. Lars checks the SQLite metadata table. The old file had a newer `modifiedTime` (touched without content change). `sha256` comparison reveals the content is actually older. He manually corrects the entry and re-embeds. Lesson documented in README: `modifiedTime` alone is insufficient — `sha256` is the real dedup gate.

**Resolution:** Corpus accurate. Lars adds a note to the README about the dedup edge case.

*Revealed requirements: incremental sync, SQLite metadata table with per-file tracking, developer ingest log, manual dedup override capability.*

---

### Journey Requirements Summary

| Capability | Revealed by |
|---|---|
| German-language query support (end-to-end) | Journey 1, 2, 3 |
| Configurable embedding model (switchable via config, not code) | Journey 1, 3 |
| Multi-turn follow-up within a session | Journey 1 |
| Streaming response with visible progress | Journey 1 |
| Prominent citation display (doc + page + snippet) | Journey 1, 2 |
| Graceful null/unknown result (in German) | Journey 2 |
| Per-file ingest error log (success / OCR-flagged / skipped) | Journey 2, 3, 4 |
| Tesseract German OCR config (`-l deu`) | Journey 3 |
| Multilingual embedding model | Journey 3 |
| Clear README + single-command install from GitHub | Journey 3 |
| Ground-truth test suite runnable after setup | Journey 3 |
| Incremental reindex (delta sync) | Journey 4 |
| SQLite metadata table for dedup tracking | Journey 4 |
| Manual dedup override capability | Journey 4 |
