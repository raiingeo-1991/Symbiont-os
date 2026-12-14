"""Полигон режимов: полный Сим во всех сочетаниях переключателей и в переходах.

Every switch Sim reads at start (P2P, Shadow, SCA-1 witness, SMSA, Memory V2)
is tried in all combinations, in a temporary data directory, with a small
workload; then each switch is flipped off→on→off and on→off→on on the same
data. General laws, none of them specific to a module:

  M1  Запуск: Sim starts, works, reports status and closes without errors.
  M2  Выключено — значит выключено: a switched-off module writes nothing.
      (What a module writes is learned from the run with only it on.)
  M3  Режимы не ломают друг друга: a combination shows no contract finding
      (VIOLATION / DEVIATION / SUSPECTED) that none of its single modes shows.
  M4  Переходы: after a switch flips, memory and journal are all still there,
      and the chains still hold.
  M5  Закрытие: no thread of Sim is left running after close().
  M6  Переключатель действует: switching a module on changes something the
      owner can see — its files or its status. A switch that changes nothing
      (e.g. the module is not installed) is reported, not hidden.
  M7  Включение одного не выключает другое: adding a module never turns an
      already working module off (a status ``enabled``/``running`` true→false).

Runs in its own process (``python -m pgi.sandbox.modes``): it changes
environment variables and starts and stops full Sims. Temporary data only;
nothing is fixed. Observations, not permissions.
"""
from __future__ import annotations

import contextlib
import io
import itertools
import json
import os
import sys
import tempfile
import threading
import traceback
from pathlib import Path

VERSION = "PGI-MODES/0.1"
FLAGS = {
    "p2p": ("SYMBIONT_SCP1_P2P", "сеть P2P"),
    "shadow": ("SYMBIONT_SCA1_SHADOW", "непрерывность Shadow"),
    "witness": ("SYMBIONT_SCA1_WITNESS", "свидетель SCA-1"),
    "smsa": ("SYMBIONT_SMSA", "SMSA"),
    "memory_v2": ("SYMBIONT_MEMORY_V2", "Memory V2"),
}
# Switches that switch others on by design (ContinuityShadow.enabled_from_env).
# Shown in the report, so a hidden dependency cannot pass for a designed one.
IMPLIES = {"witness": {"shadow"}}


def effective(on):
    on = set(on)
    for name in list(on):
        on |= IMPLIES.get(name, set())
    return on


ALWAYS = {"SYMBIONT_IMMUNITY_AUTONOMOUS": "0",      # background scans start only from the Shell anyway
          "SYMBIONT_P2P_BIND": "127.0.0.1"}         # if the network starts, it stays on this device
VOLATILE = ("time", "_at", "count", "events", "uptime", "age", "seconds", "duration", "last_", "id",
            "hash", "sha", "fingerprint", "memory_count", "path", "error", "device", "public_key")
BAD = ("VIOLATION", "DEVIATION", "SUSPECTED")


@contextlib.contextmanager
def environment(on):
    saved = {k: os.environ.get(k) for k in [v for v, _ in FLAGS.values()] + list(ALWAYS)}
    try:
        for name, (var, _title) in FLAGS.items():
            os.environ[var] = "1" if name in on else "0"
        os.environ.update(ALWAYS)
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _files(root):
    root = Path(root)
    out = set()
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if path.is_file() and not rel.name.endswith((".lock", ".tmp", "-shm", "-wal")):
            out.add("/".join(rel.parts[:2]))            # depth 2 is enough to see who wrote
    return out


def _findings(sym):
    found = set()
    for report in sym.pgi_chain_reports():
        for item in report.get("findings") or []:
            if item.get("status") in BAD:
                found.add(f"{item.get('status')}:{item.get('transition')}:{item.get('reason')}")
    try:
        from pgi.contracts import IntegrationChainProbe
        from pgi.contracts.integration_chain import finding_keys
        found |= {"INTEGRATION:" + k for k in finding_keys(IntegrationChainProbe.from_symbiont(sym).check())}
    except Exception as exc:
        found.add(f"PROBE_ERROR:{type(exc).__name__}")
    return found


def _flat(value, prefix=""):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            out.update(_flat(item, f"{prefix}.{key}" if prefix else str(key)))
        return out
    return {prefix: json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)}


def _status_view(status):
    return {k: v for k, v in _flat(status).items()
            if not any(mark in part for part in k.split(".") for mark in VOLATILE)
            or k.endswith((".enabled", ".running"))}


def _work(sym, on, step):
    """A small day that actually exercises the switched-on modules."""
    sym.remember(f"Полигон режимов: {step} {'+'.join(sorted(on)) or 'всё выключено'}",
                 kind="general", importance=3)
    sym.mind._retrieve_memories("Полигон режимов")          # Memory V2 joins recall when on
    if "p2p" in on and getattr(sym, "p2p", None) is not None:
        for cap in ("network_send", "network_receive"):
            sym.permissions.allow(cap)
        sym.p2p.udp_port = sym.p2p.tcp_port = 0             # free ports: never clash with a live Sim
        started = sym.p2p.start()
        sym.p2p.stop()
        return {"p2p_started": bool(started),
                "p2p_denial": getattr(sym.p2p, "last_start_denial", None) if not started else None}
    return {}


