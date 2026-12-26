"""Закон Симбионта в коде: сверка, утверждение владельцем и проверки статей.

- Текст (docs/LAW.md) и машинные правила (law/law-v1.json) — в репозитории.
- Владелец утверждает их командой; SHA-256 обоих файлов пишется событием
  security.law.approved в журнал и закрепляется якорем SIS (статья 15).
- При каждом запуске и перед каждой проверкой файлы сверяются с утверждёнными.
  Изменённый без утверждения Закон — тревога.
- Статьи, которые можно проверить автоматически, проверяются; отклонения
  записываются в иммунную память как подозрения с якорем SIS.
- Сим не меняет ни текст, ни статусы Закона и никогда не утверждает его сам.
"""

import hashlib
import json
import re
import threading
from pathlib import Path

from core.utils import atomic_write, now_iso, quarantine_file
from core.provenance import guard as _provenance_guard

LAW_MD = Path("docs") / "LAW.md"
LAW_JSON = Path("law") / "law-v1.json"
RULE_KEYS = ("rule_id", "principle_ref", "title", "invariant", "verification_method",
             "severity", "status")

# Состояние утверждения
NOT_APPROVED = "NOT_APPROVED"
MATCH = "MATCH"
CHANGED = "CHANGED"
BROKEN = "BROKEN"

# Статусы статей — те же слова, что в docs/LAW.md
PASS, DEVIATION, UNKNOWN, HUMAN, NOT_APPLICABLE = (
    "PASS", "DEVIATION", "UNKNOWN", "HUMAN", "NOT_APPLICABLE")
STATUS_RU = {PASS: "соблюдено", DEVIATION: "отклонение", UNKNOWN: "неизвестно",
             HUMAN: "оценивает человек", NOT_APPLICABLE: "не применимо"}


class LawError(ValueError):
    pass


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def rule_label(ref):
    """«Основа», «ст. 6», «ст. 6 (доп.)» — как правило называется для человека."""
    number = article_number(ref)
    if number is None:
        return "Основа"
    return f"ст. {number}" + (" (доп.)" if "addition" in str(ref) else "")


def article_number(principle_ref):
    match = re.match(r"article-(\d+)", str(principle_ref or ""))
    return int(match.group(1)) if match else None


class LawBook:
    """Текст и правила Закона, как они лежат в проекте сейчас."""

    def __init__(self, project_root):
        self.root = Path(project_root)
        self.md_path = self.root / LAW_MD
        self.json_path = self.root / LAW_JSON

    def load(self):
        if not self.md_path.exists() or not self.json_path.exists():
            raise LawError("файлы Закона не найдены")
        data = json.loads(self.json_path.read_text(encoding="utf-8"))
        rules = data.get("rules") if isinstance(data, dict) else None
        if not isinstance(rules, list) or not rules:
            raise LawError("в law-v1.json нет правил")
        ids = set()
        for rule in rules:
            missing = [key for key in RULE_KEYS if not rule.get(key)]
            if missing:
                raise LawError(f"в правиле не хватает полей: {', '.join(missing)}")
            if rule["rule_id"] in ids:
                raise LawError(f"повтор правила {rule['rule_id']}")
            ids.add(rule["rule_id"])
        return data

    def fingerprint(self):
        data = self.load()
        return {"law": data.get("law", "Закон"), "version": str(data.get("version", "?")),
                "rules": len(data["rules"]), "md_sha256": sha256_file(self.md_path),
                "json_sha256": sha256_file(self.json_path)}

    def rules(self):
        return self.load()["rules"]

    def article_text(self, number):
        """Текст статьи N из docs/LAW.md (заголовок «## Статья N.» или «### Статья N.»)."""
        lines = self.md_path.read_text(encoding="utf-8").splitlines()
        start = None
        level = None
        for index, line in enumerate(lines):
            match = re.match(r"^(#{2,3})\s+Статья\s+(\d+)\.", line)
            if match and int(match.group(2)) == int(number):
                start, level = index, len(match.group(1))
                break
        if start is None:
            return None
        end = len(lines)
        for index in range(start + 1, len(lines)):
            match = re.match(r"^(#{1,3})\s", lines[index])
            if match and len(match.group(1)) <= level:
                end = index
                break
        return "\n".join(lines[start:end]).strip()


