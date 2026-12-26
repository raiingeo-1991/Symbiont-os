"""Школа Сима, второй класс, урок 1: построй правило сам.

Опыт. Ядро этот файл не использует, память Сима не трогает.

В первом классе Сим выбирал из четырёх готовых видов правил. Здесь готовых видов НЕТ. Есть только кубики:

    1. ИМЕНА В БУКВЫ   «Иван отец Марка, Марк отец Олега» -> «А отец Б, Б отец В»;
    2. ЛИШНЕЕ ПРОЧЬ    что из сказанного нужно, а что рассказали к слову;
    3. САМОЕ ПРОСТОЕ   подходит ко всем «да», ни к одному «нет» и короче других;
    4. ПРОВЕРЬ МЕНЯ    «бывает ли, что…?» Если бывает, это новый пример против, и поиск идёт дальше.

«Складывается», «перевёртыш», «взаимно» и «дед — это отец отца» он находит одним и тем же способом.

«Не» он слышит, только если его сказали: «Денис не помогает Илье» — это факт, а молчание — не «нет».

Чего так найти нельзя: правил со счётом («у кого трое детей») и длиннее трёх условий.
Разные буквы — всегда разные люди.

    python3 -m experiments.school.class2_find_the_rule          # поговорить
    python3 -m experiments.school.class2_find_the_rule exam     # экзамен на случайно загаданных правилах
"""
from __future__ import annotations

import re
import sys
from collections import defaultdict, namedtuple
from itertools import combinations, permutations
from pathlib import Path

from core import word_forms
from core.utils import atomic_write
from experiments.school.lesson_seek_against import inside
from experiments.school.lesson_who_is_older import Lesson, words

ENOUGH = 3          # сколько разных примеров должно объяснить правило
LONGEST = 3         # условий в правиле
BOOK = Path(__file__).resolve().parents[2] / "data" / "school" / "class2.txt"
ARROW = re.compile(r"→|->|=>")
LETTERS = "АБВГД"

Said = namedtuple("Said", "who relation whom text")
Example = namedtuple("Example", "facts who relation whom yes question")
Rule = namedtuple("Rule", "relation yes body")          # body: ((слово, номер кто, номер кого), …); 0 и 1 — о ком вывод


class Reader(Lesson):
    """Читает и родство: «Иван отец Марка», «Кот враг мыши»."""

    def __init__(self):
        super().__init__()
        self.opposite, self.chains, self.one_way = {}, set(), set()

    @staticmethod
    def _is_relation(word):
        return Lesson._is_relation(word) or word_forms.is_noun(word) and not word_forms.is_name(word) \
            and bool(word_forms.lemmas(word))

    def read(self, text):
        """[Said, …] или пусто, если фраза непонятна. «Не помогает» — такое же слово, как «помогает»."""
        no = re.fullmatch(r"\s*(\S+)\s+не\s+(\S+)\s+(\S+?)\s*\.?\s*", str(text))
        if no:
            return [f._replace(relation=f"не {f.relation}", text=str(text).strip().rstrip("."))
                    for f in self.read(f"{no[1]} {no[2]} {no[3]}")]
        before = len(self.facts)
        if not self.learn(text):
            return []
        new, self.facts = self.facts[before:], self.facts[:before]
        return [Said(self.name(f.who), f.relation, self.name(f.whom), f.said) for f in new]


# ==================================================================== кубики

def canonical(body):
    """Одно и то же правило — одна и та же запись, как ни называй остальных."""
    others = sorted({v for _, a, b in body for v in (a, b)} - {0, 1})
    names = range(2, 2 + len(others))
    return min(tuple(sorted((rel, new.get(a, a), new.get(b, b)) for rel, a, b in body))
               for order in permutations(names) for new in [dict(zip(others, order))])


def generalize(facts, who, whom):
    """Имена в буквы."""
    number = {who: 0, whom: 1}
    for fact in facts:
        for name in (fact.who, fact.whom):
            number.setdefault(name, len(number))
    return canonical([(f.relation, number[f.who], number[f.whom]) for f in facts])


def connected(facts, who, whom):
    """Все кусочки держатся друг за друга, и оба, о ком вывод, среди них есть."""
    people = {name for f in facts for name in (f.who, f.whom)}
    if not {who, whom} <= people:
        return False
    reached, grew = {who}, True
    while grew:
        grew = False
        for f in facts:
            if (f.who in reached) != (f.whom in reached):
                reached |= {f.who, f.whom}
                grew = True
    return reached == people


