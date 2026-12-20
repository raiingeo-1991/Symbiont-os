"""CD-08: что стоит помнить.

Найдено в живой проверке 19.12.2026:
- на каждое слово Сим отвечал «Запомнил.» и сохранял его в память;
- в веб-чате команды recall, today, Help стали «воспоминаниями о владельце»;
- ночной разбор брал ответы самого Сима и превращал фразы с «надо/нужно»
  в открытые задачи владельца.

Всё собрано из существующего: журнал разговора (record_message), таблица команд
оболочки, is_question из локального рассуждения, важность и затухание памяти.
"""

import pytest

from core.cognition import CognitiveEngine
from symbiont_core import Symbiont
from ui import web


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    yield sym
    sym.close()


def texts(sym):
    return [m.text for m in sym.memory.all_memories(limit=None)]


# --- вежливость: разговор, а не память --------------------------------------------

@pytest.mark.parametrize("text,kind", [
    ("Привет", "greeting"), ("Привет, Сим!", "greeting"), ("добрый день", "greeting"),
    ("Спасибо большое!", "thanks"), ("ок", "ack"), ("понятно", "ack"),
    ("Пока", "bye"), ("спокойной ночи, Сим", "bye"),
])
def test_small_talk_is_recognised(text, kind):
    assert CognitiveEngine.small_talk_kind(text) == kind


@pytest.mark.parametrize("text", [
    "привет через say", "спасибо за корм, его хватило на неделю",
    "да, воду проверили утром", "Сегодня привезли корм", "",
])
def test_real_content_is_not_small_talk(text):
    assert CognitiveEngine.small_talk_kind(text) is None


def test_greeting_is_answered_but_not_stored(sym):
    before = sym.memory.count()
    result = sym.converse("Привет, Сим!")
    assert result["memory_id"] is None and result["reply_memory_id"] is None
    assert sym.memory.count() == before
    assert result["response"].startswith("Привет")
    assert "Запомнил" not in result["response"]


def test_greeting_uses_owner_name(sym):
    sym.owner.update({"name": "Мамед"})
    assert sym.converse("привет")["response"] == "Привет, Мамед! Я здесь."


def test_small_talk_stays_in_conversation_log(sym):
    sym.converse("спасибо")
    log = sym.memory.recent_dialogue(5)
    assert "Оператор: спасибо" in log
    assert "Симбионт: Пожалуйста." in log


# --- вопрос и факт ----------------------------------------------------------------

def test_statement_is_remembered_as_before(sym):
    result = sym.converse("Сегодня привезли корм для кур")
    mem = sym.memory.get_by_id(result["memory_id"])
    assert mem.text == "Сегодня привезли корм для кур"
    assert mem.importance == 5 and mem.kind == "dialog" and mem.source == "human"
    assert result["response"] == "Запомнил."


def test_question_is_remembered_weaker_than_a_fact(sym):
    result = sym.converse("Сколько корма осталось?")
    mem = sym.memory.get_by_id(result["memory_id"])
    assert mem is not None and mem.kind == "dialog"
    assert mem.importance == 3


# --- веб-чат узнаёт команды терминала ----------------------------------------------

@pytest.mark.parametrize("text,tab", [
    ("recall", "Память"), ("today", "Память"), ("обо мне", "Память"),
    ("status", "Здоровье"), ("закон", "Ещё → Закон"), ("immunity", "Ещё → Иммунитет"),
])
def test_web_chat_points_commands_to_tabs(sym, text, tab):
    before = sym.memory.count()
    result = web.chat(sym, text)
    assert result["ok"] is True
    assert "команда терминала" in result["response"] and f"«{tab}»" in result["response"]
    assert sym.memory.count() == before, "команда не должна становиться воспоминанием"


def test_web_chat_help_explains_the_screen(sym):
    result = web.chat(sym, "Help")
    assert "вкладки" in result["response"].lower()
    assert sym.memory.count() == 0


def test_web_chat_unknown_command_points_to_terminal(sym):
    result = web.chat(sym, "night")
    assert "в терминале" in result["response"]


def test_web_say_prefix_is_just_talk(sym):
    result = web.chat(sym, "say Сегодня привезли корм")
    assert result["response"] == "Запомнил."
    assert "Сегодня привезли корм" in texts(sym)
    assert "say Сегодня привезли корм" not in texts(sym)


def test_russian_command_word_inside_a_sentence_is_talk(sym):
    result = web.chat(sym, "закон о защите птиц обсудим завтра")
    assert "команда терминала" not in result["response"]
    assert "закон о защите птиц обсудим завтра" in texts(sym)


# --- ночной разбор не берёт слова Сима за задачи владельца ---------------------------

class _ChattyLLM:
    name = "fake"

    def is_available(self):
        return True

    def chat(self, messages, timeout=90.0):
        return "Тебе нужно проверить поилки во втором птичнике."


def test_night_review_ignores_symbiont_replies(sym):
    sym.mind.llm = _ChattyLLM()
    sym.converse("Расскажи про сегодняшний день на ферме")
    sym.mind.llm = None
    sym.night_worker.run()
    loops = [m.text for m in sym.memory.open_loops(10)]
    assert not any("поилки" in t for t in loops), "слова Сима не становятся задачами владельца"


def test_night_review_still_turns_owner_goals_into_open_loops(sym):
    sym.converse("Мне надо купить корм до пятницы")
    sym.night_worker.run()
    loops = [m.text for m in sym.memory.open_loops(10)]
    assert any("купить корм" in t for t in loops)
