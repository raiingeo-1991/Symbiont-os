"""Команда «копия»: Сима можно вернуть, а негодная копия не выдаёт себя за годную."""

import errno
import os
import sqlite3
import subprocess
import threading
from pathlib import Path

import pytest

import symbiont_core as core
from core import transfer as T
from core.provenance import PEER, acting_as
from ui.shell import Shell

PASS = "длинный-пароль-123"


def start(root):
    return core.Symbiont(root=root, show_recovery_phrase=False)


@pytest.fixture
def sym(tmp_path):
    made = start(tmp_path / "sim")
    made.converse("Кота зовут Пират")
    yield made
    made.close()


def test_backup_is_proven_and_sim_keeps_working(sym, tmp_path):
    out = tmp_path / "a.symtr"
    found = sym.backup_create(out, PASS)
    assert found["memories"] == sym.memory.count() and found["symbiont_id"] == sym.identity.id()
    assert "Пират".encode() not in out.read_bytes() and out.stat().st_mode & 0o077 == 0
    assert not getattr(sym, "transferred_out", None) and sym.devices.is_primary()
    assert "Пират" in sym.converse("как зовут кота?")["response"]
    assert T.last_backup(sym.root)["memories"] == found["memories"]
    assert sym.journal.all_events()[-1]["type"] != "continuity.transfer.exported"
    assert any(e["type"] == "continuity.backup.created" for e in sym.journal.all_events())


@pytest.mark.parametrize("damage", ["memory", "journal", "identity", "gone"])
def test_a_dead_sim_comes_back_and_the_old_folder_stays(tmp_path, damage):
    root, out = tmp_path / "sim", tmp_path / "a.symtr"
    sym = start(root)
    sym.converse("Кота зовут Пират")
    who = sym.identity.id()
    sym.backup_create(out, PASS)
    sym.converse("Сказано после копии")
    sym.close()
    if damage == "memory":
        path = root / "memory.sqlite3"
        path.write_bytes(path.read_bytes()[:5000])
    elif damage == "journal":
        path = root / "events.log"
        path.write_text(path.read_text(encoding="utf-8")[:300], encoding="utf-8")
    elif damage == "identity":
        (root / "secret.key").unlink()
        (root / "secret.key.bak").unlink()
    else:
        import shutil
        shutil.rmtree(root)
    if damage != "gone":
        with pytest.raises(Exception):
            start(root).close()

    manifest, aside = T.restore_backup(out, root, PASS)
    assert manifest["purpose"] == T.BACKUP
    assert (aside is None) == (damage == "gone")
    if aside:
        assert aside.is_dir() and any(aside.iterdir())
    back = start(root)
    try:
        assert back.identity.id() == who and back.devices.is_primary() and back.startup_faults() == []
        assert "Пират" in back.converse("как зовут кота?")["response"]
        assert back.journal.verify()[0]
        types = [e["type"] for e in back.journal.all_events()]
        assert "continuity.backup.restored" in types and "continuity.transfer.imported" not in types
    finally:
        back.close()


