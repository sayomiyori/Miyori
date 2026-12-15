<div align="center">

<img src="assets/hero-banner.svg" alt="Miyori — Self-Hosted Local AI Agent Workspace on 1x RTX 3090" width="100%" />

<p>
  <a href="README.md"><img src="https://img.shields.io/badge/Lang-English%20(Active)-2563EB?style=for-the-badge&labelColor=0B152B" alt="English" /></a>
  <a href="README.ru.md"><img src="https://img.shields.io/badge/Язык-Русский-0B152B?style=for-the-badge&labelColor=0F2042" alt="Русский" /></a>
  <a href="ARCHITECTURE.md"><img src="https://img.shields.io/badge/Architecture-Specs-1E40AF?style=for-the-badge&labelColor=0B152B" alt="Architecture" /></a>
  <a href="CURRENT-STATE.md"><img src="https://img.shields.io/badge/Current%20State-Live-1D4ED8?style=for-the-badge&labelColor=0B152B" alt="Current State" /></a>
  <a href="docs/decisions/ADR-0009-streamable-http-mcp-and-single-gpu-vision.md"><img src="https://img.shields.io/badge/ADR--0009-MCP%20%2B%20Vision-0284C7?style=for-the-badge&labelColor=0B152B" alt="ADR-0009" /></a>
  <a href="https://github.com/sayomiyori/qwen4-35b-a3b-lab"><img src="https://img.shields.io/badge/Repo-qwen4--35b--a3b--lab-0369A1?style=for-the-badge&logo=github&labelColor=0B152B" alt="qwen4-35b-a3b-lab" /></a>
  <a href="https://github.com/sayomiyori/rtx3090-videogen-lab"><img src="https://img.shields.io/badge/Repo-rtx3090--videogen--lab-0369A1?style=for-the-badge&logo=github&labelColor=0B152B" alt="rtx3090-videogen-lab" /></a>
  <a href="https://github.com/sayomiyori/3x3090-ai-lab"><img src="https://img.shields.io/badge/Repo-3x3090--ai--lab-0369A1?style=for-the-badge&logo=github&labelColor=0B152B" alt="3x3090-ai-lab" /></a>
</p>

<p>
  <img src="https://img.shields.io/badge/Engine-seppia%20cu135%20(680.0%20t%2Fs%20512K)-1D4ED8?style=flat-square&labelColor=0B152B" alt="Engine seppia cu135 680.0 tok/s" />
  <img src="https://img.shields.io/badge/Context-512K%20Default%20%7C%201M%20seal2-2563EB?style=flat-square&labelColor=0B152B" alt="Context 512K default / 1M opt-in" />
  <img src="https://img.shields.io/badge/MCP-stdio%20%2B%20Streamable--HTTP-0284C7?style=flat-square&labelColor=0B152B" alt="MCP stdio and Streamable-HTTP" />
  <img src="https://img.shields.io/badge/Tests-240%20Win%20Pass%20(244%20Total)-0EA5E9?style=flat-square&labelColor=0B152B" alt="240 Win tests pass" />
  <img src="https://img.shields.io/badge/License-Apache--2.0-1E40AF?style=flat-square&labelColor=0B152B" alt="Apache-2.0 License" />
</p>

<p>
  <a href="assets/dashboard/badge-decode.svg"><img src="assets/dashboard/badge-decode.svg" alt="680.0 tok/s single-GPU 512K decode on seppia cu135 (691.2 int8, 807.2 hybrid)" width="260" /></a>
  <a href="assets/dashboard/badge-context.svg"><img src="assets/dashboard/badge-context.svg" alt="512K / 1M zero silent truncation policy" width="260" /></a>
  <a href="assets/dashboard/badge-vision.svg"><img src="assets/dashboard/badge-vision.svg" alt="+0 MiB VRAM single-GPU native Vision via seppia --vision" width="260" /></a>
</p>

<p>
  <a href="assets/dashboard/badge-mcp.svg"><img src="assets/dashboard/badge-mcp.svg" alt="0.46 ms Streamable-HTTP MCP with TCP_NODELAY vs 0.044 ms stdio" width="260" /></a>
  <a href="assets/dashboard/badge-browser.svg"><img src="assets/dashboard/badge-browser.svg" alt="~940 tokens schema for Obscura --slim browser" width="260" /></a>
  <a href="assets/dashboard/badge-tests.svg"><img src="assets/dashboard/badge-tests.svg" alt="240/244 cross-platform tests verified on Windows" width="260" /></a>
