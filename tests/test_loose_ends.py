"""Концы, которые раньше висели: команда из справки, имя модели и строки, от которых в ответе один шум."""
import contextlib
import io

import pytest

import symbiont_core


@pytest.fixture
def sym(tmp_path):
    return symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)


def run(sym, line):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        symbiont_core.Shell(sym).execute(line)
    return out.getvalue()


def test_tool_from_the_help_works(sym):
    assert "get_balance" in run(sym, "tool")
    assert '"ok": true' in run(sym, "tool get_balance")
    assert "Unknown tool" in run(sym, "tool нет-такого")
    sym.converse("Ключ лежит в комоде")
    assert "комоде" in run(sym, "tool memory_search ключ")


class Model:
    name, last_problem, has_api_key = "openai", None, False
    max_tokens, temperature, thinking = 512, 0.7, False

    def __init__(self, served, model="llama3.2", url="http://127.0.0.1:11434"):
        self.served, self.model, self.url, self.calls = served, model, url, 0

    def is_available(self):
        return True

    def list_models(self):
        self.calls += 1
        if isinstance(self.served, Exception):
            raise self.served
        return self.served


@pytest.mark.parametrize("served, real", [
    (["/data/home/models/qwen2.5-1.5b-instruct-q4_k_m.gguf"], "qwen2.5-1.5b-instruct-q4_k_m"),
    (["llama3.2:latest"], ""), (["llama3.2", "qwen"], ""), ([], ""), (OSError("нет связи"), "")])
def test_the_model_is_called_by_its_real_name(sym, served, real):
    sym.llm_provider = Model(served)
    assert sym.llm_real_model() == real


def test_a_distant_server_is_not_asked(sym):
    sym.llm_provider = Model(["other"], url="https://models.example.com")
    assert sym.llm_real_model() == "" and sym.llm_provider.calls == 0


def test_no_model_no_name(sym):
    assert sym.llm_real_model() == ""


def test_the_banner_shows_the_real_model(sym):
    sym.llm_provider = Model(["/models/qwen2.5-1.5b.gguf"])
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        symbiont_core.Shell(sym).banner()
    assert "LLM: qwen2.5-1.5b, местная" in out.getvalue()


def test_new_memory_has_no_empty_table(sym):
    tables = {row[0] for row in sym.memory.db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "ambient_log" not in tables and "memories" in tables
