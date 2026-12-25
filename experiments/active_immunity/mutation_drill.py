"""Mutation drill: Symbiont damages a COPY of its own code and checks whether
its tests (the immune system's antibodies) notice.

The live project tree is never modified. The drill copies the project into a
temporary directory, changes one small thing at a time (``==`` → ``!=``,
``and`` → ``or``, ``True`` → ``False``, a number +1, ``return x`` → ``return None``,
dropping a ``not``) and runs only the tests that actually execute that line.

* killed    — a test failed: the antibodies work for this spot;
* survived  — every test stayed green: a blind spot (RULE-TESTS-MISS-MUTATION);
* uncovered — no test executes the line at all (RULE-NO-TESTS-FOR-LINE).

Findings are suspicions, never facts and never permissions. Some survivors are
harmless ("equivalent mutants": the change does not alter behaviour). The drill
proposes nothing and changes nothing; recording findings in Immune Memory and
anchoring them in SIS is a separate, explicit step.

Which tests run which line is learned once with ``coverage`` (if installed) and
cached by a hash of the code; without ``coverage`` the drill falls back to the
tests that import the module.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tokenize
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.sss.immune_memory import Suspicions  # noqa: E402

VERSION = "SSS-MUTATION-DRILL/0.1"

# Protective code first: rights, handshakes, keys, money, transfer, Law.
DEFAULT_MODULES = (
    "core/permission_gate.py", "core/node_handshake.py", "core/security_bootstrap.py",
    "core/crypto_protocol.py", "core/peer_security.py", "tsk.py",
    "core/economy.py", "core/income_ledger.py", "core/work.py",
    "core/transfer.py", "core/law.py", "core/memory_integrity.py",
)
SWAP = {"==": "!=", "!=": "==", "<": "<=", "<=": "<", ">": ">=", ">=": ">",
        "and": "or", "or": "and", "True": "False", "False": "True",
        "+": "-", "-": "+", "break": "continue", "continue": "break"}
COPY_IGNORE = (".git", "__pycache__", "symbiont_data*", "immune_reports", ".pytest_cache",
               "*.symtr", ".coverage*")
VACCINES = "tests/immune"                   # тесты, которые написала модель и принял владелец: heal_*.py.txt
TEST_TIMEOUT = 180
MAX_TESTS_PER_MUTANT = 250


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


RUNTIME_PACKAGES = ("core", "pgi")          # pgi — внутри проекта с 12.12.2026


def runtime_modules(project: Path) -> list[str]:
    mods = []
    for package in RUNTIME_PACKAGES:
        if (project / package).is_dir():
            mods += sorted(p.relative_to(project).as_posix() for p in (project / package).rglob("*.py")
                           if "__pycache__" not in p.parts)
    return mods + [m for m in ("symbiont_core.py", "tsk.py") if (project / m).is_file()]


def expand_modules(project: Path, names) -> list[str]:
    """«pgi» или «core/sce» → все .py внутри; файл — как есть."""
    out = []
    known = set(runtime_modules(project))
    for name in names:
        name = str(name).strip().rstrip("/")
        path = project / name
        if path.is_dir():
            out += [m for m in sorted(known) if m.startswith(name + "/")]
        elif path.is_file():
            out.append(name)
        else:
            raise FileNotFoundError(name)
    return list(dict.fromkeys(out))


def code_hash(project: Path) -> str:
    h = hashlib.sha256()
    files = runtime_modules(project) + sorted(
        p.relative_to(project).as_posix() for p in (project / "tests").rglob("*.py"))
    for rel in files:
        h.update(rel.encode())
        h.update((project / rel).read_bytes())
    return h.hexdigest()


def vaccines(project: Path, module: str) -> list[str]:
    """Tests written for this module by a model and accepted by the owner. They run in the cage only, so neither
    coverage nor the import map can see them; the first line of the file names the module.

    A mutated cage is never given the model's code."""
    if module == "pgi/sandbox/cage.py":
        return []
    return [f"tests/test_immune_cage.py::test_vaccine[{path.name.split('.')[0]}]"
            for path in sorted((project / VACCINES).glob("heal_*.py.txt"))
            if path.read_text(encoding="utf-8").startswith(f"# module: {module}\n")]