</p>

<p>
  <a href="#architecture"><img src="https://img.shields.io/badge/Architecture-0F2042?style=for-the-badge" alt="Architecture" /></a>
  <a href="#benchmarks"><img src="https://img.shields.io/badge/Benchmarks-102956?style=for-the-badge" alt="Benchmarks" /></a>
  <a href="#gpu-topology"><img src="https://img.shields.io/badge/GPU%20Topology-1E3A8A?style=for-the-badge" alt="GPU Topology" /></a>
  <a href="#what-is-in-the-box"><img src="https://img.shields.io/badge/Components-1D4ED8?style=for-the-badge" alt="Components" /></a>
  <a href="#context-policy"><img src="https://img.shields.io/badge/Context%20Policy-2563EB?style=for-the-badge" alt="Context Policy" /></a>
  <a href="#quick-start"><img src="https://img.shields.io/badge/Quick%20Start-0284C7?style=for-the-badge" alt="Quick Start" /></a>
  <a href="#security-model"><img src="https://img.shields.io/badge/Security-0369A1?style=for-the-badge" alt="Security" /></a>
  <a href="#documentation"><img src="https://img.shields.io/badge/Docs-0B152B?style=for-the-badge" alt="Docs" /></a>
</p>

</div>

---

**A self-hosted agent workspace for your own hardware.** One lean FastAPI agent loop, a GPU-aware model switchboard, a single HTTP gateway, and a dual-transport MCP layer (`stdio` + persistent `Streamable-HTTP`) — running locally behind HTTP Basic / Bearer auth without cloud lock-in or inference overhead.

Miyori is built around a strict engineering rule: **keep the fast path clean**. `Qwen4-35B-A3B` (`seppia v0.6.4`) runs on a single RTX 3090 with a **512K** working context (`seal2`), zero silent truncation, native Host-RAM Vision (`--vision`), and minimal prompt bloat so agent turns keep interactive speed.

---

## <a id="architecture"></a><img src="assets/icons/architecture.svg" width="22" align="absmiddle" /> Architecture

```mermaid
flowchart LR
    classDef edge fill:#0B152B,stroke:#38BDF8,stroke-width:1.5px,color:#F0F6FF;
    classDef core fill:#0F2042,stroke:#3B82F6,stroke-width:1.5px,color:#F0F6FF;
    classDef gpu0 fill:#102956,stroke:#38BDF8,stroke-width:2px,color:#F0F6FF;
    classDef isolated fill:#081124,stroke:#335382,stroke-dasharray:5 3,stroke-width:1.2px,color:#89A7CF;
    classDef media fill:#0D1B38,stroke:#2563EB,stroke-width:1.5px,color:#DCE9FA;
    classDef mcp fill:#0B1833,stroke:#1D4ED8,stroke-width:1.5px,color:#DCE9FA;

    Client["Browser / Mobile PWA<br/>OpenAI API Client"] -->|"Basic / Bearer<br/>X-Miyori-Request"| GW["Gateway :8775<br/>Path Routing + Connection: close"]

    GW -->|"/agent/*"| Agent["Agent Daemon :9444<br/>Loop · Tools · Sessions · Vision Pass-Through"]
    GW -->|"/hub/*"| Hub["Model Hub :9443<br/>Board · Benchmarks · Tests"]
    GW -->|"/"| UI["Miyori Studio PWA :8080<br/>or agent/ui.html fallback"]

    Agent -->|"SSE / Chat Completions<br/>enable_thinking=false"| GPU0["GPU 0: seppia v0.6.4<br/>Qwen4-35B-A3B 512K seal2<br/>+ Host-RAM --vision (Port 8003)"]
    Hub -.->|"switchboard<br/>start / stop / check"| GPU0

    Agent -->|"Streamable-HTTP<br/>TCP_NODELAY · 2025-06-18"| Obscura["Obscura --slim :9100<br/>9 tools (~940 tok)"]
    Agent -->|"Streamable-HTTP<br/>127.0.0.1:9101..9105"| Fleet["FastMCP Sidecars<br/>Docs · Comfy · 1C · Media · Shell"]
    Agent -->|"stdio / future 1C"| StdioMCP["stdio MCP Servers<br/>1C · Local Tools"]

    Agent -.->|"Media Router API"| GPU2["GPU 2: Media Router :8180<br/>Flux2 · Minimax · Pulse2x · ComfyUI :8199"]
    SiteAI["GPU 1: Website AI Assistant<br/>UNTOUCHED & UNDECLARED"]:::isolated

    class Client,GW edge;
    class Agent,Hub,UI core;
    class GPU0 gpu0;
    class GPU2 media;
    class Obscura,Fleet,StdioMCP mcp;
```

