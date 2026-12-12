from types import SimpleNamespace

from core.income_ledger import IncomeLedger
from core.work import WorkBoard
from symbiont_core import Shell


def make_shell(tmp_path, answers=()):
    sym = SimpleNamespace(
        income=IncomeLedger(tmp_path / "income.json"),
        work_board=WorkBoard(tmp_path / "work.json", None, tmp_path / "work_private"),
        profile=SimpleNamespace(name=lambda: "Sym"),
    )
    shell = Shell(sym)
    queue = list(answers)
    asked = []

    def ask(question):
        asked.append(question)
        return queue.pop(0) if queue else "нет"

    shell._ask_owner = ask
    return shell, sym, queue, asked


def only_work(sym):
    [w] = sym.work_board.list(include_finished=True)
    return w


def test_full_order_through_commands(tmp_path, capsys):
    order = tmp_path / "cv.txt"
    order.write_text("CV на грузинском", encoding="utf-8")
    result = tmp_path / "cv_pl.txt"
    result.write_text("CV po polsku", encoding="utf-8")

    shell, sym, queue, asked = make_shell(tmp_path)
    shell.execute(f"работа новая translation 20 pln {order}")
    w = only_work(sym)
    assert w["price"] == {"cents": 2000, "currency": "PLN"}
    wid = w["work_id"]

    shell.execute(f"работа начать {wid}")
    shell.execute(f"работа результат {wid} {result}")
    queue.append("да")
    shell.execute(f"работа проверить {wid}")
    assert "CV po polsku" in capsys.readouterr().out
    shell.execute(f"работа сдать {wid}")
    queue.append("да")
    shell.execute(f"работа оплачено {wid} blik-1")

    assert only_work(sym)["status"] == "paid"
    [entry] = sym.income.list_entries()
    assert (entry["amount_cents"], entry["currency"], entry["work_id"]) == (2000, "PLN", wid)
    out = capsys.readouterr().out
    assert "оплачена" in out and "20.00 PLN" in out


def test_new_from_short_text_without_price(tmp_path):
    shell, sym, _, _ = make_shell(tmp_path)
    shell.execute("работа новая translation | Merhaba, nasılsın?")
    w = only_work(sym)
    assert w["price"] is None
    assert sym.work_board.read_input(w["work_id"]).decode() == "Merhaba, nasılsın?"


def test_missing_file_is_reported(tmp_path, capsys):
    shell, sym, _, _ = make_shell(tmp_path)
    shell.execute(f"работа новая translation {tmp_path / 'nope.txt'}")
    assert sym.work_board.list() == []
    assert "[работа] Файл не найден" in capsys.readouterr().out


def test_verify_rework_path(tmp_path):
    shell, sym, queue, _ = make_shell(tmp_path)
    shell.execute("работа новая translation | текст")
    wid = only_work(sym)["work_id"]
    shell.execute(f"работа начать {wid}")
    res = tmp_path / "r.txt"; res.write_text("плохой перевод", encoding="utf-8")
    shell.execute(f"работа результат {wid} {res}")
    queue.extend(["доработать", "неверные падежи"])
    shell.execute(f"работа проверить {wid}")
    w = only_work(sym)
    assert w["status"] == "rejected"
    assert w["reject_reasons"][0]["reason"] == "неверные падежи"


def test_verify_later_changes_nothing(tmp_path):
    shell, sym, queue, _ = make_shell(tmp_path)
    shell.execute("работа новая translation | текст")
    wid = only_work(sym)["work_id"]
    shell.execute(f"работа начать {wid}")
    res = tmp_path / "r.txt"; res.write_text("перевод", encoding="utf-8")
    shell.execute(f"работа результат {wid} {res}")
    queue.append("позже")
    shell.execute(f"работа проверить {wid}")
    assert only_work(sym)["status"] == "result_ready"


def test_cannot_deliver_without_verification(tmp_path, capsys):
    shell, sym, _, _ = make_shell(tmp_path)
    shell.execute("работа новая translation | текст")
    wid = only_work(sym)["work_id"]
    shell.execute(f"работа начать {wid}")
    res = tmp_path / "r.txt"; res.write_text("перевод", encoding="utf-8")
    shell.execute(f"работа результат {wid} {res}")
    shell.execute(f"работа сдать {wid}")
    assert only_work(sym)["status"] == "result_ready"
    assert "Нельзя" in capsys.readouterr().out


def test_paid_requires_owner_yes_and_delivery(tmp_path, capsys):
    shell, sym, queue, _ = make_shell(tmp_path)
    shell.execute("работа новая translation 10 PLN | текст")
    wid = only_work(sym)["work_id"]
    shell.execute(f"работа оплачено {wid} p-1")
    assert "после сдачи" in capsys.readouterr().out
    assert sym.income.list_entries() == []


def test_paid_without_price_needs_amount(tmp_path, capsys):
    shell, sym, queue, _ = make_shell(tmp_path)
    shell.execute("работа новая translation | текст")
    wid = only_work(sym)["work_id"]
    w = sym.work_board
    w.start(wid)
    seen = w.submit_result(wid, "перевод")["proof"]["result_sha256"]
    w.verify(wid, confirmed_by_owner=True, seen_sha256=seen)
    w.deliver(wid)
    shell.execute(f"работа оплачено {wid} p-1")
    assert "нет цены" in capsys.readouterr().out
    queue.append("нет")
    shell.execute(f"работа оплачено {wid} p-1 15 PLN")
    assert sym.income.list_entries() == []
    queue.append("да")
    shell.execute(f"работа оплачено {wid} p-1 15 PLN")
    assert sym.income.total("PLN") == 1500
    assert only_work(sym)["status"] == "paid"


def test_kinds_need_owner_yes(tmp_path):
    shell, sym, queue, _ = make_shell(tmp_path)
    shell.execute("работа виды добавить table_analysis")
    assert "table_analysis" not in sym.work_board.kinds
    queue.append("да")
    shell.execute("работа виды добавить table_analysis")
    assert "table_analysis" in sym.work_board.kinds


def test_cancel_and_purge(tmp_path):
    shell, sym, queue, _ = make_shell(tmp_path)
    shell.execute("работа новая translation | секрет")
    wid = only_work(sym)["work_id"]
    queue.append("да")
    shell.execute(f"работа отменить {wid} клиент пропал")
    assert only_work(sym)["status"] == "cancelled"
    queue.append("да")
    shell.execute(f"работа удалить-данные {wid}")
    assert not (tmp_path / "work_private" / wid).exists()


def test_list_and_help(tmp_path, capsys):
    shell, _, _, _ = make_shell(tmp_path)
    shell.execute("работа")
    shell.execute("работа помощь")
    shell.execute("work")
    out = capsys.readouterr().out
    assert "Заказов нет" in out and "with_owner" in out
