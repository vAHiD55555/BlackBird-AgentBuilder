"""OpenAI-compatible chat adapter.

Covers self-hosted llama.cpp server, vLLM, Ollama, LM Studio and any hosted
endpoint that speaks /v1/chat/completions. The base URL and model are settings,
so switching provider is a configuration change, not a code change.
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

from ..contracts import ModelRequest, ModelResponse, ModelUnavailable
from .base import respond


class OpenAICompatibleProvider:
    def __init__(self, *, base_url: str, api_key: str, model: str,
                 timeout_s: float = 20.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_s = timeout_s
        self.name = "openai_compat"

    # ------------------------------------------------------------- health
    def health(self) -> tuple[bool, str]:
        if not self.base_url:
            return False, "base URL is not configured"
        url = f"{self.base_url}/models"
        try:
            with urllib.request.urlopen(self._request(url, method="GET"), timeout=5) as resp:
                return resp.status == 200, f"HTTP {resp.status} from {self.base_url}"
        except (urllib.error.URLError, socket.timeout, OSError) as exc:
            return False, f"unreachable: {type(exc).__name__}"

    # ------------------------------------------------------------ request
    def generate(self, request: ModelRequest) -> ModelResponse:
        if not self.base_url:
            raise ModelUnavailable("base URL is not configured")
        payload = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
            "stream": False,
        }
        body = json.dumps(payload).encode("utf-8")
        attempts = max(0, min(int(request.max_retries), 2)) + 1
        last_error = "unknown"
        for attempt in range(attempts):
            try:
                req = self._request(f"{self.base_url}/chat/completions", method="POST", body=body)
                with urllib.request.urlopen(req, timeout=request.timeout_s or self.timeout_s) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                text = data["choices"][0]["message"]["content"]
                usage = data.get("usage") or {}
                model = str(data.get("model") or self.model)
                return respond(text, self.name, model, usage)
            except urllib.error.HTTPError as exc:
                last_error = f"HTTP {exc.code}"
                if exc.code in (401, 403):
                    raise ModelUnavailable("inference rejected the credentials") from exc
                if exc.code == 429:
                    raise ModelUnavailable("inference quota or rate limit reached") from exc
                if exc.code < 500:
                    raise ModelUnavailable(f"inference error: {last_error}") from exc
            except (urllib.error.URLError, socket.timeout, KeyError, IndexError,
                    json.JSONDecodeError, OSError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            if attempt + 1 < attempts:
                continue
        raise ModelUnavailable(f"inference unavailable after {attempts} attempt(s): {last_error}")

    def _request(self, url: str, method: str = "POST", body: bytes | None = None):
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return urllib.request.Request(url, data=body, headers=headers, method=method)
