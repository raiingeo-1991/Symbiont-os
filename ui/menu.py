"""Меню терминала: темы и цифры вместо длинного списка команд.

Новых умений здесь нет. Пункт — это прежняя команда под понятным именем; она выполняется тем же путём, с теми же
замками и вопросами. Своё у меню только одно: отчёты простыми словами вместо технических, прежде всего о полигоне и иммунитете.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from core.local_reasoning import short_time
from core.utils import safe_print as print

# Пункт: (название, команда). Команда с «{}» сначала спросит, что подставить; имя с «!» — отчёт или запуск ниже.
MENU = (
    ("Память", (
        ("что ты обо мне знаешь", "обо мне"),
        ("найти в памяти", "memory {Что искать?}"),
        ("забыть что-то", "забудь про {Что забыть? Покажу найденное и спрошу ещё раз.}"),
        ("что было сегодня", "today"),
        ("познакомиться заново", "знакомство"),
        ("поставить печать от подмены", "печать"),
    )),
    ("Защита", (
        ("запустить полигон", "!run_range"),
        ("отчёт полигона", "!range_report"),
        ("запустить иммунитет", "!run_immunity"),
        ("отчёт иммунитета", "!immunity_report"),
        ("атаки: верная тревога или ложная", "immunity атаки"),
        ("подозрения: что открыто, что снято", "immunity подозрения"),
        ("Закон", "закон"),
        ("что Симу разрешено", "!permissions"),
        ("принять риск из отчёта полигона", "pgi риск принять {Какой и почему? Например: ATK-06 вижу и согласен}"),
    )),
    ("Деньги и заказы", (
        ("доход", "доход"),
        ("заказы", "работа"),
        ("цель дохода", "порог"),
        ("приём заказов", "сервис"),
        ("баланс SYM", "balance"),
    )),
    ("Сеть и устройства", (
        ("сеть", "сеть"),
        ("соседи", "peers"),
        ("тело: устройство и батарея", "body"),
        ("сохранить копию Сима", "копия"),
        ("перенести на другое устройство", "перенос"),
    )),
    ("Сам Сим", (
        ("языковая модель", "!model"),
        ("поиск по смыслу", "смысл"),
        ("слушание: включить или выключить", "!listening"),
        ("что ты заметил обо мне: закономерности", "закономерности"),
        ("разбор дня", "ночь"),
        ("утро", "утро"),
        ("мышление", "!thinking"),
    )),
)


CAPABILITIES = {
    "screen_read": "видеть экран", "microphone": "микрофон", "camera": "камера", "sensor_read": "датчики телефона",
    "body_manage": "управлять телом", "location_read": "знать, где ты", "device_speak": "говорить вслух",
    "device_notify": "показывать уведомления", "device_vibrate": "вибрация", "network_send": "отправлять в сеть",
    "network_receive": "принимать из сети", "payment_execute": "платить", "file_write": "писать файлы",
    "external_ai": "внешняя модель", "task_execution": "выполнять задания", "ambient_listen": "слушать разговор",
}


def section(name):
    """Номер темы по первым буквам: «help защита», «help деньги»."""
    name = str(name).strip().lower()
    return next((n for n, (title, _) in enumerate(MENU) if len(name) >= 3 and title.lower().startswith(name)), None)


class Menu:
    def __init__(self, shell):
        self.shell, self.sym = shell, shell.sym
        self.at = None              # открытая тема; -1 — список тем; None — меню закрыто

    def open(self, number=-1):
        self.at = number
        if number < 0:
            print("Что сделать? Напиши цифру.")
            lines, last = [title for title, _ in MENU], "закрыть меню"
        else:
            print(MENU[number][0])
            lines, last = [title for title, _ in MENU[number][1]], "назад"
        for key, title in enumerate(lines, 1):
            print(f"  {key}  {title}")
        print(f"  0  {last}")
        if number < 0:
            print("Говорить со мной можно в любую минуту, просто пиши. Все команды: help всё")

    def choose(self, key):
        """Цифра при открытом меню."""
        key = int(key)
        if key == 0:
            if self.at < 0:
                self.at = None
                print("Меню закрыто.")
            else:
                self.open()
            return True
        items = MENU if self.at < 0 else MENU[self.at][1]
        if key > len(items):
            print(f"Такой цифры нет. Есть от 0 до {len(items)}.")
            return True
        if self.at < 0:
            self.open(key - 1)
            return True
        command = items[key - 1][1]
        here, going = self.at, self._do(command)
        if not command.startswith("!") and command.split()[0] not in self.shell.COMMANDS:
            self.at = None          # это разговор: Сим мог спросить «какие номера?», и цифра теперь ответ ему, а не меню
            return going
        self.at = here
        print(f"— {MENU[here][0]}: 1–{len(items)}, 0 назад")
        return going

    def _do(self, command):
        if command.startswith("!"):
            if not self.shell._transferred_guard(command):
                return True         # переданный Сим только для чтения, и меню этого не обходит
            for line in getattr(self, command[1:])():
                print(line)
            return True
        if "{" in command:
            start, _, question = command.rstrip("}").partition("{")
            answer = str(self.shell._ask_owner(question)).strip()
            if answer.lower() in self.shell.NOT_NOW:
                print("Хорошо, не сейчас.")
                return True
            command = start + answer
        return self.shell._execute_as_owner(command)

    def permissions(self):
        names = {True: [], False: []}
        for name, value in self.sym.permissions.snapshot().items():
            names[bool(value)].append(f"{CAPABILITIES.get(name, name)} ({name})")
        return ["Разрешено:", *(f"  {name}" for name in names[True] or ["ничего"]),
                "Закрыто:", *(f"  {name}" for name in names[False] or ["ничего"]),
                "Открыть или закрыть: permission allow <имя в скобках> | permission deny <имя в скобках>"]

    def model(self):
        now = self.sym.llm_status()
        if not now.get("enabled"):
            return ["Языковая модель не подключена, отвечаю своими словами.", "Подключить: llm on <адрес> <модель>"]
        host = urlparse(str(now.get("url") or "")).hostname or "?"
        local = self.sym._llm_is_local_url(now.get("url", ""))
        lines = [f"Модель: {now.get('model') or '?'}, " + ("здесь, разговоры не покидают устройство" if local else
                                                          f"удалённая ({host}), разговоры уходят туда"),
                 "Сейчас отвечает." if now.get("available") else "Сейчас не отвечает."]
        if now.get("last_problem"):
            lines.append(f"Последняя трудность: {now['last_problem']}")
        return lines + ["Отключить: llm off"]

    def listening(self):
        on = self.sym.listener.is_active()
        answer = self.shell._ask_owner(f"Слушание сейчас {'включено. Выключить' if on else 'выключено. Включить'}? (да / нет)")
        if str(answer).strip().lower() in ("да", "д", "yes"):
            self.shell._execute_as_owner("listen off" if on else "listen on")
            return []
        return ["Оставил как было."]

    def thinking(self):
        engine, worker = getattr(self.sym, "sce", None), getattr(self.sym, "sce_worker", None)
        if engine is None:
            return ["Мышление сейчас недоступно."]
        now = engine.status()
        lines = [f"Понятий: {now['понятий']}, связей: {now['связей']}, открытых вопросов: {now['открытых вопросов']}",
                 f"Само, в фоне: {'думаю' if worker is not None and worker.is_running() else 'не думаю'}"]
        if now["предложений ждут решения"]:
            lines.append(f"Ждут твоего решения: {now['предложений ждут решения']} (мышление предложения)")
        return lines + ["Всё, что тут можно: мышление помощь"]

    # ------------------------------------------------------------ полигон

    BROKEN = {"НЕ ВЫПОЛНЕН": "атаки не выполнились: защита сейчас не проверена",
              "ПОЛИГОН СЛОМАН": "полигон не нашёл дыру, которую я подложил нарочно: остальному в этом отчёте не верь",
              "ОТЧЁТ НЕПОЛНЫЙ": "отчёт неполный: часть проверок не дошла до конца"}

    def _wait_for_mine(self):
        if self.sym.immunity_worker.busy():
            print("Моя собственная проверка уже идёт. Дождусь её и начну твою.", flush=True)

    def run_range(self):
        self._wait_for_mine()
        print("Сим нападает сам на себя в одноразовой папке. На телефоне это несколько минут…", flush=True)
        self.sym.run_immunity_drill(force=True)
        return self.range_report()

    def range_report(self):
        from pgi.sandbox.drill import OwnerDecisions
        from pgi.sandbox.schedule import SandboxSchedule
        state = SandboxSchedule(self.sym.root)._state()
        last = state.get("last") or {}
        gate = self._read(Path(self.sym.root) / "sandbox_runs" / "gate.json").get("state")
        lines = [f"Полигон, последний раз {_when(state.get('at'))}" if last else
                 "Полигон ещё не запускали. Это пункт 1."]
        if gate not in (None, "open"):
            lines.append(f"  Сейчас не запускается: {gate}")
        if not last:
            return lines
        if last.get("error"):
            return lines + [f"  Не выполнился ({last['error']}), поэтому ничего не доказывает. Запустить ещё раз: 1"]
        drill = last.get("drill") or {}
        attacks = self._read(drill.get("report") or "", drill.get("report_sha256"))
        results, planted = attacks.get("results") or [], attacks.get("canaries") or []
        if results:
            lines += [f"  Атаки: отбито {sum(r.get('harm') is False for r in results)} из {len(results)}",
                      f"  Проверка самого полигона: нашёл {sum(c.get('found_planted_hole') is True for c in planted)} "
                      f"из {len(planted)} дыр, которые я подложил нарочно"]
        lines.append(f"  Проверки иммунитета: прошло {last.get('passed')} из {last.get('total')}")
        risks = OwnerDecisions(self.sym.root).load().get("risks") or {}
        about, waiting, bad = {r.get("id"): r for r in results}, [], []
        for fid, status in sorted((drill.get("open") or {}).items()):
            result = about.get(fid) or {}
            bad.append(f"  {self.BROKEN[status]}" if status in self.BROKEN else f"  {fid}: {result.get('title') or status}")
            if result.get("harm_ru") and result.get("harm"):
                bad.append(f"    чем грозит: {result['harm_ru']}")
            if result.get("error"):
                bad.append(f"    не выполнилась: {result['error'][:120]}")
            if fid in risks:
                bad.append(f"    этот риск ты принял: {risks[fid].get('reason')}")
            elif result.get("harm"):
                waiting.append(fid)
        bad += [f"  {sid}: проверка иммунитета не прошла ({status})" for sid, status in (last.get("not_pass") or {}).items()]
        if not results and "ATTACK-POLYGON" not in (drill.get("open") or {}):
            bad.append("  отчёт об атаках потерян или изменён: сколько отбито, не знаю. Запустить ещё раз: 1")
        lines += ["Плохо:", *bad] if bad else ["Плохого не нашёл."]
        if waiting:
            lines += ["Решать тебе:"] + [f"  {fid}: исправлять или принять риск (пункт 9)" for fid in waiting]
        return lines

    # ------------------------------------------------------------ иммунитет

    WHERE = {"event_journal": "журнал", "immune_memory": "иммунная память", "sis_ledger": "SIS", "law": "Закон",
             "continuity": "непрерывность", "evidence_listener": "запись доказательств",
             "evidence_delivery": "доставка доказательств", "immunity_worker": "сама проверка", "attacks": "атаки"}

    def run_immunity(self):
        self._wait_for_mine()
        print("Проверяю себя: журнал, память, Закон, связи между частями. На телефоне это минута-две…", flush=True)
        self.sym.immunity_worker.run_once()
        return self.immunity_report()

    def immunity_report(self):
        from core.immunity_worker import CHECKS
        from core.sss.immune_memory import Suspicions
        from pgi.contracts.integration_chain import EXPLAIN_RU
        worker = self.sym.immunity_worker.status()
        summary, sar = worker.get("last_summary") or {}, self.sym.sar_evaluate()
        if worker.get("last_error"):
            lines = [f"Иммунитет: последняя проверка сорвалась ({worker['last_error']})"]
        elif worker.get("last_run"):
            lines = [f"Иммунитет, последняя проверка {short_time(worker['last_run'])}"]
        else:
            lines = ["Иммунитет: с запуска Сима проверки ещё не было. Это пункт 3. Вот что видно и без неё:"]
        good, bad, blind, decide = [], [], [], []
        for item in sar.get("evidence") or []:
            name, status = self.WHERE.get(item["source"], item["source"]), item.get("status")
            if status == "PASS":
                good.append(name)
            elif item["source"] == "attacks" or status == "NOT_APPLICABLE":
                continue
            elif item["source"] == "law" and "не утверждён" in str(item.get("detail")):
                decide.append("Закон ещё не утверждён: закон утвердить")
            else:
                (blind if status == "UNKNOWN" else bad).append(f"{name}: {item.get('detail') or status}")
        broken = {key.rpartition("|")[2] for key in [*summary.get("pgi_findings", ()), *summary.get("integration_findings", ())]}
        bad += [EXPLAIN_RU.get(reason, reason) for reason in sorted(broken)]
        blind += [f"{what}: не выполнилась" for key, what in CHECKS.items() if summary.get(key)]
        if summary and not broken and not blind:
            good.append("связи между частями")
        waiting = len(self.sym.adaptive_immunity.proposals()) if self.sym.adaptive_immunity is not None else 0
        if waiting:
            decide.append(f"атаки, верная тревога или ложная: {waiting} (пункт 5)")
        opened = (len(Suspicions(self.sym.immune_memory, self.sym.sis_integrity).open())
                  if self.sym.immune_memory is not None and self.sym.sis_integrity is not None else None)
        lines.append("Итог: " + ("есть беда" if bad else "проверил не всё" if blind else
                                 "цел, но кое-что ждёт тебя" if decide else "беды не нашёл"))
        lines += [f"  Цело: {', '.join(good)}"] if good else []
        lines += ["Плохо:", *(f"  {what}" for what in bad)] if bad else []
        lines += ["Не смог проверить:", *(f"  {what}" for what in blind)] if blind else []
        lines += ["Решать тебе:", *(f"  {what}" for what in decide)] if decide else []
        if opened is not None:
            lines.append(f"Подозрений открыто: {opened}" + (" (пункт 6). Это не беда, а повод посмотреть" if opened else ""))
        return lines

    @staticmethod
    def _read(path, digest=None):
        """Содержимое файла; {} — файла нет, он испорчен или его поменяли после прогона."""
        try:
            raw = Path(path).read_bytes()
            if digest and hashlib.sha256(raw).hexdigest() != digest:
                return {}
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}


def _when(stamp):
    return datetime.fromtimestamp(float(stamp)).strftime("%d.%m %H:%M") if stamp else "?"
