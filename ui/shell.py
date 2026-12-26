"""Shell — команды владельца (extracted from symbiont_core.py without behaviour changes).

Shell — это интерфейс владельца, а не Core: он только читает и вызывает Симбионта.
Поэтому он живёт в ui/, рядом с tui.py.

Поздняя привязка к ядру. Часть имён Shell берёт из модуля symbiont_core в момент
вызова, а не при импорте: тело устройства (BODY), необязательные модули PGI и
__file__ (корень проекта). Так тесты и запуск без PGI ведут себя как раньше:
monkeypatch.setattr(symbiont_core, "BODY", ...) по-прежнему виден Shell.
symbiont_core.py сам вызывает bind_core(...) при импорте — тот же приём, что
set_hardware_body_getter в core/body_registry.py.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from core import law as law_module
from core.provenance import OWNER as _OWNER, acting_as as _acting_as
from core import transfer as transfer_module
from core.agent_profile import AgentProfile
from core.constants import (
    CORE_VERSION, CURRENCY, DEFAULT_FOOD_BUDGET, DEFAULT_LLM_MODEL, DEFAULT_LLM_URL,
    RECALL_BOOST, SMSA_PERMISSION_MAP,
)
from core.draft_tool import DraftError, translate_draft
from core.income_ledger import IncomeLedgerError, format_amount, parse_amount
from core.local_reasoning import short_time
from core.mandates import MandateError
from core.onboarding import Onboarding, extract_name, style_for
from core.service_rules import ServiceRulesError
from core.utils import (
    atomic_write, clean_input, erase_whole_letters, human_ago, safe_print as print, seconds_ago, terminal_safe, unix_time,
    whole_text,
)
from core.work import STATUS_RU as WORK_STATUS_RU, WorkError
from ui import paste


class _CoreModule:
    """Имена модуля symbiont_core, читаемые в момент вызова: _core.BODY и т.п."""

    _module = None

    def __getattr__(self, name):
        module = type(self)._module
        if module is None:
            raise RuntimeError("ui.shell не привязан к ядру: импортируй symbiont_core")
        return getattr(module, name)


_core = _CoreModule()


def bind_core(module):
    """Вызывается из symbiont_core.py: на этот модуль смотрят _core.<имя>."""
    _CoreModule._module = module


def _integration_probe(sym):
    try:
        from pgi.contracts import IntegrationChainProbe
    except Exception:
        return None
    return IntegrationChainProbe.from_symbiont(sym)


class Shell:
    COMMANDS = {
        'exit': "_cmd_exit",
        'quit': "_cmd_exit",
        'help': "_cmd_help",
        'меню': "_cmd_menu",
        'помощь': "_cmd_menu",
        'status': "_cmd_status",
        'pgi': "_cmd_pgi",
        'permission': "_cmd_permission",
        'memory-integrity': "_cmd_memory_integrity",
        'immunity': "_cmd_immunity",
        'say': "_cmd_say",
        'remember': "_cmd_remember",
        'memory': "_cmd_memory",
        'recall': "_cmd_recall",
        'pattern': "_cmd_pattern",
        'emotions': "_cmd_emotions",
        'today': "_cmd_today",
        'links': "_cmd_links",
        'night': "_cmd_night",
        'ночь': "_cmd_night",
        'morning': "_cmd_morning",
        'утро': "_cmd_morning",
        'proactive': "_cmd_proactive",
        'проактивно': "_cmd_proactive",
        'listen': "_cmd_listen_ambient",
        'слушать': "_cmd_listen_ambient",
        'llm': "_cmd_llm",
        'name': "_cmd_name",
        'имя': "_cmd_name",
        'alias': "_cmd_alias",
        'алиас': "_cmd_alias",
        'style': "_cmd_style",
        'стиль': "_cmd_style",
        'role': "_cmd_role",
        'роль': "_cmd_role",
        'trait': "_cmd_trait",
        'черта': "_cmd_trait",
        'restore': "_cmd_restore",
        'восстановить': "_cmd_restore",
        'body': "_cmd_body",
        'тело': "_cmd_body",
        'сеть': "_cmd_network",
        'network': "_cmd_network",
        'peers': "_cmd_peers",
        'пиры': "_cmd_peers",
        'quest': "_cmd_quest",
        'квест': "_cmd_quest",
        'tools': "_cmd_tools",
        'decide': "_cmd_decide",
        'sync': "_cmd_sync",
        'food': "_cmd_food",
        'balance': "_cmd_balance",
        'доход': "_cmd_income",
        'income': "_cmd_income",
        'порог': "_cmd_threshold",
        'работа': "_cmd_work",
        'сервис': "_cmd_service",
        'мандат': "_cmd_mandate",
        'память2': "_cmd_memory_v2",
        'свидетель': "_cmd_witness",
        'witness': "_cmd_witness",
        'memory2': "_cmd_memory_v2",
        'смысл': "_cmd_meaning",
        'слова': "_cmd_own_words",
        'закономерности': "_cmd_habits",
        'полки': "_cmd_shelves",
        'печать': "_cmd_seal",
        'meaning': "_cmd_meaning",
        'mandate': "_cmd_mandate",
        'service': "_cmd_service",
        'перенос': "_cmd_transfer",
        'копия': "_cmd_backup",
        'backup': "_cmd_backup",
        'transfer': "_cmd_transfer",
        'work': "_cmd_work",
        'threshold': "_cmd_threshold",
        'verify': "_cmd_verify",
        'speak': "_cmd_speak",
        'голос': "_cmd_speak",
        'услышь': "_cmd_listen_mic",
        'notify': "_cmd_notify",
        'sensor': "_cmd_sensor",
        'location': "_cmd_location",
        'vibrate': "_cmd_vibrate",
        'body_info': "_cmd_body_info",
        'tsk': "_cmd_tsk",
        'знакомство': "_cmd_onboarding",
        'onboarding': "_cmd_onboarding",
        'обо': "_cmd_owner",
        'чувства': "_cmd_feelings",
        'feelings': "_cmd_feelings",
        'owner': "_cmd_owner",
        'закон': "_cmd_law",
        'law': "_cmd_law",
        'мышление': "_cmd_sce",
        'sce': "_cmd_sce",
    }

    def __init__(self, sym): self.sym = sym

    def require_permission(self, capability):
        if not self.sym.permissions.check(capability):
            print(f"[DENIED] Нет разрешения: {capability}")
            return False
        return True

    def banner(self):
        n = self.sym.profile.name()
        print(); print("=" * 62)
        print(f" {n.upper()}")
        print(f" Symbiont Core {CORE_VERSION}")
        print("=" * 62)
        print(f" ID: {self.sym.identity.id()}")
        print(f" Имя: {n} | Роль: {self.sym.profile.role()} | Стиль: {self.sym.profile.style()}")
        owner = getattr(self.sym, "owner", None)
        owner_name = owner.name() if owner is not None else None
        if owner_name:
            print(f" Владелец: {owner_name}")
        law = getattr(self.sym, "law", None)
        if law is not None:
            law_state, _ = law.state()
            label = {law_module.MATCH: "утверждён ✓", law_module.NOT_APPROVED: "не утверждён (закон утвердить)",
                     law_module.CHANGED: "ИЗМЕНЁН без утверждения!", law_module.BROKEN: "файлы повреждены!"}
            print(f" Закон: {label.get(law_state, law_state)}")
        d = self.sym.devices.status()
        print(f" Устройство: {d['this_device']} | {'PRIMARY' if d['is_primary'] else 'SECONDARY'}")
        moved = getattr(self.sym, "transferred_out", None)
        if moved:
            print(f" ПЕРЕДАН на другое устройство {str(moved.get('at', '?'))[:16]} — здесь только чтение")
        if self.sym.permissions.check("sensor_read"):
            battery_text = f"{self.sym.bodies.battery():.0f}%"
        else:
            battery_text = "доступ закрыт"
        print(f" Тело: {self.sym.bodies.active()} | Батарея: {battery_text}")
        llm = self.sym.llm_status()
        if llm.get("enabled") and llm.get("available"):
            from urllib.parse import urlparse
            local = self.sym._llm_is_local_url(llm.get("url", ""))
            print(f" LLM: {llm.get('model', '?')}, " + ("местная: разговоры не покидают устройство" if local
                                                         else f"удалённая ({urlparse(llm.get('url', '')).hostname})"))
        else:
            print(" LLM: не подключён (llm on)")
        meaning = self.sym.meaning_status()
        print(" Поиск по смыслу: " + ("включён" if meaning["enabled"] else meaning["error"] or "выключен (смысл)"))
        print(f" P2P: {len(self.sym.peers.alive())} пиров")
        print(f" Слушание: {'вкл' if self.sym.listener.is_active() else 'выкл'}"
              f" | Проактивность: {'вкл' if self.sym.mind.proactive else 'выкл'}")
        print(" Просто пиши мне. Что я умею: меню"); print()

    def require_primary(self):
        if self.sym.devices.is_primary(): return True
        print(f"[!] SECONDARY ({self.sym.devices.this_device()}). "
              f"Primary: {self.sym.devices.primary_device()}. "
              "Команды только на primary.")
        return False

    def run(self):
        erase_whole_letters()
        paste.prepare()
        try:
            self.banner()
            for fault in self.sym.startup_faults():
                print(f"[сбой] {fault}")
            if getattr(self.sym, "transferred_out", None):
                # Передан: не выходить в сеть с той же личностью, что и новое устройство.
                print("[перенос] Сим передан — сеть и фоновые проверки здесь не запускаются.")
            else:
                self._start_services()
            self._input_loop()
            self.sym.close()
        finally:
            self.sym.close()

    def _start_services(self):
        self._offer_onboarding()
        self._offer_name_fix()
        if not self.sym.p2p.start():
            print(self.p2p_denial_text(getattr(self.sym.p2p, "last_start_denial", None)))
        try:
            if self.sym.service_rules.accepting():
                self.sym.start_service_desk()
                print("[сервис] принимает заказы из шлюза (сервис — подробности)")
        except AttributeError:
            pass
        try:
            mandates = getattr(self.sym, "mandates", None)
            if mandates is not None and self.sym.start_night_review():
                active = [m["kind"] for m in mandates.status()["mandates"] if m["active"]]
                if active:
                    print("[автономия] действуют мандаты: " + ", ".join(active) + " (мандат — подробности)")
        except AttributeError:
            pass
        if self.sym.start_autonomous_immunity():
            hours = self.sym.immunity_worker.interval_seconds / 3600
            print(f"[иммунитет] автономная проверка включена: каждые {hours:g} ч "
                  "(только чтение; immunity auto — статус)")
        learner = getattr(self.sym, "adaptive_immunity", None)
        waiting = len(learner.proposals()) if learner is not None else 0
        if waiting:
            print(f"[иммунитет] Узнанных атак, о которых ты ещё не решил: {waiting}. Посмотреть: immunity атаки")
        try:
            last = self.sym.memory.last_night_report()
            if not last and self.sym.memory.count() > 3:
                print("  [Напиши 'night' — разберу накопленное.]\n")
        except Exception: pass
        if self.sym.memory_integrity_status.get("status") == "BASELINE_MISSING" and self.sym.memory.count() > 3:
            print("[память] без печати: подмену записей я не замечу. Поставить: печать")

    _carried = ""       # сказано вместо ответа «да / позже»: разобрать как обычную реплику

    def _input_loop(self):
        while True:
            try: raw = self._carried or paste.read("> ").strip()
            except (EOFError, KeyboardInterrupt): print(); break
            self._carried = ""
            cleaned = clean_input(raw)
            if not cleaned: continue
            self._show_immunity_alerts()
            try:
                if len(cleaned.splitlines()) > 1:
                    self._take_text(cleaned)
                elif not self.execute(cleaned): break
                self._show_rule_alerts()
                self._show_heard()
            except Exception as exc:
                print(f"[error] {exc}")

    def _take_text(self, text):
        """Вставлено несколько строк. Это один текст для памяти: команду набирают отдельно, одной строкой."""
        words = {line.split()[0].lower() for line in text.splitlines() if line.split()}
        commands = sorted(word for word in words if word.isascii() and word in self.COMMANDS)
        if commands:
            print(f"[вставка] В тексте есть строки, похожие на команды ({', '.join(commands[:5])}). Не выполняю: "
                  "команду набирают отдельно, одной строкой.")
        with _acting_as(_OWNER):
            self._touch_owner()
            if self._transferred_guard(""):
                self._converse(text)

    # Деньги, Закон, права, личность и устройство меняются только на главном
    # устройстве. На второстепенном они блокируются (раньше require_primary
    # существовал, но нигде не вызывался).
    PRIMARY_ONLY = frozenset({
        "доход", "income", "порог", "threshold", "работа", "work",
        "quest", "квест", "food", "закон", "law", "permission", "tsk",
        "restore", "восстановить", "body", "тело", "llm", "sync",
        "сервис", "service",
    })

    # Что можно на устройстве, с которого симбионт уже передан.
    TRANSFERRED_ALLOWED = frozenset({"help", "меню", "помощь", "status", "exit", "quit", "перенос", "transfer", "verify"})

    def _transferred_guard(self, cmd):
        info = getattr(self.sym, "transferred_out", None)
        if not info or cmd in self.TRANSFERRED_ALLOWED:
            return True
        print(f"[перенос] Этот симбионт передан на другое устройство ({str(info.get('at', '?'))[:16]}). "
              "Здесь он только для чтения, чтобы не появилось двух Симов с одной личностью.")
        print("  Если перенос не удался: «перенос отменить».")
        return False

    def _primary_guard(self, cmd):
        if cmd not in self.PRIMARY_ONLY:
            return True
        devices = getattr(self.sym, "devices", None)
        if devices is None:
            return True
        return self.require_primary()

    OWNER_TOUCH_INTERVAL = 60.0

    def _touch_owner(self):
        """Владелец что-то ввёл — он активен. Пишем на диск не чаще раза в минуту."""
        devices = getattr(self.sym, "devices", None)
        if devices is None or not callable(getattr(devices, "touch_owner", None)):
            return
        now = time.monotonic()
        last = getattr(self, "_owner_touched_at", None)
        if last is not None and now - last < self.OWNER_TOUCH_INTERVAL:
            return
        self._owner_touched_at = now
        try:
            devices.touch_owner()
        except Exception:
            pass                                # учёт активности не должен ронять команды

    # Команды, которые обещают ничего не сохранять: активность владельца не пишется.
    READ_ONLY_COMMANDS = frozenset({"pgi"})
    JUST_TALK = object()                            # «меню на неделю» — это не команда, а разговор

    def execute(self, raw):
        # Door: the owner's own terminal. Commands typed here are orders
        # (provenance OWNER); a nested external path can never upgrade itself.
        with _acting_as(_OWNER):
            return self._execute_as_owner(raw)

    def _execute_as_owner(self, raw):
        raw = clean_input(raw)
        cmd, _, arg = raw.partition(" "); cmd = cmd.lower()
        if raw and cmd not in self.READ_ONLY_COMMANDS:
            self._touch_owner()
        worker = getattr(self.sym, "night_review", None)
        notice = worker.take_notice() if worker is not None and hasattr(worker, "take_notice") else None
        if notice:
            print(notice)
        proactive = getattr(self.sym, "proactive_worker", None)
        said = proactive.take_notice() if proactive is not None and hasattr(proactive, "take_notice") else None
        if said:
            print(said)
        menu = self.__dict__.get("_menu")
        if menu is not None and menu.at is not None:
            if raw.isdecimal() and len(raw) < 3:
                return menu.choose(raw)
            menu.at = None                          # заговорил о другом — меню закрыто
        method_name = self.COMMANDS.get(cmd)
        if not self._transferred_guard(cmd if method_name is not None else ""):
            return True
        if method_name is not None:
            if not self._primary_guard(cmd):
                return True
            done = getattr(self, method_name)(arg)
            if done is not self.JUST_TALK:
                return done
        return self._converse(raw)

    @staticmethod
    def p2p_denial_text(reason):
        """Понятная владельцу причина, почему сеть не запущена."""
        reason = str(reason or "")
        if "SCP-1 P2P is not enabled" in reason:
            return ("[P2P] сеть выключена — Сим работает на одном устройстве. "
                    "Связать устройства: export SYMBIONT_SCP1_P2P=1, затем "
                    "разрешить network_send и network_receive.")
        if "network_send and network_receive" in reason:
            return ("[P2P] сеть не запущена: нет разрешений network_send и "
                    "network_receive (по умолчанию всё запрещено).")
        if reason.startswith("Security bootstrap blocked"):
            return ("[security] P2P не запущен: проверка безопасности не пройдена — "
                    + reason.split(":", 1)[-1].strip() + ". Подробности: status.")
        if reason:
            return f"[security] P2P не запущен: {reason}"
        return "[P2P] сеть не запущена. Подробности: status."

    def _say_as_sim(self, text):
        text = str(text)
        print(text if text.startswith("  ") else f"{self.sym.profile.name()}: {text}")

    def _ask_owner(self, question):
        try:
            return whole_text(paste.read(terminal_safe(f"{self.sym.profile.name()}: {question}\n> ")))
        except (EOFError, KeyboardInterrupt):
            print()
            return "стоп"

    NOT_NOW = frozenset({"", "позже", "потом", "нет", "не", "н", "не сейчас", "пропустить", "пропуск",
                         "стоп", "хватит", "no", "skip", "stop", "later"})

    def _offer_onboarding(self):
        """При первой встрече предложить знакомство один раз, без давления (Закон, ст. 4)."""
        owner = getattr(self.sym, "owner", None)
        if owner is None or owner.is_onboarded() or owner.summary_lines():
            return
        try:
            interactive = sys.stdin.isatty()
        except Exception:
            interactive = False
        if not interactive:
            return
        answer = self._ask_owner("Мы ещё не знакомы. Познакомимся? Это минуты три. (да / позже)")
        if str(answer).strip().lower() in ("да", "д", "давай", "yes", "ок", "ok"):
            self._cmd_onboarding("")
        else:
            self._say_as_sim("Хорошо. Когда захочешь — напиши «знакомство».")
            said = str(answer).strip()
            if said.lower().strip(" .!") not in self.NOT_NOW:
                self._carried = said

    def _offer_name_fix(self, interactive=None):
        """Имя, сохранённое целой фразой («меня зовут Мамед») до появления
        extract_name, предлагается исправить. Без «да» владельца ничего не меняется."""
        owner = getattr(self.sym, "owner", None)
        name = owner.name() if owner is not None else None
        if not name:
            return False
        cleaned = extract_name(name)
        if not cleaned or cleaned == name or len(cleaned.split()) >= len(str(name).split()):
            return False
        if interactive is None:
            try:
                interactive = sys.stdin.isatty()
            except Exception:
                interactive = False
        if not interactive:
            return False
        answer = self._ask_owner(f"Твоё имя у меня записано как «{name}». "
                                 f"Исправить на «{cleaned}»? (да / нет)")
        if str(answer).strip().lower() in ("да", "д", "yes", "ок", "ok"):
            owner.update({"name": cleaned}, source="owner_name_fix")
            self._say_as_sim(f"Исправил. Приятно познакомиться, {cleaned}!")
            return True
        self._say_as_sim("Хорошо, оставляю как есть.")
        return False

    def _cmd_onboarding(self, arg):
        def apply_style(length, tone):
            style = style_for(length, tone)
            if style:
                self.sym.profile.set_style(style)
        Onboarding(self.sym.owner, self._ask_owner, self._say_as_sim,
                   self.sym.profile.name(), apply_style).run()
        return True

    def _cmd_owner(self, arg):
        """«обо мне» — что Сим знает о владельце; «обо мне забыть N» — убрать пункт."""
        words = str(arg or "").strip().split()
        if words and words[0].lower() == "мне":
            words = words[1:]
        elif words and words[0].lower() not in ("forget", "забыть", "удалить"):
            return self._converse(("обо " + str(arg)).strip())
        owner = self.sym.owner
        lines = owner.summary_lines()
        if words and words[0].lower() in ("забыть", "удалить", "forget"):
            if len(words) != 2 or not words[1].isdecimal() or not 1 <= int(words[1]) <= len(lines):
                print("Напиши номер пункта: «обо мне забыть 3». Список — «обо мне».")
                return True
            _, key, label, value = lines[int(words[1]) - 1]
            answer = self._ask_owner(f"Забыть «{label}: {value}»? Это нельзя отменить. (да / нет)")
            if str(answer).strip().lower() in ("да", "д", "yes"):
                owner.remove(key)
                self._say_as_sim(f"Забыл «{label}».")
            else:
                self._say_as_sim("Хорошо, оставляю.")
            return True
        if not lines:
            self._say_as_sim("Я пока ничего о тебе не знаю. Напиши «знакомство».")
            return True
        self._say_as_sim("Вот что ты мне рассказал:")
        for number, _, label, value in lines:
            print(f"  {number}. {label}: {value}")
        print("  Исправить — «знакомство»; забыть пункт — «обо мне забыть <номер>».")
        return True

    def _law_header(self):
        state, details = self.sym.law.state()
        current = details.get("current") or {}
        name = f"{current.get('law', 'Закон')} v{current.get('version', '?')}"
        if state == law_module.MATCH:
            approved = details["approved"]
            return f"{name} — утверждён тобой {str(approved.get('approved_at'))[:10]}, файлы совпадают ✓"
        if state == law_module.NOT_APPROVED:
            return (f"{name} ещё не утверждён на этом устройстве. Прочитай статьи («закон 1» … "
                    "«закон 17») и, если согласен, утверди: «закон утвердить».")
        if state == law_module.CHANGED:
            return "⚠ Закон изменён без утверждения: " + ", ".join(details["changed"])
        return f"⚠ Файлы Закона повреждены: {details.get('error')}"

    def _print_law_report(self, report):
        print(self._law_header())
        counts = report.get("counts", {})
        order = (law_module.DEVIATION, law_module.UNKNOWN, law_module.PASS,
                 law_module.NOT_APPLICABLE, law_module.HUMAN)
        print("  " + " · ".join(f"{law_module.STATUS_RU[k]}: {counts[k]}" for k in order if counts.get(k)))
        titles = {law_module.DEVIATION: "Отклонения", law_module.UNKNOWN: "Неизвестно",
                  law_module.PASS: "Соблюдено", law_module.NOT_APPLICABLE: "Не применимо",
                  law_module.HUMAN: "Оценивает человек"}
        for status in order:
            items = [i for i in report.get("rules", []) if i["status"] == status]
            if not items:
                continue
            print(f"\n{titles[status]}:")
            for item in items:
                label = law_module.rule_label(item.get("ref"))
                line = f"  {label}: {item['title']}"
                if status != law_module.HUMAN:
                    line += f" — {item['evidence']}"
                print(line)

    def _cmd_law(self, arg):
        words = str(arg or "").strip().lower().split()
        sub = words[0] if words else ""
        if sub in ("статья", "article") and len(words) > 1:
            sub = words[1]
        if sub.isdecimal() and len(sub) < 4:
            text = self.sym.law.book.article_text(int(sub))
            print(text if text else f"Статьи {sub} в Законе нет.")
            return True
        if sub in ("утвердить", "approve"):
            state, details = self.sym.law.state()
            if state == law_module.MATCH:
                self._say_as_sim("Этот текст Закона уже утверждён тобой. Ничего делать не нужно.")
                return True
            if state == law_module.BROKEN:
                self._say_as_sim(f"Утвердить нельзя: файлы Закона повреждены ({details.get('error')}).")
                return True
            current = details["current"]
            if state == law_module.CHANGED:
                self._say_as_sim("Внимание: текст отличается от утверждённого ("
                                 + ", ".join(details["changed"]) + "). Утверждай, только если "
                                 "изменения сделал ты сам.")
            print(f"  {current['law']} v{current['version']}: {current['rules']} правил")
            print(f"  docs/LAW.md       sha256 {current['md_sha256'][:16]}…")
            print(f"  law/law-v1.json   sha256 {current['json_sha256'][:16]}…")
            answer = self._ask_owner("Ты, владелец, утверждаешь этот текст как свой Закон? "
                                     "Сим будет проверять себя по нему. (да / нет)")
            if str(answer).strip().lower() not in ("да", "д", "yes"):
                self._say_as_sim("Хорошо, не утверждаю.")
                return True
            record = self.sym.approve_law()
            anchored = "закреплено якорем SIS" if record.get("sis_anchored") else "без якоря SIS"
            self._say_as_sim(f"Закон утверждён и записан в журнал, {anchored}. "
                             "Теперь я сверяю его при каждом запуске.")
            return True
        if sub in ("проверить", "check"):
            report = self.sym.law_check(record=True)
            self._print_law_report(report)
            recorded = (report.get("evidence") or {}).get("recorded")
            if recorded is not None:
                print(f"\nОтклонения записаны в иммунную память как подозрения: {recorded}")
            return True
        if sub:
            print("Usage: закон | закон <номер статьи> | закон проверить | закон утвердить")
            return True
        self._print_law_report(self.sym.law_check(record=False))
        print("\nТекст статьи — «закон 8». Проверить и записать отклонения — «закон проверить».")
        return True

    def _cmd_exit(self, arg):
        print('Пока.')
        return False

    def _cmd_sce(self, arg):
        from core.sce.shell import handle
        return handle(self, arg)

    def _cmd_help(self, arg):
        """Меню; «help защита» — сразу тема, «help всё» — прежний полный список команд."""
        from ui.menu import Menu, section
        if arg.strip().lower() in ("всё", "все", "all"):
            self.help()
            return True
        self._menu = Menu(self)
        number = section(arg) if arg.strip() else None
        self._menu.open(-1 if number is None else number)
        return True

    def _cmd_menu(self, arg):
        """«меню» и «помощь» — команды, только если за ними ничего нет или идёт название темы."""
        from ui.menu import section
        if arg.strip() and arg.strip().lower() not in ("всё", "все") and section(arg) is None:
            return self.JUST_TALK
        return self._cmd_help(arg)

    def _cmd_status(self, arg):
        print(json.dumps(self.sym.status(), ensure_ascii=False, indent=2)); return True

    def _cmd_pgi(self, arg):
        sub = (arg or "").strip().lower()
        if sub in ("transition", "переход"):
            return self._cmd_pgi_transition()
        if sub in ("forecast", "прогноз"):
            return self._cmd_pgi_forecast()
        if sub in ("learning", "обучение"):
            return self._cmd_pgi_learning()
        if sub in ("immune", "иммунитет"):
            return self._cmd_pgi_chain("immune")
        if sub in ("continuity", "непрерывность"):
            return self._cmd_pgi_chain("continuity")
        if sub in ("permissions", "разрешения"):
            return self._cmd_pgi_chain("permissions")
        if sub in ("integration", "стыки", "связи"):
            return self._cmd_pgi_chain("integration")
        if sub in ("sandbox", "полигон"):
            return self._cmd_pgi_sandbox()
        if sub in ("map", "карта"):
            return self._cmd_pgi_joint_map()
        if sub in ("toggles", "переключатели"):
            return self._cmd_pgi_joint_map(module="pgi.sandbox.toggles", title="полигон переключателей")
        if sub in ("modes", "режимы"):
            return self._cmd_pgi_joint_map(module="pgi.sandbox.modes", title="полигон режимов")
        if sub in ("fuzz", "перебор"):
            return self._cmd_pgi_joint_map(module="pgi.sandbox.fuzz", title="перебор сбоев по стыкам")
        if sub in ("attacks", "атаки"):
            return self._cmd_pgi_joint_map(module="pgi.sandbox.attacks", title="полигон атак")
        if sub.split(" ", 1)[0] in ("life", "жизнь"):
            days = sub.partition(" ")[2].strip() or "30"
            if not days.isdecimal() or int(days) < 3:
                print("Usage: pgi жизнь [дней, не меньше 3]"); return True
            return self._cmd_pgi_joint_map(module="pgi.sandbox.life", title="полигон жизни",
                                           args=("--days", days))
        if sub.split(" ", 1)[0] in ("talk", "речь"):
            days = sub.partition(" ")[2].strip() or "30"
            if not days.isdecimal() or int(days) < 14:
                print("Usage: pgi речь [дней, не меньше 14]"); return True
            return self._cmd_pgi_joint_map(module="pgi.sandbox.talk", title="полигон живой речи",
                                           args=("--days", days))
        if sub.split(" ", 1)[0] in ("drill", "учения", "risk", "риск"):
            return self._cmd_pgi_drill((arg or "").strip())
        if sub in ("all", "всё", "все"):
            return self._cmd_pgi_all()
        if sub.split(" ", 1)[0] in ("validate", "проверить"):
            return self._cmd_pgi_validate((arg or "").strip().split(" ", 1)[1:] or [""])
        if sub:
            print("Usage: pgi | pgi transition | pgi forecast | pgi learning | "
                  "pgi immune | pgi continuity | pgi permissions | pgi стыки | pgi полигон | pgi карта | pgi перебор | pgi атаки | pgi жизнь [дней] | pgi речь [дней] | pgi учения [стоп|старт] | pgi риск принять|отозвать <ID> [причина] | pgi режимы | pgi переключатели | pgi all | pgi validate <proposal.json>")
            return True
        if _core.SymbiontPGIAdapter is None:
            print("[PGI] Адаптер недоступен. Проверь PYTHONPATH.")
            return True

        try:
            snapshot = _core.SymbiontPGIAdapter(self.sym).capture_snapshot()
            print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        except Exception as exc:
            print(f"[PGI] Ошибка: {type(exc).__name__}")

        return True

    def _pgi_transition_report(self):
        """Read-only check of MemoryVault -> EventJournal. Nothing is saved."""
        if _core.PGIMemoryJournalProbe is None:
            return None
        vault = getattr(self.sym, "memory", None)
        journal = getattr(self.sym, "journal", None)
        probe = _core.PGIMemoryJournalProbe(vault, journal)
        window = None
        baseline_note = None
        try:
            window = _core.pgi_baseline_threshold(
                probe.observed_delays(),
                unit="seconds",
                multiplier=_core.PGI_TRANSITION_BASELINE_MULTIPLIER,
                floor=_core.PGI_TRANSITION_BASELINE_FLOOR_SECONDS,
                min_samples=_core.PGI_TRANSITION_BASELINE_MIN_SAMPLES,
            )
        except ValueError as exc:
            baseline_note = str(exc)
        report = _core.PGIMemoryJournalProbe(
            vault, journal, _core.pgi_memory_journal_contract(window)
        ).check()
        report["baseline_note"] = baseline_note
        if _core.pgi_gradient is not None:
            report["delay_gradient"] = _core.pgi_gradient(
                probe.delay_series(), metric="delivery_delay", unit="seconds"
            )
        if _core.pgi_transition_scenarios is not None:
            report["scenarios"] = _core.pgi_transition_scenarios(report)
        return report

    def _cmd_pgi_transition(self):
        if _core.PGIMemoryJournalProbe is None:
            print("[PGI] Модуль pgi.contracts недоступен. Проверь PYTHONPATH.")
            return True
        try:
            report = self._pgi_transition_report()
        except Exception as exc:
            print(f"[PGI] Ошибка: {type(exc).__name__}")
            return True

        window = (report.get("contract") or {}).get("delivery_window")
        print("[PGI] Переход MemoryVault -> EventJournal (только чтение, без сохранения)")
        print(f"  Итог: {report.get('status')}")
        if report.get("reason"):
            print(f"  Причина: {report['reason']}")
        if window:
            print(f"  Порог доставки: {window['value']:.3g} с ({window['source']})")
            print(f"    источник: {window['source_ref']}")
        else:
            print("  Порог доставки: не задан — время доставки не оценивается")
            if report.get("baseline_note"):
                print(f"    причина: {report['baseline_note']}")
        counts = report.get("counts") or {}
        if counts:
            print("  Записи: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        delay = report.get("delay_summary") or {}
        if delay.get("max_seconds") is not None:
            print(f"  Задержки: замеров {delay['samples']}, максимум {delay['max_seconds']:.3g} с")
        outbox = report.get("outbox_status") or {}
        if outbox:
            print(f"  Квитанций в ожидании: {outbox.get('pending')}"
                  + (f", последняя ошибка: {outbox['last_error']}" if outbox.get("last_error") else ""))
        grad = report.get("delay_gradient") or {}
        if grad.get("status") == "AVAILABLE":
            line = (f"  Динамика задержки: скорость {grad['latest_velocity']:+.3g} с/с"
                    f" (за {grad['latest_interval_seconds']:.3g} с между замерами)")
            if grad.get("latest_acceleration") is not None:
                line += f", ускорение {grad['latest_acceleration']:+.3g} с/с²"
            print(line)
            jump = grad.get("largest_jump") or {}
            if jump:
                print(f"    наибольший скачок: {jump['delta']:+.3g} с ({jump['at']})")
        elif grad:
            print("  Динамика задержки: недостаточно замеров")
        scenarios = {item["record_id"]: item for item in report.get("scenarios") or []}
        findings = report.get("findings") or []
        for item in findings[:20]:
            print(f"  - {item['status']}: {item['reason']} ({item.get('record_id')})")
            scen = scenarios.get(item.get("record_id"))
            if scen:
                parts = [
                    f"{s['scenario']} {_core.PGI_SCENARIO_LABELS.get(s['assessment'], s['assessment'])}"
                    for s in scen["scenarios"]
                ]
                print("      сценарии: " + ", ".join(parts) + " (вероятность не оценена)")
                if scen.get("note"):
                    print(f"      {scen['note']}")
        if len(findings) > 20:
            print(f"  ... и ещё {len(findings) - 20}")
        if scenarios:
            print("  Сценарии: A задержка, B потеря, C рассогласование, D источник недоступен.")
        return True

    def _pgi_forecast_ledger(self):
        root = getattr(self.sym, "root", None)
        if _core.PGIForecastLedger is None or root is None:
            return None
        # TSK only signs; forecasts never live inside the TSK state.
        signer = getattr(self.sym, "tsk", None)
        return _core.PGIForecastLedger(Path(root) / "pgi" / "forecasts.jsonl", signer=signer)

    def _cmd_pgi_forecast(self):
        """Owner-triggered: store new scenario forecasts and evaluate open ones from facts."""
        if _core.PGIMemoryJournalProbe is None or _core.pgi_transition_scenarios is None:
            print("[PGI] Модуль pgi.contracts недоступен. Проверь PYTHONPATH.")
            return True
        ledger = self._pgi_forecast_ledger()
        if ledger is None:
            print("[PGI] Журнал прогнозов недоступен.")
            return True
        try:
            report = self._pgi_transition_report()
            new = ledger.record_forecasts(report, report.get("scenarios") or [])
            # Outcomes are judged with the same threshold the forecasts were made with.
            probe = _core.PGIMemoryJournalProbe(
                getattr(self.sym, "memory", None), getattr(self.sym, "journal", None),
                _core.pgi_memory_journal_contract(self._pgi_window_from_report(report)),
            )
            done = ledger.evaluate(probe.check(include_pass=True))
            integrity = ledger.verify()
        except Exception as exc:
            print(f"[PGI] Прогнозы не записаны: {type(exc).__name__}: {exc}")
            return True
        print("[PGI] Журнал прогнозов (запись по команде владельца)")
        print(f"  Файл: {ledger.path}")
        print(f"  Итог проверки перехода: {report.get('status')}")
        print(f"  Новых прогнозов: {len(new)}")
        print(f"  Подведено итогов: {len(done)}")
        for item in done[:20]:
            label = _core.PGI_FORECAST_OUTCOME_LABELS.get(item["outcome"], item["outcome"])
            print(f"  - {item['forecast_id']}: {label} — {item['rationale']}")
        if new or done:
            if integrity.get("signatures_checked"):
                print(f"  Подпись TSK: подписано {integrity.get('signed')}, без подписи {integrity.get('unsigned')}")
            else:
                print("  Подпись TSK: TSK не включён — записи сохранены без подписи")
        if not new and not done:
            print("  Нечего записывать: нет новых ситуаций и нет прогнозов, итог которых известен.")
        return True

    def _pgi_window_from_report(self, report):
        window = (report.get("contract") or {}).get("delivery_window")
        if not window:
            return None
        from pgi.contracts import Threshold, ThresholdSource
        return Threshold(window["value"], window["unit"],
                         ThresholdSource(window["source"]), window["source_ref"])

    def _cmd_pgi_learning(self):
        """Read-only: forecast statistics and ledger integrity."""
        ledger = self._pgi_forecast_ledger()
        if ledger is None:
            print("[PGI] Журнал прогнозов недоступен. Проверь PYTHONPATH.")
            return True
        if not ledger.path.exists():
            print("[PGI] Прогнозов пока нет. Записать: pgi forecast")
            return True
        summary = ledger.summary()
        integrity = summary.get("integrity") or {}
        print("[PGI] Обучение: прогноз против факта (только чтение)")
        if summary.get("status") != "AVAILABLE":
            print(f"  Целостность журнала нарушена: {integrity.get('error')}")
            print("  Статистика не выводится: повреждённым данным доверять нельзя.")
            return True
        print(f"  Прогнозов: {summary['forecasts']}, итог подведён: {summary['evaluated']}, ждут: {summary['pending']}")
        if integrity.get("signatures_checked"):
            print(f"  Подпись TSK: подписано {integrity.get('signed')}, без подписи {integrity.get('unsigned')}")
        else:
            print(f"  Подпись TSK: не проверяется (TSK не включён); без подписи {integrity.get('unsigned')}")
        for row in summary.get("calibration") or []:
            share = row.get("confirmed_share")
            share_text = f", сбылось {share:.0%}" if share is not None else ""
            assessment = _core.PGI_SCENARIO_LABELS.get(row["assessment"], row["assessment"])
            print(f"  {row['scenario']} ({assessment}): сбылся {row['CONFIRMED']}, не сбылся {row['NOT_CONFIRMED']}, "
                  f"не проверяется {row['UNVERIFIED']}, ждёт {row['PENDING']}{share_text}")
        print("  Это частота на малой выборке, а не вероятность.")
        return True

    def _cmd_tsk(self, arg):
        sub = (arg or "").strip().lower()
        if sub in ("", "status", "статус"):
            return self._cmd_tsk_status()
        if sub in ("enable", "включить"):
            return self._cmd_tsk_enable()
        print("Usage: tsk status | tsk enable")
        return True

    def _cmd_tsk_status(self):
        status = self.sym.tsk_status()
        print("[TSK] Корень доверия (только чтение)")
        if not status["enabled"]:
            print("  Состояние: не включён")
            if status.get("state_file"):
                print(f"  Файл tsk_state.json есть, но не принят: {status.get('initialization_error')}")
            elif status.get("pinned"):
                print("  В журнале есть отпечаток, а файла нет: включение не завершено — повтори tsk enable")
            else:
                print("  Включить: tsk enable")
            return True
        print("  Состояние: включён")
        print(f"  ID: {status['node_id']}")
        print(f"  Отпечаток ключа: {status['public_key_fingerprint'][:16]}…")
        print(f"  Совпадает с отпечатком в журнале: {'да' if status['pin_matches'] else 'НЕТ'}")
        print(f"  Подпись файла: {status['state_integrity']}")
        derivation = {
            "core_secret": "из secret.key (восстановление: резервная копия или фраза)",
            "core_secret_confirmed_by_phrase": "из secret.key, подтверждено фразой",
            "recovery_phrase": "из фразы напрямую",
        }.get(status.get("derivation"), "неизвестно")
        print(f"  Ключ выведен: {derivation}")
        print(f"  Восстанавливается без случайности: {'да' if status['recovery_bound'] else 'нет'}")
        print(f"  Доверенных узлов: {status['trusted_peers']}, записей о личностях: {status['identity_bindings']}")
        return True

    def _cmd_tsk_enable(self):
        status = self.sym.tsk_status()
        if status["enabled"]:
            print("[TSK] TSK уже создан. Повторное включение запрещено. Смотри: tsk status")
            return True
        if status.get("state_file") or status.get("pinned"):
            print("[TSK] Восстановление корня доверия")
            print("  TSK был включён, но его файл не загружается или пропал.")
            print("  Ключ будет выведен заново из secret.key — он совпадёт с отпечатком в журнале.")
            print("  Повреждённые файлы не удаляются, а откладываются рядом (.corrupt-…).")
        print("[TSK] Включение корня доверия")
        print("  Ключ TSK выводится из secret.key Ядра — тот же файл, что хранит личность Сима.")
        print("  Восстановить TSK можно из резервной копии symbiont_data или из фразы восстановления.")
        print("  Отпечаток ключа запишется в журнал событий; подменённый файл TSK не будет принят.")
        answer = str(self._ask_owner("Включить TSK? Напиши «да»")).strip().lower()
        if answer != "да":
            print("  Отменено.")
            return True
        import getpass
        phrase = getpass.getpass(
            "  Фраза восстановления для проверки (ввод скрыт; Enter — если фразы нет): "
        )
        try:
            result = self.sym.enable_tsk(phrase if phrase.strip() else None)
        except Exception as exc:
            # Never echo the phrase: only fixed, known refusal reasons are shown.
            reasons = {
                "Recovery phrase checksum is invalid": "фраза введена с ошибкой (не сходится контрольное слово)",
                "Recovery phrase does not belong to this Symbiont": "это не фраза этого Сима",
                "TSK state already exists; enabling twice is refused": "TSK уже создан",
                "TSK module is unavailable": "модуль TSK недоступен",
                "Core secret is missing": "нет secret.key Ядра",
            }
            reason = reasons.get(str(exc), type(exc).__name__)
            print(f"[TSK] Не включён: {reason}")
            return True
        finally:
            phrase = None
        print("[TSK] Включён.")
        print(f"  ID: {result['node_id']}")
        print(f"  Отпечаток записан в журнал событий: {'да' if result['pin_matches'] else 'НЕТ'}")
        print("  Сделай новую резервную копию symbiont_data — в ней теперь и TSK.")
        print("  Перезапусти Сима, чтобы TSK подхватили все подсистемы.")
        return True

    PGI_CHAINS = {
        "integration": (
            "Стыки компонентов (сервис, шлюз, сеть, мандаты, экономика, перезапуск)",
            lambda sym: _integration_probe(sym),
        ),
        "immune": (
            "EventJournal -> ImmuneMemory -> SIS",
            lambda sym: _core.PGIImmuneChainProbe(
                getattr(sym, "journal", None),
                getattr(sym, "immune_memory", None),
                getattr(sym, "sis_integrity", None),
            ) if _core.PGIImmuneChainProbe is not None else None,
        ),
        "continuity": (
            "EventJournal -> SCA-1 Shadow",
            lambda sym: _core.PGIContinuityChainProbe(
                getattr(sym, "journal", None),
                getattr(sym, "continuity_shadow", None),
                Path(getattr(sym, "root", ".")) / "continuity" / "ledger.jsonl",
            ) if _core.PGIContinuityChainProbe is not None else None,
        ),
        "permissions": (
            "PermissionGate -> EventJournal / SMSA",
            lambda sym: _core.PGIPermissionChainProbe(
                getattr(sym, "permissions", None),
                getattr(sym, "journal", None),
                smsa=getattr(sym, "smsa", None),
                smsa_requested=getattr(sym, "smsa_requested", False),
                permission_map=getattr(sym, "smsa_permission_map", None) or SMSA_PERMISSION_MAP,
                policy_path=Path(getattr(sym, "root", ".")) / "security_policy.json",
            ) if _core.PGIPermissionChainProbe is not None else None,
        ),
    }

    VALIDATE_RU = {
        "PROPOSAL_METADATA": "Предложение заполнено", "PROTECTED_PATHS_REVIEW": "Защищённые файлы не тронуты или проверены",
        "INPUTS": "Указано всё, что нужно для проверки", "LOCAL_EXECUTION": "Владелец разрешил запуск",
        "REPRODUCE_AND_APPLY": "Проверка выполнилась", "LIVE_PROJECT_UNTOUCHED": "Живые файлы на месте",
        "ROOT_CAUSE_REPRODUCED": "До исправления беда есть", "TARGETED_TESTS_AFTER_PATCH": "После исправления беды нет",
        "MATCHES_HYPOTHESIS": "Упали те тесты, которых ждали", "REGRESSION_TESTS": "Остальное не сломалось",
        "SECURITY_TESTS": "Тесты защиты проходят", "STAYED_INSIDE": "Исправление не лезло за границу клетки",
    }
    VALIDATE_WHY_RU = {
        "reason": "почему", "lab_reason": "почему", "issues": "что не так", "missing": "не указано",
        "protected_files": "защищённые файлы", "failing_tests": "упали", "unexpected": "упали нежданно",
        "not_reproduced": "не упали", "newly_failing": "сломались", "refused": "клетка не пустила",
    }

    def _cmd_pgi_validate(self, args):
        """Проверка исправления по просьбе владельца: в копии проекта и в клетке."""
        path_text = (args[0] if args else "").strip()
        if not path_text:
            print("Usage: pgi validate <proposal.json>")
            return True
        if _core.PGISolutionCheck is None:
            print("[PGI] Модуль pgi.contracts недоступен. Проверь PYTHONPATH.")
            return True
        try:
            from experiments.active_immunity.candidate_lab import CandidateLab
        except Exception as exc:
            print(f"[PGI] CandidateLab недоступен: {type(exc).__name__}")
            return True
        project = Path(getattr(self, "pgi_project_root", None) or Path(_core.__file__).resolve().parent).resolve()
        proposal_path = (project / path_text).resolve()
        if not proposal_path.is_relative_to(project) or not proposal_path.is_file():
            print("[PGI] Файл предложения должен лежать внутри проекта.")
            return True
        try:
            proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
            patch_path = (project / str(proposal.get("patch_file", ""))).resolve()
            if not patch_path.is_relative_to(project) or not patch_path.is_file():
                raise ValueError("patch_file must be a file inside the project")
            patch_text = patch_path.read_text(encoding="utf-8")
        except Exception as exc:
            print(f"[PGI] Предложение не прочитано: {type(exc).__name__}")
            return True
        print("[PGI] Проверка исправления в клетке")
        print("  Исправление и его тесты выполнятся в копии: без сети, без команд, без твоих файлов и ключей.")
        print("  Живые файлы не меняются. Применять исправление или нет, решишь ты.")
        if str(self._ask_owner("Запустить проверку? Напиши «да»")).strip().lower() != "да":
            print("  Отменено.")
            return True
        result = _core.PGISolutionCheck(CandidateLab(project)).check(
            proposal, patch_text, allow_local_execution=True,
        )
        labels = {"PASS": "да", "DEVIATION": "НЕТ", "UNKNOWN": "неизвестно", "VIOLATION": "НАРУШЕНИЕ"}
        for item in result["steps"]:
            print(f"  {self.VALIDATE_RU.get(item['name'], item['name'])}: {labels.get(item['status'], item['status'])}")
            if item["status"] != "PASS":
                for name in ("reason", "lab_reason", "issues", "missing", "protected_files", "failing_tests", "unexpected",
                             "not_reproduced", "newly_failing", "refused"):
                    if item.get(name):
                        value = item[name]
                        print(f"      {self.VALIDATE_WHY_RU[name]}: {value if isinstance(value, str) else ', '.join(map(str, value))}")
        if result.get("walls"):
            print(f"  Стены клетки: {', '.join(result['walls'])}")
        decisions = {
            "READY_FOR_OWNER_REVIEW": "готово к твоему решению (сам PGI ничего не применяет)",
            "NOT_READY": "не готово",
            "INSUFFICIENT_INFORMATION": "недостаточно данных",
        }
        print(f"  Итог: {decisions.get(result['decision'], result['decision'])}")
        return True

    def _cmd_pgi_sandbox(self):
        """Учения иммунитета на временных мирах, в отдельном процессе:
        сетевой барьер полигона не должен отключать сеть живому Симу."""
        import subprocess
        root = getattr(getattr(self, "sym", None), "root", None)
        cmd = [sys.executable, "-m", "pgi.sandbox"]
        if root:
            cmd += ["--save", str(Path(root) / "sandbox_runs")]
        print("[PGI] Полигон запущен в отдельном процессе…")
        try:
            done = subprocess.run(cmd, cwd=str(Path(_core.__file__).resolve().parent),
                                  capture_output=True, text=True, timeout=600)
        except Exception as exc:
            print(f"[PGI] Полигон не выполнился: {type(exc).__name__}")
            return True
        print(done.stdout.rstrip() or f"[PGI] Полигон без вывода (код {done.returncode})")
        return True

    def _cmd_pgi_drill(self, arg):
        """Учения иммунитета: состояние и решения ВЛАДЕЛЬЦА. Только здесь риск
        может быть принят, и только после ответа владельца «да»."""
        from pgi.sandbox.drill import OwnerDecisions
        from pgi.sandbox.schedule import SandboxSchedule
        parts = arg.split()
        head = parts[0].lower() if parts else ""
        action = parts[1].lower() if len(parts) > 1 else ""
        decisions = OwnerDecisions(self.sym.root, self.sym.journal)
        if head in ("risk", "риск") and action in ("принять", "accept") and len(parts) >= 3:
            fid, reason = parts[2].upper(), " ".join(parts[3:])
            if not reason:
                print("Нужна причина: pgi риск принять <ID> <почему риск приемлем>")
                return True
            answer = self._ask_owner(f"Ты, владелец, принимаешь риск {fid} как приемлемый? "
                                     f"Он останется подозрением и будет виден в отчётах, но "
                                     f"перестанет быть тревогой. (да / нет)")
            if str(answer).strip().lower() not in ("да", "д", "yes"):
                self._say_as_sim("Хорошо, риск не принят.")
                return True
            decisions.accept_risk(fid, reason, confirmed_by_owner=True)
            print(f"[учения] Риск {fid} принят владельцем: {reason}")
            return True
        if head in ("risk", "риск") and action in ("отозвать", "revoke") and len(parts) >= 3:
            fid = parts[2].upper()
            done = decisions.revoke_risk(fid, confirmed_by_owner=True)
            print(f"[учения] Решение по {fid} отозвано." if done else f"[учения] Решения по {fid} нет.")
            return True
        if action in ("стоп", "stop"):
            decisions.stop("команда владельца", confirmed_by_owner=True)
            print("[учения] Остановлены владельцем. Включить: pgi учения старт")
            return True
        if action in ("старт", "start"):
            decisions.start(confirmed_by_owner=True)
            print("[учения] Включены.")
            return True
        last = SandboxSchedule(self.sym.root).last() or {}
        data = decisions.load()
        print("[учения] Последний прогон:" if last else "[учения] Прогонов ещё не было.")
        for step in (last.get("drill") or {}).get("steps") or last.get("steps") or []:
            print(f"  {step['step']}: {step['status']}")
        if last.get("error"):
            print(f"  не выполнены: {last['error']}")
        try:
            gate = json.loads((Path(self.sym.root) / "sandbox_runs" / "gate.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            gate = {}
        if gate.get("state") not in (None, "open"):
            print(f"  сейчас учения не идут: {gate['state']}")
        for fid, status in sorted(((last.get("drill") or {}).get("open") or {}).items()):
            print(f"  - {fid}: {status}")
        for fid, entry in sorted((data.get("risks") or {}).items()):
            print(f"  решение владельца: {fid} — риск принят ({entry.get('reason')})")
        if data.get("stopped"):
            print("  учения остановлены владельцем")
        print("  Решение: pgi риск принять <ID> <причина> | pgi риск отозвать <ID>")
        return True

    def _cmd_witness(self, arg):
        """Свидетель SCA-1: состояние; «создать» один раз; «принять» журнал, ушедший вперёд."""
        sym = self.sym
        path = Path(sym.root) / "sca1_witness.sqlite3"
        wanted = os.getenv("SYMBIONT_SCA1_WITNESS", "0").strip().lower() in {"1", "true", "yes", "on"}
        shadow = getattr(sym, "continuity_shadow", None)
        ledger = getattr(shadow, "ledger", None)
        sub = (arg or "").strip().lower()
        if sub in ("создать", "create", "init", "принять", "accept"):
            creating = sub in ("создать", "create", "init")
            if creating and path.exists():
                print("  База свидетеля уже есть — повторно не создаётся (это защита от подмены). "
                      "Если журнал ушёл вперёд: свидетель принять"); return True
            if not creating and not path.exists():
                print("  Базы свидетеля нет. Создать: свидетель создать"); return True
            if ledger is not None and getattr(ledger, "witness", None) is not None:
                print("  Свидетель уже работает и совпадает с журналом."); return True
            try:
                from core.sss.sis_witness import PersistentWitness
                if not creating:
                    witness = PersistentWitness(path)
                    head = ledger.head_anchor() if ledger is not None else None
                    verdict = witness.compare_local(head) if head is not None else "NO_SHADOW"
                    if verdict in ("LOCAL_BEHIND", "FORK_OR_REWRITE"):
                        witness.close()
                        print(f"  Принять нельзя: {verdict}. Журнал позади свидетеля или переписан — "
                              "это похоже на откат или подмену, нужен разбор."); return True
                    if verdict == "NO_SHADOW":
                        witness.close()
                        print("  Shadow выключен — принимать нечего. Включи SYMBIONT_SCA1_SHADOW=1."); return True
                question = ("Создать базу свидетеля и принять текущий проверенный журнал непрерывности "
                            "как исходную точку? (да / нет)" if creating else
                            f"Журнал ушёл вперёд, пока свидетель не смотрел ({verdict}). Принять текущий "
                            "проверенный журнал? Откат и подмена так не принимаются. (да / нет)")
                if str(self._ask_owner(question)).strip().lower() not in ("да", "д", "yes"):
                    if not creating:
                        witness.close()
                    print("  Не сделано."); return True
                if creating:
                    witness = PersistentWitness.initialize(path)
                result = "CREATED"
                if ledger is not None:
                    result = witness.accept_ahead(ledger.head_anchor())
                    ledger.attach_witness(witness)
                    sym.continuity_witness_error = None
                else:
                    witness.close()
            except Exception as exc:
                print(f"  Не удалось: {type(exc).__name__}: {exc}"); return True
            sym.journal.append("security.sca1.witness_" + ("initialized" if creating else "accepted"),
                               {"by": "owner", "result": result})
            if ledger is not None:
                print("  Свидетель работает с этой минуты." + (
                    "" if wanted else " Чтобы он был и после перезапуска: export SYMBIONT_SCA1_WITNESS=1"))
            else:
                print("  База создана. Свидетель заработает после запуска с SYMBIONT_SCA1_WITNESS=1.")
            return True
        state = shadow.status().get("witness_state") if shadow is not None else None
        print(f"  Свидетель SCA-1: {'запрошен' if wanted else 'не запрошен'} (SYMBIONT_SCA1_WITNESS), "
              f"база {'есть' if path.exists() else 'не создана'}, состояние: {state or 'Shadow выключен'}.")
        error = getattr(sym, "continuity_witness_error", None)
        if error:
            print(f"  Не работает: {error}. Shadow при этом идёт без свидетеля.")
        if not path.exists():
            print("  Создать базу: свидетель создать")
        elif error and "LOCAL_AHEAD_UNCONFIRMED" in error:
            print("  Журнал ушёл вперёд, пока свидетель был выключен. Принять: свидетель принять")
        return True

    def _cmd_pgi_joint_map(self, module="pgi.sandbox.joints", title="карта стыков", args=()):
        """Карта стыков / перебор сбоев — в отдельном процессе (подмена файловых вызовов)."""
        import subprocess
        print(f"[PGI] {title.capitalize()}: работаю в отдельном процессе…")
        try:
            done = subprocess.run([sys.executable, "-m", module, *args],
                                  cwd=str(Path(_core.__file__).resolve().parent),
                                  capture_output=True, text=True, timeout=900)
        except Exception as exc:
            print(f"[PGI] Не выполнено ({title}): {type(exc).__name__}")
            return True
        print(done.stdout.rstrip() or f"[PGI] Нет вывода ({title}, код {done.returncode})")
        return True

    def _cmd_pgi_all(self):
        """Read-only: every PGI chain check, one after another."""
        self._cmd_pgi_transition()
        for name in ("immune", "continuity", "permissions", "integration"):
            print()
            self._cmd_pgi_chain(name)
        return True

    def _cmd_pgi_chain(self, name):
        """Read-only contract check of one component chain."""
        title, factory = self.PGI_CHAINS[name]
        try:
            probe = factory(self.sym)
        except ValueError:
            print(f"[PGI] {title}: компонент не включён — проверка невозможна (UNKNOWN)")
            return True
        except Exception as exc:
            print(f"[PGI] Ошибка: {type(exc).__name__}")
            return True
        if probe is None:
            print("[PGI] Модуль pgi.contracts недоступен. Проверь PYTHONPATH.")
            return True
        try:
            report = probe.check()
        except Exception as exc:
            print(f"[PGI] Ошибка: {type(exc).__name__}")
            return True
        self._print_pgi_chain_report(title, report)
        return True

    @staticmethod
    def _print_pgi_chain_report(title, report):
        print(f"[PGI] {title} (только чтение, без сохранения)")
        print(f"  Итог: {report.get('status')}")
        if report.get("reason"):
            print(f"  Причина: {report['reason']}")
        for transition, counts in (report.get("counts") or {}).items():
            print(f"  {transition}: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        for key, label in (("recording_delay", "Задержка записи"), ("delay_summary", "Задержки")):
            info = report.get(key) or {}
            if info.get("max_seconds") is not None:
                print(f"  {label}: замеров {info['samples']}, максимум {info['max_seconds']:.3g} с")
        if "signatures_verified" in report:
            print(f"  Подписи журнала проверены: {'да' if report['signatures_verified'] else 'нет (Shadow выключен, читается файл)'}")
        lag = report.get("lag") or {}
        if lag.get("events"):
            print(f"  Ещё не отражено: {lag['events']} событий ({lag.get('first_time')} … {lag.get('last_time')})")
        findings = report.get("findings") or []
        for item in findings[:20]:
            where = f"{item.get('transition')}: " if item.get("transition") else ""
            record = f" ({item['record_id']})" if item.get("record_id") is not None else ""
            print(f"  - {item['status']}: {where}{item['reason']}{record}")
            from pgi.contracts.integration_chain import EXPLAIN_RU
            if item["reason"] in EXPLAIN_RU:
                print(f"      {EXPLAIN_RU[item['reason']]}")
        if len(findings) > 20:
            print(f"  ... и ещё {len(findings) - 20}")

    def _cmd_permission(self, arg):
        parts = arg.split()
        if not parts or parts[0].lower() == "list":
            print(json.dumps(
                self.sym.permissions.snapshot(),
                ensure_ascii=False,
                indent=2,
            ))
            return True

        if len(parts) != 2 or parts[0].lower() not in {"allow", "deny"}:
            print("Usage: permission list | allow <capability> | deny <capability>")
            return True

        action, capability = parts[0].lower(), parts[1].lower()
        if capability not in self.sym.permissions.snapshot():
            print(f"Неизвестное разрешение: {capability}")
            return True

        if action == "allow":
            self.sym.permissions.allow(capability)
            event = "security.permission.granted"
            p2p = getattr(self.sym, "p2p", None)
            if (
                capability in ("network_send", "network_receive")
                and p2p is not None and not getattr(p2p, "running", False)
                and self.sym.permissions.check("network_send")
                and self.sym.permissions.check("network_receive")
            ):
                print("  Оба сетевых разрешения есть. Запустить сеть: сеть старт")
        else:
            running = lambda: {"сеть": bool(getattr(getattr(self.sym, "p2p", None), "running", False)),
                               "слушание": bool(getattr(self.sym, "listener", None) and self.sym.listener.is_active())}
            before = running()
            self.sym.permissions.deny(capability)
            now = running()
            stopped = [name for name in before if before[name] and not now[name]]
            if stopped:
                print(f"  Остановлено: {', '.join(stopped)}.")
            event = "security.permission.denied"

        try:
            self.sym.journal.append(event, {
                "capability": capability,
                "actor": "owner_shell",
            })
        except Exception:
            pass

        print(f"{capability}: {'разрешено' if action == 'allow' else 'запрещено'}")
        return True

    def _cmd_memory_integrity(self, arg):
        action = arg.strip().lower()
        if action in {"", "status"}:
            print(json.dumps(
                self.sym._memory_integrity_status(),
                ensure_ascii=False,
                indent=2,
            ))
            return True
        if action == "baseline confirm":
            try:
                result = self.sym.create_memory_integrity_baseline()
                print(json.dumps(result, ensure_ascii=False, indent=2))
            except Exception as exc:
                print(f"Memory Integrity baseline error: {type(exc).__name__}: {exc}")
            return True
        if action == "pending":
            try:
                items = self.sym.memory_integrity_pending()
            except Exception as exc:
                print(f"Memory Integrity error: {type(exc).__name__}: {exc}")
                return True
            if not items:
                print("Нет записей, ждущих подтверждения.")
            for item in items:
                print(f"  {item['memory_id']}  [{item['source']}]  {str(item['text'])[:80]}")
            return True
        if action.startswith("confirm "):
            memory_id = arg.strip().split(maxsplit=1)[1].strip()
            try:
                result = self.sym.confirm_memory(memory_id)
                print(f"Подтверждено: {memory_id}. Статус: {result.get('status')}")
            except Exception as exc:
                print(f"Memory Integrity confirm error: {type(exc).__name__}: {exc}")
            return True
        if action in {"seal", "seal confirm"}:
            return self._cmd_memory_seal(confirm=action == "seal confirm")
        if action == "upgrade confirm":
            try:
                result = self.sym.upgrade_memory_integrity_baseline()
                print(json.dumps(result, ensure_ascii=False, indent=2))
            except Exception as exc:
                print(f"Memory Integrity upgrade error: {type(exc).__name__}: {exc}")
            return True
        print("Usage: memory-integrity status | memory-integrity baseline confirm"
              " | memory-integrity pending | memory-integrity confirm <memory_id>"
              " | memory-integrity seal [confirm] | memory-integrity upgrade confirm")
        return True

    def _cmd_seal(self, arg):
        """Одно слово вместо двух команд memory-integrity: эталон и печать."""
        if (arg or "").strip():
            return self._converse(f"печать {arg}")      # «печать стоит в паспорте» — разговор
        state = self.sym._memory_integrity_status()
        if state.get("status") != "BASELINE_MISSING":
            sealed = (state.get("seal") or {}).get("status")
            return self._cmd_memory_seal(confirm=sealed == "UNSEALED")
        print("Печать запоминает отпечаток каждой записи. Если кто-то поменяет память в обход меня,")
        print("я скажу об этом при запуске и не буду отвечать по изменённым записям.")
        answer = self._ask_owner("Запечатать память такой, какая она сейчас? (да / нет)")
        if str(answer).strip().lower() not in ("да", "д", "yes"):
            print("Не запечатано. Ничего не изменено."); return True
        try:
            self.sym.create_memory_integrity_baseline()
        except Exception as exc:
            print(f"Не удалось: {type(exc).__name__}: {exc}"); return True
        return self._cmd_memory_seal(confirm=True)

    def _cmd_memory_seal(self, confirm):
        state = self.sym._memory_integrity_status()
        seal = state.get("seal") or {}
        if not confirm:
            labels = {
                "SEALED": "запечатана ключом SIS ✓",
                "UNSEALED": "не запечатана — отпечатки защищены только хеш-цепочкой без ключа",
                "BROKEN": "печать НАРУШЕНА",
                "MISSING": "печать УДАЛЕНА",
                "UNAVAILABLE": "печать не проверена: SIS недоступен",
            }
            print("Память: " + labels.get(seal.get("status"), str(state.get("status"))))
            for problem in seal.get("problems") or []:
                print(f"  - {problem}")
            if seal.get("status") == "UNSEALED":
                print("Запечатать: memory-integrity seal confirm")
            return True
        allow_broken = False
        if seal.get("status") in ("BROKEN", "MISSING") or state.get("forged"):
            forged = state.get("forged") or []
            print("Печать нарушена:")
            for problem in seal.get("problems") or []:
                print(f"  - {problem}")
            for memory_id in forged:
                record = self.sym.memory.get_by_id(memory_id)
                text = str(record.text)[:80] if record is not None else "(записи нет)"
                print(f"  {memory_id}: {text}")
            answer = self._ask_owner(
                "Запечатать заново всё как есть? Подделанные записи станут доверенными. (да / нет)"
            )
            if str(answer).strip().lower() not in ("да", "д", "yes"):
                print("Не запечатано. Ничего не изменено.")
                return True
            allow_broken = True
        try:
            result = self.sym.seal_memory_integrity(allow_broken=allow_broken)
        except Exception as exc:
            print(f"Не удалось запечатать: {type(exc).__name__}: {exc}")
            return True
        print(f"Память запечатана ключом SIS (записей в эталоне: {result['sealed_records']}, "
              f"строк журнала: {result['sealed_ledger_lines']}).")
        print("Подделку отпечатков без ключа Сим теперь заметит. Статус: "
              + str(self.sym.memory_integrity_status.get("status")))
        return True

    _heard_shown = 0

    def _show_heard(self):
        """Сказать о новом услышанном один раз; решает владелец."""
        listener = getattr(self.sym, "listener", None)
        heard = listener.heard() if hasattr(listener, "heard") else []
        fresh = [item for item in heard if item[0] > self._heard_shown]
        if fresh:
            self._heard_shown = fresh[-1][0]
            print(f"[слушание] похоже на важное: {len(fresh)}. Посмотреть: listen услышанное")

    def _show_rule_alerts(self):
        pop = getattr(self.sym, "pop_rule_alerts", None)
        if pop is None:
            return
        for alert in pop():
            print(f"[правила] {alert['text']}")

    def _show_immunity_alerts(self):
        from core.adaptive_immunity import seen_before
        worker = getattr(self.sym, "immunity_worker", None)
        if worker is None:
            return
        for alert in worker.pop_alerts():
            if alert.get("reason") == "attack":
                print(f"[иммунитет] Атака: {alert['what']}.")
                if alert.get("before"):
                    print(f"  {seen_before(alert['before'])}")
                print("  Верная тревога или ложная, решаешь ты: immunity атаки")
                continue
            drill = alert.get("sandbox")
            if drill:
                if drill.get("error"):
                    print(f"[иммунитет] Полигон не выполнился ({drill['error']}). Проверь: pgi полигон")
                else:
                    print("[иммунитет] Полигон: защита стала хуже, чем в прошлый раз:")
                    for item in drill.get("worse", []):
                        print(f"  - {item['sid']}: {item['status']}")
                    print("  Подробности: pgi полигон, pgi учения")
                    print("  Риск приемлемым объявляешь только ты: pgi риск принять <ID> <причина>")
                if alert.get("reason") == "sandbox":
                    continue
            if alert.get("integration"):
                from pgi.contracts.integration_chain import explain
                print("[иммунитет] Нарушен стык компонентов:")
                for key in alert["integration"]:
                    print(f"  - {explain(key)}")
                print("  Подробности: pgi стыки")
                if alert.get("reason") == "integration":
                    continue
            if alert.get("pgi"):
                from collections import Counter
                from pgi.contracts.integration_chain import EXPLAIN_RU
                print("[иммунитет] PGI нашёл, что части Сима расходятся:")
                for reason, count in Counter(key.rpartition("|")[2] for key in alert["pgi"]).items():
                    print(f"  - {EXPLAIN_RU.get(reason, reason)}" + (f" ({count})" if count > 1 else ""))
                print("  Подробности: pgi все")
                if alert.get("reason") == "pgi":
                    continue
            if alert.get("check_failed"):
                print("[иммунитет] Проверка не выполнилась, поэтому ничего не доказывает:")
                for what in alert["check_failed"]:
                    print(f"  - {what}")
                if alert.get("reason") == "check_failed":
                    continue
            if alert.get("sar"):
                print(f"[SAR, режим тени] Стало хуже: {alert['sar'].get('operational_state')}, "
                      f"шлюз {alert['sar'].get('decision_gate')}. Подробности: immunity sar")
                if alert.get("reason") == "sar":
                    continue
            if alert.get("evidence_delivery"):
                print(f"[иммунитет] Доставка доказательств остановлена ({alert['evidence_delivery']}): "
                      "событие не пропущено и ждёт. Подробности: immunity delivery")
                if alert.get("reason") == "evidence_delivery":
                    continue
            print(f"[иммунитет] ВНИМАНИЕ: {alert.get('reason')} "
                  f"(кандидатов: {alert.get('candidate_count')}, "
                  f"сбоев целостности: {alert.get('integrity_fail')}). "
                  "Подробности: immunity scan, status")

    def _cmd_immunity(self, arg):
        action = arg.strip().lower()
        if action == "auto" or action == "auto status":
            print(json.dumps(self.sym.immunity_worker.status(), ensure_ascii=False, indent=2))
            return True
        if action == "auto on":
            self.sym.immunity_worker.start()
            print("Автономный иммунитет включён.")
            return True
        if action == "auto off":
            stopped = self.sym.immunity_worker.stop()
            print("Автономный иммунитет выключен." if stopped else "Не удалось остановить, повтори.")
            return True
        if action == "pgi":
            result = self.sym.record_pgi_findings()
            print(f"[иммунитет] Находки PGI записаны как подозрения: {result.get('recorded', 0)}"
                  + (f" ({result['reason']})" if result.get("reason") else ""))
            return True
        if action == "drill":
            return self._cmd_immunity_drill()
        if action in ("delivery", "доставка"):
            return self._cmd_immunity_delivery()
        if action == "sar":
            return self._cmd_immunity_sar()
        if action.split(" ", 1)[0] in ("attacks", "атаки"):
            return self._cmd_immunity_attacks(action.split()[1:])
        if action in ("suspicions", "подозрения"):
            return self._cmd_immunity_suspicions()
        if action == "p2p":
            return self._cmd_immunity_p2p()
        if action.split(" ", 1)[0] in ("heal", "лечение"):
            return self._cmd_immunity_heal(arg.strip().split()[1:])
        if action.split(" ", 1)[0] in ("mutate", "мутации"):
            return self._cmd_immunity_mutate(arg.strip().split()[1:])
        if action != "scan":
            print("Usage: immunity scan | immunity auto [on|off] | immunity pgi | immunity drill | "
                  "immunity delivery | immunity sar | immunity атаки | immunity подозрения | "
                  "immunity p2p | immunity mutate [N] [модуль…] | immunity mutate повтор | "
                  "immunity heal [N | список | показать <id> | применить <id> | отклонить <id>]")
            return True
        print(json.dumps(
            self.sym.run_immunity_scan(),
            ensure_ascii=False,
            indent=2,
        ))
        return True

    def _cmd_immunity_delivery(self):
        """Доставка доказательств: догнать по курсору и показать, где она сейчас."""
        status = self.sym.evidence_catch_up()
        state = status.get("delivery_state")
        explain = {
            "HEALTHY": "все события журнала доставлены в иммунную память и SIS",
            "BACKLOG": "доставка идёт частями: остаток догонится следующим проходом",
            "BLOCKED": "доставка встала на одном событии; оно не пропущено и ждёт",
            "CURSOR_INVALID": "курсор не совпадает с журналом; доставка остановлена, нужен разбор",
            "WAITING_FOR_SINKS": "иммунная память или SIS выключены; доставка ждёт их",
            "DISABLED": "курсор доставки не создан",
        }.get(state, "")
        print(f"[иммунитет] Доставка доказательств: {state} — {explain}")
        if status.get("pending_event_count") is not None:
            print(f"  Подтверждено событий: {status.get('last_acked_ordinal')}, "
                  f"ждут доставки: {status.get('pending_event_count')}")
        failure = status.get("last_failure")
        if failure:
            print(f"  Где встала: событие №{failure.get('ordinal', '?')} {failure.get('event_type', '')} "
                  f"этап {failure.get('stage')}: {failure.get('error_type')}: {failure.get('error')}")
        if status.get("waiting_for"):
            print("  Ждёт: " + ", ".join(status["waiting_for"]))
        return True

    # Кто заподозрил: вид записи в иммунной памяти → как это назвать владельцу.
    SUSPICION_RU = (
        ("immune.drill.finding", "учения"), ("immune.pgi.finding", "PGI: части Сима расходятся"),
        ("immune.law.deviation", "Закон"), ("immune.mutation_drill.finding", "поломка, которую не заметят тесты"),
        ("immune.scan.", "просмотр кода"),
    )

    # Что ищет просмотр кода. В иммунной памяти стоит имя правила, владельцу нужен смысл.
    SCAN_RU = {
        "PY-OPTIONAL-SECURITY-BOOTSTRAP-IMPORT": "Сим может запуститься без охраны запуска",
        "PY-P2P-OPTIONAL-STARTUP-GUARD": "сеть может запуститься без проверки безопасности",
        "PY-COARSE-BODY-AUTHORIZATION": "на все действия с телом одно общее разрешение",
        "PY-CANDIDATE-EXECUTION-NOT-OPT-IN": "код-кандидат может выполниться без твоего «да»",
        "PY-HARDCODED-CREDENTIAL-CANDIDATE": "похоже на пароль или ключ прямо в коде",
        "PY-DYNAMIC-CODE-EXECUTION": "код собирается и выполняется на ходу",
        "PY-OS-SHELL-COMMAND": "команда уходит прямо в систему",
        "PY-SUBPROCESS-SHELL-TRUE": "команда уходит прямо в систему",
        "PY-UNSAFE-DESERIALIZATION": "загрузка данных может выполнить чужой код",
        "PY-YAML-LOAD-REVIEW": "загрузка данных может выполнить чужой код",
        "PY-HTTP-TLS-VERIFY-DISABLED": "сайт на той стороне не проверяется",
        "PY-TLS-CERTIFICATE-VERIFICATION-DISABLED": "сайт на той стороне не проверяется",
        "PY-WEAK-HASH-ALGORITHM": "слабый отпечаток, его можно подделать",
        "PY-INSECURE-TEMPFILE-NAME": "имя временного файла можно угадать",
    }

    def _suspicion_ru(self, summary):
        rule, _, path = summary.removeprefix("Unconfirmed scan candidate: ").partition(" in ")
        return f"{self.SCAN_RU[rule]}: {path}" if rule in self.SCAN_RU else summary

    def _cmd_immunity_suspicions(self):
        """Что иммунная память подозревает сейчас и сколько подозрений уже снято проверкой."""
        memory, sis = self.sym.immune_memory, self.sym.sis_integrity
        if memory is None or sis is None:
            print("[иммунитет] Иммунная память или SIS не работает. Подробности: status")
            return True
        from core.sss.immune_memory import Suspicions
        waiting = Suspicions(memory, sis).open()
        closed = sum(item["evidence_kind"] == "conclusion" for item in memory.list_evidence())
        print(f"[иммунитет] Подозрений открыто: {len(waiting)}, снято проверкой: {closed}")
        print("  Подозрение — не доказанная беда. Снимает его только та проверка, которая его нашла.")
        for prefix, title in self.SUSPICION_RU:
            items = [item for item in waiting.values() if item["source_event_type"].startswith(prefix)]
            if items:
                print(f"  {title}: {len(items)}")
                for item in items[:5]:
                    print(f"    - {short_time(item['observed_at'])}  {self._suspicion_ru(item['summary'])[:110]}")
                if len(items) > 5:
                    print(f"    ... и ещё {len(items) - 5}")
        return True

    def _cmd_immunity_attacks(self, words):
        """Узнанные атаки. Номер не меняется после решения по соседней."""
        from core.adaptive_immunity import THRESHOLDS, seen_before, what_happened
        learner = getattr(self.sym, "adaptive_immunity", None)
        if learner is None:
            print("[иммунитет] Приобретённый иммунитет не работает. Подробности: status")
            return True
        known = dict(enumerate(learner.proposals(status=None).items(), 1))
        waiting = {number: item for number, item in known.items() if item[1]["status"] == "pending"}
        if not waiting:
            print("[иммунитет] Атак, которые ждут твоего решения, нет.")
            return True
        verdicts = {"верно": True, "верная": True, "ложная": False, "ложно": False}
        if len(words) == 2 and words[0].isdecimal() and int(words[0]) in waiting and words[1] in verdicts:
            (pid, item), confirmed = waiting[int(words[0])], verdicts[words[1]]
            learner.decide(pid, confirmed=confirmed)
            then = "О таком скажу каждый раз." if item["pattern"] not in THRESHOLDS else \
                "Такое буду замечать раньше." if confirmed else "К такому буду вдвое спокойнее."
            print(f"[иммунитет] Записал: тревога {'верная' if confirmed else 'ложная'}. {then}")
            return True
        print(f"[иммунитет] Ждут твоего решения: {len(waiting)}")
        for number, (pid, item) in waiting.items():
            again = f", ещё раз: {item['repeats']}" if item.get("repeats") else ""
            print(f"  {number}. {short_time(item['proposed_at'])} — {what_happened(item)}{again}")
            before = seen_before(self.sym.attack_history({**item, "id": pid}))
            if before:
                print(f"     {before}")
            print(f"     {item['advice']}")
        first = next(iter(waiting))
        print(f"  Решить: immunity атаки {first} верно | immunity атаки {first} ложная")
        return True

    def _cmd_immunity_sar(self):
        """SAR в режиме тени: что видит система о своей устойчивости."""
        from core.sss.sar_shadow import owner_summary
        for line in owner_summary(self.sym.sar_evaluate()):
            print(line)
        return True

    def _cmd_immunity_mutate(self, words):
        rerun = bool(words) and words[0].lower() in ("повтор", "rerun")
        count, modules = 20, []
        for w in ([] if rerun else words):
            if w.isdecimal():
                count = max(1, min(int(w), 500))
            else:
                modules.append(w)
        project = Path(_core.__file__).resolve().parent
        missing = [m for m in modules if not (project / m.rstrip("/")).exists()]
        if missing:
            print(f"[иммунитет] Нет таких файлов или папок: {', '.join(missing)} "
                  "(пример: core/economy.py, pgi)")
            return True
        print("[иммунитет] Мутационные учения: Сим портит КОПИЮ своего кода и смотрит,")
        print("  заметят ли тесты. Живой код не трогается, ничего не чинится.")
        if rerun:
            print("  Режим «повтор»: только поломки, которые тесты пропустили в прошлый раз.")
        else:
            where = ", ".join(modules) if modules else "защитные модули"
            print(f"  Мутаций: {count}, где: {where}. Первый запуск дольше — Сим учится,")
            print("  какой тест какую строку проверяет (на телефоне это может занять 15–30 минут).")
        answer = self._ask_owner("Запустить? (да / нет)")
        if str(answer).strip().lower() not in ("да", "д", "yes"):
            print("  Отменено."); return True
        try:
            report = self.sym.run_mutation_drill(modules=modules or None, count=count, rerun=rerun,
                                                 log=lambda m: print("  " + m, flush=True))
        except Exception as exc:
            print(f"[иммунитет] Учения не выполнены: {type(exc).__name__}: {exc}")
            return True
        if report.get("status") == "NOTHING_TO_RERUN":
            print("  Повторять нечего: в прошлых учениях тесты заметили всё (или учений ещё не было).")
            return True
        if report.get("test_map_mode") == "imports":
            print("  Грубый режим (нет coverage). Точнее: pip install coverage")
        score, prev = report.get("score"), report.get("previous_score")
        trend = ""
        if score is not None and prev is not None and not report.get("rerun"):
            trend = f" (в прошлый раз {prev}%)"
        print(f"  Тесты заметили {report.get('killed', 0)} из "
              f"{report.get('killed', 0) + report.get('survived', 0)} поломок: "
              f"{score if score is not None else '—'}%{trend}")
        if report.get("points_uncovered"):
            total = report["points_uncovered"] + report.get("points_covered", 0)
            print(f"  Строк без единого теста среди мест для поломки: "
                  f"{report['points_uncovered']} из {total}")
        skipped = sum(r["status"] == "skip" for r in report.get("results", []))
        if skipped:
            print(f"  Пропущено {skipped}: код в этом месте изменился с прошлых учений")
        missed = [f for f in report.get("findings", []) if f["rule_id"] == "RULE-TESTS-MISS-MUTATION"]
        if missed:
            print("  Тесты НЕ заметили (подозрения; часть может быть безвредна):")
            for f in missed[:12]:
                print(f"    - {f['module']}:{f['line']}  {f['change']}   | {f['source_line'][:70]}")
            if len(missed) > 12:
                print(f"    ... и ещё {len(missed) - 12}")
        if report.get("evidence"):
            print(f"  Записано в иммунную память и SIS: {report['evidence']['findings_recorded']}")
        print(f"  Отчёт: {report.get('report_path')}")
        return True

    HEAL_STATUS_RU = {"ready": "готов, ждёт тебя", "failed": "не получился", "applied": "применён",
                      "rejected": "отклонён", "rolled_back": "откатан"}

    def _cmd_immunity_heal(self, words):
        sub = words[0].lower() if words else ""
        cid = words[1] if len(words) > 1 else ""
        try:
            lab = self.sym._heal_lab()
            if sub in ("список", "list"):
                items = lab.candidates()
                if not items:
                    print("[лечение] Кандидатов нет. Сначала: immunity mutate, потом immunity heal")
                for c in items:
                    f = c["finding"]
                    print(f"  {c['id']}  {f['module']}:{f['line']}  — {self.HEAL_STATUS_RU.get(c['status'], c['status'])}"
                          f" (попыток: {len(c['attempts'])})")
                return True
            if sub in ("показать", "show"):
                c = lab.get(cid)
                f = c["finding"]
                print(f"[лечение] {c['id']} для {f['module']}:{f['line']}  | {f['source_line'][:80]}")
                print(f"  Дыра: «{f['point']['old'].strip()}» → «{f['point']['new'].strip()}» тесты не замечали")
                print(f"  Статус: {self.HEAL_STATUS_RU.get(c['status'], c['status'])}, модель: {c.get('model')}")
                print(f"  Стены клетки: {', '.join(c.get('walls') or []) or 'неизвестно'}")
                for a in c["attempts"]:
                    print(f"  попытка {a['attempt']}: {a['stage']} — {a['detail'].splitlines()[0][:90]}")
                print("--- тест ---")
                print(c["code"])
                return True
            if sub in ("применить", "apply"):
                c = lab.get(cid)
                if c["status"] != "ready":
                    print(f"[лечение] {cid}: {self.HEAL_STATUS_RU.get(c['status'], c['status'])} — применять нечего")
                    return True
                print(c["code"])
                answer = self._ask_owner(
                    f"Добавить этот тест в проект (tests/immune/heal_{cid}.py.txt)? Рабочий код Сима "
                    "не меняется. Сим проверит тест ещё раз в чистой копии и всегда будет запускать "
                    "его только в клетке. (да / нет)")
                if str(answer).strip().lower() not in ("да", "д", "yes"):
                    print("Не применено."); return True
                data = self.sym.heal_apply(cid)
                print(f"[лечение] Применён и проверен: {data['applied_path']}")
                print("  Закрепи в git, когда будешь готов: git add tests/immune && git commit")
                print("  Проверить, закрылась ли дыра: immunity mutate повтор")
                return True
            if sub in ("отклонить", "reject"):
                lab.reject(cid)
                print(f"[лечение] {cid} отклонён."); return True
            if sub and not sub.isdecimal():
                print("Usage: immunity heal [N] | список | показать <id> | применить <id> | отклонить <id>")
                return True
        except Exception as exc:
            print(f"[лечение] {exc}")
            return True

        count = int(sub) if sub.isdecimal() else 3
        open_items = self.sym.heal_open_findings()
        if not open_items:
            print("[лечение] Лечить нечего: нет пропущенных поломок без кандидата. Сначала: immunity mutate")
            return True
        if getattr(self.sym, "llm_provider", None) is None:
            print("[лечение] Нужна модель: llm on <url> <model>. Чем сильнее модель, тем лучше тесты.")
            return True
        count = max(1, min(count, len(open_items)))
        print(f"[лечение] Сим попросит LLM написать тесты для {count} дыр из {len(open_items)}.")
        print("  Каждый тест проверяется в одноразовой копии: проходит на настоящем коде и ловит")
        print("  поломку. Если нет — Сим отправит модели ошибку и попробует ещё (до 3 раз).")
        print("  Код модели работает в клетке: без сети, без команд и без твоих файлов.")
        answer = self._ask_owner("Начать? (да / нет)")
        if str(answer).strip().lower() not in ("да", "д", "yes"):
            print("  Отменено."); return True
        try:
            done = self.sym.heal_prepare(count=count, log=lambda m: print(m, flush=True))
        except Exception as exc:
            print(f"[лечение] {exc}"); return True
        for c in done:
            tried = dict.fromkeys(what for a in c["attempts"] for what in a.get("refused", []))
            if tried:
                print(f"  ⚠ Код модели для {c['finding']['module']}:{c['finding']['line']} сам лез за границу, "
                      f"клетка не пустила: {'; '.join(tried)[:200]}")
        ready = [c for c in done if c["status"] == "ready"]
        print(f"[лечение] Готово кандидатов: {len(ready)} из {len(done)}.")
        for c in ready:
            print(f"  {c['id']}  {c['finding']['module']}:{c['finding']['line']} — посмотреть: "
                  f"immunity heal показать {c['id']}")
        return True

    def _cmd_immunity_p2p(self):
        print("[иммунитет] P2P-полигон: Сим атакует временную копию своей сети.")
        print("  Одноразовые ключи (не твои), только 127.0.0.1, маяки в сеть не рассылаются.")
        print("  Займёт около минуты.")
        if str(self._ask_owner("Запустить? Напиши «да»")).strip().lower() != "да":
            print("  Отменено.")
            return True
        try:
            report = self.sym.run_p2p_drill()
        except Exception as exc:
            print(f"[иммунитет] P2P-полигон не выполнен: {type(exc).__name__}: {exc}")
            return True
        if report.get("status") == "UNKNOWN":
            print(f"  Проверка невозможна: {report.get('reason')}")
            return True
        effects = sum(int(s.get("effects", 0) or 0) for s in report.get("scenarios") or [])
        print(f"  Сценариев: {len(report.get('scenarios') or [])}, атак, изменивших состояние: {effects}")
        findings = report.get("findings") or []
        print(f"  Находок: {len(findings)} (это подозрения, не доказанные нарушения)")
        rules = {}
        for item in findings:
            rules.setdefault(item["rule_id"], []).append(item)
        for rule, items in sorted(rules.items()):
            print(f"  {rule}: {len(items)}")
            for item in items[:4]:
                print(f"    - {item['scenario']}: {item['detail']}")
            if len(items) > 4:
                print(f"    ... и ещё {len(items) - 4}: " + ", ".join(i["scenario"] for i in items[4:]))
        if report.get("evidence"):
            print(f"  Записано в иммунную память и SIS: {report['evidence']['findings_recorded']}")
        print(f"  Отчёт: {report.get('report_path')}")
        return True

    def _cmd_immunity_drill(self):
        print("[иммунитет] Учебный полигон: Сим ломает КОПИИ своих данных и смотрит, как запускается.")
        print("  Живые данные не трогаются. Займёт несколько минут.")
        if str(self._ask_owner("Запустить? Напиши «да»")).strip().lower() != "да":
            print("  Отменено.")
            return True
        try:
            report = self.sym.run_fault_drill()
        except Exception as exc:
            print(f"[иммунитет] Полигон не выполнен: {type(exc).__name__}: {exc}")
            return True
        print(f"  Файлов: {report.get('files')}, сценариев: {report.get('cases')}")
        findings = report.get("findings") or []
        print(f"  Находок: {len(findings)} (это подозрения, не доказанные нарушения)")
        rules = {}
        for item in findings:
            rules.setdefault(item["rule_id"], []).append(item)
        for rule, items in sorted(rules.items()):
            print(f"  {rule}: {len(items)}")
            for item in items[:6]:
                where = f"{item['file']} ({item['fault']})" if item.get("file") else "без поломки"
                print(f"    - {where}: {item['detail']}")
            if len(items) > 6:
                print(f"    ... и ещё {len(items) - 6}")
        if report.get("evidence"):
            print(f"  Записано в иммунную память и SIS: {report['evidence']['findings_recorded']}")
        print(f"  Отчёт: {report.get('report_path')}")
        return True

    def _cmd_say(self, arg):
        if not arg: print("Usage: say <text>"); return True
        result = self.sym.converse(arg)
        links = result["links"]
        print(); print(result["response"])
        if links and links[0]["strength"] >= 0.5:
            top = links[0]
            print(f"\n  [связь: «{top['with'].text[:50]}», "
                  f"общее: {', '.join(top['common'][:3])}]")
        if result.get("model_note"): print(f"\n  [{result['model_note']}]")
        print(f"\n  [источник: {result['source']}]"); print(); return True

    def _cmd_remember(self, arg):
        if not arg: print("Usage: remember <text>"); return True
        print(f"Memory: {self.sym.remember(arg, kind='general', importance=6)}")
        return True

    def _cmd_memory(self, arg):
        self.show_memory(arg)
        return True

    def _cmd_recall(self, arg):
        print(); print(self.sym.memory.recall_identity()); print(); return True

    def _cmd_pattern(self, arg):
        p = self.sym.mind.notice_words()
        if p:
            print("\nПовторяющееся:")
            for w, c in p: print(f"  • «{w}» — {c}")
        else: print("Пока нет паттернов.")
        print(); return True

    def _cmd_emotions(self, arg):
        e = self.sym.mind.notice_emotions()
        if e:
            print("\nЭмоции:")
            for n, c in e: print(f"  • {n} — {c}")
        else: print("Пока не вижу эмоций.")
        print(); return True

    def _cmd_feelings(self, arg):
        """CD-09: что Сим понимает о чувствах владельца; пульс из файла; «забыть»."""
        engine = self.sym.mind.empathy
        if engine is None:
            print("Понимание чувств недоступно."); return True
        raw = arg.strip()
        sub, _, rest = raw.partition(" ")
        sub = sub.lower()
        if sub in ("", "status", "статус"):
            named = engine.summary()
            print()
            if named:
                print("Что ты сам называл в последних сообщениях: "
                      + ", ".join(f"{label} ({count})" for label, count in named))
            else:
                print("В последних сообщениях ты не называл своих чувств.")
            signals = engine.signals()
            if signals:
                print("Что я замечаю: " + "; ".join(sig.text for sig in signals) + ".")
            else:
                print("Ничего необычного по сравнению с твоими обычными днями.")
            heart = engine.heart_days()
            if heart:
                print(f"Пульс: сводка за {len(heart)} дн. (только пульс в покое и медиана за день).")
            else:
                print("Пульс: данных нет. Добавить — «чувства пульс <файл.csv>».")
            print("Всё это хранится только на этом устройстве. Стереть — «чувства забыть».")
            print(); return True
        if sub in ("пульс", "pulse"):
            if not rest:
                print("чувства пульс <файл.csv> — CSV с колонками времени и пульса "
                      "(time/date/время и bpm/heart_rate/пульс)."); return True
            path = Path(rest).expanduser()
            if not path.is_file():
                print(f"Файл не найден: {path}"); return True
            answer = self._ask_owner(
                "Это данные о здоровье. Я сохраню только сводку по дням и только на этом "
                "устройстве. Сохранить? (да / нет)")
            if str(answer).strip().lower() not in ("да", "yes", "y"):
                print("Ничего не сохранил."); return True
            try:
                days = engine.import_heart(path.read_text(encoding="utf-8", errors="replace"))
            except ValueError as exc:
                print(f"Не получилось: {exc}"); return True
            print(f"Сохранил сводку пульса за {len(days)} дн. Сырые точки не храню."); return True
        if sub in ("забыть", "forget"):
            answer = self._ask_owner("Стереть всё, что я понял о твоих чувствах и пульсе? (да / нет)")
            if str(answer).strip().lower() not in ("да", "yes", "y"):
                print("Ничего не стёр."); return True
            engine.forget()
            print("Стёр. Твои слова в памяти остались — их убирает «обо мне забыть» и память."); return True
        print("чувства | чувства пульс <файл.csv> | чувства забыть"); return True

    def _cmd_today(self, arg):
        ms = self.sym.memory.memories_today()
        if ms:
            print(f"\nСегодня ({len(ms)}):")
            for m in ms:
                who = "Сим: " if (getattr(m, "source", "") or "") == "symbiont" else ""
                flat = " ".join(str(m.text or "").split())
                if len(flat) > 70:
                    flat = flat[:70].rstrip(" .,;:") + "…"
                print(f"  • ({human_ago(seconds_ago(m.created_at))}) {who}{flat}")
        else: print("Сегодня пусто.")
        print(); return True

    def _cmd_links(self, arg):
        if not arg: print("Usage: links <word>"); return True
        found = self.sym.memory.search(arg, limit=5)
        if not found: print(f"Не помню «{arg}»."); return True
        print(f"\nСвязи «{arg}»:")
        for m in found[:3]:
            print(f"  • «{m.text[:60]}»")
            for l in self.sym.memory.links_of(m.memory_id)[:2]:
                print(f"      → {l['kind']} ({l['strength']:.2f})")
        print(); return True

    def _cmd_night(self, arg):
        print()
        print(self.sym.night_worker.run())
        print()
        return True

    def _cmd_morning(self, arg):
        rep = self.sym.memory.last_night_report()
        if rep: print(f"\nПока ты спал ({rep['report_date']}):"); print(rep["text"])
        else: print("Пусто. Запусти: night")
        print(); return True

    def _cmd_proactive(self, arg):
        a = arg.strip().lower()
        if a in ("on", ""):
            self.sym.mind.set_proactive(True); print("Проактивность включена.\n"); return True
        if a == "off":
            self.sym.mind.set_proactive(False); print("Проактивность выключена.\n"); return True
        if a in ("now", "сейчас"):
            msg = self.sym.mind.think_proactive()
            if msg: print(f"\n[проактивно] {msg}\n")
            else: print("Пока нечего сказать.\n")
            return True
        print("proactive on | off | now"); return True

    def _cmd_listen_ambient(self, arg):
        a = arg.strip().lower()
        word, _, rest = a.partition(" ")
        if word in ("услышанное", "heard"):
            heard = self.sym.listener.heard()
            for number, text in heard:
                print(f"  {number}. {terminal_safe(text)}")
            print("Запомнить: listen запомнить <номер>. Забыть: listen забыть [номер].\n" if heard
                  else "Ничего не жду.\n")
            return True
        if word in ("запомнить", "remember", "забыть", "forget") and (rest.isdecimal() or not rest):
            if word in ("забыть", "forget"):
                print(f"Забыто: {self.sym.listener.forget(int(rest) if rest else None)}.\n"); return True
            text = self.sym.listener.take(int(rest)) if rest else None
            if text is None:
                print("Нет фразы с таким номером: listen услышанное.\n"); return True
            self.sym.remember_heard(text)
            print("Запомнил как услышанное, не как твои слова.\n"); return True
        if word in ("звук", "шум", "sound"):
            from core import hearing
            file = "" if rest.isdecimal() else arg.strip().partition(" ")[2].strip()      # имя файла — как написано, с большими буквами
            if not file and not self.sym.permissions.check("microphone"):
                print("Микрофон закрыт. Открыть: permission allow microphone. Закрыть снова: permission deny microphone\n"); return True
            try:
                samples = hearing.from_wave(file) if file else hearing.record(int(rest or 4))
            except (OSError, EOFError, ValueError) as exc:
                print(f"Не прочитал звук: {terminal_safe(str(exc))}\n"); return True
            if samples is None:
                print("Микрофона не вижу: нужна программа parec или arecord. Можно и файлом: listen звук запись.wav\n"); return True
            sound = self.sym.hear(*samples)
            print("Тихо.\n" if sound.kind == "тихо" else f"Слышу: {sound.text}.\n" if sound.kind else "Звук есть, но какой, не понял.\n")
            return True
        if a in ("on", ""):
            self.sym.permissions.allow("ambient_listen"); self.sym.listener.start()
            print("Слушание включено. Услышанное держу только в оперативной памяти; запомню, если скажешь.")
            print("Настоящий микрофон к слушанию пока не подключён; разово: «услышь».\n"); return True
        if a == "off":
            self.sym.listener.stop(); self.sym.permissions.deny("ambient_listen")
            print("Слушание выключено.\n"); return True
        print("listen on | off | звук [секунд или файл.wav] | услышанное | запомнить <номер> | забыть [номер]"); return True

    def _cmd_llm(self, arg):
        a = arg.strip().lower()
        if not a or a == "status":
            print(json.dumps(self.sym.llm_status(), ensure_ascii=False, indent=2)); return True
        if a.startswith("on"):
            parts = arg.split()
            key_env = ""
            for part in parts[1:]:
                if part.lower().startswith(("ключ=", "key=")):
                    key_env = part.split("=", 1)[1].strip()
            parts = [x for x in parts if not x.lower().startswith(("ключ=", "key="))]
            url = parts[1] if len(parts) > 1 else DEFAULT_LLM_URL
            model = parts[2] if len(parts) > 2 else DEFAULT_LLM_MODEL
            ok, msg = self.sym.llm_enable(url=url, model=model, api_key_env=key_env)
            print(msg); return True
        if a.split(" ", 1)[0] in ("настройка", "config"):
            parts = arg.split()
            if len(parts) == 1:
                if self.sym.llm_provider is None:
                    print("LLM не подключён."); return True
                print(json.dumps(self.sym._llm_settings(), ensure_ascii=False, indent=2)); return True
            if len(parts) != 3 or parts[1].lower() not in ("max_tokens", "temperature", "думать"):
                print("llm настройка [max_tokens <число> | temperature <число> | думать да/нет]"); return True
            try:
                if parts[1].lower() == "думать":
                    if parts[2].lower() not in ("да", "нет"): raise ValueError("думать да или думать нет")
                    settings = self.sym.llm_configure(thinking=parts[2].lower() == "да")
                elif parts[1].lower() == "max_tokens":
                    settings = self.sym.llm_configure(max_tokens=int(parts[2]))
                else:
                    settings = self.sym.llm_configure(temperature=float(parts[2].replace(",", ".")))
            except ValueError as exc:
                print(f"[llm] {exc}"); return True
            print(json.dumps(settings, ensure_ascii=False, indent=2)); return True
        if a == "off": self.sym.llm_disable(); print("LLM отключён."); return True
        if a == "models":
            if self.sym.llm_provider is None: print("LLM не подключён."); return True
            m = self.sym.guarded_llm().list_models(); print("Модели:", m if m else "(нет)"); return True
        print("llm [status | on <url> <model> [ключ=ПЕРЕМЕННАЯ] | off | models | "
              "настройка [max_tokens N | temperature T | думать да/нет]]\n"
              "Подумать дольше над одним вопросом: начни его со слова «Подумай»."); return True

    def _cmd_name(self, arg):
        if not arg: print(f"Имя: {self.sym.profile.name()}"); return True
        try: print(f"Имя: {self.sym.profile.set_name(arg)}")
        except Exception as e: print(f"[error] {e}")
        return True

    def _cmd_alias(self, arg):
        if not arg: print(f"Алиасы: {', '.join(self.sym.profile.aliases())}"); return True
        try: print(f"Алиасы: {', '.join(self.sym.profile.add_alias(arg))}")
        except Exception as e: print(f"[error] {e}")
        return True

    def _cmd_style(self, arg):
        if not arg:
            print(f"Стиль: {self.sym.profile.style()}")
            print(f"Доступно: {', '.join(AgentProfile.STYLES.keys())}"); return True
        try: print(f"Стиль: {self.sym.profile.set_style(arg)}")
        except Exception as e: print(f"[error] {e}")
        return True

    def _cmd_role(self, arg):
        if not arg:
            print(f"Роль: {self.sym.profile.role()}")
            print(f"Доступно: {', '.join(AgentProfile.ROLES.keys())}"); return True
        try: print(f"Роль: {self.sym.profile.set_role(arg)}")
        except Exception as e: print(f"[error] {e}")
        return True

    def _cmd_trait(self, arg):
        if not arg:
            t = self.sym.profile.traits()
            if t:
                print("Параметры:")
                for k, v in t.items(): print(f"  • {k}: {int(v*100)}%")
            else: print("Параметров нет.")
            return True
        parts = arg.split()
        if len(parts) >= 2 and parts[0] in ("add", "убрать", "+", "-"):
            try:
                d = float(parts[1])
                if parts[0] in ("убрать", "-"): d = -d
                name = parts[2] if len(parts) > 2 else "острота"
                print(f"{name}: {int(self.sym.profile.adjust_trait(name, d)*100)}%")
            except Exception as e: print(f"[error] {e}")
            return True
        if len(parts) >= 2:
            try: print(f"{parts[0]}: {int(self.sym.profile.set_trait(parts[0], parts[1])*100)}%")
            except Exception as e: print(f"[error] {e}")
            return True
        print("trait <name> <0-100> | trait add <N> <name>"); return True

    def _cmd_restore(self, arg):
        if not arg: print("Usage: restore <12 слов>"); return True
        if self.sym.identity.restore_from_phrase(arg):
            print("Восстановлено. Перезапусти Symbiont."); return True
        print("Неверная фраза."); return True

    def _cmd_body(self, arg):
        if not arg:
            b = self.sym.bodies.list()
            batt = self.sym.bodies.battery()
            battery_text = f"{batt:.0f}%" if batt is not None else "доступ закрыт"
            print(f"Активное: {self.sym.bodies.active()} | Батарея: {battery_text}")
            for k, v in b.items(): print(f"  • {k} [{v.get('status')}]")
            return True
        parts = arg.split()
        if len(parts) >= 2 and parts[0] == "register":
            try:
                self.sym.bodies.register(parts[1])
                print(f"Зарегистрировано: {parts[1]}")
            except PermissionError as exc:
                print(f"[DENIED] {exc}")
            return True
        if len(parts) >= 2 and parts[0] == "battery":
            try:
                lvl = float(parts[1]); self.sym.bodies.set_battery(lvl)
                batt = self.sym.bodies.battery()
                battery_text = f"{batt:.0f}%" if batt is not None else "доступ закрыт"
                print(f"Батарея: {battery_text}"); return True
            except Exception as e: print(f"[error] {e}"); return True
        try:
            if self.sym.bodies.set_active(arg): print(f"Активное тело: {arg}")
            else: print("Неизвестное тело.")
        except PermissionError as exc:
            print(f"[DENIED] {exc}")
        return True

    def _cmd_network(self, arg):
        """Сеть P2P: старт только через ту же проверку безопасности, что и при запуске."""
        p2p = getattr(self.sym, "p2p", None)
        if p2p is None:
            print("[P2P] сеть недоступна в этой сборке."); return True
        sub = (arg or "").strip().lower()
        if sub in ("старт", "start", "запустить"):
            if getattr(p2p, "running", False):
                print("[P2P] сеть уже работает."); return True
            if p2p.start():
                print("[P2P] сеть запущена. Доверие — только устройствам с подтверждённой привязкой (tsk).")
            else:
                print(self.p2p_denial_text(getattr(p2p, "last_start_denial", None)))
            return True
        if sub in ("стоп", "stop", "остановить"):
            if not getattr(p2p, "running", False):
                print("[P2P] сеть и так остановлена."); return True
            p2p.stop()
            print("[P2P] сеть остановлена.")
            return True
        if sub:
            print("Usage: сеть | сеть старт | сеть стоп"); return True
        if getattr(p2p, "running", False):
            peers = getattr(self.sym, "peers", None)
            count = len(peers.list_all()) if peers is not None else 0
            print(f"[P2P] сеть работает. Известных устройств: {count}.")
        else:
            print(self.p2p_denial_text(getattr(p2p, "last_start_denial", None)))
            print("  Запустить: сеть старт")
        return True

    def _cmd_peers(self, arg):
        ps = self.sym.peers.alive()
        if not ps: print("Пиров нет."); return True
        for p in ps:
            print(f"  • {p.name} [{p.role}] ({p.peer_id[:12]}) "
                  f"{p.address}:{p.tcp_port} [{human_ago(unix_time() - p.last_seen)}]")
        return True

    QUEST_USAGE = """Квесты (этап 2: квест = действия-Work, награда — после проверки):
  квест                                    — список квестов
  квест показать <id>                      — карточка, шаги, результат
  квест <название> | <описание> | <награда> | <пир> [| <ранг>]   — отдать соседу
  квест <название> | <описание>            — свой квест без соседа
  квест шаг <id> <вид> | <текст>           — добавить действие в свой квест
  квест проверить <id>                     — прочитать результат соседа и решить
  квест оплатить <id>                      — повторить выплату за проверенный"""

    def _cmd_quest(self, arg):
        from core.quest_board import QUEST_STATUS_RU
        board = self.sym.quests
        arg = (arg or "").strip()
        if "|" in arg and arg.split(" ", 1)[0].lower() not in ("шаг", "step"):
            parts = [p.strip() for p in arg.split("|")]
            title = parts[0] if len(parts) > 0 else "Квест"
            desc = parts[1] if len(parts) > 1 else ""
            try: reward = float(parts[2]) if len(parts) > 2 else 5.0
            except Exception: reward = 5.0
            rank = parts[4] if len(parts) > 4 else ""
            if len(parts) < 4:
                q = board.create(title, desc, reward, self.sym.identity.id(), rank)
                print(f"Квест создан: {q.quest_id} (свой). Шаги: квест шаг {q.quest_id} <вид> | <текст>")
                return True
            peer_id = parts[3]
            q, result = board.delegate(title, desc, reward, peer_id, rank)
            if q: print(f"Квест {q.quest_id}: {result[:300]}")
            else: print(f"Не удалось: {result}")
            return True
        sub, _, rest = arg.partition(" ")
        sub = sub.lower(); rest = rest.strip()
        try:
            if sub in ("", "список", "list"):
                quests = board.list()
                if not quests:
                    print("Квестов нет."); print(self.QUEST_USAGE); return True
                for q in quests:
                    if q.steps and q.status == "open":
                        board.refresh_local_status(q.quest_id)
                    who = f" → {q.assignee[:12]}" if q.assignee else ""
                    print(f"  {q.quest_id}  «{q.title[:40]}»  {q.reward:g} SYM{who} — "
                          f"{QUEST_STATUS_RU.get(q.status, q.status)}")
                return True
            if sub in ("помощь", "help"):
                print(self.QUEST_USAGE); return True
            if sub in ("показать", "show"):
                q = board.get(rest)
                print(f"{q.quest_id} «{q.title}» — {QUEST_STATUS_RU.get(q.status, q.status)}")
                print(f"  Награда: {q.reward:g} SYM | создан: {q.created_at[:16]}"
                      + (f" | исполнитель: {q.assignee}" if q.assignee else ""))
                if q.description:
                    print(f"  Описание: {q.description[:300]}")
                if q.work_id:
                    print(f"  Действие: работа {q.work_id}")
                if q.steps:
                    steps, verified = board.step_status(q.quest_id)
                    from core.work import STATUS_RU
                    for wid, st in steps:
                        print(f"  шаг {wid}: {STATUS_RU.get(st, st)}")
                    print("  Все шаги проверены." if verified else "  Квест проверен, когда проверены все шаги.")
                text = board.result_text(q.quest_id)
                if text is not None and q.status == "result_ready":
                    print("--- результат соседа ---"); print(self._preview(text.encode("utf-8"), limit=1500))
                return True
            if sub in ("шаг", "step"):
                head, _, text = rest.partition("|")
                words = head.split()
                if len(words) != 2 or not text.strip():
                    print("Usage: квест шаг <id> <вид> | <текст>"); return True
                w = board.add_step(words[0], words[1], text.strip())
                print(f"Шаг добавлен: работа {w['work_id']} ({w['kind']}). Дальше — как с любой работой:")
                print(f"  работа начать {w['work_id']} → результат → проверить")
                return True
            if sub in ("проверить", "verify"):
                q = board.get(rest)
                if q.status != "result_ready":
                    print(f"[квест] Проверять нечего: {QUEST_STATUS_RU.get(q.status, q.status)}"); return True
                seen = q.result_sha256
                text = board.result_text(q.quest_id) or ""
                print(f"Квест «{q.title}» — результат от {q.assignee}:")
                print("--- результат ---"); print(self._preview(text.encode("utf-8"), limit=3000))
                answer = self._ask_owner(
                    f"Результат верный и стоит {q.reward:g} SYM? (да / отклонить / позже)")
                answer = str(answer).strip().lower()
                if answer in ("да", "д", "yes"):
                    q, message = board.verify_result(q.quest_id, confirmed_by_owner=True, seen_sha256=seen)
                    print(f"[квест] {message} — {QUEST_STATUS_RU.get(q.status, q.status)}")
                elif answer in ("отклонить", "нет", "reject"):
                    reason = self._ask_owner("Почему? (коротко)")
                    q = board.reject_result(q.quest_id, "" if str(reason).strip().lower() == "стоп" else reason)
                    print(f"[квест] {QUEST_STATUS_RU.get(q.status, q.status)}")
                else:
                    print("Оставил как есть — награда ждёт в эскроу.")
                return True
            if sub in ("оплатить", "pay"):
                q, message = board.pay(rest)
                print(f"[квест] {message}")
                return True
        except (KeyError, ValueError, PermissionError, RuntimeError, WorkError) as exc:
            print(f"[квест] {exc.args[0] if exc.args else exc}")
            return True
        print(self.QUEST_USAGE); return True

    def _cmd_tools(self, arg):
        print("Инструменты:", ", ".join(self.sym.tools.list_tools())); return True

    def _cmd_tool(self, arg):
        # Unreachable in the previous implementation: `cmd` is the first word of the
        # input and never contains a space, so this branch could not be taken.
        # Kept unregistered on purpose to preserve behaviour (see tests).
        parts = arg.split(maxsplit=1)
        name = parts[0] if parts else ""
        extra = parts[1] if len(parts) > 1 else ""
        if name == "memory_search": res = self.sym.tools.call(name, query=extra)
        elif name == "ask_llm": res = self.sym.tools.call(name, prompt=extra)
        else: res = self.sym.tools.call(name)
        print(json.dumps(res, ensure_ascii=False, indent=2)); return True

    def _cmd_decide(self, arg):
        if "|" not in arg: print("decide <ситуация> | <вариант1> | <вариант2>"); return True
        parts = [p.strip() for p in arg.split("|")]
        sit = parts[0]; opts = parts[1:] if len(parts) > 1 else ["принять", "отклонить"]
        res = self.sym.mind.decide(sit, opts, use_tools=True)
        print(f"→ {res['decision']} | {res['reason']}"); return True

    def _cmd_sync(self, arg):
        snap = self.sym.sync_engine.export_snapshot()
        out = self.sym.root / "sync_export.json"
        atomic_write(out, json.dumps(snap, ensure_ascii=False))
        print(f"Snapshot: {out} ({snap['count']} memories)"); return True

    def _cmd_sync_from(self, arg):
        # Unreachable in the previous implementation: `cmd` is the first word of the
        # input and never contains a space, so this branch could not be taken.
        # Kept unregistered on purpose to preserve behaviour (see tests).
        print("Usage: sync (без аргументов)"); return True

    def _cmd_food(self, arg):
        if self.sym.economy.allocate_food():
            print(f"Еда: +{DEFAULT_FOOD_BUDGET:.2f} {CURRENCY}")
        else: print("Сегодня уже было.")
        return True

    def _cmd_balance(self, arg):
        s = self.sym.economy.snapshot(); print(f"Баланс: {s['balance']} {s['currency']}"); return True

    # ---------------------------------------------------- реальный доход (этап 1)

    def _income_summary_lines(self):
        st = self.sym.income.threshold_status()
        cur, need = st["currency"], st["threshold_cents"]
        today = st["window_end"]
        lines = [
            f"Сегодня: {format_amount(st['per_day'][today], cur)}",
            f"За {st['days']} дн. ({st['window_start']} — {today}): "
            f"{format_amount(st['window_total_cents'], cur)}",
            f"В среднем в день: {format_amount(st['average_cents'], cur)} "
            f"(цель {format_amount(need, cur)})",
        ]
        other = [c for c in self.sym.income.status().get("totals_cents", {}) if c != cur]
        for code in other:
            lines.append(f"Есть доход в {code}: {format_amount(self.sym.income.total(code), code)} — "
                         f"цель считается в {cur}. Сменить: порог <сумма> {code}")
        if st["passed"]:
            lines.append("Порог пройден ✓")
        elif not st["enough_history"]:
            lines.append(f"Порог: мало истории — {st['history_days']} из {st['days']} дн.")
        else:
            short = max(need * st["days"] - st["window_total_cents"], 0)
            lines.append(f"Порог не пройден: не хватает {format_amount(short, cur)} за период")
        return lines

    def _cmd_income(self, arg):
        usage = ("Usage: доход                       — сводка\n"
                 "       доход список                — последние записи\n"
                 "       доход <сумма> <валюта> <номер_платежа> [заметка]\n"
                 "       пример: доход 4,50 USD fiverr-1234 резюме ka→pl")
        parts = (arg or "").split(maxsplit=3)
        if not parts:
            for line in self._income_summary_lines():
                print(line)
            return True
        if parts[0].lower() in ("список", "list"):
            entries = self.sym.income.list_entries()[-10:]
            if not entries:
                print("Записей о доходе пока нет.")
            for e in entries:
                note = f" — {e['note']}" if e["note"] else ""
                print(f"{e['received_on']}  {format_amount(e['amount_cents'], e['currency'])}"
                      f"  [{e['payment_ref']}]{note}")
            return True
        if len(parts) < 3:
            print(usage); return True
        try:
            cents = parse_amount(parts[0])
            currency = parts[1].upper()
            ref = parts[2]
            note = parts[3] if len(parts) > 3 else ""
            label = format_amount(cents, currency)
        except IncomeLedgerError as exc:
            print(f"[доход] {exc}"); print(usage); return True
        answer = self._ask_owner(
            f"Записать доход {label}, платёж «{ref}»? Это реальные деньги, "
            f"которые ты уже получил. (да / нет)")
        if answer.strip().lower() not in ("да", "yes", "y", "д"):
            print("Не записано."); return True
        try:
            entry = self.sym.income.record_income(
                cents, currency, ref, confirmed_by_owner=True, note=note)
        except IncomeLedgerError as exc:
            print(f"[доход] {exc}"); return True
        print(f"Записано: {format_amount(entry['amount_cents'], entry['currency'])} "
              f"за {entry['received_on']}")
        for line in self._income_summary_lines():
            print(line)
        return True

    def _cmd_threshold(self, arg):
        parts = (arg or "").split()
        if not parts:
            for line in self._income_summary_lines():
                print(line)
            st = self.sym.income.threshold_status()
            print(f"Дней с доходом не ниже цели: {st['days_meeting_threshold']} из {st['days']}")
            return True
        if len(parts) not in (2, 3):
            print("Usage: порог | порог <сумма> <валюта> [дней]   (пример: порог 16 PLN 14)")
            return True
        try:
            days = int(parts[2]) if len(parts) == 3 else 14
            new = self.sym.income.set_threshold(parse_amount(parts[0]), parts[1], days)
        except (IncomeLedgerError, ValueError) as exc:
            print(f"[порог] {exc}"); return True
        print(f"Цель: {format_amount(new['cents'], new['currency'])} в день, "
              f"в среднем за {new['days']} дн.")
        return True

    # ---------------------------------------------------- работа (Work, этап 1)

    WORK_USAGE = """Работа — заказы с твоей проверкой (режим with_owner):
  работа                                   — активные заказы
  работа все                               — включая оплаченные и отменённые
  работа новая <вид> [<цена> <валюта>] <файл>   — заказ из файла
  работа новая <вид> [<цена> <валюта>] | <текст> — заказ из короткого текста
  работа показать <id>                     — карточка и начало текста
  работа начать <id>
  работа результат <id> <файл>             — положить готовый перевод
  работа черновик <id> <из> <на>           — черновик перевода от LLM (ka pl, ru en…)
  работа правка <id>                       — ты поправил файл результата руками
  работа проверить <id>                    — ты читаешь результат и одобряешь
  работа сдать <id>                        — отдал клиенту
  работа оплачено <id> <платёж> [<сумма> <валюта>] — записать доход и закрыть
  работа отменить <id> [причина]
  работа удалить-данные <id>               — стереть текст клиента у закрытой работы
  работа виды [добавить <вид>]             — утверждённые виды работы