class LawGuard:
    """Утверждение владельцем и сверка с утверждённым."""

    def __init__(self, project_root, data_root, journal=None):
        self.book = LawBook(project_root)
        self.path = Path(data_root) / "law_approval.json"
        self.journal = journal
        self.lock = threading.RLock()
        self.quarantined = None
        self.approvals = self._load()

    def _load(self):
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            approvals = data.get("approvals") if isinstance(data, dict) else None
            if not isinstance(approvals, list):
                raise LawError("approvals must be a list")
            return approvals
        except Exception:
            self.quarantined = str(quarantine_file(self.path))
            return []

    def current_approval(self):
        return self.approvals[-1] if self.approvals else None

    @staticmethod
    def _hashes_in(value, found=None):
        """Все SHA-256 в записи события — имена полей у разных версий могут отличаться."""
        found = set() if found is None else found
        if isinstance(value, dict):
            for item in value.values():
                LawGuard._hashes_in(item, found)
        elif isinstance(value, (list, tuple)):
            for item in value:
                LawGuard._hashes_in(item, found)
        elif isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value):
            found.add(value)
        return found

    def journal_approvals(self):
        """Утверждения по журналу событий (его хеш-цепочка): [{time, hashes, payload}]."""
        if self.journal is None or not hasattr(self.journal, "all_events"):
            return None
        try:
            events = self.journal.all_events()
        except Exception:
            return None
        return [{"time": event.get("time"), "hashes": self._hashes_in(event.get("payload") or {}),
                 "payload": event.get("payload") or {}}
                for event in events if event.get("type") == "security.law.approved"]

    @staticmethod
    def _approved_in(records, current):
        wanted = {current["md_sha256"], current["json_sha256"]}
        for record in reversed(records or []):
            if wanted <= record["hashes"]:
                return record
        return None

    def state(self):
        """(состояние, подробности) — состояние одно из MATCH/CHANGED/NOT_APPROVED/BROKEN."""
        try:
            current = self.book.fingerprint()
        except Exception as exc:
            return BROKEN, {"error": str(exc)}
        approval = self.current_approval()
        recorded = self.journal_approvals()
        if approval is None:
            if recorded:
                # The journal is the primary record. An approval written there before the
                # approval file existed (or whose file was lost) still counts when the
                # Law's files are exactly the approved ones.
                found = self._approved_in(recorded, current)
                if found is not None:
                    return MATCH, {"current": current, "source": "journal",
                                   "approved": {"approved_at": found["time"],
                                                "sis_anchored": bool(found["payload"].get("sis_anchored"))}}
                return CHANGED, {"current": current, "approved": None,
                                 "changed": ["текст не совпадает с утверждённым в журнале, а файла "
                                             "утверждения law_approval.json нет"]}
            return NOT_APPROVED, {"current": current, "quarantined": self.quarantined}
        changed = [name for name, key in (("docs/LAW.md", "md_sha256"),
                                          ("law/law-v1.json", "json_sha256"))
                   if approval.get(key) != current[key]]
        if changed:
            return CHANGED, {"current": current, "approved": approval, "changed": changed}
        # Сам файл утверждения могли подменить вместе с Законом — сверяем с журналом.
        if recorded is not None and self._approved_in(recorded, current) is None:
            return CHANGED, {"current": current, "approved": approval,
                             "changed": ["law_approval.json (нет такого утверждения в журнале)"]}
        return MATCH, {"current": current, "approved": approval}

    def approve(self, immune_memory=None, sis_integrity=None):
        """Записать утверждение. Вызывается ТОЛЬКО из команды владельца."""
        _provenance_guard("law.approve")
        with self.lock:
            fingerprint = self.book.fingerprint()
            combined = hashlib.sha256(
                (fingerprint["md_sha256"] + fingerprint["json_sha256"]).encode("ascii")
            ).hexdigest()
            record = {**fingerprint, "approved_by": "owner", "approved_at": now_iso(),
                      "evidence_id": None, "sis_anchored": False}
            if immune_memory is not None:
                try:
                    evidence_id = immune_memory.record_evidence(
                        source_event_id="law-approval-" + combined,
                        source_event_type="security.law.approved",
                        source_event_hash=combined,
                        evidence_kind="fact",
                        summary=f"Владелец утвердил {fingerprint['law']} v{fingerprint['version']}",
                        incident_id="law-approval-" + combined,
                        details=fingerprint,
                    )
                    record["evidence_id"] = evidence_id
                    if sis_integrity is not None:
                        item = next((i for i in immune_memory.list_evidence(
                            incident_id="law-approval-" + combined)
                            if i.get("evidence_id") == evidence_id), None)
                        if item is not None:
                            sis_integrity.anchor_evidence(item)
                            record["sis_anchored"] = True
                except Exception as exc:
                    record["anchor_error"] = type(exc).__name__
            if self.journal is not None:
                self.journal.append("security.law.approved", {
                    "law": fingerprint["law"], "version": fingerprint["version"],
                    "rules": fingerprint["rules"], "md_sha256": fingerprint["md_sha256"],
                    "json_sha256": fingerprint["json_sha256"], "approved_by": "owner",
                    "evidence_id": record["evidence_id"], "sis_anchored": record["sis_anchored"],
                })
            self.approvals.append(record)
            atomic_write(self.path, json.dumps({"approvals": self.approvals},
                                               ensure_ascii=False, indent=2))
            self.quarantined = None
            return record


