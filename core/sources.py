"""«Кто утверждал, что…?» и «Есть ли доказательство, что…?» — вопросы не о мире, а о том, откуда это известно.

Сим отвечает на них по рамкам (core/frames.py): называет того, кто это сказал, и приводит его слова дословно. Чужие
слова доказательством не считаются, сколько бы людей их ни повторило: доказательств Сим сам не добывает.
"""
from __future__ import annotations

import re
from collections import namedtuple

from . import frames, trust, word_forms

Asked = namedtuple("Asked", "proof claim")
Said = namedtuple("Said", "who text kind record")       # who: "" — кто именно, не названо; kind — рамка, None — сказал владелец

_TELLS = (r"(?:сказал|говорил|говорит|говорят|утверждал|утверждает|утверждают|считает|считал|думает|рассказал|рассказывал|"
          r"рассказывает|сообщил|сообщал|писал|написал|уверял|заявил|заявлял)[аио]?")
_WHO = re.compile(rf"^\W*(?:(?:а|и|ну|так|слушай|скажи|напомни|сим)\W+)*(?:от\s+)?кто\s+(?:(?:мне|тебе|нам|тогда|это)\s+)*{_TELLS}"
                  r"(?:\s+(?:мне|тебе|нам))?\s*,?\s+(?:что|будто|якобы)\s+(.+)$", re.IGNORECASE)
_PROOF = re.compile(r"^\W*(?:(?:а|и|ну)\W+)*(?:(?:есть|имеются)\s+(?:ли\s+)?(?:у\s+тебя\s+)?|как\w+\s+(?:есть\s+|у\s+тебя\s+)*|где\s+)"
                    r"доказательств[оа]?\s*(?:того)?\s*,?\s+(?:что|будто)\s+(.+)$", re.IGNORECASE)
_NUMBERED = re.compile(r"^\s*\d{1,2}\s*[.)]\s*(\S.*\?)\s*$", re.MULTILINE)
_NOT = {"не", "нет", "ни"}
MOST = 12


def asked(text):
    """Asked или None. Читается только сам вопрос: «Кто сказал, что…? Назови источник» — до знака вопроса."""
    line = " ".join(str(text or "").split())
    question = line.partition("?")[0].strip(" .!")
    for proof, pattern in ((False, _WHO), (True, _PROOF)):
        found = pattern.match(question)
        if found:
            return Asked(proof, found[1].strip(" .,!"))
    return None


def numbered(text):
    """[«Как меня зовут?», …] — вопросы, перечисленные по номерам; один — не список."""
    found = [" ".join(line.split()) for line in _NUMBERED.findall(str(text or ""))]
    return found[:MOST] if len(found) > 1 else []


def _claims(text):
    """[(кто, слова, рамка)] — всё, что в записи утверждается. Вопросы ничего не утверждают."""
    for part, frame in frames.read(text):
        part = part.strip()
        if not part or part.endswith("?") or asked(part) or re.fullmatch(r"\W*\d*\W*", part):
            continue
        yield (trust.speaker(frame.intro) if frame.kind else "", frames.inside(part, frame), frame.kind)


def _negated(text):
    return sum(word in _NOT for word in re.findall(r"[а-яё]+", text.lower())) % 2


def find(claim, records, same):
    """[Said] — кто это говорил, новые последними. same(a, b) — одно ли это слово."""
    wanted = [(word, base) for word, base, weight in word_forms.content_terms(claim) if weight > 0]
    if not wanted:
        return []
    found = []
    for record in sorted(records, key=lambda record: str(record.created_at)):
        for who, words, kind in _claims(str(record.text)):
            there = [word for word, _, _ in word_forms.content_terms(words)]
            if _negated(words) == _negated(claim) and all(any(same(word, other) for other in there) for word, _ in wanted):
                found.append(Said(who, words.strip().rstrip("."), kind, record))
    return found


def answer(question, found, when=str, shown=lambda record: False):
    """Ответ словами: сначала кто, потом дословно. Чужие слова доказательством не называются."""
    if not found:
        return "Не помню, чтобы кто-то так говорил." if not question.proof else "Доказательства у меня нет, и чтобы кто-то так говорил, не помню."
    people, lines = {}, []
    for said in found:                      # об одном человеке — одна строка, самая свежая
        people.pop((said.who, said.kind is None), None)
        people[(said.who, said.kind is None)] = said
    own = [said for said in people.values() if said.kind is None]
    others = [said for said in people.values() if said.kind is not None]
    for said in others:
        name = said.who.capitalize() if said.who else "Кто именно, ты не назвал"
        lines.append(f"{name} ({when(said.record.created_at)}): «{said.text}»."
                     + (" Но ты сказал, что это неправда." if said.kind == frames.DENIED else ""))
    for said in own:
        name = "Так написано в тексте, который ты показал" if shown(said.record) else "Ты сам"
        lines.append(f"{name} ({when(said.record.created_at)}): «{said.text}».")
    if not question.proof:
        return "\n".join(lines)
    head = ("Доказательства у меня нет, есть твои слова:" if any(not shown(said.record) for said in own)
            else "Доказательства нет. Это только чужие слова, ты их не подтверждал:")
    return "\n".join([head, *lines])
