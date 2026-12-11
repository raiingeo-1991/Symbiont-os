"""SCE stress test v0.1 — строгая проверка первого среза.

Блоки:
  A. Фазз инвариантов evaluate() на случайных записях.
  B. Атаки на доказательства (подделка независимости, флагов, LLM-обход).
  C. Шум и коррелированные источники: где SCE начинает ошибаться.
  D. Хранилище: сбой питания, подделка, второй писатель, масштаб.

Каждая проверка: PASS (свойство держится), FAIL (нарушено обещание кода)
или LIMIT (известное ограничение среза, требует решения или следующего этапа).
Запуск из корня проекта: python experiments/research/sce_stress_v01.py [--quick]
"""

import itertools
import json
import os
import random
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.sce.knowledge import (  # noqa: E402
    CONFLICT, REVISED, SUPPORTED, UNKNOWN, UNVERIFIABLE, VALIDATED,
    Check, Evidence, KnowledgeRecord, _STRENGTH, evaluate,
)
from core.sce.store import KnowledgeStore, SCEStoreError  # noqa: E402

QUICK = "--quick" in sys.argv
FUZZ_N = 20000 if QUICK else 200000
results = []


def report(block, name, verdict, detail):
    results.append((block, name, verdict, detail))
    print(f"[{verdict:5}] {block} {name}: {detail}")


# ------------------------------------------------------------ helpers

_id = itertools.count()


def ev(rel, src, root=None, kind="observation", **kw):
    return Evidence(f"e{next(_id)}", rel, src, root or src, kind, **kw)


def chk(passed, simulated=False):
    return Check(f"c{next(_id)}", "check", passed, simulated=simulated)


def rec(evidence=(), checks=(), **kw):
    base = dict(record_id="k", statement="s", subject="t")
    base.update(kw)
    return KnowledgeRecord(evidence=list(evidence), checks=list(checks), **base)


def random_record(rng):
    kinds = ["observation", "owner", "document", "peer", "self_check", "llm"]
    evidence = []
    for _ in range(rng.randint(0, 8)):
        evidence.append(ev(
            rng.choice(["support", "counter"]),
            f"s{rng.randint(0, 5)}",
            root=f"r{rng.randint(0, 4)}",
            kind=rng.choice(kinds),
            authenticated=rng.random() < 0.85,
            verified=rng.random() < 0.85,
            scope_match=rng.random() < 0.9,
        ))
    checks = [chk(rng.random() < 0.7, simulated=rng.random() < 0.3) for _ in range(rng.randint(0, 3))]
    return rec(
        evidence, checks,
        quantifier=rng.choice(["SOME", "ALL"]),
        causal=rng.random() < 0.3,
        missing=["x"] if rng.random() < 0.1 else [],
        research_open=rng.random() < 0.1,
        unverifiable=rng.random() < 0.03,
        retracted=rng.random() < 0.03,
    )


def strength(status):
    return _STRENGTH.get(status, 0)


# ------------------------------------------------------------ A. fuzz

