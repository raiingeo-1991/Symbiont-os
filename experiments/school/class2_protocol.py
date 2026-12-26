"""Второй класс, слепой опыт №294401: протокол владельца от 26.12.2026.

    python3 -m experiments.school.class2_protocol          # провести протокол
    python3 -m experiments.school.class2_protocol ask      # а потом расспросить Сима самому

В расспросе Сим узнаёт вопрос по ключевым словам (это сделали мы), а ответ вычисляет из своих наблюдений.
«Что изменишь?» он проверяет на копии самого себя, поэтому сам от вопроса не меняется.

Пять историй, две черты («помогает», «предупреждает») и вопрос: когда «А доверяет Б»?
Оператор не подсказывает, не отвечает на вопросы Сима и не добавляет своих примеров. После каждой истории
Сим показывает, какие догадки живы, какие отброшены и чем. Перед каждой говорит, чего ждёт.
"""
from __future__ import annotations

import copy
import re
import sys
from pathlib import Path

from core import word_forms
from core.utils import atomic_write
from experiments.school.class2_find_the_rule import ARROW, ENOUGH, Builder, Example, Rule, Said, covers, generalize

STORIES = (
    ("Антон помогает Борису", "Антон предупреждает Бориса", "Антон доверяет Борису", True),
    ("Виктор помогает Глебу", "Виктор не предупреждает Глеба", "Виктор доверяет Глебу", False),
    ("Денис не помогает Илье", "Денис предупреждает Илью", "Денис доверяет Илье", False),
    ("Роман помогает Павлу", "Роман предупреждает Павла", "Роман доверяет Павлу", True),
    ("Сергей не помогает Максиму", "Сергей не предупреждает Максима", "Сергей доверяет Максиму", False),
)
WORD = "доверяет"
FIRST_TALK = Path(__file__).with_name("talk_294401.txt")         # разговор владельца с Симом 26.12.2026
BOOK = Path(__file__).resolve().parents[2] / "data" / "school" / "talk.txt"
YES = ("бывает", "да бывает", "такое бывает")
NO = ("не бывает", "нет не бывает", "такого не бывает")


def case(helps, warns):
    return [Said("а", "помогает" if helps else "не помогает", "б", ""),
            Said("а", "предупреждает" if warns else "не предупреждает", "б", "")]


def expects(pupil, helps, warns):
    """(ответ, за него: [(правило, примеров)])."""
    votes = pupil.expects(case(helps, warns), "а", WORD, "б")
    if bool(votes[True]) == bool(votes[False]):
        return "не знаю", votes[True] + votes[False]
    return ("да", votes[True]) if votes[True] else ("нет", votes[False])


def short(pupil, rules):
    return "; ".join(f"«{pupil.say(rule)}» (примеров {count})" for rule, count in rules)


def run():
    """Провести протокол и вернуть всё, что сказал Сим."""
    pupil, steps, gone = Builder(), [], set()
    for number, (first, second, question, yes) in enumerate(STORIES, 1):
        before = expects(pupil, " не " not in first, " не " not in second)
        said = pupil.hear(f"{first}, {second} → {question}? {'да' if yes else 'нет'}")
        view = pupil.hypotheses(WORD)
        dead = [(rule, example) for kind in (True, False) for rule, example in view[kind][1] if rule not in gone]
        gone |= {rule for rule, _ in dead}
        steps.append({"number": number, "yes": yes, "before": before, "said": said, "dead": dead,
                      "alive_yes": view[True][0], "alive_no": view[False][0]})
    table = [(helps, warns, *expects(pupil, helps, warns)) for helps in (True, False) for warns in (True, False)]
    return pupil, steps, table


