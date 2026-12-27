# Miyori Web and EIS employee checks

This is an isolated reader deployment for the M1 web exercise. Its catalog API was tested with synthetic data. The existing shared EIS service credential does not identify an employee. The private EIS implementation must provide scoped authorization, variant availability and source links before this mode can be used with real data.

## Server configuration

| Setting | Contract |
|---|---|
| `MIYORI_EIS_READER_TOKENS` | Server-only JSON mapping from an authenticated Miyori username to a unique opaque reader grant. Its **presence** switches the agent process to bounded catalog turns. A missing, shared or malformed grant denies access. Leave the variable unset in normal Studio deployments. |
| `MIYORI_EIS_CATALOG_URL` | Trusted HTTPS origin with the path `/catalog/site`. Plain HTTP is accepted only on loopback. The agent constructs the source query from validated fields. |
| `MIYORI_EIS_EXTRACTOR` | `rules` by default, or `model` for one structured local inference round. Both routes use the same search and renderer. |
| `MIYORI_BG_WORKER_URL` | Existing photo worker. Readiness uses `GET /health` and accepts a cold worker with `ok=true`. |
| `MIYORI_TURN_LOG` | Optional existing JSONL sink. EIS turns include stage timings and omit user, session, model label, turn ID and free-form errors. |

Use an isolated session database, a local model profile and a loopback Streamable HTTP MCP server named `eis`. Configure only this MCP server for the reader, set its `EIS_BASE_URL` to an authorized test origin, leave `EIS_AGENT_API_TOKEN` unset and keep writes disabled. Never bind a shared EIS widget identity to an employee grant. Keep credentials outside the repository. Use a separate account and session store for each trust boundary.

The browser cannot select the employee, tenant or reader grant. The agent uses its authenticated principal and forwards the grant in a request-scoped `X-EIS-Reader-Token` header. Only `eis_search_products` and `eis_get_product` are callable. Neither a client-supplied profile nor an orchestration preference can enable the general tool loop. A shared OpenAI API identity has no employee binding.

## Required EIS contract

These routes describe the synthetic integration. The EIS server must resolve the grant to the employee and tenant, authorize every lookup including direct links, and calculate stock itself. A caller-supplied product or tenant ID is insufficient.

| GET under `/api/v1/agent/eis` | Input and output |
|---|---|
| `/selection` | Query by `city`, optional exact model `q`, `size_oz`, inclusive `max_rub`, `for_check` and `limit=20`. Return an `items` array of permitted rows with integer `product_id`, `variant_id`, `model`, integer `size_oz`, `city`, integer `price` in RUB and `available`. Normal selection requires published, explicitly available rows. A reason check may include an unavailable variant. Return `unknown=true` when stock cannot be verified. |
| `/products/{product_id}/availability` | Query by `city` and `variant_id`. Echo the selected identity, model, size and city, plus `reason`, `available`, timezone-aware ISO `checked_at` and a stable `source_id`. Return an authorization error for inaccessible records. |

The supported cities are `simferopol` and `sevastopol`. The latter replaces the default when explicitly requested. The source page must independently check the browser's EIS session and the combination of `product_id`, `variant`, `city` and `source`. No URL, quantity or reason is inferred by the model.

| Reason in this fixture | Availability |
|---|---|
| `ok` | true |
| `out_of_stock`, `reserved`, `no_photo` | false |
| `unlinked`, `stale`, `mismatch` | null |

## Runtime and evidence

- Authenticated `GET /api/eis/status` checks the selected local model alias and the photo worker independently. A public target has unknown status. The existing liveness endpoint remains separate.
- A model receives the latest utterance and a JSON schema bounded by its visible candidates. The schema requires a number when a price ceiling is explicit. Literal validation stops a broader search if a constraint disappears. The normal context budget applies. An unavailable model shows rule-derived filters and explicitly states that stock was not checked.
- The latest completed reply in the same owner's conversation supplies filter memory and displayed ordering. A new check without a size asks for one. Ephemeral chat has no durable context. Ordinary chat history remains in the owner's session database.
- The `turn` SSE event carries the request ID. `stage` and `catalog` events drive the UI. Match `trace_id` to the trace component of W3C `traceparent` in model, MCP and EIS requests. A tool duration **includes** its nested EIS HTTP duration. Only anonymous stage names, allowed tool names and times enter the stage list. This change enables no new exporter.
- Recheck the employee grant before each read and before saving. A cancelled read can finish after the next turn. Its result cannot advance the conversation.

Run the focused tests with the repository interpreter and `-m pytest -q tests/test_eis_status.py tests/test_eis_catalog.py tests/test_eis_mcp.py tests/test_catalog_filters.py`. These tests use temporary stores, local doubles and no production services.
