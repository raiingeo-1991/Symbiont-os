"""NightWorker (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

from datetime import datetime, timezone

from core import frames, shelves, talk, word_forms


def _is_wish(text):
    """Незакрытое желание или дело. «Надоело» и «надо же» — не дела; без словаря судим по буквам."""
    if word_forms.available():
        return any(reading.shelf in (shelves.GOALS, shelves.TASKS) for reading in shelves.read(frames.own(text)))
    return any(mark in text.lower() for mark in ("хочу", "надо", "должен", "планирую", "нужно"))


class NightWorker:
    def __init__(self, memory, mind, journal, memory_v2=None):
        self.memory = memory
        self.mind = mind
        self.journal = journal
        self.memory_v2 = memory_v2

    def run(self):
        today = datetime.now(timezone.utc).date().isoformat()
        existing = self.memory.night_report_for_date(today)
        if existing: return existing["text"]
        # CD-08: the day is what the owner said and did; the Symbiont's own replies
        # are not diary entries and must never turn into the owner's open loops.
        mems = [m for m in self.memory.memories_today()
                if (getattr(m, "source", "") or "") != "symbiont"]

        # Memory V2 reflection is candidate-only.
        # MemoryVault remains the source of truth.
        reflection_result = None
        consolidation_result = None
        if self.memory_v2 is not None and self.memory_v2.enabled:
            experiences = [
                m.text
                for m in mems
                if getattr(m, "text", None)
            ]
            reflection_result = self.memory_v2.reflect(
                experiences
            )
            consolidation_result = self.memory_v2.consolidate(
                reflection_result
            )

        principles = self.memory.principles(5)
        written = self.memory.open_loops(8)
        # На полках то же самое, но без сделанного: «корм купил» — и дело ушло.
        open_loops = self.mind.open_tasks(8) if hasattr(self.mind, "open_tasks") else written
        if not mems and not principles and not open_loops: return "Сегодня я ничего не запомнил."
        told = [m for m in mems if m.kind in ("dialog", "general", "experience") and getattr(m, "text", None)]
        pat_lines = [f"• «{w}» — {c}" for w, c in self.mind.notice_words(limit=30, min_count=2)[:5]]
        emo_lines = [f"• {e} — {c}" for e, c in self.mind.notice_emotions(limit=30)[:5]]
        still_open = getattr(self.mind, "still_open", lambda record: True)
        wishes = [m for m in told if _is_wish(m.text) and still_open(m)]

        try:
            habits = self.mind.habits
            noticed = [f"• {habits.line(habit)}" for habit in habits.look()[:3]]
        except Exception:
            noticed = []            # без закономерностей разбор дня всё равно нужен

        def pages(line):
            """Разбор дня; line — как показать запись: владельцу просто текст, модели — с подписью, чьи слова."""
            parts = [f"Разбор дня {today}:", f"\nЗаписей: {len(mems)}"]
            for title, lines in (("Принципы", [f"• {m.text[:150]}" for m in principles]),
                                 ("Открытые задачи", [f"• {line(m)}" for m in open_loops]),
                                 ("Что было", [f"• {line(m)}" for m in told[:10]]),
                                 ("Повторялось", pat_lines), ("Эмоции", emo_lines),
                                 ("Замечаю (может быть, совпадение)", noticed),
                                 ("Незавершённое из сегодняшних записей", [f"• {line(m)}" for m in wishes[:5]])):
                if lines:
                    parts += [f"\n{title}:", *lines]
            return parts

        parts = pages(lambda m: m.text[:150])
        if reflection_result is not None:
            candidate_count = len(reflection_result.candidates)
            accepted_count = (
                len(consolidation_result.accepted)
                if consolidation_result is not None else 0
            )
            rejected_count = (
                len(getattr(consolidation_result, "rejected", []))
                if consolidation_result is not None else 0
            )
            parts.append(
                "\nMemory V2 — shadow-статистика: "
                f"кандидатов={candidate_count}, "
                f"принято проверкой={accepted_count}, "
                f"отклонено={rejected_count}. "
                "Содержание кандидатов не включено в долговременный отчёт."
            )

        llm = self.mind.llm
        if llm is not None and llm.is_available():
            # Выжимку прочтут потом, без разговора вокруг: «я» и «ты» в ней уже не понять.
            prompt = (f"Ты — Симбионт и пишешь разбор дня своего владельца. {talk.WHOSE_WORDS} "
                      "В разборе всегда называй, кто сказал или сделал: «владелец», имя, «врач». "
                      "Не пиши «я», «ты», «мой», «твой». Учитывай принципы и открытые задачи. "
                      "Выдели важное, повторяющееся и следующий безопасный шаг. 5-7 предложений. "
                      "Не выдавай предположение за факт.\n\n" + "\n".join(pages(lambda m: talk.signed(m, 150))))
            ans = llm.chat([{"role": "user", "content": prompt}], timeout=120.0)
            if ans: parts.append("\nРазмышление:"); parts.append(ans.strip())
        text = "\n".join(parts)
        self.memory.save_night_report(today, text)
        # Night worker turns explicit unresolved intent into durable open-loop memory.
        for wish in wishes[:5]:
            clean = wish.text[:150].lstrip("• ").strip()
            if clean and not any(clean.lower() in m.text.lower() for m in written):
                self.memory.remember(clean, kind="open_loop", importance=7, source="night_worker", tags=["night", "open_loop"])
        return text