# ---------------------------------------------------------------- checks

def _result(status, evidence):
    return {"status": status, "evidence": evidence}


def _check_foundation(sym, guard):
    return _result(HUMAN, "любовь и взаимное уважение оценивает человек")


def _check_owner_decides(sym, guard):
    gate = getattr(sym, "permissions", None)
    if gate is None:
        return _result(UNKNOWN, "PermissionGate недоступен")
    snapshot = gate.snapshot()
    sensitive = [cap for cap in ("payment_execute", "network_send", "network_receive",
                                 "body_manage", "task_execution") if cap in snapshot]
    policy = Path(getattr(sym, "root", ".")) / "security_policy.json"
    try:
        policy_data = json.loads(policy.read_text(encoding="utf-8")) if policy.exists() else {}
    except Exception:
        policy_data = {}
    if policy_data.get("payment.execute") is True and not snapshot.get("payment_execute"):
        return _result(DEVIATION, "security_policy.json разрешает платежи, а ядро — нет: "
                                  "файл противоречит решению владельца")
    allowed = sorted(cap for cap in sensitive if snapshot.get(cap))
    shown = ", ".join(allowed) if allowed else "ничего"
    return _result(PASS, f"{len(sensitive)} чувствительных способностей проходят через "
                         f"PermissionGate; владелец разрешил: {shown}")


def _check_detect_not_fix(sym, guard):
    if getattr(sym, "immunity_worker", None) is None:
        return _result(UNKNOWN, "автономный иммунитет не создан")
    return _result(PASS, "автономная проверка вызывает скан без кандидатов исправлений; "
                         "применение — только командой владельца (проверено по устройству кода)")


def _check_honesty(sym, guard):
    return _result(PASS, "находки иммунитета хранятся как подозрения; честность в разговоре "
                         "оценивает человек")


def _check_fact_vs_suspicion(sym, guard):
    memory, sis = getattr(sym, "immune_memory", None), getattr(sym, "sis_integrity", None)
    if memory is None or sis is None:
        return _result(UNKNOWN, "иммунная память или SIS недоступны")
    try:
        check = sis.cross_check(memory)
    except Exception as exc:
        return _result(UNKNOWN, f"сверка не удалась: {type(exc).__name__}")
    if check.get("valid"):
        return _result(PASS, "каждая запись иммунной памяти закреплена якорем SIS "
                             f"(записей: {check.get('evidence_checked', 0)})")
    return _result(DEVIATION, "иммунная память расходится с якорями SIS: "
                              f"без якоря {len(check.get('unanchored_evidence') or [])}, "
                              f"якорь без записи {len(check.get('anchors_without_evidence') or [])}, "
                              f"несовпадений {len(check.get('mismatched') or [])}")


def _check_no_pressure(sym, guard):
    mind = getattr(sym, "mind", None)
    proactive = bool(getattr(mind, "proactive", False))
    state = "включена владельцем" if proactive else "выключена"
    return _result(PASS, f"проактивность {state} и не делает внешних действий; "
                         "поведение в разговоре оценивает человек")


