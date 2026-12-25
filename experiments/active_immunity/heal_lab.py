"""Heal lab: Symbiont writes a test for a blind spot found by the mutation drill.

Order of the Law: detect → explain → propose → owner's "yes" → apply → independent check.

1. Take a surviving mutant (the tests did not notice the change).
2. Ask the owner's LLM for ONE pytest file that passes on the real code and
   fails on the mutated code.
3. Check the candidate in a disposable copy of the project:
   * static guard: only allowed imports, no eval/exec/open/os/subprocess, no
     absolute paths, no invisible characters. It only reads the text, so it is
     a first sieve, not a wall;
   * the cage (pgi.sandbox.cage): the only place where the model's code runs.
     No network, no commands, no files of the owner;
   * passes on the real code, twice (not flaky);
   * fails on the mutated code (it really catches the blind spot).
   On failure the error goes back to the model, up to ``attempts`` times.
4. A verified candidate waits for the owner. Only after the owner's "yes" is
   it written into tests/immune/ as heal_<id>.py.txt, then checked again in a
   fresh copy; if that check fails the file is removed again (automatic
   rollback). It is not a .py on purpose: pytest must not run it by itself.
   tests/test_immune_cage.py runs it, in the cage, for as long as it lives.

Only test files are ever written — the working code of Symbiont is not changed.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2])]
from mutation_drill import COPY_IGNORE, VACCINES, apply_point  # noqa: E402

from pgi.sandbox import cage  # noqa: E402

VERSION = "SSS-HEAL-LAB/0.2"
ALLOWED_IMPORTS = {
    "pytest", "core", "pgi", "symbiont_core", "tsk",
    "json", "math", "re", "pathlib", "types", "datetime", "decimal", "collections",
    "itertools", "functools", "hashlib", "hmac", "base64", "copy", "dataclasses",
    "typing", "unittest", "io", "time", "threading", "random", "string", "uuid",
    "secrets", "fractions", "statistics", "enum", "contextlib",
}
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__", "open", "input", "breakpoint",
                   "globals", "locals", "getattr", "setattr", "delattr", "vars"}
FORBIDDEN_ATTRS = {"system", "popen", "rmtree", "remove", "unlink", "rmdir", "kill",
                   "chmod", "chown", "rename", "replace", "symlink_to", "hardlink_to"}
# Мимо списка импортов до них добираются через чужой модуль: «from core.x import subprocess as s», «core.x.os».
FORBIDDEN_MODULES = {"os", "sys", "subprocess", "socket", "shutil", "ctypes", "importlib", "builtins", "posix", "pty",
                     "multiprocessing", "runpy"}
MAX_CODE = 12_000
TRIAL = "def test_the_cage_works():\n    assert True\n"


class HealError(RuntimeError):
    pass


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _hidden(char: str) -> bool:
    return char not in "\n\t" and unicodedata.category(char) in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp")


def visible(text: str) -> str:
    """The text as the owner may see it: characters that hide or rewrite what is on the screen are spelled out."""
    return "".join(f"\\u{ord(char):04x}" if _hidden(char) else char for char in text)


def guard(code: str) -> list[str]:
    """Problems found by the static guard (empty list = allowed)."""
    problems = []
    if len(code) > MAX_CODE:
        problems.append("тест слишком длинный")
    if any(map(_hidden, code)):
        problems.append("невидимые знаки: владелец увидел бы не то, что выполнится")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"синтаксическая ошибка: {exc.msg} (строка {exc.lineno})"]
    tests = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
             and n.name.startswith("test_")]
    tests += [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name.startswith("Test")]
    if not tests:
        problems.append("нет ни одной функции test_…")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_IMPORTS:
                    problems.append(f"запрещённый импорт {a.name}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if node.level or root not in ALLOWED_IMPORTS:
                problems.append(f"запрещённый импорт from {node.module}")
            problems += [f"запрещённый импорт {a.name} из {node.module}" for a in node.names
                         if a.name in FORBIDDEN_MODULES or a.name == "*"]
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id in FORBIDDEN_CALLS:
                problems.append(f"запрещённый вызов {f.id}()")
            if isinstance(f, ast.Attribute) and f.attr in FORBIDDEN_ATTRS:
                problems.append(f"запрещённый вызов .{f.attr}()")
        elif isinstance(node, ast.Attribute) and node.attr != "__name__" and (
                node.attr.startswith("__") or node.attr in FORBIDDEN_MODULES):
            problems.append(f"запрещён доступ к {node.attr}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            v = node.value
            if v.startswith(("/", "~", "\\\\")) or re.match(r"^[A-Za-z]:\\", v):
                problems.append(f"абсолютный путь «{v[:30]}» — используй tmp_path")
    return sorted(set(problems))


def extract_code(answer: str) -> str:
    if not isinstance(answer, str):
        return ""
    answer = answer.replace("\r\n", "\n")
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", answer, re.S)
    return (m.group(1) if m else answer).strip() + "\n"


class HealLab:
    def __init__(self, project, store_dir, *, python=None, timeout=180, log=None):
        self.project = Path(project).resolve()
        self.store = Path(store_dir)
        self.python = python or sys.executable
        self.timeout = timeout
        self.log = log or (lambda m: None)

    # ------------------------------------------------------------ storage

    def _candidates_dir(self):
        d = self.store / "heal"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def candidates(self, status=None) -> list[dict]:
        out = []
        for p in sorted(self._candidates_dir().glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if status is None or data.get("status") == status:
                out.append(data)
        return out

    def get(self, cid: str) -> dict:
        path = self._candidates_dir() / f"{cid}.json"
        if not re.fullmatch(r"h[0-9a-f]{8}", cid or "") or not path.is_file():
            raise HealError(f"Нет кандидата {cid}")
        return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, data: dict):
        path = self._candidates_dir() / f"{data['id']}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    # ------------------------------------------------------------ copies & the cage

    def _copy(self, dst: Path) -> Path:
        """A copy without links: a link could lead the model's code out of the project."""
        patterns = shutil.ignore_patterns(*COPY_IGNORE)

        def skip(folder, names):
            return patterns(folder, names) | {n for n in names if os.path.islink(os.path.join(folder, n))}
        shutil.copytree(self.project, dst, ignore=skip)
        return dst

    def _run(self, project: Path, code: str) -> cage.Verdict:
        """The only way the model's code is ever executed here."""
        return cage.run(project, code, timeout=self.timeout, python=self.python)

    def trial(self) -> cage.Verdict:
        """Does the cage stand here? Asked before the model is: without the cage its answer could not be run."""
        verdict = self._run(self.project, TRIAL)
        if not verdict.passed:
            raise HealError(f"Клетка здесь не работает, а без неё код модели не запускается: {verdict.output[-300:]}")
        return verdict

    def check(self, code: str, finding: dict) -> dict:
        """Verify a candidate test in a disposable copy. Never touches the live tree."""
        problems = guard(code)
        if problems:
            return {"ok": False, "stage": "guard", "detail": "; ".join(problems)}
        module, point = finding["module"], finding["point"]

        def refused(verdict):
            return {"ok": False, "stage": "cage", "refused": verdict.refused,
                    "detail": "код теста сам лез за границу, клетка не пустила: " + "; ".join(verdict.refused)}

        with tempfile.TemporaryDirectory(prefix="sym-heal-") as tmp:
            work = self._copy(Path(tmp) / "project")
            for run in (1, 2):
                verdict = self._run(work, code)
                if verdict.refused:
                    return refused(verdict)
                if not verdict.passed:
                    return {"ok": False, "stage": "real_code",
                            "detail": f"тест падает на НАСТОЯЩЕМ коде (запуск {run}):\n{self._said(verdict)}"}
            original = (work / module).read_text(encoding="utf-8")
            mutated = apply_point(original, point)
            if mutated is None:
                return {"ok": False, "stage": "stale", "detail": "код изменился, мутацию не применить"}
            (work / module).write_text(mutated, encoding="utf-8")
            verdict = self._run(work, code)
            if verdict.refused:
                return refused(verdict)
            if verdict.passed:
                return {"ok": False, "stage": "mutant",
                        "detail": "тест проходит и на ИСПОРЧЕННОМ коде — дыру он не ловит"}
            if verdict.code not in (1, 2, cage.TIMEOUT):
                return {"ok": False, "stage": "mutant",
                        "detail": f"pytest завершился кодом {verdict.code}:\n{self._said(verdict)}"}
        return {"ok": True, "stage": "verified", "detail": "проходит на настоящем коде, ловит поломку"}

    @staticmethod
    def _said(verdict: cage.Verdict) -> str:
        return {cage.TIMEOUT: "тест не уложился во время", cage.GREEDY: "тест занял слишком много памяти"}.get(
            verdict.code, verdict.output[-2500:])

    # ------------------------------------------------------------ prompting

    def _context(self, finding: dict, test_files: list[str]) -> str:
        module = finding["module"]
        lines = (self.project / module).read_text(encoding="utf-8").splitlines()
        n = finding["line"]
        lo, hi = max(1, n - 40), min(len(lines), n + 25)
        window = "\n".join(f"{i:5d}| {lines[i - 1]}" for i in range(lo, hi + 1))
        example = ""
        for t in test_files[:1]:
            path = self.project / t.split("::")[0]
            if path.is_file():
                example = path.read_text(encoding="utf-8")[:3000]
        dotted = module[:-3].replace("/", ".")
        return (
            f"Module: {module} (import as `{dotted}`)\n"
            f"Line {n}: {finding['source_line']}\n"
            f"Hidden bug to catch: changing `{finding['point']['old'].strip() or '(nothing)'}` to "
            f"`{finding['point']['new'].strip() or '(nothing)'}` on line {n} is NOT detected by current tests.\n\n"
            f"Source around the line:\n{window}\n\n"
            + (f"Example of an existing test in this project (style only):\n{example}\n" if example else "")
        )

    @staticmethod
    def _messages(context: str, feedback: str | None):
        system = (
            "You write ONE small pytest file for a Python project. The test must PASS on the current "
            "code and FAIL if the described change is made. Test observable behaviour through the "
            "public functions or classes; check the exact boundary or condition that the change would "
            "break. Use only pytest, the standard library and the project's own modules. Never use "
            "os, subprocess, shutil, sockets, network, eval/exec or open(); for files use pytest's "
            "tmp_path fixture. The test runs in a cage where commands, the network and every file "
            "outside tmp_path are refused. Keep it short. Reply with the Python code only."
        )
        user = context
        if feedback:
            user += f"\nYour previous attempt failed the check:\n{feedback}\nFix it."
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    # ------------------------------------------------------------ prepare

    def prepare(self, provider, finding: dict, test_files: list[str], attempts: int = 3) -> dict:
        if provider is None:
            raise HealError("LLM не подключён: llm on <url> <model>")
        walls = self.trial().walls
        cid = "h" + _sha(json.dumps({k: finding.get(k) for k in ("module", "line", "id")},
                                    sort_keys=True))[:8]
        context = self._context(finding, test_files)
        feedback, history, code = None, [], ""
        for n in range(1, max(1, attempts) + 1):
            self.log(f"  попытка {n}: прошу LLM написать тест для {finding['module']}:{finding['line']}")
            answer = provider.chat(self._messages(context, feedback), timeout=300,
                                   max_tokens=1800, temperature=0.2)
            code = extract_code(answer or "")
            if not code.strip():
                result = {"ok": False, "stage": "empty", "detail": "модель ничего не ответила"}
            else:
                result = self.check(code, finding)
            result["detail"] = visible(result["detail"])
            history.append({"attempt": n, "stage": result["stage"], "ok": result["ok"],
                            "detail": result["detail"][:1500], "refused": result.get("refused", [])})
            self.log(f"    → {result['stage']}: {result['detail'].splitlines()[0][:100]}")
            if result["ok"]:
                break
            feedback = result["detail"][:2000]
        code = visible(code)
        data = {
            "id": cid, "version": VERSION, "created_at": datetime.now(timezone.utc).isoformat(),
            "finding": finding, "status": "ready" if history[-1]["ok"] else "failed",
            "attempts": history, "code": code, "code_sha256": _sha(code),
            "model": getattr(provider, "model", "?"), "walls": walls,
        }
        self._save(data)
        return data

    # ------------------------------------------------------------ owner decisions

    def apply(self, cid: str, *, confirmed_by_owner=False) -> dict:
        """Write the verified test into tests/immune/, then check it in a fresh copy, again in the cage."""
        if confirmed_by_owner is not True:
            raise HealError("Применить можно только с «да» владельца")
        data = self.get(cid)
        if data["status"] != "ready":
            raise HealError(f"Кандидат {cid} не готов: {data['status']}")
        if _sha(data["code"]) != data["code_sha256"]:
            raise HealError("Текст теста изменился после проверки — проверь заново")
        finding = data["finding"]
        live = self.project / VACCINES / f"heal_{cid}.py.txt"
        if live.exists():
            raise HealError(f"{live.name} уже есть в проекте")
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text(
            f"# module: {finding['module']}\n"
            f"# Прививка {cid} для строки {finding['line']}. Тест написала модель, принял владелец.\n"
            "# Это нарочно не .py: код модели запускает только клетка (tests/test_immune_cage.py).\n\n"
            + data["code"], encoding="utf-8")
        # Independent check: a fresh copy of the project WITH the new file.
        try:
            with tempfile.TemporaryDirectory(prefix="sym-heal-verify-") as tmp:
                work = self._copy(Path(tmp) / "project")
                verdict = self._run(work, (work / VACCINES / live.name).read_text(encoding="utf-8"))
        except BaseException:
            live.unlink()                           # не проверено — значит, не принято
            raise
        if verdict.refused or not verdict.passed:
            live.unlink()
            data["status"] = "rolled_back"
            data["rollback_reason"] = "; ".join(verdict.refused) or self._said(verdict)[-1500:]
            self._save(data)
            raise HealError("Независимая проверка не прошла — тест убран обратно (откат)")
        data["status"] = "applied"
        data["applied_at"] = datetime.now(timezone.utc).isoformat()
        data["applied_path"] = live.relative_to(self.project).as_posix()
        self._save(data)
        return data

    def reject(self, cid: str) -> dict:
        data = self.get(cid)
        if data["status"] == "applied":
            raise HealError("Уже применён — убери файл через git, если нужно")
        data["status"] = "rejected"
        self._save(data)
        return data
