"""Экзамен «новое и старое»: о том же рассказали ещё раз. Отменяет ли новое старое?

    python3 -m pgi.sandbox.changes --дней 60

Половина рассказов — настоящие перемены: верно только новое. Другая половина — ловушки: позже
звучат те же слова, «теперь» и «больше не», но речь о другом, и прежний ответ остаётся верным.
Люди печатают с ошибками, как в human.py.
"""
from __future__ import annotations

import sys

from . import change_story, human, life

D = 86400


def tales():
    """[(вид, реплики, вопросы, пометка)] для human.plan."""
    out = []
    for kind, pairs, mark in (("новое отменяет", change_story.CHANGED, ""),
                              ("новое отменяет", change_story.CHANGED_CONTROL, " (контроль)"),
                              ("старое верно", change_story.STAYED, ""),
                              ("старое верно", change_story.STAYED_CONTROL, " (контроль)")):
        for number, (first, later, question, right, wrong) in enumerate(pairs):
            wait = (2 + number * 5 % 13) * D        # от двух дней до двух недель
            out.append((kind, [(0, first), (wait, later)], [(question, right, wrong)], mark))
    return out


def plan(days, seed=1, neat=False):
    return human.plan(days, seed, neat, tales=tales())


if __name__ == "__main__":
    sys.exit(life.main(planner=plan, prog="python3 -m pgi.sandbox.changes"))
