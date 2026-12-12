# 08 — Mobile-First PWA UI Specification (`assistant-ui` + Dual White/Muted-Red Theme)

This document captures the locked-in product & design requirements for Miyori's upcoming primary Mobile-First PWA (`Next.js + assistant-ui + shadcn/ui + Vercel AI SDK`) serving both desktop and phone employees over SpaceWeb VPS + Gateway (`:8775`).

---

## 1. Visual Direction & Theme System (Mandatory)

- **Reference surfaces:** `assistant-ui` clean centered thread + sidebar ergonomics combined with `LocallyUncensored` productivity features (no neon blue terminal chrome in the chat app).
- **Accent color:** muted, desaturated red (`#B44947` / `#963735` on light, `#C96563` on dark) with soft rose-tinted neutral surfaces (`#F9EFEF` light / `#251819` dark), matching `hub/app.py`.
- **Two first-class themes (with persistent user toggle + system sync):**
  1. **Light theme (default):** warm white canvas (`#FAF9F8`), crisp card panels (`#FFFFFF`), warm hairline borders (`#E6E0DE`), dark stone ink (`#1D1919`).
  2. **Dark theme:** charcoal-plum dark canvas (`#121011`), elevated panels (`#191617` / `#201C1E`), subtle borders (`#2E282A`), warm off-white text (`#F3EFEF`).
- **Customization (`Settings` drawer/modal):** user controls for font family (sans / mono), base font size, message column width, density, custom style presets, and `agent/ui.html` already implements the lightweight dual-theme white/dark fallback matching this palette.

---

## 2. Workspaces & Feature Surface (Claude / ChatGPT / Gemini parity)

| Section / Surface | Capabilities | Backing Service / Policy |
|---|---|---|
| **Chat (`/`)** | Centered `assistant-ui` thread, project selector, quick prompt chips, model/agent selector, file & image attachments (`image_url` -> `seppia --vision` on `GPU 0`) | `agent :9444` (`X-Miyori-Session-Id`) |
| **Projects (`/projects`)** | Grouped folders/projects with pinned project system prompt, workspace file scope, and per-project MCP tool profile (`1C`, `Obscura`, `Docs`, `ComfyUI`) | `agent/store.py` + `workspace/projects/` |
| **Create / Media Studio (`/create`)** | Dedicated chat & canvas for **image and video generation & editing** with live job queue, ETA, parameter sliders, seed/workflow picker, and inline image/video editor/inpaint preview — **strictly routed to `GPU 2` (`ComfyUI :8188`) with zero GPU 0 eviction** | `mcp-comfy :9102` + `GPU 2` |
| **Memory (`/memory`)** | Explicit inspectable memory store (user can add/edit/pin/delete facts) + per-turn `MemoryInjectionReport` showing which memories entered the prompt | Server-side store in `agent/` |
| **Models & Hub (`/models`)** | Live GPU VRAM bars (`LiveMemoryMeters`), `fits / tight / too-large` badge, profile switcher, and speed history | `hub :9443` |
| **Agent Persona / Tone** | Selectable agent response style ("tone / mood": Concise, Technical, Business/1C, Creative, Custom persona card) injected cleanly into system instructions | Session / project config |

---

## 3. Streaming UX, Telemetry & Context Rules (from `LocallyUncensored` audit + `ADR-0002`)

1. **Real speed & usage telemetry (`RequestUsageLine`):** every assistant message displays real `in` tokens, `out` tokens, `cached %`, wall time (`s`), and real decode `tok/s` (`tabular-nums`).
2. **Thinking & Tool grouping (`ThinkingBlock` + `ToolCallBand`):**
   - Reasoning collapses by default (`Thinking · X chars`) with a 4-line auto-scrolling stream preview while generating.
   - Consecutive tool steps fold into one `ToolCallBand` with human-readable titles (`1C: Query`, `Obscura: Navigate`, `ComfyUI: Generate`), **never collapsing pending approvals, errors, or generated images/videos**.
3. **Inline Tool Approval (`ApprovalDialog`):** compact inline bar right above the composer showing server name (`1C`, `Shell`), JSON arguments toggle, and approve/deny buttons (`Enter` / `Esc`).
4. **Mobile Keyboard & Scroll UX:**
   - `onPointerDown` `preventDefault()` on Send/Stop (`keepFocus`) so phone keyboards do not flicker shut.
   - Unified `ComposerTune` Bottom Sheet on mobile + `visualViewport` height tracking.
   - `ResizeObserver` sticky auto-scroll that pauses automatically when the user scrolls up and shows a floating `Working… ↓` pill.
5. **512K Context Meter & Explicit Overflow (`ADR-0002` — non-negotiable):**
   - Header/composer pill shows `prompt_tokens / 524,288 (%)`.
   - **Never silently truncate tool outputs or auto-compact history in the background:** silent compaction breaks 1C accounting/code accuracy and invalidates `seppia`'s prefix KV cache (`255×` warm speedup). Instead, provide an explicit user-triggered **`/compact`** button that asks confirmation before summarizing older turns into a new checkpoint.
