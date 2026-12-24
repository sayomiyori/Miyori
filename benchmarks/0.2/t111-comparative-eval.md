# T-1.11 Comparative Evaluation: GPU 2 Media Router & GPU 0 Stock vs `SC117` (`2026-12-13`)

**Host:** the reference installation (`3× RTX 3090 24 GiB`, BAR1 P2P OK). `GPU 1` remained completely idle and untouched at **`4 MiB`** throughout all runs (`ADR-0009`).
**Raw data:** [`t111-eval-results.json`](t111-eval-results.json).

---

## 1. GPU 2 Media Stack via `mcp-comfy` (`:9102`) -> `media_router` (`:8180`)

Shared prompt: *"Minimalist studio product shot of a matte black ceramic espresso cup on warm oak table, soft window light, crisp steam wisps"*.

| Model | Profile / Port | Task & Params | Latency | Output & Streams | Quality / Verification |
|---|---|---|---:|---|---|
| **FLUX.2-Klein (Q8_0)** | `daily` `:8182` (`ed-server`) | `1024×1024`, 4 steps (`seed=42,43`) | **2.948 s** med (`2.940` / `2.956 s`) | `1024×1024` PNG (~1.8 MB) | `seppia :8003` Vision: black coffee mug on wooden table with steam near window |
| **PULSE 2x** | `daily` `:8183` (`upscaler`) | `2×` upscale (`512×512 -> 1024×1024`) | **0.386 s** | `1024×1024` PNG (`825,846` B) | `/v1/images/upscale` verified via `mcp__comfy__upscale_image` |
| **MiniMax-H3** | `daily` `:8181` (`tela v0.5.20`) | Video + audio, `832×480`, 39 frames | **22.079 s** | `832×480` H.264 24 fps (`1.625 s`) + AAC `32 kHz` (`157,578` B) | `mcp-media :9104` `analyze_video` verified black cup on saucer with rising steam |
| **Z-Image-Turbo** | `comfy` `:8199` (auto-switch) | `1024×1024`, 8 steps | **15.028 s** cold switch / **7.767 s** warm | `1024×1024` PNG (`876,813` B) | `seppia :8003` Vision verified steaming black mug on wooden table |
| **Wan2.2-A14B** (`lightx2v`) | `comfy` `:8199` | Video, `832×480`, 49 frames, 4 steps | **47.189 s** | `832×480` H.264 24 fps (`2.042 s`, `315,845` B) | `mcp-media :9104` `analyze_video` verified steaming ceramic mug + subtle camera orbit |

- **`agent` HTTP endpoint:** `POST http://127.0.0.1:9444/api/media/generate` (`flux2-klein` `512×512`) returned `HTTP 200`, `ok: true`, `has_saved_image: true`.
- **VRAM lifecycle restoration:** `comfy_status(switch_profile="daily")` cleanly stopped ComfyUI `:8199` and restored `daily` (`active_profile: "daily"`, `always_on_healthy: true`).
- **Engineering takeaways:** `FLUX.2-Klein` (`2.95 s`) is **2.6× faster** than warm `Z-Image-Turbo` (`7.77 s`) with **0 s** profile-switch penalty. `MiniMax-H3` (`22.08 s`) is **2.1× faster** than `Wan2.2-A14B` (`47.19 s`), stays resident in `daily`, and includes synchronized `32 kHz` AAC audio; `comfy` (`Z-Image-Turbo` / `Wan2.2-A14B`) stays best reserved for custom node graphs and heavy image-to-video pipelines.

---

## 2. GPU 0 `seppia` (`cu135` `seal2` 512K + `DFlash2` + `--vision`): Stock `UD-IQ4_XS` vs `SC117 UD-IQ4_XS`

Both checkpoints ran cleanly on `GPU 0` (`:8003`, `max_model_len=524288`, `input_modalities=["text", "image"]`, `mmproj-BF16.gguf` in Host RAM) and drove the live `miyori-agent :9444` loop identically (`enable_thinking=False`).

| Metric | Stock `UD-IQ4_XS` (`qwen4-35b-a3b`) | `SC117 UD-IQ4_XS` (`qwen4-35b-a3b-sc117`) | Notes |
|---|---:|---:|---|
| **GPU 0 VRAM (idle -> active)** | `20,379 -> 20,329 MiB` | `20,225 -> 20,339 MiB` | Identical ~20.3 GiB footprint (`GPU 1 = 4 MiB`) |
| **Raw `:8003` cold TTFT / decode** | `107.7 ms` / `694.2 tok/s` | `319.7 ms` / `575.8 tok/s` | First cold mergesort turn (`~321–344` completion tokens) |
| **Raw `:8003` warm TTFT (median)** | **37.3 ms** (`36.4/37.3/38.6`) | **37.3 ms** (`36.7/37.3/37.9`) | Exact parity |
| **Raw `:8003` warm decode (median)** | **628.6 tok/s** | **647.0 tok/s** (`+2.9 %`) | Both >= 628 tok/s with DFlash2 + `seal2` 512K |
| **Agent `:9444` no-tool warm (med)** | **174.8 ms** (`1199.8` cold) | **174.6 ms** (`1037.3` cold) | Near-identical agent loop latency |
| **5-task live tool-calling + Vision suite** | **5 / 5** (`6,159.5 ms` total) | **5 / 5** (`6,067.4 ms` total) | Both passed `skill_list`, `write+read`, `write+shell` (`42925`), `model_list` (`524288`), and `vision` (`blue`/`Blue`) |

- **Recommendation:** Keep **Stock `UD-IQ4_XS`** (`qwen4-35b-a3b`) as the default `autostart` brain on `:8003` (backed by 30-stage lab HumanEval/B-tree verification), and keep **`qwen4-35b-a3b-sc117`** declared as an opt-in zero-refusal profile in [`config/miyori/profiles.json`](../../config/miyori/profiles.json) with full `5/5` Miyori tool-calling and Vision parity verified.
