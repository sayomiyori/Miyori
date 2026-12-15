<div align="center">

<img src="assets/hero-banner.svg" alt="Miyori — локальное агентное пространство на 1× RTX 3090" width="100%" />

<p>
  <a href="README.md"><img src="https://img.shields.io/badge/Lang-English-0B152B?style=for-the-badge&labelColor=0F2042" alt="English" /></a>
  <a href="README.ru.md"><img src="https://img.shields.io/badge/Язык-Русский%20(Активен)-2563EB?style=for-the-badge&labelColor=0B152B" alt="Русский" /></a>
  <a href="ARCHITECTURE.md"><img src="https://img.shields.io/badge/Архитектура-Specs-1E40AF?style=for-the-badge&labelColor=0B152B" alt="Архитектура" /></a>
  <a href="CURRENT-STATE.md"><img src="https://img.shields.io/badge/Статус-Live-1D4ED8?style=for-the-badge&labelColor=0B152B" alt="Текущий статус" /></a>
  <a href="docs/decisions/ADR-0009-streamable-http-mcp-and-single-gpu-vision.md"><img src="https://img.shields.io/badge/ADR--0009-MCP%20%2B%20Vision-0284C7?style=for-the-badge&labelColor=0B152B" alt="ADR-0009" /></a>
  <a href="https://github.com/sayomiyori/qwen4-35b-a3b-lab"><img src="https://img.shields.io/badge/Repo-qwen4--35b--a3b--lab-0369A1?style=for-the-badge&logo=github&labelColor=0B152B" alt="qwen4-35b-a3b-lab" /></a>
  <a href="https://github.com/sayomiyori/rtx3090-videogen-lab"><img src="https://img.shields.io/badge/Repo-rtx3090--videogen--lab-0369A1?style=for-the-badge&logo=github&labelColor=0B152B" alt="rtx3090-videogen-lab" /></a>
  <a href="https://github.com/sayomiyori/3x3090-ai-lab"><img src="https://img.shields.io/badge/Repo-3x3090--ai--lab-0369A1?style=for-the-badge&logo=github&labelColor=0B152B" alt="3x3090-ai-lab" /></a>
</p>

<p>
  <img src="https://img.shields.io/badge/Engine-seppia%20cu135%20(680.0%20t%2Fs%20512K)-1D4ED8?style=flat-square&labelColor=0B152B" alt="Движок seppia cu135 680.0 tok/s" />
  <img src="https://img.shields.io/badge/Context-512K%20Default%20%7C%201M%20seal2-2563EB?style=flat-square&labelColor=0B152B" alt="Контекст 512K по умолчанию / 1M opt-in" />
  <img src="https://img.shields.io/badge/MCP-stdio%20%2B%20Streamable--HTTP-0284C7?style=flat-square&labelColor=0B152B" alt="MCP stdio и Streamable-HTTP" />
  <img src="https://img.shields.io/badge/Tests-240%20Win%20Pass%20(244%20Total)-0EA5E9?style=flat-square&labelColor=0B152B" alt="240 Win тестов пройдено" />
  <img src="https://img.shields.io/badge/License-Apache--2.0-1E40AF?style=flat-square&labelColor=0B152B" alt="Лицензия Apache-2.0" />
</p>

<p>
  <a href="assets/dashboard/badge-decode.svg"><img src="assets/dashboard/badge-decode.svg" alt="680.0 tok/s генерация на 1 GPU в 512K на seppia cu135 (691.2 int8, 807.2 hybrid)" width="260" /></a>
  <a href="assets/dashboard/badge-context.svg"><img src="assets/dashboard/badge-context.svg" alt="Политика 512K / 1M без молчаливого обрезания" width="260" /></a>
  <a href="assets/dashboard/badge-vision.svg"><img src="assets/dashboard/badge-vision.svg" alt="+0 MiB VRAM нативный Vision через seppia --vision в Host RAM" width="260" /></a>
</p>

<p>
  <a href="assets/dashboard/badge-mcp.svg"><img src="assets/dashboard/badge-mcp.svg" alt="0.46 мс Streamable-HTTP MCP с TCP_NODELAY и 0.044 мс stdio" width="260" /></a>
  <a href="assets/dashboard/badge-browser.svg"><img src="assets/dashboard/badge-browser.svg" alt="~940 токенов схемы браузера Obscura --slim" width="260" /></a>
  <a href="assets/dashboard/badge-tests.svg"><img src="assets/dashboard/badge-tests.svg" alt="240/244 кроссплатформенных тестов пройдено на Windows" width="260" /></a>
