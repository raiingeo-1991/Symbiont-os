"""Живой разговор: как Сим просит модель и что делает с её ответом."""

from datetime import datetime, timedelta, timezone

import pytest

from core import about_sim, empathy, model_talk, word_forms
from core.about_owner import read
from core.change import Phrase
from core.meaning import MeaningIndex
from symbiont_core import Shell, Symbiont

needs_dictionary = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")
NOW = datetime(2026, 12, 22, 18, 0, tzinfo=timezone.utc)


class Model:
    name, model, url, last_problem, can_think = "openai", "местная:4b", "http://127.0.0.1:11434", None, False

    def __init__(self, *answers):
        self.answers, self.messages = list(answers), None

    def is_available(self):
        return True

    def chat(self, messages, **_):
        self.messages = messages
        return self.answers.pop(0) if self.answers else "Ясно."


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    sym = Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    sym.mind.llm = sym.llm_provider = Model()
    yield sym
    sym.close()


def say(sym, *lines):
    return [sym.converse(line) for line in lines][-1]


# ------------------------------------------------------------ просьба к модели

def test_the_talk_goes_as_replies_and_the_new_one_is_last(sym):
    say(sym, "вчера возил кота к ветеринару", "кота зовут Персик", "что стало с моим питомцем")
    request, *talk = sym.mind.llm.messages
    assert request["role"] == "system"
    assert [turn["role"] for turn in talk] == ["user", "assistant", "user", "assistant", "user"]
    assert talk[-1]["content"] == "что стало с моим питомцем"


def test_a_story_is_not_met_with_a_search_in_the_notes(sym):
    """Маленькая модель отвечала на новость: «этого ты мне не рассказывал»."""
    say(sym, "меня зовут Тимур, живу в Кракове")
    asked = sym.mind.llm.messages[0]["content"]
    assert model_talk.TELLS in asked and model_talk.ASKS not in asked
    assert "Тимур" not in asked, "сказанное прямо сейчас модель приняла бы за повтор"
    say(sym, "где я живу")
    asked = sym.mind.llm.messages[0]["content"]
    assert model_talk.ASKS in asked and "Тимур" in asked


@pytest.mark.parametrize("said,wanted", [
    ("посоветуй фильм на вечер", model_talk.ASKS), ("давай поиграем в слова", model_talk.ASKS),
    ("а теперь короче", model_talk.ASKS), ("мне нужен рецепт борща", model_talk.ASKS),
    ("сколько варить яйца", model_talk.ASKS), ("дай бог здоровья", model_talk.TELLS),
    ("давай завтра", model_talk.TELLS), ("мне нужен новый телефон", model_talk.TELLS),
    ("представь, кота украли", model_talk.TELLS), ("можно было и лучше", model_talk.TELLS),
    ("ой нет, брат должен не пять, а семь тысяч", model_talk.CORRECTS), ("ой нет, в субботу", model_talk.CORRECTS),
])
def test_what_he_wants_decides_the_request(sym, said, wanted):
    say(sym, said)
    assert wanted in sym.mind.llm.messages[0]["content"]


def test_an_old_talk_is_not_continued_as_if_a_minute_ago():
    rows = [("human", "ночью болел зуб", (NOW - timedelta(hours=9)).isoformat()),
            ("symbiont", "Сходи к врачу.", (NOW - timedelta(hours=9)).isoformat()),
            ("human", "доброе утро", (NOW - timedelta(minutes=2)).isoformat()),
            ("symbiont", "Доброе.", (NOW - timedelta(minutes=2)).isoformat()),
            ("human", "как дела", NOW.isoformat())]
    assert [turn["content"] for turn in model_talk.turns(rows, "как дела", NOW)] == ["доброе утро", "Доброе.", "как дела"]


def test_a_long_talk_fits_the_small_window():
    rows = [("human" if n % 2 == 0 else "symbiont", "слово " * 90, NOW.isoformat()) for n in range(40)]
    talk = model_talk.turns(rows, "и что дальше", NOW)
    assert sum(len(turn["content"]) for turn in talk) <= model_talk.ROOM + 100
    assert talk[0]["role"] == "user" and all(a["role"] != b["role"] for a, b in zip(talk, talk[1:]))


@pytest.mark.parametrize("ago,words", [
    (timedelta(minutes=1), "только что"), (timedelta(minutes=25), "25 мин. назад"),
    (timedelta(days=19), "3 декабря, 19 дн. назад"),
])
def test_the_time_of_a_note_is_told_in_words(ago, words):
    assert model_talk.when((NOW - ago).isoformat(), NOW) == words


def test_the_character_is_told_only_when_the_owner_has_chosen_it(sym):
    say(sym, "купил хлеб")
    assert "аналитик" not in sym.mind.llm.messages[0]["content"]
    sym.profile.set_style("direct")
    say(sym, "купил молоко")
    assert "Без смягчений" in sym.mind.llm.messages[0]["content"]


# ------------------------------------------------------------ ответ модели

