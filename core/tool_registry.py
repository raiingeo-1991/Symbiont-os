"""ToolContext, LLMToolAdapter, ToolRegistry (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List


@dataclass(frozen=True)
class ToolContext:
    """Narrow operation boundary exposed to ToolRegistry."""

    memory_search: Callable[[str], List[Dict[str, Any]]]
    get_balance: Callable[[], Dict[str, Any]]
    list_peers: Callable[[], List[Dict[str, Any]]]
    verify_journal: Callable[[], Dict[str, Any]]
    ask_llm: Callable[[str], Dict[str, Any]]


class LLMToolAdapter:
    """Late-bound LLM access without exposing the Core to ToolRegistry."""

    def __init__(self):
        self._provider = None

    def set_provider(self, provider):
        self._provider = provider

    def __call__(self, prompt=""):
        provider = self._provider
        if provider is None or not provider.is_available():
            return {"answer": "[LLM не подключён]"}
        answer = provider.chat([{"role": "user", "content": prompt}])
        return {"answer": answer or "[пусто]"}


class ToolRegistry:
    def __init__(self, context: ToolContext):
        self.context = context
        self.tools: Dict[str, Callable] = {}
        self.register("memory_search", self._memory_search)
        self.register("get_balance", self.context.get_balance)
        self.register("list_peers", self.context.list_peers)
        self.register("verify_journal", self.context.verify_journal)
        self.register("ask_llm", self._ask_llm)

    def register(self, name, fn): self.tools[name] = fn

    def call(self, name, **kwargs):
        if name not in self.tools:
            return {"ok": False, "error": f"Unknown tool: {name}"}
        try:
            result = self.tools[name](**kwargs)
            return {"ok": True, "tool": name, "result": result}
        except Exception as e:
            return {"ok": False, "tool": name, "error": str(e)}

    def list_tools(self): return list(self.tools.keys())

    def _memory_search(self, query=""):
        return self.context.memory_search(query)

    def _ask_llm(self, prompt=""):
        return self.context.ask_llm(prompt)
