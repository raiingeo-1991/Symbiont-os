from types import SimpleNamespace

import symbiont_core as core
from symbiont_core import Shell

# Commands accepted by Shell.execute before it was turned into a table.
# If you add or remove a command on purpose, update this set.
EXPECTED_COMMANDS = {
    "exit", "quit", "help", "меню", "помощь", "status", "permission", "memory-integrity", "immunity",
    "say", "remember", "memory", "recall", "pattern", "emotions", "today", "links",
    "night", "ночь", "morning", "утро", "proactive", "проактивно",
    "listen", "слушать", "llm", "name", "имя", "alias", "алиас", "style", "стиль",
    "role", "роль", "trait", "черта", "restore", "восстановить", "body", "тело",
    "peers", "пиры", "quest", "квест", "tools", "decide", "sync", "food", "balance",
    "verify", "speak", "голос", "услышь", "notify", "sensor", "location", "vibrate",
    "body_info", "pgi", "tsk",
    "знакомство", "onboarding", "обо", "owner", "закон", "law",
    "чувства", "feelings",  # CD-09
    "мышление", "sce",
    "доход", "income", "порог", "threshold",
    "работа", "work",
    "перенос", "transfer", "копия", "backup",
    "сервис", "service",
    "сеть", "network",
    "мандат", "mandate",
    "память2", "memory2", "смысл", "meaning", "слова", "закономерности", "полки", "печать",
    "свидетель", "witness",
}


class FakeMind:
    def build_links(self, mem_id, text):
        return []


class FakeSym:
    """Minimal node for the conversation fallback and sync."""

    def __init__(self, root=None):
        self.remembered = []
        self.spoken = []
        self.mind = FakeMind()
        self.root = root
        self.sync_engine = SimpleNamespace(export_snapshot=lambda: {"count": 0})

    def remember(self, text, kind="general", importance=5):
        self.remembered.append((text, kind, importance))
        return "mem-1"

    def speak(self, text):
        self.spoken.append(text)
        return {"response": "ok", "source": "fake"}

    def converse(self, text):
        # Mirrors Symbiont.converse(): the dialogue turn lives in the Core.
        mem_id = self.remember(text, kind="dialog", importance=5)
        links = self.mind.build_links(mem_id, text)
        result = self.speak(text)
        result["links"] = links
        return result


def test_command_table_matches_previous_command_set():
    assert set(Shell.COMMANDS) == EXPECTED_COMMANDS


def test_every_registered_command_points_to_an_existing_method():
    for command, method_name in Shell.COMMANDS.items():
        assert callable(getattr(Shell, method_name, None)), (command, method_name)


def test_aliases_share_one_handler():
    for first, second in [("night", "ночь"), ("morning", "утро"), ("proactive", "проактивно"),
                          ("listen", "слушать"), ("name", "имя"), ("alias", "алиас"),
                          ("style", "стиль"), ("role", "роль"), ("trait", "черта"),
                          ("restore", "восстановить"), ("body", "тело"), ("peers", "пиры"),
                          ("quest", "квест"), ("speak", "голос"), ("exit", "quit"),
                          ("feelings", "чувства")]:
        assert Shell.COMMANDS[first] == Shell.COMMANDS[second], (first, second)


def test_listen_keeps_old_split_between_ambient_and_microphone():
    # Previously "listen" was always handled by the ambient-listener branch and only
    # "услышь" reached the microphone branch.
    assert Shell.COMMANDS["listen"] == "_cmd_listen_ambient"
    assert Shell.COMMANDS["слушать"] == "_cmd_listen_ambient"
    assert Shell.COMMANDS["услышь"] == "_cmd_listen_mic"


def test_exit_commands_stop_the_shell(capsys):
    shell = Shell(FakeSym())
    assert shell.execute("exit") is False
    assert shell.execute("QUIT") is False
    assert capsys.readouterr().out.count("Пока.") == 2


def test_command_name_is_case_insensitive_and_unknown_text_is_conversation(capsys):
    sym = FakeSym()
    shell = Shell(sym)
    assert shell.execute("привет, как дела") is True
    assert sym.remembered == [("привет, как дела", "dialog", 5)]
    assert sym.spoken == ["привет, как дела"]
    assert "ok" in capsys.readouterr().out


def test_tool_prefix_is_not_a_command_like_before(capsys):
    # Characterization: the old `cmd.startswith("tool ")` branch was unreachable because
    # `cmd` is only the first word. "tool x" therefore falls through to conversation.
    # If you decide to fix it, register "tool" in COMMANDS and update this test.
    sym = FakeSym()
    shell = Shell(sym)
    assert "tool" not in Shell.COMMANDS
    assert shell.execute("tool memory_search hello") is True
    assert sym.spoken == ["tool memory_search hello"]


def test_sync_from_is_handled_by_plain_sync_like_before(tmp_path, capsys):
    # Characterization: the old `cmd == "sync from"` branch was unreachable.
    sym = FakeSym(root=tmp_path)
    shell = Shell(sym)
    assert shell.execute("sync from") is True
    out = capsys.readouterr().out
    assert out.startswith("Snapshot:") and (tmp_path / "sync_export.json").exists()


def test_handler_is_resolved_at_call_time():
    shell = Shell(FakeSym())
    shell._cmd_help = lambda arg: "stub:" + arg
    assert shell.execute("help me") == "stub:me"


def test_shell_core_is_importable_as_before():
    assert core.Shell is Shell
