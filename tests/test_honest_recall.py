"""Без точного ответа Сим так и говорит, а модель знает, что подошло, а что просто рядом."""

import pytest

from core import word_forms
from core.model_talk import BEFORE, FOUND, OTHER
from symbiont_core import Symbiont

needs_dictionary = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


class Model:
    name = "fake"
    model = "test"

    def is_available(self):
        return True

    def chat(self, messages, timeout=90.0):
        self.prompt, self.said = messages[0]["content"], [m["content"] for m in messages[1:-1]]
        return "ок"


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    yield s
    s.close()


def ask(sym, question, *told):
    for text in told:
        sym.converse(text)
    return sym.converse(question)["response"]


def section(prompt, title):
    """Строки одного раздела просьбы к модели."""
    return prompt.partition(f"\n\n{title}")[2].split("\n\n", 1)[0]


# ------------------------------------------------------------ слова

@needs_dictionary
@pytest.mark.parametrize("first,second", [
    ("дети", "ребёнок"), ("пса", "пёс"), ("мечта", "мечтает"), ("работа", "работает"),
    ("корова", "коровник"), ("звонок", "звонок"), ("плата", "платить"),
])
def test_same_or_related_words(first, second):
    assert word_forms.compare(first, second) and word_forms.compare(second, first)


@needs_dictionary
@pytest.mark.parametrize("first,second", [
    ("деньги", "день"), ("марка", "Марек"), ("растения", "вырос"), ("завтра", "завтрак"),
    ("карта", "картина"), ("полка", "полковник"), ("квартал", "квартира"), ("банка", "банкет"),
])
def test_similar_letters_are_not_the_same_word(first, second):
    assert word_forms.compare(first, second) is False
    assert word_forms.compare(second, first) is False


def test_without_a_dictionary_nothing_is_claimed(monkeypatch):
    word_forms.lemmas.cache_clear()
    monkeypatch.setattr(word_forms, "_analyzer", lambda: None)
    try:
        assert word_forms.compare("дети", "ребёнок") is None
        assert word_forms.compare("Кот", "кот") is True
    finally:
        word_forms.lemmas.cache_clear()
        word_forms.weight.cache_clear()


@needs_dictionary
def test_things_weigh_more_than_actions_and_pronouns():
    word_forms.weight.cache_clear()
    assert word_forms.weight("паспорт") > word_forms.weight("лежит") > word_forms.weight("какого") == 0


# ------------------------------------------------------------ ответ без модели

def test_full_match_is_answered_with_the_owners_words(sym):
    assert ask(sym, "где лежит паспорт?", "Паспорт лежит в столе").startswith("С твоих слов")


@needs_dictionary
def test_partial_match_is_called_partial(sym):
    text = ask(sym, "когда ремонт машины?", "Машина стучит на холодную")
    assert text.startswith("Точного ответа не помню. Ближе всего")
    assert "С твоих слов" not in text


@needs_dictionary
@pytest.mark.parametrize("told,question", [
    ("На балконе вырос базилик", "почему погибли растения?"),
    ("Встретил Марека у вокзала", "какой марки телевизор?"),
    ("Мёд лежит в кладовке", "где лежит паспорт?"),
    ("Весь день шёл дождь", "кому я должен деньги?"),
])
def test_accidental_resemblance_is_not_a_memory(sym, told, question):
    assert ask(sym, question, told).startswith("В памяти этого нет")


# ------------------------------------------------------------ подсказка модели

def test_prompt_separates_found_from_merely_present(sym):
    sym.mind.llm = model = Model()
    sym.remember("Отпуск начнётся в июле", kind="dialog")
    ask(sym, "как зовут кота?", "Кота зовут Барсик", "Машину помыл")
    assert "Барсик" in section(model.prompt, FOUND)
    # Сказанное тем же разговором видно как соседняя реплика, а не как найденное (core/talk.py).
    assert not any(line.startswith("- ") and "Отпуск" in line for line in section(model.prompt, FOUND).splitlines())
    assert "июле" in section(model.prompt, FOUND) + section(model.prompt, OTHER)
    # Своё из этой же переписки модель видит репликами: второй раз в «других записях» его нет.
    assert "Машину помыл" in model.said and "Машину" not in section(model.prompt, OTHER)


def test_long_story_still_finds_its_memories(sym):
    sym.mind.llm = model = Model()
    ask(sym, "Опять кашлял всю ночь, спал плохо, утром голова тяжёлая, может, дело в том, "
             "что на складе столько пыли и маска старая", "Маска на складе от пыли не спасает")
    assert "не спасает" in section(model.prompt, BEFORE)


def test_prompt_says_when_nothing_fits(sym):
    sym.mind.llm = model = Model()
    sym.remember("Кота зовут Барсик", kind="dialog")
    ask(sym, "какая погода завтра?")
    assert "подходящих к вопросу не нашлось" in section(model.prompt, FOUND)
    assert "скажи, что не помнишь" in section(model.prompt, OTHER)


def test_earlier_questions_are_not_shown_as_memories(sym):
    sym.mind.llm = model = Model()
    ask(sym, "как зовут кота?", "Кота зовут Барсик", "где сейчас кот?")
    assert "Барсик" in section(model.prompt, FOUND) and "где сейчас кот" not in model.prompt
