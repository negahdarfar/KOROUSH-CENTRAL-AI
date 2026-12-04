# KOROUSH CENTRAL AI — Central Agent Hub

## Role in the ecosystem

KOROUSH-CENTRAL-AI is the shared control plane for connected repositories. Repositories discover the central manifest and agent catalog, authenticate with a repository-bound tenant key, and submit supported work through the durable job API. They should not independently duplicate provider routing, policy enforcement, quota controls, agent discovery, or operational telemetry.

The control plane is not a shared data bucket. Repository identity, team identity, tenant scopes, job ownership, usage limits, and encrypted payloads remain isolated. Provider credentials are configured only in the central runtime's secret store; tenant repositories keep only their own tenant API key in their own secret manager.

## Current discovery endpoints

- `GET /api/platform/manifest`: public, non-secret platform and integration contract, including the central API catalog.
- `GET /api/apis?repository=owner/repository`: tenant-filtered API catalog; admins can inspect the complete catalog.
- `GET /api/agents?repository=owner/repository`: tenant-visible agent catalog. Send `X-Tenant-Key`. Admins may send `X-Admin-Key` to inspect the complete catalog.
- `GET /api/agents/{agent_id}?repository=owner/repository`: detail for one discoverable agent.
- `POST /api/jobs`: submit an encrypted durable job using a tenant key with `jobs:enqueue`.
- `GET /api/jobs/{job_id}?repository=owner/repository`: read job status with the tenant's read scope.

The registry distinguishes `available`, `limited`, and `planned` capability states. A catalog entry is discovery metadata, not a promise that every provider account, transport, or job handler is configured. In particular, arbitrary remote code execution and automatic plugin installation are not supported.

## Python SDK

The initial async SDK is under `sdk/python/koroush_central`. Install its dependency with `pip install -r sdk/python/requirements.txt`, add `sdk/python` to the consuming application's package path (or package it in a later release), and initialize it from environment variables:

```python
import os
from koroush_central import CentralAIClient

async with CentralAIClient(
    base_url=os.environ["KOROUSH_CENTRAL_URL"],
    tenant_key=os.environ["KOROUSH_TENANT_API_KEY"],
    repository="owner/repository",
) as central:
    catalog = await central.agents()
    job = await central.submit_job(
        job_type="chat.completion",
        payload={"task": "general", "messages": [{"role": "user", "content": "Summarize this example."}], "max_tokens": 500},
        idempotency_key="stable-operation-id",
    )
```

Never put a tenant key in source code, logs, workflow artifacts, or committed `.env` files. Use repository-level GitHub Actions secrets or the target platform's secret manager.

## Agent onboarding contract

A new agent must be added to the central registry with a stable ID, owner/team, version, declared scopes, execution mode, supported capabilities, and operational state. Its implementation must use a reviewed in-process adapter or a signed, isolated plugin runtime. It must not be loaded from an arbitrary repository URL or execute untrusted repository code inside the API process.

Before an agent is marked `available`, it needs:
1. explicit input/output schema and versioning;
2. tenant and repository authorization;
3. idempotency and bounded timeouts;
4. cost/quota policy enforcement before provider calls;
5. bounded retries and cancellation;
6. structured, secret-free audit events;
7. unit, integration, and isolation tests;
8. health and operational ownership.

## Migration strategy for other repositories

1. Keep each repository's product UI, domain data, and business rules in that repository.
2. Move shared model/provider selection, agent catalog, central task queue, and cross-repository policy to this control plane.
3. Replace local provider API calls with the central SDK only after a repository-specific integration PR and tenant key are ready.
4. Migrate one repository at a time; retain a rollback path until central health and usage are verified.
5. Do not delete old local integrations until equivalent central behavior is proven in production.

## Current limitations

The first iteration provides discovery and a Python integration client. It does not yet implement dynamic agent installation, a full plugin sandbox, universal API adapters, cross-repository user SSO, or a graphical control-plane dashboard. Existing synchronous GitHub operator endpoints remain operator-only. These gaps must be closed in separate reviewed increments.

## Provider consolidation status

The manifest exposes the current provider integration state. AvalAI remains subject to authenticated zero-price metadata. FreeModel is available as an explicitly selected central provider: it reads the authenticated account model catalog, and the provider enforces whether free or prepaid plan tokens cover a request. The free plan covers six models; other models require a paid prepaid plan. OpenRouter, FreeLLMAPI, and Gemini remain planned integrations.


## Node.js SDK

