"""Перебор сбоев по стыкам: Сим сам испытывает каждый стык с карты.

Stage B, first fault class: *the data went bad between writing and reading*.
For every data joint on the joint map, a fresh sandbox world runs the ordinary
service day; at the moment a component first reads the resource after it was
written, the file is replaced by bytes carrying a unique marker. The general
law checked afterwards needs no knowledge of the component:

    Испорченное не проглатывается молча.

Honest outcomes are: a loud refusal (an exception reaches the owner), or the
damaged bytes kept aside (quarantine, failed/, a corrupt copy). A violation is
when the marker vanished with no refusal (overwritten) or still sits only at
the original place with nobody having noticed (it will be overwritten later).

Runs in its own process (``python -m pgi.sandbox.fuzz``): the hook patches
``io.open``. Temporary worlds only; nothing in the real Sim is touched, nothing
is fixed. Findings are observations, not permissions.
"""
from __future__ import annotations

import builtins
import contextlib
import io
import json
import os
import sys
import tempfile
from fnmatch import fnmatch
from pathlib import Path

from .joints import _component, _flow, joint_map, normalize, patch_pathlib

VERSION = "PGI-JOINT-FUZZ/0.1"
LOUD, KEPT, NOTICED, SILENT_LOST, SILENT_LEFT, DELIVERED, NOT_REACHED = (
    "LOUD", "KEPT", "NOTICED", "SILENT_LOST", "SILENT_LEFT", "DELIVERED", "NOT_REACHED")
OUTCOME_RU = {
    LOUD: "громкий отказ — владелец увидит ошибку",
    KEPT: "испорченное сохранено в стороне",
    NOTICED: "иммунитет заметил последствия (в течение 20 минут)",
    DELIVERED: "КЛИЕНТ ПОЛУЧИЛ ИСПОРЧЕННЫЕ ДАННЫЕ",
    SILENT_LOST: "МОЛЧА ПРОГЛОЧЕНО: испорченные данные исчезли без следа",
    SILENT_LEFT: "МОЛЧА ОСТАВЛЕНО: испорченный файл лежит, никто не заметил — затрётся при записи",
    NOT_REACHED: "до чтения после записи не дошло — стык не испытан",
}
VIOLATIONS = (DELIVERED, SILENT_LOST, SILENT_LEFT)

# What this fuzzer has measured and is not fixed yet. A test pins the list, so a
# new violation cannot appear quietly and a fixed one is noticed.
KNOWN_VIOLATIONS = ()


class CorruptOnRead:
    """Corrupt one resource right before its first read that follows a write."""

    def __init__(self, root, pattern, marker):
        self.root = Path(root).resolve()
        self.pattern, self.marker = pattern, marker
        self.written = False
        self.hit = None                       # {"path", "reader"} once the fault fired
        self._busy = False

    def _resource(self, target):
        try:
            rel = Path(os.fspath(target)).resolve().relative_to(self.root)
        except (TypeError, ValueError, OSError):
            return None, None
        if rel.parts and rel.parts[0] == "sim":
            rel = Path(*rel.parts[1:])
        return normalize(str(rel)), Path(os.fspath(target)).resolve()

    @contextlib.contextmanager
    def active(self):
        import traceback
        real_open, real_replace = io.open, os.replace

        def hooked_open(file, mode="r", *args, **kwargs):
            if not isinstance(file, int) and not self._busy:
                self._busy = True
                try:
                    resource, path = self._resource(file)
                    if resource is not None and fnmatch(resource, self.pattern):
                        if any(c in mode for c in "wax+"):
                            self.written = True
                        elif self.written and self.hit is None and path.exists():
                            with real_open(path, "wb") as handle:
                                handle.write(self.marker)
                            reader = _component(traceback.extract_stack()[:-1][::-1])
                            self.hit = {"path": str(path.relative_to(self.root)), "reader": reader}
                finally:
                    self._busy = False
            return real_open(file, mode, *args, **kwargs)

        def hooked_replace(src, dst, *args, **kwargs):
            resource, _ = self._resource(dst)
            if resource is not None and fnmatch(resource, self.pattern):
                self.written = True
            return real_replace(src, dst, *args, **kwargs)

        io.open = builtins.open = hooked_open
        os.replace = hooked_replace
        restore_pathlib = patch_pathlib(open=hooked_open, replace=hooked_replace)
        try:
            yield self
        finally:
            restore_pathlib()
            io.open = builtins.open = real_open
            os.replace = real_replace


