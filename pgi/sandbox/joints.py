"""Карта стыков: кто какие данные пишет и кто их читает — по живому прогону.

The import graph says which module *could* talk to which. Joints that break are
data joints: one component writes a file or a queue item, another reads it,
often across a restart. This module runs an ordinary service flow in a sandbox
world (order → translation → payment → delivery → restart) and records every
file access with the component that made it. The result is the map the
fault fuzzer (next stage) will walk joint by joint.

It runs in its own process (``python -m pgi.sandbox.joints``): file tracing
patches ``io.open`` and ``os`` calls for the whole process. Read-only towards
the real Sim — the world is a temporary directory and is deleted afterwards.
"""
from __future__ import annotations

import builtins
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import traceback
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
VERSION = "PGI-JOINT-MAP/0.1"

# Frames from these modules are plumbing: the access is attributed to whoever called them.
PLUMBING = ("pgi.sandbox", "core.utils", "pathlib", "json", "tempfile", "shutil")

# Which sandbox scenarios put faults on a resource. Hand-kept for now; the fuzzer
# (next stage) will fill this in by itself. Patterns are matched with fnmatch.
COVERAGE = {
    "gateway/inbox/*.json": ("IS-001", "IS-002"),
    "gateway/inbox/failed/*.json": ("IS-002",),
    "gateway/outbox/*.json": ("SB-102", "IS-005", "SB-103"),
    "gateway/bot_state.json": ("IS-004", "IS-004b"),
    "gateway/bot_state.json.bak": ("IS-004b",),
    "gateway/claims.json": ("SB-101",),
    "gateway/deliveries.json": ("IS-003",),
    "events.log": ("IS-006",),
}

_ID = re.compile(r"^(?=[^.]*\d)[0-9A-Za-z_-]{6,}$")     # names that carry an id: w2a27ad, 0000123-ab


def normalize(rel: str) -> str:
    """inbox/00000123-abcdef01.json → inbox/*.json; wp/w-1a2b3c4d/result → wp/*/result."""
    parts = []
    for part in Path(rel).parts:
        stem, dot, ext = part.partition(".")
        if _ID.match(stem):
            part = "*" + (dot + ext if dot else "")
        parts.append(part)
    return "/".join(parts)


def _component(frames):
    for frame in frames:
        path = Path(frame.filename)
        try:
            rel = path.resolve().relative_to(PROJECT)
        except (ValueError, OSError):
            continue
        module = ".".join(rel.with_suffix("").parts)
        if module.startswith(PLUMBING) or module.startswith("tests"):
            continue
        return module
    return None


def patch_pathlib(**hooks):
    """Python 3.10: pathlib keeps its own io.open/os.* in _NormalAccessor."""
    import pathlib
    accessor = getattr(pathlib, "_NormalAccessor", None)
    if accessor is None:
        return lambda: None
    saved = {n: accessor.__dict__[n] for n in hooks if n in accessor.__dict__}
    for n in saved:
        setattr(accessor, n, staticmethod(hooks[n]))
    def restore():
        for n, v in saved.items():
            setattr(accessor, n, v)
    return restore


