"""Вставленный в терминал текст приходит целиком.

Терминал отдаёт вставку по строкам, и строка «permission allow network_receive» из чужого письма выполнялась как
приказ владельца. Теперь вставка — это один текст: его можно запомнить и о нём спросить, а команды набирают отдельно.

GNU readline (Termux, Linux) получает от терминала рамку вокруг вставки. Там, где её нет, вставкой считаются строки,
которые уже ждут, когда прочитана первая: руками так быстро не набрать.
"""
from __future__ import annotations

import select
import sys

WAIT = 0.05             # секунд: столько ждём следующую строку вставки


def prepare():
    """Попросить у терминала рамку. Python нарочно выключает её, поэтому включаем сами."""
    try:
        import readline
    except ImportError:
        return
    readline.set_auto_history(False)        # набранное не должно всплывать по стрелке вверх: там бывают и секреты
    readline.parse_and_bind("set enable-bracketed-paste on")


def _more():
    """Ждёт ли уже следующая строка."""
    try:
        import msvcrt
        return msvcrt.kbhit()
    except ImportError:
        pass
    try:
        return bool(select.select([sys.stdin], [], [], WAIT)[0])
    except (OSError, ValueError, TypeError):         # ввод — не настоящий терминал
        return False


def read(prompt):
    """Одна реплика владельца. Вставка возвращается целиком, строки в ней разделены «\\n»."""
    lines = [input(prompt)]
    try:
        typed = sys.stdin.isatty()          # из файла или трубы по-прежнему по одной команде на строку
    except (AttributeError, ValueError):
        typed = False
    while typed and _more():
        try:
            lines.append(input())
        except EOFError:
            break
    return "\n".join(lines)