@pytest.mark.parametrize("answer,request_,tidied", [
    ("Симбионт: Ты говорил, что вчера возил его к **ветеринару**.", "что с котом", "Ты говорил, что вчера возил его к ветеринару."),
    ("**Симбионт:** Как там Персик?", "устал", "Как там Персик?"),
    ("Привет, Тимур! Рад тебя видеть. Как там Персик?", "устал", "Как там Персик?"),
    ("Привет! Как дела?", "привет", "Привет! Как дела?"),
    ("```python\ndef f(**kw): return 2 ** 3\n```", "напиши код", "```python\ndef f(**kw): return 2 ** 3\n```"),
    # Будильника нет, а человек понадеется и проспит.
    ("Спокойной ночи. Я устроил тебе напоминание на будильник на 6 утра.", "всё, я спать", "Спокойной ночи."),
    ("Удачи! Могу напомнить тебе завтра утром.", "завтра экзамен", "Удачи!"),
    ("Спокойной ночи! Будильник поставил?", "всё, я спать", "Спокойной ночи! Будильник поставил?"),
    ("Молодец, что ты поставил будильник.", "завтра рано вставать", "Молодец, что ты поставил будильник."),
    ("Открой «Часы» и поставь будильник.", "как поставить будильник", "Открой «Часы» и поставь будильник."),
    ("Напомню, что ключи в синей коробке.", "где ключи", "Напомню, что ключи в синей коробке."),
])
def test_the_answer_is_tidied(answer, request_, tidied):
    assert model_talk.tidy(answer, request_, "Сим") == tidied


def test_who_tells_whom_is_not_mixed_up(sym):
    sym.mind.llm = Model("Ты меня не просил, чтобы я рассказывал это. Я тебе об этом не говорил.")
    assert say(sym, "какого цвета моя машина")["response"] == "Этого ты мне ещё не рассказывал."


# ------------------------------------------------------------ чего Сим не умеет

@pytest.mark.parametrize("said", ["разбуди меня в семь", "поставь будильник на 6", "напомни завтра купить хлеб",
                                  "напомни мне вечером про таблетки", "можешь напомнить в пятницу"])
def test_he_says_plainly_that_he_cannot_wake_or_remind(sym, said):
    answer = say(sym, said)
    assert "не умею" in answer["response"] and answer["source"] == "self"


@pytest.mark.parametrize("said", ["напомни, где мои ключи", "напомни про отпуск", "как поставить будильник", "я поставил будильник",
                                  "жена просила напомнить про гараж", "не забудь поставить чайник"])
def test_other_requests_are_not_taken_for_it(said):
    assert about_sim.unable(said) is None


@needs_dictionary
def test_what_he_was_asked_to_remind_of_is_on_the_list(sym):
    say(sym, "напомни завтра купить хлеб", "что мне надо сделать")
    assert "купить хлеб" in sym.mind.llm.messages[0]["content"].partition("Что ему осталось сделать:")[2].split("\n\n")[0]
    sym.mind.llm = None
    assert "купить хлеб" in say(sym, "что мне надо сделать")["response"]


# ------------------------------------------------------------ вокруг разговора

@needs_dictionary
@pytest.mark.parametrize("said,name", [
    ("я Света, учусь на медсестру в Твери", "Света"), ("я Слава", "Слава"), ("Света меня зовут", "Света"),
    ("я Олег из Самары", "Олег"), ("я Марат работаю электриком", "Марат"), ("я роман читаю", None), ("я роза ветров", None),
])
def test_a_name_that_looks_like_a_word(said, name):
    assert dict(read(Phrase(said), said)).get("имя") == name


def test_questions_without_a_mark_are_not_knowledge(sym):
    """«Как зовут моего пса» без знака попадало в сведения о владельце."""
    say(sym, "пса зовут Гром", "как зовут моего пса", "кто мне должен денег")
    found = [m.text for m in sym.memory.search("как зовут пса", exclude_questions=True, mark=False)]
    assert "пса зовут Гром" in found and "как зовут моего пса" not in found
    record = next(m for m in sym.memory.visible_memories(20) if m.text == "кто мне должен денег")
    assert not MeaningIndex._is_statement(record)


def test_a_healed_fracture_is_not_an_alarm():
    assert empathy.detect_emergency("бабушка сломала руку, в пятницу снимают гипс") is None
    assert empathy.detect_emergency("сломал руку, что делать") == "injury"
    assert empathy.detect_emergency("сняли гипс, а кровь не останавливается") == "injury"


def test_the_shell_shows_that_he_is_typing_and_where_the_model_lives(sym, capsys, monkeypatch):
    shell = Shell(sym)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    shell._converse("купил хлеб")
    assert "Сим печатает…" in capsys.readouterr().out
    shell.banner()
    out = capsys.readouterr().out
    assert "местная:4b, местная: разговоры не покидают устройство" in out and "openai" not in out


def test_a_new_sim_does_not_scold_himself_for_money(sym):
    from pgi.contracts import IntegrationChainProbe
    from pgi.contracts.integration_chain import finding_keys
    assert not [key for key in finding_keys(IntegrationChainProbe.from_symbiont(sym).check()) if "CURRENCY" in key]
