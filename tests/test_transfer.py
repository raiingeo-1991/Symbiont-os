import io
import json
import tarfile
from pathlib import Path

import pytest

from core import transfer as T

PASS = "длинный-пароль-123"


# ------------------------------------------------------------ crypto

def test_roundtrip_and_ciphertext_hides_data():
    blob = T.encrypt("секрет владельца".encode() * 50, PASS, iterations=100_000)
    assert "секрет".encode() not in blob
    assert T.decrypt(blob, PASS) == "секрет владельца".encode() * 50


def test_wrong_password_and_tamper_give_same_error():
    blob = T.encrypt(b"data" * 100, PASS, iterations=100_000)
    with pytest.raises(T.TransferError, match="Неверный пароль"):
        T.decrypt(blob, "другой-пароль")
    broken = bytearray(blob)
    broken[len(broken) // 2] ^= 1
    with pytest.raises(T.TransferError, match="Неверный пароль"):
        T.decrypt(bytes(broken), PASS)


def test_short_password_refused():
    with pytest.raises(T.TransferError):
        T.encrypt(b"x", "1234")


def test_not_a_transfer_file():
    with pytest.raises(T.TransferError, match="не файл переноса"):
        T.decrypt(b"hello world" * 10, PASS)


# ------------------------------------------------------------ module level

def fake_root(tmp_path):
    root = tmp_path / "old"
    (root / "sub").mkdir(parents=True)
    (root / "identity.json").write_text('{"id": "sym-1"}', encoding="utf-8")
    (root / "sub" / "x.txt").write_text("память", encoding="utf-8")
    (root / "events.log.lock").write_text("", encoding="utf-8")
    (root / "devices.json").write_text(json.dumps(
        {"this_device_id": "phone1", "primary_device_id": "phone1",
         "devices": {"phone1": {"label": "primary-init"}}}), encoding="utf-8")
    return root


def test_export_import_moves_files_and_hands_over_primary(tmp_path):
    root = fake_root(tmp_path)
    out = tmp_path / "sim.symtr"
    manifest = T.export_symbiont(root, out, PASS, symbiont_id="sym-1", device_id="phone1")
    paths = {f["path"] for f in manifest["files"]}
    assert "sub/x.txt" in paths and "events.log.lock" not in paths

    new = tmp_path / "new"
    T.import_symbiont(out, new, PASS)
    assert (new / "sub" / "x.txt").read_text(encoding="utf-8") == "память"
    devices = json.loads((new / "devices.json").read_text(encoding="utf-8"))
    assert devices["this_device_id"] != "phone1"
    assert devices["primary_device_id"] == devices["this_device_id"]
    assert "передан" in devices["devices"]["phone1"]["label"]
    assert (new / T.MARKER_IN).exists()


def test_import_refuses_non_empty_root(tmp_path):
    root = fake_root(tmp_path)
    out = tmp_path / "sim.symtr"
    T.export_symbiont(root, out, PASS)
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "identity.json").write_text("{}", encoding="utf-8")
    with pytest.raises(T.TransferError, match="не пустая"):
        T.import_symbiont(out, busy, PASS)
    assert (busy / "identity.json").read_text() == "{}"


def test_import_wrong_password_leaves_nothing(tmp_path):
    root = fake_root(tmp_path)
    out = tmp_path / "sim.symtr"
    T.export_symbiont(root, out, PASS)
    new = tmp_path / "new"
    with pytest.raises(T.TransferError):
        T.import_symbiont(out, new, "неправильный-пароль")
    assert not new.exists()


