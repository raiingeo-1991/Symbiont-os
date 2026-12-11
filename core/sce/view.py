"""SCE: снимок понятий и связей только для чтения.

Стратегии рассуждения и эксперименты работают со снимком, а не с хранилищем:
так ни одна стратегия не может что-то записать, а эксперимент может «спрятать»
часть связей и проверить, сумеет ли стратегия их угадать.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

from core.sce.knowledge import CONFLICT, REVISED, SUPPORTED, VALIDATED, evaluate
from core.sce.links import strength
from core.sce.store import KnowledgeStore


@dataclass(frozen=True)
class LinkView:
    link_id: str
    a: str
    b: str
    relation: str
    causal: bool
    status: str
    level: str
    rank: int
    roots: Tuple[str, ...]          # независимые корневые источники подтверждений
    observations: int

    @property
    def usable(self) -> bool:
        """Связь, на которую можно опираться в рассуждении (не оспорена и не отозвана)."""
        return self.status not in (CONFLICT, REVISED) and self.observations > 0

    @property
    def established(self) -> bool:
        return self.status in (SUPPORTED, VALIDATED)


class GraphView:
    def __init__(self, store: KnowledgeStore, hidden: Iterable[str] = ()):
        self.hidden: FrozenSet[str] = frozenset(hidden)
        self.concepts: Dict[str, Dict] = {
            cid: {"concept_id": cid, "key": c["key"], "name": c["name"],
                  "descriptions": list(c.get("descriptions", []))}
            for cid, c in store.concepts.items()
        }
        self.links: Dict[str, LinkView] = {}
        for link_id, link in store.links.items():
            if link_id in self.hidden:
                continue
            record = store.get(link["record_id"])
            s = strength(store, link_id)
            v = evaluate(record)
            self.links[link_id] = LinkView(
                link_id=link_id, a=link["a"], b=link["b"], relation=link["relation"],
                causal=bool(link.get("causal")), status=record.status, level=s.level,
                rank=s.rank, roots=tuple(v.support_roots), observations=s.observations,
            )
        self._adj: Dict[str, List[LinkView]] = {cid: [] for cid in self.concepts}
        for lv in self.links.values():
            self._adj.setdefault(lv.a, []).append(lv)
            self._adj.setdefault(lv.b, []).append(lv)

    # ------------------------------------------------------------ queries

    def name(self, concept_id: str) -> str:
        c = self.concepts.get(concept_id)
        return c["name"] if c else concept_id

    def find_concept(self, text: str) -> Optional[str]:
        """Понятие по имени или ключу (без учёта регистра, по вхождению)."""
        q = (text or "").strip().lower().replace("ё", "е")
        if not q:
            return None
        exact = [cid for cid, c in self.concepts.items()
                 if c["name"].lower().replace("ё", "е") == q or c["key"] == q]
        if exact:
            return sorted(exact)[0]
        partial = [cid for cid, c in self.concepts.items()
                   if q in c["name"].lower().replace("ё", "е")]
        return sorted(partial)[0] if partial else None

    def links_of(self, concept_id: str, *, usable_only: bool = True) -> List[LinkView]:
        out = self._adj.get(concept_id, [])
        return [lv for lv in out if lv.usable] if usable_only else list(out)

    def neighbors(self, concept_id: str, *, usable_only: bool = True) -> Set[str]:
        out = set()
        for lv in self.links_of(concept_id, usable_only=usable_only):
            out.add(lv.b if lv.a == concept_id else lv.a)
        return out

    def causes_of(self, concept_id: str) -> List[LinkView]:
        return [lv for lv in self.links_of(concept_id) if lv.causal and lv.b == concept_id]

    def effects_of(self, concept_id: str) -> List[LinkView]:
        return [lv for lv in self.links_of(concept_id) if lv.causal and lv.a == concept_id]

    def connected(self, a: str, b: str) -> bool:
        return any((lv.a, lv.b) in ((a, b), (b, a)) for lv in self.links.values())

    def pair_key(self, a: str, b: str, causal: bool = False) -> Tuple[str, str]:
        return (a, b) if causal else tuple(sorted((a, b)))