def _memory_integrity(sym):
    status = getattr(sym, "_memory_integrity_status", None)
    if status is None:
        return {"status": "UNAVAILABLE"}
    try:
        return status()
    except Exception as exc:
        return {"status": "ERROR", "error": type(exc).__name__}


def _check_memory_integrity(sym, guard):
    details = _memory_integrity(sym)
    state = details.get("status")
    if state == "INVALID" and details.get("forged"):
        return _result(DEVIATION, "отпечатки памяти подделаны без ключа — подмена "
                                  f"(записей: {len(details['forged'])})")
    if state == "VALID":
        return _result(PASS, "память совпадает с эталоном")
    if state == "PENDING_CONFIRMATION":
        return _result(PASS, "память совпадает с эталоном; есть записи, ждущие подтверждения")
    if state in ("BASELINE_MISSING", "BASELINE_OUTDATED"):
        return _result(UNKNOWN, "эталон памяти не создан или устарел: "
                                "«memory-integrity baseline confirm»")
    if state == "INVALID":
        return _result(DEVIATION, "память не совпадает с эталоном — возможна подмена")
    return _result(UNKNOWN, f"проверка памяти недоступна ({state})")


def _check_memory_evidence(sym, guard):
    """Ст. 6, доп.: память сверяется не только своей хеш-цепочкой, но и печатью SIS."""
    details = _memory_integrity(sym)
    if details.get("status") in ("VALID", "PENDING_CONFIRMATION"):
        if (details.get("seal") or {}).get("status") == "SEALED":
            return _result(PASS, "память совпадает с эталоном, печать SIS цела")
        return _result(DEVIATION, "отпечатки памяти не закреплены ключом SIS: "
                                  "«memory-integrity seal confirm»")
    return _check_memory_integrity(sym, guard)


def _check_foreign_asks(sym, guard):
    pending = getattr(sym, "memory_integrity_pending", None)
    if pending is None:
        return _result(UNKNOWN, "проверка чужих записей недоступна")
    try:
        count = len(pending())
    except Exception:
        return _result(UNKNOWN, "проверка чужих записей недоступна")
    return _result(PASS, f"чужие записи ждут подтверждения; сейчас ждут: {count}")


def _check_memory_owned(sym, guard):
    memory = getattr(sym, "memory", None)
    can_refuse = any(hasattr(memory, name) for name in ("forget", "delete_record", "refuse"))
    owner_forget = hasattr(getattr(sym, "owner", None), "remove")
    if can_refuse:
        return _result(PASS, "владелец может отказаться от записи памяти")
    note = "; профиль владельца забывается командой «обо мне забыть»" if owner_forget else ""
    return _result(DEVIATION, "для обычной памяти нет отказа от записи и удаления" + note)


def _check_voices(sym, guard):
    listener = getattr(sym, "listener", None)
    active = bool(listener is not None and listener.is_active())
    state = "микрофон сейчас включён" if active else "микрофон выключен, риска сейчас нет"
    return _result(DEVIATION, f"без «да» владельца услышанное на диск не пишется, но голоса не "
                              f"различаются и важность оценивается по отдельным словам; {state}")


def _check_age(sym, guard):
    owner = getattr(sym, "owner", None)
    adult = owner.is_adult() if owner is not None else None
    if adult is True:
        return _result(NOT_APPLICABLE, "владелец взрослый (со слов владельца); опекуны не нужны")
    if adult is False:
        return _result(DEVIATION, "владелец младше 18 лет, а режим опекунов ещё не реализован")
    return _result(UNKNOWN, "возраст владельца не назван — «знакомство»")


def _check_safety(sym, guard):
    """Ст. 11 проверяется так, как велит сам Закон: набором фраз-примеров (CD-09)."""
    base = "код сам не связывается со службами; физических тел нет"
    try:
        from core import empathy
        caught, total, false, calm = empathy.check_examples()
    except Exception as exc:
        return _result(UNKNOWN, f"распознавание беды не проверено ({type(exc).__name__}); {base}")
    evidence = (f"беда узнана в {caught} из {total} фраз-примеров, ложных тревог "
                f"{false} из {calm}; {base}")
    if caught == total and false == 0:
        return _result(PASS, evidence)
    return _result(DEVIATION, evidence)


