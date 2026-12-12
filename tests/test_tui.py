"""Терминальный интерфейс: управляем им как человек, без экрана."""

import asyncio

import pytest

pytest.importorskip("textual")

from textual.widgets import DataTable, Input, RichLog, Static  # noqa: E402

from symbiont_core import Shell, Symbiont  # noqa: E402
from ui.tui import QuestionScreen, SimApp  # noqa: E402


def log_text(app):
    log = app.query_one("#chatlog", RichLog)
    return "\n".join(str(line.text) for line in log.lines)


async def wait_for(pilot, predicate, tries=200):
    for _ in range(tries):
        await pilot.pause(0.05)
        if predicate():
            return True
    return False


async def say(app, pilot, text):
    field = app.query_one("#chatinput", Input)
    field.value = text
    await pilot.press("enter")


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_IMMUNITY_AUTONOMOUS", "0")
    s = Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    yield s
    try:
        s.close()
    except Exception:
        pass


def run(coro):
    asyncio.run(coro)


def test_starts_with_banner_and_answers_commands(sym):
    async def go():
        app = SimApp(sym, Shell(sym))
        async with app.run_test(size=(100, 40)) as pilot:
            assert await wait_for(pilot, lambda: "Symbiont Core" in log_text(app))
            await say(app, pilot, "доход")
            assert await wait_for(pilot, lambda: "Сегодня: 0.00 USD" in log_text(app))
    run(go())


def test_question_window_and_yes_button_record_income(sym):
    async def go():
        app = SimApp(sym, Shell(sym))
        async with app.run_test(size=(100, 40)) as pilot:
            await wait_for(pilot, lambda: "Symbiont Core" in log_text(app))
            await say(app, pilot, "доход 4,50 USD blik-1 перевод")
            assert await wait_for(pilot, lambda: isinstance(app.screen, QuestionScreen))
            await pilot.click("#yes")
            assert await wait_for(pilot, lambda: "Записано: 4.50 USD" in log_text(app))
        assert sym.income.total("USD") == 450
    run(go())


def test_no_in_window_records_nothing(sym):
    async def go():
        app = SimApp(sym, Shell(sym))
        async with app.run_test(size=(100, 40)) as pilot:
            await wait_for(pilot, lambda: "Symbiont Core" in log_text(app))
            await say(app, pilot, "доход 4 USD p-1")
            assert await wait_for(pilot, lambda: isinstance(app.screen, QuestionScreen))
            await pilot.click("#no")
            assert await wait_for(pilot, lambda: "Не записано" in log_text(app))
        assert sym.income.total("USD") == 0
    run(go())


def test_orders_tab_shows_work_and_next_step(sym):
    async def go():
        app = SimApp(sym, Shell(sym))
        async with app.run_test(size=(110, 45)) as pilot:
            await wait_for(pilot, lambda: "Symbiont Core" in log_text(app))
            await say(app, pilot, "работа новая translation 20 PLN | Gamarjoba")
            assert await wait_for(pilot, lambda: "Создана:" in log_text(app))
            await pilot.press("f2")
            table = app.query_one("#works", DataTable)
            assert await wait_for(pilot, lambda: table.row_count == 1)
            wid = sym.work_board.list()[0]["work_id"]
            table.focus()
            await pilot.press("enter")
            card = app.query_one("#workcard", Static)
            assert await wait_for(pilot, lambda: f"работа начать {wid}" in str(card.render()))
            await pilot.click("#step_to_chat")
            assert app.query_one("#chatinput", Input).value == f"работа начать {wid}"
    run(go())


def test_health_and_memory_tabs_render(sym):
    sym.remember("Мамед работает на птицеферме")

    async def go():
        app = SimApp(sym, Shell(sym))
        async with app.run_test(size=(110, 45)) as pilot:
            await wait_for(pilot, lambda: "Symbiont Core" in log_text(app))
            await pilot.press("f3")
            health = app.query_one("#healthinfo", Static)
            assert await wait_for(pilot, lambda: "Закон:" in str(health.render()))
            assert "Журнал событий: цел" in str(health.render())
            await pilot.press("f4")
            search = app.query_one("#memsearch", Input)
            search.value = "птицеферме"
            search.focus()
            await pilot.press("enter")
            table = app.query_one("#memresults", DataTable)
            assert await wait_for(pilot, lambda: table.row_count >= 1)
    run(go())


def test_password_question_is_hidden(sym):
    async def go():
        app = SimApp(sym, Shell(sym))
        async with app.run_test(size=(100, 40)) as pilot:
            await wait_for(pilot, lambda: "Symbiont Core" in log_text(app))
            answers = []
            app.run_worker(lambda: answers.append(app.shell._read_secret("Пароль:")), thread=True)
            assert await wait_for(pilot, lambda: isinstance(app.screen, QuestionScreen))
            field = app.screen.query_one("#answer", Input)
            assert field.password is True
            field.value = "секрет-123"
            await pilot.press("enter")
            assert await wait_for(pilot, lambda: answers == ["секрет-123"])
            assert "секрет-123" not in log_text(app)
    run(go())


def test_exit_command_closes_app(sym):
    async def go():
        app = SimApp(sym, Shell(sym))
        async with app.run_test(size=(100, 40)) as pilot:
            await wait_for(pilot, lambda: "Symbiont Core" in log_text(app))
            await say(app, pilot, "exit")
            for _ in range(200):          # the app is closing: wait without driving it
                if app._closed:
                    break
                await asyncio.sleep(0.05)
            assert app._closed
    run(go())


def test_orders_tab_lists_quests(sym):
    sym.quests.create("Экспедиция", "", 0, sym.identity.id())

    async def go():
        app = SimApp(sym, Shell(sym))
        async with app.run_test(size=(110, 45)) as pilot:
            await wait_for(pilot, lambda: "Symbiont Core" in log_text(app))
            await pilot.press("f2")
            table = app.query_one("#quests", DataTable)
            assert await wait_for(pilot, lambda: table.row_count == 1)
            table.focus()
            await pilot.press("enter")
            card = app.query_one("#workcard", Static)
            assert await wait_for(pilot, lambda: "квест показать" in str(card.render()))
    run(go())
