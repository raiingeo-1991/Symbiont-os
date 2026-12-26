"""Контрольная ко второму классу школы Сима: построй правило сам."""
import random

import pytest

from core import word_forms
from experiments.school import class2_exam as exam
from experiments.school.class2_find_the_rule import Builder, Rule, canonical

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

GRANDPA = ("Иван отец Марка, Марк отец Олега → Иван дед Олега? да",
           "Пётр отец Ивана, Иван отец Глеба → Пётр дед Глеба? да",
           "Игорь отец Антона, Антон отец Егора → Игорь дед Егора? да")
FAMILY = ("Борис отец Романа", "Роман отец Павла")


def taught(*lines, book=None):
    pupil, last = Builder(book), ""
    for line in lines:
        last = pupil.hear(line)
    return pupil, last


def test_grandfather():
    pupil, _ = taught(*GRANDPA, "не бывает", *FAMILY)
    assert pupil.hear("Борис дед Павла?").startswith("Да.")
    assert pupil.hear("кто дед Павла?").startswith("Борис.")
    assert pupil.hear("Павел дед Бориса?").startswith("Не знаю")


def test_one_rule_stands_on_another():
    pupil, _ = taught(*GRANDPA, "не бывает",
                      "Иван дед Марка, Марк отец Олега → Иван прадед Олега? да",
                      "Пётр дед Ивана, Иван отец Глеба → Пётр прадед Глеба? да",
                      "Игорь дед Антона, Антон отец Егора → Игорь прадед Егора? да", "не бывает",
                      *FAMILY, "Павел отец Тимура")
    assert pupil.hear("Борис прадед Тимура?").startswith("Да.")


def test_needless_facts_are_thrown_away():
    pupil, _ = taught("Аня любит Борю, Боря учит Витю, Аня знает Витю → Витя младше Бори? да",
                      "Марк учит Лену, Соня любит Марка → Лена младше Марка? да",
                      "Нина учит Риту, Рита знает Олега → Рита младше Нины? да", "не бывает")
    assert [rule.body for rule in pupil.rules] == [(("учит", 1, 0),)]


def test_an_objection_makes_it_look_further():
    """Настоящее правило — из двух условий, а примеры сначала похожи на одно."""
    pupil, last = taught(*(f"{a} учит {b}, {a} любит {b} → {c} хвалит {d}? да" for a, b, c, d in (
        ("Аня", "Борю", "Аня", "Борю"), ("Марк", "Лену", "Марк", "Лену"), ("Соня", "Нину", "Соня", "Нину"))))
    assert "Придумал правило" in last
    assert "Ищу дальше" in pupil.hear("бывает")
    while pupil.asking and len(pupil.asking[0].body) < 2:
        pupil.hear("бывает")
    pupil.hear("не бывает")
    assert len(pupil.rules[0].body) == 2


def test_it_finds_an_objection_in_what_it_heard():
    _, last = taught("Борис отец Романа", "Роман отец Павла", "Борис не дед Павла", *GRANDPA)
    assert "сам нашёл, где она ломается" in last


def test_tomorrow_it_remembers_and_a_struck_line_is_forgotten(tmp_path):
    book = tmp_path / "class2.txt"
    first, _ = taught(*GRANDPA, "не бывает", *FAMILY, book=book)
    assert Builder(book).rules == first.rules and Builder(book).facts == []
    lines = book.read_text(encoding="utf-8").split("\n")
    book.write_text("\n".join(line for line in lines if "Антон" not in line), encoding="utf-8")
    assert Builder(book).rules == []                # без третьего примера вопроса не было, и «не бывает» ни к чему


def test_the_same_rule_in_other_letters_is_the_same_rule():
    assert canonical([("отец", 0, 5), ("отец", 5, 1)]) == canonical([("отец", 2, 1), ("отец", 0, 2)])


@pytest.mark.parametrize("size", [1, 2, 3])
def test_rules_made_by_chance(size):
    marks, found = exam.Counter(), 0
    for seed in range(12):
        rnd = random.Random(f"test{size}{seed}")
        rule = exam.secret(rnd, size)
        words = [rel for rel, _, _ in rule.body if rel != rule.relation] + ["знает"]
        pupil = Builder()
        exam.teach(pupil, rnd, [rule], words)
        found += any(isinstance(mine, Rule) and mine.body == rule.body for mine in pupil.rules)
        exam.quiz(pupil, rnd, [rule], words, marks)
    assert found >= 11 and marks["выдумал"] == 0


def test_maxim_is_one_person():
    pupil, _ = taught("Сергей не помогает Максиму, Сергей не предупреждает Максима → Сергей доверяет Максиму? нет")
    assert {name for f in pupil.examples[0].facts for name in (f.who, f.whom)} == {"сергей", "максим"}


def test_the_owners_protocol_294401():
    """Пять историй владельца, без подсказок и без ответов на вопросы Сима."""
    from experiments.school.class2_protocol import run
    pupil, steps, table = run()
    assert [step["before"][0] for step in steps] == ["не знаю", "да", "да", "да", "нет"]
    assert [pupil.say(rule) for rule, _ in steps[-1]["alive_yes"]] == ["если А помогает Б и А предупреждает Б, то А доверяет Б"]
    assert [answer for _, _, answer, _ in table] == ["да", "нет", "нет", "нет"]
    assert pupil.rules == []            # двух примеров мало, а владелец ничего не подтверждал


