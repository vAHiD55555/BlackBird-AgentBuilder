# Model Strategy and Deployment Guidance

## Recommended approach
Use a hosted conversational LLM through a provider adapter. Do **not** download model weights for the first deployment.

Why:
- Small free hosting plans cannot realistically serve modern LLM weights with useful latency.
- Model downloads consume storage and RAM; Hostless free-resource claims must be verified before depending on them.
- Keeping the LLM external makes the Guardian service lightweight and allows model replacement without changing the orchestrator.
- The model must never be the final authority for permissions, risk, or execution.

## Model roles
- Conversational/planning model: Persian conversation, task decomposition, explanations, tool selection, and script drafting.
- Optional fast classifier: structured regime interpretation or event categorization. This can initially be deterministic Python; add a separate model only after evaluation proves value.
- Jev/JEV: not selected yet. The exact product/model identity, API, licensing, availability, and structured-output capability must be verified before integration. Do not assume it is a conversational LLM.
- Python policy/risk engine: authoritative, deterministic enforcement.

## Provider adapter contract
Implement a generic interface for:
- chat(messages, tools, response_schema)
- model metadata/capability discovery where supported
- timeout, retry and rate-limit handling
- token/cost accounting
- redaction of secrets and sensitive account data
- provider fallback only when policy and conversation state permit it

Provider credentials are environment secrets, never committed.

## Do models need downloading?
No model download is required for the initial Hostless deployment. Downloading weights is not recommended. The app calls a hosted model API. If later testing a local model, do it on a separate machine with adequate RAM/storage and keep it optional.

## Candidate documentation links
- OpenAI API models: https://platform.openai.com/docs/models
- OpenAI API quickstart: https://platform.openai.com/docs/quickstart
- Google Gemini API docs: https://ai.google.dev/gemini-api/docs
- Groq API docs: https://console.groq.com/docs/quickstart

These are documentation/API entry points, not a promise of free access or availability from the user's network. Check regional access, account eligibility, pricing, quotas, and payment requirements before choosing a provider.

## Initial implementation
Build the provider adapter and a mock provider first. Do not block core engineering on model selection. Use deterministic test fixtures for market regimes and tool workflows.
