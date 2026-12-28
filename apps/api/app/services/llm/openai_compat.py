"""OpenAI-compatible provider (Groq, OpenAI, local/self-hosted gateways like Needle).

Uses lightweight httpx directly so zero vendor SDK installation is required.
"""
from __future__ import annotations

import json
import re

import httpx

from .base import LLMClient, LLMResponse, ToolCall, ToolSpec

_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)


class OpenAICompatClient(LLMClient):
    name = "openai"

    def __init__(self, model: str, api_key: str = "", base_url: str = "", provider_name: str = "openai"):
        super().__init__(model)
        self.name = provider_name or "openai"
        self._api_key = (api_key or "").strip()
        self._base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self._init_error = ""
        self._timeout = httpx.Timeout(45.0, connect=10.0)

    @property
    def available(self) -> bool:
        return bool(self._api_key) or ("localhost" in self._base_url or "127.0.0.1" in self._base_url)

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json", "User-Agent": "BX-Nexus/1.0"}
        if self._api_key:
            h["Authorization"] = f"Bearer {self._api_key}"
        return h

    def list_models(self) -> list[str]:
        if not self.available:
            return []
        try:
            with httpx.Client(timeout=self._timeout) as client:
                r = client.get(f"{self._base_url}/models", headers=self._headers())
                if r.status_code != 200:
                    return []
                data = r.json().get("data") or []
                return sorted(str(m.get("id")) for m in data if m.get("id"))
        except Exception as e:
            self._init_error = f"{type(e).__name__}: {e}"
            return []

    def generate(self, messages: list[dict], tools: list[ToolSpec],
                 system: str = "") -> LLMResponse:
        if not self.available:
            return LLMResponse(provider=self.name, model=self.model,
                               error=self._init_error or f"{self.name} client not configured")
        payload = list(messages)
        if system:
            payload = [{"role": "system", "content": system}] + payload
        body: dict = {
            "model": self.model,
            "messages": payload,
            "temperature": 0.0,
        }
        if tools:
            body["tools"] = [{
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            } for t in tools]
            body["tool_choice"] = "auto"

        try:
            with httpx.Client(timeout=self._timeout) as client:
                r = client.post(f"{self._base_url}/chat/completions", headers=self._headers(), json=body)
            if r.status_code != 200:
                err_txt = r.text[:260]
                try:
                    err_obj = r.json().get("error")
                    if isinstance(err_obj, dict) and err_obj.get("message"):
                        err_txt = f"{r.status_code} {err_obj['message']}"
                except Exception:
                    pass
                return LLMResponse(provider=self.name, model=self.model, error=f"HTTP {r.status_code}: {err_txt}")
            data = r.json()
        except Exception as e:
            return LLMResponse(provider=self.name, model=self.model,
                               error=f"{type(e).__name__}: {e}")

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        calls: list[ToolCall] = []
        for tc in (msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            except Exception:
                args = {}
            if fn.get("name"):
                calls.append(ToolCall(name=fn["name"], args=args, id=str(tc.get("id") or "")))

        raw_text = str(msg.get("content") or "")
        clean_text = _THINK_RE.sub("", raw_text).strip()
        usage = data.get("usage") or {}
        return LLMResponse(
            text=clean_text,
            tool_calls=calls,
            provider=self.name,
            model=self.model,
            finish_reason=str(choice.get("finish_reason") or ""),
            usage={
                "input_tokens": usage.get("prompt_tokens"),
                "output_tokens": usage.get("completion_tokens"),
            },
        )
