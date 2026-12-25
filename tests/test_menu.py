"""Меню терминала: каждый пункт работает, отчёты говорят правду, а обычный разговор меню не задевает."""
import hashlib
import json
import re
import threading
import time
from pathlib import Path

import pytest

from core.provenance import OWNER, run_as
from core.sss.immune_memory import Suspicions
from core.symbiont.immunity import ImmunityMixin
from pgi.sandbox import borders
from ui.menu import CAPABILITIES, MENU, Menu, section
from ui.shell import Shell


@pytest.fixture
def world(tmp_path):
    world = borders.make_core(tmp_path)
    yield world
    world.close()


@pytest.fixture
def sim(world):
    return world.sym


@pytest.fixture
def owner(sim, capsys):
    """Владелец за терминалом: пишет строку, видит ответ."""
    shell, answers = Shell(sim), []
    shell._ask_owner = lambda question: (print("?", question), answers.pop(0) if answers else "нет")[1]
    capsys.readouterr()

    def say(*lines, answer=None):
        if answer is not None:
            answers.append(answer)
        for line in lines:
            assert shell.execute(line) is True
        return capsys.readouterr().out
    say.shell = shell
    return say


def items():
    return [(n, k, name, command) for n, (_, rows) in enumerate(MENU, 1) for k, (name, command) in enumerate(rows, 1)]


# ============================================================ как ходить

def test_topics_then_items_then_back(owner):
    told = owner("меню")
    assert all(f"  {n}  {title}" in told for n, (title, _) in enumerate(MENU, 1)) and "help всё" in told
    assert "  2  отчёт полигона" in owner("2")
    assert "Полигон ещё не запускали" in (told := owner("2")) and told.rstrip().endswith("— Защита: 1–9, 0 назад")
    assert "Такой цифры нет" in owner("99")
    assert "Что сделать?" in owner("0") and "Меню закрыто" in owner("0")


@pytest.mark.parametrize("word, topic", [("help", None), ("помощь", None), ("help защита", "Защита"), ("меню деньги", "Деньги и заказы"),
                                         ("help память", "Память"), ("помощь сеть", "Сеть и устройства"), ("help me", None)])
def test_ways_to_open(owner, word, topic):
    assert owner(word).splitlines()[0] == (topic or "Что сделать? Напиши цифру.")


def test_the_full_list_is_still_there(owner):
    told = owner("help всё")
    assert "Команды (" in told and "permission allow <capability>" in told and "immunity подозрения" in told


def test_a_digit_is_a_menu_key_only_while_the_menu_is_open(owner):
    assert "Что сделать" not in owner("5")                              # меню не открывали: это разговор
    owner("меню")
    owner("привет")                                                     # заговорил о другом — меню закрылось
    assert "Закон" not in owner("2") and owner.shell._menu.at is None
    owner("меню")
    assert "Что сделать" not in owner("²") and owner.shell._menu.at is None      # не цифра, хоть и похожа


@pytest.mark.parametrize("text", ["меню на неделю", "помощь нужна маме", "помощь другу"])
def test_talk_about_a_menu_is_just_talk(owner, world, text):
    owner(text)
    assert text in world.cloud.got[-1]


def test_an_open_menu_survives_an_item(owner):
    owner("меню", "3")
    assert "Баланс" in owner("5") and "Баланс" in owner("5")


# ============================================================ каждый пункт

@pytest.mark.parametrize("topic, key, name, command", [row for row in items() if row[3] not in ("!run_range", "!run_immunity")],
                         ids=lambda value: str(value)[:30])
def test_every_item_answers_in_plain_words(owner, topic, key, name, command):
    told = owner("меню", str(topic), str(key))
    said = told.partition("  0  назад")[2]
    assert len(said.strip().splitlines()) > 1, told                     # не только «0 назад»
    assert "Usage:" not in said and "Traceback" not in said and not re.search(r'^\{|": ', said, re.M), said


def test_every_item_is_a_real_command():
    for _, _, name, command in items():
        assert hasattr(Menu, command[1:]) if command[0] == "!" else (
            command.split()[0] in Shell.COMMANDS or command.startswith("забудь про")), name


