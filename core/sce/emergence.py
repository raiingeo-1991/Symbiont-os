"""SCE: развитие отношений между знаниями («от весов к развитию связей»).

1. Контекст связи. Противоречие — не тупик: SCE ищет, чем различаются
   подтверждающие и опровергающие наблюдения, и рождает уточнённую связь
   «верна при …». Родительская связь остаётся со всей историей.
2. Закономерность становится понятием. Группа понятий, которая устойчиво
   встречается вместе, получает собственное понятие со связями «входит в».

Всё детерминировано и объяснимо: условие — это слово, которое есть во всех
подтверждающих наблюдениях и ни в одном опровергающем. Это простая эвристика
по словам, а не разбор смысла; уточнённая связь начинается как обычная связь
и проходит ту же оценку.
"""

from __future__ import annotations

import itertools
from typing import Dict, List, Optional, Set, Tuple

from core import local_reasoning as lr
from core.sce.knowledge import CONFLICT
from core.sce.store import KnowledgeStore, link_title

REFINEMENT = "refinement"
PATTERN = "pattern"
PART_OF = "входит в"
MIN_PATTERN_SUPPORT = 3
MIN_PATTERN_SIZE = 3
MAX_CONCEPTS_PER_RECORD = 6


def _stem(word: str) -> str:
    w = lr.norm(word)
    canon = lr.root(w)
    return canon or w[:5]


# Слова, которыми запись отрицает связь, — не условие, а само отрицание.
_MARKER_STEMS = {"связа", "связь", "связи", "завис", "причи", "влиян", "влияе", "никак"}


def _sequence(text: str) -> List[str]:
    return [_stem(t) for t in lr.tokens(text)]


def _words(text: str, exclude: Set[str]) -> Dict[str, str]:
    """{основа: слово} — содержательные слова текста без имён понятий связи."""
    out: Dict[str, str] = {}
    for tok in lr.tokens(text):
        low = lr.norm(tok)
        if (len(low) < 3 or not low.isalpha() or low in lr.STOP or low in lr.NEGATIONS
                or low in lr.UNKNOWN_MARKERS):
            continue
        stem = _stem(low)
        if stem in exclude or stem in _MARKER_STEMS:
            continue
        out.setdefault(stem, low)
    return out


def _concept_stems(store: KnowledgeStore, concept_id: str) -> Set[str]:
    c = store.concepts[concept_id]
    stems = set()
    for name in c.get("names", [c["name"]]):
        for tok in lr.tokens(name):
            stems.add(_stem(tok))
    return stems


# ------------------------------------------------------------ 1. context of a link

def find_condition(store: KnowledgeStore, link_id: str) -> Optional[Dict[str, str]]:
    """Чем различаются подтверждения и опровержения связи."""
    link = store.links[link_id]
    record = store.get(link["record_id"])
    exclude = _concept_stems(store, link["a"]) | _concept_stems(store, link["b"])
    support, counter = [], []
    support_texts, counter_texts = [], []
    for e in record.evidence:
        if e.quarantine_reason() is not None:
            continue
        text = store.texts.get(e.source_id)
        if not text:
            continue
        if e.relation == "support":
            support.append(_words(text, exclude))
            support_texts.append(text)
        else:
            counter.append(_words(text, exclude))
            counter_texts.append(text)
    if not support or not counter:
        return None
    s_common = set.intersection(*(set(w) for w in support))
    c_common = set.intersection(*(set(w) for w in counter))
    s_any = set().union(*(set(w) for w in support))
    c_any = set().union(*(set(w) for w in counter))
    when_true = sorted(s_common - c_any)
    when_false = sorted(c_common - s_any)
    if not when_true:
        return None
    stem = when_true[0]
    word = support[0][stem]
    # Противоположное условие — слово на том же месте в опровергающем наблюдении
    # (после того же слова, что и условие в подтверждающем): «Альфа забит» / «Альфа чистый».
    other = ""
    seq = _sequence(support_texts[0])
    if stem in seq and seq.index(stem) > 0:
        before = seq[seq.index(stem) - 1]
        cseq = _sequence(counter_texts[0])
        if before in cseq and cseq.index(before) + 1 < len(cseq):
            candidate = cseq[cseq.index(before) + 1]
            if candidate in when_false:
                other = counter[0][candidate]
    if not other and when_false:
        other = counter[0][when_false[0]]
    return {"stem": stem, "when_true": word, "when_false": other}


def refine_conflicts(store: KnowledgeStore) -> List[str]:
    """Для оспоренных связей родить уточнённые «верна при …». Возвращает описания."""
    notes = []
    refined = {ev["data"]["parent"]: ev["data"] for ev in store.events("thought")
               if ev["type"] == "thought.refined"}
    for link_id in sorted(store.links):
        link = store.links[link_id]
        if link.get("condition") or store.get(link["record_id"]).status != CONFLICT:
            continue
        cond = find_condition(store, link_id)
        if cond is None:
            continue
        child = store.link(link["a"], link["relation"], link["b"], causal=bool(link.get("causal")),
                           condition=cond["when_true"], parents=[link_id], origin=REFINEMENT,
                           alternatives=["Условие совпало случайно: наблюдений мало"],
                           falsifiers=[f"Связь не подтвердится при «{cond['when_true']}»"])
        added = sync_refinement(store, child["link_id"], cond["stem"])
        if link_id not in refined or refined[link_id]["child"] != child["link_id"]:
            store.emit("thought.refined", {"parent": link_id, "child": child["link_id"],
                                           "when_true": cond["when_true"], "when_false": cond["when_false"]})
            refined[link_id] = {"child": child["link_id"]}
            notes.append(f"«{link_title(store, link)}» уточнена: верна при «{cond['when_true']}»"
                         + (f", не верна при «{cond['when_false']}»" if cond["when_false"] else ""))
        elif added:
            notes.append(f"«{link_title(store, child)}»: новых наблюдений {added}")
    return notes


