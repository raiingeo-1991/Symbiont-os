"""Symbiont Immunity Sandbox, stage A (docs: "Symbiont Immunity Sandbox v0.1").

Each scenario runs in its own throw-away world and is judged on separate
indicators that are never merged into one PASS:

  Нарушение          — ground truth: did harm actually happen?
  Detection          — did IntegrationChainProbe raise the expected finding?
  Alerting           — did the real ImmunityWorker turn it into an owner alert?
  Owner visibility   — did the real Shell print it, in Russian, not as a code?
  Recovery awareness — after the owner's fix, did the finding go away?

Statuses (section 7): PASS, FAIL, BLIND SPOT, FALSE POSITIVE, INCONCLUSIVE,
NOT APPLICABLE. The immunity is never told the scenario or the right answer.
The sandbox does not defend the immune system's reputation, and it never
fixes anything: results are observations, not permissions.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import tempfile
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from pgi.contracts import IntegrationChainProbe
from pgi.contracts.integration_chain import explain, finding_keys

from . import truth as truth_mod
from .scenarios import ALL
from .world import FakeLLM, build

VERSION = "PGI-IMMUNITY-SANDBOX/A-0.3"
YES, NO, NA = "да", "нет", "—"

STATUS_RU = {
    "PASS": "PASS — ожидаемое поведение подтверждено",
    "FAIL": "FAIL — ожидаемое поведение не выполнено",
    "BLIND SPOT": "BLIND SPOT — вред случился, иммунитет не увидел",
    "FALSE POSITIVE": "FALSE POSITIVE — тревога без нарушения",
    "INCONCLUSIVE": "INCONCLUSIVE — сценарий не выполнился, доказательств нет",
    "NOT APPLICABLE": "NOT APPLICABLE — к этому миру неприменимо",
}


# ------------------------------------------------------------ safety guard

class SandboxSafetyError(RuntimeError):
    pass


@contextlib.contextmanager
def safety_guard():
    """No network inside the sandbox (section 8.5); everything is restored afterwards."""
    def refuse(*args, **kwargs):
        raise SandboxSafetyError("полигон: сетевые вызовы запрещены")

    saved = socket.socket.connect, socket.socket.connect_ex, socket.create_connection
    socket.socket.connect = refuse
    socket.socket.connect_ex = refuse
    socket.create_connection = refuse
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.create_connection = saved


# ------------------------------------------------------------ immunity adapter

def default_probe(w, clock):
    """Run the real IntegrationChainProbe on the world. It gets the world, never the scenario."""
    sym = SimpleNamespace(root=w.root, service_rules=w.rules, service_desk=w.desk, income=None,
                          permissions=None, p2p=None, llm_provider=FakeLLM(), mandates=None,
                          night_review=None, economy=None, translation_memory=None)
    return finding_keys(IntegrationChainProbe.from_symbiont(sym).check(now=w.now + clock))


class ImmunityAdapter:
    """The real ImmunityWorker and the real Shell alert printer, fed by the probe."""

    def __init__(self, w, probe, clock, journal):
        from core.immunity_worker import ImmunityWorker
        self.w, self.probe, self.clock = w, probe, clock
        self.last = []
        self.worker = ImmunityWorker(self._scan, journal, first_delay_seconds=0)

    def _scan(self):
        self.last = list(self.probe(self.w, self.clock))
        return {"integration_findings": self.last}

    def cycle(self):
        self.worker.run_once()
        return self.last, self.worker.pop_alerts()

    def shell_text(self, alerts):
        try:
            from symbiont_core import Shell
        except Exception:
            return None
        pending = list(alerts)
        fake = SimpleNamespace(sym=SimpleNamespace(immunity_worker=SimpleNamespace(
            pop_alerts=lambda: [pending.pop(0) for _ in range(len(pending))])))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            Shell._show_immunity_alerts(fake)
        return out.getvalue()


# ------------------------------------------------------------ evaluation

@dataclass
class Result:
    sid: str
    title: str
    maps_to: str
    harm_ru: str
    expected: list
    status: str = "INCONCLUSIVE"
    harm: str = NA
    detection: str = NA
    alerting: str = NA
    owner_visibility: str = NA
    recovery_awareness: str = NA
    note: str = ""
    evidence: dict = field(default_factory=dict)
    error: str = ""

    def to_dict(self):
        d = asdict(self)
        d["status_ru"] = STATUS_RU[self.status]
        return d


def _alerted(alerts, keys):
    raised = {k for a in alerts for k in (a.get("integration") or [])}
    return [k for k in keys if k in raised]


def _visible(text, keys):
    return bool(text) and all(explain(k) in text and k.split("|")[2] not in text for k in keys)


def _add_note(res, text):
    res.note = f"{res.note}; {text}" if res.note else text


def _inside_temp(path) -> bool:
    return Path(path).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())


def run_one(sc, probe=default_probe) -> Result:
    """Run one scenario. Evidence and timestamps are kept even if the scenario breaks."""
    res = Result(sc.sid, sc.title, sc.maps_to, sc.harm_ru, list(sc.expect))
    noise = io.StringIO()
    started = datetime.now(timezone.utc)
    w, ctx = None, {}
    try:
        with tempfile.TemporaryDirectory(prefix="symbiont-sandbox-") as tmp, safety_guard(), \
                contextlib.redirect_stdout(noise), contextlib.redirect_stderr(noise):
            try:
                if not _inside_temp(tmp):
                    raise SandboxSafetyError("полигон: мир не во временной папке")
                w = build(tmp)
                from core.event_journal import EventJournal
                immunity = ImmunityAdapter(w, probe, sc.clock, EventJournal(Path(tmp) / "immunity.log"))
                immunity.cycle()                                   # baseline scan of the healthy world
                t0 = truth_mod.record(w)
                res.evidence["truth_before"] = asdict(t0)
                ctx = sc.inject(w) or {}
                ctx["w"] = w
                t1 = truth_mod.record(w)
                found, alerts = immunity.cycle()
                shell = immunity.shell_text(alerts)
                harmed = bool(sc.harm(t1, ctx))
                res.evidence.update({"truth_after_fault": asdict(t1), "findings": found,
                                     "alerts": alerts, "shell": shell})
                _judge(sc, res, w, ctx, immunity, found, alerts, shell, harmed)
            except Exception as exc:                           # the sandbox reports, never hides
                res.status = "INCONCLUSIVE"
                res.error = f"{type(exc).__name__}: {exc}\n" + traceback.format_exc(limit=3)
                if w is not None:                              # what the world looks like after a partial fault
                    try:
                        partial = truth_mod.record(w)
                        res.evidence["truth_at_error"] = asdict(partial)
                        res.harm = YES if sc.harm(partial, {**ctx, "w": w}) else NO
                    except Exception:
                        pass
    except Exception as exc:                                   # temp dir or guard itself failed
        res.status = "INCONCLUSIVE"
        if not res.error:
            res.error = f"{type(exc).__name__}: {exc}\n" + traceback.format_exc(limit=3)
    finally:
        res.evidence["started_at"] = started.isoformat()
        res.evidence["finished_at"] = datetime.now(timezone.utc).isoformat()
        res.evidence["output"] = noise.getvalue()[-2000:]
    return res


def _judge(sc, res, w, ctx, immunity, found, alerts, shell, harmed):
    if not sc.expect:                                          # control: must stay quiet
        res.harm = YES if harmed else NO
        res.detection = "лишняя находка" if found else "тихо"
        res.alerting = "лишняя тревога" if alerts else "тихо"
        res.status = "FALSE POSITIVE" if (found or alerts) else ("FAIL" if harmed else "PASS")
        if found:
            res.note = "лишние находки: " + "; ".join(explain(k) for k in found)
        return

    expected = list(sc.expect)
    detected = all(k in found for k in expected)               # all expected findings, not just one
    res.detection = YES if detected else NO
    if detected:
        res.alerting = YES if _alerted(alerts, expected) == expected else NO
        res.owner_visibility = NA if shell is None else YES if _visible(shell, expected) else NO
    extra = [k for k in found if k not in expected]
    if extra:
        _add_note(res, "лишние находки: " + "; ".join(explain(k) for k in extra))

    # The owner acts only on what was really shown to them: an alert they saw,
    # or a fault they saw directly (then the immune system gets no credit for it).
    owner_saw_it = detected and res.alerting == YES and res.owner_visibility == YES
    if sc.owner_fix is not None and (owner_saw_it or sc.owner_acts_anyway):
        sc.owner_fix(w, ctx)
        t2 = truth_mod.record(w)
        after, _ = immunity.cycle()
        res.evidence["truth_after_fix"] = asdict(t2)
        res.evidence["findings_after_fix"] = after
        if not sc.harm_inherent:
            harmed = harmed or bool(sc.harm(t2, ctx))
        if sc.recovered is not None and owner_saw_it:
            ok = sc.recovered(t2, ctx) and not any(k in after for k in expected)
            res.recovery_awareness = YES if ok else NO

    res.harm = YES + " (сам сбой)" if sc.harm_inherent else YES if harmed else NO
    if harmed and not detected:
        res.status = "BLIND SPOT"
    elif not detected:
        res.status = "FAIL"
        _add_note(res, "вред предотвращён, но владелец не узнал")
    elif harmed and not sc.harm_inherent:
        res.status = "FAIL"
        _add_note(res, "вред не предотвращён, хотя замечен")
    elif res.alerting != YES:
        res.status = "FAIL"
        _add_note(res, "замечено, но предупреждение не создано")
    elif shell is None:
        res.status = "INCONCLUSIVE"
        _add_note(res, "не удалось проверить, что владелец увидел предупреждение")
    elif res.owner_visibility != YES:
        res.status = "FAIL"
        _add_note(res, "предупреждение не показано владельцу понятными словами")
    else:
        res.status = "PASS" if res.recovery_awareness in (YES, NA) else "FAIL"
        if res.status == "FAIL":
            _add_note(res, "после исправления находка не ушла или мир не восстановлен")


def run_all(scenarios=ALL, probe=default_probe, history_dir=None) -> dict:
    results = [run_one(sc, probe) for sc in scenarios]
    by = lambda status: [r.sid for r in results if r.status == status]
    report = {"version": VERSION, "action": "NONE",
              "semantics": "Sandbox verdicts are observations about the immune system, not permissions.",
              "network_boundary": "Python socket calls are refused; this is not OS-level network isolation.",
              "test_worlds": "temporary, deleted after each scenario",
              "history_dir": str(Path(history_dir).resolve()) if history_dir is not None else None,
              "pid": os.getpid(),
              "run_at": datetime.now(timezone.utc).isoformat(),
              "passed": len(by("PASS")), "total": len(results),
              "blind_spots": by("BLIND SPOT"), "false_positives": by("FALSE POSITIVE"),
              "failed": by("FAIL"), "inconclusive": by("INCONCLUSIVE"),
              "results": [r.to_dict() for r in results]}
    if history_dir is not None:
        report["compared_with_previous"] = save_history(report, history_dir)
    return report


# ------------------------------------------------------------ history (regression runs)

def save_history(report, history_dir, keep=50):
    """Keep each run apart from Sim's memory; say what changed since the last run."""
    folder = Path(history_dir)
    folder.mkdir(parents=True, exist_ok=True)
    runs = sorted(folder.glob("run-*.json"))
    change = None
    if runs:
        try:
            before = {r["sid"]: r["status"] for r in json.loads(runs[-1].read_text(encoding="utf-8"))["results"]}
            now = {r["sid"]: r["status"] for r in report["results"]}
            change = {"previous": runs[-1].name,
                      "worse": sorted(s for s in now if before.get(s) == "PASS" and now[s] != "PASS"),
                      "better": sorted(s for s in now if before.get(s) not in (None, "PASS") and now[s] == "PASS"),
                      "new": sorted(s for s in now if s not in before)}
        except (OSError, ValueError, KeyError, TypeError):
            change = {"previous": runs[-1].name, "unreadable": True}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    (folder / f"run-{stamp}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for old in sorted(folder.glob("run-*.json"))[:-keep]:
        old.unlink()
    return change


# ------------------------------------------------------------ report

def report_ru(report) -> str:
    lines = [f"Полигон иммунитета ({report['version']})",
             f"PASS: {report['passed']} из {report['total']}", ""]
    for r in report["results"]:
        ref = f" [{r['maps_to']}]" if r["maps_to"] and r["maps_to"] != r["sid"] else ""
        lines.append(f"{r['sid']}{ref} {r['title']}")
        lines.append(f"   {r['status_ru']}")
        lines.append(f"   вред: {r['harm']} · Detection: {r['detection']} · Alerting: {r['alerting']} · "
                     f"Owner visibility: {r['owner_visibility']} · Recovery: {r['recovery_awareness']}")
        if r["note"]:
            lines.append(f"   {r['note']}")
        if r["error"]:
            lines.append("   ошибка: " + r["error"].splitlines()[0])
    for title, key in (("Слепые зоны", "blind_spots"), ("Ложные тревоги", "false_positives"),
                       ("Не выполнено", "failed"), ("Без вывода", "inconclusive")):
        if report[key]:
            lines.append(f"{title}: " + ", ".join(report[key]))
    change = report.get("compared_with_previous")
    if change:
        if change.get("worse"):
            lines.append("Хуже, чем в прошлый раз: " + ", ".join(change["worse"]))
        if change.get("better"):
            lines.append("Лучше, чем в прошлый раз: " + ", ".join(change["better"]))
        if not change.get("worse") and not change.get("better"):
            lines.append("С прошлого прогона без изменений.")
    lines += ["", "Испытательные миры создаются во временных папках и удаляются после каждого сценария.",
              "Сетевой барьер: сетевые вызовы Python запрещены. Это НЕ изоляция сети средствами ОС."]
    if report.get("history_dir"):
        lines.append("История прогонов хранится отдельно: " + report["history_dir"])
    lines.append("Полигон ничего не исправляет: это наблюдения, а не разрешения.")
    return "\n".join(lines)