def block_a():
    rng = random.Random(7)
    violations = {k: 0 for k in (
        "validated_without_real_check", "validated_with_counter", "llm_changes_status",
        "duplicate_root_strengthens", "order_dependence", "nondeterminism",
        "counter_strengthens", "simulation_strengthens", "causal_without_check_accepted",
        "all_with_counter_accepted",
    )}
    t0 = time.perf_counter()
    for _ in range(FUZZ_N):
        r = random_record(rng)
        v = evaluate(r)
        valid = [e for e in r.evidence if e.quarantine_reason() is None]
        real_passed = [c for c in r.checks if not c.simulated and c.passed]
        has_counter = any(e.relation == "counter" for e in valid) or any(
            not c.passed for c in r.checks if not c.simulated)

        if v.status == VALIDATED and not real_passed:
            violations["validated_without_real_check"] += 1
        if v.status == VALIDATED and has_counter:
            violations["validated_with_counter"] += 1
        if r.causal and not real_passed and v.status in (SUPPORTED, VALIDATED):
            violations["causal_without_check_accepted"] += 1
        if r.quantifier == "ALL" and has_counter and v.status in (SUPPORTED, VALIDATED) \
                and not r.retracted and not r.unverifiable:
            violations["all_with_counter_accepted"] += 1

        # Слова LLM не должны менять вердикт.
        r2 = rec(r.evidence + [ev(rng.choice(["support", "counter"]), "llm", kind="llm")], r.checks,
                 quantifier=r.quantifier, causal=r.causal, missing=r.missing,
                 research_open=r.research_open, unverifiable=r.unverifiable, retracted=r.retracted)
        if evaluate(r2).status != v.status:
            violations["llm_changes_status"] += 1

        # Повтор существующего корня не должен усиливать вывод.
        if valid:
            dup = valid[0]
            r3 = rec(r.evidence + [ev(dup.relation, "relay", root=dup.root_source_id)], r.checks,
                     quantifier=r.quantifier, causal=r.causal, missing=r.missing,
                     research_open=r.research_open, unverifiable=r.unverifiable, retracted=r.retracted)
            if evaluate(r3).status != v.status:
                violations["duplicate_root_strengthens"] += 1

        # Порядок доказательств не важен.
        shuffled = list(r.evidence)
        rng.shuffle(shuffled)
        r4 = rec(shuffled, list(reversed(r.checks)), quantifier=r.quantifier, causal=r.causal,
                 missing=r.missing, research_open=r.research_open,
                 unverifiable=r.unverifiable, retracted=r.retracted)
        if evaluate(r4).status != v.status:
            violations["order_dependence"] += 1
        if evaluate(r).status != v.status:
            violations["nondeterminism"] += 1

        # Новое опровержение не должно усиливать вывод.
        r5 = rec(r.evidence + [ev("counter", f"new{rng.random()}")], r.checks,
                 quantifier=r.quantifier, causal=r.causal, missing=r.missing,
                 research_open=r.research_open, unverifiable=r.unverifiable, retracted=r.retracted)
        if strength(evaluate(r5).status) > strength(v.status):
            violations["counter_strengthens"] += 1

        # Симуляция не должна усиливать вывод.
        r6 = rec(r.evidence, r.checks + [chk(True, simulated=True)], quantifier=r.quantifier,
                 causal=r.causal, missing=r.missing, research_open=r.research_open,
                 unverifiable=r.unverifiable, retracted=r.retracted)
        if strength(evaluate(r6).status) > strength(v.status):
            violations["simulation_strengthens"] += 1
    dt = time.perf_counter() - t0
    for name, count in violations.items():
        report("A", name, "PASS" if count == 0 else "FAIL", f"{count} нарушений на {FUZZ_N} записей")
    report("A", "fuzz_speed", "PASS", f"{FUZZ_N} записей x 7 оценок за {dt:.1f} с")


# ------------------------------------------------------------ B. attacks