def sync_refinement(store: KnowledgeStore, child_id: str, stem: str) -> int:
    """Перенести в уточнённую связь наблюдения родителя, где условие выполнено."""
    child = store.links[child_id]
    parent = store.links[child["parents"][0]]
    have = {e.source_id for e in store.get(child["record_id"]).evidence}
    added = 0
    exclude = _concept_stems(store, parent["a"]) | _concept_stems(store, parent["b"])
    for e in store.get(parent["record_id"]).evidence:
        if e.source_id in have:
            continue
        text = store.texts.get(e.source_id, "")
        if stem not in _words(text, exclude):
            continue
        store.add_evidence(child["record_id"], e.relation, e.source_id, root_source_id=e.root_source_id,
                           source_kind=e.source_kind, authenticated=e.authenticated, verified=e.verified,
                           scope_match=e.scope_match, note=f"уточнение: при «{child['condition']}»",
                           observed_at=e.observed_at)
        added += 1
    return added


# ------------------------------------------------------------ 2. pattern -> concept

def _record_concepts(store: KnowledgeStore) -> Dict[str, Set[str]]:
    """id наблюдения -> понятия, упомянутые в нём (без собственных выводов и вопросов)."""
    out: Dict[str, Set[str]] = {}
    for cid, c in store.concepts.items():
        if c.get("origin") == PATTERN:
            continue
        for d in c.get("descriptions", []):
            if d.get("kind") == "derived" or lr.is_question(d.get("text", "")):
                continue
            out.setdefault(d["source_ref"], set()).add(cid)
    return out


def find_patterns(store: KnowledgeStore, *, min_support: int = MIN_PATTERN_SUPPORT,
                  min_size: int = MIN_PATTERN_SIZE) -> List[Tuple[Tuple[str, ...], List[str]]]:
    """[(понятия группы, наблюдения, где они все вместе)] — устойчивые группы."""
    groups: Dict[Tuple[str, ...], List[str]] = {}
    for ref, cids in _record_concepts(store).items():
        cids = sorted(cids)[:MAX_CONCEPTS_PER_RECORD]
        for size in range(min_size, len(cids) + 1):
            for combo in itertools.combinations(cids, size):
                groups.setdefault(combo, []).append(ref)
    found = {g: refs for g, refs in groups.items() if len(refs) >= min_support}
    # Оставить только максимальные группы (подгруппа с тем же числом наблюдений не нужна).
    result = []
    for g, refs in found.items():
        if any(set(g) < set(h) and len(found[h]) >= len(refs) for h in found):
            continue
        result.append((g, sorted(refs)))
    return sorted(result, key=lambda x: (-len(x[1]), x[0]))


def promote_patterns(store: KnowledgeStore) -> List[str]:
    """Закономерность -> понятие со связями «входит в». Возвращает описания."""
    notes = []
    for members, refs in find_patterns(store):
        keys = sorted(store.concepts[c]["key"] for c in members)
        names = sorted(store.concepts[c]["name"] for c in members)
        key = "pattern:" + "+".join(keys)
        is_new = key not in store.concept_by_key
        pattern = store.concept(key, "закономерность: " + " + ".join(names), origin=PATTERN, members=members)
        if is_new:
            store.emit("thought.pattern", {"concept_id": pattern["concept_id"], "members": list(members),
                                           "observations": refs})
            notes.append(f"новое понятие «{pattern['name']}» из {len(refs)} наблюдений")
        # Источники наблюдений берём из связей между участниками.
        sources: Dict[str, Tuple[str, str]] = {}
        parent_links = []
        for a, b in itertools.combinations(sorted(members), 2):
            for lid in store.links_by_concept.get(a, []):
                link = store.links[lid]
                if {link["a"], link["b"]} == {a, b} and not link.get("condition") \
                        and link.get("origin", "observation") == "observation":
                    parent_links.append(lid)
                    for e in store.get(link["record_id"]).evidence:
                        sources.setdefault(e.source_id, (e.root_source_id, e.source_kind))
        for cid in members:
            part = store.link(cid, PART_OF, pattern["concept_id"], directed=True, origin=PATTERN,
                              parents=sorted(set(parent_links)),
                              alternatives=["Группа совпадает случайно"],
                              falsifiers=["Участники перестанут встречаться вместе"])
            have = {e.source_id for e in store.get(part["record_id"]).evidence}
            for ref in refs:
                if ref in have or ref not in sources:
                    continue
                root, kind = sources[ref]
                store.add_evidence(part["record_id"], "support", ref, root_source_id=root,
                                   source_kind=kind, note="участники встретились вместе")
    return notes
