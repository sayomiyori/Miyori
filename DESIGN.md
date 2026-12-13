# DESIGN.md — Miyori Studio

Design system contract for the Miyori web workspace (`web/`) and fallback console (`agent/ui.html`).

## Visual Direction

Warm-stone and muted-terracotta developer workbench with crisp typographic hierarchy, dense telemetry readouts, and explicit semantic status accents. Light mode (`:root`) uses paper surfaces (`#faf9f7` / `#ffffff`); dark mode (`html.dark`) uses deep charcoal (`#121011` / `#1a1718`) without neon glows or violet gradients.

## Core CSS Custom Properties (`web/src/app/globals.css`)

| Token | Light (`:root`) | Dark (`html.dark`) | Role |
|---|---|---|---|
| `--bg` | `#faf9f7` | `#121011` | App viewport background |
| `--surface` | `#ffffff` | `#1a1718` | Primary cards, dialogs, drawers |
| `--surface-2` | `#f4f1ef` | `#221e20` | Secondary containers, tool/telemetry panels |
| `--border` | `#e6e0de` | `#2f292b` | Hairline dividers and card outlines |
| `--border-strong` | `#d5ccca` | `#403639` | Focused inputs and active splitters |
| `--text` | `#1b1717` | `#f3efee` | Primary body and headings |
| `--text-2` | `#524949` | `#c9bebe` | Secondary labels and descriptions |
| `--muted` | `#847878` | `#8f8284` | Metadata, timestamps, disabled hints |
| `--accent` | `#b24c4a` | `#c96866` | Primary actions, active tabs, user affordances |
| `--accent-hover` | `#963937` | `#d87a78` | Interactive hover state |
| `--accent-soft` | `#f8eded` | `#261819` | Active pills and selected row tint |
| `--accent-border` | `#e8c6c5` | `#4e2d2e` | Active border framing |
| `--ok` / `--warn` / `--danger` | `#1f7a53` / `#a66914` / `#b91c1c` | `#4ade80` / `#f59e0b` / `#f87171` | Health, capacity warning, destructive/error state |

## Typography & Numeric Rhythm

- **UI & Prose (`--miyori-font`):** `"IBM Plex Sans"`, system fallbacks, base `--miyori-font-size: 15px`.
- **Code, Telemetry & Terminal (`--miyori-code-font`):** `"JetBrains Mono", monospace`.
- **Numeric alignment:** `font-variant-numeric: tabular-nums` is enforced on `body` and telemetry readouts (`TelemetryHud`, `TelemetryView`, `ModelsView`) so live token counters, VRAM MiB, and latencies never jitter horizontally.

## Rudex Theme & Layout Contract (`web/src/lib/rudex-themes.ts`)

- Presets customize CSS custom properties (`--bg`, `--surface`, `--surface-2`, `--border`, `--accent`, `--miyori-radius`, `--miyori-blur`, `--miyori-bg-image`) and `data-ui-style` (`default`, `claude`, etc.) dynamically without altering component semantics.
- Custom presets must avoid purple/indigo glow clichés (`rgba(56,189,248,...)` / warm neutral accents instead) and maintain AA text contrast across both surfaces and code blocks.

## Accessibility & Anti-Slop Rules

1. **Keyboard & Focus:** Every modal/drawer supports `Escape` close; interactive controls include visible `:focus-visible` outlines and explicit `aria-label` or `<label htmlFor>` bindings.
2. **Motion:** Respect `prefers-reduced-motion` (`motion-reduce:animate-none`, `motion-reduce:transition-none`) and avoid gratuitous `animate-pulse` on non-loading elements or `transition-all` layout animations.
3. **Copy & Chrome:** Zero decorative emojis in buttons/headings, zero fake gradient badges, zero middle-dot filler metadata, and consistent localized RU/EN copy (`web/src/lib/i18n.ts`).
4. **Live Status Honesty:** Only show live engine/MCP/VRAM state backed by actual API snapshots (`Probe`, `Check`, `/api/mcp/status`, `/api/telemetry`); never fake optimistic green states.
