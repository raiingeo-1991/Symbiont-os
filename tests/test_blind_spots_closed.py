"""Три слепые зоны из «Symbiont Immunity Sandbox v0.1» (IS-002, IS-003, IS-004).

Каждый сценарий воспроизводит сбой и проверяет две вещи по отдельности:
1) предотвращение — потери или повтора больше нет;
2) обнаружение — иммунитет (проверка стыков) видит, что что-то случилось.
Истина берётся из FakeTelegram (что клиент реально получил) и из файлов,
а не из журнала испытуемой системы.
"""
import json

import pytest

from gateway.telegram_bot import Gateway, GatewayStateError
from pgi.contracts import IntegrationChainProbe
from pgi.contracts.integration_chain import finding_keys

from test_gateway import cycle, world


def probe_findings(w):
    from types import SimpleNamespace
    sym = SimpleNamespace(root=w.root, service_rules=w.desk.rules, service_desk=w.desk,
                          income=None, permissions=None, p2p=None, llm_provider=object(),
                          mandates=None, night_review=None, economy=None, translation_memory=None)
    return finding_keys(IntegrationChainProbe.from_symbiont(sym).check())


# ------------------------------------------------------------ IS-002 lost inbox message

def test_is002_transient_error_does_not_lose_the_order(tmp_path, monkeypatch):
    w = world(tmp_path)
    w.tg.message(1, "ka pl\nGamarjoba")
    w.bot.poll_once(timeout=0)                       # сообщение легло во входящие

    real_handle = w.desk.handle
    monkeypatch.setattr(w.desk, "handle", lambda msg: (_ for _ in ()).throw(OSError("диск занят")))
    w.desk.process_inbox()
    assert w.desk.orders() == []                     # заказ не создан...
    assert len(w.desk.failed_messages()) == 1        # ...но и не потерян
    assert "service->gateway|inbox_failed|INBOX_MESSAGES_FAILED" in probe_findings(w)

    monkeypatch.setattr(w.desk, "handle", real_handle)
    assert w.desk.retry_failed() == 1                # владелец: «сервис сбои повторить»
    w.desk.process_inbox()
    assert len(w.desk.orders()) == 1 and w.desk.failed_messages() == []
    assert "service->gateway|inbox_failed|INBOX_MESSAGES_FAILED" not in probe_findings(w)


# ------------------------------------------------------------ IS-003 duplicate delivery

def paid_order(w, monkeypatch, fail_on_deliver):
    w.tg.message(1, "ka pl\nGamarjoba")
    cycle(w)
    (work, _claim), = w.desk.orders()
    wid = work["work_id"]
    if work["status"] != "verified":
        w.board.start(wid) if work["status"] == "created" else None
        w.board.submit_result(wid, b"Dzien dobry")
        w.board.verify(wid, confirmed_by_owner=True, seen_sha256=w.board.get(wid)["proof"]["result_sha256"])
    if fail_on_deliver:
        real = w.board.deliver
        monkeypatch.setattr(w.board, "deliver", lambda work_id: (_ for _ in ()).throw(OSError("сбой")))
        with pytest.raises(OSError):
            w.desk.confirm_payment(wid, "BLIK-1", confirmed_by_owner=True)
        monkeypatch.setattr(w.board, "deliver", real)
    return wid


def translations_sent(w):
    w.bot.flush_outbox()
    return [t for _c, t in w.tg.sent if t.startswith("Перевод по заказу")]


def test_is003_repeated_confirmation_does_not_send_twice(tmp_path, monkeypatch):
    w = world(tmp_path)
    wid = paid_order(w, monkeypatch, fail_on_deliver=True)
    assert len(translations_sent(w)) == 1            # перевод ушёл до сбоя
    assert "service->gateway|delivery|DELIVERY_SENT_NOT_CLOSED" in probe_findings(w)

    w.desk.confirm_payment(wid, "BLIK-1", confirmed_by_owner=True)   # владелец повторяет
    assert len(translations_sent(w)) == 1            # второй раз НЕ отправлен
    assert w.board.get(wid)["status"] == "paid"
    assert "service->gateway|delivery|DELIVERY_SENT_NOT_CLOSED" not in probe_findings(w)


def test_is003_normal_payment_sends_exactly_once(tmp_path, monkeypatch):
    w = world(tmp_path)
    wid = paid_order(w, monkeypatch, fail_on_deliver=False)
    w.desk.confirm_payment(wid, "BLIK-1", confirmed_by_owner=True)
    assert len(translations_sent(w)) == 1


# ------------------------------------------------------------ IS-004 corrupted gateway state

def filled_gateway(tmp_path):
    w = world(tmp_path)
    w.tg.message(1, "ka pl\nGamarjoba")
    cycle(w)
    w.tg.message(2, "/help")
    cycle(w)                                         # второе сохранение — появляется резервная копия
    return w


def test_is004_corrupt_state_is_restored_from_backup(tmp_path):
    w = filled_gateway(tmp_path)
    before = json.loads(w.bot.state_path.read_text(encoding="utf-8"))
    w.bot.state_path.write_text("{испорчено", encoding="utf-8")

    again = Gateway(w.root, "123:" + "x" * 35, http=w.tg)
    assert again.state["salt"] == before["salt"]     # коды клиентов не сменились
    assert again.state["offset"] > 0                 # старые сообщения не придут повторно
    assert again.client_code(1) in before["clients"]
    assert list(again.dir.glob("bot_state.json.corrupt-*"))     # испорченные байты сохранены
    assert "service->gateway|gateway_state|GATEWAY_STATE_WAS_CORRUPT" in probe_findings(w)


def test_is004_no_backup_means_the_gateway_refuses_to_start(tmp_path):
    w = filled_gateway(tmp_path)
    w.bot.state_path.write_text("{испорчено", encoding="utf-8")
    w.bot.state_path.with_name("bot_state.json.bak").write_text("тоже испорчено", encoding="utf-8")
    with pytest.raises(GatewayStateError):
        Gateway(w.root, "123:" + "x" * 35, http=w.tg)


def test_first_start_still_creates_fresh_state(tmp_path):
    gw = Gateway(tmp_path / "fresh", "123:" + "x" * 35, http=lambda *a: {"ok": True, "result": []})
    assert gw.state["salt"] and gw.state["offset"] == 0


# ------------------------------------------------------------ claims file

def test_corrupt_payment_claims_are_not_silently_emptied(tmp_path):
    w = world(tmp_path)
    w.desk.ensure_dirs()
    w.desk.claims_path.write_text("{испорчено", encoding="utf-8")
    assert w.desk._claims() == {}
    assert list(w.desk.dir.glob("claims.json.corrupt-*"))
    assert "state_file->quarantine|service_desk|STATE_FILE_QUARANTINED" in probe_findings(w)