def matches(body, index, known=None):
    """Все способы расставить людей вместо букв. index: слово -> {(кто, кого): откуда известно}."""
    known = known or {}
    if not body:
        yield known
        return
    # сначала то условие, где больше уже известных: так меньше перебирать
    step = max(body, key=lambda part: (part[1] in known) + (part[2] in known))
    rest = [part for part in body if part is not step]
    relation, a, b = step
    pairs = index.get(relation, {})
    if a in known and b in known:
        pairs = [(known[a], known[b])] if (known[a], known[b]) in pairs else []
    for who, whom in list(pairs):
        if known.get(a, who) != who or known.get(b, whom) != whom:
            continue
        new = {**known, a: who, b: whom}
        if len(set(new.values())) == len(new):
            yield from matches(rest, index, new)


def index_of(facts):
    index = defaultdict(dict)
    for fact in facts:
        index[fact.relation].setdefault((fact.who, fact.whom), fact)
    return index


def covers(rule, example):
    return next(matches(rule.body, index_of(example.facts), {0: example.who, 1: example.whom}), None) is not None


# ==================================================================== ученик

class Builder:
    def __init__(self, book=None):
        self.examples = []
        self.rules = []             # подтверждённые
        self.facts, self.denied = [], []
        self.names = {}
        self.asking = None          # (правило, пример из жизни)
        self.doubt = None           # пример, который спорит с подтверждённым правилом
        self.settled = set()        # спорные примеры, про которые владелец сказал: верно
        self.log = []               # чему учили, по порядку: этим и заполняется тетрадь
        self.book = Path(book) if book else None
        if self.book and self.book.exists():
            self._open()

    # ---------------------------------------------------------- искать

    def say(self, rule):
        def one(relation, a, b, no=False):
            return f"{LETTERS[a]} {'не ' if no else ''}{relation} {LETTERS[b]}"
        return f"если {' и '.join(one(*part) for part in rule.body)}, то {one(rule.relation, 0, 1, not rule.yes)}"

    def ideas(self, relation, yes):
        """[(сколько объясняет, правило, из какого примера и каких фраз)] — от лучшего к худшему."""
        same = [e for e in self.examples if e.relation == relation]
        for_it, against = [e for e in same if e.yes == yes], [e for e in same if e.yes != yes]
        known = [rule for rule in self.rules if rule.relation == relation and rule.yes == yes]
        left = [e for e in for_it if not any(covers(rule, e) for rule in known)]
        found = {}
        for example in left:
            for size in range(1, min(LONGEST, len(example.facts)) + 1):
                for part in combinations(example.facts, size):
                    if connected(part, example.who, example.whom):
                        rule = Rule(relation, yes, generalize(part, example.who, example.whom))
                        found.setdefault(rule, (example, part))
        good = [(sum(covers(rule, e) for e in left), rule, whence) for rule, whence in found.items()
                if not any(covers(rule, e) for e in against)]
        return sorted(good, key=lambda idea: (-idea[0], len(idea[1].body), idea[1].body))

    def _think(self, relation, yes):
        ideas = self.ideas(relation, yes)
        if not ideas:
            same = [e for e in self.examples if (e.relation, e.yes) == (relation, yes)]
            known = [r for r in self.rules if (r.relation, r.yes) == (relation, yes)]
            if known and all(any(covers(rule, e) for rule in known) for e in same):
                return f"Это я уже понимаю: {self.say(next(r for r in known if covers(r, same[-1])))}."
            return "Пока не вижу правила, которое объяснило бы эти примеры."
        count, rule, whence = ideas[0]
        if count < ENOUGH:
            return f"Может быть, {self.say(rule)}. Объясняет примеров: {count}, этого мало. Дай ещё."
        broken = self._against(rule)
        if broken:
            facts, no = broken
            self.examples.append(Example(tuple(facts), no.who, relation, no.whom, not yes, no.text))
            said = "; ".join(f"«{f.text}»" for f in facts)
            return f"Была догадка: {self.say(rule)}. Но сам нашёл, где она ломается: {said}, а «{no.text}».\n" \
                   f"{self._think(relation, yes)}"
        self.asking = (rule, whence)
        blank = self.untold(rule)
        note = "" if not blank else \
            f"Не знаю про {', '.join(f'«{e.question}»' for e, _ in blank)}: там не сказали, «{'», «'.join(blank[0][1])}» ли.\n"
        return f"Придумал правило: {self.say(rule)}.\nОбъясняет примеров: {count}. {note}Проверь меня. {self._question()}"

    def _question(self):
        rule, (example, part) = self.asking
        known = ", ".join(inside(f.text) for f in part)
        who, relation, whom = example.question.split()
        end = f"а {inside(who)} не {relation} {whom}" if rule.yes else f"и при этом {inside(example.question)}"
        return f"Бывает ли, что {known}, {end}? (бывает / не бывает)"

    def _index(self):
        """Всё сказанное, и «да», и «не»."""
        return index_of([*self.facts, *(no._replace(relation=f"не {no.relation}") for no in self.denied)])

    def _against(self, rule):
        """Возражение из того, что Симу уже рассказывали."""
        index = self._index()
        for no in self.denied if rule.yes else self.facts:
            if no.relation == rule.relation:
                found = next(matches(rule.body, index, {0: no.who, 1: no.whom}), None)
                if found:
                    return [index[rel][found[a], found[b]] for rel, a, b in rule.body], no
        return None

    # ---------------------------------------------------------- учиться

    def example(self, text):
        parts = ARROW.split(text)
        asked = re.fullmatch(r"\s*(.+?)\?\s*(да|нет)[\s.!]*", parts[-1], re.IGNORECASE)
        if len(parts) != 2 or not asked:
            return "Пример пишется так: Иван отец Марка, Марк отец Олега → Иван дед Олега? да"
        reader = Reader()
        facts = [reader.read(piece) for piece in re.split(r"[,;.]", parts[0]) if piece.strip()]
        question = reader.read(asked[1])
        if not facts or not all(facts) or len(question) != 1 or len(asked[1].split()) != 3:
            return "Этот пример я не смог прочитать."
        facts, question = tuple(f for some in facts for f in some), question[0]
        if len(facts) > 8:
            return "Слишком длинный пример, мне столько не удержать. До восьми фраз."
        new = Example(facts, question.who, question.relation, question.whom, asked[2].lower() == "да", asked[1].strip())
        if any(e[:5] == new[:5] for e in self.examples):
            return "Такой пример уже был."
        if any(self._same_case(e, new) and e.yes != new.yes for e in self.examples):
            return "Такой пример уже был, но с другим ответом. Не буду гадать, оставлю первый."
        self.asking = None
        hoped = next(iter(self.ideas(new.relation, not new.yes)), None)      # во что верил до этого примера
        self.examples.append(new)
        self._note(text)
        broken = [rule for rule in self.rules if rule.relation == new.relation and rule.yes != new.yes and covers(rule, new)]
        if broken:
            self.doubt = new
            return f"Странно, это спорит с правилом: {self.say(broken[0])}. Пример точно верный? (да / нет)"
        if self._no_trait(new):
            return self._no_trait(new)
        if hoped and hoped[0] > 1 and covers(hoped[1], new):
            return (f"Передумал. Верил, что {self.say(hoped[1])}: подходило примеров {hoped[0]}. "
                    f"А «{new.question}» — против.\n{self._think(new.relation, not new.yes)}")
        said = self._think(new.relation, new.yes)
        if not self.asking and not new.yes:     # пример «нет» мог прояснить и то, почему бывает «да»
            other = self._think(new.relation, True)
            if self.asking:
                return f"{said}\n{other}"
        return said

    def untold(self, rule):
        """Случаи «да», которые правило не объясняет только потому, что о чём-то не сказали: [(пример, слова)]."""
        found = []
        if any({a, b} != {0, 1} for _, a, b in rule.body):
            return found
        for e in self.examples:
            if e.relation == rule.relation and e.yes == rule.yes and not covers(rule, e):
                told = {f[:3] for f in e.facts}
                who = (e.who, e.whom)
                missing = [rel for rel, a, b in rule.body if (who[a], rel, who[b]) not in told]
                opposite = [rel[3:] if rel.startswith("не ") else f"не {rel}" for rel in missing]
                if not any((who[a], no, who[b]) in told for (_, a, b) in rule.body for no in opposite):
                    found.append((e, missing))
        return found

    def twins(self, example):
        """Случаи, которые выглядят точно так же, а ответ у них другой."""
        def look(e):
            return generalize(e.facts, e.who, e.whom)
        if len({name for f in example.facts for name in (f.who, f.whom)}) > 6:
            return []
        return [e for e in self.examples if e.relation == example.relation and e.yes != example.yes
                and len(e.facts) == len(example.facts) and look(e) == look(example)]

    def _no_trait(self, example):
        """Одинаковые на вид, а ответы разные: сколько примеров ни дай, из этих черт правила не построить."""
        twins = self.twins(example)
        if not twins:
            return ""
        return (f"Не понимаю: «{example.question}» и «{twins[0].question}» для меня выглядят одинаково, а ответы разные. "
                "Ещё такие же примеры не помогут. Мне не хватает черты: чем эти случаи отличаются? Или это описка?")

    @staticmethod
    def _same_case(one, other):
        return ({f[:3] for f in one.facts}, *one[1:4]) == ({f[:3] for f in other.facts}, *other[1:4])

    def answer(self, yes):
        """Ответ владельца. yes: «бывает» на вопрос о правиле или «да» на вопрос о странном примере."""
        if self.doubt:
            example, self.doubt = self.doubt, None
            self._note("да" if yes else "нет")
            if not yes:
                self.examples.remove(example)
                return "Хорошо, тот пример забыл. Правило остаётся."
            wrong = [r for r in self.rules if r.relation == example.relation and r.yes != example.yes and covers(r, example)]
            self.rules = [rule for rule in self.rules if rule not in wrong]
            return f"Тогда правило было неверным, вычёркиваю его. Подумаю ещё.\n{self._think(example.relation, not example.yes)}"
        if not self.asking:
            return "Я сейчас ни о чём не спрашивал."
        (rule, (example, part)), self.asking = self.asking, None
        self._note(f"{'бывает' if yes else 'не бывает'} | {self.say(rule)}")
        if not yes:
            self.rules.append(rule)
            return f"Понял: {self.say(rule)}."
        self.examples.append(Example(part, example.who, example.relation, example.whom, not rule.yes, example.question))
        return f"Значит, этого мало. Ищу дальше.\n{self._think(rule.relation, rule.yes)}"

    # ---------------------------------------------------------- показать ход мысли

    def hypotheses(self, relation):
        """{да/нет: (живые, отброшенные)}. Живая: (правило, сколько объясняет). Отброшенная: (правило, пример против)."""
        result = {}
        for yes in (True, False):
            same = [e for e in self.examples if e.relation == relation]
            seen = []
            for e in same:
                if e.yes == yes:
                    for size in range(1, min(LONGEST, len(e.facts)) + 1):
                        for part in combinations(e.facts, size):
                            if connected(part, e.who, e.whom):
                                rule = Rule(relation, yes, generalize(part, e.who, e.whom))
                                if rule not in seen:
                                    seen.append(rule)
            alive, dead = [], []
            for rule in seen:
                no = next((e for e in same if e.yes != yes and covers(rule, e)), None)
                if no:
                    dead.append((rule, no))
                else:
                    alive.append((rule, sum(covers(rule, e) for e in same if e.yes == yes)))
            result[yes] = (sorted(alive, key=lambda one: (-one[1], len(one[0].body))), dead)
        return result

    def expects(self, facts, who, relation, whom):
        """Что сказали бы о новом случае ещё живые догадки: {да/нет: [(правило, сколько примеров за него)]}."""
        case = Example(tuple(facts), who, relation, whom, None, "")
        return {yes: [one for one in alive if covers(one[0], case)]
                for yes, (alive, _) in self.hypotheses(relation).items()}

    # ---------------------------------------------------------- отвечать

    def world(self):
        """Всё, что следует из сказанного: {(кто, слово, кого, да/нет): (правило, из чего)}. Правила опираются друг на друга."""
        index, proof, grew = self._index(), {}, True
        while grew:
            grew = False
            for rule in self.rules:
                for found in list(matches(rule.body, index)):
                    key = (found[0], rule.relation, found[1], rule.yes)
                    if key in proof or rule.yes and (found[0], found[1]) in index.get(rule.relation, {}):
                        continue
                    proof[key] = (rule, [(found[a], rel, found[b]) for rel, a, b in rule.body])
                    index[rule.relation if rule.yes else f"не {rule.relation}"][found[0], found[1]] = None
                    grew = True
        return index, proof

    def _why(self, key, proof):
        """Фразы владельца и правила, из которых это следует."""
        said, rules, queue = [], [], [key]
        while queue:
            now = queue.pop(0)
            fact = next((f for f in (self.facts if now[3] else self.denied) if f[:3] == now[:3]), None)
            if fact:
                said.append(f"«{fact.text}»")
            elif now in proof:
                rule, parts = proof[now]
                rules.append(self.say(rule))
                queue += [(a, rel.removeprefix("не "), b, not rel.startswith("не ")) for a, rel, b in parts]
        said, rules = list(dict.fromkeys(said)), list(dict.fromkeys(rules))
        return f"Ты говорил: {'; '.join(said)}." + (f" А ещё я знаю: {'; '.join(rules)}." if rules else "")

    def ask(self, question):
        w = [word for word in words(question) if word != "чем"]
        if len(w) != 3 or "не" in w:
            return "Такой вопрос я ещё не проходил."
        reader = Reader()
        reader.names = dict(self.names)
        index, proof = self.world()
        if w[0] in ("кто", "что", "кого", "чего"):
            other, turn = reader.name(w[2]), w[0] in ("кого", "чего")
            pairs = [(a, b) for a, b in index.get(w[1], {}) if (a if turn else b) == other]
            if not pairs:
                return "Не знаю: из того, что ты говорил, это не следует."
            why = " ".join(self._why((a, w[1], b, True), proof) for a, b in pairs)
            return f"{', '.join(self.show(b if turn else a) for a, b in pairs)}. {why}"
        first, second = reader.sides(*w)
        key = (reader.name(first), w[1], reader.name(second))
        yes = (key[0], key[2]) in index.get(w[1], {})
        no = (*key, False) in proof or any(f[:3] == key for f in self.denied)
        if yes and no:
            return f"Не знаю: одно спорит с другим. {self._why((*key, True), proof)} {self._why((*key, False), proof)}"
        if yes or no:
            return f"{'Да' if yes else 'Нет'}. {self._why((*key, yes), proof)}"
        return "Не знаю: из того, что ты говорил, это не следует."

    def show(self, name):
        return self.names.get(name, name).capitalize()

    # ---------------------------------------------------------- слушать

    def fact(self, text):
        reader = Reader()
        reader.names = dict(self.names)
        new = reader.read(text)
        if not new:
            return "Таких фраз я ещё не проходил."
        self.names.update({k: v for k, v in reader.names.items() if k == reader.name(k)})
        for fact in new:
            if fact.relation.startswith("не "):
                self.denied.append(fact._replace(relation=fact.relation[3:]))
            else:
                self.facts.append(fact)
        return "Понял."

    def hear(self, text):
        low = " ".join(words(text))
        if ARROW.search(text):
            return self.example(text)
        if low in ("бывает", "да бывает", "не бывает", "нет не бывает", "да", "нет"):
            return self.answer(low in ("бывает", "да бывает", "да"))
        if low == "что ты понял":
            return "\n".join(f"• {self.say(rule)}" for rule in self.rules) or "Пока ничего. Покажи примеры."
        if "?" in text:
            return self.ask(text)
        return self.fact(text)

    # ---------------------------------------------------------- тетрадь: чему учили, по порядку

    def _note(self, line):
        self.log.append(line.strip())
        if self.book:
            atomic_write(self.book, "# Второй класс: чему Сима учили. Строку можно удалить или поставить перед ней #.\n"
                         + "\n".join(self.log) + "\n")

    def _open(self):
        lines, book, self.book = self.book.read_bytes().decode("utf-8", errors="replace").split("\n"), self.book, None
        for line in lines:
            said, _, about = line.partition(" | ")
            if not said.strip() or said.startswith("#"):
                continue
            if ARROW.search(said):
                self.example(said)
            elif about and self.asking and self.say(self.asking[0]) == about.strip():      # тот ли это вопрос?
                self.answer(said == "бывает")
            elif self.doubt and said in ("да", "нет"):
                self.answer(said == "да")
        self.asking = self.doubt = None
        self.book = book


def talk():
    pupil = Builder(BOOK)
    print("Второй класс. Покажи примеры, а правило я поищу сам:")
    print("    Иван отец Марка, Марк отец Олега → Иван дед Олега? да")
    if pupil.rules:
        print(f"Помню из тетради:\n{pupil.hear('что ты понял?')}")
    print("Пустая строка — выход.")
    try:
        while text := input("> ").strip():
            print(pupil.hear(text))
    except (EOFError, KeyboardInterrupt):
        print()


if __name__ == "__main__":
    if sys.argv[1:] == ["exam"]:
        from experiments.school.class2_exam import main
        sys.exit(main())
    talk()