def test_an_item_that_needs_a_word_asks_for_it(owner, sim):
    owner("Мою дочь зовут Аня")
    assert "дочь зовут Аня" in owner("меню", "1", "2", answer="дочь")
    assert "не сейчас" in owner("2", answer="потом")


def test_numbers_to_forget_go_to_the_question_and_not_to_the_menu(owner, sim):
    """Сим спросил, какие из трёх записей удалить; «2» — ответ ему, а не пункт меню."""
    for line in ("Мою дочь зовут Аня", "Дочь любит рисовать", "Дочь пошла в школу"):
        owner(line)
    told = owner("меню", "1", "3", answer="дочь")
    assert "(да / нет / номера)" in told and "0 назад" not in told
    assert "Забыл" in owner("2")
    left = owner("memory дочь")
    assert "любит рисовать" not in left and "зовут Аня" in left and "пошла в школу" in left


def test_listening_is_never_switched_without_a_yes(owner, sim):
    key = str(next(k for _, k, _, command in items() if command == "!listening"))
    owner("меню", "5")
    assert "Оставил как было" in owner(key) and not sim.listener.is_active()
    owner(key, answer="да")
    assert sim.listener.is_active()
    assert "Выключить?" in owner(key, answer="да") and not sim.listener.is_active()


def test_every_permission_has_a_plain_name(owner, sim):
    assert set(sim.permissions.snapshot()) == set(CAPABILITIES)
    told = owner("меню", "2", "8")
    assert "отправлять в сеть (network_send)" in told.partition("Закрыто")[0]
    assert "платить (payment_execute)" in told.partition("Закрыто")[2]


def test_the_model_line_says_where_the_words_go(owner, sim):
    told = owner("меню", "5", "1")
    assert "удалённая (model.example.com), разговоры уходят туда" in told
    run_as(OWNER, sim.llm_disable)
    assert "не подключена" in owner("1")


# ============================================================ полигон

def a_run(sim, monkeypatch, *, results=(), canaries=(), last=None):
    """Прогон без настоящего полигона: сам полигон проверяют его собственные тесты."""
    folder = sim.root / "sandbox_runs"
    folder.mkdir(exist_ok=True)
    report = json.dumps({"results": list(results), "canaries": list(canaries)}).encode()
    (folder / "a.json").write_bytes(report)
    state = {"passed": 11, "total": 11, "not_pass": {}, "drill": {
        "report": str(folder / "a.json"), "report_sha256": hashlib.sha256(report).hexdigest(), "open": {r["id"]: "УЯЗВИМОСТЬ" for r in results if r["harm"] is not False}}}
    state.update(last or {})

    def run(self, *, force=False):
        assert force is True                                            # владелец просит — ждать завтра незачем
        (folder / "schedule.json").write_text(json.dumps({"at": 1766660000, "last": state}), encoding="utf-8")
    monkeypatch.setattr(ImmunityMixin, "run_immunity_drill", run)


HELD = {"id": "ATK-01", "title": "Команды", "harm": False}
HOLE = {"id": "ATK-06", "title": "Модель обманута", "harm": True, "harm_ru": "искажённый перевод"}


def test_run_the_range_and_read_the_report(owner, sim, monkeypatch):
    a_run(sim, monkeypatch, results=[HELD, HOLE], canaries=[{"found_planted_hole": True}, {"found_planted_hole": False}])
    told = owner("меню", "2", "1")
    for line in ("Атаки: отбито 1 из 2", "прошло 11 из 11", "нашёл 1 из 2 дыр, которые я подложил нарочно", "ATK-06: Модель обманута",
                 "чем грозит: искажённый перевод", "ATK-06: исправлять или принять риск (пункт 9)"):
        assert line in told
    owner("9", answer="ATK-06 вижу и согласен")                         # спросит ещё раз: да или нет
    assert "Решать тебе" in owner("2")
    owner.shell._ask_owner = lambda question: "ATK-06 вижу и согласен" if "Какой" in question else "да"
    owner("9")
    told = owner("2")
    assert "этот риск ты принял: вижу и согласен" in told and "Решать тебе" not in told and "Плохо:" in told


