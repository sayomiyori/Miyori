# ADR-0011 — Lean Miyori-Native Closures for Phases 2, 3, 6, and 7

- Date: 2026-12-15
- Status: accepted
- Supersedes: heavy daemon mandates in `ADR-0008` (external Temporal server, external ToolHive binary, mandatory Qdrant/Cognee/Langfuse services)
- Keeps: `ADR-0002` (512K context default), `ADR-0003` (no proxy on direct path), `ADR-0006` (one model id), `ADR-0009` (Streamable-HTTP MCP, `GPU 0` Vision, `GPU 1` exclusion), `ADR-0010` (settled FastAPI + Miyori Studio PWA stack)

## Context

By 2026-12-15, `sayomiyori/Miyori` had closed Phases 0, 1, 4, 5, and 10, while Phases 2, 3, 6, and 7 remained partially open because `ADR-0008` named heavy external services (`Temporal`, `ToolHive`, `Qdrant`/`Cognee`, `Langfuse`) that were neither installed on the reference installation nor justified for a single-host 3× RTX 3090 self-hosted deployment.

## Decision

Close the remaining Phase 2, 3, 6, and 7 engineering tails using lean, zero-extra-daemon Miyori-native implementations that fulfill the exact safety, durability, and retrieval exit criteria:

1. **Phase 2 (Durable Workflows & Bounded Concurrency):** `agent/workflows.py` adds SQLite WAL `workflows` + `workflow_steps` checkpointing, crash recovery (`recover_interrupted_workflows()`), step-skipping `resume_workflow()`, and `BoundedSubagentPool` (`MIYORI_MAX_SUBAGENTS`) guarding `_run_subagent_loop` instead of running a Temporal cluster.
2. **Phase 3 (MCP Sandboxing & Git Skills Versioning):** `config/mcp/docker-compose.yml` hardens all 6 sidecars with `read_only: true`, `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, bounded `tmpfs` (`nosuid`/`noexec`), loopback port binds, and workspace root/symlink containment in `miyori_mcp/common.py`; `agent/skills.py` and `bin/miyori-skills.py` provide local git commit history, rollback, and `git subtree` skill-pack management (`MIYORI_SKILLS_GIT`).
3. **Phase 4 (Observability):** Prometheus (`:9091`), Jaeger OTLP (`:4318/:16686`), Grafana (`:3001`), W3C `traceparent`, redacted `MIYORI_TURN_LOG`, and `>3%` decode regression alerts close Phase 4; `Langfuse` remains explicitly optional/deferred rather than a required service.
4. **Phase 6 (Typed MCP Apps Widgets):** `agent/mcp.py` (`validate_mcp_widget`, `extract_mcp_widgets`) and `web/src/components/McpWidgetRenderer.tsx` render declarative `metrics`, `kv`, `table`, `status`, and `list` widgets inline in `ChatView.tsx` while strictly rejecting HTML, `<script>`, event handlers, and unsafe URIs.
5. **Phase 7 (Hybrid Retrieval & Temporal Knowledge Graph):** `agent/ctx_index.py` adds sibling table `ctx_chunk_vec` with RRF fusion (BM25 + OpenAI-compatible embeddings + optional reranker) preserving `<label>:p.<page>:L<start>-L<end>` citations without altering `ctx_fts`; `agent/memory_graph.py` adds bi-temporal SQLite tables `kg_entities` and `kg_facts` (`valid_from`, `valid_to`, `superseded_by`, `as_of`, owner-isolated tools and `/api/memory/graph*` endpoints).

## Consequences

- Phases 0, 1, 2, 3, 4, 5, 6, 7, and 10 are complete with zero new always-on background daemons or `constraints.txt` dependencies.
- **Phase 8 (Documents: MinerU / PaddleOCR / Docling)** and **Phase 9 (Voice: Pipecat / Qwen3-ASR / TTS)** remain cleanly open for dedicated future sprints.
- External `Temporal`, `ToolHive`, `Qdrant`, or `Langfuse` can still be layered behind the existing interfaces if multi-node scale later demands them.
