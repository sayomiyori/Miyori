# U-5 Multi-Stream Evaluation: `seppia` vs `vLLM` on `GPU 0` (`2026-12-16`)

**Host:** `hardpro-llm` (`1× RTX 3090 24 GiB` on `GPU 0`; `GPU 1` untouched at `1–4 MiB`, `GPU 2` `media_router :8180` untouched at `18,868 MiB`).
**Raw data:** [`u5-vllm-multistream-results.json`](u5-vllm-multistream-results.json).

---

## 1. Why `Qwen3.5-9B-W4A16` (not `Qwen4-35B-A3B W4A16`) on `GPU 0`

Under Miyori's strict 3-GPU isolation (`ADR-0009`), `GPU 0` is a single 24 GiB RTX 3090 (`GPU 1` is reserved for an external service; `GPU 2` runs `media_router :8180`).
The 42.58 GiB `Qwen4-35B-A3B` `W4A16` checkpoint (`/srv/models/weights/vllm/qwen4-w4a16`) requires 23.08 GiB for weights alone and fails at `TP1` with `CUDA OOM` (two cards are required).
By contrast, `/srv/models/weights/Qwen3.5-9B-W4A16` (`11 GiB` `compressed-tensors` W4A16, 8 full-attention GQA + 24 linear-attention GDN layers, `262,144` native context) fits comfortably on `GPU 0` (`20,117 MiB` VRAM with `gpu_memory_utilization=0.90` and `max_num_seqs=16`) and boots via `vLLM 0.34.0` in **45.22 s** with automatic `systemd_unit` eviction of `hardpro-seppia-brain.service`.

---

## 2. Concurrent Wave Comparison (`1`, `4`, `8` streams)

Shared prompt: *"Implement a thread-safe Python token-bucket rate limiter class with allow(cost) and unit tests. Code only."* (`max_tokens=256`, `temperature=0.0`, `enable_thinking=False`, 1 warmup request before waves).

| Engine & Profile | Streams | Aggregate `tok/s` | Per-stream decode med | TTFT med / max | Wave wall | Errors |
|---|---:|---:|---:|---:|---:|---:|
| **`seppia v0.6.4`** (`qwen4-35b-a3b`, 512K) | 1 | **560.18** | **562.36 tok/s** | `1.2 / 1.2 ms` | `0.457 s` | `0` |
| **`seppia v0.6.4`** (`qwen4-35b-a3b`, 512K) | 4 | 575.60 | 577.26 tok/s | `887.5 / 1,331.3 ms` | `1.779 s` | `0` |
| **`seppia v0.6.4`** (`qwen4-35b-a3b`, 512K) | 8 | 573.89 | 574.93 tok/s | `892.1 / 1,781.7 ms` | `2.230 s` | **3 (`HTTP 503`)** |
| **`vLLM 0.34.0`** (`qwen3.5-9b-vllm`, 262K) | 1 | 88.93 | 91.48 tok/s | `79.7 / 79.7 ms` | `2.879 s` | `0` |
| **`vLLM 0.34.0`** (`qwen3.5-9b-vllm`, 262K) | 4 | 342.34 | 89.51 tok/s | `128.0 / 129.0 ms` | `2.991 s` | `0` |
| **`vLLM 0.34.0`** (`qwen3.5-9b-vllm`, 262K) | 8 | **649.70** | 84.82 tok/s | **`129.1 / 130.4 ms`** | `3.152 s` | **`0`** |

*(For reference, in `sayomiyori/qwen4-35b-a3b-lab`, single-card `QEngine 2.2.0 + DFlash2` (`262K`) on `Qwen4-35B-A3B` reaches `1,004.1`–`1,134.5 tok/s` at 8 streams.)*

---

## 3. Operational Conclusion

- **Default `autostart` stays `qwen4-35b-a3b` (`seppia v0.6.4`, 512K, `:8003`):** **6.3× faster** single-stream decode (`562.4` vs `91.5 tok/s`), `524,288` context + Host-RAM Vision, and lower single-user latency.
- **Opt-in `qwen3.5-9b-vllm` (`vLLM 0.34.0`, 262K, `:8043`)** is ready in `config/miyori/profiles.json` for concurrent multi-user waves: zero `HTTP 503` drops at 8 parallel streams (vs `3/8` `503` on `seppia`), flat tail TTFT (`130.4 ms` max vs `1,781.7 ms` on `seppia`), and clean automatic eviction/restoration with `hardpro-seppia-brain.service`.
