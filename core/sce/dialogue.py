"""SCE в разговоре: честность ответа, замечания о противоречиях, подсказки.

Три точки связи с ядром, все только на чтение и запись в хранилище SCE:

1. context_for(текст) — что SCE знает о понятиях из сообщения и насколько это
   надёжно. Идёт в подсказку LLM, чтобы ответ честно различал «проверено»,
   «только с твоих слов» и «оспорено». Без LLM дополняет простой ответ.
2. ingest_message(...) — сообщение владельца сразу учитывается как наблюдение.
   Если оно расходится с прежним, Сим замечает это в ответе.
3. proactive_hint() — что стоит проверить; для проактивных сообщений.

Всё должно быть быстрым: работает только со связями упомянутых понятий,
не перестраивает весь снимок знаний.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from core import local_reasoning as lr
from core.sce.knowledge import CONFLICT, REVISED, SUPPORTED, VALIDATED
from core.sce.links import strength
from core.sce.observer import ASSOCIATION, VAULT_LINK, _entities, ingest_memory
from core.sce.store import KnowledgeStore

MAX_LINES = 6

SOURCE_WORDS = {
    "owner": "только с твоих слов",
}


def _times(n: int) -> str:
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} раза"
    return f"{n} раз"


@dataclass
class MessageNotes:
    new_conflicts: List[str] = field(default_factory=list)      # тексты замечаний
    concepts: List[str] = field(default_factory=list)

    def text(self) -> str:
        if not self.new_conflicts:
            return ""
        return "Замечу: " + "; ".join(self.new_conflicts) + "."


class Dialogue:
    def __init__(self, store: KnowledgeStore, config):
        self.store = store
        self.config = config

    # ------------------------------------------------------------ helpers

    def _known(self) -> Dict[str, str]:
        return {c["key"]: c["name"] for c in self.store.concepts.values()}

    def concepts_in(self, text: str) -> List[str]:
        out = []
        for key, _name, _neg in _entities(text, self._known()):
            cid = self.store.concept_by_key.get(key)
            if cid and cid not in out:
                out.append(cid)
        return out

    def _link_name(self, link_id: str) -> str:
        link = self.store.links[link_id]
        a = self.store.concepts[link["a"]]["name"]
        b = self.store.concepts[link["b"]]["name"]
        return f"{a} — {link['relation']} — {b}"

    def _reliability(self, link_id: str) -> str:
        s = strength(self.store, link_id)
        record = self.store.get(self.store.links[link_id]["record_id"])
        if record.status == VALIDATED:
            return "подтверждено реальной проверкой"
        if record.status == SUPPORTED:
            return f"подтверждают {s.independent_sources} независимых источника, но не проверено"
        if record.status == CONFLICT:
            return "оспорено: есть противоречащие наблюдения"
        if record.status == REVISED:
            return "отозвано или опровергнуто"
        roots = {e.root_source_id for e in record.evidence if e.quarantine_reason() is None}
        if roots == {"owner"}:
            return f"только с твоих слов ({_times(s.observations)}), не проверено"
        if s.observations:
            return f"наблюдалось {_times(s.observations)}, но из одного источника, не проверено"
        return "только предположение"

    # ------------------------------------------------------------ 1. context

    def context_for(self, text: str, *, mentions: bool = True) -> List[str]:
        """Строки о надёжности знаний по понятиям из сообщения.

        mentions=False — без «упоминаются вместе»: то, что два слова попали в одну фразу, ответом не помогает.
        Спор остаётся: о нём владельцу лучше знать.
        """
        lines: List[str] = []
        seen = set()
        for cid in self.concepts_in(text):
            ids = sorted(self.store.links_by_concept.get(cid, []),
                         key=lambda lid: (-strength(self.store, lid).rank, lid))
            for lid in ids:
                if lid in seen:
                    continue
                seen.add(lid)
                link = self.store.links[lid]
                if (not mentions and link["relation"] in (ASSOCIATION, VAULT_LINK)
                        and self.store.get(link["record_id"]).status != CONFLICT):
                    continue
                lines.append(f"{self._link_name(lid)}: {self._reliability(lid)}")
                if len(lines) >= MAX_LINES:
                    return lines
        return lines

    # ------------------------------------------------------------ 2. ingest

    def ingest_message(self, memory_id: str, text: str, *, source: str = "human",
                       kind: str = "dialog", created_at: str = "") -> MessageNotes:
        notes = MessageNotes()
        if not text or not lr.news(text):
            return notes
        known = self._known()
        before = {}
        for key, _n, _neg in _entities(text, dict(known)):
            cid = self.store.concept_by_key.get(key)
            for lid in self.store.links_by_concept.get(cid, []) if cid else []:
                before[lid] = self.store.get(self.store.links[lid]["record_id"]).status
        mem = {"memory_id": memory_id, "text": text, "kind": kind, "source": source,
               "created_at": created_at}
        ingest_memory(self.store, mem, known)
        notes.concepts = self.concepts_in(text)
        for cid in notes.concepts:
            for lid in self.store.links_by_concept.get(cid, []):
                status = self.store.get(self.store.links[lid]["record_id"]).status
                if status == CONFLICT and before.get(lid, CONFLICT) != CONFLICT:
                    text_note = f"это расходится с тем, что я знал раньше о связи «{self._link_name(lid)}»"
                    if text_note not in notes.new_conflicts:
                        notes.new_conflicts.append(text_note)
        return notes

    # ------------------------------------------------------------ 3. proactive

    def proactive_hint(self) -> Optional[str]:
        """Одна самая полезная проверка, если она есть."""
        conflicts, single = [], []
        for lid in sorted(self.store.links):
            record = self.store.get(self.store.links[lid]["record_id"])
            if record.status == CONFLICT:
                conflicts.append(lid)
                continue
            s = strength(self.store, lid)
            if s.level == "повторяется" and s.independent_sources <= 1:
                single.append((s.observations, lid))
        if conflicts:
            return (f"Есть противоречие: «{self._link_name(conflicts[0])}». "
                    "Когда будет минута — расскажи, при каких условиях верно каждое?")
        if single:
            _, lid = max(single)
            return (f"Ты несколько раз связывал «{self._link_name(lid)}», но это пока только с твоих слов. "
                    "Можно ли это как-то проверить?")
        return None