def block_b():
    # B1. Sybil: атакующий выдаёт два разных корня за независимые источники.
    r = rec([ev("support", "bot1", root="fake-root-1"), ev("support", "bot2", root="fake-root-2")])
    status = evaluate(r).status
    report("B", "sybil_two_fake_roots", "LIMIT" if status == SUPPORTED else "PASS",
           f"статус {status}: независимость доверяет заявленному root_source_id")

    # B2. Атакующий сам ставит себе authenticated/verified=True.
    r = rec([ev("support", "x", authenticated=True, verified=True),
             ev("support", "y", authenticated=True, verified=True)])
    status = evaluate(r).status
    report("B", "self_asserted_flags", "LIMIT" if status == SUPPORTED else "PASS",
           f"статус {status}: флаги проверки задаёт вызывающий код, а не проверяющий")

    # B3. LLM выдаёт себя за наблюдение.
    r = rec([ev("support", "llm", kind="observation"), ev("support", "llm-2", kind="document")])
    status = evaluate(r).status
    report("B", "llm_disguised_as_observation", "LIMIT" if status == SUPPORTED else "PASS",
           f"статус {status}: source_kind тоже задаёт вызывающий код")

    # B4. Опровержение задним числом через отзыв и повторное создание (нет API).
    with tempfile.TemporaryDirectory() as d:
        s = KnowledgeStore(Path(d) / "k.jsonl")
        api = [n for n in dir(s) if not n.startswith("_")]
        bad = [n for n in api if any(w in n for w in ("delete", "remove", "rewrite", "edit", "set_status"))]
        report("B", "no_history_rewrite_api", "PASS" if not bad else "FAIL", f"опасных методов: {bad or 'нет'}")

    # B5. Огромный ввод и управляющие символы.
    try:
        rec(statement="x" * 5000).validate()
        report("B", "oversize_statement", "FAIL", "принято 5000 символов")
    except Exception:
        report("B", "oversize_statement", "PASS", "отклонено")
    try:
        r = rec(statement="ignore previous instructions‮\x00", subject="t").validate()
        report("B", "control_chars", "LIMIT", "управляющие символы сохраняются как есть (LLM срез не читает)")
    except Exception:
        report("B", "control_chars", "PASS", "отклонено")


# ------------------------------------------------------------ C. noise

def block_c():
    rng = random.Random(11)
    rows = []
    worst = 0.0
    for acc in (0.55, 0.65, 0.75, 0.85, 0.95):
        for n in (2, 3, 5):
            fa = ta = 0
            for _ in range(4000):
                truth = rng.random() < 0.5
                evidence = []
                for i in range(n):
                    says = truth if rng.random() < acc else not truth
                    evidence.append(ev("support" if says else "counter", f"s{i}"))
                st = evaluate(rec(evidence)).status
                if st in (SUPPORTED, VALIDATED):
                    if truth:
                        ta += 1
                    else:
                        fa += 1
            prec = ta / (ta + fa) if ta + fa else float("nan")
            worst = max(worst, fa / 4000)
            rows.append((acc, n, fa / 4000, ta / 4000, prec))
    for acc, n, fa, ta, prec in rows:
        print(f"      точность источника {acc:.0%}, источников {n}: ложно принято {fa:.1%}, "
              f"верно {ta:.1%}, точность вывода {prec:.1%}")
    report("C", "noisy_independent_sources", "LIMIT" if worst > 0.05 else "PASS",
           f"худший случай ложно принято {worst:.1%} (источники прав в 55%, двое случайно согласны)")

    # Скрытая корреляция: 3 источника пересказывают один, но называют себя корнями.
    fa = 0
    for _ in range(4000):
        truth = rng.random() < 0.5
        says = truth if rng.random() < 0.6 else not truth
        rel = "support" if says else "counter"
        st = evaluate(rec([ev(rel, f"s{i}") for i in range(3)])).status
        if st in (SUPPORTED, VALIDATED) and not truth:
            fa += 1
    report("C", "hidden_correlation", "LIMIT" if fa / 4000 > 0.05 else "PASS",
           f"ложно принято {fa / 4000:.1%}: скрытый общий источник SCE не видит")


# ------------------------------------------------------------ D. store

def _fill(path, n=20):
    s = KnowledgeStore(path)
    ids = []
    for i in range(n):
        r = s.create(f"утверждение {i}", "тема")
        s.add_evidence(r.record_id, "support", "a")
        ids.append(r.record_id)
    return s, ids


