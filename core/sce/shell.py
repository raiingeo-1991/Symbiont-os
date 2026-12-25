"""Команда «мышление» (sce) для оболочки симбионта.

Вынесена из symbiont_core.py, чтобы ядро менялось минимально.
Одобрение, откат и доверие требуют подтверждения владельца в диалоге.
"""

from __future__ import annotations

import json

from core.sce.links import explain, strength
from core.utils import safe_print as print

USAGE = """мышление                      — состояние SCE
мышление наблюдать            — прочитать память (копию) и обновить понятия и связи
мышление думать [N]           — N шагов мышления сейчас
мышление о <понятие>          — подумать о понятии
мышление фон вкл|выкл         — фоновое мышление (по умолчанию выкл)
мышление связи                — самые сильные связи
мышление объясни <N>          — почему связь N такая
мышление отделения            — отделения и области шкафа
мышление вопросы              — открытые вопросы
мышление сценарий <понятие>   — что будет, если оно изменится
мышление сценарии             — список сценариев
мышление итог <id> <p1>=да|нет|? …  — что из прогноза сбылось
мышление стратегии            — стратегии и их успехи
мышление эксперимент <стратегия>  — проверить стратегию на спрятанных связях
мышление новая <a> <b>        — составить новую стратегию из двух
мышление предложения          — что SCE предлагает изменить
мышление одобрить|отклонить <id>
мышление проверить <id>       — независимая проверка применённого
мышление откат <id>
мышление себя                 — что я умею: подтверждено, предполагается, неизвестно
мышление развивать            — уточнить противоречия, найти закономерности, перестроить шкаф
мышление закономерности       — понятия, выросшие из закономерностей
мышление назвать <N> <имя>    — дать закономерности своё имя (прежнее остаётся в истории)
мышление шкала                — ступени силы связей, в том числе выращенные"""


def _name(engine, link_id):
    from core.sce.store import link_title
    return link_title(engine.store, engine.store.links[link_id])


def _patterns(engine):
    return sorted((c for c in engine.store.concepts.values() if c.get("origin") == "pattern"),
                  key=lambda c: c["concept_id"])


def _ranked_links(engine):
    s = engine.store
    return sorted(s.links, key=lambda lid: (-strength(s, lid).rank, -strength(s, lid).observations, lid))


