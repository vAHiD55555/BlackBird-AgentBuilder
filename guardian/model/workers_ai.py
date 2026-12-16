"""Cloudflare Workers AI adapter — optional, never the foundation.

Isolation rule: the REST URL is the only Cloudflare knowledge in Guardian.
Removing this file and setting GUARDIAN_MODEL_PROVIDER to another value changes
nothing in policy, orchestration, audit or Core integration.

Account id and token come from environment secrets. No model name is hardcoded:
GUARDIAN_MODEL_ID is required and chosen after a live smoke test.
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

from ..contracts import ModelRequest, ModelResponse, ModelUnavailable
from .base import respond

API_ROOT = "https://api.cloudflare.com/client/v4"


class WorkersAIProvider:
    def __init__(self, *, account_id: str, api_token: str, model: str,
                 timeout_s: float = 20.0) -> None:
        self.account_id = account_id
        self.api_token = api_token
        self.model = model
        self.timeout_s = timeout_s
        self.name = "workers_ai"

    def health(self) -> tuple[bool, str]:
        if not (self.account_id and self.api_token and self.model):
            return False, "Workers AI needs account id, API token and model id"
        return True, f"configured for model {self.model} (live call not yet made)"

    def generate(self, request: ModelRequest) -> ModelResponse:
        if not (self.account_id and self.api_token and self.model):
            raise ModelUnavailable("Workers AI is not configured")
        url = f"{API_ROOT}/accounts/{self.account_id}/ai/run/{self.model}"
        payload = {
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
        }
        body = json.dumps(payload).encode("utf-8")
        attempts = max(0, min(int(request.max_retries), 2)) + 1
        last_error = "unknown"
        for attempt in range(attempts):
            try:
                req = urllib.request.Request(
                    url, data=body, method="POST",
                    headers={
                        "Authorization": f"Bearer {self.api_token}",
                        "Content-Type": "application/json",
                    },
                )
                with urllib.request.urlopen(req, timeout=request.timeout_s or self.timeout_s) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if not data.get("success", True):
                    raise ModelUnavailable("Workers AI reported failure")
                text = self._text_from(data.get("result"))
                usage = (data.get("result") or {}).get("usage") if isinstance(data.get("result"), dict) else {}
                return respond(text, self.name, self.model, usage or {})
            except urllib.error.HTTPError as exc:
                last_error = f"HTTP {exc.code}"
                if exc.code in (401, 403):
                    raise ModelUnavailable("Workers AI rejected the token") from exc
                if exc.code in (429, 402):
                    raise ModelUnavailable("Workers AI quota or rate limit reached") from exc
                if exc.code < 500:
                    raise ModelUnavailable(f"Workers AI error: {last_error}") from exc
            except (urllib.error.URLError, socket.timeout, json.JSONDecodeError, OSError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            if attempt + 1 < attempts:
                continue
        raise ModelUnavailable(f"Workers AI unavailable after {attempts} attempt(s): {last_error}")

    @staticmethod
    def _text_from(result) -> str:
        if isinstance(result, dict):
            if isinstance(result.get("response"), str):
                return result["response"]
            choices = result.get("choices")
            if isinstance(choices, list) and choices:
                message = choices[0].get("message") or {}
                if isinstance(message.get("content"), str):
                    return message["content"]
        if isinstance(result, str):
            return result
        raise ModelUnavailable("unexpected Workers AI response shape")
