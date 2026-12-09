"""LLMProvider, OllamaProvider (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import json
import urllib.request

from core.constants import DEFAULT_LLM_MODEL, DEFAULT_LLM_URL


class LLMProvider:
    name = "base"
    def is_available(self): return False
    def chat(self, messages, timeout=60.0): return None
    def list_models(self): return []


class OllamaProvider(LLMProvider):
    name = "ollama"
    def __init__(self, url=DEFAULT_LLM_URL, model=DEFAULT_LLM_MODEL):
        self.url = url.rstrip("/"); self.model = model

    def _post(self, path, payload, timeout):
        try:
            req = urllib.request.Request(self.url + path,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception: return None

    def _get(self, path, timeout=5.0):
        try:
            req = urllib.request.Request(self.url + path, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception: return None

    def is_available(self): return self._get("/api/tags", timeout=3.0) is not None

    def list_models(self):
        d = self._get("/api/tags")
        if not d: return []
        return [m.get("name", "?") for m in d.get("models", [])]

    def chat(self, messages, timeout=60.0):
        payload = {"model": self.model, "messages": messages, "stream": False}
        d = self._post("/api/chat", payload, timeout)
        if not d: return None
        return d.get("message", {}).get("content", "")
