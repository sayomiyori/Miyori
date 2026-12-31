"""U-3 tests: Qdrant REST backend in ctx_index, local retrieval server, and compose security."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

from agent import ctx_index, store as agent_store

HERE = Path(__file__).resolve().parent.parent


def test_qdrant_upsert_search_rerank_and_purge(tmp_path: Path, monkeypatch) -> None:
    import httpx

    monkeypatch.setattr(agent_store, "DB", tmp_path / "u3.db")
    monkeypatch.setenv("MIYORI_QDRANT_URL", "http://127.0.0.1:6333")
    monkeypatch.setenv("MIYORI_QDRANT_COLLECTION", "miyori_ctx_test")

    collections: set[str] = set()
    points: dict[str, dict] = {}
    recorded_filters: list[dict] = []

    class _Resp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, **_kwargs):
            col = url.rsplit("/", 1)[-1]
            return _Resp(200 if col in collections else 404, {})

        def put(self, url, json=None, **_kwargs):
            if url.endswith("/miyori_ctx_test"):
                collections.add("miyori_ctx_test")
                return _Resp(200, {"result": True})
            for pt in (json or {}).get("points") or []:
                points[pt["id"]] = pt
            return _Resp(200, {"status": "ok"})

        def post(self, url, json=None, **_kwargs):
            if url.endswith("/points/search"):
                q_filter = (json or {}).get("filter") or {}
                recorded_filters.append(q_filter)
                q_vec = (json or {}).get("vector") or []
                hits = []
                for pid, pt in points.items():
                    pl = pt["payload"]
                    if not _match_filter(pl, q_filter):
                        continue
                    score = sum(a * b for a, b in zip(q_vec, pt["vector"]))
                    hits.append({"id": pid, "score": score, "payload": pl})
                hits.sort(key=lambda x: x["score"], reverse=True)
                return _Resp(200, {"result": hits[: int((json or {}).get("limit") or 5)]})
            if "/points/delete" in url:
                q_filter = (json or {}).get("filter") or {}
                to_del = [pid for pid, pt in points.items() if _match_filter(pt["payload"], q_filter)]
                for pid in to_del:
                    points.pop(pid, None)
                return _Resp(200, {"status": "ok"})
            return _Resp(404, {})

    def _match_filter(pl: dict, flt: dict) -> bool:
        for cond in flt.get("must") or []:
            if "key" in cond:
                if pl.get(cond["key"]) != cond["match"]["value"]:
                    return False
            elif "should" in cond:
                if not any(pl.get(s["key"]) == s["match"]["value"] for s in cond["should"]):
                    return False
        return True

    monkeypatch.setattr(httpx, "Client", _FakeClient)

    def fake_embed(texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            low = t.lower()
            if "budget" in low or "expenditure" in low:
                out.append([1.0, 0.0, 0.0])
            else:
                out.append([0.0, 1.0, 0.0])
        return out

    idx_a = ctx_index.index_text(
        "--- Page 1 ---\nIntro page.\n\n--- Page 2 ---\nAnnual expenditure limit is 900k.",
        label="finance.pdf",
        session_id="s_a",
        owner="alice",
        embed_fn=fake_embed,
    )
    assert idx_a["qdrant_upserted"] is True
    assert len(points) == 2

    ctx_index.index_text(
        "--- Page 1 ---\nBob private expenditure secret.",
        label="bob.pdf",
        session_id="s_b",
        owner="bob",
        embed_fn=fake_embed,
    )

    # Zero keyword overlap ("budget" vs "expenditure") solved by Qdrant + owner isolation
    res = ctx_index.search(
        "budget",
        session_id="s_a",
        owner="alice",
        embed_fn=fake_embed,
        rerank_fn=lambda _q, hits: [0.95 if "900k" in h["snippet"] else 0.1 for h in hits],
    )
    assert res["ok"] is True
    assert res["mode"] == "hybrid"
    assert res["vector_backend"] == "qdrant"
    assert res["reranked"] is True
    assert res["hits"]
    assert ":p.2:" in res["hits"][0]["citation"]
    assert all("Bob private" not in h["snippet"] for h in res["hits"])
    assert recorded_filters

    st = ctx_index.stats(session_id="s_a", owner="alice")
    assert st["qdrant_configured"] is True

    purged = ctx_index.purge(owner="alice", session_id="s_a")
    assert purged == 1
    assert all(pt["payload"]["owner"] != "alice" for pt in points.values())


def test_retrieval_server_endpoints_and_compose(monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("miyori_retrieval_server", HERE / "config/retrieval/server.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class _FakeEmbedder:
        def embed(self, texts):
            return [[0.1, 0.2, 0.3] for _ in texts]

    class _FakeReranker:
        def rerank(self, _query, docs):
            return [0.2 * (i + 1) for i in range(len(docs))]

    monkeypatch.setenv("MIYORI_RETRIEVAL_ALLOW_UNAUTH", "1")
    monkeypatch.setattr(mod, "_get_embedder", lambda: _FakeEmbedder())
    monkeypatch.setattr(mod, "_get_reranker", lambda: _FakeReranker())

    client = TestClient(mod.app)
    hz = client.get("/healthz")
    assert hz.status_code == 200 and hz.json()["device"] == "cpu"

    emb = client.post("/v1/embeddings", json={"input": ["hello", "world"]})
    assert emb.status_code == 200
    assert len(emb.json()["data"]) == 2

    rr = client.post("/v1/rerank", json={"query": "q", "documents": ["doc0", "doc1"], "top_n": 2})
    assert rr.status_code == 200
    assert rr.json()["results"][0]["index"] == 1

    compose_txt = (HERE / "config/retrieval/docker-compose.yml").read_text(encoding="utf-8")
    assert "127.0.0.1:6333:6333" in compose_txt
    assert "127.0.0.1:9110:9110" in compose_txt
    assert "CUDA_VISIBLE_DEVICES: ''" in compose_txt
