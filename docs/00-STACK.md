# 00 — STACK DECISION (2026-12-10)

> **Historical snapshot — partially superseded by `ADR-0008`, `ADR-0009`, and `ADR-0010` (2026-12-13).**
> LibreChat (`ADR-0005`), `Qwen3.8-27B` vision on `:8083`, and the older `AGENTS` / `models` assumptions below have been replaced by Miyori Studio PWA (`web/`), `agent/` FastAPI loop, native `seppia --vision` on `GPU 0`, and `Streamable-HTTP` MCP (`Obscura --slim` + FastMCP). See [PROJECT-MAP.md](../PROJECT-MAP.md), [CURRENT-STATE.md](../CURRENT-STATE.md), and [ADR-0010](decisions/ADR-0010-settled-stack-and-source-of-truth.md) for current truth.

> **Narrowed on 2026-12-11 by ADR-0005.** LibreChat stays as the front-end; the
> orchestrator row below is no longer LibreChat's `agents` endpoint — the loop is
> Miyori's own agent. The comparison, the evidence and the measured badge stand; the
> slot table's second row is history, kept so the reasoning is still readable.

Badge and evidence for this decision come from the `last30days` run appended at the bottom.
Facts marked **[measured]** were read from the live GitHub API on 2026-12-10; facts marked
**[docs]** were read from the vendor's own documentation the same day. Nothing in this file
is recalled from memory.

## The four picks

| Slot | Pick | Why it wins here |
|---|---|---|
| Front-end | **LibreChat** | one custom endpoint, one model id (ADR-0005, ADR-0006); no loop, no tools, no second policy |
| Loop / orchestrator | **Miyori agent** (`agent/`) | tools, MCP, context policy, session store — and now the routing for review and vision (`ask_model`) |
| Engine | **seppia v0.6.4 cu134** | qwen4-35b-a3b at 512K: 640.9 tok/s short code, 541.2 on the 10.8K B-tree, 7,688 tok/s prefill at 100K (`qwen4-35b-a3b-lab`) |
| Model router | **LiteLLM** | only for API models (the review lane); never on the local direct path |
| Tool transport | **MCP, persistent, HTTP sidecars** | one long-lived process per server; no per-call spawn cost |
| Vision | **Qwen3.8-27B + mmproj** (llama.cpp, 8083) | the projector is already on the box; a capability of the agent, not a menu entry |

The earlier row for this slot — LibreChat's `agents` endpoint as orchestrator — is
superseded: it put tool policy inside a third-party UI. ADR-0005 moved the loop into
Miyori, ADR-0006 collapsed the menu to one model id.

Open WebUI was the other finalist and is rejected on one number: it has more stars and a
prettier mobile story, but subagents are not a product feature there, and this rig needs
`qwen4 → subagents` to be a first-class path, not a pipeline the operator writes.

## Evidence

**[measured]** LibreChat repo description, read live: *"Features Agents, Subagents, MCP,
Skills, Artifacts, Code Interpreter, Web Search, Memory, Projects, Scheduled Chats, Agent
Channels, multimodal chat, Voice & Image Generation"* — 48,057 stars, MIT, pushed within
the hour of reading.

**[measured]** The same read for the alternatives: Open WebUI 160,710 stars / pushed same
hour; LobeChat 86,577; Dify 162,772; n8n 213,650; LiteLLM 64,889 with the tagline *"The
fastest, litest AI Gateway. Rust core with Python SDK"*.

**[docs]** Agent capability list accepted by `endpoints.agents.capabilities`:
`deferred_tools, execute_code, file_search, web_search, artifacts, subagents, actions,
context, skills, memory, ask_user_question, tools, ocr`. The four opt-in extras are
`programmatic_tools, stateful_code_sessions, run_in_background, tool_intents`.

**[docs]** Subagent limits are fixed, not tuned: max 5 nested levels, 50 distinct targets
per run, 100 expanded configs per request, 32 members per saved team. Per-agent cap is
`maxSubagents`.

**[docs]** `mcpServers` accepts `stdio`, `sse`, `websocket`, `streamable-http` (`http` is an
alias), with `timeout`, `initTimeout`, `serverInstructions`, `customUserVars`.