</p>

<p>
  <a href="#архитектура"><img src="https://img.shields.io/badge/Архитектура-0F2042?style=for-the-badge" alt="Архитектура" /></a>
  <a href="#бенчмарки"><img src="https://img.shields.io/badge/Замеры-102956?style=for-the-badge" alt="Замеры" /></a>
  <a href="#топология-gpu"><img src="https://img.shields.io/badge/Топология%20GPU-1E3A8A?style=for-the-badge" alt="Топология GPU" /></a>
  <a href="#компоненты"><img src="https://img.shields.io/badge/Компоненты-1D4ED8?style=for-the-badge" alt="Компоненты" /></a>
  <a href="#политика-контекста"><img src="https://img.shields.io/badge/Контекст%20512K-2563EB?style=for-the-badge" alt="Контекст 512K" /></a>
  <a href="#быстрый-старт"><img src="https://img.shields.io/badge/Быстрый%20старт-0284C7?style=for-the-badge" alt="Быстрый старт" /></a>
  <a href="#безопасность"><img src="https://img.shields.io/badge/Безопасность-0369A1?style=for-the-badge" alt="Безопасность" /></a>
  <a href="#документация"><img src="https://img.shields.io/badge/Документация-0B152B?style=for-the-badge" alt="Документация" /></a>
</p>

</div>

---

**Self-hosted агентное рабочее пространство для собственного железа.** Лёгкий агентский цикл на FastAPI, GPU-коммутатор моделей, единый шлюз (Gateway) и двухтранспортный клиент MCP (`stdio` + постоянный `Streamable-HTTP`) — за HTTP Basic / Bearer авторизацией, без облака и лишних прокси на прямом пути инференса.

Ключевое правило Miyori: **не замедлять быстрый путь**. `Qwen4-35B-A3B` (`seppia v0.6.4`) работает строго на одной RTX 3090 с окном **512K** (`seal2`), без молчаливого обрезания контекста, с нативным Vision в Pinned Host RAM (`--vision`) и сжатым системным промптом.

---

## <a id="архитектура"></a><img src="assets/icons/architecture.svg" width="22" align="absmiddle" /> Архитектура

```mermaid
flowchart LR
    classDef edge fill:#0B152B,stroke:#38BDF8,stroke-width:1.5px,color:#F0F6FF;
    classDef core fill:#0F2042,stroke:#3B82F6,stroke-width:1.5px,color:#F0F6FF;
    classDef gpu0 fill:#102956,stroke:#38BDF8,stroke-width:2px,color:#F0F6FF;
    classDef isolated fill:#081124,stroke:#335382,stroke-dasharray:5 3,stroke-width:1.2px,color:#89A7CF;
    classDef media fill:#0D1B38,stroke:#2563EB,stroke-width:1.5px,color:#DCE9FA;
    classDef mcp fill:#0B1833,stroke:#1D4ED8,stroke-width:1.5px,color:#DCE9FA;

    Client["Браузер / Мобильный PWA<br/>OpenAI API клиент"] -->|"Basic / Bearer<br/>X-Miyori-Request"| GW["Gateway :8775<br/>Маршрутизация + Connection: close"]

    GW -->|"/agent/*"| Agent["Agent Daemon :9444<br/>Цикл · Инструменты · Сессии · Vision"]
    GW -->|"/hub/*"| Hub["Model Hub :9443<br/>Профили · Замеры · Тесты моделей"]
    GW -->|"/"| UI["Miyori Studio PWA :8080<br/>или agent/ui.html"]

    Agent -->|"SSE / Chat Completions<br/>enable_thinking=false"| GPU0["GPU 0: seppia v0.6.4<br/>Qwen4-35B-A3B 512K seal2<br/>+ Host-RAM --vision (порт 8003)"]
    Hub -.->|"переключение<br/>start / stop / check"| GPU0

    Agent -->|"Streamable-HTTP<br/>TCP_NODELAY · 2025-06-18"| Obscura["Obscura --slim :9100<br/>9 инструментов (~940 tok)"]
    Agent -->|"Streamable-HTTP<br/>127.0.0.1:9101..9105"| Fleet["FastMCP сайдкары<br/>Docs · Comfy · 1C · Media · Shell"]
    Agent -->|"stdio / будущий 1С"| StdioMCP["stdio MCP серверы<br/>1С · Локальные тулы"]

    Agent -.->|"Media Router API"| GPU2["GPU 2: Media Router :8180<br/>Flux2 · Minimax · Pulse2x · ComfyUI :8199"]
    SiteAI["GPU 1: ИИ-помощник сайта<br/>НЕ ТРОГАЕТСЯ И НЕ ДЕКЛАРИРУЕТСЯ"]:::isolated

    class Client,GW edge;
    class Agent,Hub,UI core;
    class GPU0 gpu0;
    class GPU2 media;
    class Obscura,Fleet,StdioMCP mcp;
```