For JavaScript/TypeScript repositories, a dependency-free Node.js client is provided at `sdk/node/koroush-central.mjs`. It uses native `fetch` (Node.js 18+), requires HTTPS for remote endpoints, and does not include tenant keys in thrown error messages.

```js
import { CentralAIClient } from "./sdk/node/koroush-central.mjs";

const central = new CentralAIClient({
  baseUrl: process.env.KOROUSH_CENTRAL_URL,
  tenantKey: process.env.KOROUSH_TENANT_API_KEY,
  repository: "owner/repository",
});

const agents = await central.agents();
const job = await central.submitJob({
  jobType: "chat.completion",
  idempotencyKey: "stable-operation-id",
  payload: {
    task: "general",
    messages: [{ role: "user", content: "Summarize this example." }],
    max_tokens: 500,
  },
});
```

The SDK does not create tenant keys. Provision each repository/team identity through the operator-controlled onboarding process and store the resulting key only in that repository's secret manager.


## Public vs operator API discovery

The public `/api/platform/manifest` deliberately omits operator-only endpoints. Authenticated tenant callers of `/api/apis` see only the tenant-safe API surface compatible with their scopes; callers with the configured `X-Admin-Key` can inspect the full operator catalog. This is discovery metadata, not a grant of access: every API still enforces its own authentication and authorization at request time.


## First executable central text agents

The durable worker currently supports two job types: `chat.completion` and `agent.execute`. The latter dispatches only to four fixed, in-process handlers; it never imports code or downloads plugins from tenant repositories:

| Agent ID | Required payload fields | Purpose |
|---|---|---|
| `koroush.text-summarizer` | `text` | Faithful bounded text summary |
| `koroush.text-translator` | `text`, `target_language` | Translation into a requested language |
| `koroush.text-classifier` | `text`, `labels` (2–20 unique labels) | Classification against a finite label set |

All three require a tenant key with both `jobs:enqueue` and `inference:chat`. These scopes are checked at submission and revalidated immediately before worker execution. The shared model router, zero-cost evidence checks, quota ledger, encrypted payload storage, idempotency, lease fencing, and tenant-bound result retrieval remain in force.

Example job body for the summarizer:

```json
{
  "repository": "owner/repository",
  "job_type": "agent.execute",
  "idempotency_key": "summary-2026-11-24-001",
  "payload": {
    "agent_id": "koroush.text-summarizer",
    "text": "The source text to summarize..."
  },
  "max_attempts": 3
}
```

Submit it to `POST /api/jobs` with `X-Tenant-Key`. The result is available through the existing tenant-scoped `GET /api/jobs/{job_id}` endpoint. The `koroush.research-brief` agent also provides a bounded, evidence-grounded first research capability for Forex, YouTube, PTC, and NFT. It analyzes only caller-supplied source excerpts; it does not browse, fetch current market data, verify external claims, or perform domain actions. Domain-specific ingestion and decision agents remain separate future work.


SDK convenience methods are available for fixed agent execution. In Python, call `await central.submit_agent(agent_id="koroush.text-summarizer", payload={"text": "..."}, idempotency_key="summary-001")`. In Node.js, call `await central.submitAgent({agentId: "koroush.text-summarizer", payload: {text: "..."}, idempotencyKey: "summary-001"})`. The SDK pins the chosen agent ID in the request body; callers cannot override it through payload fields.


The three text agents are intentionally labeled `limited`, not production-ready: their handler code and tests are present, but execution still depends on the opt-in durable worker, encrypted payload key, tenant-auth configuration, and a currently eligible provider/model. Do not mark them fully available until the central runtime passes readiness and an end-to-end tenant job is verified in the deployed environment.

## OpenAI-compatible tenant model API

When the central runtime is configured with `LLM_PROVIDER=freemodel`, an approved repository can list the account's available models at `GET /api/llm/v1/models` and send a chat completion to `POST /api/llm/v1/chat/completions`. Use the repository's tenant key as a Bearer token and send its exact identity in `X-Repository`. The tenant key needs the central `inference:chat` scope. The service checks that the selected model ID appears in FreeModel's live account catalog, then sends the request through the central repository quota and usage ledger.

The endpoint follows the OpenAI chat-completions shape and works with OpenAI-compatible SDKs. FreeModel API credentials never leave the central runtime. All catalog models are selectable, but a free account can run only the six free-plan models; paid models require prepaid plan tokens and are rejected by FreeModel otherwise. The central service never purchases or renews plans.

## Versioned agent I/O contracts