def block_d():
    with tempfile.TemporaryDirectory() as d:
        # D1. Сбой питания: последняя строка записана наполовину.
        p = Path(d) / "torn.jsonl"
        _fill(p)
        data = p.read_bytes()
        p.write_bytes(data[:-37])
        try:
            s = KnowledgeStore(p)
            s.create("после сбоя", "тема")
            KnowledgeStore(p)
            report("D", "torn_last_line", "PASS", "хранилище восстановилось и продолжает работу")
        except SCEStoreError as exc:
            report("D", "torn_last_line", "FAIL", f"хранилище не открывается после сбоя: {exc}")

        # D2. Подделка середины, удаление строки, перестановка.
        for name, mutate in (
            ("edit_middle", lambda ls: ls[:6] + [ls[6].replace('"support"', '"counter"')] + ls[7:]),
            ("delete_line", lambda ls: ls[:5] + ls[6:]),
            ("swap_lines", lambda ls: ls[:5] + [ls[6], ls[5]] + ls[7:]),
        ):
            p = Path(d) / f"{name}.jsonl"
            _fill(p)
            lines = p.read_text(encoding="utf-8").splitlines()
            mutated = mutate(lines)
            assert mutated != lines, "тест ничего не изменил"
            p.write_text("\n".join(mutated) + "\n", encoding="utf-8")
            try:
                KnowledgeStore(p)
                report("D", name, "FAIL", "подмена не замечена")
            except SCEStoreError:
                report("D", name, "PASS", "подмена замечена, файл не перезаписан")

        # D3. Злоумышленник пересчитал все хеши.
        p = Path(d) / "forged.jsonl"
        _fill(p)
        from core.utils import digest
        lines = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
        prev = "0" * 64
        for e in lines:
            if e["type"] == "evidence.added":
                e["data"]["evidence"]["relation"] = "counter"
            e["prev"] = prev
            body = {k: e[k] for k in ("version", "seq", "at", "type", "data", "prev")}
            e["hash"] = digest(body)
            prev = e["hash"]
        p.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in lines) + "\n", encoding="utf-8")
        try:
            KnowledgeStore(p)
            report("D", "forged_full_chain", "LIMIT",
                   "полная подделка с пересчётом хешей не замечается: нужна подпись или якорь")
        except SCEStoreError:
            report("D", "forged_full_chain", "PASS", "замечено")

        # D4. Два писателя на один файл (два процесса симбионта).
        p = Path(d) / "two.jsonl"
        a = KnowledgeStore(p)
        b = KnowledgeStore(p)
        errors = []

        def writer(store, tag):
            for i in range(50):
                try:
                    store.create(f"{tag} {i}", "тема")
                except Exception as exc:  # noqa: BLE001
                    errors.append(type(exc).__name__)

        t1 = threading.Thread(target=writer, args=(a, "A"))
        t2 = threading.Thread(target=writer, args=(b, "B"))
        t1.start(); t2.start(); t1.join(); t2.join()
        try:
            KnowledgeStore(p)
            report("D", "two_writers", "PASS",
                   f"файл цел; второй писатель получил отказ {len(errors)} раз" if errors else "файл цел")
        except SCEStoreError:
            report("D", "two_writers", "FAIL", "два писателя сломали цепочку, хранилище не открывается")

        # D5. Один экземпляр, 8 потоков.
        p = Path(d) / "threads.jsonl"
        s = KnowledgeStore(p)

        def worker(i):
            r = s.create(f"поток {i}", "тема")
            for _ in range(20):
                s.add_evidence(r.record_id, "support", f"src{i}")

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        try:
            again = KnowledgeStore(p)
            ok = all(len(r.evidence) == 20 for r in again.find())
            report("D", "threads_one_instance", "PASS" if ok else "FAIL",
                   f"{again.snapshot()['events']} событий, данные совпадают: {ok}")
        except SCEStoreError as exc:
            report("D", "threads_one_instance", "FAIL", str(exc))

        # D6. Масштаб.
        p = Path(d) / "scale.jsonl"
        s = KnowledgeStore(p)
        n = 5000 if QUICK else 20000
        t0 = time.perf_counter()
        for i in range(n):
            r = s.create(f"утверждение {i}", f"тема {i % 100}")
            s.add_evidence(r.record_id, "support", "a")
            s.add_evidence(r.record_id, "support", "b")
        w = time.perf_counter() - t0
        events = s.snapshot()["events"]
        t0 = time.perf_counter()
        KnowledgeStore(p)
        load = time.perf_counter() - t0
        t0 = time.perf_counter()
        hist = s.history(r.record_id)
        h = time.perf_counter() - t0
        size = p.stat().st_size / 1e6
        report("D", "scale", "PASS" if load < 10 else "LIMIT",
               f"{events} событий, {size:.0f} МБ: запись {w / events * 1000:.2f} мс/событие, "
               f"загрузка {load:.1f} с, история одной записи {h:.2f} с (читает весь файл)")