def test_silence_is_not_no():
    pupil, _ = taught("Аня не помогает Боре → Аня хвалит Борю? нет", "Марк не помогает Лене → Марк хвалит Лену? нет",
                      "Соня не помогает Диме → Соня хвалит Диму? нет", "не бывает", "Иван знает Олега")
    assert pupil.hear("Иван хвалит Олега?").startswith("Не знаю")
    pupil.hear("Иван не помогает Олегу")
    assert pupil.hear("Иван хвалит Олега?").startswith("Нет. Ты говорил: «Иван не помогает Олегу».")


def test_the_owner_asks_about_a_case_and_sim_stays_the_same():
    from experiments.school.class2_protocol import WORD, Interview, run
    talk = Interview(run()[0])
    before = list(talk.pupil.examples), talk.pupil.hypotheses(WORD)
    for line in ("А помогает Б.", "А предупреждает Б.", "Но А не доверяет Б."):
        talk.hear(line)
    assert talk.hear("Ты считаешь, что такое возможно?").startswith("Не знаю")
    assert "С наблюдениями совместим" in talk.hear("1. Совместим ли этот случай с твоими текущими наблюдениями?")
    assert "не «да», а «не знаю»" in talk.hear("2. Если учитель подтвердит, что такой случай бывает, что именно ты изменишь?")
    assert "Уцелеет догадок: 5" in talk.hear("3. Какие из твоих прежних гипотез придётся отбросить?")
    assert "новая черта" in talk.hear("4. Какие данные нужны, чтобы сформулировать новое правило?")
    assert (talk.pupil.examples, talk.pupil.hypotheses(WORD)) == before
    assert "не хватает черты" in talk.hear("бывает")
    for a, b, c in (("Иван", "Петру", "Петра"), ("Марк", "Диме", "Диму"), ("Лена", "Соне", "Соню")):
        last = talk.hear(f"{a} помогает {b}, {a} предупреждает {c}, {a} уважает {c} → {a} доверяет {b}? да")
    assert "Придумал правило: если А уважает Б" in last
    assert "Ищу дальше" in talk.hear("бывает")


def test_five_stories_of_the_owner_with_baits():
    """Приманки «знает», «опасается», «любит» есть и там, где доверяют, и там, где нет."""
    from experiments.school.class2_protocol import Interview, run
    talk = Interview(run()[0])
    for line in ("1. Алексей помогает Борису, предупреждает Бориса, уважает Бориса, знает Бориса. Алексей доверяет Борису.",
                 "2. Виктор помогает Глебу, предупреждает Глеба, уважает Глеба, опасается Глеба. Виктор доверяет Глебу.",
                 "3. Денис помогает Илье, предупреждает Илью, уважает Илью, любит Илью. Денис доверяет Илье."):
        assert "если А помогает Б и А предупреждает Б" in talk.hear(line)
    last = talk.hear("4. Роман помогает Павлу, предупреждает Павла, не уважает Павла, хорошо знает Павла. Роман не доверяет Павлу.")
    assert "Передумал" in last and "Придумал правило: если А уважает Б, то А доверяет Б" in last
    assert "«Антон доверяет Борису»" in last            # там про уважение не сказали, и он это заметил
    talk.hear("5. Сергей помогает Максиму, предупреждает Максима, не уважает Максима, любит Максима. Сергей не доверяет Максиму.")
    assert talk.pupil.asking and talk.pupil.asking[0].body == (("уважает", 0, 1),)


def _after_the_talk():
    from experiments.school.class2_protocol import FIRST_TALK, Interview, run
    talk = Interview(run()[0])
    for line in FIRST_TALK.read_text(encoding="utf-8").splitlines():
        talk.hear(line)
    return talk


def test_if_does_not_work_backwards():
    """«Помогает и уважает → доверяет» ничего не говорит о том, доверяют ли без помощи."""
    talk, back = _after_the_talk(), "Бывает ли, что А доверяет Б, но А не помогает Б?"
    assert talk.hear("правила") == "• если А помогает Б и А уважает Б, то А доверяет Б"
    answer = talk.hear(back)
    assert answer.startswith("Не знаю") and "молчит о том" in answer and "«помогает» было в 5 из них" in answer
    assert len(talk.pupil.rules) == 1                       # от вопроса ничего не изменилось
    assert "обязательное условие" in talk.hear("не бывает")
    assert talk.hear(back).startswith("По моему правилу не бывает")


def test_the_teacher_says_it_happens():
    talk, back = _after_the_talk(), "Бывает ли, что А доверяет Б, но А не помогает Б?"
    talk.hear(back)
    assert "не обязательное условие" in talk.hear("бывает")
    assert talk.hear(back).startswith("Бывает") and len(talk.pupil.rules) == 1


def test_what_he_has_seen_he_says():
    talk = _after_the_talk()
    assert "сам видел: «Денис доверяет Илье»" in talk.hear("Бывает ли, что А доверяет Б и А любит Б?")
    assert talk.hear("Бывает ли, что А помогает Б, А уважает Б, но А не доверяет Б?").startswith("По моему правилу не бывает")
