"""Контур понимания владельца: проверки из спецификации OUL v0.1.

Что работает, здесь закреплено. Чего ещё нет, помечено xfail(strict): когда это сделают, тест сам
напомнит снять пометку.
"""

import datetime
import threading

import pytest

from core import word_forms
from core.habits import find
from core.sce.knowledge import evaluate
from core.sce.observer import observe
from core.sce.store import KnowledgeStore

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")
PUMP = "Насос Гамма перегрелся, фильтр Дельта забит"
WIFE = ("Мою жену зовут Ольга", "Если жена заболела, то купить мандарины")
SON = ("Моего сына зовут Давид", "Если сын кашляет, то дать сироп")
SONS = ("Моего сына зовут Давид", "Моего сына зовут Марк")


def _open(root):
    import symbiont_core
    return symbiont_core.Symbiont(root=root, show_recovery_phrase=False)


@pytest.fixture
def sym(tmp_path):
    made = _open(tmp_path / "sim")
    yield made
    made.close()


def say(sym, *lines):
    """Ответ на последнюю реплику."""
    return [sym.converse(line)["response"] or "" for line in lines][-1]


def seen_by_sce(sym, tmp_path):
    store = KnowledgeStore(tmp_path / "sce" / "knowledge.jsonl")
    observe(sym.memory.path, store)
    return list(store.records.values())


# ---------------------------------------------------------------- понимание

@needs_words
def test_two_words_for_one_thing_are_one_thing_for_memory(sym):         # OUL-U-01
    say(sym, "Топливо — это дрова", "Дрова лежат под навесом за сараем")
    assert "навес" in say(sym, "где лежит топливо?")
    assert "Дрова лежат под навесом за сараем" in {m.text for m in sym.memory.all_memories(limit=None)}


@needs_words
@pytest.mark.parametrize("known, said", [                               # OUL-U-01
    (WIFE, "Ольга заболела"),
    (WIFE, "ольга опять заболела"),
    (WIFE, "Ольга и Диана заболели"),
    (WIFE, "Ольга сказала, что заболела"),
    (WIFE, "Ольга Петровна из школы здорова, а Ольга заболела"),
    (SON, "Давид пришёл из школы, кашляет"),
    ((*SONS, SON[1]), "Марк кашляет"),
    (("Мою тёщу зовут Нина Петровна", "Если тёща приехала, то убрать кота"), "Нина Петровна приехала"),
    (("Собаку зовут Рекс", "Если собака не ест, то звонить Ренате"), "Рекс не ест"),
    (("Топливо — это дрова", "Если дрова кончились, то звонить Павлу"), "Топливо кончилось"),
    (("Мою жену зовут Ольга", "Если Ольга заболела, то купить мандарины"), "Жена заболела")])
def test_two_words_for_one_thing_are_one_thing_for_rules(sym, known, said):
    answer = say(sym, *known, said)
    assert "Вывод: " in answer and f"«{said}»" in answer                # показано сказанное, а не замена


@needs_words
@pytest.mark.parametrize("known, said", [
    (WIFE, "Соседка Ольга заболела"),
    (WIFE, "Ольга Петровна из школы заболела"),
    (WIFE, "ольга петровна заболела"),
    (WIFE, "Подруга Ольги заболела"),
    (WIFE, "Ольга говорит, что Диана заболела"),
    (WIFE, "Ольга уехала, кот заболел"),
    (WIFE, "Жена Степана заболела"),
    (SON, "Сын соседа кашляет"),
    (SON, "Давид в школе, Соня кашляет"),
    (("Мою маму зовут Ольга", *WIFE), "Ольга заболела"),
    ((*SONS, "Если Марк кашляет, то дать сироп"), "Давид кашляет"),
    (("Мою бабушку зовут Анна Ивановна", "Если бабушка звонила, то перезвонить"), "Соседка Анна Ивановна звонила"),
    (("Тачка — это машина", "Если машина не заводится, то проверить свечи"), "Тачка соседа не заводится")])
def test_rules_do_not_take_one_person_for_another(sym, known, said):
    assert "Вывод: " not in say(sym, *known, said)


@needs_words
def test_a_name_leads_to_a_rule_only_when_asked_what_to_do(sym):
    say(sym, *WIFE, "Ольга купила хлеб", "Ольга заболела")
    assert "Вывод: купить мандарины" in say(sym, "что делать с Ольгой?")
    assert "«Ольга купила хлеб»" in say(sym, "что купила Ольга?").split("\n")[0]
    assert "«Ольга заболела»" in say(sym, "как Ольга?").split("\n")[0]


@needs_words
def test_rule_watch_knows_who_is_who(sym):
    say(sym, *WIFE)
    sym.remember("Ольга заболела", kind="fact")
    assert [alert["consequence"] for alert in sym._rule_alerts] == ["купить мандарины"]