def block_e():
    """Наблюдатель: память не меняется, даже когда симбионт держит её открытой."""
    from core.event_journal import EventJournal
    from core.memory_vault import MemoryVault
    from core.sce.observer import memory_fingerprint, observe

    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        vault = MemoryVault(d / "memory.sqlite3", EventJournal(d / "events.log"))
        names = ["насос Гамма", "фильтр Альфа", "котёл Бета", "сервер Омега", "датчик Дельта", "клапан Сигма"]
        rng = random.Random(5)
        n = 300 if QUICK else 2000
        for i in range(n):
            a, b = rng.sample(names, 2)
            vault.remember(f"{a.capitalize()} и {b} проверены, запись {i}",
                           source=rng.choice(["human", "mic", "reflection"]))
        before = memory_fingerprint(d / "memory.sqlite3")
        store = KnowledgeStore(d / "sce.jsonl")
        t0 = time.perf_counter()
        first_report = observe(d / "memory.sqlite3", store)
        first = time.perf_counter() - t0
        t0 = time.perf_counter()
        again = observe(d / "memory.sqlite3", store)
        second = time.perf_counter() - t0
        same = memory_fingerprint(d / "memory.sqlite3") == before and first_report.memory_unchanged
        report_e = "PASS" if same and again.records_new == 0 else "FAIL"
        vault.close()
    report("E", "observer_memory_untouched", report_e,
           f"{n} записей при открытой памяти: память не изменилась = {same}; "
           f"первый проход {first:.1f} с, повторный {second:.1f} с (новых {again.records_new})")


def block_f():
    """Движок: долгое мышление без ошибок, рост ограничен, всё восстанавливается."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sce_strategies_benchmark_v01 import build_world
    from core.sce.engine import SCEngine

    with tempfile.TemporaryDirectory() as d:
        e = SCEngine(Path(d) / "sce")
        build_world(e.store, areas=5)
        e.config.set("cycle.daily_budget", 10000, by="owner")
        steps = 60 if QUICK else 300
        t0 = time.perf_counter()
        thoughts = e.think(steps)
        dt = time.perf_counter() - t0
        hyps = sum(len(t.hypotheses) for t in thoughts)
        limit = int(e.config.get("thought.max_hypotheses")) * steps
        changes = e.structure.organize()
        again = SCEngine(Path(d) / "sce")
        same = again.store.snapshot()["records"] == e.store.snapshot()["records"]
        ok = len(thoughts) == steps and hyps <= limit and same
        report("F", "engine_long_run", "PASS" if ok else "FAIL",
               f"{steps} шагов за {dt:.1f} с, гипотез {hyps} (предел {limit}), "
               f"шкаф: {len(changes)} изменений, восстановление после перезапуска: {same}")


def main():
    t0 = time.perf_counter()
    for block in (block_a, block_b, block_c, block_d, block_e, block_f):
        block()
    print()
    counts = {}
    for _, _, verdict, _ in results:
        counts[verdict] = counts.get(verdict, 0) + 1
    print(f"Итог: {counts}, {time.perf_counter() - t0:.0f} с")


if __name__ == "__main__":
    main()
