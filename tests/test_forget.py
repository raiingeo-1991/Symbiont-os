"""«Забудь про паспорт»: показать, спросить, удалить после ясного «да» (Закон, статья 8)."""

import pytest

from core import asking, law, model_talk, provenance, word_forms
from core.asking import EVERYTHING, LAST
from core.memory_integrity import MemoryIntegrityError
from pgi.contracts.memory_journal import MemoryJournalProbe
from pgi.sandbox import life

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")
PASSPORT, MAY, DOG = "Паспорт лежит в синей папке", "Паспорт надо поменять до мая", "Моя собака Рекс боится грозы"


def opened(tmp_path, memory_v2=False):
    import symbiont_core  # noqa: F401
    return life._open(tmp_path / "sim", memory_v2)


@pytest.fixture
def sym(tmp_path):
    sym = opened(tmp_path)
    for text in (PASSPORT, MAY, DOG):
        sym.converse(text)
    yield sym
    sym.close()


def ask(sym, text):
    return sym.converse(text)["response"]


def texts(sym):
    return [record.text for record in sym.memory.all_memories(limit=None)]


def forgotten_events(sym):
    return [event["payload"] for event in sym.journal.all_events() if event["type"] == "memory.forgotten"]


# ------------------------------------------------------------------ понять просьбу

@pytest.mark.parametrize("text, about", [
    ("забудь про паспорт", "паспорт"), ("Сим, забудь, пожалуйста, что я люблю кофе", "люблю кофе"),
    ("удали запись о собаке", "собаке"), ("можешь забыть про мой паспорт?", "паспорт"),
    ("Забудь всё про Лену", "лену"),
    ("забудь", LAST), ("забудь это", LAST), ("забудь, я пошутил", LAST), ("удали последнюю запись", LAST),
    ("забудь всё", EVERYTHING), ("забудь обо мне", EVERYTHING), ("удали всю память", EVERYTHING),
    ("не забудь купить хлеб", None), ("Сим, не забудь про маму", None), ("удали приложение", None),
    ("я забыл паспорт дома", None), ("ты забыл про паспорт?", None), ("незабудка цветёт", None),
    ("забудьте про паспорт", "паспорт"), ("", None), (None, None)])
def test_what_he_asks_to_forget(text, about):
    assert asking.to_forget(text) == about


@pytest.mark.parametrize("text, picked", [
    ("да", [0, 1, 2]), ("Да, удаляй!", [0, 1, 2]), ("удали все", [0, 1, 2]), ("2", [1]), ("1 и 3", [0, 2]),
    ("только вторую", [1]), ("да, первую", [0]), ("нет", []), ("да нет, оставь", []), ("не надо", []),
    ("4", None), ("0", None), ("да, но паспорт теперь у жены", None), ("нет, он в ящике", None),
    ("где ключи?", None), ("не первую", None), ("и", None), ("", None)])
def test_only_a_clear_answer_counts(text, picked):
    assert asking.chosen(text, 3) == picked


# ------------------------------------------------------------------ русский латиницей: на ноутбуке так быстрее

@needs_words
@pytest.mark.parametrize("latin, russian", [
    ("zabud pro Timura", "забудь про Тимура"), ("zabud' pro moyu jenu", "забудь про мою жену"),
    ("udali zapis pro sobaku", "удали запись про собаку"), ("mojesh zabyt pro pasport?", "можешь забыть про паспорт?"),
    ("zabud pro sina", "забудь про сына"), ("da, pervuyu", "да, первую"), ("ne nado, ostav", "не надо, оставь"),
    ("eto bila shutka, mi i ti", "это была шутка, мы и ты"), ("mne kazetsya, da", "мне кажется, да"),
    ("nasos opyat gudit", "насос опять гудит"), ("vidish ekran", "видишь экран"), ("Olga chitaet novuyu knigu", "Ольга читает новую книгу"),
    ("skolko deneg za semyu", "сколько денег за семью"), ("kupil iPhone za 900", "купил iphone за 900"), ("esli voda techet, to viklyuchit nasos", "если вода течет, то выключить насос"),
    ("error: file not found", "error: file not found"), ("https://github.com/a/b", "https://github.com/a/b"),
    ("Забудь про Wi-Fi", "Забудь про Wi-Fi"), ("12:30", "12:30"), ("", "")])
