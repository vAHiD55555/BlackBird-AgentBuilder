# Self-Hosted Model Decision (2026-12-14)

## Decision
BlackBird Guardian must be **self-hosted-model-first**. Do not make a commercial hosted LLM API a critical dependency. Keep the LLM provider interface pluggable, but the default production path is a model we control and serve ourselves.

## Selected initial model
**Qwen/Qwen3-8B**, using a 4-bit quantized build for the first deployment experiment.

Why this model:
- Apache-2.0 license shown on the official Hugging Face model card.
- Official model card describes multilingual support (100+ languages), reasoning/non-reasoning modes, and agent/tool-calling capabilities.
- Official model card documents serving with vLLM or SGLang and local use with Ollama/llama.cpp.
- 8B is a practical first quality/compute compromise for Persian conversation and tool orchestration; it is not guaranteed to be sufficient until evaluated on Guardian's real tasks.

Official links:
- Model: https://huggingface.co/Qwen/Qwen3-8B
- GGUF quantized variants: https://huggingface.co/Qwen/Qwen3-8B-GGUF
- vLLM: https://docs.vllm.ai/
- Ollama: https://ollama.com/

## Important infrastructure separation
1. **Model artifact storage:** store pinned model files in an object store or private model repository under owner control. Keep a checksum/manifest and license copy. Do not put multi-GB weights in the Git source repository.
2. **Inference runtime:** load the pinned model onto a GPU machine when serving. Storage is not compute: keeping weights on a cheap disk does not make Hostless able to run inference.
3. **Guardian control plane:** Hostless may run the lightweight Python API, chat UI, scheduler and worker if its current plan limits fit. It is not the LLM inference host.
4. **BlackBird Core:** stays separate and paper-only in v0.1.

## Runtime choice
- Start with **llama.cpp server** for a GGUF Q4_K_M model if the selected GPU/CPU host supports it. It is relatively portable and exposes an HTTP API.
- Use **vLLM** when a suitable NVIDIA/AMD GPU environment is available and throughput/concurrency justify it. vLLM supports GPU backends and an OpenAI-compatible serving interface.
- Keep a provider-neutral OpenAI-compatible adapter in Guardian so runtime can change without rewriting the agent.

## Hardware guidance (planning estimates, not guarantees)
- Qwen3-8B Q4 GGUF: allow roughly 6-8 GB of available RAM/VRAM for weights plus additional headroom for KV cache, runtime and context. A 8-12 GB GPU is a sensible starting target for single-user modest context; 12-16 GB is more comfortable. Actual needs depend on quantization, context length, concurrency and runtime.
- CPU-only execution is possible on adequate RAM but may be too slow for a continuously interactive operations agent.
- Hostless Free is not an inference target: official current plan documentation lists a small shared CPU/RAM pool and no dedicated GPU/VM on Free. Use it only for the lightweight control plane if verified.

## Deployment strategy
**Phase A — build now without GPU dependency**
- Implement Guardian against a mock OpenAI-compatible endpoint.
- Add a self-hosted inference adapter and health checks.
- Add model manifest, quantization, context, timeout and concurrency settings.
- Build evaluation tests in Persian and English for tool selection, JSON schema adherence, safe refusals and script-proposal behavior.
- Keep all execution authorization in deterministic Python policy code.

**Phase B — obtain compute independently**
- Select a GPU host only after checking payment access, region eligibility, sanctions/export terms, data location, persistent disk, network ingress/egress, hourly cost and shutdown controls.
- Keep model files in independently controlled object storage; copy/cache to the GPU host at startup.
- Do not choose a vendor based only on a free credit offer or a temporary free notebook.

**Phase C — validate**
- Test real Persian chat, tool calling, long-running conversation, structured output, restart recovery, latency and cost.
- If Qwen3-8B fails the acceptance benchmark, test a larger Qwen-family model or a second model; do not silently assume success.
- A small classifier may be added later, but market regime and risk gates must remain deterministic/observable.

## Model download instruction
No download is required now. First implement the runtime adapter and benchmark. Download the GGUF Q4_K_M artifact only when a GPU/host or local test machine with adequate storage and memory has been selected. Pin the exact revision and verify checksums.

## Security
- The model never owns credentials, permissions, risk limits or final execution authority.
- Model output is untrusted input. Validate every tool call against schemas and policy.
- Never expose the inference server publicly without TLS, authentication and rate limits.
- Do not store prompts containing exchange secrets.