---

## <a id="benchmarks"></a><img src="assets/icons/chart.svg" width="22" align="absmiddle" /> Measured Benchmarks

Every chart below reflects real measured numbers from `hardpro-llm` (`benchmarks/0.2/`, [`sayomiyori/qwen4-35b-a3b-lab`](https://github.com/sayomiyori/qwen4-35b-a3b-lab), and [`sayomiyori/rtx3090-videogen-lab`](https://github.com/sayomiyori/rtx3090-videogen-lab)). Lab peak figures (`seppia main cu135`: **691.2 tok/s** `int8` 262K, **680.0 tok/s** `seal2` 512K, **807.2 tok/s** `--drafter hybrid`) are noted alongside the live `hardpro-llm` `GPU 0` service (`seppia v0.6.4`, `644.6 tok/s` baseline). Unverified configurations are never claimed as active capabilities.

### 1. Why `seppia` is the Engine of Record on `GPU 0`

<p align="center">
  <a href="assets/dashboard/chart-single-gpu-engines.svg"><img src="assets/dashboard/chart-single-gpu-engines.svg" alt="Bar chart: 1x RTX 3090 decode throughput across seppia main cu135 (691.2/680.0), SC117 (652.8), QEngine 2.2.0 B/A-KF, Strata, llama.cpp, and Maya" width="100%" /></a>
</p>

### 2. Agent Overhead & Prompt Tuning (`T-1.5` & `T-1.9`)

<p align="center">
  <a href="assets/dashboard/chart-ab-overhead.svg"><img src="assets/dashboard/chart-ab-overhead.svg" alt="Benchmark T-1.5: Raw seppia vs Pre-T-1.9 vs Post-T-1.9 and Obscura --slim" width="100%" /></a>
</p>

| Scenario | Mode | TTFT med | Engine Prefill | Engine Decode | Prompt tok | VRAM (`GPU 0`) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **A: Raw `seppia` (`512K seal2`)** | cold / warm | **82.0** / **37.9 ms** | 0.038 / 0.000 s | **638.8** / **662.1 tok/s** | 81 | 20,225 MiB |
| **B₀: Agent pre-T-1.9 (60 skills)** | cold / warm | 2,091.4 / 343.9 ms | 1.710 / 0.001 s | 473.1 / 534.6 tok/s | 13,854 | 20,218 MiB |
| **B₁: Agent post-T-1.9 (`0 MCP`)** | cold / warm | **733.9** / **289.4 ms** | **0.350 s** | **653.8 tok/s** | **2,588 (−81.3%)** | 20,225–20,341 MiB |
| **C₁: Agent post-T-1.9 + `Obscura --slim`** | cold / warm | **723.3** / **300.7 ms** | **0.428 s** | **619.0 tok/s** | **3,562 (+974 tok)** | 20,225–20,341 MiB |

> **Verified `T-1.9` result (`benchmarks/0.2/t19-after-ab.md`):** compacting the 66-skill workspace prompt (`MIYORI_SKILL_PROMPT_LIMIT=30`, `100 chars`), enforcing `enable_thinking=false`, and using `Obscura --slim` (`9` tools, `+974 tok` vs `11–14K` for Playwright) cut turn-1 tokens by **74–81%** and cold TTFT by **2.85×**, while restoring engine decode from **473.1** to **653.8 tok/s**.

### 3. MCP Transport Latency (`T-1.6`)

<p align="center">
  <a href="assets/dashboard/chart-mcp-transport.svg"><img src="assets/dashboard/chart-mcp-transport.svg" alt="Benchmark T-1.6: stdio 0.044 ms vs Streamable-HTTP TCP_NODELAY 0.462 ms vs Nagle 42 ms" width="100%" /></a>
</p>

Both `stdio` (**0.044 ms** median) and persistent `Streamable-HTTP` with `TCP_NODELAY=1` (**0.462 ms** median) are sub-millisecond next to a 300–2,000 ms model turn — whereas a naive HTTP client without `TCP_NODELAY` hits a **42 ms** Nagle/delayed-ACK penalty.

---

## <a id="gpu-topology"></a><img src="assets/icons/gpu.svg" width="22" align="absmiddle" /> Strict 3-GPU Topology (`ADR-0009`)

On `3× RTX 3090` (`hardpro-llm`), Miyori enforces strict card isolation via `CUDA_VISIBLE_DEVICES` and catalog policy (`config/miyori/profiles.json`):

| Card | Owner | Engine / Role | Memory Strategy | Isolation Rule |
| :--- | :--- | :--- | :--- | :--- |
| **GPU 0** | **Miyori Agent Brain** | `seppia v0.6.4 cu134` (`qwen4-35b-a3b`, 512K default / 1M opt-in) | Weights + `DFlash2` + `kv=seal2` in VRAM; `--embed-host` & `--vision` (`BF16`, `861 MiB`) in **Pinned Host RAM (`+0 MiB` permanent VRAM)** | Exclusive agent card; `512K` & `1M` profiles share GPU 0 cleanly |
| **GPU 1** | **Website AI Assistant** | External production service | Managed outside Miyori | **NEVER declared, touched, queried, or evicted by Miyori** |
| **GPU 2** | **Content Generator** | Unified `media_router` (`:8180`, `health_path: /health`, orchestrating `ed-server` `FLUX.2-Klein` **2.51 s / 2.64 s**, `tela v0.5.20` `MiniMax-H3` **40.11 s** `5.83×`, `PULSE 2x` **0.10 s** / `RelayVSR` **4.38 s**, `Wan 2.2 A14B` **44.66 s** `7.78×` via `ComfyUI :8199`; `variants: 1..4`) | Declared `external` with `{default: 0, max: 0}` non-LLM context | Exposed on `/hub/` & Studio Create view (`rtx3090-videogen-lab`); never evicted as an LLM |

---

## <a id="what-is-in-the-box"></a><img src="assets/icons/layers.svg" width="22" align="absmiddle" /> What Is in the Box

| Component | Purpose |
| :--- | :--- |
| [`agent/`](agent/) | FastAPI loop: durable SQLite `turns` + `workflows.py` (`BoundedSubagentPool`) & cooperative cancellation (`T-2.1`/`T-2.2`), interactive approvals (`permission_mode="ask"`, `T-3.1`), Orchestrator & Auto-Review modes, office preview (`office_preview.py`), streaming `reasoning_delta`, per-user cookie auth & strict tenant/media isolation, `AuthRateLimiter`, outbound HTTP long-poll Device Agent (`devices.py`, `T-5.1`), W3C `traceparent` + OTLP/JSONL spans (`observability.py`, `T-4.1`), hybrid vector+BM25 Context Vault (`ctx_index.py`) & Temporal Knowledge Graph (`memory_graph.py`), live telemetry + Prometheus `/metrics`, OpenCode/cloud API presets (`providers.py`), two-tier auto-compaction, git/subtree-versioned `SKILL.md` CRUD, `stdio` + `Streamable-HTTP` MCP client with circuit breaker, `health_probe()`, redacted call log (`T-3.2`), and validated declarative MCP Apps widgets |
| [`web/`](web/) | **Miyori Studio** mobile-first PWA (Next.js 15 + `@assistant-ui/react` + Tailwind v4, tokens in [DESIGN.md](DESIGN.md)): Orchestrator / Auto-Review mode switch, `HoloProgressBar` 3D particle orb, inline chat media + `OfficePreview` + resizable `ArtifactDrawer`, declarative `McpWidgetRenderer`, `ModelPicker` subgroups, white-label `BrandProvider`, 10-section Settings Center (including MCP Health & Review selector), **Rudex Studio**, **GPU 2 Media Router Studio** (`variants: 1..4`), **ApprovalDialog**, **MemoryView** category filters, **Recharts** & **Mermaid**, **TelemetryHud** + `/?view=telemetry`, `206` video streaming |
| [`models/`](models/) | Cross-platform switchboard (`seppia`, `vllm`, `llama.cpp`, `external`, `systemd_unit` support): GPU pinning, port conflict checks, `512K` context budget enforcement, process-identity-safe `stop()` |
| [`hub/`](hub/) | Live model board, GPU telemetry cards, schema-versioned SQLite benchmark history, automated model test panel |
| [`gateway/`](gateway/) | Single TCP entry point (`:8775`) routing `/hub`, `/agent`, `/grafana`, and `/` with `Connection: close` isolation, sanitized `X-Forwarded-For` propagation, and WebSocket pass-through |
| [`traceproxy/`](traceproxy/) | Optional SSE tap reporting real `tok/s`, TTFT, prefill, and token counts |
| [`bin/`](bin/) | `miyori-model.py`, `miyori-bench.py` (`T-4.2`), `miyori-device.py` (outbound `--root`-sandboxed device agent, `T-5.1`), `miyori-skills.py` (git/subtree history & rollback), and `sync-mcp.sh` |
| [`config/mcp/`](config/mcp/) | Hardened (`read_only`, `cap_drop: ALL`, `no-new-privileges`, `tmpfs`) loopback-bound (`127.0.0.1`) Docker Compose stack for digest-pinned `Obscura --slim` (`:9100`) and FastMCP fleet; plus `config/observability/` (Prometheus `:9091`, Jaeger `:4318/:16686`, Grafana `:3001`) |

**Built-in agent tools:** `shell`, `read_file`, `write_file`, `edit_file`, `list_dir`, `grep`, `http_fetch` (with SSRF destination pinning), `web_search`, `model_list`, `gpu_status`, `skill_list`, `skill_read`, `ctx_search` (hybrid BM25 + optional vector/reranker with page/line citations), `ctx_index`, `ctx_stats`, `memory_graph_add`, `memory_graph_query`, `device_exec`, `ask_model` (`review` / `api:*`), `delegate_to_local_agent`, plus any MCP tool exposed as `mcp__<server>__<tool>` (with binary `type: "image"` saved to `workspace/media/` and validated declarative MCP widgets rendered inline).

---

## <a id="context-policy"></a><img src="assets/icons/speed.svg" width="22" align="absmiddle" /> Context Policy (`512K`)

The platform baseline is **524,288 tokens** (`512K`):

```jsonc
"context": { "default": 524288, "max": 524288 }
```

- Requests that exceed `max` are rejected explicitly with `context_exceeds_model_limit` — **never silently truncated or summarized without telling the caller**.
- Long-horizon sessions enable opt-outable **Two-Tier Non-Silent Auto-Compression** above `MIYORI_AUTO_COMPACT_THRESHOLD` (`0.85` of `max`, keeping static index-0 system prompt intact for `seppia` KV prefix cache):
  - **Tier 1 (Zero-LLM Observation Masking):** masks bulky stale tool outputs older than the recent tail (`>= 1,200` chars) with zero extra model calls.
  - **SQLite FTS5 BM25 Context Vault (`agent/ctx_index.py`, clean-room design inspired by [`mksglu/context-mode`](https://github.com/mksglu/context-mode)):** bulky tool outputs (`>= 4,096` chars indexed losslessly; `> 16,000` chars externalized with head + tail + `source_id` pointer) and indexed workspace files (`ctx_index`) stay queryable via `ctx_search` (`bm25` ranking, per-user owner isolated) instead of flooding prompt history.
  - **Tier 2 (Structured Handoff + Durable Memory):** summarizes older turns in 5 fixed sections, archives full pre-compaction messages in `compaction_snapshots`, extracts deduplicated durable facts into explicit `memories`, and emits a visible `compacted` event to the UI.
- `1M` (`qwen4-35b-a3b-1m`) is opt-in only and pinned to `kv_quant: "seal2"` (lab tests proved `1M` on `int8` KV crashes during generation, whereas `seal2` passes 2/2 needles at `974K`).

---

## <a id="quick-start"></a><img src="assets/icons/terminal.svg" width="22" align="absmiddle" /> Quick Start

```bash
git clone https://github.com/sayomiyori/Miyori.git
cd Miyori
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]" -c constraints.txt

cp examples/miyori.env.example config/miyori/miyori.env
# set MIYORI_USER, MIYORI_PASS, and binary/model paths
cp examples/mcp.example.json agent/mcp.json     # or run ./bin/sync-mcp.sh

# Check catalog & card isolation before booting engines:
MIYORI_MODELS_FILE=config/miyori/profiles.json ./bin/miyori-model.py check

# Start core services (or install examples/systemd/ on Linux):
python -m uvicorn agent.app:app --host 127.0.0.1 --port 9444
python -m uvicorn hub.app:app   --host 127.0.0.1 --port 9443
cd web && npm install && npm run build && npm run start -- -H 127.0.0.1 -p 8080
python gateway/gateway.py                      # 127.0.0.1:8775 -> :8080 / :9444 / :9443
```

---

## <a id="security-model"></a><img src="assets/icons/shield.svg" width="22" align="absmiddle" /> Security Model

- **CSRF, Origin & Auth Rate Limit (`agent/security.py`):** every Basic-authenticated state-changing request (`POST` / `DELETE`) requires `X-Miyori-Request: 1` and validates `Origin`; sliding-window `AuthRateLimiter` protects login, Basic, Bearer, and Prometheus endpoints with sanitized loopback `X-Forwarded-For` attribution.
- **Member RBAC & Per-Tenant Media/Workspace Isolation (`agent/app.py`, `agent/mcp.py`, `comfy_srv.py`):** non-admin members are blocked from global skills/providers/orchestrator/switchboard/remote-SSH controls and restricted to sandboxed directories and private `users/<user>/media/` galleries.
- **Interactive Tool Approvals (`permission_mode="ask"`, `T-3.1`):** high-risk calls (`shell`, destructive ops, MCP tools) pause for explicit Allow/Deny decisions with secret-redacted argument previews.
- **SSRF Pinning (`http_fetch`):** DNS resolution refuses loopback, private, link-local, reserved, and multicast targets, re-checks every redirect, and pins the validated socket IP while preserving TLS SNI.
- **Process Identity Guard (`models/registry.py`):** `stop()` records process start time and refuses to signal a reused PID; Windows uses `taskkill` + `FILETIME` (never `os.kill(pid, 0)`).
- **Loopback Container Binding (`config/mcp/docker-compose.yml`):** every Docker sidecar port binds strictly to `127.0.0.1` so Docker's `PREROUTING` NAT rules never bypass host `ufw` firewalls.
- Read [SECURITY.md](SECURITY.md) before exposing the gateway behind TLS.

---

## <a id="documentation"></a><img src="assets/icons/docs.svg" width="22" align="absmiddle" /> Documentation & Rig Overlay

<details>
<summary><strong>Full documentation map & rig overlay details</strong></summary>

- **Architecture & Decisions:** [ARCHITECTURE.md](ARCHITECTURE.md) · [DECISIONS.md](DECISIONS.md) · [ADR-0010 (Settled Stack & Source of Truth)](docs/decisions/ADR-0010-settled-stack-and-source-of-truth.md) · [ADR-0009 (Single-GPU Vision & Streamable-HTTP MCP)](docs/decisions/ADR-0009-streamable-http-mcp-and-single-gpu-vision.md) · [ADR-0002 (512K Context)](docs/decisions/ADR-0002-context-512k.md)
- **State & Roadmap:** [CURRENT-STATE.md](CURRENT-STATE.md) · [TASK-QUEUE.md](TASK-QUEUE.md) · [ROADMAP.md](ROADMAP.md) · [PROJECT-MAP.md](PROJECT-MAP.md)
- **Engineering & Operations:** [DEVELOPMENT.md](DEVELOPMENT.md) · [DESIGN.md](DESIGN.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [docs/00-STACK.md](docs/00-STACK.md) · [docs/07-RIG.md](docs/07-RIG.md) · [docs/08-PWA-UI-SPEC.md](docs/08-PWA-UI-SPEC.md)
- **Rig Overlay:** `config/`, `experiments/`, `docs/00-STACK.md`, `docs/05-THINKING.md`, `docs/06-ONEC-RELAY.md`, and `docs/07-RIG.md` wire `seppia` (`GPU 0`), `ComfyUI` (`GPU 2`), `Obscura --slim` + FastMCP sidecars, and upcoming `1C:Enterprise` MCP integration cleanly into the gateway without adding proxies on the inference path.

</details>

---

## License

[Apache License 2.0](LICENSE) — free for commercial and non-commercial use, modification, redistribution, and service operation without copyleft source disclosure. See [NOTICE](NOTICE) for third-party dependency attributions.