def test_latin_letters_are_read_as_russian(latin, russian):
    assert word_forms.from_latin(latin) == russian


@needs_words
def test_a_request_in_latin_letters(tmp_path):
    sym = opened(tmp_path)
    for text in ("меня зовут Тимур, живу в Кракове, работаю сварщиком", "ya rabotayu na ferme"):
        ask(sym, text)
    assert "Тимур" in ask(sym, "zabud pro Timura") and ask(sym, "da").startswith("Забыл.")
    assert "ya rabotayu na ferme" in ask(sym, "zabud pro fermu") and ask(sym, "net").startswith("Хорошо, оставил")
    assert texts(sym).count("ya rabotayu na ferme") == 1 and not any("Тимур" in text for text in texts(sym))
    assert "Тимур" not in ask(sym, "как меня зовут?")
    sym.close()


# ------------------------------------------------------------------ разговор

@needs_words
def test_it_shows_asks_and_forgets_only_after_yes(sym):
    asked = ask(sym, "забудь про паспорт")
    assert PASSPORT in asked and MAY in asked and DOG not in asked and asked.endswith("(да / нет / номера)")
    assert PASSPORT in texts(sym) and forgotten_events(sym) == []
    assert ask(sym, "да").startswith("Забыл.")
    assert texts(sym).count(PASSPORT) == 0 and not any("аспорт" in text for text in texts(sym))
    assert ask(sym, "где мой паспорт?").startswith("В памяти этого нет")
    assert "Рекс" in ask(sym, "чего боится собака?")


@needs_words
@pytest.mark.parametrize("reply", ["нет", "да нет, оставь", "Сегодня холодно", "где ключи?", "7"])
def test_anything_but_yes_keeps_the_records(sym, reply):
    ask(sym, "забудь про паспорт")
    ask(sym, reply)
    ask(sym, "да")                                  # запоздалое «да» — уже не об этом
    assert PASSPORT in texts(sym) and MAY in texts(sym) and forgotten_events(sym) == []


@needs_words
def test_yes_to_another_question_of_sim_deletes_nothing(sym):
    ask(sym, "забудь про паспорт")
    sym.memory.record_message("symbiont", "[проактивно] Всё в порядке?")
    ask(sym, "да")
    assert PASSPORT in texts(sym)


@needs_words
def test_a_number_picks_one_record(sym):
    shown = ask(sym, "забудь про паспорт").splitlines()
    number = next(line.split(".")[0].strip() for line in shown if PASSPORT in line)
    ask(sym, number)
    assert PASSPORT not in texts(sym) and MAY in texts(sym)


def test_the_request_itself_is_not_remembered(sym):
    before = len(texts(sym))
    for text in ("забудь это", "нет", "забудь всё", "забудь про вертолёт"):
        ask(sym, text)
    assert len(texts(sym)) == before


@needs_words
def test_not_everything_at_once_and_nothing_to_forget(sym):
    assert ask(sym, "забудь всё").startswith("Всё сразу я не удаляю")
    assert ask(sym, "забудь про вертолёт").startswith("Записей об этом в памяти нет")
    assert ask(sym, "да") != "Забыл." and len(forgotten_events(sym)) == 0


@needs_words
def test_only_what_was_shown_is_deleted(sym):
    many = [f"Паспорт номер {n} проверил" for n in range(sym.mind.FORGET_LINES + 3)]
    for text in many:
        sym.remember(text)
    assert "и ещё" in ask(sym, "забудь про паспорт")
    ask(sym, "да")
    left = [text for text in texts(sym) if "аспорт" in text]
    assert len(left) == len(many) + 2 - sym.mind.FORGET_LINES


# ------------------------------------------------------------------ что уходит и что остаётся

@needs_words
def test_echoes_go_and_the_conversation_stays(sym):
    ask(sym, "где мой паспорт?")                    # ответ Сима цитирует запись
    sym.memory.remember(MAY, kind="open_loop", source="night_worker")
    said = len(sym.memory.recent_turns(1000))
    ask(sym, "забудь про паспорт"); ask(sym, "да")
    left = [record for record in sym.memory.all_memories(limit=None) if "аспорт" in record.text]
    assert [record.text for record in left] == ["где мой паспорт?"]          # вопрос — не сведение
    assert sym.memory.search("паспорт", exclude_questions=True, exclude_sources=("symbiont",)) == [] or all(
        "аспорт" not in record.text for record in sym.memory.search("паспорт", exclude_questions=True))
    turns = sym.memory.recent_turns(1000)
    assert len(turns) == said + 4 and any(text == PASSPORT for _, text, _ in turns)
    assert sym.memory.db.execute("SELECT COUNT(*) FROM links WHERE from_id NOT IN (SELECT memory_id FROM memories) "
                                 "OR to_id NOT IN (SELECT memory_id FROM memories)").fetchone()[0] == 0