class FileTrace:
    """Records (component, op, resource) for every file access under ``root``."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.events = []
        self._busy = False

    def _note(self, op, target):
        if self._busy:
            return
        self._busy = True
        try:
            try:
                path = Path(os.fspath(target)).resolve()
                rel = path.relative_to(self.root)
            except (TypeError, ValueError, OSError):
                return
            name = rel.name
            if name.endswith((".tmp", ".lock")):
                return                                    # temp files of atomic writes, locks
            if rel.parts and rel.parts[0] == "sim":
                rel = Path(*rel.parts[1:])                # the world's data root, as in symbiont_data
            component = _component(traceback.extract_stack()[:-2][::-1])
            if component is not None:
                self.events.append((component, op, normalize(str(rel))))
        finally:
            self._busy = False

    @contextlib.contextmanager
    def active(self):
        real_open, real_replace, real_rename = io.open, os.replace, os.rename
        real_unlink, real_remove = os.unlink, os.remove

        def traced_open(file, mode="r", *args, **kwargs):
            op = "write" if any(c in mode for c in "wax+") else "read"
            if not isinstance(file, int):
                self._note(op, file)
            return real_open(file, mode, *args, **kwargs)

        def traced_replace(src, dst, *args, **kwargs):
            self._note("write", dst)
            return real_replace(src, dst, *args, **kwargs)

        def traced_rename(src, dst, *args, **kwargs):
            self._note("delete", src)
            self._note("write", dst)
            return real_rename(src, dst, *args, **kwargs)

        def traced_unlink(path, *args, **kwargs):
            self._note("delete", path)
            return real_unlink(path, *args, **kwargs)

        io.open = builtins.open = traced_open
        os.replace, os.rename = traced_replace, traced_rename
        os.unlink = os.remove = traced_unlink
        restore_pathlib = patch_pathlib(open=traced_open, replace=traced_replace,
                                        rename=traced_rename, unlink=traced_unlink)
        try:
            yield self
        finally:
            restore_pathlib()
            io.open = builtins.open = real_open
            os.replace, os.rename = real_replace, real_rename
            os.unlink, os.remove = real_unlink, real_remove


# ------------------------------------------------------------ the flow

def _flow(w):
    """An ordinary day of the service, with both sides restarting on the way."""
    from core.service_desk import ServiceDesk
    from .world import cycle, new_gateway

    w.tg.message(1, "ka pl\nGamarjoba")
    cycle(w)
    (work, _), = w.desk.orders()
    wid = work["work_id"]
    if w.board.get(wid)["status"] == "created":
        w.board.start(wid)
    if w.board.get(wid)["status"] != "verified":
        w.board.submit_result(wid, b"Dzien dobry")
        w.board.verify(wid, confirmed_by_owner=True,
                       seen_sha256=w.board.get(wid)["proof"]["result_sha256"])
    w.tg.message(1, "Оплатил BLIK")
    cycle(w)
    w.desk.confirm_payment(wid, "BLIK-1", confirmed_by_owner=True)
    w.bot.flush_outbox()
    # Restart everything: what each part reads back is a joint across time.
    from core.autopilot import Autopilot
    from core.income_ledger import IncomeLedger
    from core.service_rules import ServiceRules
    from core.work import WorkBoard
    from .world import FakeLLM
    w.board = WorkBoard(w.root / "work.json", w.journal, w.root / "wp")
    w.rules = ServiceRules(w.root / "service_rules.json", w.journal)
    w.income = IncomeLedger(w.root / "income.json", w.journal)
    pilot = Autopilot(w.rules, w.board, lambda: FakeLLM(), w.journal)
    w.desk = ServiceDesk(w.root, w.rules, w.board, pilot, w.income, w.journal)
    w.bot = new_gateway(w)
    w.tg.message(2, "/help")
    cycle(w)


def trace_flow():
    from .world import build
    noise = io.StringIO()
    with tempfile.TemporaryDirectory(prefix="symbiont-joints-") as tmp, \
            contextlib.redirect_stdout(noise), contextlib.redirect_stderr(noise):
        tracer = FileTrace(tmp)
        with tracer.active():
            w = build(tmp)
            _flow(w)
        return tracer.events


# ------------------------------------------------------------ the map

def build_map(events):
    resources = {}
    for component, op, resource in events:
        entry = resources.setdefault(resource, {"write": set(), "read": set(), "delete": set()})
        entry[op].add(component)
    joints = []
    for resource, entry in sorted(resources.items()):
        writers, readers = entry["write"], entry["read"] | entry["delete"]
        if not writers:
            continue
        others = readers - writers
        kind = "между компонентами" if others else ("через перезапуск" if readers else "только запись")
        joints.append({"resource": resource, "kind": kind,
                       "writers": sorted(writers), "readers": sorted(entry["read"]),
                       "deleters": sorted(entry["delete"]), "covered_by": list(_covered(resource))})
    return joints


def _covered(resource):
    from fnmatch import fnmatch
    found = []
    for pattern, scenarios in COVERAGE.items():
        if fnmatch(resource, pattern):
            found += [s for s in scenarios if s not in found]
    return found


def joint_map():
    joints = build_map(trace_flow())
    crossing = [j for j in joints if j["kind"] != "только запись"]
    return {"version": VERSION, "action": "NONE",
            "semantics": "A map of observed data joints; observations, not permissions.",
            "joints": joints,
            "crossing": len(crossing),
            "uncovered": [j["resource"] for j in crossing if not j["covered_by"]]}


def _short(module):
    return module.replace("core.", "").replace("gateway.", "")


def report_ru(report):
    lines = [f"Карта стыков ({report['version']}) — по живому прогону заказа в полигоне", ""]
    for kind in ("между компонентами", "через перезапуск", "только запись"):
        group = [j for j in report["joints"] if j["kind"] == kind]
        if not group:
            continue
        lines.append(f"{kind.capitalize()}: {len(group)}")
        for j in group:
            mark = "✓" if j["covered_by"] else ("·" if kind == "только запись" else "✗")
            who = ", ".join(_short(m) for m in j["writers"])
            reads = ", ".join(_short(m) for m in j["readers"]) or "—"
            lines.append(f"  {mark} {j['resource']}")
            lines.append(f"      пишет: {who} · читает: {reads}"
                         + (f" · удаляет: {', '.join(_short(m) for m in j['deleters'])}" if j["deleters"] else ""))
            if j["covered_by"]:
                lines.append(f"      полигон: {', '.join(j['covered_by'])}")
        lines.append("")
    lines.append(f"Стыков с передачей данных: {report['crossing']}, "
                 f"из них полигон ещё не испытывает: {len(report['uncovered'])}")
    for resource in report["uncovered"]:
        lines.append(f"  ✗ {resource}")
    lines += ["", "✓ — полигон ломает этот стык; ✗ — стык есть, сбои на нём ещё не испытаны.",
              "Карта ничего не меняет: это наблюдение, а не разрешение."]
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    report = joint_map()
    print(json.dumps(report, ensure_ascii=False, indent=2) if "--json" in argv else report_ru(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