def handle(shell, arg: str) -> bool:
    sym = shell.sym
    engine = getattr(sym, "sce", None)
    if engine is None:
        print(f"SCE недоступен: {getattr(sym, '_sce_error', 'не инициализирован')}")
        return True
    words = str(arg or "").strip().split()
    sub = words[0].lower() if words else ""
    rest = words[1:]
    say = shell._say_as_sim

    try:
        if sub in ("", "статус", "status"):
            print(json.dumps(engine.status(), ensure_ascii=False, indent=2))
            worker = getattr(sym, "sce_worker", None)
            if worker is not None:
                print(f"Фоновое мышление: {'вкл' if worker.is_running() else 'выкл'}"
                      + (f"; ошибка: {worker.last_error}" if worker.last_error else ""))
        elif sub in ("наблюдать", "observe"):
            report, changes = engine.observe()
            print(f"Записей: {report.records_seen}, новых: {report.records_new}, "
                  f"новых понятий: {report.concepts_new}, новых связей: {len(report.links_new)}")
            print("Память не изменилась." if report.memory_unchanged else
                  "Файл памяти менялся во время чтения (его пишет ядро) — копия снята целостно.")
            for c in changes:
                print(f"  шкаф: {c}")
        elif sub in ("думать", "think", "о", "about"):
            focus = None
            steps = 1
            if sub in ("о", "about"):
                focus = engine.view().find_concept(" ".join(rest))
                if focus is None:
                    say("Такого понятия я пока не знаю.")
                    return True
            elif rest and rest[0].isdigit():
                steps = min(20, int(rest[0]))
            thoughts = engine.think(steps, focus=focus)
            if not thoughts:
                say("Нечего обдумывать или бюджет на сегодня исчерпан.")
            for t in thoughts:
                print(f"\n[{t.strategy}] {t.focus_name} — {t.reason}")
                for line in t.insights[:5]:
                    print(f"  • {line}")
                if t.hypotheses:
                    print(f"  в очередь вопросов: {len(t.hypotheses)}")
        elif sub in ("фон", "background"):
            worker = getattr(sym, "sce_worker", None)
            if not rest or rest[0].lower() not in ("вкл", "on", "выкл", "off"):
                print("мышление фон вкл | мышление фон выкл")
            elif rest[0].lower() in ("вкл", "on"):
                worker.start()
                say("Фоновое мышление включено: шаг раз в "
                    f"{int(engine.config.get('worker.interval_seconds')) // 60} мин, в пределах дневного бюджета.")
            else:
                worker.stop()
                say("Фоновое мышление выключено.")
        elif sub in ("связи", "links"):
            for i, lid in enumerate(_ranked_links(engine)[:15], 1):
                print(f"{i:2}. {_name(engine, lid)} — {strength(engine.store, lid).level}")
        elif sub in ("объясни", "explain"):
            ranked = _ranked_links(engine)
            if not rest or not rest[0].isdigit() or not 1 <= int(rest[0]) <= len(ranked):
                print("мышление объясни <номер из «мышление связи»>")
            else:
                print("\n".join(explain(engine.store, ranked[int(rest[0]) - 1])))
        elif sub in ("отделения", "sections"):
            levels = engine.structure.levels()
            view = engine.view()
            sections = engine.structure.sections()
            if not sections:
                say("Отделений пока нет: сначала «мышление наблюдать».")
            for level in (2, 1):
                for s in sorted(levels.get(level, []), key=lambda x: x.name):
                    if level == 1:
                        members = sorted(view.name(m) for m in s.members)
                    else:
                        members = sorted(sections[m].name for m in s.members if m in sections)
                    print(f"{s.name} — {', '.join(members)}")
            cross = engine.structure.cross_links(view)
            if cross:
                print(f"Перекрёстных связей: {len(cross)}")
        elif sub in ("вопросы", "questions"):
            for r in engine.cycle.queue.items()[:15]:
                print(f"[{r.research_priority}] {r.statement} — {r.status}")
        elif sub in ("сценарий", "scenario"):
            ids = engine.scenario(" ".join(rest))
            _print_scenarios(engine, ids)
            say("Это прогноз, не факт. Сам по себе он ничего не разрешает делать.")
        elif sub in ("сценарии", "scenarios"):
            _print_scenarios(engine, list(engine.scenarios.all())[-10:])
            acc = engine.scenarios.accuracy()
            if acc:
                print("Точность прогнозов:", json.dumps(acc, ensure_ascii=False))
        elif sub in ("итог", "outcome"):
            if len(rest) < 2:
                print("мышление итог <id сценария> p1=да p2=нет p3=?")
            else:
                mapping = {"да": "happened", "нет": "not_happened", "?": "unknown"}
                outcomes = {}
                for item in rest[1:]:
                    pid, _, val = item.partition("=")
                    if val not in mapping:
                        print(f"Не понял «{item}»: нужно p1=да|нет|?")
                        return True
                    outcomes[pid] = mapping[val]
                stats = engine.resolve_scenario(rest[0], outcomes, by="owner")
                say(f"Записал. Сбылось: {stats['happened']}, не сбылось: {stats['not_happened']}. "
                    f"Проверок связей добавлено: {stats['checks_added']}.")
        elif sub in ("стратегии", "strategies"):
            perf = engine.strategies.performance()
            for name, s in sorted(engine.strategies.all().items()):
                rows = [v for (n, _), v in perf.items() if n == name]
                c = sum(v["confirmed"] for v in rows)
                r = sum(v["refuted"] for v in rows)
                p = sum(v["produced"] for v in rows)
                state = "активна" if engine.strategies.is_active(name) else "экспериментальная"
                print(f"{s.title:28} {state:17} гипотез {p}, подтвердилось {c}, нет {r}")
        elif sub in ("эксперимент", "experiment"):
            if not rest:
                print("мышление эксперимент <стратегия>")
            else:
                exp = engine.lab.run(rest[0], llm=engine._llm_for(False))
                print(json.dumps({k: exp[k] for k in ("experiment_id", "strategy", "result", "limits", "errors")},
                                 ensure_ascii=False, indent=2))
        elif sub in ("новая", "compose"):
            if len(rest) != 2:
                print("мышление новая <стратегия1> <стратегия2>")
            else:
                s = engine.strategies.compose(rest[0], rest[1], reason="по просьбе владельца")
                created = engine.lab.suggest()
                say(f"Новая стратегия «{s.title}» создана как экспериментальная. "
                    + (f"По эксперименту она лучше частей — есть предложение: {', '.join(created)}."
                       if created else "Пока она не лучше своих частей; предложения нет."))
        elif sub in ("предложения", "proposals"):
            props = engine.lab.proposals()
            if not props:
                say("Предложений нет.")
            for p in props.values():
                print(f"\n{p['proposal_id']} [{p['state']}] {p['what']}")
                print(f"  почему: {p['why']}")
                if p["risks"]:
                    print(f"  риски: {'; '.join(p['risks'])}")
                if p["may_break"]:
                    print(f"  может перестать работать: {'; '.join(p['may_break'])}")
                print(f"  как проверить: {p['how_to_verify']}")
                print(f"  откат: {p['rollback']}")
        elif sub in ("одобрить", "approve", "отклонить", "reject"):
            if not rest:
                print(f"мышление {sub} <id предложения>")
                return True
            pid = rest[0]
            p = engine.lab.proposals().get(pid)
            if p is None:
                say("Такого предложения нет.")
                return True
            approve = sub in ("одобрить", "approve")
            answer = shell._ask_owner(f"{'Одобряешь' if approve else 'Отклоняешь'} «{p['what']}»? (да / нет)")
            if str(answer).strip().lower() not in ("да", "д", "yes"):
                say("Хорошо, ничего не меняю.")
                return True
            engine.lab.decide(pid, approve, by="owner")
            if approve:
                engine.lab.apply(pid, by="owner")
                result = engine.lab.verify(pid)
                say(f"Применено. Независимая проверка: {'пройдена' if result['ok'] else 'НЕ пройдена'} "
                    f"(F1 было {result['before_f1']}, стало {result['after_f1']})."
                    + ("" if result["ok"] else f" Можно откатить: мышление откат {pid}"))
            else:
                say("Отклонено и записано.")
        elif sub in ("проверить", "verify"):
            result = engine.lab.verify(rest[0])
            print(json.dumps(result, ensure_ascii=False))
        elif sub in ("откат", "rollback"):
            if not rest:
                print("мышление откат <id предложения>")
                return True
            answer = shell._ask_owner(f"Откатить изменение {rest[0]}? (да / нет)")
            if str(answer).strip().lower() in ("да", "д", "yes"):
                engine.lab.rollback(rest[0], by="owner")
                say("Откатил. История изменения сохранена.")
        elif sub in ("развивать", "develop"):
            changes = engine.develop()
            if not changes:
                say("Пока нечего развивать: нет новых противоречий и закономерностей.")
            for c in changes:
                print(f"  • {c}")
        elif sub in ("закономерности", "patterns"):
            pats = _patterns(engine)
            if not pats:
                say("Закономерностей пока нет: нужно, чтобы группа понятий встретилась вместе хотя бы 3 раза.")
            for i, c in enumerate(pats, 1):
                members = ", ".join(engine.store.concepts[m]["name"] for m in c.get("members", [])
                                    if m in engine.store.concepts)
                former = [n for n in c.get("names", []) if n != c["name"]]
                print(f"{i}. {c['name']} — из: {members}" + (f" (раньше: {', '.join(former)})" if former else ""))
        elif sub in ("назвать", "name"):
            pats = _patterns(engine)
            if len(rest) < 2 or not rest[0].isdigit() or not 1 <= int(rest[0]) <= len(pats):
                print("мышление назвать <номер из «мышление закономерности»> <имя>")
            else:
                engine.store.rename_concept(pats[int(rest[0]) - 1]["concept_id"], " ".join(rest[1:]))
                say("Назвал. Прежнее имя сохранено в истории.")
        elif sub in ("шкала", "scale"):
            from core.sce.links import LEVELS, extra_levels
            print("Ступени: " + " → ".join(LEVELS))
            for x in extra_levels(engine.store):
                cond = []
                if x.get("min_observations"):
                    cond.append(f"наблюдений ≥ {x['min_observations']}")
                if x.get("min_sources"):
                    cond.append(f"источников ≥ {x['min_sources']}")
                print(f"  выращена: «{x['name']}» внутри «{x['base']}», если {', '.join(cond)}")
        elif sub in ("себя", "self"):
            rows = engine.self_model.describe()
            if not rows:
                say("Пока нечего сказать о себе: попыток не было.")
            for row in rows:
                print(f"{row['capability']}: {row['label']} (попыток {row['real_attempts']}, "
                      f"неудач {row['real_failures']}, симуляций {row['simulations']})")
        else:
            print(USAGE)
    except (KeyError, ValueError, PermissionError) as exc:
        say(f"Не получилось: {exc}")
    return True


def _print_scenarios(engine, ids):
    all_sc = engine.scenarios.all()
    for sid in ids:
        sc = all_sc.get(sid)
        if not sc:
            continue
        print(f"\n{sid}: {sc['question']} — {sc['variant']}")
        if not sc["predictions"]:
            print("  прогнозов нет: известных следствий нет")
        for p in sc["predictions"]:
            done = sc["outcomes"].get(p["pid"])
            mark = {"happened": " ✓ сбылось", "not_happened": " ✗ не сбылось", "unknown": " ?"}.get(done, "")
            print(f"  {p['pid']}: {p['text']} — {p['horizon']}, неопределённость {p['uncertainty']}{mark}")
        for r in sc["risks"]:
            print(f"  риск: {r}")
