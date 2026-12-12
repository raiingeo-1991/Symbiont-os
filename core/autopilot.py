"""Автопилот (этап 3): короткий перевод Сим делает и проверяет сам — в границах
правил, утверждённых владельцем. Всё, что не прошло проверки, уходит владельцу.

Автоматические проверки результата (все должны пройти):
* not_empty        — есть текст;
* changed          — это не копия исходника;
* length_ratio     — длина разумна относительно исходника (0.3–3 раза);
* no_markers       — модель не «протекла» служебной разметкой;
* target_script    — текст написан алфавитом языка перевода
                     (грузинский, кириллица или латиница);
* no_new_links     — модель не добавила ссылок, которых не было у клиента.

Проверки ловят грубые сбои, а не качество перевода. Поэтому клиенту прямо
говорится, что это машинный перевод, а длинные тексты всегда проверяет человек.
"""
from __future__ import annotations

import re
from datetime import date

from core.draft_tool import DraftError, translate_draft

SCRIPTS = {
    "ka": re.compile(r"[Ⴀ-ჿ]"),
    "ru": re.compile(r"[Ѐ-ӿ]"),
    "az": re.compile(r"[A-Za-zÇçƏəĞğIıİiÖöŞşÜü]"),
    "tr": re.compile(r"[A-Za-zÇçĞğIıİiÖöŞşÜü]"),
    "pl": re.compile(r"[A-Za-zĄąĆćĘęŁłŃńÓóŚśŹźŻż]"),
    "en": re.compile(r"[A-Za-z]"),
}
URL_RE = re.compile(r"https?://\S+|www\.\S+|t\.me/\S+", re.I)


def auto_checks(source: str, result: str, target: str):
    """(прошли ли все, [названия пройденных], [что не так])."""
    passed, problems = [], []
    src, out = (source or "").strip(), (result or "").strip()

    def check(name, ok, why):
        (passed if ok else problems).append(name if ok else f"{name}: {why}")

    check("not_empty", bool(out), "пустой результат")
    check("changed", out.casefold() != src.casefold(), "результат совпадает с исходником")
    if len(src) >= 20:
        ratio = len(out) / max(1, len(src))
        check("length_ratio", 0.3 <= ratio <= 3.0, f"длина отличается в {ratio:.1f} раза")
    else:
        passed.append("length_ratio")
    check("no_markers", "<<<TEXT" not in out and "TEXT>>>" not in out, "служебная разметка в ответе")
    letters = [ch for ch in out if ch.isalpha()]
    pattern = SCRIPTS.get(target)
    if pattern is not None and letters:
        share = sum(1 for ch in letters if pattern.match(ch)) / len(letters)
        check("target_script", share >= 0.6, f"только {share:.0%} букв алфавита языка {target}")
    else:
        check("target_script", pattern is not None, f"нет проверки алфавита для {target}")
    new_links = set(URL_RE.findall(out)) - set(URL_RE.findall(src))
    check("no_new_links", not new_links, "модель добавила ссылки")
    return not problems, passed, problems


class Autopilot:
    def __init__(self, rules, work_board, provider_getter, journal=None):
        self.rules = rules
        self.board = work_board
        self.provider_getter = provider_getter
        self.journal = journal

    def _event(self, kind, payload):
        if self.journal is not None:
            try:
                self.journal.append(kind, payload)
            except Exception:
                pass

    def today_counts(self, client=""):
        today = date.today().isoformat()
        total = per_client = 0
        for w in self.board.list(include_finished=True):
            if w.get("mode") != "within_rules" and not w.get("rules_fingerprint"):
                continue
            if not str(w.get("created_at", "")).startswith(today):
                continue
            total += 1
            if client and (w.get("meta") or {}).get("client") == client:
                per_client += 1
        return total, per_client

    def decide(self, kind, chars, client=""):
        total, per_client = self.today_counts(client)
        return self.rules.autonomous_allowed(kind=kind, chars=chars, today_total=total,
                                             today_client=per_client)

    def run(self, work_id):
        """Сделать и проверить автономную работу. Возвращает итоговую работу."""
        w = self.board.get(work_id)
        if w["mode"] != "within_rules":
            return w
        meta = w.get("meta") or {}
        src, dst = meta.get("src", ""), meta.get("dst", "")
        if not self.rules.accepting() or w.get("rules_fingerprint") != self.rules.fingerprint():
            return self.board.escalate(work_id, "правила изменены или стоп-кран")
        if w["status"] == "created":
            self.board.start(work_id)
        text = self.board.read_input(work_id).decode("utf-8", errors="replace")
        provider = self.provider_getter()
        try:
            draft = translate_draft(provider, text, src, dst)
        except DraftError as exc:
            self._event("service.autopilot.failed", {"work_id": work_id, "reason": str(exc)[:200]})
            return self.board.escalate(work_id, f"черновик не получился: {exc}")
        self.board.submit_result(work_id, draft, produced_by=f"llm:{getattr(provider, 'model', '?')}"[:200])
        ok, passed, problems = auto_checks(text, draft, dst)
        if not ok:
            self._event("service.autopilot.checks_failed", {"work_id": work_id, "problems": problems})
            return self.board.escalate(work_id, "проверки не пройдены: " + "; ".join(problems))
        return self.board.verify_by_rules(work_id, rules_fingerprint=self.rules.fingerprint(),
                                          checks=passed)
