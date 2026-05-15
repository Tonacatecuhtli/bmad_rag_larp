"""Generator — Jinja2 prompt assembly, Ollama streaming, SSE event emission.

This module is the sole owner of Ollama communication. It never imports
chromadb, sqlite3, or encoder — those are handled upstream by retriever.py.

SSE event schema (dicts, not strings — FastAPI app serialises):
  {"type": "token",    "content": "..."}                          # one per token
  {"type": "citation", "filename": "...", "page_start": N,        # one per source chunk
                        "page_end": N, "snippet": "...", "web_view_link": "..."}
  {"type": "done"}                                                # always last (success path)
  {"type": "error",    "message": "..."}                         # replaces done on failure
                                                                  # note: mid-stream failures may
                                                                  # be preceded by token events
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import AsyncGenerator

import httpx
import jinja2
import structlog

from config.settings import settings
from rag_nord.query.retriever import RetrieveResult

log = structlog.get_logger()

_SNIPPET_MAX_CHARS = 200
_template_cache: jinja2.Template | None = None
_chat_template_cache: jinja2.Template | None = None

# Exact phrase the prompt instructs the LLM to return when the answer is absent.
# Citations are suppressed when the full response matches this sentinel.
_NO_ANSWER_SENTINEL = "Diese Information ist im Korpus nicht vorhanden."


def _get_template() -> jinja2.Template:
    global _template_cache
    if _template_cache is None:
        path = Path(settings.PROMPT_TEMPLATE_PATH)
        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(path.parent)),
            autoescape=False,
        )
        _template_cache = env.get_template(path.name)
    return _template_cache


def _get_chat_template() -> jinja2.Template:
    global _chat_template_cache
    if _chat_template_cache is None:
        path = Path(settings.CHAT_SYSTEM_PROMPT_PATH)
        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(path.parent)),
            autoescape=False,
        )
        _chat_template_cache = env.get_template(path.name)
    return _chat_template_cache


def _format_context(chunks: list[dict]) -> str:
    """Format retrieved chunks into a numbered context block for the prompt."""
    parts = []
    for i, chunk in enumerate(chunks, start=1):
        page = chunk.get("page_number")
        if page is not None and page != -1:
            header = f"[{i}] {chunk['filename']} (Seite {page})"
        else:
            header = f"[{i}] {chunk['filename']}"
        parts.append(f"{header}\n{chunk['document']}")
    return "\n\n".join(parts)


def _build_citations(chunks: list[dict]) -> list[dict]:
    """Build citation event dicts from chunk metadata — never from LLM output (FR21)."""
    seen: set[str] = set()
    citations = []
    for chunk in chunks:
        cid = chunk["chunk_id"]
        if cid in seen:
            continue
        seen.add(cid)
        citations.append({
            "type": "citation",
            "filename": chunk["filename"],
            "page_start": chunk["page_number"],
            "page_end": chunk["page_number"],
            "snippet": chunk["document"][:_SNIPPET_MAX_CHARS],
            "web_view_link": chunk["web_view_link"],
        })
    return citations


async def generate(
    query_text: str,
    result: RetrieveResult,
    history: list[dict] | None = None,
) -> AsyncGenerator[dict, None]:
    """Stream an Ollama response for the query and assembled context.

    Yields SSE event dicts in order:
      token events (one per Ollama token) → citation events → done event.
    On error: yields a single error event instead of done on clean-start failures.
    Note: mid-stream failures (after tokens have been yielded) produce
    [token, …, error] — unavoidable in a streaming architecture.

    No Ollama call is made when result.no_match is True (fast null path).

    When history is non-empty, uses Ollama /api/chat with a messages array
    (system + history + user query). When history is empty or None, uses
    /api/generate with the standard prompt template (backward-compatible path).

    Args:
        query_text: The raw German query string.
        result: Output from retriever.retrieve() — chunks + flags.
        history: Optional list of prior conversation turns
            (each a dict with "role" and "content" keys). Defaults to [].

    Yields:
        SSE event dicts. Always ends with {"type": "done"} or {"type": "error", ...}.
    """
    history = history or []
    log.info(
        "generator.start",
        fallback_used=result.fallback_used,
        no_match=result.no_match,
        query_truncated=result.query_truncated,
        chunk_count=len(result.chunks),
    )
    if result.query_truncated:
        log.warning("generator.query_truncated_input")

    # AC4: null-result fast path — no Ollama call
    if result.no_match:
        log.info("generator.no_match")
        yield {"type": "token", "content": _NO_ANSWER_SENTINEL}
        yield {"type": "done"}
        return

    # AC1+AC2+AC3+AC5: all raising paths (template, httpx, JSON, citations) inside try
    try:
        context_str = _format_context(result.chunks)

        done_received = False
        response_tokens: list[str] = []
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.OLLAMA_REQUEST_TIMEOUT)
        ) as client:
            if history:
                system_content = _get_chat_template().render(context=context_str)
                messages = [
                    {"role": "system", "content": system_content},
                    *history,
                    {"role": "user", "content": query_text},
                ]
                request_ctx = client.stream(
                    "POST",
                    f"{settings.OLLAMA_BASE_URL}/api/chat",
                    json={"model": settings.OLLAMA_MODEL, "messages": messages, "stream": True},
                )
            else:
                prompt = _get_template().render(context=context_str, query=query_text)
                request_ctx = client.stream(
                    "POST",
                    f"{settings.OLLAMA_BASE_URL}/api/generate",
                    json={"model": settings.OLLAMA_MODEL, "prompt": prompt, "stream": True},
                )

            async with request_ctx as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    if data.get("error"):
                        raise RuntimeError(f"Ollama error: {data['error']}")
                    token = (
                        (data.get("message") or {}).get("content", "")
                        if history
                        else data.get("response", "")
                    )
                    if token:
                        response_tokens.append(token)
                        yield {"type": "token", "content": token}
                    if data.get("done"):
                        done_received = True
                        break

        if not done_received:
            raise RuntimeError("Ollama stream ended without a done signal (truncated response)")

        log.info("generator.stream_complete")

        # Suppress citations when the LLM signals the answer is absent from the corpus.
        # Use startswith rather than exact equality: the joined tokens faithfully reproduce
        # the phrase, but the LLM may append a trailing newline or extra punctuation that
        # .strip() does not catch inside the string.  Any response that *begins* with the
        # sentinel is treated as a "not found" answer; a response that merely contains the
        # phrase mid-text still surfaces its citations.
        full_response = "".join(response_tokens).strip()
        if not full_response.startswith(_NO_ANSWER_SENTINEL):
            # AC3: emit citations after stream completes — metadata only, never from LLM output
            for citation in _build_citations(result.chunks):
                yield citation

    except httpx.TimeoutException:
        log.warning(
            "generator.timeout",
            model=settings.OLLAMA_MODEL,
            timeout=settings.OLLAMA_REQUEST_TIMEOUT,
        )
        yield {"type": "error", "message": f"LLM timeout after {settings.OLLAMA_REQUEST_TIMEOUT}s"}
        return
    except Exception as exc:
        log.exception("generator.error", error=str(exc))
        yield {"type": "error", "message": str(exc)}
        return

    yield {"type": "done"}
