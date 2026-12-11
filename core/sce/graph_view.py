"""SCE: проекция знаний в существующий ExperienceGraph («шкаф», SCE раздел 2).

SCE не заводит второй граф: понятия (subject) и записи знаний становятся
узлами core/experience_graph.ExperienceGraph, связь «about» соединяет запись
с её понятием. Граф — представление; источник истины — KnowledgeStore.
"""

from __future__ import annotations

from core.experience_graph import ExperienceGraph
from core.sce.store import KnowledgeStore


def project(store: KnowledgeStore, graph: ExperienceGraph | None = None) -> ExperienceGraph:
    graph = graph or ExperienceGraph()
    for record in store.find():
        concept_id = f"concept:{record.subject}"
        graph.add_node(record.subject, node_type="concept", node_id=concept_id)
        graph.add_node(
            record.statement,
            node_type=f"knowledge:{record.kind}",
            node_id=f"knowledge:{record.record_id}",
            metadata={"status": record.status, "reason": record.reason},
        )
        graph.add_edge(
            f"knowledge:{record.record_id}",
            concept_id,
            relation="about",
            metadata={"status": record.status},
        )
    return graph
