"""Tests for Phase 7 hybrid vector+BM25 retrieval, reranking, and SQLite temporal knowledge graph."""
from __future__ import annotations

import importlib
from pathlib import Path

from fastapi.testclient import TestClient


def _setup(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MIYORI_USER", "admin")
    monkeypatch.setenv("MIYORI_PASS", "admin-pass-123")
    monkeypatch.setenv("MIYORI_ROOT", str(tmp_path))
    monkeypatch.setenv("MIYORI_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("MIYORI_SESSIONS_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.setenv("MIYORI_MCP_CONFIG", str(tmp_path / "missing-mcp.json"))
    monkeypatch.setenv("MIYORI_PROVIDERS_FILE", str(tmp_path / "providers.json"))
    monkeypatch.delenv("MIYORI_EMBED_BASE", raising=False)
    monkeypatch.delenv("MIYORI_RERANK_BASE", raising=False)
    monkeypatch.delenv("MIYORI_QDRANT_URL", raising=False)

    from agent import app as agent_app, core, ctx_index, memory_graph, store, tools

    importlib.reload(store)
    importlib.reload(ctx_index)
    importlib.reload(memory_graph)
    importlib.reload(tools)
    importlib.reload(core)
    importlib.reload(agent_app)
    core._mcp_ready = True
    core._mcp_servers = []
    return agent_app, core, ctx_index, memory_graph, store, tools


def _semantic_embed(texts: list[str]) -> list[list[float]]:
    vecs: list[list[float]] = []
    for t in texts:
        low = t.lower()
        # Deliberately map semantic concepts across disjoint lexical terms ("cardiac" <-> "heart").
        if "cardiac" in low or "heart" in low or "myocardial" in low:
            vecs.append([0.99, 0.1, 0.0])
        elif "gpu" in low or "vram" in low:
            vecs.append([0.1, 0.99, 0.0])
        else:
            vecs.append([0.0, 0.1, 0.99])
    return vecs


def test_hybrid_vector_bm25_zero_lexical_overlap_and_rerank_and_isolation(monkeypatch, tmp_path: Path) -> None:
    _app, _core, ctx_index, _mg, _store, _tools = _setup(monkeypatch, tmp_path)

    doc_alice = (
        "--- Page 1 ---\n"
        + ("General system setup notes and background configuration details.\n" * 12)
        + "--- Page 2 ---\n"
        "Line two filler\nLine three filler\nLine four filler\n"
        "# Diagnostics\n"
        "Myocardial function remains steady under load.\n"
    )
    res_a = ctx_index.index_text(
        doc_alice,
        label="clinical.pdf",
        session_id="s1",
        owner="alice",
        embed_fn=_semantic_embed,
    )
    assert res_a["ok"] is True
    assert res_a["embedded"] is True

    # Bob has a separate GPU document
    ctx_index.index_text(
        "GPU memory allocation stays below 21 GiB.",
        label="gpu.md",
        session_id="s2",
        owner="bob",
        embed_fn=_semantic_embed,
    )

    # Query uses "heart health" which has ZERO lexical overlap with "Myocardial function"
    q_res = ctx_index.search(
        "heart health",
        session_id="s1",
        owner="alice",
        embed_fn=_semantic_embed,
    )
    assert q_res["mode"] == "hybrid"
    assert q_res["reranked"] is False
    assert q_res["count"] >= 1
    top = q_res["hits"][0]
    assert "Myocardial function" in top["snippet"]
    assert top["page"] == 2
    assert ":p.2:L" in top["citation"]
    assert all(h["label"] != "gpu.md" for h in q_res["hits"])

    # Mock reranker reorders hits explicitly
    ctx_index.index_text(
        "Unrelated filler alpha beta.",
        label="filler.md",
        session_id="s1",
        owner="alice",
        embed_fn=_semantic_embed,
    )

    def _rerank(_q: str, hits: list[dict]) -> list[float]:
        return [1.0 if h["label"] == "filler.md" else 0.2 for h in hits]

    rr_res = ctx_index.search(
        "heart health",
        session_id="s1",
        owner="alice",
        embed_fn=_semantic_embed,
        rerank_fn=_rerank,
    )
    assert rr_res["reranked"] is True
    assert rr_res["hits"][0]["label"] == "filler.md"

    # Purge removes alice's vectors as well
    purged = ctx_index.purge(owner="alice")
    assert purged >= 2
    after_purge = ctx_index.search("heart health", session_id="s1", owner="alice", embed_fn=_semantic_embed)
    assert after_purge["count"] == 0


def test_temporal_knowledge_graph_superseding_as_of_and_isolation(monkeypatch, tmp_path: Path) -> None:
    agent_app, _core, ctx_index, memory_graph, _store, tools = _setup(monkeypatch, tmp_path)

    f1 = memory_graph.assert_fact(
        "alice",
        "GPU 0",
        "runs_engine",
        "llama.cpp b13004",
        citation="CURRENT-STATE.md:L10-L12",
        valid_from=1000.0,
    )
    assert f1["ok"] is True
    assert f1["superseded_count"] == 0

    f2 = memory_graph.assert_fact(
        "alice",
        "GPU 0",
        "runs_engine",
        "seppia v0.6.4",
        citation="CURRENT-STATE.md:L37-L38",
        valid_from=2000.0,
    )
    assert f2["ok"] is True
    assert f2["superseded_count"] == 1

    at_1500 = memory_graph.query_graph("alice", subject="GPU 0", as_of=1500.0)
    assert at_1500["count"] == 1
    assert at_1500["facts"][0]["object"] == "llama.cpp b13004"

    at_2500 = memory_graph.query_graph("alice", subject="GPU 0", as_of=2500.0)
    assert at_2500["count"] == 1
    assert at_2500["facts"][0]["object"] == "seppia v0.6.4"

    hist = memory_graph.query_graph("alice", subject="GPU 0", include_history=True)
    assert hist["count"] == 2
    old = [f for f in hist["facts"] if f["id"] == f1["id"]][0]
    assert old["superseded_by"] == f2["id"]
    assert old["valid_to"] == 2000.0

    # Tool scoping respects ctx_scope
    tok = ctx_index.set_ctx_scope(session_id="s1", owner="alice")
    try:
        t_add = tools.call("memory_graph_add", {
            "subject": "Miyori",
            "predicate": "context_ceiling",
            "object_value": "524288",
            "citation": "ARCHITECTURE.md:L87-L88",
        })
        assert t_add["ok"] is True
        t_q = tools.call("memory_graph_query", {"query": "524288"})
        assert t_q["count"] == 1
    finally:
        ctx_index.reset_ctx_scope(tok)

    # REST API owner isolation
    hdr = {"X-Miyori-Request": "1"}
    with TestClient(agent_app.app) as admin:
        assert admin.post("/api/auth/login", headers=hdr, json={"username": "admin", "password": "admin-pass-123"}).status_code == 200
        assert admin.post("/api/users", headers=hdr, json={"username": "alice", "password": "alice-pass1"}).status_code == 200
        assert admin.post("/api/users", headers=hdr, json={"username": "bob", "password": "bob-pass-12"}).status_code == 200

    alice = TestClient(agent_app.app)
    bob = TestClient(agent_app.app)
    assert alice.post("/api/auth/login", headers=hdr, json={"username": "alice", "password": "alice-pass1"}).status_code == 200
    assert bob.post("/api/auth/login", headers=hdr, json={"username": "bob", "password": "bob-pass-12"}).status_code == 200

    r_bob_get = bob.get("/api/memory/graph?q=seppia")
    assert r_bob_get.status_code == 200
    assert r_bob_get.json()["count"] == 0
    assert bob.delete(f"/api/memory/graph/facts/{f2['id']}", headers=hdr).status_code == 404

    r_alice_get = alice.get("/api/memory/graph?q=seppia")
    assert r_alice_get.status_code == 200
    assert r_alice_get.json()["count"] == 1
    assert alice.delete(f"/api/memory/graph/facts/{f2['id']}", headers=hdr).status_code == 200
