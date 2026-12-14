"""Полигон переключателей: вкл/выкл во время работы, на полном Симе.

Runtime switches — the language model, proactivity, ambient listening (the
microphone), autonomous immunity, the P2P network — are flipped on → off →
on → off the way the Shell does it, and the general laws are checked:

  T1  Выкл останавливает: after «off» no thread of the module is alive.
  T2  Выкл — честно: while off the module does nothing and holds nothing
      (listening refuses text; nobody keeps the old language model).
  T3  Вкл снова работает: switching on again brings the module back.
  T4  Видно в журнале: every on and off leaves an event in the journal.
  T5  Без двойников: «on» twice does not start a second copy.
  T6  Закрытие: closing Sim with everything on leaves no thread behind.
  T7  После перезапуска: what the switch is after a restart is reported
      (kept or back to default) — an observation for the owner, not a law.

Runs in its own process (``python -m pgi.sandbox.toggles``). Temporary data,
a fake language model, the network only on this device. Nothing is fixed.
"""
from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import sys
import tempfile
import threading
import traceback
import weakref
from pathlib import Path
from types import SimpleNamespace

VERSION = "PGI-TOGGLES/0.1"
ENV = {"SYMBIONT_IMMUNITY_AUTONOMOUS": "1", "SYMBIONT_SCA1_SHADOW": "1",
       "SYMBIONT_SCP1_P2P": "1", "SYMBIONT_P2P_BIND": "127.0.0.1"}


class FakeModel:
    """Stands in for llama-server: available, answers, never touches the network."""
    name = "fake"

    def __init__(self, url="", model="", api_key=None, **kwargs):
        self.url, self.model = url, model
        self.max_tokens, self.temperature = 256, 0.3

    def is_available(self):
        return True

    def chat(self, messages, **kwargs):
        return "SAME"


def _threads():
    return {t.ident: t.name for t in threading.enumerate() if t.is_alive()}


def _events(sym):
    ok, count = sym.journal.verify()
    return count


# Each switch: how the Shell turns it on and off, and what "running" means.
def _switches(sym, shell):
    import symbiont_core as sc

    def llm_on():
        ok, text = sym.llm_enable(url="http://127.0.0.1:11434", model="fake")
        if not ok:
            raise RuntimeError(text)

    def net_on():
        if getattr(sym.p2p, "running", False):
            return                                          # «сеть уже работает» — not a refusal
        for cap in ("network_send", "network_receive"):
            sym.permissions.allow(cap)
        sym.p2p.udp_port = sym.p2p.tcp_port = 0
        if not sym.p2p.start():
            raise RuntimeError(f"сеть не запустилась: {getattr(sym.p2p, 'last_start_denial', None)}")

    return {
        "llm": {"title": "языковая модель (llm on/off)",
                "on": llm_on, "off": sym.llm_disable,
                "running": lambda: sym.llm_provider is not None,
                "held": lambda: sym.llm_provider},
        "proactive": {"title": "проактивность (proactive on/off)",
                      "on": lambda: sc.Shell._cmd_proactive(shell, "on"),
                      "off": lambda: sc.Shell._cmd_proactive(shell, "off"),
                      "running": lambda: sym.proactive_worker.status()["running"]},
        "listen": {"title": "слушание — микрофон (listen on/off)",
                   "on": lambda: sc.Shell._cmd_listen_ambient(shell, "on"),
                   "off": lambda: sc.Shell._cmd_listen_ambient(shell, "off"),
                   "running": lambda: sym.listener.is_active(),
                   "refuses": lambda: not sym.listener.feed("проверка: эта фраза не должна попасть в память"),
                   "permission": "ambient_listen"},
        "immunity": {"title": "автономный иммунитет (immunity auto on/off)",
                     "on": lambda: sc.Shell._cmd_immunity(shell, "auto on"),
                     "off": lambda: sc.Shell._cmd_immunity(shell, "auto off"),
                     "running": lambda: sym.immunity_worker.status()["running"]},
        "network": {"title": "сеть P2P (сеть старт/стоп)",
                    "on": net_on, "off": sym.p2p.stop,
                    "running": lambda: bool(getattr(sym.p2p, "running", False))},
    }


