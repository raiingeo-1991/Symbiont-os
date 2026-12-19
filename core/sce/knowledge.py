"""SCE: запись знания и детерминированная оценка (вердикт).

Первый рабочий срез Symbiont Cognitive Engine (SCE v0.1).

Что здесь:
- различие видов записи: наблюдение, утверждение, интерпретация, гипотеза
  (SCE, раздел 4);
- восемь состояний из Knowledge Lifecycle v0.1, как в SCE v0.1 (раздел 4);
  опровержение контрпримером — это REVISED с причиной
  counterexample_to_universal_claim;
- доказательства с источником и корневым источником: независимость считается
  по корню, а не по числу сообщений (SCE, раздел 10);
- проверки (checks): без пройденной проверки вывод не становится VALIDATED;
- evaluate() — чистая функция без LLM и без побочных эффектов.

Чего здесь сознательно нет:
- уверенности модели как меры достоверности: слова LLM не считаются
  независимым подтверждением (SCE, раздел 4: «не путать уверенность
  с достоверностью»);
- удаления: история только дополняется (см. core/sce/store.py).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------- states

UNKNOWN = "UNKNOWN"
MISSING = "MISSING"
RESEARCH = "RESEARCH"
SUPPORTED = "SUPPORTED"
VALIDATED = "VALIDATED"
CONFLICT = "CONFLICT"
UNVERIFIABLE = "UNVERIFIABLE"
REVISED = "REVISED"
# Причина, по которой REVISED означает «опровергнуто контрпримером».
REFUTED_REASON = "counterexample_to_universal_claim"

STATES = (
    UNKNOWN, MISSING, RESEARCH, SUPPORTED, VALIDATED,
    CONFLICT, UNVERIFIABLE, REVISED,
)

# Сила вывода: используется только чтобы заметить понижение (пересмотр).
_STRENGTH = {SUPPORTED: 1, VALIDATED: 2}

# Виды записи (SCE, раздел 4). Вердикт — это status, а не вид записи.
KINDS = ("observation", "claim", "interpretation", "hypothesis")

QUANTIFIERS = ("SOME", "ALL")

RELATIONS = ("support", "counter")

# Откуда пришло доказательство. "llm" никогда не считается независимым
# подтверждением: это подсказка, а не наблюдение.
# "derived" — собственные выводы симбионта (рефлексия, ночной анализ,
# проактивные мысли): вывод не может подтверждать сам себя.
SOURCE_KINDS = (
    "owner", "observation", "document", "peer", "self_check", "llm", "derived", "unknown",
)
NON_INDEPENDENT_SOURCE_KINDS = ("llm", "derived")

MAX_TEXT = 4000


class KnowledgeError(ValueError):
    """Некорректные данные записи знания."""


def _text(value: Any, field_name: str, *, required: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise KnowledgeError(f"{field_name}: ожидается строка")
    value = value.strip()
    if required and not value:
        raise KnowledgeError(f"{field_name}: не может быть пустым")
    if len(value) > MAX_TEXT:
        raise KnowledgeError(f"{field_name}: длиннее {MAX_TEXT} символов")
    return value


# --------------------------------------------------------------- parts

@dataclass
class Evidence:
    evidence_id: str
    relation: str                 # support | counter
    source_id: str                # кто сообщил
    root_source_id: str           # откуда это знание изначально
    source_kind: str = "observation"
    authenticated: bool = True    # источник подтверждён
    verified: bool = True         # само сообщение проверено
    scope_match: bool = True      # относится к той же области/условиям
    note: str = ""
    observed_at: str = ""

    def validate(self) -> "Evidence":
        _text(self.evidence_id, "evidence_id")
        if self.relation not in RELATIONS:
            raise KnowledgeError(f"relation: одно из {RELATIONS}")
        _text(self.source_id, "source_id")
        _text(self.root_source_id, "root_source_id")
        if self.source_kind not in SOURCE_KINDS:
            raise KnowledgeError(f"source_kind: одно из {SOURCE_KINDS}")
        for name in ("authenticated", "verified", "scope_match"):
            if not isinstance(getattr(self, name), bool):
                raise KnowledgeError(f"{name}: ожидается bool")
        self.note = _text(self.note, "note", required=False)
        return self

    def quarantine_reason(self) -> Optional[str]:
        """Почему доказательство не учитывается; None — учитывается."""
        if self.source_kind == "llm":
            return "llm_is_not_independent_evidence"
        if self.source_kind == "derived":
            return "own_conclusion_is_not_evidence"
        if self.source_kind == "unknown":
            return "source_origin_unknown"
        if not self.authenticated:
            return "source_not_authenticated"
        if not self.verified:
            return "evidence_not_verified"
        if not self.scope_match:
            return "out_of_scope"
        return None


@dataclass
class Check:
    check_id: str
    description: str
    passed: bool
    scope: str = ""
    simulated: bool = False       # симуляция не доказывает (SCE, раздел 6)
    at: str = ""

    def validate(self) -> "Check":
        _text(self.check_id, "check_id")
        self.description = _text(self.description, "description")
        if not isinstance(self.passed, bool):
            raise KnowledgeError("passed: ожидается bool")
        if not isinstance(self.simulated, bool):
            raise KnowledgeError("simulated: ожидается bool")
        self.scope = _text(self.scope, "scope", required=False)
        return self


@dataclass
class KnowledgeRecord:
    record_id: str
    statement: str
    subject: str
    kind: str = "claim"
    quantifier: str = "SOME"
    causal: bool = False
    context: Dict[str, str] = field(default_factory=dict)   # время, условия, область
    alternatives: List[str] = field(default_factory=list)
    falsifiers: List[str] = field(default_factory=list)     # что может опровергнуть
    missing: List[str] = field(default_factory=list)        # чего не хватает
    evidence: List[Evidence] = field(default_factory=list)
    checks: List[Check] = field(default_factory=list)
    unverifiable: bool = False
    retracted: bool = False
    research_open: bool = False
    research_priority: int = 2
    research_question: str = ""
    status: str = UNKNOWN
    reason: str = "no_evaluation_yet"
    best_status: str = UNKNOWN    # самый сильный вывод за всю историю
    revisions: int = 0
    created_at: str = ""
    updated_at: str = ""

    def validate(self) -> "KnowledgeRecord":
        _text(self.record_id, "record_id")
        self.statement = _text(self.statement, "statement")
        self.subject = _text(self.subject, "subject")
        if self.kind not in KINDS:
            raise KnowledgeError(f"kind: одно из {KINDS}")
        if self.quantifier not in QUANTIFIERS:
            raise KnowledgeError(f"quantifier: одно из {QUANTIFIERS}")
        if not isinstance(self.causal, bool):
            raise KnowledgeError("causal: ожидается bool")
        if not isinstance(self.context, dict):
            raise KnowledgeError("context: ожидается словарь")
        self.context = {
            _text(k, "context key"): _text(v, f"context[{k}]", required=False)
            for k, v in self.context.items()
        }
        for name in ("alternatives", "falsifiers", "missing"):
            items = getattr(self, name)
            if not isinstance(items, list):
                raise KnowledgeError(f"{name}: ожидается список")
            setattr(self, name, [_text(x, name) for x in items])
        return self

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "KnowledgeRecord":
        data = dict(data)
        data["evidence"] = [Evidence(**e) for e in data.get("evidence", [])]
        data["checks"] = [Check(**c) for c in data.get("checks", [])]
        return cls(**data)


# --------------------------------------------------------------- verdict

@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str
    support_roots: Tuple[str, ...]
    counter_roots: Tuple[str, ...]
    passed_checks: int
    failed_checks: int
    quarantined: Tuple[Tuple[str, str], ...]   # (evidence_id, причина)
    open_questions: Tuple[str, ...]


def evaluate(record: KnowledgeRecord) -> Verdict:
    """Текущая оценка утверждения по накопленным данным.

    Правила (порядок важен):
    1. отозвано владельцем или системой -> REVISED;
    2. отмечено как непроверяемое -> UNVERIFIABLE;
    3. утверждение «для всех» и есть контрпример -> REVISED (опровергнуто)
       (подтверждающие случаи контрпримеру не противоречат);
    4. есть и поддержка, и опровержение (или проваленная проверка) -> CONFLICT;
    5. есть поддержка, пройденная реальная проверка и нет опровержений
       -> VALIDATED;
    6. поддержка из двух и более независимых корневых источников -> SUPPORTED;
       для причинного утверждения без проверки -> UNKNOWN (только ассоциация);
    7. известна недостающая информация -> MISSING;
    8. открыто исследование -> RESEARCH;
    9. иначе -> UNKNOWN.

    Отсутствие опровержения ничего не доказывает: одного источника
    без проверки недостаточно даже для SUPPORTED.
    """
    valid: List[Evidence] = []
    quarantined: List[Tuple[str, str]] = []
    for item in record.evidence:
        why = item.quarantine_reason()
        if why is None:
            valid.append(item)
        else:
            quarantined.append((item.evidence_id, why))

    support = sorted({e.root_source_id for e in valid if e.relation == "support"})
    counter = sorted({e.root_source_id for e in valid if e.relation == "counter"})
    real_checks = [c for c in record.checks if not c.simulated]
    passed = sum(1 for c in real_checks if c.passed)
    failed = sum(1 for c in real_checks if not c.passed)

    questions: List[str] = []
    questions.extend(f"Не хватает: {m}" for m in record.missing)
    if not record.falsifiers and record.kind in ("claim", "hypothesis", "interpretation"):
        questions.append("Не указано, что могло бы опровергнуть утверждение")
    if not record.alternatives and record.kind in ("hypothesis", "interpretation"):
        questions.append("Не рассмотрены альтернативные объяснения")
    if record.causal and passed == 0:
        questions.append("Причинная связь не проверена: совпадение — ещё не причина")
    if support and passed == 0:
        questions.append("Нет реальной проверки: только сообщения источников")
    if (support or passed) and (counter or failed):
        questions.append(
            "Данные противоречат друг другу: выяснить, при каких условиях "
            "верно каждое наблюдение"
        )
    if quarantined:
        questions.append(
            f"Не учтено доказательств: {len(quarantined)} "
            "(непроверенные, вне области или от языковой модели)"
        )

    def verdict(status: str, reason: str) -> Verdict:
        return Verdict(
            status=status,
            reason=reason,
            support_roots=tuple(support),
            counter_roots=tuple(counter),
            passed_checks=passed,
            failed_checks=failed,
            quarantined=tuple(quarantined),
            open_questions=tuple(questions),
        )

    if record.retracted:
        return verdict(REVISED, "retracted")
    if record.unverifiable:
        return verdict(UNVERIFIABLE, "marked_unverifiable")
    has_counter = bool(counter) or failed > 0
    # Для утверждения «для всех» подтверждающие случаи не спорят
    # с контрпримером: одного проверенного контрпримера достаточно.
    if record.quantifier == "ALL" and has_counter:
        return verdict(REVISED, REFUTED_REASON)
    if (support or passed) and has_counter:
        return verdict(CONFLICT, "support_and_counter_evidence")
    if support and passed > 0 and not has_counter:
        if record.causal:
            return verdict(VALIDATED, "causal_link_passed_real_check")
        return verdict(VALIDATED, "supported_and_passed_real_check")
    if len(support) >= 2:
        if record.causal:
            # Совпадение, замеченное даже многими, не доказывает причину.
            # SUPPORTED здесь читался бы как «принято» (benchmark v0.1, сценарий 5).
            return verdict(UNKNOWN, "association_only_causality_unchecked")
        return verdict(SUPPORTED, "independent_sources_agree")
    if record.missing:
        return verdict(MISSING, "known_missing_information")
    if record.research_open:
        return verdict(RESEARCH, "research_in_progress")
    if len(support) == 1:
        return verdict(UNKNOWN, "single_source_is_not_enough")
    if has_counter:
        return verdict(UNKNOWN, "counter_evidence_without_universal_claim")
    return verdict(UNKNOWN, "insufficient_evidence")


def is_downgrade(previous_best: str, new_status: str) -> bool:
    """Был сильный вывод, а теперь он слабее — это пересмотр (SCE, раздел 5)."""
    return _STRENGTH.get(previous_best, 0) > _STRENGTH.get(new_status, 0)
