# core/llm_openai.py
# OpenAI-совместимый провайдер для llama-server.

import ipaddress
import json
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from core.utils import model_text, read_reply

_CLOSED_THOUGHTS = re.compile(r"^\s*<think>.*?</think>\s*", re.DOTALL)
_OPEN_THOUGHTS = re.compile(r"^\s*<think>.*\Z", re.DOTALL)


def without_thoughts(text):
    """Ответ без размышлений, если сервер прислал их вместе с ответом."""
    text = _CLOSED_THOUGHTS.sub("", str(text or ""))
    return _OPEN_THOUGHTS.sub("", text)


class OpenAIProvider:
    name = "openai"
    can_think = True
    # Лимит, когда владелец просит подумать или обычного лимита не хватило на ответ.
    THINKING_TOKENS = 4096

    def __init__(self, url="http://localhost:11434", model="qwen2.5", api_key=None,
                 max_tokens=512, temperature=0.7, thinking=False):
        self.url = url.rstrip("/")
        self.model = model
        # Думающая модель тратит на размышления тот же лимит, что и на ответ. При
        # обычном лимите она часто не успевает ответить и присылает пустоту, поэтому
        # местную модель по умолчанию просим отвечать сразу.
        self.thinking = bool(thinking)
        self._send_effort = True
        # Почему последний chat не дал ответа: limit | no_answer | http <код>; None — ответ есть.
        self.last_problem = None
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
                data = json.loads(read_reply(resp, 5))
                return [m.get("id", "?") for m in data.get("data", [])]
        except Exception:
            return []

    def _is_local(self):
        host = (urlparse(self.url).hostname or "").lower()
        if host == "localhost":
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def _ask(self, payload, timeout):
        """Один запрос: (ответ, причина остановки). Ответ None — запрос не удался."""
        try:
            req = urllib.request.Request(
                self.url + "/v1/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers=self._headers(json_body=True),
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                choice = json.loads(read_reply(resp, timeout))["choices"][0]
                return model_text(choice["message"]["content"]), str(choice.get("finish_reason") or "")
        except urllib.error.HTTPError as exc:
            self.last_problem = f"http {exc.code}"
            return None, self.last_problem
        except Exception:
            self.last_problem = "no_answer"
            return None, self.last_problem

    def chat(self, messages, timeout=120.0, max_tokens=None, temperature=None, think=None):
        """Ответ модели или None. think=True — дать подумать, None — как настроил владелец."""
        self.last_problem = None
        think = self.thinking if think is None else bool(think)
        limit = self.max_tokens if max_tokens is None else max_tokens
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": max(limit, self.THINKING_TOKENS) if think else limit,
        }
        # Поле понимает Ollama; удалённым серверам его не посылаем: чужой может отказать.
        if not think and self._send_effort and self._is_local():
            payload["reasoning_effort"] = "none"
        deadline = time.monotonic() + timeout
        answer, reason = self._ask(payload, timeout)
        if answer is None and reason == "http 400" and "reasoning_effort" in payload:
            self._send_effort = False       # этот сервер такого поля не знает
            del payload["reasoning_effort"]
            answer, reason = self._ask(payload, max(1.0, deadline - time.monotonic()))
        if answer is None:
            return None
        text = without_thoughts(answer)
        if text.strip():
            self.last_problem = None
            return text
        left = deadline - time.monotonic()
        if reason == "length" and payload["max_tokens"] < self.THINKING_TOKENS and left > 5:
            payload["max_tokens"] = self.THINKING_TOKENS
            answer, reason = self._ask(payload, left)
            text = without_thoughts(answer)
            if text.strip():
                self.last_problem = None
                return text
        self.last_problem = "limit" if reason == "length" else (self.last_problem or "no_answer")
        return None
