"""Терминальный интерфейс Сима: четыре вкладки поверх того же Shell.

    python symbiont_core.py --tui

* Чат — разговор и любые команды Сима (те же, что в обычном режиме).
* Заказы и доход — работы, путь к цели, подсказка следующего шага.
* Здоровье — Закон, журнал, иммунитет, учения, лечение, PGI.
* Память и профиль — что Сим знает о тебе, поиск по памяти.

Интерфейс ничего не решает сам: каждая команда идёт через Shell, со всеми его
проверками (главное устройство, перенос, «да» владельца). Вопросы Сима
появляются окном, пароли вводятся скрыто.

Нужна библиотека Textual:  pip install textual
"""
from __future__ import annotations

import contextlib
import io
import json
import threading
from pathlib import Path

from rich.markup import escape
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (Button, DataTable, Footer, Header, Input, Label, ProgressBar,
                             RichLog, Static, TabbedContent, TabPane)

NEXT_STEP = {
    "created": "работа начать {id}",
    "in_progress": "работа черновик {id} ka pl",
    "rejected": "работа начать {id}",
    "result_ready": "работа проверить {id}",
    "verified": "работа сдать {id}",
    "delivered": "работа оплачено {id} <номер_платежа>",
}
YES_WORDS = ("да / нет", "да / позже", "да / доработать", "(да)", "«да»")


# ------------------------------------------------------------------ helpers

class LogWriter(io.TextIOBase):
    """stdout Shell'а → строки в окне чата (из любого потока)."""

    def __init__(self, app: "SimApp"):
        self.app = app
        self._buf = ""

    def writable(self):
        return True

    def write(self, s):
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self.app.post_line(line)
        return len(s)

    def flush(self):
        if self._buf:
            self.app.post_line(self._buf)
            self._buf = ""


class QuestionScreen(ModalScreen[str]):
    """Вопрос Сима владельцу. secret=True — ввод скрыт (пароль)."""

    DEFAULT_CSS = """
    QuestionScreen { align: center middle; }
    #box { width: 90%; max-width: 80; height: auto; border: thick $accent; padding: 1 2;
           background: $surface; }
    #q { margin-bottom: 1; }
    #buttons { height: auto; margin-top: 1; }
    #buttons Button { margin-right: 2; }
    """

    def __init__(self, question: str, secret: bool = False):
        super().__init__()
        self.question = question
        self.secret = secret

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Label(Text(self.question), id="q")
            yield Input(password=self.secret, placeholder="ответ и Enter", id="answer")
            if any(w in self.question for w in YES_WORDS) and not self.secret:
                with Horizontal(id="buttons"):
                    yield Button("Да", variant="success", id="yes")
                    yield Button("Нет", variant="error", id="no")

    def on_mount(self):
        self.query_one("#answer", Input).focus()

    @on(Input.Submitted, "#answer")
    def _submitted(self, event: Input.Submitted):
        self.dismiss(event.value)

    @on(Button.Pressed, "#yes")
    def _yes(self):
        self.dismiss("да")

    @on(Button.Pressed, "#no")
    def _no(self):
        self.dismiss("нет")

    def key_escape(self):
        self.dismiss("стоп")