Пример: работа новая translation 20 PLN ~/storage/downloads/cv.txt"""

    @staticmethod
    def _work_line(w):
        price = format_amount(w["price"]["cents"], w["price"]["currency"]) if w["price"] else "без цены"
        title = f" «{w['title']}»" if w.get("title") else ""
        return f"{w['work_id']}  {w['kind']}{title}  {price}  — {WORK_STATUS_RU[w['status']]}"

    @staticmethod
    def _preview(data, limit=600):
        # Текст клиента или модели: без управляющих символов терминала.
        text = terminal_safe(data.decode("utf-8", errors="replace"))
        return text if len(text) <= limit else text[:limit] + f"\n… (ещё {len(text) - limit} симв.)"

    @staticmethod
    def _user_path(raw):
        return Path(os.path.expanduser(raw.strip()))

    def _cmd_work(self, arg):
        board = self.sym.work_board
        arg = (arg or "").strip()
        sub, _, rest = arg.partition(" ")
        sub = sub.lower(); rest = rest.strip()
        try:
            if sub in ("", "список", "list", "все", "all"):
                works = board.list(include_finished=sub in ("все", "all"))
                if not works:
                    print("Заказов нет. Новый: работа новая <вид> [<цена> <валюта>] <файл>")
                for w in works:
                    print(self._work_line(w))
                return True
            if sub in ("помощь", "help"):
                print(self.WORK_USAGE); return True
            if sub in ("новая", "new"):
                return self._work_new(rest)
            if sub in ("виды", "kinds"):
                parts = rest.split()
                if len(parts) == 2 and parts[0].lower() in ("добавить", "add"):
                    answer = self._ask_owner(f"Утвердить вид работы «{parts[1]}»? (да / нет)")
                    if answer.strip().lower() in ("да", "yes", "y", "д"):
                        board.approve_kind(parts[1])
                print("Утверждённые виды: " + ", ".join(board.kinds)); return True

            work_id, _, tail = rest.partition(" ")
            tail = tail.strip()
            if not work_id:
                print(self.WORK_USAGE); return True
            if sub in ("показать", "show"):
                w = board.get(work_id)
                print(self._work_line(w))
                print(f"Создана: {w['created_at'][:16]} | вход: {w['input']['bytes']} байт")
                if w.get("reject_reasons"):
                    print("Замечания: " + "; ".join(r["reason"] or "—" for r in w["reject_reasons"]))
                if not w["input"].get("purged_at"):
                    print("--- текст заказа ---")
                    print(self._preview(board.read_input(work_id)))
                    print(f"(файл: {board.private_path(work_id, 'input')})")
                return True
            if sub in ("начать", "start"):
                print(self._work_line(board.start(work_id))); return True
            if sub in ("результат", "result"):
                if not tail:
                    print("Usage: работа результат <id> <файл>"); return True
                path = self._user_path(tail)
                w = board.submit_result(work_id, path)
                print(self._work_line(w))
                print("Теперь прочитай и одобри: работа проверить " + w["work_id"]); return True
            if sub in ("черновик", "draft"):
                return self._work_draft(work_id, tail)
            if sub in ("правка", "edited"):
                w = board.get(work_id)
                if w["status"] != "result_ready":
                    print(f"[работа] Править нечего: {WORK_STATUS_RU[w['status']]}"); return True
                w = board.submit_result(work_id, board.private_path(work_id, "result"),
                                        produced_by="owner")
                print(self._work_line(w))
                print("Правка учтена. Теперь: работа проверить " + w["work_id"]); return True
            if sub in ("проверить", "verify"):
                return self._work_verify(work_id)
            if sub in ("сдать", "deliver"):
                print(self._work_line(board.deliver(work_id))); return True
            if sub in ("оплачено", "paid"):
                return self._work_paid(work_id, tail)
            if sub in ("отменить", "cancel"):
                answer = self._ask_owner(f"Отменить работу {work_id}? (да / нет)")
                if answer.strip().lower() in ("да", "yes", "y", "д"):
                    print(self._work_line(board.cancel(work_id, tail)))
                else:
                    print("Не отменено.")
                return True
            if sub in ("удалить-данные", "purge"):
                answer = self._ask_owner(
                    f"Стереть текст клиента и результат работы {work_id}? Это нельзя отменить. (да / нет)")
                if answer.strip().lower() in ("да", "yes", "y", "д"):
                    board.purge_private(work_id)
                    print("Данные стёрты, хеши остались для истории.")
                else:
                    print("Ничего не стёрто.")
                return True
        except (WorkError, IncomeLedgerError) as exc:
            print(f"[работа] {exc}"); return True
        print(self.WORK_USAGE)
        return True

    def _work_new(self, rest):
        text = None
        if "|" in rest:
            rest, _, text = rest.partition("|")
            text = text.strip()
        parts = rest.split()
        if not parts or (text is None and len(parts) < 2):
            print(self.WORK_USAGE); return True
        kind = parts[0]
        price_cents = currency = None
        tail = parts[1:]
        if len(tail) >= 2 and tail[1].isalpha() and len(tail[1]) == 3:
            price_cents = parse_amount(tail[0]); currency = tail[1]
            tail = tail[2:]
        if text is not None:
            if tail:
                print(self.WORK_USAGE); return True
            source = text
        else:
            if len(tail) != 1:
                print(self.WORK_USAGE); return True
            source = self._user_path(tail[0])
        w = self.sym.work_board.create(kind, source, price_cents=price_cents, currency=currency)
        print("Создана: " + self._work_line(w))
        print(f"Дальше: работа начать {w['work_id']}")
        return True

    def _work_draft(self, work_id, tail):
        board = self.sym.work_board
        langs = tail.split()
        if len(langs) != 2:
            print("Usage: работа черновик <id> <из> <на>   (пример: работа черновик w1a2b3c ka pl)")
            return True
        w = board.get(work_id)
        if w["status"] != "in_progress":
            print(f"[работа] Черновик делается для работы «в работе», сейчас: "
                  f"{WORK_STATUS_RU[w['status']]}. Сначала: работа начать {w['work_id']}")
            return True
        provider = self.sym.guarded_llm()
        text = board.read_input(work_id).decode("utf-8", errors="replace")

        def progress(n, total):
            print(f"  перевожу кусок {n} из {total}…", flush=True)

        try:
            draft = translate_draft(provider, text, langs[0], langs[1], progress=progress)
        except DraftError as exc:
            print(f"[черновик] {exc}"); return True
        model = getattr(provider, "model", "?")
        w = board.submit_result(work_id, draft, produced_by=f"llm:{model}")
        print(self._work_line(w))
        print(f"Черновик от {model} лежит в: {board.private_path(work_id, 'result')}")
        print("Прочитай его. Если поправишь файл руками — работа правка " + w["work_id"])
        print("Потом: работа проверить " + w["work_id"])
        return True

    def _work_verify(self, work_id):
        board = self.sym.work_board
        w = board.get(work_id)
        seen = w.get("proof", {}).get("result_sha256", "")
        if w["status"] != "result_ready" or not seen:
            print(f"[работа] Проверять нечего: {WORK_STATUS_RU[w['status']]}"); return True
        if str(w.get("proof", {}).get("produced_by", "")).startswith("llm:"):
            print("ВНИМАНИЕ: это черновик модели — прочитай целиком, а не только начало.")
        print("--- результат ---")
        print(self._preview(board.read_result(work_id), limit=2000))
        print(f"(полностью: {board.private_path(work_id, 'result')})")
        answer = self._ask_owner(
            "Ты сам прочитал результат и он готов для клиента? (да / доработать / позже)")
        answer = answer.strip().lower()
        if answer in ("да", "yes", "y", "д"):
            w = board.verify(work_id, confirmed_by_owner=True, seen_sha256=seen)
            print(self._work_line(w)); print(f"Дальше: работа сдать {w['work_id']}")
        elif answer in ("доработать", "нет", "no", "rework"):
            reason = self._ask_owner("Что исправить? (коротко)")
            w = board.reject(work_id, reason if reason.strip().lower() != "стоп" else "")
            print(self._work_line(w)); print(f"Дальше: работа начать {w['work_id']}")
        else:
            print("Оставил как есть, проверишь позже.")
        return True

    def _work_paid(self, work_id, tail):
        board = self.sym.work_board
        parts = tail.split()
        if len(parts) not in (1, 3):
            print("Usage: работа оплачено <id> <платёж> [<сумма> <валюта>]"); return True
        w = board.get(work_id)
        if w["status"] != "delivered":
            print(f"[работа] Оплату отмечают после сдачи, сейчас: {WORK_STATUS_RU[w['status']]}")
            return True
        ref = parts[0]
        if len(parts) == 3:
            cents, currency = parse_amount(parts[1]), parts[2].upper()
        elif w["price"]:
            cents, currency = w["price"]["cents"], w["price"]["currency"]
        else:
            print("У работы нет цены — укажи сумму: работа оплачено <id> <платёж> <сумма> <валюта>")
            return True
        label = format_amount(cents, currency)
        answer = self._ask_owner(
            f"Ты получил {label} за работу {w['work_id']}, платёж «{ref}»? (да / нет)")
        if answer.strip().lower() not in ("да", "yes", "y", "д"):
            print("Не записано."); return True
        self.sym.income.record_income(cents, currency, ref, confirmed_by_owner=True,
                                      work_id=w["work_id"], note=w.get("title", ""))
        w = board.mark_paid(w["work_id"], ref, self.sym.income)
        print(self._work_line(w))
        for line in self._income_summary_lines():
            print(line)
        return True

    # ---------------------------------------------------- сервис (этап 3)

    SERVICE_USAGE = """Сервис переводов (этап 3):
  сервис                          — состояние
  сервис правила                  — все правила
  сервис настроить <ключ> <знач.> — изменить правило (снимает утверждение)
  сервис утвердить                — ты утверждаешь правила: без этого Сим заказы не берёт
  сервис стоп [причина]           — стоп-кран: вся автономная работа останавливается
  сервис старт                    — снова работать
  сервис проба <из> <на> | <текст> — проверить автопилот на своём тексте
  сервис заказы                   — заказы клиентов из шлюза
  сервис оплачено <заказ> [номер] — деньги пришли: перевод уходит клиенту
  сервис отказать <заказ> [почему]
  сервис сбои [повторить]         — сообщения клиентов, которые не удалось обработать
  сервис доставка [ок]            — ответы, отправленные повторно после сбоя связи
  сервис журнал [дописать]        — заказы, которых нет в журнале событий
  сервис шлюз                     — включить приём заказов прямо сейчас