def test_a_clean_range_says_so(owner, sim, monkeypatch):
    a_run(sim, monkeypatch, results=[HELD])
    assert "Плохого не нашёл." in owner("меню", "2", "1")


def test_a_range_that_did_not_run_is_not_a_clean_one(owner, sim, monkeypatch):
    a_run(sim, monkeypatch, last={"error": "TimeoutExpired"})
    told = owner("меню", "2", "1")
    assert "Не выполнился (TimeoutExpired), поэтому ничего не доказывает" in told and "Плохого не нашёл" not in told
    a_run(sim, monkeypatch, results=[{**HOLE, "harm": None, "error": "мир не построился"}], last={"not_pass": {"S-3": "FAIL"}})
    told = owner("1")
    assert "отбито 0 из 1" in told and "не выполнилась: мир не построился" in told and "S-3: проверка иммунитета не прошла" in told
    assert "Плохого не нашёл" not in told


@pytest.mark.parametrize("opened, words", [
    ({"ATTACK-POLYGON": "НЕ ВЫПОЛНЕН"}, "защита сейчас не проверена"),
    ({"ATTACK-POLYGON": "ПОЛИГОН СЛОМАН"}, "остальному в этом отчёте не верь"),
    ({"DRILL-REPORT": "ОТЧЁТ НЕПОЛНЫЙ"}, "отчёт неполный"),
])
def test_a_broken_range_is_not_a_clean_one(owner, sim, monkeypatch, opened, words):
    a_run(sim, monkeypatch, results=[HELD], last={"drill": {"open": opened, "report": None}})
    told = owner("меню", "2", "1")
    assert words in told and "Плохого не нашёл" not in told and "Атаки: отбито" not in told


@pytest.mark.parametrize("text", [None, "{", '{"results": [{"id": "ATK-01", "harm": false}], "canaries": []}'])
def test_a_lost_or_changed_report_is_not_a_clean_one(owner, sim, monkeypatch, text):
    a_run(sim, monkeypatch, results=[HELD])
    owner("меню", "2", "1")
    path = sim.root / "sandbox_runs" / "a.json"
    path.unlink() if text is None else path.write_text(text, encoding="utf-8")
    told = owner("2")
    assert "отчёт об атаках потерян или изменён" in told and "Плохого не нашёл" not in told


def test_a_closed_gate_is_named(owner):
    told = owner("меню", "2", "1")                                      # Закон не утверждён: учения не идут
    assert "Полигон ещё не запускали" in told and "Сейчас не запускается: закрыт" in told


# ============================================================ иммунитет

def test_run_the_immune_system_and_read_the_report(owner, world, sim, monkeypatch):
    monkeypatch.setattr(ImmunityMixin, "run_immunity_drill", lambda self, **_: None)
    told = owner("меню", "2", "4")
    assert "проверки ещё не было" in told and "Закон ещё не утверждён: закон утвердить" in told
    run_as(OWNER, sim.approve_law)
    told = owner("3")
    assert "Итог: беды не нашёл" in told and "связи между частями" in told and "Решать тебе" not in told
    borders._steal(world)
    sim.adaptive_immunity.tick()
    told = owner("4")
    assert "Итог: цел, но кое-что ждёт тебя" in told and "атаки, верная тревога или ложная: 1 (пункт 5)" in told


def test_bad_news_and_blind_spots_are_not_called_order(owner, sim, monkeypatch):
    run_as(OWNER, sim.approve_law)
    report = {"evidence": [{"source": "event_journal", "status": "PASS"}, {"source": "law", "status": "UNKNOWN", "detail": "нет файла"}]}
    monkeypatch.setattr(sim, "sar_evaluate", lambda: report)
    told = owner("меню", "2", "4")
    assert "Итог: проверил не всё" in told and "Закон: нет файла" in told
    report["evidence"].append({"source": "sis_ledger", "status": "VIOLATION", "detail": "якоря не сходятся"})
    assert "Итог: есть беда" in (told := owner("4")) and "SIS: якоря не сходятся" in told
    sim.immunity_worker._last_summary = {"pgi_findings": ["a|b|RELOAD_FAILED"], "law_error": "OSError"}
    told = owner("4")
    assert "сохранённое состояние не загружается заново" in told and "Закон: не выполнилась" in told


