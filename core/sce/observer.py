"""SCE: первый эксперимент (SCE v0.1, раздел 13) — режим наблюдения.

Цикл:
  1. читает записи и связи MemoryVault — с копии, снятой через SQLite backup
     из соединения «только чтение»; методы MemoryVault не вызываются
     (search() меняет статистику вспоминания);
  2. выделяет понятия (объекты из LocalReasoning.find_entities) и связи-кандидаты:
     совместное упоминание, правило владельца «если … то …», связь в памяти;
  3. сохраняет происхождение: каждая связь знает, из каких записей памяти она;
  4. ищет закономерность: пары, которые встречаются вместе чаще, чем ожидалось;
  5. добавляет альтернативные объяснения;
  6. отмечает противоречия (отрицание рядом с понятием — опровержение);
  7. выносит предварительный вердикт (core.sce.knowledge.evaluate);
  8. объясняет каждую связь (core.sce.links.explain);
  9. пишет только в своё экспериментальное хранилище;
 10. при повторном запуске добавляет только новое и показывает, что изменилось.

Не изменяет каноническую память, Закон, разрешения и рабочий код. Хеши файлов
памяти до и после запуска входят в отчёт.
"""

from __future__ import annotations

import hashlib
import itertools
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

from core import frames
from core import local_reasoning as lr
from core.sce.links import LEVELS, snapshot_levels
from core.sce.store import KnowledgeStore
from core.utils import digest

# Источник записи памяти -> вид источника SCE и корень независимости.
SOURCE_KIND = {
    "human": "owner",
    "owner": "owner",
    "owner_onboarding": "owner",
    "mic": "observation",
    "sensor": "observation",
    "reflection": "derived",
    "symbiont": "derived",
    "night_worker": "derived",
    "internal": "derived",
    "p2p": "peer",
    "peer": "peer",
    "document": "document",
    "self_check": "self_check",
}

ASSOCIATION = "упоминаются вместе"
RULE = "влияет на (по правилу)"
VAULT_LINK = "связаны в памяти"

ASSOC_ALTERNATIVES = (
    "Случайное совпадение: оба понятия часто упоминаются и по отдельности",
    "Общая третья причина связывает оба понятия",
    "Запись описывает разные моменты времени",
)
ASSOC_FALSIFIERS = (
    "Понятия регулярно встречаются по отдельности, а вместе — не чаще случайного",
)
RULE_ALTERNATIVES = (
    "Обратная зависимость: следствие влияет на условие",
    "Общая третья причина",
    "Правило верно только при части условий",
)
RULE_FALSIFIERS = (
    "Условие выполнено, а следствие не наступило",
)

MAX_ENTITIES_PER_RECORD = 6

# Запись прямо отрицает связь («не связано», «не из-за»). Отрицание свойства
# («фильтр не засорён») связь не отрицает: оба понятия всё равно упомянуты вместе.
# Это простая эвристика по словам, а не разбор смысла.
NO_LINK_MARKERS = (
    "не связан", "не связа", "не завис", "не из-за", "никак не связ",
    "без связи", "не причина", "не влия",
)


def denies_link(text: str) -> bool:
    low = lr.norm(text)
    return any(marker in low for marker in NO_LINK_MARKERS)


def _kind_and_root(source: str) -> Tuple[str, str]:
    source = (source or "internal").strip() or "internal"
    kind = SOURCE_KIND.get(source, "unknown")
    # Корень отражает консервативно известное происхождение, а не отдельную
    # запись памяти. Повторные сообщения одного класса источника не создают
    # новых независимых свидетелей.
    if kind == "owner":
        # Сохраняем исторический root "owner": смена идентификатора
        # разделила бы старые и новые записи одного владельца.
        root = "owner"
    elif kind == "unknown":
        root = f"unknown:{source}"
    else:
        root = f"{kind}:{source}"
    return kind, root


def _origin(mem: dict) -> Tuple[str, str]:
    """Вид и корень записи. Пересказ чужих слов («Петя говорит, что…») — не свидетельство владельца:
    он ручается лишь за то, что это было сказано. Все пересказы — один корень: сколько бы их ни было,
    независимых подтверждений от этого не прибавляется."""
    kind, root = _kind_and_root(mem["source"])
    if kind == "owner" and any(frame.kind for _, frame in frames.read(mem["text"])):
        return "unknown", "hearsay"
    return kind, root


def _file_hash(path: Path) -> Optional[str]:
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def memory_fingerprint(path: Path) -> Dict[str, Optional[str]]:
    """Хеши файла памяти и его журнала WAL (сам -shm — служебный индекс SQLite)."""
    path = Path(path)
    return {
        path.name: _file_hash(path),
        path.name + "-wal": _file_hash(path.with_name(path.name + "-wal")),
    }


