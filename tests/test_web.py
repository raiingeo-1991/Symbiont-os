"""Веб-интерфейс: ключ, Host, только чтение (кроме чата) и честные данные о здоровье."""

import http.client
import json
import threading

import pytest

import symbiont_core as core
from symbiont_core import Symbiont
from ui import web


@pytest.fixture
def server(tmp_path):
    sym = Symbiont(tmp_path / "data", show_recovery_phrase=False)
    sym.remember("проверка веб-интерфейса", importance=6)
    app = web.WebApp(sym, core, port=0, token="test-token")
    srv = app.make_server()
    app.port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield app, sym
    srv.shutdown()
    srv.server_close()
    sym.close()


def request(app, method, path, *, token="test-token", host=None, body=None, ctype="application/json"):
    conn = http.client.HTTPConnection(web.HOST, app.port, timeout=30)
    headers = {"Host": host or f"{web.HOST}:{app.port}"}
    if token is not None:
        headers["X-Symbiont-Token"] = token
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = ctype
    conn.request(method, path, body=data, headers=headers)
    resp = conn.getresponse()
    raw = resp.read()
    conn.close()
    return resp.status, raw


def test_listens_only_on_localhost(server):
    app, _ = server
    assert web.HOST == "127.0.0.1"


def test_api_needs_token(server):
    app, _ = server
    assert request(app, "GET", "/api/health", token=None)[0] == 401
    assert request(app, "GET", "/api/health", token="wrong")[0] == 401


def test_foreign_host_is_refused(server):
    app, _ = server
    assert request(app, "GET", "/api/health", host="evil.example:80")[0] == 403
    assert request(app, "GET", "/", host="evil.example:80")[0] == 403


def test_idle_browser_connection_does_not_block_requests(server):
    # Chrome на телефоне заранее открывает пустое соединение и держит его.
    # Однопоточный сервер на этом зависал, и экраны оставались пустыми.
    import socket
    app, _ = server
    idle = socket.create_connection((web.HOST, app.port))
    try:
        conn = http.client.HTTPConnection(web.HOST, app.port, timeout=5)
        conn.request("GET", "/api/health",
                     headers={"Host": f"{web.HOST}:{app.port}", "X-Symbiont-Token": "test-token"})
        assert conn.getresponse().status == 200
        conn.close()
    finally:
        idle.close()


def test_index_page_is_served(server):
    app, _ = server
    status, raw = request(app, "GET", "/", token=None)
    assert status == 200 and "Симбионт" in raw.decode("utf-8")


def test_health_reports_layers_and_modules(server):
    app, _ = server
    status, raw = request(app, "GET", "/api/health")
    data = json.loads(raw)
    assert status == 200
    assert data["modules"]["total"] >= 1
    assert data["modules"]["loaded"] + len(data["modules"]["missing"]) == data["modules"]["total"]
    names = {layer["name"] for layer in data["layers"]}
    assert {"PermissionGate", "SIS · якоря", "Журнал событий"} <= names
    assert data["permissions_allowed"] == []          # по умолчанию всё запрещено


def test_health_shows_sis_off_when_key_is_gone(tmp_path):
    root = tmp_path / "data"
    sym = Symbiont(root, show_recovery_phrase=False)
    sym.close()
    (root / "sis_integrity" / "anchor.key").unlink()
    sym = Symbiont(root, show_recovery_phrase=False)
    try:
        data = web.build_health(sym, core)
        sis = next(l for l in data["layers"] if l["name"] == "SIS · якоря")
        assert sis["ok"] is False and sis["state"] == "ВЫКЛЮЧЕН"
        assert any("SIS выключен" in f for f in data["faults"])
    finally:
        sym.close()


def test_missing_optional_module_becomes_visible(monkeypatch):
    names = web.optional_modules(core)
    assert names["missing"] == [] or isinstance(names["missing"], list)
    monkeypatch.setattr(core, "SISIntegrity", None)
    after = web.optional_modules(core)
    assert "SISIntegrity" in after["missing"]


def test_unapproved_law_and_warnings_are_not_green(server):
    app, sym = server
    data = web.build_health(sym, core)
    law = next(l for l in data["layers"] if l["name"] == "Закон")
    assert law["ok"] is not True                       # новый Сим: Закон ещё не утверждён
    sec = next(l for l in data["layers"] if l["name"] == "Безопасность (bootstrap)")
    if (sym.status().get("security") or {}).get("warning_count"):
        assert sec["ok"] is False


def test_memory_and_journal(server):
    app, _ = server
    status, raw = request(app, "GET", "/api/memory")
    data = json.loads(raw)
    assert status == 200 and any("веб-интерфейса" in i["text"] for i in data["items"])
    status, raw = request(app, "GET", "/api/journal")
    data = json.loads(raw)
    assert status == 200 and data["valid"] is True and data["events"]


def test_law_screen_lists_articles_without_writing(server):
    app, sym = server
    before = len(sym.immune_memory.list_evidence())
    status, raw = request(app, "GET", "/api/law")
    data = json.loads(raw)
    assert status == 200 and data["available"] is True
    assert data["state"] == "NOT_APPROVED"
    assert any(r["article"] == 10 for r in data["rules"])          # возраст и опекуны
    assert len(sym.immune_memory.list_evidence()) == before         # только чтение


def test_immunity_screen_does_not_take_alerts_from_shell(server):
    app, sym = server
    sym.immunity_worker._alert("проверка", {})
    status, raw = request(app, "GET", "/api/immunity")
    data = json.loads(raw)
    assert status == 200 and any(a["reason"] == "проверка" for a in data["alerts"])
    assert sym.immunity_worker.pop_alerts()                        # оболочка всё ещё их видит


def test_identity_screen(server):
    app, sym = server
    status, raw = request(app, "GET", "/api/identity")
    data = json.loads(raw)
    assert status == 200
    assert data["symbiont_id"] == sym.status()["symbiont_id"]
    assert data["device"]["is_primary"] is True
    assert data["transferred_out"] is False


def test_chat_goes_through_converse(server):
    app, _ = server
    status, raw = request(app, "POST", "/api/chat", body={"text": "привет"})
    data = json.loads(raw)
    assert status == 200 and data["ok"] is True and data["response"]


def test_chat_refused_on_transferred_device(server):
    app, sym = server
    sym.transferred_out = {"at": "2026-12-18T00:00:00"}
    status, raw = request(app, "POST", "/api/chat", body={"text": "привет"})
    data = json.loads(raw)
    assert status == 200 and data["ok"] is False


def test_chat_input_limits(server):
    app, _ = server
    assert request(app, "POST", "/api/chat", body={"text": ""})[0] == 400
    assert request(app, "POST", "/api/chat", body={"text": "x" * 5000})[0] == 400
    assert request(app, "POST", "/api/chat", body={"text": "hi"}, ctype="text/plain")[0] == 415


def test_other_methods_are_not_allowed(server):
    app, _ = server
    assert request(app, "DELETE", "/api/health")[0] == 405
    assert request(app, "POST", "/api/health", body={})[0] == 404