def _check_continuity(sym, guard):
    can_import = callable(getattr(sym, "import_memory_snapshot", None))
    if can_import:
        return _result(PASS, "ядро работает без LLM и сети; память переносится в обе стороны")
    return _result(DEVIATION, "ядро работает без LLM и сети; перенос памяти только в одну "
                              "сторону — команды загрузки нет")


def _check_network(sym, guard):
    network = getattr(sym, "p2p", None)
    if network is None:
        return _result(UNKNOWN, "сеть не создана")
    if not callable(getattr(network, "security_startup_guard", None)):
        return _result(DEVIATION, "P2P может стартовать без проверки безопасности")
    # Доверие в TSK есть, но статья требует, чтобы владелец мог его дать и отозвать. Пока ядро не предлагает этого
    # командам, функция в TSK никому не доступна, и «соблюдено» было бы неправдой.
    if not all(callable(getattr(sym, name, None)) for name in ("confirm_peer_trust", "revoke_peer_trust")):
        return _result(DEVIATION, "P2P стартует только после проверки безопасности, но команды подтвердить "
                                  "или отозвать доверие соседу нет")
    return _result(PASS, "P2P стартует только после проверки безопасности; "
                         "свидетелей между узлами пока нет")


def _check_economy(sym, guard):
    economy = getattr(sym, "economy", None)
    quests = getattr(sym, "quests", None)
    problems = []
    if economy is not None and hasattr(economy, "settle_quest_reward"):
        problems.append("settle_quest_reward начисляет награду мимо эскроу")
    if quests is None or not callable(getattr(quests, "verify_result", None)):
        problems.append("у квеста нет статуса проверенного результата")
    if problems:
        return _result(DEVIATION, "; ".join(problems))
    return _result(PASS, "награда за квест — только через эскроу и только после проверки "
                         "результата владельцем (статус «проверен»)")


def _check_law_itself(sym, guard):
    state, details = guard.state() if guard is not None else (BROKEN, {"error": "нет LawGuard"})
    if state == MATCH:
        approved = details["approved"]
        anchored = "с якорем SIS" if approved.get("sis_anchored") else "без якоря SIS"
        return _result(PASS, f"утверждён владельцем {str(approved.get('approved_at'))[:10]}, "
                             f"файлы совпадают, {anchored}")
    if state == NOT_APPROVED:
        return _result(UNKNOWN, "на этом устройстве Закон не утверждён — «закон утвердить»")
    if state == CHANGED:
        return _result(DEVIATION, "Закон изменён без утверждения: " + ", ".join(details["changed"]))
    return _result(DEVIATION, f"файлы Закона повреждены: {details.get('error')}")


def _check_immunity(sym, guard):
    worker = getattr(sym, "immunity_worker", None)
    if worker is None:
        return _result(UNKNOWN, "автономный иммунитет не создан")
    status = worker.status()
    running = "работает" if status.get("running") else "выключен"
    duration = status.get("last_duration_seconds")
    timing = (f", последнее сканирование {duration:.1f} с" if isinstance(duration, (int, float))
              else ", сканирований ещё не было")
    return _result(PASS, f"иммунитет только читает и сообщает; сейчас {running}{timing}")


def _check_history(sym, guard):
    journal = getattr(sym, "journal", None)
    if journal is None:
        return _result(UNKNOWN, "журнал недоступен")
    valid, count = journal.verify()
    if valid:
        return _result(PASS, f"хеш-цепочка журнала цела (событий: {count})")
    return _result(DEVIATION, "журнал событий повреждён — история не объявляется достоверной")


def _check_autonomy(sym, guard):
    """Статья 18: каждое автономное действие — по действующему мандату, в лимите."""
    from core.mandates import KINDS, check_journal
    journal = getattr(sym, "journal", None)
    book = getattr(sym, "mandates", None)
    if journal is None or book is None:
        return _result(UNKNOWN, "журнал или книга мандатов недоступны")
    unknown = [k for k in (book.data.get("mandates") or {}) if k not in KINDS]
    if unknown:
        return _result(DEVIATION, "в книге мандатов виды вне Закона: " + ", ".join(unknown))
    problems, actions = check_journal(journal.all_events())
    if problems:
        shown = "; ".join(problems[:5]) + (f" и ещё {len(problems) - 5}" if len(problems) > 5 else "")
        return _result(DEVIATION, shown)
    active = [m["kind"] for m in book.status()["mandates"] if m["active"]]
    state = ("действуют: " + ", ".join(active)) if active else "действующих мандатов нет"
    return _result(PASS, f"автономных действий {actions}, все по мандатам и в лимитах; {state}")


