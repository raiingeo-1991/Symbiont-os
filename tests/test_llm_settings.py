"""Настраиваемый LLM (этап 1): ключ из переменной окружения, длина ответа, температура."""

import io
import json
from unittest.mock import MagicMock, patch

import pytest

from core.llm_openai import OpenAIProvider
from core.llm_provider import OllamaProvider


def response(payload):
    r = MagicMock()
    r.status = 200
    r.read1.side_effect = io.BytesIO(json.dumps(payload).encode("utf-8")).read1
    r.__enter__.return_value = r
    return r


# ------------------------------------------------------------ providers

@patch("core.llm_openai.urllib.request.urlopen")
def test_openai_sends_key_and_settings(urlopen):
    p = OpenAIProvider(url="https://api.example.com", model="m", api_key="sk-secret",
                       max_tokens=2048, temperature=0.2)
    urlopen.return_value = response({"choices": [{"message": {"content": "ok"}}]})
    assert p.chat([{"role": "user", "content": "x"}]) == "ok"
    req = urlopen.call_args.args[0]
    assert req.get_header("Authorization") == "Bearer sk-secret"
    sent = json.loads(req.data.decode())
    assert sent["max_tokens"] == 2048 and sent["temperature"] == 0.2


@patch("core.llm_openai.urllib.request.urlopen")
def test_openai_per_call_override(urlopen):
    p = OpenAIProvider(url="http://localhost:1", model="m")
    urlopen.return_value = response({"choices": [{"message": {"content": "ok"}}]})
    p.chat([], max_tokens=100, temperature=0.0)
    sent = json.loads(urlopen.call_args.args[0].data.decode())
    assert sent["max_tokens"] == 100 and sent["temperature"] == 0.0


@patch("core.llm_openai.urllib.request.urlopen")
def test_openai_without_key_sends_no_auth(urlopen):
    p = OpenAIProvider(url="http://localhost:1", model="m")
    urlopen.return_value = response({"data": []})
    p.is_available()
    assert urlopen.call_args.args[0].get_header("Authorization") is None
    # старые значения по умолчанию не изменились
    assert (p.max_tokens, p.temperature) == (512, 0.7)


def test_key_is_not_in_repr():
    p = OpenAIProvider(url="https://x", model="m", api_key="sk-secret")
    assert "sk-secret" not in repr(p)
    assert p.has_api_key


@patch("core.llm_provider.urllib.request.urlopen")
def test_ollama_options_only_when_set(urlopen):
    urlopen.return_value = response({"message": {"content": "ok"}})
    OllamaProvider(url="http://localhost:1", model="m").chat([])
    assert "options" not in json.loads(urlopen.call_args.args[0].data.decode())
    OllamaProvider(url="http://localhost:1", model="m", max_tokens=900, temperature=0.1).chat([])
    sent = json.loads(urlopen.call_args.args[0].data.decode())
    assert sent["options"] == {"num_predict": 900, "temperature": 0.1}


# ------------------------------------------------------------ core

@pytest.fixture
def sym(tmp_path, monkeypatch):
    from symbiont_core import Symbiont
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    yield s
    s.close()


def available(monkeypatch, value=True):
    monkeypatch.setattr(OpenAIProvider, "is_available", lambda self: value)


def test_enable_with_key_from_env_and_key_never_saved(sym, monkeypatch, tmp_path):
    sym.permissions.allow("external_ai")
    available(monkeypatch)
    monkeypatch.setenv("SYMBIONT_LLM_KEY", "sk-very-secret")
    ok, msg = sym.llm_enable("https://api.example.com", "gpt-x", api_key_env="SYMBIONT_LLM_KEY")
    assert ok, msg
    assert sym.llm_provider.has_api_key
    saved = (tmp_path / "llm.json").read_text(encoding="utf-8")
    assert "sk-very-secret" not in saved
    assert json.loads(saved)["api_key_env"] == "SYMBIONT_LLM_KEY"
    status = sym.llm_status()
    assert status["api_key_loaded"] is True
    assert "sk-very-secret" not in json.dumps(status)


def test_enable_with_empty_key_variable_fails(sym, monkeypatch):
    sym.permissions.allow("external_ai")
    available(monkeypatch)
    monkeypatch.delenv("SYMBIONT_LLM_KEY", raising=False)
    ok, msg = sym.llm_enable("https://api.example.com", "gpt-x", api_key_env="SYMBIONT_LLM_KEY")
    assert not ok and "пуста" in msg
    assert sym.llm_provider is None


def test_bad_key_variable_name(sym, monkeypatch):
    sym.permissions.allow("external_ai")
    ok, msg = sym.llm_enable("https://api.example.com", "m", api_key_env="sk-123")
    assert not ok


def test_key_still_refused_over_plain_http_to_remote(sym, monkeypatch):
    monkeypatch.setenv("K", "secret")
    ok, msg = sym.llm_enable("http://example.com", "m", api_key_env="K")
    assert not ok


def test_configure_persists_across_restart(tmp_path, monkeypatch):
    from symbiont_core import Symbiont
    available(monkeypatch)
    monkeypatch.setenv("SYMBIONT_LLM_KEY", "sk-1")
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        s.permissions.allow("external_ai")
        assert s.llm_enable("https://api.example.com", "m", api_key_env="SYMBIONT_LLM_KEY")[0]
        s.llm_configure(max_tokens=3000, temperature=0.2)
    finally:
        s.close()
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        # Remote providers are not restored until the owner grants external_ai
        # in this runtime. The saved configuration itself remains intact.
        assert s.llm_provider is None
        assert "permission allow external_ai" in s.llm_status()["error"]
        s.permissions.allow("external_ai")
        p = s.llm_provider
        assert (p.max_tokens, p.temperature, p.has_api_key) == (3000, 0.2, True)
    finally:
        s.close()