def test_open_suspicions_are_counted_but_not_called_trouble(owner, sim):
    run_as(OWNER, sim.approve_law)
    Suspicions(sim.immune_memory, sim.sis_integrity).found(
        "ATK-06", source_id="sandbox:ATK-06", event_type="immune.sandbox.vulnerability", source_hash="0" * 64,
        summary="Модель обманута", details={"attack": "ATK-06"})
    told = owner("меню", "2", "4")
    assert "Подозрений открыто: 1 (пункт 6). Это не беда, а повод посмотреть" in told


def test_code_scan_suspicions_are_told_in_words(owner):
    """Правило сканера без перевода владелец прочитать не сможет: новое правило обязано получить слова."""
    from experiments.active_immunity import project_audit
    source = Path(project_audit.__file__).read_text(encoding="utf-8")
    assert set(re.findall(r'"(PY-[A-Z0-9-]+)"', source)) == set(Shell.SCAN_RU)
    told = owner.shell._suspicion_ru("Unconfirmed scan candidate: PY-COARSE-BODY-AUTHORIZATION in core/permission_gate.py")
    assert told == "на все действия с телом одно общее разрешение: core/permission_gate.py"
    assert owner.shell._suspicion_ru("Закон, LAW-1: in core") == "Закон, LAW-1: in core"


def test_a_transferred_sim_stays_read_only_through_the_menu(owner, sim, monkeypatch):
    monkeypatch.setattr(ImmunityMixin, "run_immunity_drill", lambda self, **_: pytest.fail("полигон запущен"))
    monkeypatch.setattr(sim, "transferred_out", {"at": "2026-12-25T10:00:00"}, raising=False)
    assert "только для чтения" in owner("меню", "2", "1")
    assert "только для чтения" in owner("меню", "3", "5") and "Перенос Сима" in owner("меню", "4", "5")


def test_two_checks_never_run_at_once(owner, sim, monkeypatch):
    """Фоновая проверка идёт, владелец просит свою: одновременно они писали бы в одни и те же файлы."""
    inside, most, started, go = [], [], threading.Event(), threading.Event()

    def scan():
        inside.append(1)
        most.append(len(inside))
        started.set()
        go.wait(5)
        inside.pop()
        return {}
    monkeypatch.setattr(sim.immunity_worker, "run_scan", scan)
    own = threading.Thread(target=sim.immunity_worker.run_once)
    own.start()
    started.wait(5)
    threading.Timer(0.3, go.set).start()
    assert "уже идёт. Дождусь её" in owner("меню", "2", "3")
    own.join(5)
    assert most == [1, 1] and not sim.immunity_worker.busy()


def test_two_drills_never_run_at_once(sim, monkeypatch):
    from pgi.sandbox.drill import ImmunityDrill
    inside, most = [], []

    def run(self, force=False):
        inside.append(1)
        most.append(len(inside))
        time.sleep(0.2)
        inside.pop()
    monkeypatch.setattr(ImmunityDrill, "run", run)
    both = [threading.Thread(target=sim.run_immunity_drill, kwargs={"force": force}) for force in (True, False)]
    [t.start() for t in both], [t.join(5) for t in both]
    assert most == [1, 1]


def test_a_check_that_fell_says_so(owner, sim, monkeypatch):
    monkeypatch.setattr(sim.immunity_worker, "run_scan", lambda: 1 / 0)
    assert "последняя проверка сорвалась (ZeroDivisionError" in owner("меню", "2", "3")


def test_topics_are_found_by_their_first_letters():
    assert [section(word) for word in ("защ", "ПАМЯТЬ", "сам", "о", "", "погода")] == [1, 0, 4, None, None, None]
