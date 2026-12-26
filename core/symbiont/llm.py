"""LLM и разговор: настройки модели, включение и выключение, converse, speak.

Вынесено из class Symbiont (symbiont_core.py) без изменения поведения.
Symbiont наследует LLMMixin, поэтому self здесь — это сам Symbiont.
"""
from __future__ import annotations

import re

from core import provenance, word_forms
from core.memory_record import in_sight, is_shown
from core.symbiont import _core
from core.utils import whole_text


class RemoteLLMGuard:
    """A remote LLM that asks the owner's permission on every single call.

    Revoking ``external_ai`` detaches remote providers through a permission
    listener. This guard is the second line: whoever still holds the provider
    (cognition, SCE, tools, a worker) cannot reach the remote host once the
    permission is gone, even if that detach failed half-way.
    """

    def __init__(self, provider, allowed, on_block=None, outbound_check=None):
        object.__setattr__(self, "_provider", provider)
        object.__setattr__(self, "_allowed", allowed)
        object.__setattr__(self, "_on_block", on_block)
        # outbound_check(payload) -> list of canary kinds found (empty: clean).
        object.__setattr__(self, "_outbound_check", outbound_check)

    def _permitted(self, what):
        try:
            if self._allowed():
                return True
        except Exception:
            pass
        if self._on_block is not None:
            try:
                self._on_block(what)
            except Exception:
                pass
        return False

    def is_available(self):
        return self._permitted("is_available") and self._provider.is_available()

    def chat(self, *args, **kwargs):
        if not self._permitted("chat"):
            return None
        check = self._outbound_check
        if check is not None:
            try:
                leaked = check({"args": args, "kwargs": kwargs})
            except Exception:
                leaked = ["check_failed"]  # fail closed: do not send what was not checked
            if leaked:
                if self._on_block is not None:
                    try:
                        self._on_block("canary")
                    except Exception:
                        pass
                return None
        return self._provider.chat(*args, **kwargs)

    def list_models(self):
        if not self._permitted("list_models"):
            return []
        return self._provider.list_models()

    @property
    def guarded_provider(self):
        return self._provider

    def __getattr__(self, name):
        return getattr(self._provider, name)

    def __setattr__(self, name, value):
        setattr(self._provider, name, value)

    def __repr__(self):
        return f"RemoteLLMGuard({self._provider!r})"


