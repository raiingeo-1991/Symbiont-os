"""Symbiont Cognitive Engine (SCE) — первый рабочий срез.

Модули:
- knowledge  — запись знания, доказательства, проверки, детерминированный вердикт;
- store      — хранилище с историей, которая только дополняется (цепочка хешей);
- self_model — модель собственных способностей;
- cycle      — очередь исследований с приоритетами и бюджетом, шаг мышления;
- links      — сила связи и объяснение, почему она такая;
- observer   — эксперимент SCE v0.1 (раздел 13): наблюдение за MemoryVault;
- graph_view — проекция знаний в существующий ExperienceGraph.

SCE не использует LLM и ничего не делает во внешнем мире.
См. docs/SCE.md.
"""

from core.sce.knowledge import STATES, KnowledgeRecord, Verdict, evaluate
from core.sce.store import KnowledgeStore, SCEStoreError
from core.sce.self_model import SelfModel
from core.sce.cycle import ResearchQueue, ThinkingCycle
from core.sce.links import explain, strength
from core.sce.observer import observe

__all__ = [
    "STATES", "KnowledgeRecord", "Verdict", "evaluate",
    "KnowledgeStore", "SCEStoreError", "SelfModel",
    "ResearchQueue", "ThinkingCycle", "explain", "strength", "observe",
]