class Interview:
    """Разговор о случае, которого Сим не видел."""

    def __init__(self, pupil):
        self.pupil, self.facts, self.case = pupil, [], None
        self.turned = None          # случай из вопроса «бывает ли, что…», на который Сим ждёт ответа учителя

    def _line(self, text):
        """«Но А не доверяет Б.» -> кусочек случая."""
        found = re.fullmatch(r"\s*(?:но\s+|и\s+)?(\S+)\s+(не\s+)?(помогает|предупреждает|доверяет)\s+(\S+?)[.,;]?\s*",
                             text, re.IGNORECASE)
        if not found:
            return False
        who, no, relation, whom = found[1].lower(), "не " if found[2] else "", found[3].lower(), found[4].lower()
        if relation == WORD:
            self.case = Example(tuple(self.facts), who, WORD, whom, not no, f"{found[1]} {WORD} {found[4].rstrip('.')}")
            self.facts = []
        else:
            self.facts.append(Said(who, no + relation, whom, text.strip().rstrip(".")))
        return True

    @staticmethod
    def story(text):
        """«Денис помогает Илье, уважает Илью. Денис не доверяет Илье.» -> пример со стрелкой или пусто.

        Имя сказано один раз, дальше подразумевается. «Хорошо знает» читается как «знает»: оттенков Сим не различает.
        """
        plain = re.sub(r"^\s*\d+[.)]\s*", "", text)
        plain = re.sub(r"\b(?:хорошо|очень|сильно|плохо)\s+", "", plain, flags=re.IGNORECASE)
        who, facts, question = "", [], None
        for piece in re.split(r"[.,;]", plain):
            part = piece.split()
            if not part:
                continue
            if part[0][0].isupper():
                who, part = part[0], part[1:]
            no = part[:1] == ["не"]
            part = part[no:]
            if not who or len(part) != 2:
                return ""
            if part[0] == WORD:
                question = f"{who} {WORD} {part[1]}? {'нет' if no else 'да'}"
            else:
                facts.append(f"{who} {'не ' if no else ''}{part[0]} {part[1]}")
        return f"{', '.join(facts)} → {question}" if question and len(facts) > 1 else ""

    def _like(self):
        """Наблюдения, похожие на случай как две капли воды: (с тем же ответом, с другим)."""
        flipped = self.case._replace(yes=not self.case.yes)
        return self.pupil.twins(flipped), self.pupil.twins(self.case)

    def _after(self):
        """Копия, которая в этот случай поверила."""
        twin = copy.deepcopy(self.pupil)
        twin.examples.append(self.case)
        return twin

    def possible(self):
        same, other = self._like()
        if same:
            return f"Да, такое я уже видел: {', '.join(e.question for e in same)}."
        if other:
            return (f"Не знаю. Сам я ждал бы обратного: похожих случаев видел {len(other)}, и там было наоборот. "
                    "Но не видел — не значит не бывает. Поэтому и спрашиваю.")
        return "Не знаю. Ничего похожего я ещё не видел."

    def compatible(self):
        same, other = self._like()
        against = [rule for rule, _ in self.pupil.hypotheses(WORD)[not self.case.yes][0] if self._breaks(rule)]
        seen = f"Похожие случаи: {', '.join(e.question for e in other)}. " if other else ""
        return (f"С наблюдениями совместим: это другие люди, и ни одно наблюдение его не запрещает. {seen}"
                + ("С моей догадкой не совместим: " + "; ".join(f"«{self.pupil.say(rule)}»" for rule in against) + "."
                   if against else "И ни одной моей догадке он не мешает."))

    def _breaks(self, rule):
        return any(one[0] == rule for one in self.pupil.expects(self.case.facts, self.case.who, WORD, self.case.whom)[rule.yes])

    def change(self):
        after, lines = self._after(), []
        for helps in (True, False):
            for warns in (True, False):
                was, now = expects(self.pupil, helps, warns)[0], expects(after, helps, warns)[0]
                if was != now:
                    lines.append(f"про «{'' if helps else 'не '}помогает и {'' if warns else 'не '}предупреждает» "
                                 f"говорил бы не «{was}», а «{now}»")
        return ("Изменю предсказания: " + "; ".join(lines) if lines else "Предсказания не изменятся") + \
            ". Остальное останется как было. Проверил на копии, сам я пока прежний."

    def dropped(self):
        before, after = self.pupil.hypotheses(WORD), self._after().hypotheses(WORD)
        gone = [rule for yes in (True, False) for rule, _ in before[yes][0] if rule not in [one for one, _ in after[yes][0]]]
        stay = sum(len(after[yes][0]) for yes in (True, False))
        left = "" if after[True][0] else " Тогда у меня не останется ни одного объяснения, почему доверяют."
        return (("Отброшу: " + "; ".join(f"«{self.pupil.say(rule)}»" for rule in gone) if gone else "Отбрасывать нечего")
                + f". Уцелеет догадок: {stay}.{left}")

    def needs(self):
        _, other = self._like()
        if not other:
            return f"Мне нужно хотя бы {ENOUGH} разных примера на правило."
        return (f"Ещё такие же примеры не помогут: этот случай и {', '.join(f'«{e.question}»' for e in other)} выглядят "
                "для меня одинаково, а ответы были бы разные. Нужна новая черта: чем они отличаются? "
                f"И хотя бы {ENOUGH} примера с ней. Или скажи, что это описка.")

    ANSWERS = (("совместим", compatible), ("что именно ты измени", change), ("отбросить", dropped),
               ("какие данные", needs), ("возможно", possible))

    # ---------------------------------------------------------- «бывает ли, что…?»

    def _is_it_possible(self, text):
        """«Бывает ли, что А доверяет Б, но А не помогает Б?» -> ответ или пусто."""
        asked = re.search(r"бывает ли\s*,?\s*что\s+(.+?)\?", text, re.IGNORECASE)
        if not asked:
            return ""
        facts, yes, sides = [], None, None
        for piece in re.split(r",\s*(?:(?:но|а|и)\s+(?=\S+\s+(?:не\s+)?\S+\s+\S+))?|\s+(?:но|и)\s+", asked[1]):
            found = re.fullmatch(r"(?:при этом\s+)?(\S+)\s+(не\s+)?(\S+)\s+(\S+)", piece.strip())
            if not found or sides not in (None, (found[1].lower(), found[4].lower())):
                return "Я понимаю такие вопросы так: «Бывает ли, что А доверяет Б, но А не помогает Б?»"
            sides = found[1].lower(), found[4].lower()
            if found[3].lower() == WORD:
                yes = not found[2]
            else:
                facts.append(Said(sides[0], f"{'не ' if found[2] else ''}{found[3].lower()}", sides[1], piece.strip()))
        if yes is None or not facts:
            return f"Я думаю только о том, кто кому «{WORD}»."
        case = Example(tuple(facts), sides[0], WORD, sides[1], yes, f"{sides[0].upper()} {WORD} {sides[1].upper()}")
        self.turned = None
        pattern = Rule(WORD, yes, generalize(facts, *sides))
        seen = [e for e in self.pupil.examples if e.yes == yes and covers(pattern, e)]
        if seen:
            return f"Бывает, сам видел: {', '.join(f'«{e.question}»' for e in seen)}."
        law = [rule for rule in self.pupil.rules if rule.yes != yes and covers(rule, case)]
        if law:
            return f"По моему правилу не бывает: {self.pupil.say(law[0])}. Ты его подтвердил."
        self.turned = case, pattern
        return "\n".join([*self._what_i_saw(case, pattern), "Поэтому решать не буду. Скажи ты: бывает или не бывает?"])

    def _what_i_saw(self, case, pattern):
        lines = ["Не знаю. Такого я не видел, но не видел — не значит не бывает."]
        turned = [rule for rule in self.pupil.rules if rule.yes == case.yes and any(
            rel in (f"не {f.relation}", f.relation.removeprefix("не ")) for rel, _, _ in rule.body for f in case.facts)]
        for rule in turned:
            lines.append(f"Моё правило тут не помощник: «{self.pupil.say(rule)}» говорит, когда {WORD} точно, "
                         "и молчит о том, что бывает без этого.")
        same = [e for e in self.pupil.examples if e.yes == case.yes]
        for fact in case.facts:
            other = fact.relation.removeprefix("не ") if fact.relation.startswith("не ") else f"не {fact.relation}"
            count = sum((e.who, other, e.whom) in {f[:3] for f in e.facts} for e in same)
            lines.append(f"Случаев, где {'' if case.yes else 'не '}{WORD}, у меня {len(same)}, и «{other}» было в {count} из них.")
        guess = [(rule, n) for rule, n in self.pupil.hypotheses(WORD)[not case.yes][0] if covers(rule, case)]
        if guess:
            lines.append(f"Есть догадка, что не бывает: {self.pupil.say(guess[0][0])}. "
                         f"Но за неё всего примеров {guess[0][1]}, это не знание.")
        return lines

    def _teacher(self, yes):
        (case, pattern), self.turned = self.turned, None
        if yes:
            self.pupil.examples.append(case)
            left = [rule for rule, _ in self.pupil.hypotheses(WORD)[not case.yes][0] if covers(rule, case)]
            return ("Запомнил, что бывает. Значит, это не обязательное условие, и догадку против вычёркиваю."
                    if not left else "Запомнил.")
        rule = pattern._replace(yes=not case.yes)
        self.pupil.rules.append(rule)
        return f"Понял ещё одно правило: {self.pupil.say(rule)}. Значит, это обязательное условие."

    def hear(self, text):
        low = text.lower()
        possible = self._is_it_possible(text)
        if possible:
            return possible
        plain = re.sub(r"[^а-я ]", "", low).strip()
        if self.turned and plain in (*YES, *NO):
            return self._teacher(plain in YES)
        if ARROW.search(text):
            return self.pupil.hear(text)
        if (self.pupil.asking or self.pupil.doubt) and re.sub(r"[^а-я ]", "", low).strip() in (
                "бывает", "да бывает", "не бывает", "нет не бывает", "да", "нет"):
            return self.pupil.hear(text)            # ответ на вопрос самого Сима
        story = self.story(text)
        if story:
            return self.pupil.hear(story)
        if self._line(text):
            return "Слушаю." if self.case is None or self.facts else "Представил такой случай."
        for key, answer in self.ANSWERS:
            if key in low:
                return answer(self) if self.case else "О каком случае речь? Опиши: «А помогает Б», «А не доверяет Б»."
        if re.sub(r"[^а-я ]", "", low).strip() in ("бывает", "да бывает", "такое бывает"):
            if self.case is None or self.case in self.pupil.examples:
                return "О каком случае речь?"
            self.pupil.examples.append(self.case)
            return f"Учитель подтвердил, запоминаю. {self.pupil._no_trait(self.case)}"
        if re.sub(r"[^а-я ]", "", low).strip() in ("не бывает", "нет не бывает", "такого не бывает"):
            return "Тогда моя догадка остаётся. Но примеров за неё всё ещё мало, чтобы назвать её знанием."
        if "правила" in low:
            return "\n".join(f"• {self.pupil.say(rule)}" for rule in self.pupil.rules) or "Подтверждённых правил пока нет."
        if "догадки" in low or "что ты понял" in low:
            view = self.pupil.hypotheses(WORD)
            def best(rules):
                more = f"; и ещё {len(rules) - 4} слабее" if len(rules) > 4 else ""
                return (short(self.pupil, rules[:4]) or "не знаю") + more
            return f"Почему доверяет: {best(view[True][0])}.\nПочему не доверяет: {best(view[False][0])}."
        return "(этой фразы не понял)"


