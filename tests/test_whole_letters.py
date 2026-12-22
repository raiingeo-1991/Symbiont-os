"""Backspace в терминале Ubuntu на Windows стирал половину русской буквы, и Сим отвечал ошибкой (22.12.2026)."""

import os

import pytest

from core.utils import clean_input, erase_whole_letters, whole_text


def test_half_a_letter_is_dropped():
    broken = b"\xd0\xd0\xbf\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82".decode("utf-8", "surrogateescape")
    assert broken != "привет" and whole_text(broken) == "привет" == clean_input(broken)
    assert whole_text("ёж 😀 naïve") == "ёж 😀 naïve"


def test_sim_answers_even_if_the_line_was_broken(tmp_path):
    import symbiont_core
    sym = symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    try:
        assert sym.converse("\udcd0привет")["response"].startswith("Привет")
        sym.converse("\udcd1кот спит на диване")
        assert "кот спит" in sym.converse("где спит кот?")["response"]
    finally:
        sym.close()


def test_the_terminal_learns_to_erase_whole_letters():
    termios = pytest.importorskip("termios")
    pty = pytest.importorskip("pty")
    try:
        near, far = pty.openpty()
    except OSError:
        pytest.skip("здесь нет терминалов")
    whole = getattr(termios, "IUTF8", 0o40000)
    try:
        with os.fdopen(far, "rb", buffering=0) as stream:
            mode = termios.tcgetattr(stream.fileno())
            mode[0] &= ~whole
            termios.tcsetattr(stream.fileno(), termios.TCSANOW, mode)
            erase_whole_letters(stream)
            assert termios.tcgetattr(stream.fileno())[0] & whole
            # «й», стереть, «да»: остаться должно только «да».
            os.write(near, "й".encode() + b"\x7f" + "да\n".encode())
            assert os.read(stream.fileno(), 100).decode("utf-8") == "да\n"
    finally:
        os.close(near)


def test_no_terminal_is_not_a_problem(tmp_path):
    with (tmp_path / "file").open("w+") as stream:
        erase_whole_letters(stream)
    erase_whole_letters(object())
