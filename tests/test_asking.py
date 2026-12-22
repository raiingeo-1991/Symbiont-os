"""Вопрос или рассказ: в телефоне «?» часто не ставят, а рассказ может начинаться теми же словами."""

import pytest

from core import word_forms
from core.local_reasoning import is_question, is_rule_statement
from pgi.sandbox import habits, human, life, shelves, talk
from pgi.sandbox.life import Ask, Say

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


@pytest.mark.parametrize("text", [
    "где мои ключи", "ну где там мой паспорт", "куда я дел зарядку", "откуда у нас эта кошка", "когда приходит посылка",
    "слушай когда у меня зубной", "кем работает мой брат", "кому я должен денег", "с кем я ходил в кино",
    "на каком этаже живет тетя", "до какого числа надо заплатить", "какую пиццу любит дочка", "из-за чего мы поругались",
    "чей зонт у нас в коридоре", "во сколько завтра встреча", "скажи где лежат документы", "напомни как зовут врача",
    "ты помнишь где я оставил машину", "не помнишь куда я записал пароль", "расскажи что я говорил про ремонт",
    "почему", "что подарить маме", "почему я уволился с завода", "Сколько стоит аренда?", "ты купил хлеб?"])
def test_a_question_needs_no_mark(text):
    assert is_question(text)


@needs_words
@pytest.mark.parametrize("text", [
    "а паспорт где", "ключи где лежат", "когда у мамы день рождения", "кгода у меня врач", "скоько стоит замена масла",
    "кроссовки какого размера брать", "когда поменять фильтр для воды", "когда придёт мастер чинить кран", "врача как зовут"])
def test_the_dictionary_finds_the_harder_ones(text):
    assert is_question(text)


@pytest.mark.parametrize("text", [
    "как раз сегодня купил билеты в театр", "как обычно встал в шесть", "как только приеду, позвоню брату",
    "как же я устал сегодня", "как хорошо на море", "какая красота за окном", "какой кошмар, опять пробки",
    "когда болит голова, пью цитрамон", "когда-то я играл на гитаре", "кто-то поцарапал мою машину", "где то потерял перчатки",
    "какой-то мужик приходил про счётчики", "кто бы мог подумать, что он женится", "куда ни глянь, везде снег",
    "сколько ни говорю ему, всё без толку", "чем больше сплю, тем хуже себя чувствую", "напомни завтра позвонить маме",
    "скажи спасибо, что не уволили", "не знаю, куда деть старый диван", "забыл, как зовут соседа",
    "сказал жене, где лежат ключи", "до чего же вкусный пирог", "кому как, а мне нравится", "устал как собака"])
def test_a_story_may_begin_like_a_question(text):
    assert not is_question(text)


@needs_words
@pytest.mark.parametrize("text", [
    "когда был маленьким жил в деревне у бабушки", "когда приду домой полью цветы", "когда дождь у меня ноет колено",
    "когда вернулся домой кот спал на столе", "кто рано встаёт тому бог подаёт", "где родился там и пригодился",
    "что посеешь то и пожнёшь", "напомни когда буду в магазине купить хлеб", "магазин где я работаю закрывают",
    "какой же сегодня длинный день", "мего брата зовут костя", "когда температура ниже пяти включить обогрев"])
def test_two_halves_of_one_story_are_not_a_question(text):
    assert not is_question(text)


def test_rules_are_still_rules():
    assert is_rule_statement("когда температура ниже 5, включить обогрев")
    assert not is_rule_statement("что будет, если температура ниже 5?")


@needs_words
def test_whole_lives_without_a_single_question_mark():
    """Те же люди, что в других симуляциях, но «?» нигде нет."""
    asks, says = set(), set()
    for planner, days in ((life.plan, 60), (talk.plan, 60), (human.plan, 60), (habits.plan, 60), (shelves.plan, 90)):
        for event in planner(days, 1):
            if isinstance(event, Ask):
                asks.add(event.question.replace("?", "").strip().lower())
            elif isinstance(event, Say):
                says.add(event.text)
    missed = [text for text in asks if not is_question(text)]
    assert len(missed) <= len(asks) * 0.03, missed
    assert [text for text in says if is_question(text)] == []