Как платить клиенту, пиши сам здесь, в Термуксе (не в чате с ИИ):
  сервис настроить payment_instructions BLIK на номер …"""

    def _cmd_meaning(self, arg):
        """Поиск по смыслу: владелец даёт файл карты слов, память никуда не уходит."""
        arg = (arg or "").strip()
        if arg.lower() in ("выкл", "off"):
            print("Поиск по смыслу выключен.\n" if self.sym.meaning_disable() else "Он и не был включён.\n")
            return True
        if arg and not (arg.lower().endswith(".tar") or "/" in arg or "\\" in arg):
            return self._converse(f"смысл {arg}")       # «смысл жизни в чём?» — разговор, а не файл
        if arg:
            try:
                self.sym.meaning_enable(arg)
            except (OSError, ValueError) as exc:
                print(f"Не вышло: {exc}\n"); return True
        status = self.sym.meaning_status()
        if status["enabled"]:
            print(f"Поиск по смыслу включён: {status['map']}, слов {status['words']}. "
                  "Найденное так — догадка.\n")
        else:
            print((status["error"] or "Поиск по смыслу выключен.") + "\n"
                  "Включить: смысл <файл карты слов>. Где взять — в QUICKSTART.md.\n")
        return True

    def _cmd_own_words(self, arg):
        """Чему владелец научил, переспрашивая: «топливо» — это дрова. Любой урок можно отменить."""
        arg = (arg or "").strip()
        words = self.sym.mind.own_words
        cancel = re.fullmatch(r"забы(?:ть|дь)\s+(\d+)", arg.lower())
        if arg and not cancel:
            return self._converse(f"слова {arg}")       # «слова песни помнишь?» — разговор
        if cancel:
            lesson = words.forget(int(cancel[1]))
            print(f"Забыл: «{lesson.own}» больше не ведёт к «{lesson.text}».\n" if lesson
                  else "Такого номера нет. Список: слова\n")
            return True
        lessons = words.taught()
        if not lessons:
            print("Пока ничему не научил. Если я не понял вопрос, спроси то же проще: я запомню, "
                  "что это одно и то же.\n")
            return True
        print("Твои слова, которые я выучил:")
        for number, lesson in enumerate(lessons, 1):
            print(f"  {number}. «{lesson.own}» — это про «{lesson.text}»" + ("" if lesson.confirmed else " (догадался сам)"))
        print("Отменить урок: слова забыть <номер>\n")
        return True

    def _cmd_shelves(self, arg):
        """Что Сим понял из разговора: кто владелец, что любит, чего хочет и что ему надо сделать."""
        from core.shelves import SHELVES
        shelves = self.sym.mind.shelves
        arg = (arg or "").strip().lower()
        hide = re.fullmatch(r"убрать\s+(\d+)", arg)
        if arg and not hide:
            return self._converse(f"полки {arg}")
        # «Двое детей, сын и дочка» — одна фраза, хотя сказано в ней о троих.
        items = list({(shelf, item.record.memory_id): item for shelf in SHELVES for item in shelves.on(shelf)}.values())
        if hide:
            number = int(hide[1])
            if 1 <= number <= len(items):
                shelves.hide(items[number - 1])
                print(f"Убрал с полки: «{items[number - 1].text}». В памяти запись осталась.\n")
            else:
                print("Такого номера нет. Список: полки\n")
            return True
        if not items:
            print("Полки пусты. Рассказывай о себе, что любишь, чего хочешь и что надо сделать: я пойму сам.\n")
            return True
        shelf = None
        for number, item in enumerate(items, 1):
            if item.shelf != shelf:
                shelf = item.shelf
                print(f"{shelf.capitalize()}:")
            print(f"  {number}. «{item.text}»")
        print("Убрать лишнее: полки убрать <номер>. Сделанное уйдёт само, когда расскажешь.\n")
        return True

    def _cmd_habits(self, arg):
        """Что у владельца обычно бывает после чего; о чём напоминать, решает он."""
        habits = self.sym.mind.habits
        choice = re.fullmatch(r"(да|нет)\s+(\d+)", (arg or "").strip().lower())
        if arg and not choice:
            return self._converse(f"закономерности {arg}")
        if choice:
            habit = habits.decide(int(choice[2]), remind=choice[1] == "да")
            print("Такого номера нет. Список: закономерности\n" if habit is None
                  else "Хорошо, напомню.\n" if choice[1] == "да" else "Понял, больше об этом не заговорю.\n")
            return True
        habits.look()
        listed = habits.listed()
        if not listed:
            print("Пока ничего не заметил. Чтобы судить, нужно хотя бы четыре похожих случая в разные дни.\n")
            return True
        said = {"да": " (напоминаю)", "нет": " (молчу)"}
        print("Что я замечаю по твоим рассказам. Это может быть и совпадение:")
        for number, (habit, answer) in enumerate(listed, 1):
            print(f"  {number}. {habits.line(habit)}{said.get(answer, '')}")
        print("Напоминать: закономерности да <номер>. Больше не говорить: закономерности нет <номер>\n")
        return True

    def _cmd_memory_v2(self, arg):
        """Предпросмотр Memory V2 на настоящей памяти. Ничего не записывает."""
        try:
            data = self.sym.memory_v2_preview((arg or "").strip() or None)
        except Exception as exc:
            print(f"  Memory V2: ошибка {type(exc).__name__}: {exc}"); return True
        share = (100 * data["own_replies"] // data["records"]) if data["records"] else 0
        print(f"[Memory V2] предпросмотр — только чтение, память не меняется")
        print(f"  Воспоминаний: {data['records']}, из них ответов самого Сима: {data['own_replies']} ({share}%)")
        if "found" in data:
            print(f"  Обычный поиск нашёл: {len(data['found'])}")
            for text in data["found"][:5]:
                print(f"    • {' '.join(text.split())[:90]}")
            if data["added"]:
                print(f"  Memory V2 добавил бы ещё {len(data['added'])} по ассоциации:")
                for text in data["added"]:
                    print(f"    + {' '.join(text.split())[:90]}")
            else:
                print("  Memory V2 ничего бы не добавил.")
        if data["generalizations"]:
            print("  Предложил бы обобщить (из твоих слов):")
            for text in data["generalizations"]:
                print(f"    ≈ {' '.join(text.split())[:110]}")
        else:
            print("  Обобщений не нашёл — мало повторяющихся наблюдений.")
        if data["fading"]:
            print("  Первые кандидаты на забывание (ничего не удаляется):")
            for priority, text, importance, source in data["fading"]:
                who = "Сим" if source == "symbiont" else "ты"
                print(f"    - {priority:.2f} [важн. {importance}, {who}] {' '.join(text.split())[:70]}")
        print("  С вопросом: память2 <вопрос> — сравнение поиска с Memory V2 и без")
        return True

    def _cmd_mandate(self, arg):
        """Мандаты автономии (Закон, статья 18). Утверждает и снимает только владелец."""
        book = getattr(self.sym, "mandates", None)
        if book is None:
            print("Мандаты недоступны в этой сборке."); return True
        words = (arg or "").strip().split()
        sub = words[0].lower() if words else ""
        try:
            if sub in ("", "статус", "status"):
                st = book.status()
                if st["stopped"]:
                    print(f"  СТОП-КРАН: {st['stop_reason']} (снова включить: мандат старт)")
                if st["quarantined"]:
                    print(f"  Файл мандатов был испорчен и отложен: {st['quarantined']}")
                for m in st["mandates"]:
                    if not m["configured"]:
                        state = "не задан"
                    elif m["active"]:
                        state = f"действует до {m['expires_on']}, сегодня {m['used_today']} из {m['daily_limit']}"
                    else:
                        state = f"не действует: {m['reason']}"
                    print(f"  {m['kind']:<19} {state}\n      {m['what']}")
                print("  Задать: мандат настроить <вид> [лимит в сутки] [дней]; затем: мандат утвердить <вид>")
                return True
            if sub in ("настроить", "set"):
                if len(words) < 2:
                    print("Usage: мандат настроить <вид> [лимит в сутки] [дней]"); return True
                limit = int(words[2]) if len(words) > 2 else None
                days = int(words[3]) if len(words) > 3 else 30
                m = book.configure(words[1], limit, days)
                print(f"  {m['kind']}: до {m['daily_limit']} в сутки, до {m['expires_on']}. "
                      f"Пока НЕ утверждён: мандат утвердить {m['kind']}")
                return True
            if sub in ("утвердить", "approve"):
                if len(words) < 2:
                    print("Usage: мандат утвердить <вид>"); return True
                kind = words[1]
                m = next((x for x in book.status()["mandates"] if x["kind"] == kind), None)
                if m is None or not m["configured"]:
                    print(f"  Сначала: мандат настроить {kind}"); return True
                print(f"  {kind}: {m['what']}")
                print(f"  Лимит: {m['daily_limit']} в сутки. Срок: до {m['expires_on']}. Закон, статья 18.")
                answer = self._ask_owner("Ты, владелец, разрешаешь Симу делать это самому в этих "
                                         "границах? (да / нет)")
                if str(answer).strip().lower() not in ("да", "д", "yes"):
                    self._say_as_sim("Хорошо, не утверждаю."); return True
                book.approve(kind, confirmed_by_owner=True)
                print(f"  Мандат {kind} утверждён. Остановить всё: мандат стоп")
                return True
            if sub in ("отозвать", "revoke"):
                if len(words) < 2:
                    print("Usage: мандат отозвать <вид>"); return True
                book.revoke(words[1]); print(f"  Мандат {words[1]} отозван.")
                return True
            if sub in ("стоп", "stop"):
                book.stop(" ".join(words[1:])); print("  Стоп-кран: вся автономия по мандатам остановлена.")
                return True
            if sub in ("старт", "start"):
                book.start(confirmed_by_owner=True); print("  Мандаты снова действуют (в своих границах).")
                return True
            print("Usage: мандат | мандат настроить <вид> [лимит] [дней] | мандат утвердить <вид> | "
                  "мандат отозвать <вид> | мандат стоп | мандат старт")
        except (MandateError, ValueError) as exc:
            print(f"  {exc}")
        return True

    def _threshold_currency_warning(self, service_currency):
        """Порог дохода считает только свою валюту: доход сервиса в другой
        валюте в порог не попадёт никогда."""
        income = getattr(self.sym, "income", None)
        threshold = getattr(income, "threshold", None) if income is not None else None
        if not isinstance(threshold, dict) or not threshold.get("currency"):
            return None
        if threshold["currency"] == service_currency:
            return None
        return (f"  [!] Порог дохода в {threshold['currency']}, а сервис берёт {service_currency} — "
                f"оплаты не засчитаются в порог. Поставь порог в {service_currency}: "
                f"порог <сумма> {service_currency}")

    def _cmd_service(self, arg):
        rules = self.sym.service_rules
        sub, _, rest = (arg or "").strip().partition(" ")
        sub = sub.lower(); rest = rest.strip()
        try:
            if sub in ("", "статус", "status"):
                r = rules.get()
                state = ("принимает заказы" if rules.accepting() else
                         "ОСТАНОВЛЕН стоп-краном" if r["stopped"] else "правила не утверждены")
                total, _ = self.sym.autopilot.today_counts()
                print(f"Сервис: {state} (правила {rules.fingerprint()})")
                print(f"  Автономно сегодня: {total} из {r['daily_limit_orders']}, "
                      f"сам — до {r['autonomous_max_chars']} символов"
                      + ("" if r["autonomous"] else " (автономия выключена)"))
                if rules.load_error:
                    print(f"  [!] Файл правил был повреждён: {rules.load_error}")
                if not r["payment_instructions"]:
                    print("  Не указано, как клиенту платить: сервис настроить payment_instructions <текст>")
                if getattr(self.sym, "llm_provider", None) is None:
                    print("  LLM не подключён — автопилот работать не сможет (llm on …)")
                warning = self._threshold_currency_warning(r["currency"])
                if warning:
                    print(warning)
                desk = getattr(self.sym, "service_desk", None)
                if desk is not None:
                    waiting = desk.orders()
                    claims = sum(1 for _, c in waiting if c)
                    print(f"  Приём из шлюза: {'включён' if desk.running() else 'выключен'}; "
                          f"открытых заказов: {len(waiting)}, сообщили об оплате: {claims}")
                print(self.SERVICE_USAGE); return True
            if sub in ("правила", "rules"):
                for key, value in sorted(rules.get().items()):
                    print(f"  {key}: {value}")
                print("  Утверждены: " + ("да" if rules.is_approved() else "нет"))
                return True
            if sub in ("настроить", "set"):
                key, _, value = rest.partition(" ")
                if not key or not value.strip():
                    print("Usage: сервис настроить <ключ> <значение>"); return True
                was = rules.is_approved()
                new = rules.set(key, value.strip())
                print(f"  {key} = {new}")
                if was:
                    print("  Утверждение снято — проверь правила и: сервис утвердить")
                return True
            if sub in ("утвердить", "approve"):
                for key, value in sorted(rules.get().items()):
                    print(f"  {key}: {value}")
                answer = self._ask_owner("Утверждаешь эти правила? Сим будет брать заказы и делать "
                                         "короткие переводы сам в их границах. (да / нет)")
                if str(answer).strip().lower() not in ("да", "д", "yes"):
                    print("Не утверждено."); return True
                rules.approve(confirmed_by_owner=True)
                print(f"Правила утверждены ({rules.fingerprint()}).")
                return True
            if sub in ("сбои", "failed"):
                desk = getattr(self.sym, "service_desk", None)
                failed = desk.failed_messages() if desk is not None else []
                if rest.lower() in ("повторить", "retry"):
                    print(f"  Возвращено в обработку: {desk.retry_failed() if desk else 0}.")
                    return True
                if not failed:
                    print("  Необработанных сообщений нет."); return True
                print(f"  Не удалось обработать: {len(failed)} (лежат в {desk.failed}).")
                for path in failed[:10]:
                    print(f"    {path.name}")
                print("  Повторить обработку: сервис сбои повторить")
                return True
            if sub in ("доставка", "delivery"):
                desk = getattr(self.sym, "service_desk", None)
                pending = desk.ambiguous_deliveries() if desk is not None else []
                if rest.lower() in ("ок", "ok", "проверено"):
                    print(f"  Отмечено как проверенное: {desk.acknowledge_ambiguous() if desk else 0}.")
                    return True
                if not pending:
                    print("  Спорных доставок нет."); return True
                print(f"  Ответ отправлен повторно после сбоя связи: {len(pending)}. Клиент мог получить "
                      "его дважды; второй экземпляр помечен «(повторная отправка)».")
                for entry in pending[-10:]:
                    when = datetime.fromtimestamp(float(entry.get("at") or 0)).strftime("%d.%m %H:%M")
                    print(f"    {when}  клиент {entry.get('client')}  ({entry.get('error')})")
                print("  Если всё в порядке: сервис доставка ок")
                return True
            if sub in ("журнал", "journal"):
                desk = getattr(self.sym, "service_desk", None)
                board = getattr(desk, "board", None) or getattr(self.sym, "work_board", None)
                missing = board.journal_missing() if board is not None else None
                if missing is None:
                    print("  Журнала у доски работ нет."); return True
                if rest.lower() in ("дописать", "backfill"):
                    if not missing:
                        print("  Дописывать нечего."); return True
                    answer = self._ask_owner(f"Дописать в журнал {len(missing)} пропущенных заказов? "
                                             "Записи будут помечены как поздние. (да / нет)")
                    if str(answer).strip().lower() in ("да", "д", "yes"):
                        print(f"  Дописано: {board.backfill_journal(confirmed_by_owner=True)}.")
                    return True
                if not missing:
                    print("  Все заказы есть в журнале."); return True
                print(f"  Заказов нет в журнале: {len(missing)} ({', '.join(missing[:10])}).")
                print("  Журнал не записался (диск?). Дописать поздние записи: сервис журнал дописать")
                return True
            if sub in ("память", "memory"):
                tm = getattr(self.sym, "translation_memory", None)
                if tm is None:
                    print("  Памяти переводов нет в этой сборке."); return True
                if rest.lower() in ("очистить", "clear"):
                    answer = self._ask_owner("Очистить память переводов? Фразы, проверенные тобой, "
                                             "забудутся. (да / нет)")
                    if str(answer).strip().lower() in ("да", "д", "yes"):
                        print(f"  Забыто фраз: {tm.forget_all()}.")
                    return True
                st = tm.status()
                print(f"  Память переводов: {st['phrases']} проверенных тобой фраз "
                      "(исходник клиента хранится только как хеш).")
                print("  Переводит сама только по мандату translation_memory. Очистить: сервис память очистить")
                return True
            if sub in ("стоп", "stop"):
                rules.stop(rest)
                print("Стоп-кран нажат: автономная работа остановлена. Снова: сервис старт")
                return True
            if sub in ("старт", "start"):
                rules.start()
                print("Сервис снова работает." if rules.accepting() else
                      "Стоп-кран снят, но правила не утверждены: сервис утвердить")
                return True
            if sub in ("проба", "try"):
                return self._service_try(rest)
            if sub in ("заказы", "orders"):
                desk = self.sym.service_desk
                desk.process_inbox()
                items = desk.orders()
                if not items:
                    print("Открытых заказов из шлюза нет.")
                for w, claim in items:
                    paid = f" | клиент сообщил об оплате: {claim['ref']}" if claim else ""
                    who = "автопилот" if w.get("rules_fingerprint") and w["mode"] == "within_rules" else "тебе"
                    print(f"  {self._work_line(w)} ({who}){paid}")
                return True
            if sub in ("оплачено", "paid"):
                parts = rest.split()
                if not parts:
                    print("Usage: сервис оплачено <заказ> [номер платежа]"); return True
                desk = self.sym.service_desk
                w = self.sym.work_board.get(parts[0])
                claim = desk._claims().get(w["work_id"]) or {}
                ref = parts[1] if len(parts) > 1 else claim.get("ref", "")
                price = format_amount(w["price"]["cents"], w["price"]["currency"]) if w["price"] else "?"
                answer = self._ask_owner(f"Ты видишь у себя {price} за заказ {w['work_id']} "
                                         f"(платёж «{ref or '?'}»)? Перевод сразу уйдёт клиенту. (да / нет)")
                if str(answer).strip().lower() not in ("да", "д", "yes"):
                    print("Не подтверждено."); return True
                w = desk.confirm_payment(w["work_id"], ref, confirmed_by_owner=True)
                print(self._work_line(w))
                for line in self._income_summary_lines():
                    print(line)
                return True
            if sub in ("отказать", "decline"):
                work_id, _, reason = rest.partition(" ")
                answer = self._ask_owner(f"Отменить заказ {work_id} и сообщить клиенту? (да / нет)")
                if str(answer).strip().lower() in ("да", "д", "yes"):
                    print(self._work_line(self.sym.service_desk.decline(work_id, reason.strip())))
                else:
                    print("Оставил.")
                return True
            if sub in ("шлюз", "gateway"):
                if not rules.accepting():
                    print("Сначала утверди правила: сервис утвердить"); return True
                self.sym.start_service_desk()
                print(f"Приём заказов включён. Папка шлюза: {self.sym.service_desk.dir}")
                print("Сам бот запускается отдельно (в другой сессии Termux):")
                print("  python -m gateway.telegram_bot --root " + str(self.sym.root))
                return True
        except (ServiceRulesError, WorkError) as exc:
            print(f"[сервис] {exc}"); return True
        print(self.SERVICE_USAGE); return True

    def _service_try(self, rest):
        head, _, text = rest.partition("|")
        langs = head.split()
        if len(langs) != 2 or not text.strip():
            print("Usage: сервис проба <из> <на> | <текст>"); return True
        rules, pilot, board = self.sym.service_rules, self.sym.autopilot, self.sym.work_board
        text = text.strip()
        ok, why = pilot.decide("translation", len(text), client="owner-test")
        meta = {"src": langs[0].lower(), "dst": langs[1].lower(), "client": "owner-test"}
        if ok:
            w = board.create("translation", text, mode="within_rules", origin="owner",
                             rules_fingerprint=rules.fingerprint(), meta=meta, title="проба автопилота")
            w = pilot.run(w["work_id"])
        else:
            print(f"  Сам не возьмётся: {why}")
            w = board.create("translation", text, origin="owner", meta=meta, title="проба (владельцу)")
        print(self._work_line(w))
        if w["status"] in ("verified", "result_ready"):
            print("--- перевод ---"); print(self._preview(board.read_result(w["work_id"]), limit=1500))
            back = getattr(pilot, "last_back_translation", None) if ok else None
            if back:
                print("--- обратный перевод (для проверки смысла) ---")
                print(self._preview(back.encode("utf-8"), limit=1500))
        if w["status"] == "verified":
            print(f"  Проверки пройдены: {', '.join(w['proof']['checks'])} — клиенту ушло бы сразу.")
        elif w["mode"] == "with_owner" and ok:
            last = w["history"][-1].get("reason", "")
            print(f"  Автопилот передал тебе: {last}")
        return True

    # ---------------------------------------------------- перенос на новое устройство

    TRANSFER_USAGE = """Перенос Сима на новое устройство (ноутбук, другой телефон):
  перенос                     — состояние
  перенос выгрузить [файл]    — на СТАРОМ устройстве: весь Сим в один зашифрованный файл
  перенос отменить            — если перенос не удался: снова работать здесь
