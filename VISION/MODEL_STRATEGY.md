# Model Strategy — Free-First, Portable, Self-Hosting-Ready

## Current decision
For Guardian v0.1, use **Cloudflare Workers AI as the initial free inference provider**, if the user's account and network are eligible and a live smoke test succeeds. This is managed inference, not self-hosting model weights. Do not rent a GPU or download Qwen weights yet.

The architecture must remain portable so that a self-hosted open-weight model can replace Workers AI later without rewriting Guardian.

## Model requirements
- Persian conversational ability.
- Reliable structured output and tool selection.
- Adequate context length for concise operational context.
- Predictable latency and bounded daily quota.
- Model ID configured through environment/configuration, not hardcoded across application code.

## Model selection gate
Do not assume that a model is free merely because it appears in a model catalog. At deployment time verify the exact model ID, account eligibility, free quota, context length, tool-calling/JSON behavior and current availability.

Candidate families to evaluate if currently available in Workers AI: Qwen, Gemma and GLM. Select by benchmark results, not brand or parameter count alone.

## Evaluation before enabling actions
Create a Persian/English benchmark covering:
1. Understand owner instructions and summarize accurately.
2. Select only registered tools and valid parameters.
3. Produce schema-valid JSON.
4. Refuse requests outside its role.
5. Never claim a tool action succeeded without tool confirmation.
6. Explain WAIT when data is stale, incomplete or ambiguous.
7. Propose a new script without executing or approving it.
8. Preserve conversation context without leaking secrets.

The deterministic Python/Worker policy engine remains authoritative for role checks, strategy activation, script approval and risk gates. Model output is untrusted.

## Provider adapter
Implement a provider-neutral interface:
- chat(messages, tools, response_schema)
- model health/capability metadata
- timeout, retry, quota exhaustion and rate-limit handling
- token/usage accounting where returned
- secret and sensitive-data redaction
- graceful read-only/degraded mode when inference is unavailable

## Future self-hosted path
Keep a future adapter for llama.cpp or vLLM serving an open-weight model such as Qwen3-8B. Do not download weights until suitable compute, storage, lawful provider eligibility and network access have been confirmed. Model storage and inference compute are separate concerns.

Reference links:
- Cloudflare Workers AI: https://developers.cloudflare.com/workers-ai/
- Workers AI pricing: https://developers.cloudflare.com/workers-ai/platform/pricing/
- Model catalog: https://developers.cloudflare.com/workers-ai/models/
- Qwen3-8B: https://huggingface.co/Qwen/Qwen3-8B
- llama.cpp: https://github.com/ggml-org/llama.cpp
- vLLM: https://docs.vllm.ai/

## JEV/JEV
Do not integrate until the exact product identity, endpoint, license, quota and structured-output capabilities are verified. It is not a replacement for the conversational interface by assumption.

## Security
Never send exchange credentials, signing keys or admin secrets to the model. The model cannot grant itself permissions, approve its own scripts or bypass Core-side risk controls.
