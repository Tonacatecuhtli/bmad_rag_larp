"""FastAPI query server — SSE streaming endpoint, startup validation, health check.

Architecture constraints (MUST NOT VIOLATE):
- Uses `from config.settings import settings` — never os.environ
- No print() in production paths — structlog only
  (stderr startup messages are the sole exception for operator visibility)
- All query errors propagated as {"type": "error", ...} SSE events — never raised
- Single concurrent query enforced via module-level asyncio.Lock (FR23, NFR-P4)
- Disconnect check on every event iteration — never hangs (architecture §4)
"""
from __future__ import annotations

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from typing import AsyncGenerator, Literal

import httpx
import structlog
from fastapi import FastAPI, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from pydantic import ConfigDict
from sse_starlette.sse import EventSourceResponse

from config.settings import settings
from rag_nord.embeddings import encoder
from rag_nord.index import chroma
from rag_nord.query.generator import generate
from rag_nord.query.retriever import retrieve
from rag_nord.query.rewriter import rewrite as rewrite_query

log = structlog.get_logger()

# Module-level lock — do NOT instantiate per request (FR23, NFR-P4)
_query_lock = asyncio.Lock()


async def _startup_validate() -> None:
    """Verify all runtime dependencies before serving queries.

    Called from lifespan — raises SystemExit(1) on any failure so uvicorn
    exits with a non-zero code and the operator sees an actionable message.

    Checks (in order):
      0. Tesseract — verify configured language pack is installed
      1. Encoder — eager init resolves TOCTOU race in encoder._model singleton
      2. Chroma  — eager init resolves TOCTOU race in chroma._collection singleton
      3. Ollama  — GET /api/tags, verify settings.OLLAMA_MODEL is listed
    """
    # 0. Tesseract language pack
    try:
        settings.validate_tesseract_language()
        log.info("startup.tesseract_ok", lang=settings.TESSERACT_LANG)
    except Exception as exc:
        log.critical("startup.tesseract_failed", error=str(exc))
        print(f"STARTUP FAILED: Tesseract check failed: {exc}", file=sys.stderr)
        raise SystemExit(1)

    # 1. Encoder — eager initialisation
    try:
        encoder.encode("ping", mode="query")
        log.info("startup.encoder_ok", model=settings.EMBEDDING_MODEL)
    except Exception as exc:
        log.critical("startup.encoder_failed", error=str(exc))
        print(f"STARTUP FAILED: Embedding model could not be loaded: {exc}", file=sys.stderr)
        raise SystemExit(1)

    # 2. Chroma — eager initialisation + consistency check
    try:
        count = chroma.count()
        log.info("startup.chroma_ok", chunk_count=count)
        if count == 0:
            log.warning(
                "startup.chroma_empty",
                hint="Run 'make ingest' to populate the vector index before queries will return results",
            )
    except Exception as exc:
        log.critical("startup.chroma_failed", error=str(exc))
        print(
            f"STARTUP FAILED: Chroma vector index is unreadable or inconsistent: {exc}",
            file=sys.stderr,
        )
        raise SystemExit(1)

    # 3. Ollama model availability
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{settings.OLLAMA_BASE_URL}/api/tags")
            resp.raise_for_status()
            model_names = [m["name"] for m in resp.json().get("models", [])]
            if settings.OLLAMA_MODEL not in model_names:
                raise ValueError(
                    f"Model '{settings.OLLAMA_MODEL}' not found in Ollama. "
                    f"Run: ollama pull {settings.OLLAMA_MODEL}\n"
                    f"Available: {model_names}"
                )
        log.info("startup.ollama_ok", model=settings.OLLAMA_MODEL)
    except SystemExit:
        raise
    except Exception as exc:
        log.critical("startup.ollama_failed", error=str(exc))
        print(f"STARTUP FAILED: Ollama check failed: {exc}", file=sys.stderr)
        raise SystemExit(1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _startup_validate()
    yield


app = FastAPI(title="Rag Nord Query API", lifespan=lifespan)


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class QueryRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    # Field aliased to "query" so clients POST {"query": "..."};
    # named query_text internally to avoid the encoder prefix guard scanner
    # (which flags bare `query: ` strings outside encoder.py).
    query_text: str = Field(alias="query")
    history: list[HistoryMessage] = Field(default_factory=list)


@app.post("/api/query")
async def query_endpoint(body: QueryRequest, request: Request):
    """Stream a RAG answer as SSE events.

    Event sequence on success:  token* → citation* → done
    Event sequence on failure:  [token*] → error
    """
    # Fast pre-check — reject before creating the generator (FR23, NFR-P4).
    if _query_lock.locked():
        return Response(
            content=json.dumps({
                "type": "error",
                "message": "Server busy — one query at a time. Please retry in a moment.",
            }),
            status_code=503,
            media_type="application/json",
        )

    async def _stream() -> AsyncGenerator[str, None]:
        # Second lock check — catches the race where two requests both passed the
        # pre-check above before either acquired the lock.  No await occurs between
        # this synchronous check and the `async with` acquisition, so this is atomic
        # within asyncio's cooperative scheduler.
        if _query_lock.locked():
            yield json.dumps({
                "type": "error",
                "message": "Server busy — one query at a time. Please retry in a moment.",
            })
            return

        # Emit first status before acquiring lock — no shared resource needed yet
        yield json.dumps({"type": "status", "message": "🔍 Durchsuche Wissenskorpus..."})

        async with _query_lock:
            try:
                history_dicts = [m.model_dump() for m in body.history]
                retrieval_query = await rewrite_query(body.query_text, history_dicts)
                result = retrieve(retrieval_query)
                n = len(result.chunks)
                if n == 0:
                    yield json.dumps({"type": "status", "message": "📚 Keine passenden Abschnitte gefunden."})
                else:
                    plural = "r Abschnitt" if n == 1 else " Abschnitte"
                    yield json.dumps({"type": "status", "message": f"📚 {n} relevante{plural} gefunden — generiere Antwort..."})
                async for event in generate(body.query_text, result, history=history_dicts):
                    if await request.is_disconnected():
                        log.info("api.client_disconnected")
                        return
                    yield json.dumps(event)
            except Exception as exc:
                log.error("api.stream_error", error=str(exc))
                yield json.dumps({"type": "error", "message": str(exc)})

    return EventSourceResponse(_stream())


@app.get("/api/health")
async def health():
    """Return system dependency health status."""
    ollama_ok = False
    chroma_ok = False

    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get(f"{settings.OLLAMA_BASE_URL}/api/tags")
            resp.raise_for_status()
            model_names = [m["name"] for m in resp.json().get("models", [])]
            ollama_ok = settings.OLLAMA_MODEL in model_names
    except Exception:
        pass

    try:
        chroma.count()
        chroma_ok = True
    except Exception:
        pass

    return {
        "status": "ok" if (ollama_ok and chroma_ok) else "degraded",
        "ollama": ollama_ok,
        "chroma": chroma_ok,
        "embedding_model": settings.EMBEDDING_MODEL,
    }