def start_and_work(root, on, step="run"):
    """One life of Sim on ``root`` with switches ``on``. Returns what was observed."""
    import symbiont_core as sc
    result = {"on": sorted(on), "step": step, "error": None, "files": [], "findings": [],
              "memories": None, "events": None, "leaked_threads": [], "status": {}, "work": {}}
    before = {t.ident for t in threading.enumerate()}
    noise = io.StringIO()
    sym = None
    with environment(on), contextlib.redirect_stdout(noise), contextlib.redirect_stderr(noise):
        try:
            sym = sc.Symbiont(root=root, show_recovery_phrase=False)
            result["work"] = _work(sym, on, step)
            result["status"] = _status_view(sym.status())
            result["memories"] = len(sym.memory.search("Полигон режимов", limit=100, mark=False)) \
                if hasattr(sym.memory, "search") else None
            ok, count = sym.journal.verify()
            result["events"] = count if ok else -1
            result["findings"] = sorted(_findings(sym))
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"[:300]
            result["trace"] = traceback.format_exc(limit=4)[-1200:]
        finally:
            if sym is not None:
                try:
                    sym.close()
                except Exception as exc:
                    result["error"] = result["error"] or f"close: {type(exc).__name__}: {exc}"[:300]
    leaked = [t for t in threading.enumerate() if t.ident not in before and t.is_alive()]
    for t in leaked:
        t.join(timeout=2)
    result["leaked_threads"] = sorted(t.name for t in leaked if t.is_alive())
    result["files"] = sorted(_files(root))
    return result


def run_matrix():
    from .runner import safety_guard
    names = list(FLAGS)
    configs = [set(c) for n in range(len(names) + 1) for c in itertools.combinations(names, n)]
    runs = {}
    with safety_guard():
        for on in configs:
            with tempfile.TemporaryDirectory(prefix="symbiont-modes-") as tmp:
                runs[frozenset(on)] = start_and_work(Path(tmp) / "rt", on)
        transitions = []
        for name in names:
            for pattern in ((False, True, False), (True, False, True)):
                with tempfile.TemporaryDirectory(prefix="symbiont-modes-") as tmp:
                    steps = []
                    for i, state in enumerate(pattern):
                        on = {name} if state else set()
                        steps.append(start_and_work(Path(tmp) / "rt", on, step=f"шаг {i + 1}"))
                    transitions.append({"flag": name, "pattern": ["вкл" if s else "выкл" for s in pattern],
                                        "steps": steps})
    return runs, transitions


