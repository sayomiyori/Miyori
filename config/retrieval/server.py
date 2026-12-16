"""Local CPU-only OpenAI-compatible Embeddings + Reranker service (FastEmbed/ONNX)."""

from __future__ import annotations

import os
import threading
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

EMBED_MODEL = os.environ.get("RETRIEVAL_EMBED_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2").strip()
RERANK_MODEL = os.environ.get("RETRIEVAL_RERANK_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2").strip()
CACHE_DIR = os.environ.get("FASTEMBED_CACHE_PATH", "/cache").strip() or "/cache"

app = FastAPI(title="Miyori Local Retrieval Service", version="0.1.0")

_LOCK = threading.Lock()
_EMBEDDER: Any = None
_RERANKER: Any = None


def _get_embedder():
    global _EMBEDDER
    if _EMBEDDER is None:
        with _LOCK:
            if _EMBEDDER is None:
                from fastembed import TextEmbedding  # type: ignore

                _EMBEDDER = TextEmbedding(model_name=EMBED_MODEL, cache_dir=CACHE_DIR)
    return _EMBEDDER


def _get_reranker():
    global _RERANKER
    if _RERANKER is None:
        with _LOCK:
            if _RERANKER is None:
                from fastembed.rerank.cross_encoder import TextCrossEncoder  # type: ignore

                _RERANKER = TextCrossEncoder(model_name=RERANK_MODEL, cache_dir=CACHE_DIR)
    return _RERANKER


class EmbedIn(BaseModel):
    input: str | list[str]
    model: str = ""


class RerankIn(BaseModel):
    query: str
    documents: list[str] = Field(default_factory=list)
    top_n: int = 0
    model: str = ""


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    return {
        "ok": True,
        "embed_model": EMBED_MODEL,
        "rerank_model": RERANK_MODEL,
        "device": "cpu",
    }


@app.post("/v1/embeddings")
def embeddings(body: EmbedIn) -> dict[str, Any]:
    texts = [body.input] if isinstance(body.input, str) else [str(t) for t in body.input]
    if not texts:
        raise HTTPException(400, "input must not be empty")
    embedder = _get_embedder()
    vecs = [
        [float(x) for x in (v.tolist() if hasattr(v, "tolist") else v)]
        for v in embedder.embed(texts)
    ]
    return {
        "object": "list",
        "model": body.model or EMBED_MODEL,
        "data": [
            {"object": "embedding", "index": idx, "embedding": vec}
            for idx, vec in enumerate(vecs)
        ],
    }


@app.post("/v1/rerank")
def rerank(body: RerankIn) -> dict[str, Any]:
    if not body.query.strip():
        raise HTTPException(400, "query must not be empty")
    if not body.documents:
        return {"model": body.model or RERANK_MODEL, "results": []}
    reranker = _get_reranker()
    scores = [float(s) for s in reranker.rerank(body.query, body.documents)]
    indexed = sorted(enumerate(scores), key=lambda pair: pair[1], reverse=True)
    if body.top_n > 0:
        indexed = indexed[: body.top_n]
    return {
        "model": body.model or RERANK_MODEL,
        "results": [
            {"index": idx, "relevance_score": round(score, 6)}
            for idx, score in indexed
        ],
    }
