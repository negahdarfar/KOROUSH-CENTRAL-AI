# Verified multi-provider dispatch

The agent's chat-completion path now uses a provider-neutral OpenAI-compatible dispatcher. It can order configured AvalAI, OpenRouter, FreeLLMAPI and Gemini adapters and retries only transient network failures and HTTP 408/425/429/5xx statuses. Non-retryable 4xx responses stop immediately. Usage is recorded with the actual provider name.

## Zero-cost enforcement remains authoritative
A configured provider, an environment variable such as `*_COST_CLASS=free`, or a model name is not proof of zero price. Every attempt must match an exact provider/model pair in the trusted evidence map. AvalAI candidates still require explicit zero input/output pricing and chat capability in its authenticated catalog. When `LLM_PROVIDER=freemodel`, the service validates requested IDs against the authenticated FreeModel catalog and supports every model returned for the account. FreeModel enforces plan access: the free allowance covers six models; paid models need prepaid plan tokens. FreeModel is selected explicitly and is not an implicit AvalAI fallback.

Consequently:
- AvalAI may fail over across eligible catalog-confirmed-free models.
- OpenRouter, FreeLLMAPI and Gemini remain blocked unless an independently verified exact-model zero-price evidence source is added and tested.
- AvalAI never falls back to paid, unknown-price or non-chat models. FreeModel validates model IDs against the account catalog and enforces the account's plan.
- A requested model is subject to the same exact evidence check.
- One internal quota reservation covers the attempt sequence and is finalized once on success or cancelled on failure.

## Adapter compatibility
The current adapters use the OpenAI-compatible `/chat/completions` contract. Provider-specific non-compatible APIs and non-chat surfaces require separate adapters and contract tests. The generic adapter must not be interpreted as proof that every provider's account, model or endpoint is currently available.

## Production boundary
Provider secrets are not included in this PR. FreeModel is not active until Railway sets `LLM_PROVIDER=freemodel` and deploys the reviewed change. Provider/model eligibility depends on runtime catalog evidence and provider plan enforcement.