def read_memory(path: Path) -> Tuple[List[dict], List[dict]]:
    """Снять копию памяти в оперативную память и прочитать её."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    src = sqlite3.connect(f"file:{quote(str(path.resolve()))}?mode=ro", uri=True)
    try:
        copy = sqlite3.connect(":memory:")
        src.backup(copy)
    finally:
        src.close()
    copy.row_factory = sqlite3.Row
    try:
        memories = [dict(r) for r in copy.execute(
            "SELECT memory_id, text, kind, created_at, source FROM memories "
            "ORDER BY created_at, memory_id")]
        try:
            links = [dict(r) for r in copy.execute(
                "SELECT from_id, to_id, kind, created_at FROM links ORDER BY created_at")]
        except sqlite3.OperationalError:
            links = []
    finally:
        copy.close()
    return memories, links


@dataclass
class Pattern:
    link_id: str
    together: int
    expected: float


@dataclass
class ObservationReport:
    memory_before: Dict[str, Optional[str]]
    memory_after: Dict[str, Optional[str]]
    records_seen: int = 0
    records_new: int = 0
    concepts_new: int = 0
    links_new: List[str] = field(default_factory=list)
    stronger: List[Tuple[str, str, str]] = field(default_factory=list)   # (link, было, стало)
    weaker: List[Tuple[str, str, str]] = field(default_factory=list)
    patterns: List[Pattern] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)

    @property
    def memory_unchanged(self) -> bool:
        return self.memory_before == self.memory_after


def _entities(text: str, known: Dict[str, str]) -> List[Tuple[str, str, bool]]:
    """[(ключ, имя, отрицание рядом)] без повторов."""
    toks = lr.tokens(text)
    low = [lr.norm(t) for t in toks]
    out: Dict[str, Tuple[str, str, bool]] = {}
    for start, end, key, display in lr.find_entities(toks, known):
        negated = lr._polarity_at(low, start) == "FALSE"
        if key not in out:
            out[key] = (key, str(display), negated)
        elif negated:
            out[key] = (key, out[key][1], True)
        known.setdefault(key, str(display))
    return list(out.values())[:MAX_ENTITIES_PER_RECORD]


def _add_observation(store, link, relation_sign, mem, note):
    kind, root = _origin(mem)
    store.add_evidence(
        link["record_id"],
        relation_sign,
        mem["memory_id"],
        root_source_id=root,
        source_kind=kind,
        note=note,
        observed_at=mem["created_at"],
    )


def memory_ref(mem: dict) -> Tuple[str, str]:
    """Ключ записи памяти в SCE и её отпечаток (текст, вид, источник)."""
    return (f"memory:{mem['memory_id']}",
            digest({"text": mem["text"], "kind": mem["kind"], "source": mem["source"]}))


def is_own_reply(mem: dict) -> bool:
    """Ответ Сима в разговоре — эхо слов владельца и шаблонов ответа
    («Статус: …», «Почему: …»). Понятий и связей из него не берём, иначе Сим
    учится на собственных заголовках. Заметки рефлексии и ночного анализа —
    другие виды записей, их это не касается."""
    return (mem.get("source") or "").strip() == "symbiont" and (mem.get("kind") or "") == "dialog"


def ingest_memory(store: KnowledgeStore, mem: dict, known: Dict[str, str],
                  ents: Optional[List[Tuple[str, str, bool]]] = None) -> bool:
    """Учесть одну запись памяти. False — уже учтена раньше.

    Вопрос («что с насосом Гамма?») — не наблюдение: он ничего не говорит о
    мире, поэтому связей и описаний не создаёт, но отмечается как учтённый.
    """
    ref, fp = memory_ref(mem)
    if store.ingested.get(ref) == fp:
        return False
    if not lr.news(mem["text"]) or is_own_reply(mem):
        store.mark_ingested(ref, fp)
        return True
    if ents is None:
        ents = _entities(lr.news(mem["text"]), known)
    concept_ids = {}
    for key, name, _neg in ents:
        c = store.concept(key, name)
        concept_ids[key] = c["concept_id"]
        store.describe_concept(c["concept_id"], mem["text"], mem["memory_id"],
                               kind=_origin(mem)[0])

    # Правило владельца «если …, то …» -> причинная связь-кандидат.
    rule = lr.parse_rule(mem["text"], known) if lr.is_rule_statement(mem["text"]) else None
    if rule and rule.get("subject") in concept_ids:
        effect = concept_ids[rule["subject"]]
        for cond in rule["conditions"]:
            cause_key = cond.get("entity")
            if cause_key in concept_ids and concept_ids[cause_key] != effect:
                link = store.link(concept_ids[cause_key], RULE, effect, causal=True,
                                  alternatives=RULE_ALTERNATIVES, falsifiers=RULE_FALSIFIERS)
                _add_observation(store, link, "support", mem, "правило в памяти")

    # Совместное упоминание -> ассоциация; прямое отрицание связи -> опровержение.
    denied = denies_link(mem["text"])
    for (ka, _, _), (kb, _, _) in itertools.combinations(ents, 2):
        link = store.link(concept_ids[ka], ASSOCIATION, concept_ids[kb],
                          alternatives=ASSOC_ALTERNATIVES, falsifiers=ASSOC_FALSIFIERS)
        sign = "counter" if denied else "support"
        _add_observation(store, link, sign, mem,
                         "запись отрицает связь" if sign == "counter" else "упомянуты вместе")
    store.mark_ingested(ref, fp)
    return True


def observe(memory_path: Path, store: KnowledgeStore) -> ObservationReport:
    memory_path = Path(memory_path)
    report = ObservationReport(memory_before=memory_fingerprint(memory_path), memory_after={})
    levels_before = snapshot_levels(store)
    concepts_before = len(store.concepts)

    memories, vault_links = read_memory(memory_path)
    by_id = {m["memory_id"]: m for m in memories}
    known: Dict[str, str] = {c["key"]: c["name"] for c in store.concepts.values()}
    mentions: Dict[str, List[Tuple[str, str, bool]]] = {}
    report.records_seen = len(memories)

    for mem in memories:
        ents = [] if is_own_reply(mem) else _entities(lr.news(mem["text"]), known)
        mentions[mem["memory_id"]] = ents
        if ingest_memory(store, mem, known, ents=ents):
            report.records_new += 1

    # Связи, которые уже есть в памяти между записями.
    for vl in vault_links:
        a, b = by_id.get(vl["from_id"]), by_id.get(vl["to_id"])
        if a is None or b is None:
            continue
        ref = f"vault-link:{vl['from_id']}:{vl['to_id']}:{vl['kind']}"
        if ref in store.ingested:
            continue
        for (ka, na, _), (kb, nb, _) in itertools.product(mentions[a["memory_id"]], mentions[b["memory_id"]]):
            if ka == kb:
                continue
            ca, cb = store.concept(ka, na), store.concept(kb, nb)
            link = store.link(ca["concept_id"], VAULT_LINK, cb["concept_id"],
                              alternatives=ASSOC_ALTERNATIVES, falsifiers=ASSOC_FALSIFIERS)
            _add_observation(store, link, "support", b if _origin(b)[0] == "unknown" else a, f"связь в памяти «{vl['kind']}»")
        store.mark_ingested(ref, "1")

    # Закономерность: вместе чаще, чем ожидалось бы при независимом упоминании.
    count: Dict[str, int] = {}
    pair: Dict[Tuple[str, str], int] = {}
    n = max(1, sum(1 for m in memories if _kind_and_root(m["source"])[0] != "derived"))
    for memory_id, ents in mentions.items():
        # Собственные заметки симбионта не считаются: иначе он подтверждал бы
        # закономерность, повторяя её сам.
        if _kind_and_root(by_id[memory_id]["source"])[0] == "derived":
            continue
        keys = sorted({k for k, _, _ in ents})
        for k in keys:
            count[k] = count.get(k, 0) + 1
        for ka, kb in itertools.combinations(keys, 2):
            pair[(ka, kb)] = pair.get((ka, kb), 0) + 1
    for (ka, kb), together in pair.items():
        expected = count[ka] * count[kb] / n
        ca, cb = store.concept_by_key.get(ka), store.concept_by_key.get(kb)
        if not ca or not cb:
            continue
        a_id, b_id = sorted((ca, cb))
        link_id = store.link_by_triple.get((a_id, ASSOCIATION, b_id))
        if link_id and together >= 2 and together > expected:
            report.patterns.append(Pattern(link_id, together, round(expected, 2)))
    report.patterns.sort(key=lambda p: (-p.together, p.link_id))

    # Сравнение с прошлым запуском.
    levels_after = snapshot_levels(store)
    for link_id, (level, rank, status) in levels_after.items():
        if link_id not in levels_before:
            report.links_new.append(link_id)
            continue
        old_level, old_rank, _ = levels_before[link_id]
        if rank > old_rank:
            report.stronger.append((link_id, old_level, level))
        elif rank < old_rank:
            report.weaker.append((link_id, old_level, level))
    report.conflicts = sorted(
        lid for lid, (level, _, _) in levels_after.items() if level in (LEVELS[0], LEVELS[1]))
    report.concepts_new = len(store.concepts) - concepts_before
    report.memory_after = memory_fingerprint(memory_path)
    return report