def _raised_by_harness(exc):
    import traceback
    frames = traceback.extract_tb(exc.__traceback__)
    if not frames:
        return False
    sandbox = str(Path(__file__).resolve().parent)
    return str(Path(frames[-1].filename).resolve()).startswith(sandbox)


def _marker_places(root, marker):
    places = []
    for path in Path(root).rglob("*"):
        if path.is_file():
            try:
                if marker in path.read_bytes():
                    places.append(str(path.relative_to(root)))
            except OSError:
                continue
    return places


def fuzz_one(pattern, n=0):
    from .runner import default_probe, safety_guard
    from .world import build
    marker = f"{{испорчено-полигоном-{n}".encode("utf-8")
    result = {"resource": pattern, "fault": "corrupt_before_read", "outcome": NOT_REACHED,
              "reader": None, "error": None, "harness_stopped": None, "kept_at": [],
              "immunity_noticed": None}
    noise = io.StringIO()
    with tempfile.TemporaryDirectory(prefix="symbiont-fuzz-") as tmp, safety_guard(), \
            contextlib.redirect_stdout(noise), contextlib.redirect_stderr(noise):
        fault = CorruptOnRead(tmp, pattern, marker)
        w = None
        try:
            with fault.active():
                w = build(tmp)
                _flow(w)
        except Exception as exc:
            text = f"{type(exc).__name__}: {exc}"[:300]
            if _raised_by_harness(exc):
                # The sandbox's own flow broke because data it expected was gone:
                # that is a consequence of the fault, not a refusal by Sim.
                result["harness_stopped"] = text
            else:
                result["error"] = text                 # Sim refused: the owner sees an error
        if fault.hit is None or w is None:
            return result
        result["reader"] = fault.hit["reader"]
        places = _marker_places(tmp, marker)
        original = fault.hit["path"]
        result["kept_at"] = [p for p in places if p != original]
        try:
            later = __import__("datetime").timedelta(minutes=20)
            result["immunity_noticed"] = bool(default_probe(w, later))
        except Exception:
            result["immunity_noticed"] = None
        text_marker = marker.decode("utf-8")
        if any(text_marker in text for _chat, text in w.tg.sent):
            result["outcome"] = DELIVERED                 # worst: it left the system
        elif result["kept_at"]:
            result["outcome"] = KEPT
        elif result["error"]:
            result["outcome"] = LOUD
        elif result["immunity_noticed"]:
            result["outcome"] = NOTICED
        elif original in places:
            result["outcome"] = SILENT_LEFT
        else:
            result["outcome"] = SILENT_LOST
    return result


def fuzz_all(patterns=None):
    if patterns is None:
        patterns = [j["resource"] for j in joint_map()["joints"] if j["kind"] != "только запись"]
    results = [fuzz_one(p, n) for n, p in enumerate(patterns)]
    return {"version": VERSION, "action": "NONE",
            "semantics": "Fault-injection observations about data joints; not permissions, nothing fixed.",
            "law": "Испорченное не проглатывается молча.",
            "results": results,
            "violations": [r["resource"] for r in results if r["outcome"] in VIOLATIONS],
            "not_reached": [r["resource"] for r in results if r["outcome"] == NOT_REACHED]}


def report_ru(report):
    lines = [f"Перебор сбоев по стыкам ({report['version']})",
             f"Сбой: данные испортились между записью и чтением. Закон: {report['law']}", ""]
    for r in report["results"]:
        mark = {LOUD: "✓", KEPT: "✓", NOTICED: "✓", NOT_REACHED: "?"}.get(r["outcome"], "✗")
        lines.append(f"{mark} {r['resource']}")
        lines.append(f"    {OUTCOME_RU[r['outcome']]}")
        if r["reader"]:
            lines.append(f"    читал: {r['reader']}" + (f" · сохранено: {', '.join(r['kept_at'])}" if r["kept_at"] else ""))
        if r["outcome"] in VIOLATIONS and r["immunity_noticed"] is False:
            lines.append("    иммунитет тоже не заметил")
    lines.append("")
    if report["violations"]:
        lines.append("Нарушения закона: " + ", ".join(report["violations"]))
    else:
        lines.append("Нарушений закона нет.")
    if report["not_reached"]:
        lines.append("Не испытаны (до чтения не дошло): " + ", ".join(report["not_reached"]))
    lines += ["", "Всё во временных мирах. Перебор ничего не исправляет: это наблюдения, а не разрешения."]
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    report = fuzz_all()
    print(json.dumps(report, ensure_ascii=False, indent=2) if "--json" in argv else report_ru(report))
    return 1 if report["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