def test_import_rejects_path_traversal(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = b"evil"
        info = tarfile.TarInfo("data/../../evil.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    out = tmp_path / "evil.symtr"
    out.write_bytes(T.encrypt(buf.getvalue(), PASS, iterations=100_000))
    with pytest.raises(T.TransferError, match="Опасный путь"):
        T.import_symbiont(out, tmp_path / "new", PASS)
    assert not (tmp_path / "evil.txt").exists()


def test_import_rejects_files_not_in_manifest(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in ((T.MANIFEST, json.dumps({"format": 1, "files": []}).encode()),
                           ("data/extra.txt", b"x")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    out = tmp_path / "x.symtr"
    out.write_bytes(T.encrypt(buf.getvalue(), PASS, iterations=100_000))
    with pytest.raises(T.TransferError, match="Состав архива"):
        T.import_symbiont(out, tmp_path / "new", PASS)


def test_second_export_refused_until_cancel(tmp_path):
    root = fake_root(tmp_path)
    m = T.export_symbiont(root, tmp_path / "a.symtr", PASS)
    T.mark_transferred(root, m)
    with pytest.raises(T.TransferError, match="уже передан"):
        T.export_symbiont(root, tmp_path / "b.symtr", PASS)
    assert T.cancel_transfer(root)
    T.export_symbiont(root, tmp_path / "b.symtr", PASS)


# ------------------------------------------------------------ real Symbiont end to end

def test_real_symbiont_moves_with_memory_money_and_work(tmp_path, monkeypatch, capsys):
    from symbiont_core import Shell, Symbiont

    old_root, new_root = tmp_path / "phone", tmp_path / "laptop"
    sym = Symbiont(root=old_root, show_recovery_phrase=False)
    try:
        sym_id = sym.identity.id()
        sym.remember("Мамед работает на птицеферме")
        sym.income.record_income(2000, "PLN", "blik-1", confirmed_by_owner=True)
        work = sym.work_board.create("translation", "Gamarjoba", price_cents=2000, currency="PLN")
        memories = sym.memory.count()
        shell = Shell(sym)
        shell._ask_owner = lambda q: "да"
        secrets_iter = iter([PASS, PASS])
        shell._read_secret = lambda prompt: next(secrets_iter)
        archive = tmp_path / "move.symtr"
        shell.execute(f"перенос выгрузить {archive}")
        assert archive.exists()
        assert sym.transferred_out
        # старый Сим больше ничего не меняет
        capsys.readouterr()
        shell.execute("доход 4 USD p-2")
        shell.execute("привет")
        assert "передан" in capsys.readouterr().out
        assert sym.income.total("USD") == 0
    finally:
        sym.close()

    T.import_symbiont(archive, new_root, PASS)
    moved = Symbiont(root=new_root, show_recovery_phrase=False)
    try:
        assert moved.identity.id() == sym_id
        assert moved.memory.count() == memories
        assert moved.income.total("PLN") == 2000
        assert moved.work_board.get(work["work_id"])["status"] == "created"
        assert moved.work_board.read_input(work["work_id"]).decode() == "Gamarjoba"
        assert moved.devices.is_primary()
        assert not moved.transferred_out
        assert moved.startup_faults() == []
        valid, _ = moved.journal.verify()
        assert valid
        types = [e["type"] for e in moved.journal.all_events()]
        assert "continuity.transfer.imported" in types
    finally:
        moved.close()

    # повторный запуск не пишет приход второй раз
    again = Symbiont(root=new_root, show_recovery_phrase=False)
    try:
        types = [e["type"] for e in again.journal.all_events()]
        assert types.count("continuity.transfer.imported") == 1
    finally:
        again.close()


def test_cancel_returns_old_device_to_work(tmp_path):
    from symbiont_core import Shell, Symbiont
    sym = Symbiont(root=tmp_path / "phone", show_recovery_phrase=False)
    try:
        shell = Shell(sym)
        shell._ask_owner = lambda q: "да"
        pw = iter([PASS, PASS])
        shell._read_secret = lambda prompt: next(pw)
        shell.execute(f"перенос выгрузить {tmp_path / 'm.symtr'}")
        assert sym.transferred_out
        shell.execute("перенос отменить")
        assert not sym.transferred_out
        shell.execute("доход 4 USD p-1")
        assert sym.income.total("USD") == 400
    finally:
        sym.close()


def test_mismatched_passwords_export_nothing(tmp_path):
    from symbiont_core import Shell, Symbiont
    sym = Symbiont(root=tmp_path / "phone", show_recovery_phrase=False)
    try:
        shell = Shell(sym)
        shell._ask_owner = lambda q: "да"
        pw = iter([PASS, PASS + "x"])
        shell._read_secret = lambda prompt: next(pw)
        shell.execute(f"перенос выгрузить {tmp_path / 'm.symtr'}")
        assert not (tmp_path / "m.symtr").exists()
        assert not sym.transferred_out
    finally:
        sym.close()


def test_cli_import(tmp_path, monkeypatch, capsys):
    import symbiont_core
    root = fake_root(tmp_path)
    out = tmp_path / "sim.symtr"
    T.export_symbiont(root, out, PASS)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": PASS)
    monkeypatch.setattr("sys.argv", ["symbiont_core.py", "--root", str(tmp_path / "new"),
                                     "--import-transfer", str(out)])
    symbiont_core.main()
    assert "Сим загружен" in capsys.readouterr().out
    assert (tmp_path / "new" / "sub" / "x.txt").exists()