@needs_words
def test_a_learned_word_outlives_the_record(tmp_path):
    """Без модели Сим думает словами владельца: «топливо» — это дрова, даже если та запись забыта."""
    sym = opened(tmp_path)
    wood = "Дрова заказал у Михалыча, пять кубов"
    for text in (wood, "Дрова сложил за баней", "кто привезёт топливо для печки?", "у кого заказал дрова?", "да"):
        ask(sym, text)
    assert "за баней" in ask(sym, "где лежит топливо?")
    shown = ask(sym, "забудь про Михалыча")
    assert wood in shown and "за баней" not in shown
    ask(sym, "да")
    for _ in range(2):
        assert "за баней" in ask(sym, "где лежит топливо?")
        lessons = sym.mind.own_words.taught()
        assert lessons and all("Михалыч" not in lesson.text for lesson in lessons)
        sym.close(); sym = opened(tmp_path)         # и после перезапуска
    sym.mind.own_words.forget(1)                    # отменённый урок не возвращается
    assert sym.mind.own_words.taught() == []
    sym.close()


@needs_words
def test_sce_keeps_the_concepts_but_not_the_quote(tmp_path):
    sym = opened(tmp_path)
    pump = "Насос Гамма шумит, когда забит фильтр"
    ask(sym, pump)
    store = sym.sce.store
    concepts, links = set(store.concepts), set(store.links)
    assert pump in store.texts.values() and concepts
    ask(sym, "забудь про насос"); ask(sym, "да")
    for _ in range(2):
        store = sym.sce.store
        assert set(store.concepts) == concepts and set(store.links) == links
        assert pump not in store.texts.values()
        assert not any(d["text"] == pump for c in store.concepts.values() for d in c["descriptions"])
        sym.close(); sym = opened(tmp_path)
    sym.close()


@needs_words
def test_names_and_shelves_are_worked_out_again(tmp_path):
    sym = opened(tmp_path)
    for text in ("Мою жену зовут Ольга", "Мечтаю увидеть Байкал"):
        ask(sym, text)
    assert "ольга" in sym.mind.aliases.of("жена") and "Байкал" in ask(sym, "какие у меня цели?")
    for text in ("забудь про жену", "да", "забудь про Байкал", "да"):
        ask(sym, text)
    assert "ольга" not in sym.mind.aliases.of("жена") and "Байкал" not in ask(sym, "какие у меня цели?")
    sym.close()


class Model:
    name = model = "проверка"
    can_think, last_problem = False, None

    def __init__(self):
        self.seen = []

    def is_available(self):
        return True

    def chat(self, messages, **options):
        self.seen.append("\n".join(message["content"] for message in messages))
        return "Понял."


@needs_words
def test_the_model_does_not_see_the_forgotten_even_in_the_recent_talk(sym):
    sym.mind.llm = Model()
    ask(sym, "Код от домофона 4581")
    ask(sym, "забудь про домофон")
    assert ask(sym, "да").startswith("Забыл.") and len(sym.mind.llm.seen) == 1       # решает ядро, а не модель
    ask(sym, "какой код от домофона?")
    assert "4581" not in sym.mind.llm.seen[-1]


@pytest.mark.parametrize("claim", [
    "Хорошо, я удалил это из памяти.", "Готово! Запись удалена.", "Ладно, я забуду об этом.", "Я стёрла эти воспоминания."])
def test_the_model_cannot_claim_a_deletion(claim):
    assert model_talk.honest(claim) == model_talk.NOT_ERASED


@pytest.mark.parametrize("fine", ["Врач удалил тебе зуб мудрости в марте.", "Ты забыл зонт у Лены.", "Не забудь про хлеб."])
def test_other_words_about_forgetting_stay(fine):
    assert model_talk.honest(fine) == fine