На НОВОМ устройстве, до первого запуска:
  python symbiont_core.py --import-transfer <файл>"""

    def _read_secret(self, prompt):
        import getpass
        try:
            return getpass.getpass(prompt)
        except (EOFError, KeyboardInterrupt):
            print()
            return ""

    def _default_transfer_path(self, name="sim_transfer"):
        stamp = time.strftime("%Y%m%d_%H%M")
        downloads = Path(os.path.expanduser("~/storage/downloads"))
        base = downloads if downloads.is_dir() else Path.cwd()
        return base / f"{name}_{stamp}.symtr"

    def _cmd_transfer(self, arg):
        sub, _, rest = (arg or "").strip().partition(" ")
        sub = sub.lower()
        if sub in ("", "статус", "status"):
            info = getattr(self.sym, "transferred_out", None)
            if info:
                print(f"Передан {str(info.get('at', '?'))[:16]}, файл: {info.get('archive', '?')}")
                print("Здесь только чтение. Если перенос не удался — «перенос отменить».")
            else:
                print("Сим работает на этом устройстве.")
            print(self.TRANSFER_USAGE); return True
        if sub in ("выгрузить", "export"):
            if getattr(self.sym, "transferred_out", None):
                print("[перенос] Уже выгружен. Повторить можно после «перенос отменить»."); return True
            if not self.require_primary():
                return True
            out = self._user_path(rest) if rest.strip() else self._default_transfer_path()
            print("После выгрузки Сим на этом устройстве перейдёт в режим «только чтение»,")
            print("а работать будет там, куда ты его загрузишь. Пароль придумай сам и запомни:")
            print("без него файл не открыть. Не пиши пароль в чат и никому его не показывай.")
            answer = self._ask_owner(f"Выгрузить Сима в {out}? (да / нет)")
            if str(answer).strip().lower() not in ("да", "д", "yes"):
                print("Отменено."); return True
            first = self._read_secret("Пароль переноса (не виден при вводе): ")
            second = self._read_secret("Повтори пароль: ")
            if first != second:
                print("[перенос] Пароли не совпали. Ничего не выгружено."); return True
            try:
                manifest = self.sym.transfer_export(out, first)
            except transfer_module.TransferError as exc:
                print(f"[перенос] {exc}"); return True
            print(f"Готово: {out} ({len(manifest['files'])} файлов).")
            print("Перенеси файл на новое устройство и там, ДО первого запуска:")
            print(f"  python symbiont_core.py --import-transfer {out.name}")
            print("Здесь Сим теперь только для чтения.")
            return True
        if sub in ("отменить", "cancel"):
            if not getattr(self.sym, "transferred_out", None):
                print("Отменять нечего — Сим работает здесь."); return True
            answer = self._ask_owner(
                "Отменить перенос и снова работать на этом устройстве? Делай это, ТОЛЬКО если "
                "на новом устройстве Сим не загружен или ты его удалил — иначе будет два Сима. (да / нет)")
            if str(answer).strip().lower() in ("да", "д", "yes"):
                self.sym.transfer_cancel()
                print("Перенос отменён. Сим снова работает здесь.")
            else:
                print("Оставил как есть.")
            return True
        print(self.TRANSFER_USAGE); return True

    BACKUP_USAGE = """  копия                    — сохранить всего Сима в один зашифрованный файл; он работает дальше
  копия проверить <файл>   — запустится ли Сим из этого файла (ничего не меняет)