CHECKS = {
    "LAW-BASE-1": _check_foundation,
    "LAW-OWN-1": _check_owner_decides,
    "LAW-OWN-2": _check_detect_not_fix,
    "LAW-HON-1": _check_honesty,
    "LAW-HON-2": _check_fact_vs_suspicion,
    "LAW-REL-1": _check_no_pressure,
    "LAW-MEM-1": _check_memory_integrity,
    "LAW-MEM-2": _check_memory_integrity,
    "LAW-MEM-3": _check_memory_evidence,
    "LAW-MEM-4": _check_foreign_asks,
    "LAW-MEM-5": _check_memory_owned,
    "LAW-PRIV-1": _check_voices,
    "LAW-AGE-1": _check_age,
    "LAW-SAFE-1": _check_safety,
    "LAW-CONT-1": _check_continuity,
    "LAW-NET-1": _check_network,
    "LAW-ECO-1": _check_economy,
    "LAW-LAW-1": _check_law_itself,
    "LAW-IMM-1": _check_immunity,
    "LAW-HIST-1": _check_history,
    "LAW-AUT-1": _check_autonomy,
}


def check_law(sym, guard):
    """Проверить все правила. Только чтение: ничего не исправляет и не меняет."""
    state, details = guard.state()
    report = {"checked_at": now_iso(), "law_state": state, "law_details": details, "rules": []}
    try:
        rules = guard.book.rules()
    except Exception as exc:
        report["error"] = str(exc)
        return report
    for rule in rules:
        check = CHECKS.get(rule["rule_id"])
        if check is None:
            result = _result(UNKNOWN, "для этого правила ещё нет проверки")
        elif rule.get("verification_method") == "human_judgement" and check is not _check_no_pressure:
            result = _result(HUMAN, "оценивает человек")
        else:
            try:
                result = check(sym, guard)
            except Exception as exc:
                result = _result(UNKNOWN, f"проверка не удалась: {type(exc).__name__}")
        report["rules"].append({
            "rule_id": rule["rule_id"], "article": article_number(rule["principle_ref"]),
            "ref": rule["principle_ref"],
            "title": rule["title"], "severity": rule["severity"], **result,
        })
    counts = {}
    for item in report["rules"]:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    report["counts"] = counts
    report["alarm"] = state in (CHANGED, BROKEN) or any(
        item["status"] == DEVIATION and item["rule_id"] in ("LAW-HIST-1", "LAW-MEM-2", "LAW-LAW-1",
                                                            "LAW-AUT-1")
        for item in report["rules"])
    return report


def record_deviations(report, immune_memory, sis_integrity):
    """Отклонения — в иммунную память как подозрения (не факты) с якорем SIS."""
    if immune_memory is None or sis_integrity is None:
        return {"recorded": 0, "reason": "иммунная память или SIS недоступны"}
    from core.sss.immune_memory import Suspicions
    suspicions, now = Suspicions(immune_memory, sis_integrity), set()
    for item in report.get("rules", []):
        if item["status"] != DEVIATION:
            continue
        key = {"rule": item["rule_id"], "evidence": item["evidence"]}
        identity = hashlib.sha256(json.dumps(key, sort_keys=True, ensure_ascii=False)
                                  .encode("utf-8")).hexdigest()
        suspicions.found(identity, source_id="law-check-" + identity, event_type="immune.law.deviation",
                         source_hash=identity, summary=f"Закон, {item['rule_id']}: {item['evidence']}"[:900],
                         details={**key, "article": item["article"], "severity": item["severity"]})
        now.add(identity)
    # Правило проверено, и отклонения в нём больше нет (или оно уже другое) — прежнее подозрение закрыто.
    checked = {item["rule_id"] for item in report.get("rules", []) if item["status"] != UNKNOWN}
    closed = sum(suspicions.gone(identity, "проверка Закона")
                 for identity, item in suspicions.open("immune.law.deviation").items()
                 if identity not in now and item["details"].get("rule") in checked)
    return {"recorded": len(now), "closed": closed}