Executable text agents use a central, versioned contract registry in `app/agent_contracts.py`. Each catalog entry publishes `contract_version: 1`. Requests may omit `schema_version` for backward-compatible v1 behavior, or send `schema_version: 1` explicitly. Unsupported versions, unknown fields, unknown agent IDs, missing required fields, and oversized inputs are rejected before model routing.

| Agent | v1 input | Bounds |
|---|---|---|
| `koroush.text-summarizer` | `text` | 12,000 source characters |
| `koroush.text-translator` | `text`, `target_language` | 12,000 source characters; target up to 80 characters |
| `koroush.text-classifier` | `text`, `labels` | 12,000 source characters; 2–20 unique labels, each up to 80 characters |
| `koroush.research-brief` | `domain`, `evidence` | 1–8 source items; 5,000 characters per item; 20,000 combined characters; 48 KiB UTF-8 total |

The stable output envelope is `{ "agent_id": "...", "output": { ... } }`. The output envelope is checked before the job result is accepted. These contracts do not expose arbitrary tools, URLs, Python modules, shell execution, provider selection, or remote plugin loading. Existing v1 requests remain compatible when the schema version is omitted.

A future incompatible contract must use a new explicit version and tests; it must not silently reinterpret an existing v1 request. Consuming repositories should pin the contract version they have tested and fail closed when the central manifest advertises an unsupported version.

Both official SDK `submit_agent` / `submitAgent` helpers pin `schema_version: 1` explicitly. Direct HTTP clients should also send this field to make their compatibility requirement explicit; omitting it remains supported as a v1 compatibility default.


## Evidence-grounded domain research brief

The limited `koroush.research-brief` agent accepts `domain` (`forex`, `youtube`, `ptc`, or `nft`) and 1–8 caller-supplied evidence objects containing only `source_id` and `text`. Each excerpt is limited to 5,000 characters, the combined evidence to 20,000 characters, and the UTF-8 payload to 48 KiB. Optional provenance fields include publisher, HTTPS source URL, and timezone-aware observation timestamp. The service fingerprints each excerpt with SHA-256 and classifies timestamp freshness as fresh (24 hours), recent (7 days), stale, or unknown. This is metadata validation only: URLs are never fetched, timestamps are caller-supplied, and credibility remains explicitly unverified. Source IDs must be unique. It routes through the same durable worker, tenant authorization, zero-cost guard, quota ledger, and encrypted payload lifecycle as other agents.

The report is instructed to distinguish evidence-backed findings, cautious inferences, contradictions, and evidence gaps, and to reference only supplied source IDs. It must not invent facts, trend claims, prices, payout status, or trade instructions. The agent performs no external browsing or source verification; callers must collect and assess evidence separately. All four downstream integration profiles list this agent as a shared capability, while their high-impact operations remain blocked and profile execution remains `not-enabled`.


## Evidence provenance and freshness

The research input accepts optional `publisher`, `source_url`, and `observed_at` fields per evidence item. Source URLs must use HTTPS and cannot embed credentials; the service does not fetch or dereference them. Observation timestamps must be ISO-8601 with an explicit timezone. The service computes a SHA-256 fingerprint of the supplied text and labels timestamp age as fresh (up to 24 hours), recent (up to 7 days), stale, or unknown.

These checks improve traceability but do not verify publisher identity, URL ownership, source authenticity, or factual accuracy. Caller-supplied timestamps can be wrong. Credibility is always reported as unverified. The agent receives the fingerprint and freshness label, not the source URL, and is instructed not to treat freshness as proof of correctness.


## Tenant evidence provenance registry

The central service exposes a metadata-only evidence registry for downstream collectors and research workflows:

- `POST /api/evidence` requires tenant scopes `evidence:write` and accepts one bounded record for Forex, YouTube, PTC, or NFT.
- `GET /api/evidence?repository=owner/repository&domain=forex` requires `evidence:read` and returns only the authenticated tenant's records.
- Each record stores source ID, content SHA-256, character count, publisher label, source hostname, caller-supplied observation time, freshness label, and registration time.
- The source text and full URL are deliberately not stored. Downstream agents still receive evidence text through their encrypted job payloads.
- Repeating the same tenant/repository/domain/source ID and same content hash is idempotent. Reusing that identity with different content returns HTTP 409.
- Evidence scopes must be explicitly granted to a tenant key; existing keys do not gain these scopes automatically.

This is an evidence receipt/provenance index, not a web crawler, source-authentication service, or factual verification system. A collector remains responsible for safe retrieval and supplying truthful timestamps. URL values are validated as HTTPS but never fetched by this API.