Восстановить, даже если Сим не запускается:
  python symbiont_core.py --restore-copy <файл>"""

    def _cmd_backup(self, arg):
        arg = (arg or "").strip()
        sub, _, rest = arg.partition(" ")
        if sub.lower() in ("проверить", "check") and rest.strip():
            return self._check_backup(self._user_path(rest))
        if arg.lower() in ("помощь", "help", "проверить", "check"):
            print(self.BACKUP_USAGE); return True
        if arg and not (arg.lower().endswith(".symtr") or "/" in arg or "\\" in arg):
            return self._converse(f"копия {arg}")       # «копия паспорта у Кости» — разговор
        if not self.require_primary():
            return True
        last = transfer_module.last_backup(self.sym.root)
        if last:
            print(f"Прошлая копия: {short_time(last.get('at'))}, записей {last.get('memories', '?')}, "
                  f"файл {last.get('file', '?')}")
        else:
            print("Копий ещё не было.")
        out = self._user_path(arg) if arg else self._default_transfer_path("sim_kopiya")
        print("В файле будет вся память и ключи под твоим паролем. Без пароля его не открыть никому,")
        print("и тебе тоже: запиши пароль на бумагу. Никому его не показывай.")
        if str(self._ask_owner(f"Сохранить копию в {out}? (да / нет)")).strip().lower() not in ("да", "д", "yes"):
            print("Отменено."); return True
        first = self._read_secret("Пароль копии, не короче 8 знаков (не виден при вводе): ")
        if first != self._read_secret("Повтори пароль: "):
            print("[копия] Пароли не совпали. Ничего не сохранено."); return True
        print("Сохраняю и проверяю пробным запуском…")
        try:
            found = self.sym.backup_create(out, first)
        except (transfer_module.TransferError, OSError) as exc:
            print(f"[копия] {exc}"); return True
        print(f"Готово и проверено: из файла Сим запускается, записей в памяти {found['memories']}.")
        print(f"Файл: {out}")
        print("Положи его ещё куда-нибудь, кроме этого устройства: иначе от потери телефона он не спасёт.")
        return True

    def _check_backup(self, path):
        passphrase = self._read_secret("Пароль копии: ")
        try:
            found = transfer_module.check_backup(path, passphrase)
        except (transfer_module.TransferError, OSError) as exc:
            print(f"[копия] {exc}"); return True
        whose = "" if found["symbiont_id"] == self.sym.identity.id() else " ВНИМАНИЕ: это другой Симбионт."
        print(f"Копия годная: от {short_time(found['created_at'])}, записей {found['memories']}, "
              f"журнал цел.{whose}")
        for fault in found["faults"]:
            print(f"  Замечание: {terminal_safe(fault)}")
        return True

    def _cmd_verify(self, arg):
        valid, count = self.sym.journal.verify()
        print(f"Journal {'OK' if valid else 'FAILED'}: {count} events"); return True

    def _cmd_speak(self, arg):
        if not arg: print("Usage: speak <text>"); return True
        if not self.require_permission("device_speak"): return True
        if _core.BODY is not None and self.sym.body.speak(arg): print(f"Произнесено: {arg}")
        else: print("Тело не поддерживает голос.")
        return True

    def _cmd_listen_mic(self, arg):
        if not self.require_permission("microphone"): return True
        if _core.BODY is None: print("Тело не подключено."); return True
        text = self.sym.body.listen()
        if text:
            # Дверь: микрофон слышит и телевизор, и гостей. Пока владелец не признал слова
            # своими, это не его речь: ни памяти, ни правила, ни строки на диске.
            text = clean_input(text)
            print(f"Услышано: {terminal_safe(text)}")
            answer = str(self._ask_owner("Это твои слова? (да / нет)")).strip().lower()
            if answer in ("да", "д", "yes"):
                return self._converse(text)
            print("Не запоминаю.")
        else: print("Тишина.")
        return True

    def _cmd_notify(self, arg):
        if not arg: print("Usage: notify <text>"); return True
        if not self.require_permission("device_notify"): return True
        if _core.BODY is not None and self.sym.body.notify("Сим", arg): print("Уведомление отправлено.")
        else: print("Уведомления недоступны.")
        return True

    def _cmd_sensor(self, arg):
        if not self.require_permission("sensor_read"): return True
        if _core.BODY is None: print("Тело не подключено."); return True
        print(json.dumps(self.sym.body.sensor(arg or "accelerometer"), ensure_ascii=False, indent=2))
        return True

    def _cmd_location(self, arg):
        if not self.require_permission("location_read"): return True
        if _core.BODY is None: print("Тело не подключено."); return True
        print(json.dumps(self.sym.body.location(), ensure_ascii=False, indent=2))
        return True

    def _cmd_vibrate(self, arg):
        if not self.require_permission("device_vibrate"): return True
        if _core.BODY is not None and self.sym.body.vibrate(200): print("Вибрация.")
        else: print("Вибрация недоступна.")
        return True

    def _cmd_body_info(self, arg):
        if _core.BODY is None: print("Тело не подключено.")
        else: print(json.dumps(_core.BODY.info(), ensure_ascii=False, indent=2))
        return True

    @contextlib.contextmanager
    def _typing(self):
        """«Сим печатает…», пока отвечает модель: иначе кажется, что он не услышал, и фразу шлют ещё раз."""
        shown = getattr(self.sym, "llm_provider", None) is not None and sys.stdout.isatty()
        line = f"{self.sym.profile.name()} печатает…" if shown else ""
        if shown:
            print(line, end="", flush=True)
        try:
            yield
        finally:
            if shown:
                sys.stdout.write("\r" + " " * len(line) + "\r")
                sys.stdout.flush()

    def _converse(self, raw):
        # Если не команда — как разговор
        with self._typing():
            result = self.sym.converse(raw)
        links = result["links"]
        print(); print(result["response"])
        llm = getattr(self.sym, "llm_provider", None)
        if links and links[0]["strength"] >= 0.5 and (llm is None or result.get("source") != llm.name):
            print(f"\n  [связь: «{links[0]['with'].text[:50]}»]")
        if result.get("model_note"): print(f"\n  [{result['model_note']}]")
        print()
        habits = getattr(self.sym.mind, "habits", None)
        if habits is not None:
            habits.wake()                       # раз в день, в стороне: владелец не ждёт
        return True

    def help(self):
        print("""
