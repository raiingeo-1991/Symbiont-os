"""Думающая модель отвечает, а если молчит — Сим говорит об этом прямо.

Размышления модели тратят тот же лимит, что и ответ. При обычных 512 токенах
qwen3.5 и подобные успевали только подумать: ответ приходил пустой, статус
оставался зелёным, а Сим вместо модели говорил «Запомнил.».
"""

import io
import json
import urllib.error
from unittest.mock import patch

import pytest

from core.llm_openai import OpenAIProvider
from core.llm_provider import OllamaProvider
from symbiont_core import Shell, Symbiont

LOCAL = "http://127.0.0.1:11434"


class Reply(io.BytesIO):
    status = 200


def answer(text, reason="stop"):
    return Reply(json.dumps({"choices": [{"message": {"content": text},
                                          "finish_reason": reason}]}).encode("utf-8"))


def refusal(code=400):
    return urllib.error.HTTPError("http://x", code, "bad request", {}, io.BytesIO(b"{}"))


def talk(provider, replies, **kwargs):
    """(ответ, что было отправлено) при заданных ответах сервера."""
    with patch("core.llm_openai.urllib.request.urlopen", side_effect=list(replies)) as urlopen:
        text = provider.chat([{"role": "user", "content": "Привет"}], **kwargs)
    return text, [json.loads(call.args[0].data) for call in urlopen.call_args_list]


# ------------------------------------------------------------ сервер модели

def test_local_model_is_asked_to_answer_at_once():
    text, sent = talk(OpenAIProvider(url=LOCAL), [answer("Здравствуй")])
    assert text == "Здравствуй"
    assert sent[0]["reasoning_effort"] == "none" and sent[0]["max_tokens"] == 512


def test_remote_server_does_not_get_an_unknown_field():
    _, sent = talk(OpenAIProvider(url="https://api.example.com"), [answer("ок")])
    assert "reasoning_effort" not in sent[0]


def test_server_that_refuses_the_field_is_asked_again_and_remembered():
    provider = OpenAIProvider(url=LOCAL)
    text, sent = talk(provider, [refusal(), answer("ок")])
    assert text == "ок" and "reasoning_effort" not in sent[1]
    _, sent = talk(provider, [answer("ок")])
    assert "reasoning_effort" not in sent[0], "второй раз не предлагаем"


def test_empty_answer_at_the_limit_gets_one_longer_try():
    text, sent = talk(OpenAIProvider(url=LOCAL), [answer("", "length"), answer("Готово")])
    assert text == "Готово"
    assert [s["max_tokens"] for s in sent] == [512, OpenAIProvider.THINKING_TOKENS]


@pytest.mark.parametrize("replies,problem", [
    ([answer("", "length"), answer("", "length")], "limit"),
    ([answer("  ")], "no_answer"),
    ([refusal(500)], "http 500"),
    ([OSError("нет связи")], "no_answer"),
])
def test_silence_is_named(replies, problem):
    provider = OpenAIProvider(url=LOCAL)
    text, _ = talk(provider, replies)
    assert text is None and provider.last_problem == problem


def test_good_answer_clears_the_problem():
    provider = OpenAIProvider(url=LOCAL)
    talk(provider, [OSError("нет связи")])
    talk(provider, [answer("ок")])
    assert provider.last_problem is None


@pytest.mark.parametrize("raw,clean", [
    ("<think>прикину</think>\n\nЧетыре", "Четыре"),
    ("Четыре", "Четыре"),
    ("Тег <think> пишется так", "Тег <think> пишется так"),
])
def test_thoughts_are_not_part_of_the_answer(raw, clean):
    assert talk(OpenAIProvider(url=LOCAL), [answer(raw)])[0] == clean


def test_owner_may_let_the_model_think():
    _, sent = talk(OpenAIProvider(url=LOCAL), [answer("ок")], think=True)
    assert "reasoning_effort" not in sent[0]
    assert sent[0]["max_tokens"] == OpenAIProvider.THINKING_TOKENS


@pytest.mark.parametrize("thinking", [False, True])
def test_ollama_server_gets_the_same_choice(thinking):
    reply = Reply(json.dumps({"message": {"content": "ок"}}).encode("utf-8"))
    with patch("core.llm_provider.urllib.request.urlopen", return_value=reply) as urlopen:
        assert OllamaProvider(url=LOCAL, model="m", thinking=thinking).chat([]) == "ок"
    sent = json.loads(urlopen.call_args.args[0].data)
    assert ("think" in sent) is (not thinking), "обычным моделям think=true посылать нельзя"


# ------------------------------------------------------------ разговор

class Model:
    name = "fake"
    model = "test"
    can_think = True
    last_problem = None

    def __init__(self, text="Ответ модели"):
        self.text = text
        self.calls = []

    def is_available(self):
        return True

    def chat(self, messages, **kwargs):
        self.calls.append(kwargs)
        return self.text


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    yield s
    s.close()


def test_think_word_gives_the_model_more_time(sym):
    sym.mind.llm = model = Model()
    sym.converse("придумай прозвище")
    sym.converse("Подумай: куда поехать летом?")
    assert model.calls == [{"timeout": 90.0}, {"timeout": 300.0, "think": True}]


def test_silent_model_is_reported_and_not_remembered(sym, capsys):
    sym.mind.llm = model = Model(text="")
    model.last_problem = "limit"
    result = sym.converse("Сегодня на рынке купил мёд")
    assert result["source"] == "local"
    assert "модель не ответила" in result["model_note"] and "max_tokens" in result["model_note"]
    assert "модель не ответила" not in result["response"]
    assert not [m for m in sym.memory.all_memories(limit=None) if "модель не ответила" in m.text]
    Shell(sym).execute("Завтра встреча с Петром")
    assert "модель не ответила" in capsys.readouterr().out


def test_speaking_model_leaves_no_note(sym):
    sym.mind.llm = Model()
    assert "model_note" not in sym.converse("Сегодня на рынке купил мёд")


def test_thinking_setting_survives_a_restart(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(OpenAIProvider, "is_available", lambda self: True)
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        assert s.llm_enable(LOCAL, "m")[0]
        assert s.llm_status()["thinking"] is False
        Shell(s).execute("llm настройка думать да")
        Shell(s).execute("llm настройка думать может быть")
        assert s.llm_provider.thinking is True
    finally:
        s.close()
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        assert s.llm_provider.thinking is True and s.llm_status()["thinking"] is True
    finally:
        s.close()