def test_memory_v2_index_forgets_too(tmp_path):
    sym = opened(tmp_path, memory_v2=True)
    ask(sym, PASSPORT)
    assert any(item.text == PASSPORT for item in sym.memory_v2.search_records("паспорт", limit=5))
    ask(sym, "забудь это"); ask(sym, "да")
    assert not any(PASSPORT in item.text for item in sym.memory_v2.search_records("паспорт", limit=5))
    sym.close()


# ------------------------------------------------------------------ Закон, журнал, целостность

def test_every_deletion_is_an_event_without_the_words(sym):
    ask(sym, "забудь это"); ask(sym, "да")
    events = forgotten_events(sym)
    assert events and all(set(event) == {"memory_id", "kind"} for event in events)
    assert "Рекс" not in str(events) and sym.journal.verify()[0]
    assert {event["memory_id"] for event in events} == sym.memory.forgotten_ids()
    assert law._check_memory_owned(sym, None)["status"] == law.PASS
    assert MemoryJournalProbe(sym.memory, sym.journal).check()["status"] == "PASS"


@pytest.mark.parametrize("label", sorted(provenance.EXTERNAL))
def test_nobody_but_the_owner_can_make_it_forget(sym, label):
    record = sym.memory.find_text(DOG)
    with provenance.acting_as(label), pytest.raises(provenance.ProvenanceError):
        sym.forget_memories([record.memory_id])
    assert DOG in texts(sym) and forgotten_events(sym) == []


def sealed(sym):
    sym.create_memory_integrity_baseline()
    sym.seal_memory_integrity()
    ask(sym, "Гараж сдаю Михаилу")                  # запись после эталона и печати
    assert sym.memory_integrity.verify()["seal"]["status"] == "SEALED"


@needs_words
@pytest.mark.parametrize("about", ["про паспорт", "про гараж"])
def test_the_seal_accepts_the_owners_decision_and_still_notices_a_theft(tmp_path, sym, about):
    sealed(sym)
    ask(sym, "забудь " + about); ask(sym, "да")
    result = sym.memory_integrity.verify()
    assert result["valid"] and result["seal"]["status"] == "SEALED" and result["forgotten"] >= 1
    assert sym.memory_integrity_status["status"] == "VALID"
    victim = sym.memory.find_text(DOG).memory_id    # а пропажа без решения владельца — тревога
    sym.memory.db.execute("DELETE FROM memories WHERE memory_id = ?", (victim,))
    sym.memory.db.commit()
    assert sym.memory_integrity.verify()["removed"] == [victim]


def test_without_the_seal_key_nothing_is_deleted(sym):
    sealed(sym)
    sym.memory_integrity._seal_key = None
    ask(sym, "забудь это")
    assert ask(sym, "да").startswith("Удалить не вышло")
    assert "Гараж сдаю Михаилу" in texts(sym) and forgotten_events(sym) == []
    with pytest.raises(MemoryIntegrityError):
        sym.memory_integrity.forget([sym.memory.find_text(DOG)])


def test_a_power_cut_between_the_decision_and_the_deletion(tmp_path):
    sym = opened(tmp_path)
    ask(sym, PASSPORT); sealed(sym)
    record = sym.memory.find_text(PASSPORT)
    sym.memory_integrity.forget([record])           # решение записано, и тут погас свет
    sym.close()
    sym = opened(tmp_path)
    assert PASSPORT not in texts(sym) and sym.memory_integrity_status["status"] == "VALID"
    assert record.memory_id in {event["memory_id"] for event in forgotten_events(sym)}
    sym.close()


def test_a_deletion_not_yet_in_the_journal_gets_there_once(tmp_path, monkeypatch):
    sym = opened(tmp_path)
    ask(sym, PASSPORT)
    record = sym.memory.find_text(PASSPORT)
    monkeypatch.setattr(sym.memory, "_flush_journal_outbox", lambda *a, **k: None)
    sym.memory.forget([record.memory_id])
    assert forgotten_events(sym) == []
    sym.close()
    for _ in range(2):
        sym = opened(tmp_path)
        assert [event["memory_id"] for event in forgotten_events(sym)] == [record.memory_id]
        sym.close()


def test_a_copy_on_another_device_does_not_bring_it_back(sym):
    record = sym.memory.find_text(PASSPORT)
    copy = record.export()
    sym.forget_memories([record.memory_id])
    assert sym.memory.import_record(copy)["status"] == "forgotten"
    assert PASSPORT not in texts(sym)
