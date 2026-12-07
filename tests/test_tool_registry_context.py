from dataclasses import FrozenInstanceError

import pytest

from symbiont_core import LLMToolAdapter, ToolContext, ToolRegistry


class FakeProvider:
    def __init__(self, available=True, answer="test answer"):
        self.available = available
        self.answer = answer
        self.messages = None

    def is_available(self):
        return self.available

    def chat(self, messages):
        self.messages = messages
        return self.answer


def make_registry():
    calls = []
    context = ToolContext(
        memory_search=lambda query: calls.append(("memory_search", query)) or [
            {"id": "m1", "text": "remembered"}
        ],
        get_balance=lambda: {"balance": 12.5},
        list_peers=lambda: [{"id": "p1", "name": "peer", "ip": "127.0.0.1"}],
        verify_journal=lambda: {"valid": True, "events": 7},
        ask_llm=lambda prompt: {"answer": f"answer:{prompt}"},
    )
    return ToolRegistry(context), calls, context


def test_registry_exposes_exactly_the_five_existing_tools():
    registry, _, _ = make_registry()
    assert registry.list_tools() == [
        "memory_search", "get_balance", "list_peers", "verify_journal", "ask_llm"
    ]
    assert not hasattr(registry, "node")


def test_memory_search_preserves_result_shape_and_default_query():
    registry, calls, _ = make_registry()
    assert registry.call("memory_search") == {
        "ok": True,
        "tool": "memory_search",
        "result": [{"id": "m1", "text": "remembered"}],
    }
    assert calls == [("memory_search", "")]


def test_read_tools_preserve_result_shapes():
    registry, _, _ = make_registry()
    assert registry.call("get_balance")["result"] == {"balance": 12.5}
    assert registry.call("list_peers")["result"][0]["id"] == "p1"
    assert registry.call("verify_journal")["result"] == {"valid": True, "events": 7}
    assert registry.call("ask_llm", prompt="hello")["result"] == {"answer": "answer:hello"}


def test_unknown_tool_error_is_unchanged():
    registry, _, _ = make_registry()
    assert registry.call("missing") == {"ok": False, "error": "Unknown tool: missing"}


def test_tool_exception_is_contained_in_existing_error_shape():
    context = ToolContext(
        memory_search=lambda query: (_ for _ in ()).throw(RuntimeError("memory unavailable")),
        get_balance=lambda: {},
        list_peers=lambda: [],
        verify_journal=lambda: {"valid": True, "events": 0},
        ask_llm=lambda prompt: {"answer": ""},
    )
    registry = ToolRegistry(context)
    assert registry.call("memory_search", query="x") == {
        "ok": False, "tool": "memory_search", "error": "memory unavailable"
    }
    assert registry.call("get_balance")["ok"] is True


def test_context_is_immutable_and_contains_only_operation_fields():
    _, _, context = make_registry()
    assert set(context.__dataclass_fields__) == {
        "memory_search", "get_balance", "list_peers", "verify_journal", "ask_llm"
    }
    with pytest.raises(FrozenInstanceError):
        context.get_balance = lambda: {"balance": 0}


def test_llm_adapter_supports_late_provider_connection_and_disable():
    adapter = LLMToolAdapter()
    assert adapter("before") == {"answer": "[LLM не подключён]"}

    provider = FakeProvider(answer="connected")
    adapter.set_provider(provider)
    assert adapter("hello") == {"answer": "connected"}
    assert provider.messages == [{"role": "user", "content": "hello"}]

    adapter.set_provider(None)
    assert adapter("after") == {"answer": "[LLM не подключён]"}


def test_llm_adapter_preserves_empty_answer_fallback():
    adapter = LLMToolAdapter()
    adapter.set_provider(FakeProvider(answer=""))
    assert adapter("hello") == {"answer": "[пусто]"}
