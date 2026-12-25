"""Fault drill: Symbiont damages COPIES of its own data and watches how it starts.

The drill never touches the live data folder. It copies it into a temporary
directory, breaks one file at a time (delete, empty, cut in half, garbage in the
middle), starts Symbiont on that copy in a separate process and compares what it
sees with a clean start of the same copy.

It knows no list of expected answers. Files are discovered by walking the data
folder, and findings come only from general rules:

* RULE-NO-SILENT-LOSS       stored history or records shrink, and nothing says so;
* RULE-NO-SILENT-DISABLE    a component that was on is off, and nothing says why;
* RULE-NO-SILENT-OVERWRITE  the damaged bytes are gone from the folder, and
                            nothing says so (the owner's data was replaced);
* RULE-NO-SILENT-CHANGE     an identity-like value changes, and nothing says so;
* RULE-STABLE-ACROSS-RESTARTS  an identity-like value changes between two clean starts;
* RULE-STOP-NEEDS-REASON    start-up stops with an error that is not a declared
                            protective refusal (integrity / identity / verification).

Findings are hypotheses ("suspicion"), never facts and never permissions: the
drill proposes nothing and changes nothing. Recording them in Immune Memory and
anchoring them in SIS is a separate, explicit step.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "SSS-FAULT-DRILL/0.1"
FAULTS = ("delete", "empty", "truncate_half", "garbage_middle")
SKIP_SUFFIXES = (".lock", ".tmp", "-wal", "-shm", "-journal")
SKIP_PARTS = ("immune_reports",)
PROTECTIVE_WORDS = ("Integrity", "Identity", "Verification")
COUNTERS = ("memories", "journal_events", "immune_evidence", "sis_anchors")
COMPONENTS = ("immune_memory", "sis", "tsk", "shadow", "node_identity")
IDENTITY_VALUES = ("identity", "node_id", "device", "profile_name")

# A loss counts as explained only by a message about the SAME part. Lesson from
# the first drill on the owner's phone: a TSK complaint ("pin missing") once hid
# the loss of the whole journal, because any message used to count.
TOPIC_WORDS = {
    "memories": ("memory", "памят"),
    "journal_events": ("journal", "events.log", "журнал"),
    "immune_evidence": ("immune", "иммун", "sis"),
    "sis_anchors": ("sis", "anchor", "якор"),
    "immune_memory": ("immune", "иммун"),
    "sis": ("sis",),
    "tsk": ("tsk",),
    "shadow": ("shadow", "sca-1", "sca1", "continuity"),
    "node_identity": ("node", "узл"),
}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------
# Probe: runs in a separate process, on one data copy
# --------------------------------------------------------------------------

def probe(data_root: str, project_root: str) -> dict:
    sys.path.insert(0, project_root)
    out: dict[str, Any] = {"started": False}
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            import symbiont_core as sc
            sym = sc.Symbiont(Path(data_root), show_recovery_phrase=False)
    except BaseException as exc:  # noqa: BLE001 - the drill must see every refusal
        out["stop_type"] = type(exc).__name__
        out["stop_message"] = str(exc)[:300]
        return out
    out["started"] = True

    def safe(fn, default=None):
        try:
            return fn()
        except Exception:
            return default

    events = safe(sym.journal.all_events, None)
    out["journal_events"] = len(events) if isinstance(events, list) else None
    out["memories"] = safe(sym.memory.count)
    immune = getattr(sym, "immune_memory", None)
    out["immune_evidence"] = safe(lambda: len(immune.list_evidence())) if immune else None
    sis = getattr(sym, "sis_integrity", None)
    out["sis_anchors"] = safe(lambda: len(sis.ledger.entries())) if sis else None
    out["components"] = {
        "immune_memory": immune is not None,
        "sis": sis is not None,
        "tsk": getattr(sym, "tsk", None) is not None,
        "shadow": getattr(sym, "continuity_shadow", None) is not None,
        "node_identity": getattr(sym, "scp_identity", None) is not None,
    }
    out["errors"] = {
        name: str(value)[:200]
        for name, value in {
            "immune_memory": getattr(sym, "immune_memory_error", None),
            "sis": getattr(sym, "sis_integrity_error", None),
            "tsk": getattr(sym, "tsk_initialization_error", None),
            "shadow": getattr(sym, "continuity_shadow_error", None),
        }.items() if value
    }
    faults_fn = getattr(sym, "startup_faults", None)
    out["reported_faults"] = safe(faults_fn, []) if callable(faults_fn) else []
    out["failure_events"] = sorted({
        str(e.get("type")) for e in (events or [])
        if any(word in str(e.get("type", "")) for word in ("failed", "error", "missing", "corrupt"))
    })
    out["identity"] = safe(sym.identity.id)
    out["node_id"] = safe(lambda: sym.scp_identity.node_id) if sym.scp_identity else None
    out["device"] = safe(sym.devices.this_device)
    out["profile_name"] = safe(sym.profile.name)
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        safe(sym.close)
    return out


# --------------------------------------------------------------------------
# Drill
# --------------------------------------------------------------------------

class FaultDrill:
    def __init__(self, project_root, data_root, *, timeout_seconds=120, python=None, env=None):
        self.project = Path(project_root).resolve()
        self.data = Path(data_root).resolve()
        if not self.data.is_dir():
            raise ValueError("data root must be an existing directory")
        self.timeout = int(timeout_seconds)
        self.python = python or sys.executable
        self.env = dict(os.environ if env is None else env)

    def discover_files(self, root: Path) -> list[str]:
        found = []
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            if any(part in SKIP_PARTS for part in path.relative_to(root).parts):
                continue
            if rel.endswith(SKIP_SUFFIXES) or ".corrupt-" in rel or rel.startswith("."):
                continue
            if any(part.startswith(".") for part in path.relative_to(root).parts):
                continue
            found.append(rel)
        return found

    @staticmethod
    def _damage(path: Path, kind: str) -> bytes | None:
        if kind == "delete":
            path.unlink()
            return None
        data = path.read_bytes()
        if kind == "empty":
            damaged = b""
        elif kind == "truncate_half":
            damaged = data[: len(data) // 2]
        else:
            damaged = bytearray(data if len(data) >= 8 else data + b"\x00" * 8)
            mid = len(damaged) // 2
            damaged[mid:mid + 8] = b"\xff\x00DRILL\x00"
            damaged = bytes(damaged)
        path.write_bytes(damaged)
        return damaged

    def _probe(self, root: Path) -> dict:
        code = (
            "import json,sys;sys.path.insert(0,sys.argv[3]);"
            "from fault_drill import probe;"
            "print('DRILL-RESULT '+json.dumps(probe(sys.argv[1],sys.argv[2]),ensure_ascii=False))"
        )
        here = str(Path(__file__).resolve().parent)
        try:
            proc = subprocess.run(
                [self.python, "-c", code, str(root), str(self.project), here],
                capture_output=True, text=True, timeout=self.timeout,
                cwd=str(root.parent), env=self.env, check=False,
            )
        except subprocess.TimeoutExpired:
            return {"started": False, "stop_type": "Timeout", "stop_message": "start-up did not finish"}
        for line in reversed(proc.stdout.splitlines()):
            if line.startswith("DRILL-RESULT "):
                return json.loads(line[len("DRILL-RESULT "):])
        return {"started": False, "stop_type": "ProbeFailed", "stop_message": proc.stderr[-300:]}

    @staticmethod
    def _new_messages(base: dict, obs: dict, new_failure_events) -> list[str]:
        base_errors = base.get("errors") or {}
        messages = [f"{k}: {v}" for k, v in (obs.get("errors") or {}).items() if base_errors.get(k) != v]
        messages += [m for m in (obs.get("reported_faults") or [])
                     if m not in set(base.get("reported_faults") or [])]
        messages += list(new_failure_events or [])
        return [m.lower() for m in messages]

    @staticmethod
    def _explains(messages: list[str], topic: str) -> bool:
        words = TOPIC_WORDS.get(topic, (topic,))
        return any(word in message for message in messages for word in words)

    def _judge(self, base: dict, obs: dict, rel: str, kind: str, damaged: bytes | None,
               case_root: Path, new_failure_events: list[str], unstable=()) -> list[dict]:
        findings = []
        messages = self._new_messages(base, obs, new_failure_events)
        reported = bool(messages)

        def add(rule, detail, severity):
            findings.append({"rule_id": rule, "file": rel, "fault": kind,
                             "severity": severity, "detail": detail})

        if not obs.get("started"):
            stop = str(obs.get("stop_type"))
            if not any(word in stop for word in PROTECTIVE_WORDS):
                add("RULE-STOP-NEEDS-REASON",
                    f"start stopped with {stop}: {str(obs.get('stop_message'))[:160]}", "medium")
            return findings

        for counter in COUNTERS:
            before, after = base.get(counter), obs.get(counter)
            if (isinstance(before, int) and isinstance(after, int) and after < before
                    and not self._explains(messages, counter)):
                said = "nothing reported" if not reported else "only unrelated messages"
                add("RULE-NO-SILENT-LOSS", f"{counter}: {before} -> {after}, {said}", "high")
        for component in COMPONENTS:
            if (base.get("components") or {}).get(component) and not (obs.get("components") or {}).get(component):
                if component not in (obs.get("errors") or {}) and not self._explains(messages, component):
                    add("RULE-NO-SILENT-DISABLE", f"{component} was on and is now off, no reason given", "high")
        for name in IDENTITY_VALUES:
            if name in unstable:
                continue  # already reported once as RULE-STABLE-ACROSS-RESTARTS
            if base.get(name) not in (None, obs.get(name)) and not reported:
                add("RULE-NO-SILENT-CHANGE", f"{name} changed: {base.get(name)} -> {obs.get(name)}", "medium")
        if damaged is not None:
            target = case_root / rel
            still_there = target.exists() and target.read_bytes() == damaged
            kept_elsewhere = any(
                p.is_file() and p.read_bytes() == damaged
                for p in target.parent.glob(target.name + "*") if p != target
            ) if damaged else True
            if not still_there and not kept_elsewhere and not reported:
                add("RULE-NO-SILENT-OVERWRITE",
                    "the damaged file was replaced and its bytes are kept nowhere", "medium")
        return findings

    def run(self) -> dict:
        started_at = datetime.now(timezone.utc).isoformat()
        work = Path(tempfile.mkdtemp(prefix="sym-fault-drill-"))
        try:
            snapshot = work / "snapshot"
            shutil.copytree(self.data, snapshot)
            warm = work / "warm"
            shutil.copytree(snapshot, warm)
            first = self._probe(warm)            # first start may migrate/anchor
            shutil.rmtree(snapshot)
            shutil.copytree(warm, snapshot)      # drill from the warmed state
            base = self._probe(warm)
            findings: list[dict] = []
            cases = 0
            if not base.get("started"):
                return {"version": VERSION, "status": "UNKNOWN",
                        "reason": "clean copy does not start", "baseline": base,
                        "findings": [], "cases": 0, "started_at": started_at}
            unstable = set()
            for name in IDENTITY_VALUES:
                if first.get(name) is not None and base.get(name) not in (None, first.get(name)):
                    unstable.add(name)
                    findings.append({"rule_id": "RULE-STABLE-ACROSS-RESTARTS", "file": None,
                                     "fault": "none", "severity": "medium",
                                     "detail": f"{name} differs between two clean starts"})
            base_events = set(base.get("failure_events") or [])
            for rel in self.discover_files(snapshot):
                for kind in FAULTS:
                    case_root = work / "case"
                    if case_root.exists():
                        shutil.rmtree(case_root)
                    shutil.copytree(snapshot, case_root)
                    if not (case_root / rel).exists():
                        continue
                    damaged = self._damage(case_root / rel, kind)
                    obs = self._probe(case_root)
                    cases += 1
                    new_events = sorted(set(obs.get("failure_events") or []) - base_events)
                    findings.extend(self._judge(base, obs, rel, kind, damaged, case_root,
                                                new_events, unstable))
            return {
                "version": VERSION,
                "status": "FINDINGS" if findings else "NO_FINDINGS",
                "started_at": started_at,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "cases": cases,
                "files": len(self.discover_files(snapshot)),
                "baseline": {k: base.get(k) for k in ("memories", "journal_events", "immune_evidence",
                                                      "sis_anchors", "components")},
                "findings": findings,
                "live_data_untouched": True,
                "semantics": "Findings are unconfirmed hypotheses about start-up behaviour on damaged copies.",
                "action": "NONE",
            }
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # ----------------------------------------------------------------------
    # Recording into Immune Memory + SIS (explicit step)
    # ----------------------------------------------------------------------

    @staticmethod
    def record(report: dict, memory, sis_integrity) -> dict:
        if memory is None or sis_integrity is None:
            raise RuntimeError("ImmuneMemory and SISIntegrity are required to record drill evidence")
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from core.sss.immune_memory import Suspicions
        summary = {"version": report.get("version"), "cases": report.get("cases"),
                   "files": report.get("files"), "finding_count": len(report.get("findings") or []),
                   "status": report.get("status"), "started_at": report.get("started_at")}
        digest = _sha256(_canonical(summary).encode())

        def store(source_id, event_type, kind, text, incident, details, source_hash):
            evidence_id = memory.record_evidence(
                source_event_id=source_id, source_event_type=event_type,
                source_event_hash=source_hash, evidence_kind=kind,
                summary=text, incident_id=incident, details=details,
            )
            item = next((i for i in memory.list_evidence(incident_id=incident)
                         if i.get("evidence_id") == evidence_id), None)
            if item is None:
                raise RuntimeError("drill evidence could not be retrieved")
            sis_integrity.anchor_evidence(item)
            return evidence_id

        store("immune-drill-run-" + digest, "immune.drill.completed", "fact",
              "Fault drill completed on temporary copies", digest, summary, digest)
        suspicions, now = Suspicions(memory, sis_integrity), set()
        for finding in report.get("findings") or []:
            identity = _sha256(_canonical({k: finding.get(k) for k in ("rule_id", "file", "fault")}).encode())
            suspicions.found(
                identity, source_id="immune-drill-finding-" + identity, event_type="immune.drill.finding.candidate",
                source_hash=_sha256(_canonical(finding).encode()),
                summary=f"Unconfirmed drill finding: {finding.get('rule_id')} on {finding.get('file')} "
                        f"({finding.get('fault')})",
                details={**finding, "status": "candidate"})
            now.add(identity)
        # Only this drill's own findings, and only if it really ran. The network drill names what it tried.
        tried = report.get("exercised")

        def mine(item):
            file = item["details"].get("file") or ""
            return "rule_id" in item["details"] and (file in tried if tried is not None else not file.startswith("p2p:"))
        ran = report.get("status") in ("FINDINGS", "NO_FINDINGS") and report.get("cases")
        closed = sum(suspicions.gone(identity, str(report.get("version")))
                     for identity, item in suspicions.open("immune.drill.finding").items()
                     if identity not in now and mine(item)) if ran else 0
        return {"summary_digest": digest, "findings_recorded": len(report.get("findings") or []),
                "findings_closed": closed, "anchored": True}


if __name__ == "__main__":
    print("DRILL-RESULT " + json.dumps(probe(sys.argv[1], sys.argv[2]), ensure_ascii=False))