class LLMMixin:
    LLM_KEY_ENV_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")

    LLM_MAX_TOKENS_RANGE = (16, 32768)

    LLM_TEMPERATURE_RANGE = (0.0, 2.0)

    @staticmethod
    def _llm_is_local_url(url):
        """Return True only for loopback LLM endpoints owned by this device."""
        from urllib.parse import urlparse
        import ipaddress
        try:
            host = (urlparse(str(url).strip()).hostname or "").lower()
            if host == "localhost":
                return True
            return bool(host and ipaddress.ip_address(host).is_loopback)
        except (ValueError, TypeError):
            return False

    def _llm_external_ai_allowed(self):
        permissions = getattr(self, "permissions", None)
        return bool(permissions is not None and permissions.check("external_ai"))

    def _llm_guard_blocked(self, what):
        self._llm_error = "Удалённая LLM заблокирована: разрешение external_ai не предоставлено"
        if getattr(self, "_llm_block_logged", False):
            return
        self._llm_block_logged = True
        try:
            self.journal.append("llm.external_call_blocked", {"call": str(what)})
        except Exception:
            pass

    def _llm_for_consumers(self, provider):
        """What cognition and tools receive: remote providers come guarded."""
        if provider is None or self._llm_is_local_url(getattr(provider, "url", "")):
            return provider
        self._llm_block_logged = False
        return RemoteLLMGuard(provider, self._llm_external_ai_allowed, self._llm_guard_blocked,
                              outbound_check=self._llm_canary_check)

    def guarded_llm(self):
        """Модель для всех, кто пишет ей сам: SCE, автопилот, черновики, лечение иммунитета.

        Удалённая — только под охраной: на каждый вызов спрашивается external_ai, а в тексте ищутся ловушки.
        ``llm_provider`` — сам провайдер, он нужен для настроек и состояния. Писать через него нельзя,
        и за этим следит карта дверей (core/doors.py, raw_model_users).
        """
        provider = getattr(self, "llm_provider", None)
        held = getattr(self, "_llm_held", None)
        if held is None or held[0] is not provider:
            held = self._llm_held = (provider, self._llm_for_consumers(provider))
        return held[1]

    def _llm_canary_check(self, payload):
        """Canaries in what would go to a remote model (also a privacy guard)."""
        watch = getattr(self, "canaries", None)
        if watch is None:
            return []
        return watch.check(payload, "exit.remote_llm", "out")

    def _attach_llm(self, provider):
        consumer = self._llm_for_consumers(provider)
        self._tool_llm_adapter.set_provider(consumer)
        self.mind.connect_llm(consumer)

    def _detach_remote_llm(self, reason="permission_revoked"):
        """Stop runtime use of a remote provider without erasing owner config."""
        provider = getattr(self, "llm_provider", None)
        if provider is None or self._llm_is_local_url(getattr(provider, "url", "")):
            return False
        self.llm_provider = None
        self._llm_key_env = ""
        # Each holder is detached on its own: one failure must not leave the
        # others connected. The guard on remote providers covers what is left.
        failures = []
        adapter = getattr(self, "_tool_llm_adapter", None)
        if adapter is not None:
            try:
                adapter.set_provider(None)
            except Exception as exc:
                failures.append(f"tools: {type(exc).__name__}")
        mind = getattr(self, "mind", None)
        if mind is not None:
            try:
                mind.connect_llm(None)
            except Exception as exc:
                failures.append(f"mind: {type(exc).__name__}")
                try:
                    mind.llm = None
                except Exception:
                    pass
        self._llm_error = "Удалённая LLM отключена: разрешение external_ai не предоставлено"
        try:
            from urllib.parse import urlparse
            self.journal.append("llm.external_access_revoked", {
                "host": urlparse(getattr(provider, "url", "")).hostname or "",
                "model": getattr(provider, "model", ""),
                "reason": str(reason),
                "detach_failures": failures,
            })
        except Exception:
            pass
        return True

    def _save_llm_config(self, provider, url="", model="", settings=None):
        # В файл попадает только ИМЯ переменной с ключом, никогда сам ключ.
        data = {"provider": provider, "url": url, "model": model}
        data.update(settings or {})
        _core.atomic_write(self.root / "llm.json", _core.json.dumps(data, ensure_ascii=False, indent=2))

    def _llm_settings(self):
        p = self.llm_provider
        return {
            "max_tokens": getattr(p, "max_tokens", None),
            "temperature": getattr(p, "temperature", None),
            "thinking": bool(getattr(p, "thinking", False)),
            "api_key_env": getattr(self, "_llm_key_env", ""),
        }

    @classmethod
    def _check_llm_settings(cls, max_tokens=None, temperature=None):
        if max_tokens is not None:
            lo, hi = cls.LLM_MAX_TOKENS_RANGE
            if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or not lo <= max_tokens <= hi:
                raise ValueError(f"max_tokens — целое от {lo} до {hi}")
        if temperature is not None:
            lo, hi = cls.LLM_TEMPERATURE_RANGE
            if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) \
                    or not lo <= float(temperature) <= hi:
                raise ValueError(f"temperature — число от {lo:g} до {hi:g}")

    def _load_llm_config(self):
        cfg = self.root / "llm.json"
        if not cfg.exists():
            return
        try:
            d = _core.json.loads(cfg.read_text(encoding="utf-8"))
            provider = d.get("provider", "")
            url = d.get("url", _core.DEFAULT_LLM_URL)
            model = d.get("model", _core.DEFAULT_LLM_MODEL)
            if provider and self.llm_url_problem(url):
                return
            if provider in ("openai", "ollama") and not self._llm_is_local_url(url):
                if not self._llm_external_ai_allowed():
                    self._llm_error = (
                        "Удалённая LLM не подключена: сначала разреши external_ai "
                        "командой permission allow external_ai"
                    )
                    return
            max_tokens, temperature = d.get("max_tokens"), d.get("temperature")
            try:
                self._check_llm_settings(max_tokens, temperature)
            except ValueError:
                max_tokens = temperature = None
            thinking = d.get("thinking") is True
            key_env = d.get("api_key_env") or ""
            if key_env and not self.LLM_KEY_ENV_RE.match(key_env):
                return
            api_key = _core.os.environ.get(key_env) if key_env else None
            if key_env and not api_key:
                self._llm_error = f"нет ключа в переменной {key_env} — LLM не подключён"
                return
            self._llm_key_env = key_env
            if provider == "openai":
                kwargs = {"api_key": api_key, "thinking": thinking}
                if max_tokens is not None: kwargs["max_tokens"] = max_tokens
                if temperature is not None: kwargs["temperature"] = temperature
                self.llm_provider = _core.OpenAIProvider(url=url, model=model, **kwargs)
                self._attach_llm(self.llm_provider)
            elif provider == "ollama":
                self.llm_provider = _core.OllamaProvider(url=url, model=model,
                                                   max_tokens=max_tokens, temperature=temperature,
                                                   thinking=thinking)
                self._attach_llm(self.llm_provider)
                self._llm_error = None
        except Exception:
            pass

    @staticmethod
    def llm_url_problem(url):
        """None if the LLM address is acceptable, else a reason in plain words.

        Conversations go to this address, so plain http is allowed only to this
        device; anything else must be https. Other schemes (file:, ftp:) are refused.
        """
        from urllib.parse import urlparse
        try:
            parsed = urlparse(str(url).strip())
        except ValueError:
            return "адрес не разобран"
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "https" and host:
            return None
        if parsed.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
            return None
        if parsed.scheme == "http":
            return "незашифрованный http разрешён только для localhost — используй https"
        return f"схема «{parsed.scheme or 'нет'}» не поддерживается — нужен https"

    def llm_enable(self, url=_core.DEFAULT_LLM_URL, model=_core.DEFAULT_LLM_MODEL, api_key_env=""):
        provenance.guard("llm.connect")
        problem = self.llm_url_problem(url)
        if problem:
            return False, f"LLM не подключён: {problem}"
        if not self._llm_is_local_url(url) and not self._llm_external_ai_allowed():
            return False, (
                "Удалённая модель заблокирована разрешениями. Сначала выполни: "
                "permission allow external_ai"
            )
        api_key = None
        if api_key_env:
            if not self.LLM_KEY_ENV_RE.match(api_key_env):
                return False, "Имя переменной для ключа — латиница, цифры и _, например SYMBIONT_LLM_KEY"
            api_key = _core.os.environ.get(api_key_env)
            if not api_key:
                return False, (f"Переменная {api_key_env} пуста. Задай её в Termux сам "
                               f"(не в чате) и перезапусти симбионта.")
        if _core.OpenAIProvider is not None:
            p = _core.OpenAIProvider(url=url, model=model, api_key=api_key)
            if p.is_available():
                self.llm_provider = p
                self._llm_key_env = api_key_env
                self._attach_llm(p)
                self._save_llm_config("openai", url, model, self._llm_settings())
                self._llm_error = None
                self._llm_event("llm.connected", url, model, api_key_env)
                key_note = f" (ключ из {api_key_env})" if api_key_env else ""
                return True, f"LLM: {url} / {model}{key_note}"
        if api_key_env:
            return False, f"LLM недоступен по {url} с ключом из {api_key_env}"
        p = _core.OllamaProvider(url=url, model=model)
        if not p.is_available():
            return False, f"LLM недоступен по {url}"
        self.llm_provider = p
        self._attach_llm(p)
        self._llm_key_env = ""
        self._save_llm_config("ollama", url, model, self._llm_settings())
        self._llm_error = None
        self._llm_event("llm.connected", url, model)
        return True, f"Ollama: {url} / {model}"

    def llm_configure(self, max_tokens=None, temperature=None, thinking=None):
        """Изменить длину ответа, температуру и размышления подключённого LLM."""
        provenance.guard("llm.settings")
        if self.llm_provider is None:
            raise ValueError("LLM не подключён: сначала llm on <url> <model>")
        self._check_llm_settings(max_tokens, temperature)
        p = self.llm_provider
        if max_tokens is not None:
            p.max_tokens = max_tokens
        if temperature is not None:
            p.temperature = float(temperature)
        if thinking is not None:
            p.thinking = bool(thinking)
        self._save_llm_config(p.name, getattr(p, "url", ""), getattr(p, "model", ""),
                              self._llm_settings())
        return self._llm_settings()

    def _llm_event(self, kind, url="", model="", key_env=""):
        """Where the owner's texts may go is history: host and model, never the key or path."""
        from urllib.parse import urlparse
        host = urlparse(url).hostname or "" if url else ""
        try:
            self.journal.append(kind, {"host": host, "model": model,
                                       "local": host in ("localhost", "127.0.0.1", "::1"),
                                       "key_from_env": bool(key_env)})
        except Exception:
            pass

    def llm_disable(self):
        provenance.guard("llm.connect")
        was = self.llm_provider
        self._llm_key_env = ""
        self.llm_provider = None
        self._tool_llm_adapter.set_provider(None)
        self.mind.connect_llm(None)
        self._save_llm_config("none")
        if was is not None:
            self._llm_event("llm.disconnected", getattr(was, "url", ""), getattr(was, "model", ""))

    def llm_status(self):
        if self.llm_provider is None:
            status = {"enabled": False}
            if getattr(self, "_llm_error", None):
                status["error"] = self._llm_error
            return status
        settings = self._llm_settings()
        return {
            "enabled": True,
            "name": self.llm_provider.name,
            "available": self.llm_provider.is_available(),
            "url": getattr(self.llm_provider, "url", "?"),
            "model": getattr(self.llm_provider, "model", "?"),
            "max_tokens": settings["max_tokens"],
            "temperature": settings["temperature"],
            "thinking": settings["thinking"],
            "last_problem": getattr(self.llm_provider, "last_problem", None),
            "api_key_env": settings["api_key_env"] or None,
            "api_key_loaded": bool(getattr(self.llm_provider, "has_api_key", False)),
        }

    def llm_real_model(self):
        """Какая модель отвечает на самом деле, если не та, что назвал владелец; иначе "".

        Сервер с одной моделью (llama.cpp) отвечает ею на любое имя. Спрашиваем только своё устройство.
        """
        provider = self.llm_provider
        if provider is None or not self._llm_is_local_url(getattr(provider, "url", "")):
            return ""
        try:
            served = [str(name) for name in provider.list_models() if name]
        except Exception:
            return ""
        asked = str(getattr(provider, "model", ""))
        if len(served) != 1 or served[0].split(":")[0] == asked.split(":")[0]:
            return ""
        return served[0].replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".gguf")[:80]

    def speak(self, text): return self.mind.think(text)

    def converse(self, text):
        """One dialogue turn owned by the Core, identical for every interface.

        The owner's words and the Symbiont's own reply both become long-term
        memory, so the Symbiont remembers what it said, not only what it heard.
        Чужое задание сюда не входит: иначе слова соседа запомнились бы как слова владельца. Для него mind.think.
        """
        provenance.guard("conversation.owner")
        text = whole_text(text)
        full = word_forms.from_latin(text)          # «nasos gudit» — «насос гудит»; в памяти остаётся, как сказано
        heard = in_sight(full)
        # CD-08: what is worth remembering. Small talk stays in the conversation
        # log (record_message) but is not a memory; a question fades faster than a fact.
        shown = is_shown(text)
        worth = "statement" if shown else self.mind.dialog_worth(heard) if hasattr(self.mind, "dialog_worth") else "statement"
        if worth == "skip" or getattr(self.mind, "forgetting", lambda text: False)(heard):
            mem_id, links, sce_note = None, [], ""
        else:
            whole, origin = (self.mind.in_full(heard) if not shown and worth != "question" and heard == full and hasattr(self.mind, "in_full")
                             else (full, ""))
            mem_id = self.remember_shown(text) if shown else self.remember(
                text, kind="dialog", importance=3 if worth == "question" else 5,
                **({"whole": whole, "origin": origin} if whole != text else {}))
            links = self.mind.build_links(mem_id, heard)
            sce_note = self._sce_message_note(mem_id, heard)
        result = self.speak(text)
        reply_id = None
        reply = str(result.get("response") or "").strip()
        if sce_note:
            reply = f"{reply}\n\n{sce_note}" if reply else sce_note
            result["response"] = reply
            result["sce_note"] = sce_note
        if heard != full and mem_id is not None:
            result["long_note"] = (f"Текст длинный ({len(full)} знаков). Запомнил целиком. "
                                   + ("" if shown else "Правила и выводы беру только из начала. ") + "На вопрос найду нужное место.")
            result["response"] = f"{result.get('response') or ''}\n\n{result['long_note']}".strip()
        if reply and mem_id is not None:
            try:
                reply_id = self.memory.remember(
                    reply, kind="dialog", importance=5, source="symbiont",
                    metadata={"in_reply_to": mem_id,
                              "request_id": result.get("request_id")},
                )
                self.memory.link(mem_id, reply_id, "reply", 1.0)
            except Exception as exc:
                try:
                    self.journal.append("memory.reply_store_failed", {
                        "in_reply_to": mem_id,
                        "error_type": type(exc).__name__,
                    })
                except Exception:
                    pass
        result["memory_id"] = mem_id
        result["reply_memory_id"] = reply_id
        result["links"] = links
        return result

    def _sce_message_note(self, mem_id, text):
        """SCE сразу учитывает сообщение владельца и замечает противоречие."""
        dialogue = self.mind._sce_dialogue("dialogue.notes") if getattr(self, "mind", None) else None
        if dialogue is None:
            return ""
        try:
            record = self.memory.get_by_id(mem_id)
            notes = dialogue.ingest_message(
                mem_id, text, source=getattr(record, "source", "human") or "human",
                kind=getattr(record, "kind", "dialog") or "dialog",
                created_at=getattr(record, "created_at", "") or "",
            )
            return notes.text()
        except Exception:
            return ""
