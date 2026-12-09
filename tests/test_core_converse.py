import pytest

from symbiont_core import Shell, Symbiont


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    yield sym
    sym.close()


def test_converse_remembers_owner_words_and_own_reply(sym):
    result = sym.converse("Как дела с проектом Symbiont?")

    question = sym.memory.get_by_id(result["memory_id"])
    reply = sym.memory.get_by_id(result["reply_memory_id"])

    assert question is not None
    assert question.text == "Как дела с проектом Symbiont?"
    assert question.kind == "dialog"
    assert question.source == "human"

    assert reply is not None
    assert reply.text == result["response"].strip()
    assert reply.kind == "dialog"
    assert reply.source == "symbiont"
    assert reply.metadata["in_reply_to"] == question.memory_id


def test_converse_links_question_to_reply(sym):
    result = sym.converse("Запомни, что я начал проект в 35 лет")

    links = sym.memory.links_of(result["memory_id"])
    reply_links = [l for l in links if l["kind"] == "reply"]

    assert len(reply_links) == 1
    assert reply_links[0]["from_id"] == result["memory_id"]
    assert reply_links[0]["to_id"] == result["reply_memory_id"]


def test_converse_still_builds_associative_links(sym):
    first = sym.remember("Контроль воды на птицефабрике", kind="experience")

    result = sym.converse("Контроль воды на птицефабрике сегодня")

    common = [l for l in result["links"] if l["with"].memory_id == first]
    assert common


def test_converse_keeps_answer_when_reply_cannot_be_stored(sym, monkeypatch):
    original = sym.memory.remember

    def failing_remember(text, *args, **kwargs):
        if kwargs.get("source") == "symbiont":
            raise OSError("disk full")
        return original(text, *args, **kwargs)

    monkeypatch.setattr(sym.memory, "remember", failing_remember)

    result = sym.converse("Проверка устойчивости")

    assert result["response"]
    assert result["reply_memory_id"] is None
    assert sym.memory.get_by_id(result["memory_id"]) is not None


def test_shell_say_and_free_talk_use_core_converse(sym, monkeypatch, capsys):
    calls = []
    original = sym.converse

    def tracking(text):
        calls.append(text)
        return original(text)

    monkeypatch.setattr(sym, "converse", tracking)
    shell = Shell(sym)

    shell._cmd_say("привет через say")
    shell._converse("привет без команды")

    assert calls == ["привет через say", "привет без команды"]
