"""Query rewriter — reformulates implicit follow-up queries into standalone search terms.

When a user asks "Und sein Bruder?" in a multi-turn conversation, the retriever
has no context and returns empty results. This module calls Ollama to rewrite the
query using conversation history before retrieval.

Behaviour:
- Empty history or QUERY_REWRITE_ENABLED=False → returns original query, no Ollama call
- Ollama failure (any exception) → returns original query + log.warning("rewriter.fallback")
- On success → returns the rewritten standalone search term (stripped)
"""
from __future__ import annotations

import httpx
import structlog

from config.settings import settings

log = structlog.get_logger()

_REWRITE_PROMPT = (
    "Gegeben ist die folgende Konversation:\n"
    "{history_text}\n\n"
    "Aktuelle Frage: {query}\n\n"
    "Formuliere die aktuelle Frage als eigenständigen deutschen Suchbegriff um, "
    "der ohne den Konversationsverlauf verständlich ist. "
    "Antworte nur mit dem umformulierten Suchbegriff, ohne Erklärung."
)


async def rewrite(query_text: str, history: list[dict]) -> str:
    """Rewrite an implicit follow-up query into a standalone search term.

    Args:
        query_text: The raw query string from the user.
        history: Prior conversation turns as dicts with "role" and "content" keys.

    Returns:
        Rewritten standalone query string, or the original query if rewriting is
        disabled, history is empty, or the Ollama call fails.
    """
    if not history or not settings.QUERY_REWRITE_ENABLED:
        return query_text

    log.info("rewriter.start", query=query_text, history_len=len(history))
    try:
        history_tail = history[-6:]
        # P1: escape braces in user content before str.format() to prevent KeyError
        # or variable injection when messages contain literal { } characters.
        history_text = "\n".join(
            f"{'Nutzer' if m['role'] == 'user' else 'Assistent'}: "
            f"{m['content'].replace('{', '{{').replace('}', '}}')}"
            for m in history_tail
        )
        safe_query = query_text.replace("{", "{{").replace("}", "}}")
        prompt = _REWRITE_PROMPT.format(history_text=history_text, query=safe_query)

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.OLLAMA_REQUEST_TIMEOUT)
        ) as client:
            resp = await client.post(
                f"{settings.OLLAMA_BASE_URL}/api/generate",
                json={"model": settings.OLLAMA_MODEL, "prompt": prompt, "stream": False},
            )
            resp.raise_for_status()
            # P3: use .get() — Ollama can return {"error": "..."} with HTTP 200
            rewritten = resp.json().get("response", "").strip()

        # P2: guard against empty rewrite — retrieve() raises on empty string
        rewritten = rewritten or query_text
        log.info("rewriter.rewritten", original=query_text, rewritten=rewritten)
        return rewritten
    except Exception as exc:
        log.warning("rewriter.fallback", query=query_text, error=str(exc))
        return query_text