**[docs]** `mcpSettings.allowedAddresses` is the documented way to let MCP reach private
`host:port` services; without it, LibreChat blocks private space by design.

**[docs]** Inline images in an MCP tool result are rendered, bounded by
`MCP_IMAGE_DATA_MAX_BYTES` (default 10 MiB, remote URLs not counted). This is what lets the
GPU-2 generation server drop a picture straight into the chat.

## What this costs in speed, and what it does not

The 167-205 tok/s decode measured on the local card is preserved by three rules:

1. **Local chats never traverse LiteLLM.** They hit `gateway:8775` directly. ADR-0003 in the
   Miyori repo forbids an extra proxy on the direct path; this config honours it.
2. **Tool schemas are deferred.** With `deferred_tools` + `deferLoading`, the model gets a
   tool *search* surface, not 40 full schemas. That is a prefill-token cut on every single
   turn, which is where a 512K-context rig feels slow.
3. **MCP servers are persistent HTTP sidecars.** A stdio server is respawned per container
   restart and its handshake is on the first call; an HTTP sidecar handshakes once. On
   Windows the stdio framing cost is visible; on Linux it is smaller but still non-zero.

LiteLLM's Rust core sits only in front of paid API models. Its retries/fallbacks protect the
qwen4 review lane, where a 402 or a rate limit would otherwise surface as a failed review.

## Rejected, with the reason

- **Open WebUI** — best mobile PWA of the field, but subagent orchestration is not a native
  feature; the rig would need a Pipeline written and maintained. Explicitly out of scope.
- **Dify / n8n** — workflow canvases. They orchestrate *flows*, not a chat session's tool
  loop, and both add a queue between the user and the model.
- **LangGraph / Agno / Pydantic-AI / Mastra** — code frameworks. Correct for a product
  backend, wrong here: they would mean writing and owning the agent runtime that LibreChat
  already ships.
- **Docker MCP Gateway** — good idea, premature. One compose file with five sidecars is
  debuggable with `docker logs`; a gateway is another hop to instrument.
- **mcpo** — only needed by front-ends that speak OpenAPI but not MCP. LibreChat speaks MCP.

## Open items

- `qwen4` exact API model id and provider — fill from the account's model list.
- 1C publication URL, service user, and the OData entity allowlist.
- GPU indices for card-1 (site assistant) and card-2 (content generation) — must be pinned
  so the Miyori registry's eviction rule stays honest.

---

## last30days run (2026-12-10)

🌐 last30days · self hosted AI agent chat UI MCP tool calling orchestration · Nov 10 to Dec 10, 2026 · v4.10.0

Research quality: 3/4 core sources. Missing: YouTube (`yt-dlp` not installed).
Coverage warning from the engine: keyless web search was unavailable, so the general-web
lane returned 0 items; the run is Reddit + Hacker News + GitHub + dev.to only.

Community signal that did land was not about front-end choice — it was about agent blast
radius, and it maps directly onto this config:

> "never letting an agent run anything destructive without a person approving that exact
> action first, plus backups it can't touch" — gautamtalksdev on dev.to

> "The agents I build only get tools that are declared and typed up front, and anything
> destructive simply isn't in the toolbox." — kamalmosadegh on dev.to

Both are why `endpoints.agents.toolApproval` and the write-gate env vars in the MCP servers
are in this tree at default-on rather than as an optional extra.

```text
---
✅ All agents reported back!
├─ 🟠 Reddit: 12 threads │ 171 upvotes │ 162 comments
├─ 🟡 HN: 10 stories │ 3 points
├─ 👩‍💻 dev.to: 12 articles │ 168 reactions │ 180 comments
├─ 🐙 GitHub: 10 items │ 11 reactions │ 21 comments
├─ 🗣️ Top voices: r/LLMDevs, r/selfhosted
├─ 🕒 Recent evidence is thin: only 19 of 44 dated items are from the last 7 days.
└─ 📎 Raw results saved to ~/Documents/Last30Days/self-hosted-ai-agent-chat-ui-mcp-tool-calling-orchestration-raw-v3.md
---
```
