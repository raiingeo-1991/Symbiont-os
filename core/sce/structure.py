"""SCE: «шкаф» — отделения, уровни и перекрёстные связи (SCE v0.1, раздел 2).

- Отделение (уровень 1) — область знаний: группа понятий.
- Область (уровень 2) — группа отделений, между которыми много связей.
- Перекрёстная связь — связь между понятиями из разных отделений.

Symbiont сам создаёт, переименовывает и сливает отделения: это внутренняя
перестройка мышления, а не внешнее действие. Перестройка не уничтожает историю:
отделение после слияния остаётся в истории с пометкой, куда оно влилось;
понятие, убранное из отделения, остаётся в его прошлом составе.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from core.sce.store import KnowledgeStore
from core.sce.view import GraphView

MIN_GROUP = 2            # меньше — не отделение
SAME_SECTION = 0.5       # пересечение составов, при котором группа уже покрыта отделением
MERGE_OVERLAP = 0.6      # пересечение, при котором два отделения сливаются
AREA_CROSS_LINKS = 2     # столько перекрёстных связей объединяют отделения в область


@dataclass
class Section:
    section_id: str
    name: str
    level: int
    parent_id: Optional[str] = None
    created_by: str = "sce"
    reason: str = ""
    members: Set[str] = field(default_factory=set)          # понятия (уровень 1) или отделения (уровень 2)
    former_members: Set[str] = field(default_factory=set)
    merged_into: Optional[str] = None
    history: List[str] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.merged_into is None


def _jaccard(a: Set[str], b: Set[str]) -> float:
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


class Structure:
    def __init__(self, store: KnowledgeStore):
        self.store = store

    # ------------------------------------------------------------ state

    def sections(self, include_inactive: bool = False) -> Dict[str, Section]:
        out: Dict[str, Section] = {}
        for ev in self.store.events("section"):
            d, t, at = ev["data"], ev["type"], ev["at"][:16]
            if t == "section.created":
                out[d["section_id"]] = Section(
                    section_id=d["section_id"], name=d["name"], level=int(d["level"]),
                    parent_id=d.get("parent_id"), created_by=d.get("created_by", "sce"),
                    reason=d.get("reason", ""), history=[f"{at}: создано — {d.get('reason', '')}"],
                )
            elif t == "section.placed" and d["section_id"] in out:
                s = out[d["section_id"]]
                s.members.add(d["member_id"])
                s.former_members.discard(d["member_id"])
            elif t == "section.unplaced" and d["section_id"] in out:
                s = out[d["section_id"]]
                if d["member_id"] in s.members:
                    s.members.discard(d["member_id"])
                    s.former_members.add(d["member_id"])
                    s.history.append(f"{at}: убрано {d['member_id']} — {d.get('reason', '')}")
            elif t == "section.renamed" and d["section_id"] in out:
                s = out[d["section_id"]]
                s.history.append(f"{at}: переименовано «{s.name}» → «{d['name']}»")
                s.name = d["name"]
            elif t == "section.merged" and d["from_id"] in out and d["into_id"] in out:
                src, dst = out[d["from_id"]], out[d["into_id"]]
                dst.members |= src.members
                src.merged_into = dst.section_id
                src.history.append(f"{at}: влито в «{dst.name}» — {d.get('reason', '')}")
                dst.history.append(f"{at}: принято «{src.name}»")
            elif t == "section.parent" and d["section_id"] in out:
                out[d["section_id"]].parent_id = d.get("parent_id")
        if include_inactive:
            return out
        return {sid: s for sid, s in out.items() if s.active}

    def sections_of(self, concept_id: str) -> List[Section]:
        return [s for s in self.sections().values() if s.level == 1 and concept_id in s.members]

    def section_key(self, concept_id: str) -> str:
        """Контекст для выбора стратегии: первое отделение понятия или «общее»."""
        own = sorted(self.sections_of(concept_id), key=lambda s: s.section_id)
        return own[0].section_id if own else "general"

    def levels(self) -> Dict[int, List[Section]]:
        out: Dict[int, List[Section]] = {}
        for s in self.sections().values():
            out.setdefault(s.level, []).append(s)
        return out

    def cross_links(self, view: Optional[GraphView] = None) -> List[Tuple[str, str, str]]:
        """(link_id, отделение A, отделение B) — связи между разными отделениями."""
        view = view or GraphView(self.store)
        out = []
        for lv in view.links.values():
            if not lv.usable:
                continue
            sa = {s.section_id for s in self.sections_of(lv.a)}
            sb = {s.section_id for s in self.sections_of(lv.b)}
            if sa and sb and not (sa & sb):
                out.append((lv.link_id, sorted(sa)[0], sorted(sb)[0]))
        return out

    # ------------------------------------------------------------ changes

    def create(self, name: str, members: Set[str], *, level: int = 1, reason: str = "",
               created_by: str = "sce", parent_id: Optional[str] = None) -> str:
        name = (name or "").strip()
        if not name:
            raise ValueError("у отделения должно быть имя")
        section_id = f"section-{uuid.uuid4().hex[:10]}"
        self.store.emit("section.created", {
            "section_id": section_id, "name": name, "level": int(level),
            "parent_id": parent_id, "reason": reason, "created_by": created_by,
        })
        for m in sorted(members):
            self.place(m, section_id, reason)
        return section_id

    def place(self, member_id: str, section_id: str, reason: str = "") -> None:
        self.store.emit("section.placed", {"member_id": member_id, "section_id": section_id, "reason": reason})

    def unplace(self, member_id: str, section_id: str, reason: str) -> None:
        self.store.emit("section.unplaced", {"member_id": member_id, "section_id": section_id, "reason": reason})

    def rename(self, section_id: str, name: str) -> None:
        if not (name or "").strip():
            raise ValueError("пустое имя")
        self.store.emit("section.renamed", {"section_id": section_id, "name": name.strip()})

    def merge(self, from_id: str, into_id: str, reason: str) -> None:
        if from_id == into_id:
            raise ValueError("отделение не сливается само с собой")
        self.store.emit("section.merged", {"from_id": from_id, "into_id": into_id, "reason": reason})

    # ------------------------------------------------------------ self-organization

    def organize(self, view: Optional[GraphView] = None) -> List[str]:
        """Перестроить шкаф по текущим связям. Возвращает описание изменений."""
        view = view or GraphView(self.store)
        changes: List[str] = []

        # 1. Группы понятий, связанных опорными связями.
        groups = self._components(view)
        level1 = [s for s in self.sections().values() if s.level == 1]
        for group in groups:
            best = max(level1, key=lambda s: _jaccard(s.members, group), default=None)
            if best is not None and _jaccard(best.members, group) >= SAME_SECTION:
                for cid in sorted(group - best.members):
                    self.place(cid, best.section_id, "связано с понятиями отделения")
                    changes.append(f"«{view.name(cid)}» добавлено в «{best.name}»")
                continue
            names = sorted(view.name(c) for c in group)
            title = ", ".join(names[:3]) + (" …" if len(names) > 3 else "")
            sid = self.create(f"Отделение: {title}", group,
                              reason=f"группа из {len(group)} связанных понятий")
            changes.append(f"создано отделение «{title}»")
            level1.append(self.sections()[sid])

        # 2. Слияние отделений, которые почти совпадают.
        level1 = sorted((s for s in self.sections().values() if s.level == 1), key=lambda s: s.section_id)
        merged: Set[str] = set()
        for a, b in ((x, y) for i, x in enumerate(level1) for y in level1[i + 1:]):
            if a.section_id in merged or b.section_id in merged:
                continue
            if _jaccard(a.members, b.members) >= MERGE_OVERLAP:
                small, big = sorted((a, b), key=lambda s: (len(s.members), s.section_id))
                self.merge(small.section_id, big.section_id, "составы почти совпадают")
                merged.add(small.section_id)
                changes.append(f"«{small.name}» влито в «{big.name}»")

        # 3. Области (уровень 2): отделения, между которыми много перекрёстных связей.
        counts: Dict[Tuple[str, str], int] = {}
        for _, sa, sb in self.cross_links(view):
            key = tuple(sorted((sa, sb)))
            counts[key] = counts.get(key, 0) + 1
        sections = self.sections()
        for (sa, sb), n in sorted(counts.items()):
            if n < AREA_CROSS_LINKS or sa not in sections or sb not in sections:
                continue
            if sections[sa].parent_id and sections[sa].parent_id == sections[sb].parent_id:
                continue
            parent = sections[sa].parent_id or sections[sb].parent_id
            if parent is None:
                parent = self.create(f"Область: {sections[sa].name} + {sections[sb].name}",
                                     set(), level=2, reason=f"{n} перекрёстных связей")
                changes.append(f"создана область из «{sections[sa].name}» и «{sections[sb].name}»")
            for sid in (sa, sb):
                if sections[sid].parent_id != parent:
                    self.store.emit("section.parent", {"section_id": sid, "parent_id": parent})
                    self.place(sid, parent, "много перекрёстных связей")
            sections = self.sections()
        return changes

    @staticmethod
    def _components(view: GraphView) -> List[Set[str]]:
        seen: Set[str] = set()
        groups: List[Set[str]] = []
        for start in sorted(view.concepts):
            if start in seen:
                continue
            stack, comp = [start], set()
            while stack:
                cur = stack.pop()
                if cur in comp:
                    continue
                comp.add(cur)
                for lv in view.links_of(cur):
                    if lv.observations >= 2 or lv.established:
                        stack.append(lv.b if lv.a == cur else lv.a)
            seen |= comp
            if len(comp) >= MIN_GROUP:
                groups.append(comp)
        return groups
