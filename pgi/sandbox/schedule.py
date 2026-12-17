"""The immune system drills itself: the sandbox on a schedule, in its own process.

Why a separate process: the sandbox's safety guard refuses network calls and
captures output for the whole Python process. Inside the living Sim that would
cut the language model, P2P and the gateway off for the duration of a run.
A child process keeps the sandbox's guard to the sandbox.

When it runs: when the code has changed since the last run (a regression is
most likely then), and otherwise at most once a day. Results go to
``<root>/sandbox_runs``, apart from Sim's memory. Nothing is ever fixed here.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
CODE_DIRS = ("core", "gateway", "pgi", "ui")
CODE_FILES = ("symbiont_core.py", "tsk.py")
EVERY_SECONDS = 24 * 3600
TIMEOUT_SECONDS = 600


def code_fingerprint(project=PROJECT) -> str:
    """sha256 over the code the immune system is drilling (not data, not tests)."""
    digest = hashlib.sha256()
    paths = [Path(project) / f for f in CODE_FILES]
    for folder in CODE_DIRS:
        paths += sorted((Path(project) / folder).rglob("*.py"))
    for path in sorted(p for p in paths if p.is_file()):
        digest.update(str(path.relative_to(project)).encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


class SandboxSchedule:
    def __init__(self, root, project=PROJECT, every=EVERY_SECONDS, clock=time.time, runner=None,
                 extend=None):
        self.dir = Path(root) / "sandbox_runs"
        self.state_path = self.dir / "schedule.json"
        self.project = Path(project)
        self.every = every
        self.clock = clock
        self.runner = runner or self._subprocess
        # extend(report, previous_summary) -> (extra summary fields, extra "worse" items).
        # Lets pgi.sandbox.drill add the attack polygon to the same drill and the same record.
        self.extend = extend

    def _state(self):
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def due(self):
        """(due?, why) — 'code_changed', 'daily', 'first' or ''."""
        state = self._state()
        if not state:
            return True, "first"
        if state.get("code") != code_fingerprint(self.project):
            return True, "code_changed"
        if self.clock() - float(state.get("at") or 0) >= self.every:
            return True, "daily"
        return False, ""

    def _subprocess(self):
        done = subprocess.run([sys.executable, "-m", "pgi.sandbox", "--json", "--save", str(self.dir)],
                              cwd=str(self.project), capture_output=True, text=True,
                              timeout=TIMEOUT_SECONDS)
        return json.loads(done.stdout)

    def run(self, force=False):
        """Run if due. Returns a summary for the immunity cycle, or None if not due."""
        due, why = self.due()
        if not (due or force):
            return None
        previous = self.last()
        code = code_fingerprint(self.project)
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            report = self.runner()
        except Exception as exc:
            summary = {"ran": False, "why": why or "forced", "error": type(exc).__name__}
        else:
            change = report.get("compared_with_previous") or {}
            not_pass = {r["sid"]: r["status"] for r in report.get("results", []) if r.get("status") != "PASS"}
            if change and not change.get("unreadable"):
                # Only what got worse (or is new and failing) is news for the owner.
                news = sorted(set(change.get("worse") or []) | (set(change.get("new") or []) & set(not_pass)))
            else:
                news = sorted(not_pass)                    # first run: every failure is news
            summary = {"ran": True, "why": why or "forced", "passed": report.get("passed"),
                       "total": report.get("total"), "not_pass": not_pass,
                       "worse": [{"sid": s, "status": not_pass.get(s, "PASS")} for s in news],
                       "better": list(change.get("better") or [])}
            if self.extend is not None:
                extra, worse = self.extend(report, previous)
                summary.update(extra)
                summary["worse"] = summary["worse"] + list(worse)
        # Even a failed run is recorded, so a broken sandbox does not retry every cycle.
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"at": self.clock(), "code": code, "last": summary},
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.state_path)
        return summary

    def last(self):
        return self._state().get("last")
