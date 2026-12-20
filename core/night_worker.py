"""NightWorker (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

from datetime import datetime, timezone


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
        open_loops = self.memory.open_loops(8)
        if not mems and not principles and not open_loops: return "Сегодня я ничего не запомнил."
        diary = [
            f"• {m.text[:150]}"
            for m in mems
            if m.kind in ("dialog", "general", "experience")
            and getattr(m, "text", None)
        ]
        pat = self.mind.notice_words(limit=30, min_count=2)
        pat_lines = [f"• «{w}» — {c}" for w, c in pat[:5]]
        emo = self.mind.notice_emotions(limit=30)
        emo_lines = [f"• {e} — {c}" for e, c in emo[:5]]
        goals = []
        for m in mems:
            if m.kind not in ("dialog", "general", "experience"):
                continue
            if not getattr(m, "text", None):
                continue
            if any(mk in m.text.lower() for mk in ("хочу", "надо", "должен", "планирую", "нужно")):
                goals.append(f"• {m.text[:150]}")
        parts = [f"Разбор дня {today}:", f"\nЗаписей: {len(mems)}"]
        if principles:
            parts.append("\nПринципы:"); parts.extend(f"• {m.text[:150]}" for m in principles)
        if open_loops:
            parts.append("\nОткрытые задачи:"); parts.extend(f"• {m.text[:150]}" for m in open_loops)
        if diary: parts.append("\nЧто было:"); parts.extend(diary[:10])
        if pat_lines: parts.append("\nПовторялось:"); parts.extend(pat_lines)
        if emo_lines: parts.append("\nЭмоции:"); parts.extend(emo_lines)
        if goals: parts.append("\nНезавершённое из сегодняшних записей:"); parts.extend(goals[:5])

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
            prompt = ("Ты — Symbiont. Разбор дня. Учитывай принципы и открытые задачи. "
                      "Выдели важное, повторяющееся и следующий безопасный шаг. 5-7 предложений. "
                      "Не выдавай предположение за факт.\n\n" + "\n".join(parts))
            ans = llm.chat([{"role": "user", "content": prompt}], timeout=120.0)
            if ans: parts.append("\nРазмышление:"); parts.append(ans.strip())
        text = "\n".join(parts)
        self.memory.save_night_report(today, text)
        # Night worker turns explicit unresolved intent into durable open-loop memory.
        for goal in goals[:5]:
            clean = goal.lstrip("• ").strip()
            if clean and not any(clean.lower() in m.text.lower() for m in open_loops):
                self.memory.remember(clean, kind="open_loop", importance=7, source="night_worker", tags=["night", "open_loop"])
        return text
