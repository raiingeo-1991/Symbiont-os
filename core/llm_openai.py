# core/llm_openai.py
# OpenAI-совместимый провайдер для llama-server.

import json
import urllib.request


class OpenAIProvider:
    name = "openai"

    def __init__(self, url="http://localhost:11434", model="qwen2.5", api_key=None,
                 max_tokens=512, temperature=0.7):
        self.url = url.rstrip("/")
        self.model = model
        # Ключ живёт только в памяти процесса: не пишется в файлы и не
        # показывается в статусе. Берётся из переменной окружения.
        self._api_key = api_key or None
        self.max_tokens = max_tokens
        self.temperature = temperature

    def __repr__(self):
        return f"OpenAIProvider(url={self.url!r}, model={self.model!r}, key={'да' if self._api_key else 'нет'})"

    @property
    def has_api_key(self):
        return self._api_key is not None

    def _headers(self, json_body=False):
        headers = {}
        if json_body:
            headers["Content-Type"] = "application/json"
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def is_available(self):
        try:
            req = urllib.request.Request(self.url + "/v1/models", headers=self._headers(), method="GET")
            with urllib.request.urlopen(req, timeout=3) as resp:
                return resp.status == 200
        except Exception:
            return False

    def list_models(self):
        try:
            req = urllib.request.Request(self.url + "/v1/models", headers=self._headers(), method="GET")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return [m.get("id", "?") for m in data.get("data", [])]
        except Exception:
            return []

    def chat(self, messages, timeout=120.0, max_tokens=None, temperature=None):
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
        }
        try:
            req = urllib.request.Request(
                self.url + "/v1/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers=self._headers(json_body=True),
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"]
        except Exception as e:
            return None
