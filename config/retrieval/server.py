"""Local CPU-only OpenAI-compatible Embeddings + Reranker service (FastEmbed/ONNX)."""

from __future__ import annotations

import hmac
import os
import threading
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

EMBED_MODEL = os.environ.get("RETRIEVAL_EMBED_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2").strip()
RERANK_MODEL = os.environ.get("RETRIEVAL_RERANK_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2").strip()
CACHE_DIR = os.environ.get("FASTEMBED_CACHE_PATH", "/cache").strip() or "/cache"
MAX_BATCH_ITEMS = max(1, int(os.environ.get("RETRIEVAL_MAX_BATCH", "128")))
MAX_TEXT_CHARS = max(256, int(os.environ.get("RETRIEVAL_MAX_TEXT_CHARS", "32768")))
MAX_BODY_BYTES = max(65536, int(os.environ.get("RETRIEVAL_MAX_BODY_BYTES", str(16 * 1024 * 1024))))

app = FastAPI(title="Miyori Local Retrieval Service", version="0.1.0")


@app.middleware("http")
async def _body_size_cap(request: Request, call_next):
    from fastapi.responses import JSONResponse

    raw_cl = (request.headers.get("content-length") or "").strip()
    if raw_cl:
        if not (raw_cl.isascii() and raw_cl.isdigit()):
            return JSONResponse({"detail": "invalid content-length"}, status_code=400)
        if int(raw_cl) > MAX_BODY_BYTES:
            return JSONResponse({"detail": f"request body exceeds {MAX_BODY_BYTES} bytes"}, status_code=413)
    if request.method.upper() in ("POST", "PUT", "PATCH"):
        orig_receive = request._receive  # type: ignore[attr-defined]
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_BODY_BYTES:
                return JSONResponse({"detail": f"request body exceeds {MAX_BODY_BYTES} bytes"}, status_code=413)
            chunks.append(chunk)
        body_bytes = b"".join(chunks)
        request._body = body_bytes  # type: ignore[attr-defined]
        sent = False

        async def _replay_receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            return await orig_receive()

        request._receive = _replay_receive  # type: ignore[attr-defined]
    return await call_next(request)


def _require_token(request: Request) -> None:
    expected = (os.environ.get("MIYORI_RETRIEVAL_TOKEN") or "").strip()
    if not expected:
        if (os.environ.get("MIYORI_RETRIEVAL_ALLOW_UNAUTH") or "").strip().lower() in {"1", "true", "yes"}:
            return
        raise HTTPException(503, "MIYORI_RETRIEVAL_TOKEN is not configured")
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if not auth_hdr.lower().startswith("bearer "):
        raise HTTPException(401, "unauthorized")
    got = auth_hdr[7:].strip()
    if not got or not hmac.compare_digest(got.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(401, "unauthorized")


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


@app.post("/v1/embeddings", dependencies=[Depends(_require_token)])
def embeddings(body: EmbedIn) -> dict[str, Any]:
    texts = [body.input] if isinstance(body.input, str) else [str(t) for t in body.input]
    if not texts:
        raise HTTPException(400, "input must not be empty")
    if len(texts) > MAX_BATCH_ITEMS:
        raise HTTPException(413, f"input batch exceeds max {MAX_BATCH_ITEMS} items")
    if any(len(t) > MAX_TEXT_CHARS for t in texts):
        raise HTTPException(413, f"input item exceeds max {MAX_TEXT_CHARS} chars")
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


@app.post("/v1/rerank", dependencies=[Depends(_require_token)])
def rerank(body: RerankIn) -> dict[str, Any]:
    if not body.query.strip():
        raise HTTPException(400, "query must not be empty")
    if len(body.query) > MAX_TEXT_CHARS:
        raise HTTPException(413, f"query exceeds max {MAX_TEXT_CHARS} chars")
    if not body.documents:
        return {"model": body.model or RERANK_MODEL, "results": []}
    if len(body.documents) > MAX_BATCH_ITEMS:
        raise HTTPException(413, f"documents batch exceeds max {MAX_BATCH_ITEMS} items")
    if any(len(d) > MAX_TEXT_CHARS for d in body.documents):
        raise HTTPException(413, f"document exceeds max {MAX_TEXT_CHARS} chars")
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
