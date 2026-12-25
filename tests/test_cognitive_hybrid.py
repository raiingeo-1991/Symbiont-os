from types import SimpleNamespace

from symbiont_core import Symbiont


class CaptureLLM:
    name = "capture"
    can_think = False

    def __init__(self):
        self.messages = []

    def is_available(self):
        return True

    def chat(self, messages, timeout=60, **kwargs):
        self.messages.append(messages)
        return "Сводный ответ."

    def list_models(self):
        return []


class RemoteProvider:
    name = "remote-test"
    url = "https://llm.example.test/v1"
    can_think = False

    def __init__(self):
        self.calls = []

    def is_available(self):
        return True

    def chat(self, messages, timeout=60, **kwargs):
        self.calls.append(messages)
        return "remote answer"

    def list_models(self):
        return ["test"]


def _thought(strategy="causal", focus_name="Насос Гамма"):
    return SimpleNamespace(
        strategy=strategy,
        focus_name=focus_name,
        insights=["Насос Гамма может быть связан с фильтром Альфа."],
        hypotheses=["hypothesis-1"],
    )


def test_deep_request_runs_bounded_sce_hybrid_and_labels_hypotheses(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        sym.converse("Насос Гамма перегревается, фильтр Альфа забит")
        sym.memory.remember(
            "Насос Гамма греется второй день, фильтр Альфа давно не меняли",
            source="human",
            importance=8,
        )
        calls = []

        def fake_think(*, steps, background, focus, strategy):
            calls.append({"steps": steps, "background": background, "focus": focus,
                          "strategy": strategy})
            return [_thought(strategy=strategy)]

        sym.sce.think = fake_think
        result = sym.converse("Подумай о насосе Гамма")

        assert len(calls) == 2
        assert [call["strategy"] for call in calls] == ["assumptions", "patterns"]
        assert all(call["steps"] == 1 and call["background"] is False for call in calls)
        assert all(call["focus"] in sym.sce.store.concepts for call in calls)
        assert "Провёл ограниченный разбор" in result["response"]
        assert "недостаточно связанных данных" not in result["response"]
        assert "Гипотезы SCE для проверки" in result["response"]
        assert "не подтверждённые факты" in result["response"]
        assert "Насос Гамма может быть связан с фильтром Альфа" in result["response"]
        assert any(e["type"] == "cognition.sce_hybrid_assist" for e in sym.journal.all_events())
    finally:
        assert sym.close()


def test_deep_hybrid_hypotheses_are_passed_to_llm_as_unverified(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        sym.converse("Насос Гамма перегревается, фильтр Альфа забит")
        sym.memory.remember(
            "Насос Гамма греется второй день, фильтр Альфа давно не меняли",
            source="human",
            importance=8,
        )
        llm = CaptureLLM()
        sym.mind.connect_llm(llm)
        sym.sce.think = lambda **kwargs: [_thought(strategy=kwargs["strategy"])]

        result = sym.converse("Подумай о насосе Гамма")

        system = llm.messages[-1][0]["content"]
        assert result["response"] == "Сводный ответ."
        assert "Исследовательские гипотезы SCE" in system
        assert "НЕ факты и НЕ доказательства" in system
        assert "Насос Гамма может быть связан с фильтром Альфа" in system
    finally:
        assert sym.close()


def test_one_off_association_abstains_without_spending_sce_steps(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        sym.memory.remember(
            "Насос Гамма перегревается, фильтр Альфа забит",
            source="human",
            importance=8,
        )

        def unexpected(**kwargs):
            raise AssertionError("one co-mention is not enough to launch a strategy")

        sym.sce.think = unexpected
        result = sym.converse("Подумай о насосе Гамма")

        assert "недостаточно связанных данных" in result["response"]
        assert "Запомнил." not in result["response"]
        assert not any(e["type"] == "cognition.sce_hybrid_assist" for e in sym.journal.all_events())
    finally:
        assert sym.close()


def test_ordinary_turn_does_not_run_sce_thinking(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        def unexpected(**kwargs):
            raise AssertionError("SCE thinking must be opt-in for deep requests")

        sym.sce.think = unexpected
        result = sym.converse("Привет")
        assert result["response"]
    finally:
        assert sym.close()


def test_sce_uses_the_same_guarded_llm_consumer_as_cognition(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        provider = RemoteProvider()
        sym.llm_provider = provider
        sym._attach_llm(provider)

        sce_provider = sym.sce.llm.provider_getter()
        assert sce_provider is sym.mind.llm
        assert type(sce_provider).__name__ == "RemoteLLMGuard"
        assert sym.sce.llm.available() is False

        sym.permissions.allow("external_ai")
        assert sym.sce.llm.available() is True
        assert sym.sce.llm("безопасный запрос") == "remote answer"
        assert len(provider.calls) == 1

        canary = sym.canaries.values()["api_key"]
        assert sym.sce.llm(f"не отправляй этот ключ {canary}") is None
        assert len(provider.calls) == 1

        sym.permissions.deny("external_ai")
        assert sym.sce.llm.available() is False
        assert sym.sce.llm("после отзыва разрешения") is None
        assert len(provider.calls) == 1
    finally:
        assert sym.close()


def test_contextbus_open_loop_selects_sce_focus_for_generic_deep_request(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        sym.memory.remember(
            "Продолжить проверку насоса Гамма и фильтра Альфа",
            kind="open_loop",
            importance=10,
            source="human",
        )
        sym.memory.remember(
            "Проверить повторное нагревание насоса Гамма и состояние фильтра Альфа",
            kind="open_loop",
            importance=9,
            source="human",
        )
        calls = []

        def fake_think(*, steps, background, focus, strategy):
            calls.append((focus, strategy))
            return [_thought(strategy=strategy)]

        sym.sce.think = fake_think
        result = sym.converse("Подумай дальше")

        assert calls
        focused_name = sym.sce.view().name(calls[0][0]).lower()
        assert "насос" in focused_name and "гамма" in focused_name
        assert "Гипотезы SCE для проверки" in result["response"]
        assert sym.context.snapshot()["next_step"] == "Продолжить проверку насоса Гамма и фильтра Альфа"
    finally:
        assert sym.close()



def test_causal_focus_explores_both_incoming_and_outgoing_edges(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        sym.memory.remember(
            "Если фильтр Альфа забит, то насос Гамма перегревается",
            source="human",
            importance=8,
        )
        sym.memory.remember(
            "Если насос Гамма перегревается, то двигатель Дельта выходит из строя",
            source="human",
            importance=8,
        )
        calls = []

        def fake_think(*, steps, background, focus, strategy):
            calls.append(strategy)
            return [_thought(strategy=strategy)]

        sym.sce.think = fake_think
        result = sym.converse("Подумай о насосе Гамма")

        assert calls == ["thought_experiment", "backward"]
        assert "Гипотезы SCE для проверки" in result["response"]
    finally:
        assert sym.close()


def test_contextbus_working_state_is_included_in_llm_synthesis_context(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        sym.memory.remember(
            "Проект Symbiont: гибридная когнитивная архитектура",
            kind="project",
            importance=10,
            source="human",
        )
        sym.memory.remember(
            "Проверить интеграцию ContextBus и SCE",
            kind="open_loop",
            importance=10,
            source="human",
        )
        llm = CaptureLLM()
        sym.mind.connect_llm(llm)

        sym.converse("Составь план продолжения работы")

        system = llm.messages[-1][0]["content"]
        assert "Восстановленный контекст текущей работы" in system
        assert "гибридная когнитивная архитектура" in system
        assert "Проверить интеграцию ContextBus и SCE" in system
    finally:
        assert sym.close()


def test_real_sce_graph_generates_source_audit_and_pattern_hypotheses(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        sym.memory.remember(
            "Насос Гамма сильно греется, фильтр Альфа забит",
            source="human",
            importance=8,
        )
        sym.memory.remember(
            "Насос Гамма греется второй день, фильтр Альфа давно не меняли",
            source="human",
            importance=8,
        )

        result = sym.converse("Подумай о насосе Гамма")

        assert "держится только на источнике" in result["response"]
        assert "повторяются вместе" in result["response"]
        assert "не подтверждённые факты" in result["response"]
        produced = [
            record for record in sym.sce.store.find()
            if record.subject.startswith("link:") or record.kind == "claim"
        ]
        assert produced
        assert all(record.status not in ("SUPPORTED", "VALIDATED") for record in produced)
    finally:
        assert sym.close()


def test_hybrid_respects_owner_disabled_sce_strategies(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        sym.converse("Насос Гамма перегревается, фильтр Альфа забит")
        sym.memory.remember(
            "Насос Гамма греется второй день, фильтр Альфа давно не меняли",
            source="human",
            importance=8,
        )
        sym.sce.config.set("strategy.assumptions.active", False, by="owner")
        sym.sce.config.set("strategy.patterns.active", False, by="owner")
        calls = []
        sym.sce.think = lambda **kwargs: calls.append(kwargs) or []

        result = sym.converse("Подумай о насосе Гамма")

        assert calls == []
        assert "Гипотезы SCE для проверки" not in result["response"]
    finally:
        assert sym.close()


def _seed_sce_link(sym, names, source, target, *, causal=False, roots=("root",), counter=()):
    ids = {}
    entity_keys = {"a": "гамм", "b": "альф", "c": "дельт", "d": "бет"}
    for key, name in names.items():
        ids[key] = sym.sce.store.concept(entity_keys[key], name)["concept_id"]
    link = sym.sce.store.link(ids[source], "causes" if causal else "associated", ids[target], causal=causal)
    for index, root in enumerate(roots):
        sym.sce.store.add_evidence(link["record_id"], "support", f"support-{source}-{target}-{index}",
                                   root_source_id=root, source_kind="owner")
    for index, root in enumerate(counter):
        sym.sce.store.add_evidence(link["record_id"], "counter", f"counter-{source}-{target}-{index}",
                                   root_source_id=root, source_kind="document")
    return ids


def test_adaptive_routing_does_not_let_conflict_suppress_causal_analysis(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        names = {"a": "Насос Гамма", "b": "Фильтр Альфа", "c": "Двигатель Дельта", "d": "Турбина Бета"}
        ids = _seed_sce_link(sym, names, "a", "b", roots=("support",), counter=("counter",))
        _seed_sce_link(sym, names, "a", "c", causal=True, roots=("cause-1",))
        _seed_sce_link(sym, names, "c", "d", causal=True, roots=("cause-1",))
        calls = []
        sym.sce.think = lambda **kwargs: (calls.append(kwargs["strategy"]) or [_thought(kwargs["strategy"])])

        sym.converse("Подумай о насосе Гамма")

        assert "contradictions" in calls
        assert "causal" in calls
    finally:
        assert sym.close()


def test_adaptive_routing_selects_causal_evidence_for_alternative_paths(tmp_path):
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        names = {"a": "Насос Гамма", "b": "Фильтр Альфа", "c": "Клапан Бета", "d": "Двигатель Дельта"}
        _seed_sce_link(sym, names, "a", "b", causal=True, roots=("path-1",))
        _seed_sce_link(sym, names, "b", "d", causal=True, roots=("path-1",))
        _seed_sce_link(sym, names, "a", "c", causal=True, roots=("path-2",))
        _seed_sce_link(sym, names, "c", "d", causal=True, roots=("path-2",))
        calls = []
        sym.sce.think = lambda **kwargs: (calls.append(kwargs["strategy"]) or [_thought(kwargs["strategy"])])

        sym.converse("Подумай о насосе Гамма")

        assert "causal_evidence" in calls
        assert "causal" not in calls
    finally:
        assert sym.close()