def judge(runs, transitions):
    base = runs[frozenset()]
    violations = []

    def bad(law, where, text):
        violations.append({"law": law, "where": where, "text": text})

    # What each module writes: files that appear when it is added to any combination.
    artifacts = {n: set() for n in FLAGS}
    for on, r in runs.items():
        for n in on:
            if n in effective(on - {n}):
                continue                          # n was on anyway through another switch
            # Compare with the run that keeps what n switches on by design.
            counterpart = runs.get(frozenset((on - {n}) | IMPLIES.get(n, set())))
            if counterpart is None or counterpart is r:
                continue
            artifacts[n] |= set(r["files"]) - set(counterpart["files"])
    # M6: switching on must change something the owner can see (files or status).
    inert = []
    for n in FLAGS:
        if any(set(r["files"]) != set(runs[on - {n}]["files"]) or r["status"] != runs[on - {n}]["status"]
               for on, r in runs.items() if n in on):
            continue
        inert.append(n)
        bad("M6", FLAGS[n][1], f"включение {FLAGS[n][0]}=1 ничего не меняет ни на диске, ни в статусе — "
                               "владелец думает, что модуль работает")
    singles = {n: set(runs[frozenset({n})]["findings"]) for n in FLAGS}
    for on, r in sorted(runs.items(), key=lambda kv: (len(kv[0]), sorted(kv[0]))):
        where = "+".join(sorted(on)) or "всё выключено"
        if r["error"]:
            bad("M1", where, "ошибка: " + r["error"])
        for name in FLAGS:
            if name not in effective(on) and set(r["files"]) & artifacts[name]:
                bad("M2", where, f"выключен {FLAGS[name][1]}, но появились его файлы: "
                                 + ", ".join(sorted(set(r["files"]) & artifacts[name])))
        allowed = set(base["findings"]).union(*(singles[n] for n in on)) if on else set(base["findings"])
        for finding in sorted(set(r["findings"]) - allowed):
            bad("M3", where, "только в сочетании: " + finding)
        if r["leaked_threads"]:
            bad("M5", where, "после закрытия работают потоки: " + ", ".join(r["leaked_threads"]))
    for t in transitions:
        where = f"{FLAGS[t['flag']][1]}: {' → '.join(t['pattern'])}"
        for i, step in enumerate(t["steps"]):
            if step["error"]:
                bad("M4", where, f"{step['step']}: ошибка {step['error']}")
            if i and step["memories"] is not None and t["steps"][i - 1]["memories"] is not None \
                    and step["memories"] < t["steps"][i - 1]["memories"] + 1:
                bad("M4", where, f"{step['step']}: пропала память ({step['memories']} после "
                                 f"{t['steps'][i - 1]['memories']})")
            if i and step["events"] is not None and t["steps"][i - 1]["events"] is not None \
                    and (step["events"] < 0 or step["events"] < t["steps"][i - 1]["events"]):
                bad("M4", where, f"{step['step']}: журнал не цел или короче ({step['events']})")
            new = set(step["findings"]) - set(base["findings"]) - singles[t["flag"]]
            for finding in sorted(new):
                bad("M4", where, f"{step['step']}: после переключения {finding}")
            if step["leaked_threads"]:
                bad("M5", where, f"{step['step']}: потоки после закрытия: " + ", ".join(step["leaked_threads"]))
    # M7: adding a module must not switch another one off.
    for on, r in sorted(runs.items(), key=lambda kv: (len(kv[0]), sorted(kv[0]))):
        for n in on:
            before = runs[on - {n}]["status"]
            for key, value in before.items():
                if key.endswith((".enabled", ".running")) and value == "true" and r["status"].get(key) != "true":
                    bad("M7", "+".join(sorted(on)),
                        f"включение «{FLAGS[n][1]}» выключило {key.rsplit('.', 1)[0]}")
    p2p = runs[frozenset({"p2p"})]["work"]
    return {"artifacts": {n: sorted(a) for n, a in artifacts.items()}, "violations": violations,
            "inert": inert, "p2p_started": p2p.get("p2p_started"), "p2p_denial": p2p.get("p2p_denial")}


def modes_report():
    runs, transitions = run_matrix()
    verdict = judge(runs, transitions)
    return {"version": VERSION, "action": "NONE",
            "semantics": "Observations about switch combinations and transitions; not permissions.",
            "configs": len(runs), "transitions": len(transitions),
            "baseline_findings": runs[frozenset()]["findings"],
            "artifacts": verdict["artifacts"], "violations": verdict["violations"],
            "inert": verdict["inert"],
            "implies": {k: sorted(v) for k, v in IMPLIES.items()}, "p2p_started": verdict["p2p_started"],
            "p2p_denial": verdict["p2p_denial"]}


LAWS_RU = {"M1": "запуск", "M2": "выключено — значит выключено", "M3": "режимы не ломают друг друга",
           "M4": "переходы", "M5": "закрытие",
           "M6": "переключатель действует",
           "M7": "включение одного не выключает другое"}


def report_ru(report):
    lines = [f"Полигон режимов ({report['version']})",
             "Законы: M1 запуск · M2 выключено=выключено · M3 режимы не ломают друг друга · "
             "M4 переходы · M5 закрытие · M6 переключатель действует · M7 одно не выключает другое",
             f"Сочетаний: {report['configs']} · переходов вкл/выкл: {report['transitions']}", "",
             "Что пишет каждый модуль (узнано сравнением прогонов с ним и без него):"]
    for name, files in report["artifacts"].items():
        lines.append(f"  {FLAGS[name][1]}: {', '.join(files) if files else 'ничего на диск'}")
    for name, others in report.get("implies", {}).items():
        lines.append(f"  по замыслу: «{FLAGS[name][1]}» включает и " + ", ".join(f"«{FLAGS[o][1]}»" for o in others))
    if report.get("p2p_started") is not None:
        lines.append("  сеть в полигоне: " + ("запустилась и остановилась" if report["p2p_started"]
                                             else f"не запустилась ({report.get('p2p_denial')})"))
    if report["baseline_findings"]:
        lines.append("Находки, которые есть и при всём выключенном: " + "; ".join(report["baseline_findings"]))
    lines.append("")
    if not report["violations"]:
        lines.append("Нарушений нет: все законы M1–M7 соблюдены во всех сочетаниях и переходах.")
    else:
        lines.append(f"Нарушения: {len(report['violations'])}")
        for v in report["violations"]:
            lines.append(f"  ✗ {v['law']} ({LAWS_RU[v['law']]}) · {v['where']}")
            lines.append(f"      {v['text']}")
    lines += ["", "Всё во временных папках. Полигон режимов ничего не исправляет."]
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    report = modes_report()
    print(json.dumps(report, ensure_ascii=False, indent=2) if "--json" in argv else report_ru(report))
    return 1 if report["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