# ------------------------------------------------------------------ mutation points

def mutation_points(source: str) -> list[dict]:
    """Token-level mutation points: {line, col, end, old, new}."""
    lines = source.splitlines(keepends=True)
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError):
        return []
    points = []
    for i, t in enumerate(toks):
        prev = toks[i - 1] if i else None
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        row = t.start[0]
        text = lines[row - 1] if row - 1 < len(lines) else ""
        if text.strip().startswith(("@", "import ", "from ", "def ", "class ")):
            continue
        s = t.string

        def add(col, end, old, new):
            points.append({"line": row, "col": col, "end": end, "old": old, "new": new})

        if t.type == tokenize.OP and s in SWAP:
            if s in "+-":
                if prev is None or not (prev.type in (tokenize.NAME, tokenize.NUMBER, tokenize.STRING)
                                        or prev.string in (")", "]", "}")):
                    continue
                if prev.type == tokenize.NAME and prev.string in (
                        "return", "in", "and", "or", "not", "if", "else", "lambda", "yield"):
                    continue
                if nxt is not None and nxt.string == "=":
                    continue
            add(t.start[1], t.end[1], s, SWAP[s])
        elif t.type == tokenize.NAME and s in ("and", "or", "True", "False", "break", "continue"):
            add(t.start[1], t.end[1], s, SWAP[s])
        elif t.type == tokenize.NAME and s == "not":
            if (prev is not None and prev.string == "is") or (nxt is not None and nxt.string == "in"):
                continue
            if t.end[1] < len(text) and text[t.end[1]] == " ":
                add(t.start[1], t.end[1] + 1, "not ", "")
        elif t.type == tokenize.NUMBER and re.fullmatch(r"\d+", s):
            add(t.start[1], t.end[1], s, str(int(s) + 1))
        elif t.type == tokenize.NAME and s == "return" and nxt is not None \
                and nxt.type not in (tokenize.NEWLINE, tokenize.NL, tokenize.COMMENT):
            line_end = len(text.rstrip("\r\n"))
            rest = text[t.end[1]:line_end]
            if rest.strip() and rest.strip() != "None" and nxt.start[0] == row \
                    and not rest.rstrip().endswith(("(", "[", "{", ",", "\\", ":")) \
                    and rest.count("(") == rest.count(")") and rest.count("[") == rest.count("]") \
                    and rest.count("{") == rest.count("}"):
                add(t.end[1], line_end, rest, " None")
    return points


def apply_point(source: str, point: dict) -> str | None:
    lines = source.splitlines(keepends=True)
    row = point["line"] - 1
    if row >= len(lines):
        return None
    text = lines[row]
    if text[point["col"]:point["end"]] != point["old"]:
        return None
    lines[row] = text[:point["col"]] + point["new"] + text[point["end"]:]
    return "".join(lines)


def point_id(module: str, point: dict, line_text: str) -> str:
    return _sha256(_canonical({"module": module, "old": point["old"], "new": point["new"],
                               "col": point["col"], "text": line_text.strip()}).encode())[:16]


# ------------------------------------------------------------------ the drill