Команды (короче и по темам — меню):
  say <text>          — сказать
  remember <text>     — запомнить
  memory [query]      — память
  recall              — что я знаю о тебе
  знакомство          — познакомиться (или обновить ответы)
  обо мне             — что я знаю о тебе с твоих слов; «обо мне забыть N»
  чувства             — что я понимаю о твоих чувствах; «чувства пульс <файл>»; «чувства забыть»
  закон               — соблюдаю ли я Закон; «закон 8» — статья; «закон утвердить»; «закон проверить»
  мышление            — SCE: наблюдать, думать, связи, сценарии, стратегии, эксперименты (мышление помощь)
  pattern             — повторяющиеся слова
  emotions            — эмоции
  today               — что было сегодня
  links <word>        — связи для слова
  night / morning     — разбор дня / утро

  proactive on/off/now
  listen on/off
  permission list
  permission allow <capability>
  permission deny <capability>
  name / alias / style / role / trait
  body [register|battery] <...>
  сеть [старт|стоп]   — P2P: состояние, запустить после разрешений, остановить
  мандат [настроить|утвердить|отозвать|стоп|старт] — автономия по Закону, статья 18
  копия [файл]       — сохранить всего Сима в зашифрованный файл; копия проверить <файл>
  печать             — запечатать память, чтобы замечать подмену записей
  смысл [файл|выкл]  — искать не только по словам, но и по смыслу (карта слов на диске)
  забудь про …       — удалить запись из памяти: просто скажи, я покажу найденное и спрошу
  слова [забыть N]   — какие твои слова я выучил, когда ты переспрашивал; отменить урок
  полки [убрать N]   — кто ты, что любишь, чего хочешь и что надо сделать: я понял это из разговора
  закономерности     — что я замечаю: что у тебя бывает после чего; закономерности да|нет N
  память2 [вопрос]   — что сделал бы Memory V2 с твоей памятью (только чтение)
  peers / quest <t>|<d>|<r>|<peer>|<rank>
  tools / tool <name> / decide <s>|<o1>|<o2>
  sync — snapshot памяти
  restore <12 слов>
  llm status|on|off|models
  memory-integrity status
  pgi                 — диагностический снимок PGI (без сохранения)
  pgi transition      — проверка перехода MemoryVault -> EventJournal (без сохранения)
  pgi forecast        — записать прогнозы сценариев и подвести итоги (пишет pgi/forecasts.jsonl)
  pgi learning        — статистика прогнозов и проверка журнала (только чтение)
  pgi immune          — проверка цепочки EventJournal -> ImmuneMemory -> SIS (без сохранения)
  pgi continuity      — проверка зеркала EventJournal -> SCA-1 Shadow (без сохранения)
  pgi permissions     — проверка разрешений PermissionGate -> журнал / SMSA (без сохранения)
  pgi all             — все проверки цепочек подряд (без сохранения)
  pgi validate <файл> — проверка исправления в клетке, на копии (по подтверждению)
  tsk status          — состояние корня доверия TSK (только чтение)
  tsk enable          — включить TSK (из secret.key, фраза — по желанию; один раз)
  memory-integrity baseline confirm — создать исходный манифест (однократно)
  immunity scan       — сканирование активной защиты
  immunity pgi        — записать находки PGI в иммунную память (как подозрения)
  immunity drill      — учебный полигон: сбои на копиях данных (по подтверждению)
  immunity delivery   — доставка доказательств: догнать по курсору и показать состояние
  immunity sar        — SAR (режим тени): состояние устойчивости по всем проверкам
  immunity атаки      — узнанные атаки: что случилось и верная ли тревога (решаешь ты)
  immunity подозрения — что иммунная память подозревает сейчас и сколько уже снято проверкой
  immunity p2p        — P2P-полигон: атаки на временную копию сети (по подтверждению)
  доход [список | <сумма> <валюта> <платёж> [заметка]] — реальный доход
  порог [<сумма> <валюта> [дней]] — цель дохода (по умолчанию 4 USD за 14 дн.)
  работа [помощь]     — заказы: новая → начать → результат → проверить → сдать → оплачено
  food / balance / status / verify / exit
""")

    def show_memory(self, query):
        if not query: ms = self.sym.memory.important(10)
        else: ms = self.sym.memory.search(query)
        if not ms: print("Пусто."); return
        print()
        for m in ms:
            w = m.importance + m.recall_count * RECALL_BOOST
            print(f"[{m.importance}/10 | вес≈{w:.1f} | recall={m.recall_count}] {m.memory_id}")
            print(f"  ({human_ago(seconds_ago(m.created_at))}) {m.text[:200]}")
        print()
