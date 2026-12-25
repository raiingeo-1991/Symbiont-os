"""Приобретённый иммунитет (идея 3 защиты входов).

Врождённая защита уже есть: двери отказывают, метки не пускают приказы извне,
канарейки ловят утечки. Каждый отказ остаётся в журнале. Этот модуль учится на
этих следах, как организм:

* **Антигены** — события ``security.p2p_rejected``, ``security.provenance.refused``,
  ``security.canary.tripped``.
* **Распознавание** — рисунки: FLOOD (много отказов от одного источника),
  COORDINATED (одна причина от многих источников), COMMAND_PROBE (настойчивые
  попытки отдать приказ извне), LEAK (канарейка на выходе), STOLEN_DATA
  (канарейка на входе), NOVEL (рисунок, которого раньше не было).
* **Клетки памяти** — ``immune_cells.json``: отпечаток рисунка (без адресов),
  сколько раз встречался, оценки владельца, чувствительность.
* **Ответ в три уровня.** 0 — записать (всегда). 1 — временная обратимая
  самозащита (не пускать адрес до часа) — только по утверждённому мандату
  ``immune_reflex``. 2 — предложение владельцу: он узнаёт о нём сразу, по общему
  каналу тревог (ImmunityWorker), а решает командой «immunity атаки».
* **Сверка с журналом** (``replay``). Файл клеток может стереть или подправить
  кто угодно, а журнал опечатан, поэтому при запуске верят ему.

Закон (утверждён 9 декабря 2026) называет только три вида мандатов, а «защиту»
относит к жёсткому ядру, которое не разрешает ни один мандат. Поэтому уровень 1
сейчас выключен самим Законом: ``mandates.authorize("immune_reflex")`` отвечает
«нет в Законе», и рефлекс превращается в предложение. Включить его может только
владелец: дописать вид мандата в Закон, утвердить Закон и мандат.

Защита от аутоиммунной реакции: это устройство (127.0.0.0/8) и адреса
доверенных пиров никогда не получают рефлекс и предложение блокировки. Оценка
владельца «ложная тревога» делает рисунок вдвое менее чувствительным.

Прививки: события с ``"drill": true`` (учения) учат клетки, но не вызывают ни
рефлекса, ни предложения.

Коллективный иммунитет: ``shareable()`` даёт описание антитела без личных
данных; ``receive_shared()`` принимает чужое только как предложение (метка PEER).
Отправка по сети — позже, когда сеть выйдет за пределы дома.

Слушатель журнала только кладёт событие в очередь: писать в журнал из его
слушателя нельзя (файловая блокировка). Всё остальное делает ``tick()`` —
в своём потоке или по вызову.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, Tuple

from core.provenance import PEER, guard
from core.utils import atomic_write, now_iso

VERSION = "ADAPTIVE-IMMUNITY/1"
CELLS_FILE = "immune_cells.json"
REFLEX_MANDATE = "immune_reflex"

FLOOD, COORDINATED, COMMAND_PROBE, LEAK, STOLEN_DATA, ESCAPE, NOVEL = (
    "FLOOD", "COORDINATED", "COMMAND_PROBE", "LEAK", "STOLEN_DATA", "ESCAPE", "NOVEL",
)
SEVERITY = {FLOOD: "high", COORDINATED: "high", COMMAND_PROBE: "high", ESCAPE: "high",
            LEAK: "critical", STOLEN_DATA: "critical", NOVEL: "info"}

# Базовые пороги: сколько событий за окно делает рисунок (до поправки на оценки).
THRESHOLDS = {FLOOD: 20, COORDINATED: 5, COMMAND_PROBE: 3, ESCAPE: 1}
WINDOWS = {FLOOD: 60.0, COORDINATED: 60.0, COMMAND_PROBE: 600.0, ESCAPE: 3600.0}
REFLEX_SECONDS = 600          # рефлекс: не пускать 10 минут
REFLEX_MAX_SECONDS = 3600     # и никогда дольше часа
MAX_SENSITIVITY_FACTOR = 16.0
MIN_SENSITIVITY_FACTOR = 0.5

ANTIGENS = ("security.p2p_rejected", "security.provenance.refused", "security.canary.tripped",
            "security.cage.refused")
# Поля события immune.pattern.recognized; остальное в нём — приметы рисунка.
_RECOGNIZED = {"pattern", "signature", "severity", "known", "count", "drill", "tolerated"}


_WHO = {"CLIENT": "клиент", "PEER": "сосед", "MODEL": "языковая модель", "SENSOR": "микрофон или датчик",
        "IMPORT": "чужой файл или снимок памяти", "NETWORK": "сеть"}
_WHERE = {"exit.remote_llm": "к облачной модели", "gateway.outbox": "к клиенту", "p2p.send": "к соседу"}


def what_happened(proposal: Dict[str, Any]) -> str:
    """Что случилось, одной фразой для владельца. Ни адресов, ни содержимого в ней нет."""
    pattern, parts = proposal.get("pattern"), proposal.get("parts") or {}
    if pattern == LEAK:
        return f"секрет Сима пытался уйти {_WHERE.get(parts.get('where'), 'наружу')}, сообщение остановлено"
    if pattern == STOLEN_DATA:
        return "по сети пришёл секрет, который могли взять только из файлов Сима"
    if pattern == COMMAND_PROBE:
        return f"приказы, которые вправе отдать только ты, отдаёт {_WHO.get(parts.get('origin'), 'неизвестный')}"
    if pattern == ESCAPE:
        return f"код, который написала модель {parts.get('model', '?')}, пробовал выйти из клетки, она не пустила"
    if pattern == FLOOD:
        return "шквал отказов с одного адреса"
    return "одна и та же попытка с многих адресов"


def seen_before(history: Optional[Dict[str, Any]]) -> str:
    """То же для повтора: «такое уже было». Пусто, если атака новая."""
    if not history:
        return ""
    if history.get("error"):
        return "Было ли такое раньше, не знаю: иммунная память не отвечает."
    times, day = history["times"], f"{history['last'][8:10]}.{history['last'][5:7]}.{history['last'][:4]}"
    count = f"{times} раза" if times % 10 in (2, 3, 4) and times % 100 not in (12, 13, 14) else f"{times} раз"
    verdict = {"confirmed": "Тогда ты решил: тревога верная.", "false_alarm": "Тогда ты решил: тревога ложная."}
    return f"Такое уже было {count}, последний раз {day}. " + verdict.get(history["verdict"], "Решения тогда не было.")


def signature(pattern: str, **parts: str) -> str:
    """Отпечаток рисунка: вид и причина, без адресов и личных данных."""
    body = json.dumps({"pattern": pattern, **{k: str(v) for k, v in sorted(parts.items())}},
                      sort_keys=True, ensure_ascii=False)
    return pattern + ":" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


class AdaptiveImmunity:
    def __init__(self, root, journal, *, mandates=None, p2p=None,
                 trusted_addresses: Optional[Callable[[], Iterable[str]]] = None,
                 on_proposal: Optional[Callable[[Dict[str, Any]], None]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.root = Path(root)
        self.path = self.root / CELLS_FILE
        self.journal = journal
        self.mandates = mandates
        self.p2p = p2p
        self.trusted_addresses = trusted_addresses or (lambda: ())
        self.on_proposal = on_proposal
        self.clock = clock
        self.lock = threading.RLock()
        self._queue: Deque[Dict[str, Any]] = deque(maxlen=10000)
        self._recent: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)
        self._sources_by_reason: Dict[str, Deque[Tuple[float, str]]] = defaultdict(deque)
        self._fired: Dict[Tuple[str, str], float] = {}
        self._thread = None
        self._stop = threading.Event()
        self.last_error = None
        self.mended = None                  # что при запуске не сошлось с журналом: {"lost": …, "changed": …}
        self.cells = self._load()

    # ------------------------------------------------------------ storage

    def _load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("version") == VERSION:
                data.setdefault("cells", {})
                data.setdefault("proposals", {})
                return data
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            # Damaged memory is set aside, never trusted and never silently reset.
            try:
                self.path.replace(self.path.with_name(self.path.name + f".corrupt-{int(time.time())}"))
            except OSError:
                pass
        return {"version": VERSION, "cells": {}, "proposals": {}}

    def _save(self) -> None:
        atomic_write(self.path, json.dumps(self.cells, ensure_ascii=False, indent=2))

    def replay(self, events: Iterable[Dict[str, Any]]) -> None:
        """Сверить клетки с журналом при запуске. Пропавшая тревога возвращается, решение по ней и чувствительность
        берутся из журнала. Что не сошлось, остаётся в ``mended`` и попадает владельцу. Ловушка, которая сработала
        перед самым выключением, разбирается сейчас."""
        cells: Dict[str, Dict[str, Any]] = {}
        proposals: Dict[str, Dict[str, Any]] = {}
        unread: Dict[str, Dict[str, Any]] = {}
        latest: Dict[str, str] = {}         # рисунок → отпечаток: в старых событиях предложения отпечатка нет
        for event in events:
            kind, data, at = event.get("type"), event.get("payload") or {}, event.get("time", "")
            if kind == "immune.pattern.recognized":
                parts = {k: v for k, v in data.items() if k not in _RECOGNIZED}
                cell = cells.setdefault(data["signature"], self._cell(data["pattern"], parts, at))
                cell.update(last_seen=at, count=data.get("count", 1))
                latest[data["pattern"]] = data["signature"]
                unread.pop(data.get("where"), None)
            elif kind == "security.canary.tripped":
                unread[data.get("where")] = event
            elif kind == "immune.antibody.proposed":
                sig = data.get("signature") or latest.get(data["pattern"], "")
                action = self._antibody(data["pattern"], "адрес") or {"advice": "антитело от пира"}
                proposals[data["proposal"]] = {
                    "signature": sig, "pattern": data["pattern"], "kind": data["kind"], "advice": action["advice"],
                    "parts": data.get("parts") or cells.get(sig, {}).get("parts") or {}, "origin": data.get("origin", "SELF"),
                    "status": "pending", "proposed_at": at, "repeats": 0}
            elif kind == "immune.antibody.decided" and data["proposal"] in proposals:
                proposal = proposals[data["proposal"]]
                proposal.update(status=data["status"], decided_at=at)
                if proposal["signature"] in cells:
                    self._learn(cells[proposal["signature"]], data["status"])
        self._queue.extend(unread.values())
        lost = changed = 0
        with self.lock:
            mine, waiting = self.cells["cells"], self.cells["proposals"]
            for sig, cell in cells.items():
                if sig not in mine:
                    mine[sig], lost = cell, lost + 1
                elif mine[sig].get("sensitivity_factor") != cell["sensitivity_factor"]:
                    mine[sig].update(sensitivity_factor=cell["sensitivity_factor"], feedback=cell["feedback"])
                    changed += 1
            for pid, proposal in proposals.items():
                if pid not in waiting:
                    waiting[pid], lost = proposal, lost + 1
                elif waiting[pid].get("status") != proposal["status"]:
                    waiting[pid]["status"], changed = proposal["status"], changed + 1
            if lost or changed:
                self.mended = {"lost": lost, "changed": changed}
                self._save()

    def _event(self, kind: str, payload: Dict[str, Any]) -> None:
        try:
            self.journal.append(kind, payload)
        except Exception as exc:
            self.last_error = f"journal: {type(exc).__name__}"

    # ------------------------------------------------------------ intake

    def observe(self, event: Dict[str, Any]) -> None:
        """Слушатель журнала: только очередь. Писать в журнал отсюда нельзя."""
        if event.get("type") in ANTIGENS:
            self._queue.append(event)

    def tick(self) -> List[Dict[str, Any]]:
        """Разобрать накопившиеся антигены. Возвращает распознанные рисунки."""
        recognized = []
        while True:
            try:
                event = self._queue.popleft()
            except IndexError:
                break
            try:
                recognized.extend(self._digest(event))
            except Exception as exc:
                self.last_error = f"digest: {type(exc).__name__}: {exc}"
        return recognized

    # ------------------------------------------------------------ recognition

    def _threshold(self, sig: str, pattern: str) -> float:
        cell = self.cells["cells"].get(sig) or {}
        return THRESHOLDS[pattern] * float(cell.get("sensitivity_factor", 1.0))

    def _windowed(self, key: Tuple[str, str], window: float, weight: int = 1) -> int:
        now = self.clock()
        hits = self._recent[key]
        for _ in range(max(1, int(weight))):
            hits.append(now)
        while hits and now - hits[0] > window:
            hits.popleft()
        return len(hits)

    def _digest(self, event: Dict[str, Any]) -> List[Dict[str, Any]]:
        payload = event.get("payload") or {}
        drill = bool(payload.get("drill"))
        found: List[Tuple[str, str, Dict[str, str], Optional[str]]] = []  # pattern, sig, parts, source
        kind = event.get("type")

        if kind == "security.p2p_rejected":
            reason = str(payload.get("reason", "?"))
            channel = str(payload.get("channel", "?"))
            source = str(payload.get("source", "") or "")
            suppressed = payload.get("suppressed_in_previous_window") or {}
            weight = 1 + sum(int(v) for v in suppressed.values() if isinstance(v, int)) \
                if isinstance(suppressed, dict) else 1
            parts = {"reason": reason, "channel": channel}
            if source:
                sig = signature(FLOOD, **parts)
                count = self._windowed((FLOOD, source + "|" + reason), WINDOWS[FLOOD], weight)
                if count >= self._threshold(sig, FLOOD):
                    found.append((FLOOD, sig, parts, source))
                sources = self._sources_by_reason[reason]
                now = self.clock()
                sources.append((now, source))
                while sources and now - sources[0][0] > WINDOWS[COORDINATED]:
                    sources.popleft()
                distinct = {s for _, s in sources}
                sig_c = signature(COORDINATED, **parts)
                if len(distinct) >= self._threshold(sig_c, COORDINATED):
                    found.append((COORDINATED, sig_c, parts, None))
            found.append((NOVEL, signature(NOVEL, event="p2p", **parts), parts, source or None))

        elif kind == "security.provenance.refused":
            origin = str(payload.get("origin", "?"))
            gate = str(payload.get("gate", "?"))
            parts = {"origin": origin}
            sig = signature(COMMAND_PROBE, **parts)
            count = self._windowed((COMMAND_PROBE, origin), WINDOWS[COMMAND_PROBE])
            if count >= self._threshold(sig, COMMAND_PROBE):
                found.append((COMMAND_PROBE, sig, parts, None))
            found.append((NOVEL, signature(NOVEL, event="provenance", origin=origin, gate=gate),
                          {"origin": origin, "gate": gate}, None))

        elif kind == "security.canary.tripped":
            direction = str(payload.get("direction", "out"))
            where = str(payload.get("where", "?"))
            pattern = STOLEN_DATA if direction == "in" else LEAK
            parts = {"where": where}
            found.append((pattern, signature(pattern, **parts), parts, None))

        elif kind == "security.cage.refused":
            parts = {"model": str(payload.get("model", "?"))}
            sig = signature(ESCAPE, **parts)
            if self._windowed((ESCAPE, parts["model"]), WINDOWS[ESCAPE]) >= self._threshold(sig, ESCAPE):
                found.append((ESCAPE, sig, parts, None))

        results = []
        for pattern, sig, parts, source in found:
            if pattern == NOVEL and sig in self.cells["cells"]:
                continue  # novelty only the first time
            result = self._respond(pattern, sig, parts, source, drill)
            if result is not None:
                results.append(result)
        return results

    # ------------------------------------------------------------ response

    def _remember(self, pattern: str, sig: str, parts: Dict[str, str], drill: bool) -> Tuple[Dict, bool]:
        with self.lock:
            cell = self.cells["cells"].get(sig)
            known = cell is not None
            if cell is None:
                cell = self.cells["cells"][sig] = self._cell(pattern, parts, now_iso())
            cell["last_seen"] = now_iso()
            cell["count"] += 1
            if drill:
                cell["drill_count"] += 1
            self._save()
            return cell, known

    @staticmethod
    def _cell(pattern: str, parts: Dict[str, str], at: str) -> Dict[str, Any]:
        return {"pattern": pattern, "parts": parts, "first_seen": at, "count": 0, "drill_count": 0,
                "feedback": {"confirmed": 0, "false_alarm": 0}, "sensitivity_factor": 1.0}

    @staticmethod
    def _learn(cell: Dict[str, Any], verdict: str) -> None:
        """Верная тревога делает рисунок чувствительнее, ложная — вдвое спокойнее."""
        cell["feedback"][verdict] += 1
        factor = cell["sensitivity_factor"] / 1.5 if verdict == "confirmed" else cell["sensitivity_factor"] * 2.0
        cell["sensitivity_factor"] = max(MIN_SENSITIVITY_FACTOR, min(MAX_SENSITIVITY_FACTOR, factor))

    def _tolerated(self, source: Optional[str]) -> bool:
        if not source:
            return False
        if source.startswith("127.") or source in ("::1", "localhost"):
            return True
        try:
            return source in set(self.trusted_addresses())
        except Exception:
            return True  # unsure who it is: never block a possible friend automatically

    def _respond(self, pattern, sig, parts, source, drill):
        # One reaction per signature and source per window: a flood is one incident.
        fire_key = (sig, source or "")
        now = self.clock()
        window = WINDOWS.get(pattern, 60.0)
        last = self._fired.get(fire_key)
        if last is not None and now - last < window and pattern not in (LEAK, STOLEN_DATA):
            return None
        self._fired[fire_key] = now

        cell, known = self._remember(pattern, sig, parts, drill)
        tolerated = self._tolerated(source)
        recognized = {"pattern": pattern, "signature": sig, "severity": SEVERITY[pattern],
                      "known": known, "count": cell["count"], "drill": drill,
                      "tolerated": tolerated, **parts}
        self._event("immune.pattern.recognized", recognized)  # level 0
        if drill or pattern == NOVEL or tolerated:
            return recognized

        action = self._antibody(pattern, source)
        if action is None:
            return recognized
        if action["kind"] == "block_source" and self._reflex(sig, source, action):
            recognized["reflex"] = True
        else:
            recognized["proposal"] = self._propose(pattern, sig, action, parts)
        return recognized

    @staticmethod
    def _antibody(pattern: str, source: Optional[str]) -> Optional[Dict[str, Any]]:
        if pattern == FLOOD and source:
            return {"kind": "block_source", "source": source, "seconds": REFLEX_SECONDS,
                    "advice": "не пускать этот адрес; если повторится — понизить SYMBIONT_P2P_TCP_RATE"}
        if pattern == COORDINATED:
            return {"kind": "raise_guard", "advice": "много адресов с одной причиной: "
                    "закрыть дверь (permission deny network_receive) или включить задачки для незнакомцев"}
        if pattern == COMMAND_PROBE:
            return {"kind": "review_door", "advice": "кто-то настойчиво пытается отдать приказ извне: "
                    "проверить дверь, через которую он приходит, и при нужде закрыть её"}
        if pattern == ESCAPE:
            return {"kind": "review_model", "advice": "посмотреть, что она написала (immunity heal список), "
                    "и если это не случайность, сменить модель"}
        if pattern == LEAK:
            return {"kind": "investigate_leak", "advice": "канарейка на выходе: что-то отправляет "
                    "внутренние данные наружу; выход уже закрыт для этого сообщения"}
        if pattern == STOLEN_DATA:
            return {"kind": "rotate_keys", "advice": "кто-то использует украденные файлы Симбионта: "
                    "сменить ключи и проверить, откуда могла быть утечка"}
        return None

    def _reflex(self, sig, source, action) -> bool:
        """Уровень 1: только по утверждённому мандату immune_reflex (сейчас его нет в Законе)."""
        if self.mandates is None or self.p2p is None or not hasattr(self.p2p, "block_source"):
            return False
        try:
            ok, _why = self.mandates.authorize(REFLEX_MANDATE)
            if not ok:
                return False
            ok, _why = self.mandates.use(REFLEX_MANDATE, {"signature": sig, "action": action["kind"]})
            if not ok:
                return False
            seconds = min(int(action["seconds"]), REFLEX_MAX_SECONDS)
            self.p2p.block_source(source, seconds)
        except Exception as exc:
            self.last_error = f"reflex: {type(exc).__name__}"
            return False
        self._event("immune.reflex.applied", {"signature": sig, "action": action["kind"],
                                              "seconds": seconds})
        return True

    def _propose(self, pattern, sig, action, parts, origin="SELF") -> str:
        with self.lock:
            for pid, item in self.cells["proposals"].items():
                if item["signature"] == sig and item["status"] == "pending":
                    item["repeats"] = item.get("repeats", 0) + 1
                    self._save()
                    return pid
            pid = "ab-" + uuid.uuid4().hex[:10]
            proposal = self.cells["proposals"][pid] = {
                "signature": sig, "pattern": pattern, "kind": action["kind"],
                "advice": action["advice"], "parts": parts, "origin": origin,
                "status": "pending", "proposed_at": now_iso(), "repeats": 0,
            }
            self._save()
        self._event("immune.antibody.proposed", {"proposal": pid, "pattern": pattern, "kind": action["kind"],
                                                 "origin": origin, "signature": sig, "parts": parts})
        if self.on_proposal is not None:
            try:
                self.on_proposal({**proposal, "id": pid})
            except Exception as exc:
                self.last_error = f"owner: {type(exc).__name__}"
        return pid

    # ------------------------------------------------------------ owner

    def proposals(self, status: str = "pending") -> Dict[str, Dict[str, Any]]:
        with self.lock:
            return {pid: dict(p) for pid, p in self.cells["proposals"].items()
                    if status is None or p["status"] == status}

    def decide(self, proposal_id: str, *, confirmed: bool) -> Dict[str, Any]:
        """Оценка владельца: верная тревога или ложная. Меняет чувствительность."""
        guard("immunity.decide")
        with self.lock:
            proposal = self.cells["proposals"].get(proposal_id)
            if proposal is None:
                raise KeyError(proposal_id)
            proposal["status"] = "confirmed" if confirmed else "false_alarm"
            proposal["decided_at"] = now_iso()
            cell = self.cells["cells"].get(proposal["signature"])
            if cell is not None:
                self._learn(cell, proposal["status"])
            self._save()
            result = dict(proposal)
        self._event("immune.antibody.decided", {"proposal": proposal_id,
                                                "status": result["status"]})
        return result

    # ------------------------------------------------------------ collective

    def shareable(self, sig: str) -> Optional[Dict[str, Any]]:
        """Описание антитела для других Симбионтов: без адресов и личных данных."""
        with self.lock:
            cell = self.cells["cells"].get(sig)
            if cell is None or cell["pattern"] == NOVEL:
                return None
            return {"version": VERSION, "signature": sig, "pattern": cell["pattern"],
                    "parts": {k: v for k, v in cell["parts"].items() if k != "source"},
                    "confirmed": cell["feedback"]["confirmed"] > 0}

    def receive_shared(self, description: Dict[str, Any]) -> Optional[str]:
        """Антитело от пира — только предложение владельцу, никогда не правило."""
        if not isinstance(description, dict) or description.get("version") != VERSION:
            return None
        pattern = description.get("pattern")
        if pattern not in SEVERITY or pattern == NOVEL:
            return None
        parts = {str(k): str(v)[:80] for k, v in (description.get("parts") or {}).items()}
        sig = signature(pattern, **parts)
        action = self._antibody(pattern, None) or {"kind": "review", "advice": "антитело от пира"}
        if action["kind"] == "block_source":
            action = {"kind": "review", "advice": "пир видел такой флуд у себя"}
        return self._propose(pattern, sig, action, parts, origin=PEER)

    # ------------------------------------------------------------ status / thread

    def status(self) -> Dict[str, Any]:
        reflex = "off"
        if self.mandates is not None:
            try:
                ok, why = self.mandates.authorize(REFLEX_MANDATE)
                reflex = "on" if ok else f"off: {why}"
            except Exception as exc:
                reflex = f"off: {type(exc).__name__}"
        with self.lock:
            return {"version": VERSION, "cells": len(self.cells["cells"]),
                    "pending_proposals": sum(1 for p in self.cells["proposals"].values()
                                             if p["status"] == "pending"),
                    "reflex": reflex, "queued": len(self._queue),
                    "running": bool(self._thread and self._thread.is_alive()),
                    "last_error": self.last_error}

    def start(self, interval: float = 5.0) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stop.clear()

        def loop():
            while not self._stop.wait(interval):
                self.tick()

        self._thread = threading.Thread(target=loop, name="Symbiont-AdaptiveImmunity", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> bool:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=3.0)
        self.tick()                         # увиденное в последние секунды не теряется
        return True
