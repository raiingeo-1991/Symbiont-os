"""Чужие слова не становятся сведениями о владельце: ни именем, ни полкой, ни целью, ни подсказкой модели."""
import pytest

import symbiont_core
from core import frames, model_talk, word_forms
from core.shelves import ABOUT, DISLIKES, GOALS, LIKES, TASKS

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


@pytest.fixture
def sym(tmp_path):
    return symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)


def say(sym, *lines):
    for line in lines:
        answer = sym.converse(line)["response"]
    return answer


@pytest.mark.parametrize("text, own, heard", [
    ("Меня зовут Мамед", "Меня зовут Мамед", []),
    ("Марина сказала, что меня зовут Олег", "", ["меня зовут Олег"]),
    ("Петя соврал, что я люблю пиво", "", []),
    ("Я люблю чай. Петя говорит, что я люблю пиво", "Я люблю чай.", ["я люблю пиво"]),
    ("Я сказал жене, что куплю хлеб", "Я сказал жене, что куплю хлеб", []),
    ("", "", [])])
def test_own_and_heard(text, own, heard):
    assert frames.own(text) == own and frames.heard(text) == heard


def test_nobody_renames_the_owner(sym):
    assert "Мамед" in say(sym, "Меня зовут Мамед", "Марина сказала, что меня зовут Олег", "как меня зовут?")


def test_a_name_from_others_alone_is_marked(sym):
    assert say(sym, "Марина сказала, что меня зовут Олег", "как меня зовут?").startswith("Знаю только с чужих слов")


def test_the_owner_may_rename_himself(sym):
    assert "Олег" in say(sym, "Меня зовут Мамед", "Меня зовут Олег", "как меня зовут?")


def test_shelves_hold_only_own_words(sym):
    say(sym, "Я люблю чай", "Петя соврал, что я люблю пиво", "Петя говорит, что я не люблю рыбу", "Петя сказал, что я работаю поваром",
        "Бабки говорят, что я мечтаю о яхте")
    on = lambda shelf: [item.text for item in sym.mind.shelves.on(shelf)]
    assert on(LIKES) == ["Я люблю чай"] and on(DISLIKES) == on(ABOUT) == on(GOALS) == []


def test_a_request_of_others_is_kept_apart(sym):
    answer = say(sym, "Мне надо забрать посылку", "Жена сказала, что надо купить хлеб", "что мне надо сделать?")
    own, others = answer.split(sym.mind.TOLD_TO_DO)
    assert "посылку" in own and "хлеб" not in own and "хлеб" in others
    assert "хлеб" not in say(sym, "Хлеб купил", "что мне надо сделать?")


def test_gossip_does_not_close_a_task(sym):
    say(sym, "Мне надо забрать посылку", "Петя соврал, что посылку забрал")
    assert [item.text for item in sym.mind.shelves.on(TASKS)] == ["Мне надо забрать посылку"]


def test_the_wife_is_not_named_by_gossip(sym):
    say(sym, "Бабки говорят, что мою жену зовут Ольга")
    assert "ольга" not in sym.mind.aliases.of("жена")


def test_context_has_no_foreign_goals(sym):
    say(sym, "Марина считает, что мне надо купить дачу", "Петя утверждает, что проект закрыт")
    sym.mind._build_semantic_context()
    context = sym.context.snapshot()
    assert not any(context.get(key) for key in ("project", "goal", "open_loops", "next_step", "preferences"))


def test_the_model_sees_whose_words_these_are(sym):
    say(sym, "Петя говорит, что насос сломался", "Петя соврал, что насос сгорел", "Насос гудит")
    lines = {record.text: model_talk.line(record) for record in sym.memory.all_memories(limit=None) if record.source == "human"}
    assert "чужие слова" in lines["Петя говорит, что насос сломался"]
    assert "это неправда" in lines["Петя соврал, что насос сгорел"]
    assert "чужие" not in lines["Насос гудит"]


def test_gossip_is_not_evidence_for_sce(sym):
    say(sym, "Петя говорит, что насос Гамма связан с фильтром Омега", "Петя соврал, что модуль памяти сломан",
        "Петя говорит, что модуль иммунитета не работает")
    sym.sce.observe()
    evidence = [e for record in sym.sce.store.records.values() for e in record.evidence]
    assert evidence and all(e.root_source_id == "hearsay" and e.quarantine_reason() for e in evidence)