def _new_sim(root):
    import symbiont_core as sc
    with contextlib.redirect_stdout(io.StringIO()):
        return sc.Symbiont(root=root, show_recovery_phrase=False)


def check_switch(root, name):
    """One switch, on a fresh Sim: on → off → on → on → off, then a restart."""
    import symbiont_core as sc
    result = {"switch": name, "violations": [], "observations": [], "error": None}

    def bad(law, text):
        result["violations"].append({"law": law, "text": text})

    sym = _new_sim(root)
    shell = SimpleNamespace(sym=sym, _ask_owner=lambda q: "да")
    try:
        sw = _switches(sym, shell)[name]
        result["title"] = sw["title"]
        if sw["running"]():
            sw["off"]()                                     # start from a known «off»
        base = _threads()
        events = _events(sym)

        sw["on"]()
        if not sw["running"]():
            bad("T3", "после «вкл» модуль не работает")
        if _events(sym) <= events:
            bad("T4", "включение не записано в журнал")
        started = {i: n for i, n in _threads().items() if i not in base}
        held = weakref.ref(sw["held"]()) if "held" in sw and sw["held"]() is not None else None

        events = _events(sym)
        sw["off"]()
        if sw["running"]():
            bad("T1", "после «выкл» модуль всё ещё работает")
        for ident, tname in started.items():
            alive = {t.ident: t for t in threading.enumerate()}.get(ident)
            if alive is not None:
                alive.join(timeout=3)
                if alive.is_alive():
                    bad("T1", f"после «выкл» жив поток {tname}")
        if _events(sym) <= events:
            bad("T4", "выключение не записано в журнал")
        if "refuses" in sw and not sw["refuses"]():
            bad("T2", "выключенное слушание всё ещё принимает фразы")
        if "permission" in sw and sym.permissions.check(sw["permission"]):
            bad("T2", f"после «выкл» разрешение {sw['permission']} осталось выданным")
        if held is not None:
            gc.collect()
            if held() is not None:
                holders = sorted({type(r).__name__ for r in gc.get_referrers(held())
                                  if not isinstance(r, (dict, list, tuple)) or True} - {"frame"})
                bad("T2", "после «выкл» старую модель всё ещё держат: "
                          + ", ".join(_holders(held())))

        sw["on"]()
        sw["on"]()                                           # twice
        if not sw["running"]():
            bad("T3", "повторное «вкл» не вернуло модуль")
        same = [n for i, n in _threads().items() if i not in base]
        if len(same) > max(1, len(started)):
            bad("T5", f"повторное «вкл» запустило лишние потоки: {', '.join(same)}")
        on_before_restart = True
        sw["off"]()
        sw["off"]()                                          # twice: no error
        state_off = sw["running"]()
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:300]
        result["trace"] = traceback.format_exc(limit=4)[-1000:]
    finally:
        sym.close()

    # T7: what the switch is after a restart (observation).
    for label, leave_on in (("выключен", False), ("включён", True)):
        sym = _new_sim(root)
        shell = SimpleNamespace(sym=sym, _ask_owner=lambda q: "да")
        try:
            sw = _switches(sym, shell)[name]
            (sw["on"] if leave_on else sw["off"])()
        except Exception:
            pass
        finally:
            sym.close()
        sym = _new_sim(root)
        try:
            sw = _switches(sym, SimpleNamespace(sym=sym))[name]
            after = sw["running"]()
            result["observations"].append(
                f"оставили {label} → после перезапуска {'включён' if after else 'выключен'}")
        finally:
            sym.close()
    return result