class MutationDrill:
    def __init__(self, project: str | Path, report_dir: str | Path, *, python: str | None = None,
                 test_timeout: int = TEST_TIMEOUT, log=None):
        self.project = Path(project).resolve()
        self.report_dir = Path(report_dir)
        self.python = python or sys.executable
        self.test_timeout = test_timeout
        self.log = log or (lambda msg: None)

    # ---------------------------------------------------------- copies

    def _copy(self, dst: Path):
        shutil.copytree(self.project, dst, ignore=shutil.ignore_patterns(*COPY_IGNORE))
        return dst

    def _env(self):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
        env.pop("SYMBIONT_IMMUNITY_AUTONOMOUS", None)
        return env

    # ---------------------------------------------------------- which tests run which line

    @staticmethod
    def coverage_available() -> bool:
        try:
            import coverage  # noqa: F401
            return True
        except Exception:
            return False

    def _cache_path(self):
        return self.report_dir / "mutation_coverage_cache.json"

    def test_map(self, workdir: Path) -> dict:
        """{"mode": "coverage"|"imports", "lines": {module: {line: [test ids]}}}"""
        digest = code_hash(self.project)
        cache = self._cache_path()
        if cache.is_file():
            try:
                data = json.loads(cache.read_text(encoding="utf-8"))
                if data.get("code_hash") == digest:
                    return data
            except Exception:
                pass
        if self.coverage_available():
            data = self._coverage_map(workdir)
        else:
            data = self._import_map(workdir)
        data["code_hash"] = digest
        self.report_dir.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, cache)
        return data

    def _coverage_map(self, workdir: Path) -> dict:
        self.log("учусь, какой тест какую строку проверяет (один раз для этой версии кода)…")
        rc = workdir / ".mutation_coveragerc"
        data_file = workdir / ".coverage_mutation"
        mods = runtime_modules(workdir)
        rc.write_text("[run]\ndynamic_context = test_function\n"
                      f"data_file = {data_file}\n"
                      "source = " + ",".join([p for p in RUNTIME_PACKAGES if (workdir / p).is_dir()]
                                             + ["symbiont_core", "tsk"]) + "\n", encoding="utf-8")
        subprocess.run([self.python, "-m", "coverage", "run", f"--rcfile={rc}", "-m", "pytest",
                        "-q", "-p", "no:cacheprovider", "tests"],
                       cwd=workdir, env=self._env(), capture_output=True, text=True, timeout=3 * 3600)
        import coverage
        cov = coverage.Coverage(data_file=str(data_file))
        cov.load()
        cdata = cov.get_data()
        lines: dict[str, dict[str, list[str]]] = {}
        index = self._test_index(workdir)
        for measured in cdata.measured_files():
            try:
                rel = Path(measured).resolve().relative_to(workdir.resolve()).as_posix()
            except ValueError:
                continue
            if rel not in mods:
                continue
            per_line = {}
            for ln, ctxs in cdata.contexts_by_lineno(measured).items():
                tests = sorted({t for t in (self._ctx_to_test(c, index) for c in ctxs) if t})
                if tests:
                    per_line[str(ln)] = tests
            lines[rel] = per_line
        return {"mode": "coverage", "lines": lines}

    @staticmethod
    def _test_index(workdir: Path) -> dict[str, str]:
        """Имя тестового модуля → путь, включая подпапки (tests/pgi_kit/…)."""
        index = {}
        for path in sorted((workdir / "tests").rglob("test_*.py")):
            if "__pycache__" in path.parts:
                continue
            index.setdefault(path.stem, path.relative_to(workdir).as_posix())
        return index

    @staticmethod
    def _ctx_to_test(ctx: str, index: dict[str, str]) -> str | None:
        parts = [p for p in ctx.split(".") if p]
        while parts and parts[0] not in index and parts[0] in ("tests", "pgi_kit"):
            parts = parts[1:]
        if len(parts) < 2 or parts[0] not in index:
            return None
        return index[parts[0]] + "::" + "::".join(parts[1:])

    def _import_map(self, workdir: Path) -> dict:
        """Without coverage: a module is tested by the test files that import it."""
        self.log("coverage не установлен — грубый режим: тесты, которые импортируют модуль")
        by_module: dict[str, list[str]] = {}
        tests = sorted(self._test_index(workdir).values())
        for mod in runtime_modules(workdir):
            dotted = mod[:-3].replace("/", ".")
            if dotted.endswith(".__init__"):
                dotted = dotted[: -len(".__init__")]
            short = dotted.split(".")[-1]
            users = []
            for t in tests:
                text = (workdir / t).read_text(encoding="utf-8", errors="ignore")
                package = dotted.split(".")[0]
                # A test also reaches a module through its sub-package's __init__
                # (``from pgi.contracts import X`` exercises pgi/contracts/*.py).
                parents = [".".join(dotted.split(".")[:i]) for i in range(2, dotted.count(".") + 1)]
                pattern = rf"\b{re.escape(dotted)}\b|from {package}(\.\w+)* import .*\b{re.escape(short)}\b"
                if parents:
                    pattern += "|" + "|".join(rf"from {re.escape(x)} import\b" for x in parents)
                if re.search(pattern, text):
                    users.append(t)
            by_module[mod] = users
        return {"mode": "imports", "modules": by_module}

    @staticmethod
    def tests_for(test_map: dict, module: str, line: int) -> list[str]:
        if test_map.get("mode") == "coverage":
            return list(test_map.get("lines", {}).get(module, {}).get(str(line), []))
        return list(test_map.get("modules", {}).get(module, []))

    # ---------------------------------------------------------- run

    def _run_one(self, workdir: Path, module: str, original: str, point: dict, tests: list[str]):
        mutated = apply_point(original, point)
        if mutated is None:
            return "skip", 0.0
        try:
            compile(mutated, module, "exec")
        except SyntaxError:
            return "invalid", 0.0
        target = workdir / module
        target.write_text(mutated, encoding="utf-8")
        started = time.monotonic()
        try:
            proc = subprocess.run(
                [self.python, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "--no-header"] + tests,
                cwd=workdir, env=self._env(), capture_output=True, text=True, timeout=self.test_timeout)
            status = {0: "survived", 1: "killed", 2: "killed", 3: "killed"}.get(proc.returncode, "error")
            if proc.returncode in (4, 5):
                status = "error"
        except subprocess.TimeoutExpired:
            status = "killed"  # hang: the change broke something the tests waited on
        finally:
            target.write_text(original, encoding="utf-8")
        return status, round(time.monotonic() - started, 1)

    def run(self, *, modules=None, count: int = 20, seed: int | None = None,
            only: list[dict] | None = None) -> dict:
        """Run ``count`` sampled mutants over ``modules`` (or re-run ``only``)."""
        started_at = datetime.now(timezone.utc).isoformat()
        seed = int(seed if seed is not None else time.time())
        rng = random.Random(seed)
        modules = expand_modules(self.project, modules) if modules else \
            [m for m in DEFAULT_MODULES if (self.project / m).is_file()]
        report: dict[str, Any] = {"version": VERSION, "started_at": started_at, "seed": seed,
                                  "modules": modules, "results": [], "findings": []}
        with tempfile.TemporaryDirectory(prefix="sym-mutation-") as tmp:
            workdir = self._copy(Path(tmp) / "project")
            tmap = self.test_map(workdir)
            report["test_map_mode"] = tmap.get("mode")

            # 1. choose mutants
            chosen: list[tuple[str, dict]] = []
            uncovered_points = covered_points = 0
            if only:
                for item in only:
                    chosen.append((item["module"], item["point"]))
            else:
                pool = []
                for mod in modules:
                    src = (workdir / mod).read_text(encoding="utf-8")
                    for p in mutation_points(src):
                        if self.tests_for(tmap, mod, p["line"]):
                            covered_points += 1
                            pool.append((mod, p))
                        else:
                            uncovered_points += 1
                rng.shuffle(pool)
                chosen = pool[:max(0, int(count))]
            report["points_covered"] = covered_points
            report["points_uncovered"] = uncovered_points

            # 2. run
            sources = {}
            for n, (mod, p) in enumerate(chosen, 1):
                if mod not in sources:
                    sources[mod] = (workdir / mod).read_text(encoding="utf-8")
                original = sources[mod]
                line_text = original.splitlines()[p["line"] - 1] if p["line"] <= len(original.splitlines()) else ""
                tests = self.tests_for(tmap, mod, p["line"])
                if len(tests) > MAX_TESTS_PER_MUTANT:
                    tests = sorted(random.Random(seed + p["line"]).sample(tests, MAX_TESTS_PER_MUTANT))
                tests += vaccines(workdir, mod)
                if not tests:
                    status, secs = "uncovered", 0.0
                else:
                    self.log(f"  мутация {n}/{len(chosen)}: {mod}:{p['line']}")
                    status, secs = self._run_one(workdir, mod, original, p, tests)
                result = {"id": point_id(mod, p, line_text), "module": mod, "line": p["line"],
                          "old": p["old"], "new": p["new"], "point": p,
                          "source_line": line_text.strip()[:200], "tests": len(tests),
                          "status": status, "seconds": secs}
                report["results"].append(result)
                if status == "survived":
                    report["findings"].append({
                        "rule_id": "RULE-TESTS-MISS-MUTATION", "id": result["id"], "module": mod,
                        "line": p["line"], "change": f"{p['old'].strip() or '·'} → {p['new'].strip() or '·'}",
                        "source_line": result["source_line"], "tests_run": len(tests)})
                elif status == "uncovered":
                    report["findings"].append({
                        "rule_id": "RULE-NO-TESTS-FOR-LINE", "id": result["id"], "module": mod,
                        "line": p["line"], "change": f"{p['old'].strip() or '·'} → {p['new'].strip() or '·'}",
                        "source_line": result["source_line"], "tests_run": 0})

        decided = [r for r in report["results"] if r["status"] in ("killed", "survived")]
        killed = sum(r["status"] == "killed" for r in decided)
        report["killed"] = killed
        report["survived"] = len(decided) - killed
        report["score"] = round(100 * killed / len(decided), 1) if decided else None
        report["status"] = "COMPLETED"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        return report

    # ---------------------------------------------------------- history

    def previous_reports(self) -> list[Path]:
        return sorted(self.report_dir.glob("mutation-drill-*.json"))

    def last_survivors(self) -> list[dict]:
        for path in reversed(self.previous_reports()):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            return [{"module": r["module"], "point": r["point"]}
                    for r in data.get("results", []) if r.get("status") == "survived"]
        return []

    def last_score(self):
        for path in reversed(self.previous_reports()):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if data.get("score") is not None and not data.get("rerun"):
                return data["score"]
        return None

    # ---------------------------------------------------------- evidence

    @staticmethod
    def record(report: dict, memory, sis_integrity) -> dict:
        if memory is None or sis_integrity is None:
            raise RuntimeError("ImmuneMemory and SISIntegrity are required to record drill evidence")
        summary = {"version": report.get("version"), "started_at": report.get("started_at"),
                   "seed": report.get("seed"), "score": report.get("score"),
                   "killed": report.get("killed"), "survived": report.get("survived"),
                   "finding_count": len(report.get("findings") or []), "status": report.get("status")}
        digest = _sha256(_canonical(summary).encode())

        def store(source_id, event_type, kind, text, incident, details, source_hash):
            evidence_id = memory.record_evidence(
                source_event_id=source_id, source_event_type=event_type,
                source_event_hash=source_hash, evidence_kind=kind,
                summary=text, incident_id=incident, details=details)
            item = next((i for i in memory.list_evidence(incident_id=incident)
                         if i.get("evidence_id") == evidence_id), None)
            if item is None:
                raise RuntimeError("drill evidence could not be retrieved")
            sis_integrity.anchor_evidence(item)
            return evidence_id

        store("immune-mutation-run-" + digest, "immune.mutation_drill.completed", "fact",
              "Mutation drill completed on a temporary copy of the code", digest, summary, digest)
        suspicions, recorded = Suspicions(memory, sis_integrity), 0

        def identity_of(rule_id, point):
            return _sha256(_canonical({"rule_id": rule_id, "id": point}).encode())

        for finding in report.get("findings") or []:
            identity = identity_of(finding.get("rule_id"), finding.get("id"))
            suspicions.found(
                identity, source_id="immune-mutation-finding-" + identity,
                event_type="immune.mutation_drill.finding.candidate", source_hash=_sha256(_canonical(finding).encode()),
                summary=f"Unconfirmed: tests may miss a change in {finding.get('module')}:{finding.get('line')}",
                details={**finding, "status": "candidate"})
            recorded += 1
        # The same change is noticed now (or at least some test reaches the line): that suspicion is over.
        over = {"killed": ("RULE-TESTS-MISS-MUTATION", "RULE-NO-TESTS-FOR-LINE"), "survived": ("RULE-NO-TESTS-FOR-LINE",)}
        closed = sum(suspicions.gone(identity_of(rule, result.get("id")), f"{VERSION}, seed {report.get('seed')}")
                     for result in report.get("results") or [] for rule in over.get(result.get("status"), ()))
        return {"summary_digest": digest, "findings_recorded": recorded, "findings_closed": closed, "anchored": True}