def test_bad_file_or_password_changes_nothing(sym, tmp_path):
    out = tmp_path / "a.symtr"
    sym.backup_create(out, PASS)
    sym.close()
    before = sorted(p.name for p in tmp_path.iterdir())
    broken = bytearray(out.read_bytes())
    broken[len(broken) // 2] ^= 1
    out.write_bytes(broken)
    for path, password in ((out, PASS), (tmp_path / "нет.symtr", PASS)):
        with pytest.raises(T.TransferError):
            T.restore_backup(path, sym.root, password)
    broken[len(broken) // 2] ^= 1
    out.write_bytes(broken)
    with pytest.raises(T.TransferError, match="Неверный пароль"):
        T.restore_backup(out, sym.root, "другой-пароль")
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_a_copy_that_does_not_start_is_not_a_copy(sym, tmp_path, monkeypatch):
    real = T._snapshot_dir

    def spoiled(root, staging):
        files = real(root, staging)
        path = staging / "memory.sqlite3"
        path.write_bytes(path.read_bytes()[:5000])
        for item in files:
            if item["path"] == "memory.sqlite3":
                item["sha256"] = T._sha256_file(path)       # описание честное, а база мёртвая
        return files

    monkeypatch.setattr(T, "_snapshot_dir", spoiled)
    out = tmp_path / "a.symtr"
    with pytest.raises(T.TransferError, match="не прошла проверку"):
        sym.backup_create(out, PASS)
    assert not out.exists() and T.last_backup(sym.root) is None


def test_full_disk_leaves_no_half_file(sym, tmp_path, monkeypatch):
    out = tmp_path / "a.symtr"
    real = os.replace

    def full(src, dst):
        if str(dst) == str(out):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(src, dst)

    monkeypatch.setattr(T.os, "replace", full)
    with pytest.raises(T.TransferError, match="не записан"):
        sym.backup_create(out, PASS)
    assert not list(tmp_path.glob("a.symtr*"))


def test_backup_while_sim_is_talking(sym, tmp_path):
    stop, errors = threading.Event(), []

    def talk():
        number = 0
        while not stop.is_set():
            try:
                sym.remember(f"Мысль {number}")
            except Exception as exc:
                errors.append(exc)
            number += 1

    thread = threading.Thread(target=talk)
    thread.start()
    try:
        for number in range(3):
            assert sym.backup_create(tmp_path / f"{number}.symtr", PASS)["faults"] == []
    finally:
        stop.set()
        thread.join()
    assert not errors and sym.journal.verify()[0]


def test_failed_swap_puts_the_old_folder_back(sym, tmp_path, monkeypatch):
    out = tmp_path / "a.symtr"
    sym.backup_create(out, PASS)
    sym.close()
    real = os.rename

    def fail_once(src, dst):
        if Path(dst) == sym.root.absolute() and Path(src).name == "data":
            raise OSError("обрыв")
        return real(src, dst)

    monkeypatch.setattr(T.os, "rename", fail_once)
    with pytest.raises(T.TransferError, match="на место"):
        T.restore_backup(out, sym.root, PASS)
    assert (sym.root / "memory.sqlite3").exists() and not list(tmp_path.glob("*prezhnyaya*"))


def test_only_the_owner_takes_a_copy(sym, tmp_path):
    with acting_as(PEER), pytest.raises(Exception):
        sym.backup_create(tmp_path / "a.symtr", PASS)
    assert not (tmp_path / "a.symtr").exists()


def test_shell(sym, tmp_path, monkeypatch, capsys):
    shell, out = Shell(sym), tmp_path / "a.symtr"
    secrets = []
    monkeypatch.setattr(shell, "_ask_owner", lambda prompt: "да")
    monkeypatch.setattr(shell, "_read_secret", lambda prompt: secrets.pop(0))

    shell.execute("копия паспорта лежит у Кости")
    assert sym.memory.search("паспорта") and not out.exists()
    secrets[:] = [PASS, "не такой"]
    shell.execute(f"копия {out}")
    assert "не совпали" in capsys.readouterr().out and not out.exists()
    secrets[:] = ["1234", "1234"]
    shell.execute(f"копия {out}")
    assert "не короче" in capsys.readouterr().out and not out.exists()
    secrets[:] = [PASS, PASS]
    shell.execute(f"копия {out}")
    said = capsys.readouterr().out
    assert "Готово и проверено" in said and PASS not in said
    secrets[:] = [PASS]
    shell.execute(f"копия проверить {out}")
    assert "Копия годная" in capsys.readouterr().out
    secrets[:] = [PASS, PASS]
    shell.execute(f"копия {out}")
    assert "уже есть" in capsys.readouterr().out


def test_stop_message_leads_to_the_copy(tmp_path):
    text = core.startup_failure_message(RuntimeError("memory.sqlite3 failed"), tmp_path)
    assert "--restore-copy" in text


def test_personal_files_stay_out_of_git():
    project = Path(core.__file__).resolve().parent
    if not (project / ".git").exists():
        pytest.skip("не git-копия")
    names = ["sim_kopiya_1.symtr", "symbiont_data_prezhnyaya_20260101_000000/secret.key"]
    done = subprocess.run(["git", "check-ignore", *names], cwd=project, capture_output=True, text=True)
    assert done.stdout.split() == names


def test_sqlite_in_the_copy_is_whole(sym, tmp_path):
    out = tmp_path / "a.symtr"
    sym.backup_create(out, PASS)
    T._unpack(out, PASS, tmp_path / "open")
    db = sqlite3.connect(tmp_path / "open" / "memory.sqlite3")
    try:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        db.close()
