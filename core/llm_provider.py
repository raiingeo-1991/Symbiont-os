"""LLMProvider, OllamaProvider (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import json
import urllib.request

from core.constants import DEFAULT_LLM_MODEL, DEFAULT_LLM_URL
from core.utils import model_text, read_reply


class LLMProvider:
    name = "base"
    def is_available(self): return False
    def chat(self, messages, timeout=60.0, max_tokens=None, temperature=None): return None
    def list_models(self): return []


class OllamaProvider(LLMProvider):
    name = "ollama"
    can_think = True
    def __init__(self, url=DEFAULT_LLM_URL, model=DEFAULT_LLM_MODEL, max_tokens=None, temperature=None,
                 thinking=False):
        self.thinking = bool(thinking)
        self.last_problem = None    # почему последний chat не дал ответа
        self.url = url.rstrip("/"); self.model = model
        # None = настройки самой Ollama (как было раньше).
        self.max_tokens = max_tokens; self.temperature = temperature

    def _post(self, path, payload, timeout):
        try:
            req = urllib.request.Request(self.url + path,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(read_reply(resp, timeout))
        except Exception: return None

    def _get(self, path, timeout=5.0):
        try:
            req = urllib.request.Request(self.url + path, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(read_reply(resp, timeout))
        except Exception: return None

    def is_available(self): return self._get("/api/tags", timeout=3.0) is not None

    def list_models(self):
        d = self._get("/api/tags")
        models = d.get("models") if isinstance(d, dict) else None
        return [str(m.get("name", "?")) for m in models if isinstance(m, dict)] if isinstance(models, list) else []

    def chat(self, messages, timeout=60.0, max_tokens=None, temperature=None, think=None):
        payload = {"model": self.model, "messages": messages, "stream": False}
        # Размышления тратят тот же лимит, что и ответ: по умолчанию отвечаем сразу.
        think = self.thinking if think is None else bool(think)
        if not think: payload["think"] = False
        self.last_problem = None
        options = {}
        n = self.max_tokens if max_tokens is None else max_tokens
        t = self.temperature if temperature is None else temperature
        if n is not None: options["num_predict"] = n
        if t is not None: options["temperature"] = t
        if options: payload["options"] = options
        d = self._post("/api/chat", payload, timeout)
        message = d.get("message") if isinstance(d, dict) else None
        if not isinstance(message, dict):
            self.last_problem = "no_answer"
            return None
        answer = model_text(message.get("content"))
        if not answer.strip():
            self.last_problem = "limit" if d.get("done_reason") == "length" else "no_answer"
        return answer