---

## <a id="бенчмарки"></a><img src="assets/icons/chart.svg" width="22" align="absmiddle" /> Измеренные бенчмарки

Все графики ниже построены по реальным замерам на сервере `hardpro-llm` (`benchmarks/0.2/`, [`sayomiyori/qwen4-35b-a3b-lab`](https://github.com/sayomiyori/qwen4-35b-a3b-lab) и [`sayomiyori/rtx3090-videogen-lab`](https://github.com/sayomiyori/rtx3090-videogen-lab)). Пиковые замеры стенда на `seppia main cu135` (**691.2 tok/s** `int8` 262K, **680.0 tok/s** `seal2` 512K, **807.2 tok/s** `--drafter hybrid`) приведены рядом с боевым сервисом на `GPU 0` (`seppia v0.6.4`, базовый профиль `644.6 tok/s`). Непроверенные режимы отмечены отдельно в [CURRENT-STATE.md](CURRENT-STATE.md).

### 1. Почему `seppia` — основной движок для `GPU 0`

<p align="center">
  <a href="assets/dashboard/chart-single-gpu-engines.svg"><img src="assets/dashboard/chart-single-gpu-engines.svg" alt="Сравнение скорости генерации на одной RTX 3090: seppia main cu135 (691.2/680.0), SC117 (652.8), QEngine 2.2.0 B/A-KF, Strata, llama.cpp и Maya" width="100%" /></a>
</p>

### 2. Стоимость цикла агента и оптимизация `T-1.9` (`T-1.5`)

<p align="center">
  <a href="assets/dashboard/chart-ab-overhead.svg"><img src="assets/dashboard/chart-ab-overhead.svg" alt="Бенчмарк T-1.5: голая seppia против агента до T-1.9, после T-1.9 и с Obscura --slim" width="100%" /></a>
</p>

| Сценарий | Прогрев | TTFT мед. | Prefill движка | Генерация | Промпт (tok) | VRAM (`GPU 0`) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **A: Чистая `seppia` (`512K seal2`)** | cold / warm | **82.0** / **37.9 мс** | 0.038 / 0.000 с | **638.8** / **662.1 tok/s** | 81 | 20 225 MiB |
| **B₀: Агент до T-1.9 (60 скиллов)** | cold / warm | 2 091.4 / 343.9 мс | 1.710 / 0.001 с | 473.1 / 534.6 tok/s | 13 854 | 20 218 MiB |
| **B₁: Агент после T-1.9 (`0 MCP`)** | cold / warm | **733.9** / **289.4 мс** | **0.350 с** | **653.8 tok/s** | **2 588 (−81.3%)** | 20 225–20 341 MiB |
| **C₁: Агент T-1.9 + `Obscura --slim`** | cold / warm | **723.3** / **300.7 мс** | **0.428 с** | **619.0 tok/s** | **3 562 (+974 tok)** | 20 225–20 341 MiB |

> **Подтверждённый эффект `T-1.9` (`benchmarks/0.2/t19-after-ab.md`):** сжатие индекса скиллов (при 66 файлах на диске), явный `enable_thinking=false` и замена Playwright на `Obscura --slim` (`9` тулов, `+974 tok`) сократили входной промпт первого хода на **74–81%**, снизили холодный TTFT в **2.85×** (с 2.09 с до 0.72 с) и вернули скорость генерации с **473.1** до **653.8 tok/s**.

### 3. Задержка MCP-транспорта (`T-1.6`)

<p align="center">
  <a href="assets/dashboard/chart-mcp-transport.svg"><img src="assets/dashboard/chart-mcp-transport.svg" alt="Бенчмарк T-1.6: stdio 0.044 мс, Streamable-HTTP TCP_NODELAY 0.462 мс и ловушка Нагла 42 мс" width="100%" /></a>
</p>

Оба транспорта — `stdio` (**0.044 мс**) и постоянный `Streamable-HTTP` с `TCP_NODELAY=1` (**0.462 мс**) — укладываются меньше чем в миллисекунду на фоне 300–2000 мс шага модели, тогда как наивный HTTP-клиент без `TCP_NODELAY` теряет **42 мс** на каждом вызове из-за алгоритма Нагла.

---

## <a id="топология-gpu"></a><img src="assets/icons/gpu.svg" width="22" align="absmiddle" /> Строгая изоляция 3× RTX 3090 (`ADR-0009`)

На сервере `hardpro-llm` карты жёстко разведены через `CUDA_VISIBLE_DEVICES` и `config/miyori/profiles.json`:

| Карта | Владелец | Движок / роль | Стратегия памяти | Правило изоляции |
| :--- | :--- | :--- | :--- | :--- |
| **GPU 0** | **Мозг агента Miyori** | `seppia v0.6.4 cu134` (`qwen4-35b-a3b`, 512K / 1M opt-in) | Веса + `DFlash2` + `kv=seal2` в VRAM; `--embed-host` и `--vision` (`BF16`, `861 MiB`) в **Pinned Host RAM (`+0 MiB` постоянной VRAM)** | Выделенная карта агента; профили 512K и 1M делят GPU 0 взаимным вытеснением |
| **GPU 1** | **ИИ-помощник сайта** | Внешний продакшн-сервис | Управляется полностью вне Miyori | **НИКОГДА не объявляется, не опрашивается и не вытесняется** |
| **GPU 2** | **Контент-генератор** | Единый `media_router` (`:8180`, `health_path: /health`: `ed-server` `FLUX.2-Klein` **2.51 с / 2.64 с**, `tela v0.5.20` `MiniMax-H3` **40.11 с** `5.83×`, `PULSE 2x` **0.10 с** / `RelayVSR` **4.38 с**, `Wan 2.2 A14B` **44.66 с** `7.78×` через `ComfyUI :8199`; `variants: 1..4`) | Объявлен как `external` с `{default: 0, max: 0}` | Виден в `/hub/` и Studio Create (`rtx3090-videogen-lab`); не вытесняется как LLM |

---

## <a id="компоненты"></a><img src="assets/icons/layers.svg" width="22" align="absmiddle" /> Что внутри

| Модуль | Назначение |
| :--- | :--- |
| [`agent/`](agent/) | FastAPI-цикл агента: долговечные ходы `turns`, SQLite-воркфлоу с возобновлением и пулом субагентов `workflows.py`, кооперативная отмена (`T-2.1`/`T-2.2`), подтверждение вызовов (`permission_mode="ask"`, `T-3.1`), режимы Оркестратор и Авто-ревью, офисный парсер (`office_preview.py`), живой стриминг `reasoning_delta`, строгий RBAC и изоляция (`PBKDF2` + HttpOnly cookie), `AuthRateLimiter`, агент устройств по HTTP long-poll (`devices.py`, `T-5.1`), трассы W3C `traceparent` + OTLP/JSONL (`observability.py`, `T-4.1`), гибридное вектор+BM25 хранилище (`ctx_index.py`) и темпоральный граф памяти (`memory_graph.py`), телеметрия + Prometheus `/metrics`, пресеты OpenCode/API (`providers.py`), 2-уровневое сжатие, git/subtree-версионирование `SKILL.md`, MCP (`stdio` + `Streamable-HTTP`) с `health_probe()`, circuit breaker, журналом (`T-3.2`) и декларативными виджетами MCP Apps |
| [`web/`](web/) | Мобильный PWA **Miyori Studio** (Next.js 15 + `@assistant-ui/react` + Tailwind v4, дизайн-токены в [DESIGN.md](DESIGN.md)): переключатель Обычный / Оркестратор / Авто-ревью, 3D-голограмма `HoloProgressBar`, рендер медиа в чате + `OfficePreview` + ресайзимый `ArtifactDrawer`, декларативный `McpWidgetRenderer`, группы моделей `ModelPicker`, white-label `BrandProvider`, 10 разделов настроек (MCP Health + выбор модели ревью), **Студия Rudex**, **GPU 2 Media Router** (`variants: 1..4`), **ApprovalDialog**, фильтры категорий в **MemoryView**, **Recharts** + **Mermaid**, **Seppia HUD** + `/?view=telemetry`, `206` стриминг видео |
| [`models/`](models/) | Кроссплатформенный свитчборд (`seppia`, `vllm`, `llama.cpp`, `external`, поддержка `systemd_unit`): пиннинг GPU, проверка портов и путей, строгий бюджет `512K`, безопасный `stop()` по времени старта PID |
| [`hub/`](hub/) | Панель моделей и GPU, версионированная история замеров в SQLite, автотесты моделей |
| [`gateway/`](gateway/) | Единая точка входа (`:8775`) с префиксами `/hub`, `/agent`, `/grafana`, `/`, изоляцией `Connection: close`, пробросом `X-Forwarded-For` и WebSocket |
| [`traceproxy/`](traceproxy/) | Опциональный прокси замеров, добавляющий реальные `tok/s`, TTFT, prefill и счётчики токенов |
| [`bin/`](bin/) | `miyori-model.py`, `miyori-bench.py` (`T-4.2`), `miyori-device.py` (outbound-клиент с `--root` песочницей, `T-5.1`), `miyori-skills.py` (git/subtree история и откат) и `sync-mcp.sh` |
| [`config/mcp/`](config/mcp/) | Изолированный (`read_only`, `cap_drop: ALL`, `no-new-privileges`, `tmpfs`) Docker Compose стек на `127.0.0.1` для `Obscura --slim` (`:9100`, pinned sha256) и сайдкаров FastMCP; а также `config/observability/` (Prometheus `:9091`, Jaeger `:4318/:16686`, Grafana `:3001`) |

**Встроенные инструменты агента:** `shell`, `read_file`, `write_file`, `edit_file`, `list_dir`, `grep`, `http_fetch` (с SSRF-проверкой IP и редиректов), `web_search`, `model_list`, `gpu_status`, `skill_list`, `skill_read`, `ctx_search` (гибрид BM25 + опциональные эмбеддинги/реранкер с постраничными и построчными цитатами), `ctx_index`, `ctx_stats`, `memory_graph_add`, `memory_graph_query`, `device_exec`, `ask_model` (`review` / `api:*`), `delegate_to_local_agent`, а также любые MCP-инструменты `mcp__<server>__<tool>` (картинки `type: "image"` сохраняются в `workspace/media/`, а декларативные виджеты MCP Apps отображаются в чате).

---

## <a id="политика-контекста"></a><img src="assets/icons/speed.svg" width="22" align="absmiddle" /> Политика контекста (`512K`)

Платформенный стандарт — **524 288 токенов** (`512K`):

```jsonc
"context": { "default": 524288, "max": 524288 }
```

- Запросы, превышающие `max`, отклоняются с явной ошибкой `context_exceeds_model_limit` — **без молчаливого обрезания или скрытой суммаризации**.
- Для длинных сессий выше `MIYORI_AUTO_COMPACT_THRESHOLD` (`0.85` от `max`, не меняя системный промпт на индексе 0 ради KV-кеша `seppia`) работает **двухуровневое явное сжатие контекста с сохранением памяти**:
  - **Уровень 1 (Observation Masking без лишнего вызова LLM):** маскирует устаревшие громоздкие выводы инструментов (`>= 1200` символов) до свежего хвоста.
  - **Хранилище контекста SQLite FTS5 BM25 (`agent/ctx_index.py`, clean-room по идее [`mksglu/context-mode`](https://github.com/mksglu/context-mode)):** крупные выводы тулов (`>= 4096` симв. индексируются без потерь; `> 16000` симв. выносятся с сохранением начала/конца и `source_id`) и файлы рабочей папки (`ctx_index`) доступны через ранжированный поиск `ctx_search` (с изоляцией по `owner`) без раздувания промпта.
  - **Уровень 2 (Структурированный 5-секционный handoff + память):** сжимает старые ходы с сохранением цели, файлов, ID и ошибок, архивирует оригинал в `compaction_snapshots`, извлекает дедуплицированные факты в `memories` и отправляет в UI явное событие `compacted`.
- Режим `1M` (`qwen4-35b-a3b-1m`) подключается вручную и жёстко зафиксирован на `kv_quant: "seal2"` (`int8` KV на 1M падает при генерации, тогда как `seal2` проходит 2/2 иглы на глубине `974K`).

---

## <a id="быстрый-старт"></a><img src="assets/icons/terminal.svg" width="22" align="absmiddle" /> Быстрый старт

```bash
git clone https://github.com/sayomiyori/Miyori.git
cd Miyori
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]" -c constraints.txt

cp examples/miyori.env.example config/miyori/miyori.env
# задайте MIYORI_USER, MIYORI_PASS и пути к бинарнику/весам
cp examples/mcp.example.json agent/mcp.json     # или ./bin/sync-mcp.sh

# Проверка каталога и изоляции карт перед запуском:
MIYORI_MODELS_FILE=config/miyori/profiles.json ./bin/miyori-model.py check

# Запуск сервисов (для продакшена см. examples/systemd/):
python -m uvicorn agent.app:app --host 127.0.0.1 --port 9444
python -m uvicorn hub.app:app   --host 127.0.0.1 --port 9443
cd web && npm install && npm run build && npm run start -- -H 127.0.0.1 -p 8080
python gateway/gateway.py                      # 127.0.0.1:8775 -> :8080 / :9444 / :9443
```

---

## <a id="безопасность"></a><img src="assets/icons/shield.svg" width="22" align="absmiddle" /> Модель безопасности

- **Защита от CSRF, проверка `Origin` и Rate Limiting (`agent/security.py`):** все изменяющие запросы (`POST` / `DELETE`) при Basic-аутентификации обязаны передавать `X-Miyori-Request: 1` и совпадающий `Origin`; `AuthRateLimiter` защищает login, Basic, Bearer и Prometheus от перебора с поддержкой доверенного `X-Forwarded-For`.
- **RBAC участников и изоляция медиа/ФС (`agent/app.py`, `agent/mcp.py`, `comfy_srv.py`):** участники ограничены собственной песочницей и галереей `users/<user>/media/` без доступа к глобальным навыкам, провайдерам, свитчборду и SSH-проектам.
- **Интерактивное подтверждение вызовов (`permission_mode="ask"`, `T-3.1`):** опасные вызовы (`shell`, записи, MCP) требуют явного подтверждения в UI с маскировкой секретов.
- **SSRF-пиннинг (`http_fetch`):** резолвинг DNS запрещает loopback, приватные, link-local, зарезервированные и multicast адреса, перепроверяет каждый редирект и привязывает сокет к проверенному IP с сохранением SNI.
- **Проверка идентичности PID (`models/registry.py`):** `stop()` запоминает время старта процесса и не трогает повторно использованный PID; на Windows используется `taskkill` + `FILETIME` (без `os.kill(pid, 0)`).
- **Изоляция Docker-портов (`config/mcp/docker-compose.yml`):** все порты привязаны строго к `127.0.0.1`, чтобы NAT-цепочки Docker не обходили `ufw`.
- Подробнее в [SECURITY.md](SECURITY.md).

---

## <a id="документация"></a><img src="assets/icons/docs.svg" width="22" align="absmiddle" /> Документация и слой стенда

<details>
<summary><strong>Полная карта документов и описание Rig Overlay</strong></summary>

- **Архитектура и решения:** [ARCHITECTURE.md](ARCHITECTURE.md) · [DECISIONS.md](DECISIONS.md) · [ADR-0010 (Утверждённый стек и источник истины)](docs/decisions/ADR-0010-settled-stack-and-source-of-truth.md) · [ADR-0009](docs/decisions/ADR-0009-streamable-http-mcp-and-single-gpu-vision.md) · [ADR-0002 (512K)](docs/decisions/ADR-0002-context-512k.md)
- **Состояние и план работ:** [CURRENT-STATE.md](CURRENT-STATE.md) · [TASK-QUEUE.md](TASK-QUEUE.md) · [ROADMAP.md](ROADMAP.md) · [PROJECT-MAP.md](PROJECT-MAP.md)
- **Разработка и эксплуатация:** [DEVELOPMENT.md](DEVELOPMENT.md) · [DESIGN.md](DESIGN.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [docs/00-STACK.md](docs/00-STACK.md) · [docs/07-RIG.md](docs/07-RIG.md) · [docs/08-PWA-UI-SPEC.md](docs/08-PWA-UI-SPEC.md)
- **Слой стенда (`Rig Overlay`):** `config/`, `experiments/`, `docs/00-STACK.md`, `docs/05-THINKING.md`, `docs/06-ONEC-RELAY.md` и `docs/07-RIG.md` подключают `seppia` (`GPU 0`), `ComfyUI` (`GPU 2`), сайдкары `Obscura --slim` / FastMCP и будущую интеграцию с `1С:Предприятие` без лишних прокси на прямом пути инференса.

</details>

---

## Лицензия

[Apache License 2.0](LICENSE) — разрешено коммерческое и некоммерческое использование, модификация и запуск в виде сервиса без обязанности открывать исходный код производных работ. См. [NOTICE](NOTICE).
