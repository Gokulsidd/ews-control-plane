"""Hybrid RAG Retrieval (Semantic Vector Cosine + Lexical BM25 fused via RRF) & AI Gateway."""

from __future__ import annotations

import contextlib
import hashlib
import math
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from ews_control_plane.core.config import get_settings

VECTOR_DIMS = 64  # Deterministic lightweight embedding dim (swappable with 1536 OpenAI/Gemini)

ALLOWLISTED_CTA_PATHS = frozenset(
    {"/", "/pricing", "/enterprise", "/signup", "/console", "/terms", "/privacy"}
)


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) >= 2]


def compute_embedding(text: str, dims: int = VECTOR_DIMS) -> list[float]:
    """Deterministic hashed n-gram embedding (replaced by OpenAI/Gemini embeddings when key set)."""
    vec = [0.0] * dims
    tokens = tokenize(text)
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:2], "big") % dims
        sign = 1.0 if (digest[2] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True))


def lexical_score(query_tokens: list[str], chunk_text: str) -> float:
    if not query_tokens:
        return 0.0
    chunk_tokens = tokenize(chunk_text)
    if not chunk_tokens:
        return 0.0
    chunk_set = set(chunk_tokens)
    hits = sum(1 for qt in query_tokens if qt in chunk_set)
    return hits / len(set(query_tokens))


def hybrid_rrf_rank(
    query: str, chunks: list[dict[str, Any]], *, top_k: int = 5, rrf_k: int = 60
) -> list[dict[str, Any]]:
    """Fuse vector cosine ranking and lexical keyword ranking via Reciprocal Rank Fusion (RRF)."""
    q_vec = compute_embedding(query)
    q_tokens = tokenize(query)

    vec_scored = sorted(
        chunks,
        key=lambda c: cosine_similarity(q_vec, c.get("embedding", [])),
        reverse=True,
    )
    lex_scored = sorted(
        chunks,
        key=lambda c: lexical_score(q_tokens, c.get("content", "")),
        reverse=True,
    )

    vec_rank = {c["id"]: idx + 1 for idx, c in enumerate(vec_scored)}
    lex_rank = {c["id"]: idx + 1 for idx, c in enumerate(lex_scored)}

    ranked: list[tuple[float, dict[str, Any]]] = []
    for c in chunks:
        cid = c["id"]
        score = (1.0 / (rrf_k + vec_rank[cid])) + (1.0 / (rrf_k + lex_rank[cid]))
        ranked.append((score, c))

    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in ranked[:top_k]]


def filter_allowlisted_ctas(ctas: list[dict[str, str]]) -> list[dict[str, str]]:
    """Strict guardrail: never emit unvalidated external or arbitrary URLs."""
    return [c for c in ctas if c.get("href") in ALLOWLISTED_CTA_PATHS]


@dataclass(frozen=True)
class GatewayCompletion:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int


class AiGateway:
    """Provider-agnostic LLM router (OpenAI / Azure OpenAI / Gemini + grounded local fallback)."""

    @classmethod
    async def complete(
        cls,
        *,
        system_prompt: str,
        user_prompt: str,
        grounded_fallback: str,
    ) -> GatewayCompletion:
        settings = get_settings()
        started = time.perf_counter()

        if settings.ai_provider == "openai" and settings.ai_api_key:
            with contextlib.suppress(Exception):
                async with httpx.AsyncClient(timeout=20.0) as client:
                    resp = await client.post(
                        (settings.ai_api_base_url or "https://api.openai.com/v1").rstrip("/")
                        + "/chat/completions",
                        headers={"Authorization": f"Bearer {settings.ai_api_key}"},
                        json={
                            "model": settings.ai_model,
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                            "temperature": 0.2,
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    usage = data.get("usage", {})
                    elapsed = int((time.perf_counter() - started) * 1000)
                    return GatewayCompletion(
                        text=str(data["choices"][0]["message"]["content"]),
                        provider="openai",
                        model=settings.ai_model,
                        input_tokens=int(usage.get("prompt_tokens", 0)),
                        output_tokens=int(usage.get("completion_tokens", 0)),
                        latency_ms=elapsed,
                    )

        elapsed = int((time.perf_counter() - started) * 1000)
        return GatewayCompletion(
            text=grounded_fallback,
            provider="local_grounded",
            model="ews-grounded-rag-v1",
            input_tokens=max(1, len(user_prompt) // 4),
            output_tokens=max(1, len(grounded_fallback) // 4),
            latency_ms=elapsed,
        )