def test_restart_without_key_in_env_does_not_connect(tmp_path, monkeypatch):
    from symbiont_core import Symbiont
    available(monkeypatch)
    monkeypatch.setenv("SYMBIONT_LLM_KEY", "sk-1")
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        s.permissions.allow("external_ai")
        assert s.llm_enable("https://api.example.com", "m", api_key_env="SYMBIONT_LLM_KEY")[0]
    finally:
        s.close()
    monkeypatch.delenv("SYMBIONT_LLM_KEY")
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        assert s.llm_provider is None
        assert "permission allow external_ai" in s.llm_status()["error"]
        s.permissions.allow("external_ai")
        assert s.llm_provider is None
        assert "SYMBIONT_LLM_KEY" in s.llm_status()["error"]
    finally:
        s.close()


@pytest.mark.parametrize("kwargs", [{"max_tokens": 5}, {"max_tokens": 10**6}, {"max_tokens": 1.5},
                                    {"temperature": -0.1}, {"temperature": 3}])
def test_configure_rejects_bad_values(sym, monkeypatch, kwargs):
    available(monkeypatch)
    assert sym.llm_enable("http://localhost:1", "m")[0]
    with pytest.raises(ValueError):
        sym.llm_configure(**kwargs)


def test_configure_without_llm(sym):
    with pytest.raises(ValueError):
        sym.llm_configure(max_tokens=100)


def test_old_config_file_still_loads(tmp_path, monkeypatch):
    from symbiont_core import Symbiont
    (tmp_path / "llm.json").write_text(json.dumps(
        {"provider": "openai", "url": "http://localhost:1", "model": "qwen"}), encoding="utf-8")
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        assert (s.llm_provider.model, s.llm_provider.max_tokens) == ("qwen", 512)
    finally:
        s.close()


def test_shell_commands(sym, monkeypatch, capsys):
    from symbiont_core import Shell
    sym.permissions.allow("external_ai")
    available(monkeypatch)
    monkeypatch.setenv("MY_KEY", "sk-shell")
    shell = Shell(sym)
    shell.execute("llm on https://api.example.com gpt-x ключ=MY_KEY")
    assert sym.llm_provider.has_api_key and sym.llm_provider.model == "gpt-x"
    shell.execute("llm настройка max_tokens 2048")
    shell.execute("llm настройка temperature 0,3")
    assert (sym.llm_provider.max_tokens, sym.llm_provider.temperature) == (2048, 0.3)
    shell.execute("llm настройка temperature 9")
    assert "[llm]" in capsys.readouterr().out
    shell.execute("llm")
    out = capsys.readouterr().out
    assert "sk-shell" not in out and "MY_KEY" in out


def test_remote_llm_is_denied_before_any_network_probe(sym, monkeypatch):
    calls = []
    def probe(self):
        calls.append(self.url)
        return True
    monkeypatch.setattr(OpenAIProvider, "is_available", probe)
    ok, message = sym.llm_enable("https://api.example.com", "remote-model")
    assert not ok
    assert "permission allow external_ai" in message
    assert calls == []
    assert sym.llm_provider is None


def test_remote_permission_revocation_detaches_provider_but_preserves_config(sym, monkeypatch, tmp_path):
    available(monkeypatch)
    sym.permissions.allow("external_ai")
    ok, message = sym.llm_enable("https://api.example.com", "remote-model")
    assert ok, message
    assert sym.llm_provider is not None
    sym.permissions.deny("external_ai")
    assert sym.llm_provider is None
    assert sym.mind.llm is None
    assert sym._tool_llm_adapter._provider is None
    saved = json.loads((tmp_path / "llm.json").read_text(encoding="utf-8"))
    assert saved["provider"] == "openai"
    sym.permissions.allow("external_ai")
    assert sym.llm_provider is not None
    assert sym.llm_provider.model == "remote-model"


def test_remote_saved_config_is_not_reattached_until_permission_granted(tmp_path, monkeypatch):
    from symbiont_core import Symbiont
    probes = []
    def forbidden_probe(self):
        probes.append(self.url)
        raise AssertionError("remote endpoint must not be probed without permission")
    monkeypatch.setattr(OpenAIProvider, "is_available", forbidden_probe)
    (tmp_path / "llm.json").write_text(json.dumps({
        "provider": "openai", "url": "https://api.example.com", "model": "remote-model"
    }), encoding="utf-8")
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        assert s.llm_provider is None
        assert "external_ai" in s.llm_status()["error"]
        assert probes == []
        s.permissions.allow("external_ai")
        assert s.llm_provider is not None
        assert s.llm_provider.model == "remote-model"
    finally:
        s.close()


def test_revoking_external_ai_does_not_disconnect_local_provider(sym, monkeypatch):
    monkeypatch.setattr(OllamaProvider, "is_available", lambda self: True)
    ok, message = sym.llm_enable("http://127.0.0.1:11434", "local-model")
    assert ok, message
    provider = sym.llm_provider
    sym.permissions.deny("external_ai")
    assert sym.llm_provider is provider
    assert sym.mind.llm is provider


def test_revoked_remote_llm_is_not_used_by_cognition(sym, monkeypatch):
    available(monkeypatch)
    sym.permissions.allow("external_ai")
    ok, message = sym.llm_enable("https://api.example.com", "remote-model")
    assert ok, message
    calls = []
    sym.llm_provider.chat = lambda *args, **kwargs: calls.append(args) or "remote answer"
    sym.permissions.deny("external_ai")
    result = sym.converse("Расскажи что-нибудь")
    assert calls == []
    assert result["source"] != "openai"