class ChatInput(Input):
    """Поле ввода с историей (стрелки вверх/вниз)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.history: list[str] = []
        self._pos = 0

    def remember(self, text):
        if text and (not self.history or self.history[-1] != text):
            self.history.append(text)
        self._pos = len(self.history)

    def key_up(self):
        if self.history and self._pos > 0:
            self._pos -= 1
            self.value = self.history[self._pos]
            self.cursor_position = len(self.value)

    def key_down(self):
        if self._pos < len(self.history) - 1:
            self._pos += 1
            self.value = self.history[self._pos]
        else:
            self._pos = len(self.history)
            self.value = ""
        self.cursor_position = len(self.value)


# ------------------------------------------------------------------ app

class SimApp(App):
    TITLE = "Сим"
    CSS = """
    #chatlog { height: 1fr; border: round $primary; }
    #chatbar { height: auto; }
    #chatinput { width: 1fr; }
    .panel { border: round $secondary; padding: 0 1; height: auto; margin-bottom: 1; }
    #goal { width: 100%; }
    #works { height: auto; max-height: 14; }
    #quests { height: auto; max-height: 10; margin-top: 1; }
    #workcard { height: auto; }
    #memresults { height: auto; max-height: 20; }
    Button.small { min-width: 10; margin-right: 1; }
    """
    BINDINGS = [
        Binding("ctrl+q", "quit_sim", "Выход"),
        Binding("f1", "tab('chat')", "Чат"),
        Binding("f2", "tab('orders')", "Заказы"),
        Binding("f3", "tab('health')", "Здоровье"),
        Binding("f4", "tab('memory')", "Память"),
        Binding("f5", "refresh_tab", "Обновить"),
    ]

    def __init__(self, sym, shell):
        super().__init__()
        self.sym = sym
        self.shell = shell
        self._run_lock = threading.Lock()
        self._main_thread = threading.get_ident()
        self._closed = False
        shell._ask_owner = self.ask
        shell._read_secret = lambda prompt: self.ask(prompt, secret=True)

    # ---------------------------------------------------------- layout

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with TabbedContent(initial="chat", id="tabs"):
            with TabPane("Чат", id="chat"):
                yield RichLog(id="chatlog", wrap=True, markup=False, highlight=False, min_width=20)
                with Horizontal(id="chatbar"):
                    yield ChatInput(placeholder="Напиши Симу или команду (help — список)", id="chatinput")
            with TabPane("Заказы и доход", id="orders"):
                with VerticalScroll():
                    yield Static(id="income", classes="panel")
                    yield ProgressBar(total=100, show_eta=False, id="goal")
                    yield DataTable(id="works", cursor_type="row", zebra_stripes=True)
                    yield DataTable(id="quests", cursor_type="row", zebra_stripes=True)
                    yield Static("Выбери заказ — покажу следующий шаг.", id="workcard", classes="panel")
                    with Horizontal():
                        yield Button("Шаг в чат", id="step_to_chat", classes="small")
                        yield Button("Новый заказ", id="new_order", classes="small")
                        yield Button("Записать доход", id="add_income", classes="small")
            with TabPane("Здоровье", id="health"):
                with VerticalScroll():
                    yield Static(id="healthinfo", classes="panel")
                    with Horizontal():
                        yield Button("Учения", id="run_mutate", classes="small")
                        yield Button("Повтор", id="run_rerun", classes="small")
                        yield Button("Лечение", id="run_heal", classes="small")
                        yield Button("Закон", id="run_law", classes="small")
                        yield Button("Стоп-кран", id="service_stop", variant="error", classes="small")
            with TabPane("Память и профиль", id="memory"):
                with VerticalScroll():
                    yield Static(id="profile", classes="panel")
                    yield Input(placeholder="Поиск по памяти и Enter", id="memsearch")
                    yield DataTable(id="memresults", zebra_stripes=True)
        yield Footer()

    def on_mount(self):
        name = self._safe(lambda: self.sym.profile.name(), "Сим")
        owner = self._safe(lambda: self.sym.owner.name(), None)
        primary = self._safe(lambda: self.sym.devices.is_primary(), True)
        self.title = name
        self.sub_title = (f"владелец: {owner} · " if owner else "") + ("главное устройство" if primary
                                                                         else "ВТОРОСТЕПЕННОЕ устройство")
        works = self.query_one("#works", DataTable)
        works.add_columns("№", "вид", "цена", "статус", "создана")
        self.query_one("#quests", DataTable).add_columns("квест", "название", "SYM", "статус")
        mem = self.query_one("#memresults", DataTable)
        mem.add_columns("вид", "важн.", "текст")
        self.query_one("#chatinput", ChatInput).focus()
        self._start()

    @work(thread=True, exclusive=True, group="shell")
    def _start(self):
        with self._run_lock, contextlib.redirect_stdout(LogWriter(self)):
            self.shell.banner()
            for fault in self._safe(lambda: self.sym.startup_faults(), []):
                print(f"[сбой] {fault}")
            if getattr(self.sym, "transferred_out", None):
                print("[перенос] Сим передан — сеть и фоновые проверки здесь не запускаются.")
            else:
                self.shell._start_services()
            print("Пиши Симу внизу. Вкладки: F1–F4 или касанием. Выход: Ctrl+Q или exit.")

    # ---------------------------------------------------------- bridge for Shell

    def post_line(self, line: str):
        if threading.get_ident() == self._main_thread:
            self._write_line(line)
        else:
            try:
                self.call_from_thread(self._write_line, line)
            except RuntimeError:
                pass

    def _write_line(self, line: str):
        if len(line) > 30 and set(line.strip()) == {"="}:
            line = "─" * 30          # рамка баннера не должна переноситься на узком экране
        self.query_one("#chatlog", RichLog).write(Text(line))

    def ask(self, question, secret=False):
        """Вопрос Сима (из рабочего потока): окно, ждём ответа."""
        if threading.get_ident() == self._main_thread:
            return "стоп"  # никогда не блокировать сам интерфейс
        done = threading.Event()
        box = {"v": "стоп"}

        def show():
            def got(value):
                box["v"] = value if value is not None else "стоп"
                done.set()
            self.push_screen(QuestionScreen(str(question), secret), callback=got)

        self.call_from_thread(show)
        done.wait()
        return box["v"]

    # ---------------------------------------------------------- chat

    @on(Input.Submitted, "#chatinput")
    def _chat_submit(self, event: Input.Submitted):
        text = event.value.strip()
        field = self.query_one("#chatinput", ChatInput)
        field.value = ""
        if not text:
            return
        field.remember(text)
        log = self.query_one("#chatlog", RichLog)
        log.write(Text.from_markup(f"[b cyan]Ты:[/] {escape(text)}"))
        self.run_command(text)

    @work(thread=True, group="shell")
    def run_command(self, text: str):
        with self._run_lock:
            self.call_from_thread(self._busy, True)
            keep = True
            try:
                with contextlib.redirect_stdout(LogWriter(self)):
                    keep = self.shell.execute(text)
            except Exception as exc:
                self.post_line(f"[error] {type(exc).__name__}: {exc}")
            finally:
                self.call_from_thread(self._busy, False)
        if keep is not False:
            self.call_from_thread(self.action_refresh_tab)
        return keep

    def on_worker_state_changed(self, event):
        # «exit» в чате: поток закончил работу и вернул False — закрываемся из главного потока.
        from textual.worker import WorkerState
        if event.worker.name == "run_command" and event.state == WorkerState.SUCCESS \
                and event.worker.result is False:
            self.action_quit_sim()

    def _busy(self, busy: bool):
        field = self.query_one("#chatinput", ChatInput)
        field.placeholder = "Сим думает…" if busy else "Напиши Симу или команду (help — список)"

    def put_in_chat(self, command: str):
        self.action_tab("chat")
        field = self.query_one("#chatinput", ChatInput)
        field.value = command
        field.cursor_position = len(command)
        field.focus()

    # ---------------------------------------------------------- tabs

    def action_tab(self, tab: str):
        self.query_one("#tabs", TabbedContent).active = tab
        self.action_refresh_tab()
        if tab == "chat":
            self.query_one("#chatinput", ChatInput).focus()

    @on(TabbedContent.TabActivated)
    def _tab_changed(self, event):
        self.action_refresh_tab()
        if self.query_one("#tabs", TabbedContent).active == "chat":
            self.query_one("#chatinput", ChatInput).focus()

    def action_refresh_tab(self):
        active = self.query_one("#tabs", TabbedContent).active
        if active == "orders":
            self.refresh_orders()
        elif active == "health":
            self.refresh_health()
        elif active == "memory":
            self.refresh_memory()

    @staticmethod
    def _safe(fn, default=None):
        try:
            return fn()
        except Exception:
            return default

    # ---------------------------------------------------------- orders

    def refresh_orders(self):
        lines = self._safe(lambda: self.shell._income_summary_lines(), ["Журнал дохода недоступен"])
        self.query_one("#income", Static).update(Text("\n".join(lines)))
        st = self._safe(lambda: self.sym.income.threshold_status(), None)
        bar = self.query_one("#goal", ProgressBar)
        if st and st["threshold_cents"]:
            bar.update(progress=min(100, round(100 * st["average_cents"] / st["threshold_cents"])))
        table = self.query_one("#works", DataTable)
        table.clear()
        from core.income_ledger import format_amount
        from core.work import STATUS_RU
        for w in self._safe(lambda: self.sym.work_board.list(include_finished=True), []):
            price = format_amount(w["price"]["cents"], w["price"]["currency"]) if w["price"] else "—"
            table.add_row(w["work_id"], w["kind"], price, STATUS_RU.get(w["status"], w["status"]),
                          w["created_at"][:10], key=w["work_id"])
        self._refresh_quests()

    def _refresh_quests(self):
        table = self.query_one("#quests", DataTable)
        table.clear()
        board = getattr(self.sym, "quests", None)
        if board is None or not hasattr(board, "list"):
            return
        from core.quest_board import QUEST_STATUS_RU
        for q in self._safe(board.list, []) or []:
            table.add_row(q.quest_id, q.title[:28], f"{q.reward:g}",
                          QUEST_STATUS_RU.get(q.status, q.status), key=q.quest_id)

    @on(DataTable.RowSelected, "#quests")
    def _quest_selected(self, event: DataTable.RowSelected):
        qid = str(event.row_key.value)
        q = self._safe(lambda: self.sym.quests.get(qid))
        if not q:
            return
        from core.quest_board import QUEST_STATUS_RU
        step = {"result_ready": f"квест проверить {qid}", "verified": f"квест оплатить {qid}",
                "open": f"квест показать {qid}"}.get(q.status, "")
        self._next_command = step
        self.query_one("#workcard", Static).update(Text(
            f"{qid} · «{q.title}» · {QUEST_STATUS_RU.get(q.status, q.status)}\n"
            + (f"Следующий шаг: {step}" if step else "Квест закрыт.")))

    @on(DataTable.RowSelected, "#works")
    def _work_selected(self, event: DataTable.RowSelected):
        wid = str(event.row_key.value)
        w = self._safe(lambda: self.sym.work_board.get(wid))
        card = self.query_one("#workcard", Static)
        if not w:
            card.update("Нет такой работы")
            return
        step = NEXT_STEP.get(w["status"], "").format(id=wid)
        self._next_command = step
        from core.work import STATUS_RU
        text = (f"{wid} · {w['kind']} · {STATUS_RU.get(w['status'], w['status'])}\n"
                + (f"Следующий шаг: {step}" if step else "Работа закрыта."))
        card.update(Text(text))

    @on(Button.Pressed, "#step_to_chat")
    def _step_to_chat(self):
        cmd = getattr(self, "_next_command", "")
        if cmd:
            self.put_in_chat(cmd)

    @on(Button.Pressed, "#new_order")
    def _new_order(self):
        self.put_in_chat("работа новая translation 20 PLN | ")

    @on(Button.Pressed, "#add_income")
    def _add_income(self):
        self.put_in_chat("доход 4,50 USD <номер_платежа> ")

    # ---------------------------------------------------------- health

    def refresh_health(self):
        s, rows = self.sym, []
        law = self._safe(lambda: s.law.state()[0], "?")
        law_ru = {"MATCH": "утверждён ✓", "NOT_APPROVED": "не утверждён (закон утвердить)",
                  "CHANGED": "ИЗМЕНЁН без утверждения!", "BROKEN": "файлы повреждены!"}
        rows.append(f"Закон: {law_ru.get(law, law)}")
        valid = self._safe(lambda: s.journal.verify(), (None, 0))
        rows.append(f"Журнал событий: {'цел ✓' if valid[0] else 'ПРОБЛЕМА'} ({valid[1]} событий)")
        primary = self._safe(lambda: s.devices.is_primary(), None)
        moved = getattr(s, "transferred_out", None)
        rows.append("Устройство: " + ("ПЕРЕДАН — только чтение" if moved else
                                      "главное" if primary else "второстепенное"))
        iw = self._safe(lambda: s.immunity_worker.status(), {}) or {}
        rows.append(f"Иммунитет авто: {'работает' if iw.get('running') else 'выключен'}, "
                    f"проверок: {iw.get('runs', 0)}, непрочитанных тревог: {iw.get('unread_alerts', 0)}")
        reports = Path(getattr(s, "root", ".")) / "immune_reports"
        drills = sorted(reports.glob("mutation-drill-*.json")) if reports.is_dir() else []
        scored = []
        for p in drills:
            d = self._safe(lambda p=p: json.loads(p.read_text(encoding="utf-8")), {}) or {}
            if d.get("score") is not None and not d.get("rerun"):
                scored.append(d)
        if scored:
            last = scored[-1]
            trend = f", было {scored[-2]['score']}%" if len(scored) > 1 else ""
            rows.append(f"Учения: тесты ловят {last['score']}% поломок{trend} "
                        f"({str(last.get('started_at', ''))[:10]})")
        else:
            rows.append("Учения: ещё не было — кнопка «Учения»")
        cands = self._safe(lambda: s._heal_lab().candidates(), []) or []
        if cands:
            by = {}
            for c in cands:
                by[c["status"]] = by.get(c["status"], 0) + 1
            ru = {"ready": "ждут тебя", "applied": "применены", "failed": "не вышли",
                  "rejected": "отклонены", "rolled_back": "откатаны"}
            rows.append("Лечение: " + ", ".join(f"{ru.get(k, k)} {v}" for k, v in sorted(by.items())))
        else:
            rows.append("Лечение: кандидатов нет")
        rules = getattr(s, "service_rules", None)
        if rules is not None:
            state = self._safe(lambda: ("принимает заказы" if rules.accepting() else
                                        "остановлен стоп-краном" if rules.get()["stopped"] else
                                        "правила не утверждены"), "?")
            desk = getattr(s, "service_desk", None)
            orders = self._safe(lambda: desk.orders(), []) or []
            claims = sum(1 for _, c in orders if c)
            rows.append(f"Сервис: {state}; заказов: {len(orders)}, сообщили об оплате: {claims}")
        llm = getattr(s, "llm_provider", None)
        rows.append(f"LLM: {getattr(llm, 'model', '?')} ({getattr(llm, 'url', '')})" if llm else
                    "LLM: не подключён (llm on <url> <model>)")
        try:
            import symbiont_core
            pgi_ok = symbiont_core.SymbiontPGIAdapter is not None
        except Exception:
            pgi_ok = False
        rows.append(f"PGI: {'подключён' if pgi_ok else 'недоступен'}")
        faults = self._safe(lambda: s.startup_faults(), []) or []
        rows.append("Сбои при запуске: " + ("; ".join(faults) if faults else "нет"))
        self.query_one("#healthinfo", Static).update(Text("\n".join(rows)))

    @on(Button.Pressed, "#run_mutate")
    def _run_mutate(self):
        self.put_in_chat("immunity mutate 20")

    @on(Button.Pressed, "#run_rerun")
    def _run_rerun(self):
        self.put_in_chat("immunity mutate повтор")

    @on(Button.Pressed, "#run_heal")
    def _run_heal(self):
        self.put_in_chat("immunity heal 3")

    @on(Button.Pressed, "#service_stop")
    def _service_stop(self):
        self.put_in_chat("сервис стоп")

    @on(Button.Pressed, "#run_law")
    def _run_law(self):
        self.put_in_chat("закон")

    # ---------------------------------------------------------- memory

    def refresh_memory(self):
        s = self.sym
        lines = []
        for number, _, label, value in self._safe(lambda: s.owner.summary_lines(), []) or []:
            lines.append(f"{number}. {label}: {value}")
        count = self._safe(lambda: s.memory.count(), "?")
        head = f"Воспоминаний: {count}"
        self.query_one("#profile", Static).update(
            Text(head + ("\n" + "\n".join(lines) if lines else "\nПрофиль пуст — напиши «знакомство» в чате")))
        if not self.query_one("#memsearch", Input).value.strip():
            self._show_memories(self._safe(lambda: s.memory.important(limit=15), []) or [])

    @on(Input.Submitted, "#memsearch")
    def _mem_search(self, event: Input.Submitted):
        q = event.value.strip()
        if not q:
            self.refresh_memory()
            return
        self._show_memories(self._safe(lambda: self.sym.memory.search(q, limit=20), []) or [])

    def _show_memories(self, records):
        table = self.query_one("#memresults", DataTable)
        table.clear()
        for r in records:
            rec = r[0] if isinstance(r, tuple) else r
            text = str(getattr(rec, "text", rec))
            table.add_row(str(getattr(rec, "kind", "")), str(getattr(rec, "importance", "")),
                          text if len(text) <= 90 else text[:89] + "…")

    # ---------------------------------------------------------- exit

    def _close_sym(self):
        if not self._closed:
            self._closed = True
            self._safe(self.sym.close)

    def action_quit_sim(self):
        self._close_sym()
        self.exit()


def run(sym, shell=None):
    if shell is None:
        from symbiont_core import Shell
        shell = Shell(sym)
    app = SimApp(sym, shell)
    try:
        app.run()
    finally:
        if not app._closed:
            app._safe(sym.close)
