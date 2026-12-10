"""Знакомство с владельцем: разговор, подтверждение, «обо мне», забывание."""
import json
from types import SimpleNamespace

import pytest

import symbiont_core as core
from core.onboarding import Onboarding, extract_name, style_for
from core.owner_profile import OwnerProfile


class Journal:
    def __init__(self):
        self.events = []

    def append(self, kind, payload):
        self.events.append((kind, payload))


def conversation(owner, answers, apply_style=None):
    said, asked = [], []
    queue = list(answers)

    def ask(question):
        asked.append(question)
        return queue.pop(0) if queue else "стоп"

    result = Onboarding(owner, ask, said.append, "Сим", apply_style).run()
    return result, said, asked


FULL = ["Алекс", "на ты", "40", "мастерская, ремонт техники", "с утра до вечера",
        "с моим проектом", "1", "1", "вечером можно", "семья", "не писать ночью",
        "", "да"]


@pytest.fixture
def owner(tmp_path):
    return OwnerProfile(tmp_path / "owner.json", Journal())


def test_full_conversation_saves_only_after_yes(owner, tmp_path):
    styles = []
    result, said, asked = conversation(owner, FULL, lambda l, t: styles.append(style_for(l, t)))
    assert result["saved"] is True
    assert owner.is_onboarded()
    assert owner.get("name") == "Алекс" and owner.get("age") == 40
    assert owner.display("answer_length") == "коротко" and owner.display("tone") == "тепло"
    assert owner.get("forbidden") == "не писать ночью"
    assert "about" in result["skipped"]
    assert styles == ["short"]
    assert any("Приятно познакомиться, Алекс." in line for line in said)
    assert any(line.startswith("Вот что я понял") for line in said)
    saved = json.loads((tmp_path / "owner.json").read_text(encoding="utf-8"))
    assert saved["fields"]["occupation"] == "мастерская, ремонт техники"


def test_stop_saves_nothing(owner, tmp_path):
    result, said, _ = conversation(owner, ["Алекс", "стоп"])
    assert result == {"saved": False, "reason": "stopped", "skipped": []}
    assert not (tmp_path / "owner.json").exists()
    assert any("ничего не сохранил" in line for line in said)


def test_no_at_summary_saves_nothing(owner, tmp_path):
    answers = FULL[:-1] + ["нет"]
    result, _, _ = conversation(owner, answers)
    assert result["saved"] is False
    assert not (tmp_path / "owner.json").exists()


def test_everything_skipped_is_fine(owner, tmp_path):
    result, said, _ = conversation(owner, [""] * 15)
    assert result["saved"] is False and result["reason"] == "empty"
    assert not (tmp_path / "owner.json").exists()


def test_correction_by_number(owner):
    answers = FULL[:-1] + ["1", "Александр", "да"]
    result, _, asked = conversation(owner, answers)
    assert result["saved"] is True
    assert owner.get("name") == "Александр"
    # the re-asked question shows the answer given a moment ago
    assert any("сейчас: Алекс" in q for q in asked)


def test_tone_line_can_be_corrected(owner):
    answers = FULL[:-1] + ["8", "2", "2", "да"]   # 8 = «Тон» in the summary
    result, _, _ = conversation(owner, answers)
    assert result["saved"] is True
    assert owner.display("answer_length") == "подробно"
    assert owner.display("tone") == "по-деловому"


def test_choice_accepts_words(owner):
    answers = FULL[:6] + ["подробно", "по-деловому"] + FULL[8:]
    conversation(owner, answers)
    assert owner.get("answer_length") == "detailed" and owner.get("tone") == "business"
    assert style_for("detailed", "business") == "direct"


def test_minor_is_told_about_guardians(owner):
    answers = ["Аня", "", "14"] + [""] * 9 + ["да"]
    _, said, _ = conversation(owner, answers)
    assert any("опекун" in line for line in said)
    assert owner.is_adult() is False


def test_age_must_be_a_number(owner):
    answers = ["Алекс", "", "много", "40"] + [""] * 9 + ["да"]
    _, said, _ = conversation(owner, answers)
    assert owner.get("age") == 40
    assert any("числом" in line for line in said)


def test_rerun_keeps_previous_answers_on_enter(owner):
    conversation(owner, FULL)
    answers = [""] * 12 + ["да"]
    result, _, asked = conversation(owner, answers)
    assert result["saved"] is True and result["changed"] == []
    assert owner.get("name") == "Алекс"
    assert any("сейчас: Алекс" in q for q in asked)