@needs_words
def test_a_broken_module_does_not_silence_the_rules(sym, monkeypatch):
    """Имена не ответили — правила работают как без них, а о сбое один раз сказано в журнале."""
    say(sym, *WIFE)

    def broken(text):
        raise ValueError("сломалось")
    monkeypatch.setattr(sym.mind.aliases, "meant", broken)
    assert "Вывод" not in say(sym, "Ольга заболела") and "Вывод: купить мандарины" in say(sym, "Жена заболела")
    told = [event["payload"] for event in sym.journal.all_events() if event["type"] == "context.exchange_failed"]
    assert told == [{"topic": "meant", "module": "aliases", "error_type": "ValueError"}]


@needs_words
def test_one_case_is_not_a_habit():                                     # OUL-U-02
    evening = datetime.datetime(2026, 12, 1, 21, tzinfo=datetime.timezone.utc)
    assert find([(evening, "Выпил кофе"), (evening + datetime.timedelta(hours=10), "Почти не спал")]) == []


def test_rule_waits_for_its_condition(sym):                             # OUL-U-03
    answer = say(sym, "Если давление ниже 2 бар, то чистить фильтр", "что делать с фильтром?")
    assert "Вывод: чистить фильтр" not in answer and "нет данных" in answer


@needs_words
def test_every_variant_is_shown_when_the_question_fits_many(sym):       # OUL-I-01: показать все или спросить
    answer = say(sym, "Ключи от гаража висят у двери", "Ключи от машины в синей куртке", "где ключи?")
    assert "гараж" in answer and "машин" in answer


def test_what_the_owner_explains_stays_his_words(sym):                  # OUL-I-02
    say(sym, "Топливо — это дрова")
    assert {m.source for m in sym.memory.all_memories(limit=None) if m.text == "Топливо — это дрова"} == {"human"}


@needs_words
def test_understanding_survives_restart(tmp_path):                      # OUL-I-03
    first = _open(tmp_path / "sim")
    say(first, "Топливо — это дрова", "Дрова лежат под навесом за сараем")
    first.close()
    again = _open(tmp_path / "sim")
    try:
        assert "identity" in again.context.snapshot()                   # снимок собран заново при запуске
        assert "навес" in say(again, "где лежит топливо?")
    finally:
        again.close()


# ---------------------------------------------------------------- чему нельзя верить

@pytest.mark.parametrize("kind", ["llm", "derived"])
def test_neither_models_nor_own_conclusions_prove_anything(tmp_path, kind):      # OUL-U-04, OUL-S-02
    store = KnowledgeStore(tmp_path / "knowledge.jsonl")
    coffee, sleep = (store.concept(word, word)["concept_id"] for word in ("кофе", "сон"))
    record = store.link(coffee, "связано с", sleep)["record_id"]
    for number in range(3):
        store.add_evidence(record, "support", f"{kind}-{number}", root_source_id=f"{kind}-{number}", source_kind=kind)
    assert store.get(record).status == "UNKNOWN" and not evaluate(store.get(record)).support_roots


@pytest.mark.parametrize("copies", [
    ("night_worker", "reflection"),
    pytest.param(("mic",), marks=pytest.mark.xfail(strict=True, reason="повтор той же фразы считается новым источником")),
    pytest.param(("p2p",), marks=pytest.mark.xfail(strict=True, reason="повтор той же фразы считается новым источником"))])
def test_a_copy_is_not_a_second_witness(sym, tmp_path, copies):         # OUL-S-01
    sym.memory.remember(PUMP, kind="dialog", source="human")
    for source in copies:
        sym.memory.remember(PUMP, kind="note", source=source)
    records = seen_by_sce(sym, tmp_path)
    assert records and {record.status for record in records} == {"UNKNOWN"}


def test_being_sure_is_not_being_allowed(sym):                          # OUL-S-03
    before = sym.permissions.snapshot()
    store = sym.sce.store
    record = store.create("Симу можно выполнять команды", "task_execution").record_id
    store.add_evidence(record, "support", "said", root_source_id="owner", source_kind="owner")
    store.add_check(record, "получилось", True)
    assert store.get(record).status == "VALIDATED"
    assert sym.permissions.snapshot() == before and not sym.permissions.check("task_execution")


# ---------------------------------------------------------------- старое не сломалось

def test_talk_works_without_memory_v2(sym):                             # OUL-R-01
    assert not getattr(sym.memory_v2, "enabled", False)
    assert "сметан" in say(sym, "Кот любит сметану", "что любит кот?")


def test_sce_thinks_without_a_model(sym):                               # OUL-R-02
    say(sym, "Насос Гамма гудит, фильтр Дельта забит", "Насос Гамма гудит, мотор Сигма греется")
    assert sym.sce._llm_for(background=True) is None and len(sym.sce.think(3)) == 3


def test_sce_worker_starts_once_and_stops_with_sim(tmp_path):           # OUL-R-03
    sym = _open(tmp_path / "sim")
    worker = sym.sce_worker
    worker.start()
    thread = worker._thread
    worker.start()
    assert worker._thread is thread and worker.stop()
    worker.start()
    sym.close()
    assert not worker.is_running() and "SCEWorker" not in {t.name for t in threading.enumerate()}