def ask(book=BOOK):
    """Разговор, который не пропадает: чему учили, лежит в тетради и утром проходится заново."""
    talk, past = Interview(run()[0]), book if book.exists() else FIRST_TALK
    log = [line for line in past.read_text(encoding="utf-8").splitlines() if line.strip()]
    for line in log:
        talk.hear(line)
    print("Сим помнит пять историй опыта №294401 и ваш прошлый разговор. Подтверждённые правила:")
    print(talk.hear("правила"))
    print("Спрашивай: «Бывает ли, что А доверяет Б, но А не помогает Б?», «правила», «догадки».")
    print("Ответ учителя: «бывает» или «не бывает». Выход: Ctrl+C или слово «всё».")
    try:
        while (text := input("> ").strip()).lower() not in ("всё", "все", "exit"):
            if not text:
                continue
            before = list(talk.pupil.examples), list(talk.pupil.rules), talk.turned, talk.pupil.asking
            print(talk.hear(text))
            if before != (talk.pupil.examples, talk.pupil.rules, talk.turned, talk.pupil.asking):
                log.append(text)
                atomic_write(book, "\n".join(log) + "\n")
    except (EOFError, KeyboardInterrupt):
        print()
    return 0


def main():
    if not word_forms.available():
        print("Нужен словарь: python3 -m pip install pymorphy3")
        return 1
    pupil, steps, table = run()
    print("СЛЕПОЙ ОПЫТ №294401. Когда «А доверяет Б»?\n")
    for step, story in zip(steps, STORIES):
        guess, _ = step["before"]
        right = "" if guess == "не знаю" else " — верно" if (guess == "да") == step["yes"] else " — ОШИБСЯ"
        print(f"История {step['number']}. {story[0]}. {story[1]}. Доверяет: {'да' if step['yes'] else 'нет'}.")
        print(f"   До ответа ждал: {guess}{right}")
        for rule, example in step["dead"]:
            print(f"   Отбросил: «{pupil.say(rule)}». Против: {example.question}, ответ «{'да' if example.yes else 'нет'}»")
        print(f"   Живы, почему доверяет: {short(pupil, step['alive_yes']) or 'нет'}")
        print(f"   Живы, почему не доверяет: {short(pupil, step['alive_no']) or 'нет'}\n")
    best, count = steps[-1]["alive_yes"][0]
    print(f"Вывод: {pupil.say(best)}. Примеров за: {count}, а мне нужно {ENOUGH}. Это предположение, а не знание.\n")
    print("Предсказания (все предположительные):")
    for helps, warns, answer, votes in table:
        print(f"   помогает: {'да ' if helps else 'нет'}  предупреждает: {'да ' if warns else 'нет'}  → {answer}"
              f"   потому что {short(pupil, votes)}")
    print("\nЧто заставило бы передумать: А помогает Б, А предупреждает Б, а А не доверяет Б. Бывает ли такое?")
    return 0


if __name__ == "__main__":
    sys.exit(ask() if sys.argv[1:] == ["ask"] else main())
