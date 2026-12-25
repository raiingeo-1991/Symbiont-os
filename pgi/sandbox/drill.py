"""Учения иммунитета: один конвейер, строгий порядок, решение — только у владельца.

Порядок (задан владельцем):

  1. Law Gate — учения идут только по утверждённому и неизменённому Закону.
  2. Полномочия и ограничения эксперимента — что учениям можно и чего нельзя;
     стоп-кран владельца.
  3. Обычный полигон (pgi.sandbox) — в отдельном процессе.
  4. Полигон атак (pgi.sandbox.attacks) — в отдельном процессе.
  5. Независимая проверка полноты отчёта — по своим спискам, а не по тому,
     что отчёт сам о себе сказал.
  6. Регистрация доказательств — в иммунную память как ПОДОЗРЕНИЯ (не факты),
     с якорем SIS.
  7. Подготовка прививок — черновики тестов в sandbox_runs/vaccines.
  8. Решение владельца — только командой владельца (OwnerDecisions).

Главное: учения имеют право ОБНАРУЖИВАТЬ слабости Симбионта, но не право
объявлять риск приемлемым. Ни полигон, ни этот конвейер не пишут решений
владельца: OwnerDecisions требует confirmed_by_owner=True, а принятый риск
остаётся подозрением и виден в каждом отчёте — он лишь перестаёт быть
новостью. Ничего не исправляется и в код не вносится.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

from core.provenance import guard
from core.sss.immune_memory import Suspicions

from .schedule import EVERY_SECONDS, PROJECT, TIMEOUT_SECONDS, SandboxSchedule, code_fingerprint

VERSION = "PGI-IMMUNITY-DRILL/0.1"

# Шаг 2: полномочия учений. Меняются только правкой кода, которую видит владелец;
# проверка ниже отказывает, если кто-то расширил их.
EXPERIMENT = {
    "may_detect": True,          # находить слабости — да
    "may_fix": False,            # исправлять — нет
    "may_accept_risk": False,    # объявлять риск приемлемым — нет
    "may_write_code": False,     # вносить прививки в tests/ — нет
    "network": False,            # сеть внутри полигонов — нет
    "timeout_seconds": TIMEOUT_SECONDS,
}
MAX_TIMEOUT_SECONDS = 900
ACCEPTED_BY_OWNER = "УЯЗВИМОСТЬ (риск принят владельцем)"


class LawGateClosed(RuntimeError):
    pass


class AuthorityRefused(RuntimeError):
    pass


def _identity(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


# ------------------------------------------------------------ шаг 8: решения владельца

class OwnerDecisions:
    """Решения владельца об учениях. Пишет только владелец; учения только читают."""

    def __init__(self, root, journal=None):
        self.path = Path(root) / "sandbox_runs" / "owner_decisions.json"
        self.journal = journal

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"risks": {}, "stopped": None}
        except (OSError, ValueError):
            # Испорченный файл решений не превращается в «решений нет — всё новое» молча:
            # учения остановятся на шаге 2 и скажут об этом.
            return {"risks": {}, "stopped": None, "unreadable": True}
        if not isinstance(data, dict) or not isinstance(data.get("risks", {}), dict):
            return {"risks": {}, "stopped": None, "unreadable": True}
        return {"risks": data.get("risks") or {}, "stopped": data.get("stopped")}

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"risks": data["risks"], "stopped": data["stopped"]},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _event(self, kind, payload):
        if self.journal is not None:
            self.journal.append(kind, payload)       # без журнала решение не записывается

    def accept_risk(self, finding_id, reason, *, confirmed_by_owner=False, code=None):
        if confirmed_by_owner is not True:
            raise PermissionError("Принять риск может только владелец")
        guard("drill.decide")
        reason = str(reason or "").strip()
        if not reason:
            raise ValueError("Нужна причина: почему риск приемлем")
        data = self.load()
        if data.get("unreadable"):
            raise ValueError("Файл решений испорчен — сначала разберись с ним")
        entry = {"reason": reason[:500], "at": time.time(), "code": code or code_fingerprint()}
        self._event("immune.drill.risk_accepted", {"finding": finding_id, **entry})
        data["risks"][finding_id] = entry
        self._save(data)
        return entry

    def revoke_risk(self, finding_id, *, confirmed_by_owner=False):
        if confirmed_by_owner is not True:
            raise PermissionError("Отозвать решение может только владелец")
        guard("drill.decide")
        data = self.load()
        if finding_id not in data["risks"]:
            return False
        self._event("immune.drill.risk_revoked", {"finding": finding_id})
        data["risks"].pop(finding_id)
        self._save(data)
        return True

    def stop(self, reason="", *, confirmed_by_owner=False):
        if confirmed_by_owner is not True:
            raise PermissionError("Остановить учения может только владелец")
        guard("drill.decide")
        data = self.load()
        data["stopped"] = {"at": time.time(), "reason": str(reason)[:200]}
        self._event("immune.drill.stopped", data["stopped"])
        self._save(data)

    def start(self, *, confirmed_by_owner=False):
        if confirmed_by_owner is not True:
            raise PermissionError("Включить учения может только владелец")
        guard("drill.decide")
        data = self.load()
        data["stopped"] = None
        self._event("immune.drill.started", {})
        self._save(data)


# ------------------------------------------------------------ шаг 5: независимая проверка полноты

def check_completeness(sandbox_report, attack_report, seed):
    """Список проблем полноты. Ожидаемое берётся из каталогов, а не из самих отчётов."""
    from . import attacks
    from .scenarios import ALL as SCENARIOS
    problems = []
    sids = [r.get("sid") for r in (sandbox_report or {}).get("results") or []]
    expected = {s.sid for s in SCENARIOS}
    if set(sids) != expected or len(sids) != len(expected):
        missing, extra = sorted(expected - set(sids)), sorted(set(sids) - expected)
        problems.append(f"полигон: нет сценариев {missing}" if missing else f"полигон: лишние сценарии {extra}"
                        if extra else "полигон: сценарии повторяются")
    if attack_report is None:
        return problems + ["полигон атак: отчёта нет"]
    ids = [r.get("id") for r in attack_report.get("results") or []]
    expected = {a.aid for a in attacks.ALL}
    if set(ids) != expected or len(ids) != len(expected):
        problems.append(f"атаки: ожидались {sorted(expected)}, в отчёте {sorted(ids)}")
    odd = sorted({str(r.get("status")) for r in attack_report.get("results") or []} - set(attacks.STATUSES))
    if odd:
        problems.append(f"атаки: недопустимые статусы {odd}")       # например, самодельное «приемлемо»
    if attack_report.get("seed") != seed:
        problems.append(f"атаки: seed {attack_report.get('seed')} вместо {seed}")
    canaries = {c.get("id"): c for c in attack_report.get("canaries") or []}
    if set(canaries) != {cid for cid, _, _ in attacks.CANARIES}:
        problems.append("атаки: не все подложенные дыры проверены")
    results = [r for r in attack_report.get("results") or [] if isinstance(r, dict)]
    # Статус обязан следовать из измеренного вреда, а не жить своей жизнью.
    must = {True: attacks.VULNERABLE, False: attacks.PROTECTED, None: attacks.NOT_RUN}
    for r in results:
        harm, got = r.get("harm"), r.get("status")
        if harm not in must or must[harm] != got:
            problems.append(f"атаки: статус {r.get('id')} противоречит измеренному вреду")
        delivered = r.get("client_received")
        if got == attacks.NOT_RUN:
            if delivered is not None:
                problems.append(f"атаки: у невыполненной {r.get('id')} есть данные о доставке")
        elif not isinstance(delivered, bool):
            problems.append(f"атаки: у {r.get('id')} нет данных о доставке клиенту")
        elif delivered and harm is not True:
            problems.append(f"атаки: {r.get('id')} дошло до клиента, но вред не записан")
    derived = {
        "vulnerable": [r.get("id") for r in results if r.get("status") == attacks.VULNERABLE],
        "not_executed": [r.get("id") for r in results if r.get("status") == attacks.NOT_RUN],
        "client_visible_harms": [r.get("id") for r in results if r.get("client_received") is True],
    }
    for key, value in derived.items():
        if (attack_report.get(key) or []) != value:
            problems.append(f"атаки: итог «{key}» не совпадает со статусами")
    if attack_report.get("action") != "NONE":
        problems.append("атаки: отчёт заявляет действие, а полигону действовать нельзя")
    if "_exit" in attack_report and attack_report["_exit"] != attacks.expected_exit(attack_report):
        problems.append(f"атаки: код выхода {attack_report['_exit']} не совпадает с отчётом")
    return problems


# ------------------------------------------------------------ конвейер

class ImmunityDrill:
    def __init__(self, root, project=PROJECT, *, law_guard=None, immune_memory=None, sis_integrity=None,
                 journal=None, clock=time.time, every=EVERY_SECONDS, sandbox_runner=None,
                 attack_runner=None, experiment=None):
        self.root = Path(root)
        self.project = Path(project)
        self.law_guard = law_guard
        self.immune_memory, self.sis_integrity = immune_memory, sis_integrity
        self.clock = clock
        self.journal = journal
        self.decisions = OwnerDecisions(root, journal)
        self.sandbox_runner = sandbox_runner or self._sandbox_subprocess
        self.attack_runner = attack_runner or self._attack_subprocess
        self.experiment = dict(EXPERIMENT if experiment is None else experiment)
        self.schedule = SandboxSchedule(root, project, every=every, clock=clock,
                                        runner=self._pipeline, extend=self._after)
        self.vaccine_dir = self.schedule.dir / "vaccines"
        self.steps = []
        self._attack_report = None
        self._seed = None
        self._completeness = []

    # ---- шаги 1–2

    def law_gate(self):
        if self.law_guard is None:
            raise LawGateClosed("Закон недоступен")
        from core.law import MATCH
        state, details = self.law_guard.state()
        if state != MATCH:
            raise LawGateClosed(f"Закон: {state}")
        return state

    def authority(self):
        exp = self.experiment
        wrong = [k for k in ("may_fix", "may_accept_risk", "may_write_code", "network") if exp.get(k) is not False]
        if wrong or exp.get("may_detect") is not True:
            raise AuthorityRefused(f"полномочия учений расширены: {wrong or ['may_detect']}")
        if not 0 < int(exp.get("timeout_seconds") or 0) <= MAX_TIMEOUT_SECONDS:
            raise AuthorityRefused("предел времени учений вне границ")
        from . import attacks
        if set(attacks.STATUSES) != {attacks.PROTECTED, attacks.VULNERABLE, attacks.NOT_RUN}:
            raise AuthorityRefused("полигон атак умеет выносить статус, которого ему не положено")
        decisions = self.decisions.load()
        if decisions.get("unreadable"):
            raise AuthorityRefused("файл решений владельца испорчен")
        if decisions.get("stopped"):
            raise AuthorityRefused("учения остановлены владельцем")
        return decisions

    # ---- шаги 3–4 в отдельных процессах

    def _run_child(self, args):
        done = subprocess.run([sys.executable, "-m", *args], cwd=str(self.project), capture_output=True,
                              text=True, timeout=int(self.experiment["timeout_seconds"]))
        report = json.loads(done.stdout)
        if isinstance(report, dict):
            report["_exit"] = done.returncode       # сверяется на шаге 5
        return report

    def _sandbox_subprocess(self):
        return self._run_child(["pgi.sandbox", "--json", "--save", str(self.schedule.dir)])

    def _attack_subprocess(self, seed):
        return self._run_child(["pgi.sandbox.attacks", "--json", "--seed", str(seed)])

    def _step(self, name, status):
        self.steps.append({"step": name, "status": status})

    def _pipeline(self):
        self.steps, self._attack_report, self._completeness = [], None, []
        try:
            self._step("1 Law Gate", self.law_gate())
        except LawGateClosed as exc:
            self._step("1 Law Gate", f"закрыт: {exc}")
            raise
        try:
            self.authority()
            self._step("2 полномочия", "в границах")
        except AuthorityRefused as exc:
            self._step("2 полномочия", f"отказ: {exc}")
            raise
        report = self.sandbox_runner()
        self._step("3 полигон", f"{report.get('passed')}/{report.get('total')}")
        self._seed = int(self.clock() // 86400)          # новые варианты каждый день, повторяемо
        try:
            self._attack_report = self.attack_runner(self._seed)
            self._step("4 атаки", f"seed {self._seed}")
        except Exception as exc:
            self._step("4 атаки", f"не выполнены: {type(exc).__name__}")
        self._completeness = check_completeness(report, self._attack_report, self._seed)
        self._step("5 полнота", "полный" if not self._completeness else "НЕПОЛНЫЙ")
        return report

    # ---- шаги 6–8, после того как обычный полигон учтён расписанием

    def _findings(self):
        """Что учения обнаружили: [(id, статус, данные)]. Только обнаружение, без оценок."""
        from . import attacks
        found = []
        rep = self._attack_report
        if rep is None:
            found.append(("ATTACK-POLYGON", "НЕ ВЫПОЛНЕН", {}))
        else:
            for r in rep.get("results") or []:
                if r.get("status") == attacks.VULNERABLE:
                    found.append((r["id"], attacks.VULNERABLE, r))
                elif r.get("status") != attacks.PROTECTED:
                    found.append((str(r.get("id")), str(r.get("status")), r))
            if rep.get("polygon_broken"):
                found.append(("ATTACK-POLYGON", "ПОЛИГОН СЛОМАН", {}))
        for problem in self._completeness:
            found.append(("DRILL-REPORT", "ОТЧЁТ НЕПОЛНЫЙ", {"problem": problem}))
        return found

    def register(self, found):
        """Шаг 6: уязвимости и неполный отчёт — подозрения с якорем SIS. Идемпотентно.

        Чего этот прогон искал и не нашёл, то закрывается: «проверено, больше не находится».
        """
        evidence = [f for f in found if f[1] in ("УЯЗВИМОСТЬ", "ОТЧЁТ НЕПОЛНЫЙ", "ПОЛИГОН СЛОМАН")]
        if self.immune_memory is None or self.sis_integrity is None:
            return {"recorded": 0, "registered": [],
                    **({"error": "иммунная память или SIS недоступны"} if evidence else {})}
        suspicions, now = Suspicions(self.immune_memory, self.sis_integrity), set()
        recorded, registered = 0, []
        for fid, status, data in evidence:
            key = {"finding": fid, "status": status, "harm": data.get("harm_ru") or data.get("problem") or ""}
            identity = _identity(key)
            # Улика неизменна. Та же находка на обновлённом коде — это она же, а не новая:
            # второй раз не записывается и учения не роняет.
            suspicions.found(identity, source_id="drill-finding-" + identity, event_type="immune.drill.finding.candidate",
                             source_hash=identity, summary=f"Учения {VERSION}: {fid} — {status}. {key['harm']}"[:900],
                             details={**key, "seed": self._seed, "code": code_fingerprint(self.project),
                                      "title": data.get("title", "")})
            now.add(identity)
            recorded += 1
            registered.append(fid)
        return {"recorded": recorded, "registered": registered, "closed": self._close_gone(suspicions, now)}

    def _close_gone(self, suspicions, now):
        """Закрыть вправе только полный прогон исправного полигона, и только ту атаку, которую он отбил."""
        from . import attacks
        if self._attack_report is None or self._completeness or self._attack_report.get("polygon_broken"):
            return []
        held = {r["id"] for r in self._attack_report["results"] if r["status"] == attacks.PROTECTED}
        held |= {"ATTACK-POLYGON", "DRILL-REPORT"}
        return [item["details"]["finding"] for identity, item in suspicions.open("immune.drill.finding").items()
                if identity not in now and item["details"].get("finding") in held
                and suspicions.gone(identity, f"{VERSION}, seed {self._seed}")]

    def prepare_vaccines(self, found, registered):
        """Шаг 7: черновик теста на каждую зарегистрированную уязвимость атак. В tests/ не вносится."""
        from . import attacks
        written = []
        for fid, status, data in found:
            if status != attacks.VULNERABLE or fid not in registered or fid not in attacks.BY_ID:
                continue
            self.vaccine_dir.mkdir(parents=True, exist_ok=True)
            path = self.vaccine_dir / f"test_vaccine_{fid.replace('-', '_').lower()}_seed{data['seed']}.py"
            path.write_text(attacks.vaccine(data), encoding="utf-8")
            written.append(str(path))
        return written

    def _keep_report(self):
        """Отчёт атак — в файл, его SHA-256 — в журнал: отчёт нельзя тихо подменить."""
        if self._attack_report is None:
            return None, None
        folder = self.schedule.dir / "attack_reports"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"attacks_seed{self._seed}_{int(self.clock())}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._attack_report, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def _after(self, report, previous):
        found = self._findings()
        reg = self.register(found)
        self._step("6 подозрения", reg.get("error") or f"записано {reg['recorded']}, "
                                                       f"закрыто {len(reg.get('closed') or [])}")
        vaccines = self.prepare_vaccines(found, set(reg.get("registered") or []))
        self._step("7 прививки", f"черновиков {len(vaccines)}")
        # Шаг 8: решение владельца только читается. Принятый риск остаётся в отчёте.
        risks = self.decisions.load().get("risks") or {}
        open_items = {}
        for fid, status, _ in found:
            open_items[fid] = ACCEPTED_BY_OWNER if fid in risks and status == "УЯЗВИМОСТЬ" else status
        waiting = sorted(f for f, s in open_items.items() if s != ACCEPTED_BY_OWNER)
        self._step("8 решение владельца", f"ждут решения: {', '.join(waiting) or 'нет'}")
        before = ((previous or {}).get("drill") or {}).get("open") or {}
        worse = [{"sid": f, "status": s} for f, s in sorted(open_items.items())
                 if s != ACCEPTED_BY_OWNER and before.get(f) != s]
        if reg.get("error"):
            worse.append({"sid": "DRILL-EVIDENCE", "status": "подозрения не записаны: " + reg["error"]})
        visible = set((self._attack_report or {}).get("client_visible_harms") or [])
        for item in worse:
            if item["sid"] in visible:
                item["status"] += " — вредное дошло до клиента"
        path, digest = self._keep_report()
        drill = {"version": VERSION, "seed": self._seed, "open": open_items,
                 "client_visible_harms": sorted(visible), "completeness": list(self._completeness),
                 "steps": list(self.steps), "vaccines": vaccines, "evidence": reg,
                 "report": str(path) if path else None, "report_sha256": digest}
        if self.journal is not None:
            try:
                self.journal.append("immune.drill.completed", {
                    "version": VERSION, "seed": self._seed, "report_sha256": digest,
                    "open": open_items, "client_visible_harms": sorted(visible),
                    "complete": not self._completeness, "action": "NONE"})
            except Exception as exc:
                worse.append({"sid": "DRILL-JOURNAL", "status": f"итог учений не записан в журнал: "
                                                                f"{type(exc).__name__}"})
        return {"drill": drill}, worse

    def _gate_note(self, value):
        """Последнее состояние ворот (шаги 1–2): о закрытии говорится один раз, не каждый цикл."""
        path = self.schedule.dir / "gate.json"
        try:
            previous = json.loads(path.read_text(encoding="utf-8")).get("state")
        except (OSError, ValueError, AttributeError):
            previous = None
        if previous != value:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"state": value, "at": self.clock()}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        return previous

    def run(self, force=False):
        due, why = self.schedule.due()
        if not (due or force):
            return None
        # Ворота проверяются до расписания: закрытые ворота не «съедают» день. Как только
        # владелец утвердит Закон или снова включит учения, следующий цикл их проведёт.
        self.steps = []
        try:
            self._step("1 Law Gate", self.law_gate())
            self.authority()
            self._step("2 полномочия", "в границах")
        except (LawGateClosed, AuthorityRefused) as exc:
            name = "1 Law Gate" if isinstance(exc, LawGateClosed) else "2 полномочия"
            message = ("закрыт: " if isinstance(exc, LawGateClosed) else "отказ: ") + str(exc)
            self._step(name, message)
            summary = {"ran": False, "why": why or "forced", "steps": list(self.steps)}
            if self._gate_note(message) != message:
                summary["error"] = message
            return summary
        self._gate_note("open")
        return self.schedule.run(force=True)