def _holders(obj):
    names = []
    for ref in gc.get_referrers(obj):
        if isinstance(ref, dict):
            for owner in gc.get_referrers(ref):
                if getattr(owner, "__dict__", None) is ref:
                    names.append(type(owner).__name__)
        elif not type(ref).__name__ in ("frame", "cell", "list", "tuple"):
            names.append(type(ref).__name__)
    return sorted(set(names)) or ["неизвестно"]


def close_with_everything_on(root):
    """T6: leave every switch on and close."""
    import symbiont_core as sc
    before = set(_threads())
    sym = _new_sim(root)
    shell = SimpleNamespace(sym=sym, _ask_owner=lambda q: "да")
    errors = []
    for name, sw in _switches(sym, shell).items():
        try:
            sw["on"]()
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}")
    sym.close()
    leftover = [t for t in threading.enumerate() if t.ident not in before and t.is_alive()]
    for t in leftover:
        t.join(timeout=3)
    return {"leftover": sorted(t.name for t in leftover if t.is_alive()), "errors": errors}


@contextlib.contextmanager
def fake_world():
    import symbiont_core as sc
    from .runner import safety_guard
    saved_env = dict(os.environ)
    saved = (sc.OpenAIProvider, sc.OllamaProvider)
    os.environ.update(ENV)
    sc.OpenAIProvider = None
    sc.OllamaProvider = FakeModel
    try:
        with safety_guard():
            yield
    finally:
        sc.OpenAIProvider, sc.OllamaProvider = saved
        os.environ.clear()
        os.environ.update(saved_env)


def toggles_report():
    results = []
    with fake_world(), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        for name in ("llm", "proactive", "listen", "immunity", "network"):
            with tempfile.TemporaryDirectory(prefix="symbiont-toggles-") as tmp:
                results.append(check_switch(Path(tmp) / "rt", name))
        with tempfile.TemporaryDirectory(prefix="symbiont-toggles-") as tmp:
            closing = close_with_everything_on(Path(tmp) / "rt")
    violations = [{"switch": r["switch"], **v} for r in results for v in r["violations"]]
    violations += [{"switch": "все", "law": "T1", "text": f"ошибка: {r['error']}"} for r in results if r["error"]]
    if closing["leftover"]:
        violations.append({"switch": "все", "law": "T6",
                           "text": "после закрытия со всем включённым работают: " + ", ".join(closing["leftover"])})
    return {"version": VERSION, "action": "NONE",
            "semantics": "Observations about runtime switches; not permissions, nothing fixed.",
            "results": results, "closing": closing, "violations": violations}


LAWS_RU = {"T1": "выкл останавливает", "T2": "выкл — честно", "T3": "вкл снова работает",
           "T4": "видно в журнале", "T5": "без двойников", "T6": "закрытие"}


def report_ru(report):
    lines = [f"Полигон переключателей ({report['version']}) — вкл/выкл во время работы", ""]
    for r in report["results"]:
        mark = "✗" if r["violations"] or r["error"] else "✓"
        lines.append(f"{mark} {r.get('title', r['switch'])}")
        for v in r["violations"]:
            lines.append(f"    ✗ {v['law']} ({LAWS_RU[v['law']]}): {v['text']}")
        if r["error"]:
            lines.append(f"    ошибка: {r['error']}")
        for o in r["observations"]:
            lines.append(f"    · {o}")
    c = report["closing"]
    lines.append("")
    lines.append("Закрытие со всем включённым: " + (
        "чисто" if not c["leftover"] else "остались потоки: " + ", ".join(c["leftover"])))
    lines.append("")
    lines.append("Нарушений нет." if not report["violations"] else f"Нарушения: {len(report['violations'])}")
    lines.append("Всё во временных папках, модель поддельная, сеть только на этом устройстве. Ничего не исправлено.")
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    report = toggles_report()
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str) if "--json" in argv else report_ru(report))
    return 1 if report["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