def test_changed_value_keeps_history_forget_removes_it(owner, tmp_path):
    owner.update({"name": "Алекс"}, complete=True)
    owner.update({"name": "Александр"})
    data = json.loads((tmp_path / "owner.json").read_text(encoding="utf-8"))
    assert data["history"][0]["old"] == "Алекс"
    assert owner.remove("name") is True
    data = json.loads((tmp_path / "owner.json").read_text(encoding="utf-8"))
    assert "name" not in data["fields"]
    assert all(h["field"] != "name" for h in data["history"])


def test_journal_never_holds_the_answers(owner):
    conversation(owner, FULL)
    owner.remove("age")
    text = json.dumps(owner.journal.events, ensure_ascii=False)
    assert "owner.profile.updated" in text and "owner.profile.field_removed" in text
    for secret in ("Алекс", "40", "мастерская", "не писать ночью"):
        assert secret not in text


def test_damaged_file_is_quarantined_not_overwritten(tmp_path):
    path = tmp_path / "owner.json"
    path.write_text("{broken", encoding="utf-8")
    owner = OwnerProfile(path, Journal())
    assert owner.quarantined and not path.exists()
    assert list(tmp_path.glob("owner.json.corrupt-*"))
    assert owner.journal.events[0][0] == "owner.profile.quarantined"


def test_unknown_field_is_rejected(owner):
    with pytest.raises(ValueError):
        owner.update({"password": "x"})


# ---------------------------------------------------------------- cognition

def engine_with(owner):
    engine = core.CognitiveEngine.__new__(core.CognitiveEngine)
    engine.owner = owner
    return engine


def test_owner_question_before_acquaintance(owner):
    answer = engine_with(owner)._owner_answer("Что ты знаешь обо мне?")
    assert "знакомство" in answer


def test_owner_question_answers_only_from_owner_words(owner):
    conversation(owner, FULL)
    engine = engine_with(owner)
    answer = engine._owner_answer("что ты знаешь обо мне?")
    assert "Вот что ты сам мне рассказал" in answer and "Возраст: 40" in answer
    assert engine._owner_answer("Как меня зовут?") == "Тебя зовут Алекс."
    assert engine._owner_answer("какая погода?") is None


def test_owner_words_reach_the_llm_prompt(owner):
    conversation(owner, FULL)
    engine = engine_with(owner)
    assert "Чего делать нельзя: не писать ночью" in engine._owner_prompt()


# ---------------------------------------------------------------- shell

def shell_with(owner, inputs, monkeypatch, capsys):
    sym = SimpleNamespace(owner=owner, profile=SimpleNamespace(name=lambda: "Сим"))
    shell = core.Shell(sym)
    queue = list(inputs)
    monkeypatch.setattr("builtins.input", lambda prompt="": queue.pop(0) if queue else "стоп")
    return shell


def test_about_me_lists_and_forgets_with_confirmation(owner, monkeypatch, capsys):
    conversation(owner, FULL)
    shell = shell_with(owner, ["да"], monkeypatch, capsys)
    shell.execute("обо мне")
    out = capsys.readouterr().out
    assert "1. Имя: Алекс" in out and "обо мне забыть" in out
    shell.execute("обо мне забыть 3")
    assert owner.get("age") is None
    assert "Забыл «Возраст»" in capsys.readouterr().out


def test_forget_can_be_cancelled(owner, monkeypatch, capsys):
    conversation(owner, FULL)
    shell = shell_with(owner, ["нет"], monkeypatch, capsys)
    shell.execute("обо мне забыть 1")
    assert owner.get("name") == "Алекс"


def test_obo_without_mne_is_a_normal_message(owner, monkeypatch, capsys):
    shell = shell_with(owner, [], monkeypatch, capsys)
    seen = []
    shell._converse = lambda raw: seen.append(raw) or True
    shell.execute("обо всём подумай")
    assert seen == ["обо всём подумай"]


def test_no_offer_without_a_terminal(owner, monkeypatch, capsys):
    shell = shell_with(owner, ["да"], monkeypatch, capsys)
    monkeypatch.setattr(core.sys.stdin, "isatty", lambda: False, raising=False)
    shell._offer_onboarding()
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("said, name", [
    ("меня зовут Алекс", "Алекс"), ("меня завут Алекс", "Алекс"), ("Я алекс.", "Алекс"),
    ("зовут меня Алекс", "Алекс"), ("Алекс", "Алекс"), ("алекс иванов", "Алекс Иванов"),
])
def test_name_is_taken_from_the_phrase(said, name):
    assert extract_name(said) == name


def test_conversation_stores_only_the_name(owner):
    conversation(owner, ["меня завут Алекс"] + [""] * 11 + ["да"])
    assert owner.get("name") == "Алекс"
