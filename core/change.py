"""Новое важнее старого: что владелец позже сказал о том же самом.

«Гараж сдаю Михаилу», а через две недели «Михаил съехал, гараж теперь у Семёна». Обе записи
верны, каждая в свой день, и память не меняется (Закон, статья 5). Но на вопрос «кому сдаю
гараж?» отвечает новая, а старая называется прошлым.

Важно не само слово «теперь» или «продал», а к чему оно относится: «Аркадий продал дачу»
ничего не говорит о пиле, которую ему одолжили. Поэтому для каждого слова перемены
смотрим, что именно кончилось или сменилось и об этом ли был вопрос.

    REPLACED — речь о том же, и ясно, что стало иначе: новое идёт первым;
    LATER    — о том же говорили позже, но отменяет ли это старое, не ясно: старое остаётся
               ответом, новое называется рядом. Решает владелец или модель.

Лучше промолчать, чем объявить прошлым то, что ещё верно. Проверяется это на полигоне:
python3 -m pgi.sandbox.changes. Здесь ничего не хранится: всё выводится из текста и дат
записей. Без pymorphy3 модуль молчит.
"""
from __future__ import annotations

import re

from core import talk, word_forms

REPLACED, LATER = "replaced", "later"


def _words(text):
    return frozenset(text.split())


# ------------------------------------------------------------------ чем кончается прежнее

# Кончилось то, на что направлен глагол: «отменил магний», «бросил бегать».
ENDS = _words("""закрыть отменить бросить прекратить закончить перестать продать отдать вернуть подарить
    выбросить выкинуть убрать сдать забрать выгнать уволить снять потерять сломать разобрать отключить
    выключить погасить списать удалить запретить отклонить зарубить раздать""")
# Кончилось само подлежащее: «поездка сорвалась», «Михаил съехал».
FADES = _words("""закрыться закончиться кончиться отмениться сорваться отпасть сломаться потеряться пропасть
    съехать выехать выселиться прекратиться расстроиться""")
# Кончилось то, что связывало: с человеком или с желанием. Рядом назван прежний ответ.
PARTS = _words("""разбежаться расстаться развестись поссориться передумать раздумать расхотеть отказаться
    разлюбить""")
# Ушёл, и важно, откуда: «из аптеки», «с Билайна».
LEAVES = _words("уйти уехать уволиться выйти выписаться отчислиться")
# С отрицанием — не удалось, о чём бы ни шла речь: «с Карелией не вышло».
FAILED = _words("выйти получиться получаться сложиться срастись состояться")

# ------------------------------------------------------------------ чем оно сменяется

# Сменилось то, на что направлен глагол: «аптечку переложил».
MOVES = _words("""перенести сдвинуть отложить переложить переставить передвинуть перевесить переписать перевести
    поменять сменить заменить изменить сбросить снизить поднять повысить переименовать перекрасить
    переоформить передать""")
# Сменилось у самого подлежащего: «тёща переехала».
SHIFTS = _words("переехать перебраться перейти устроиться перевестись пересесть")
NOW = _words("теперь сейчас отныне вместо уже")
STAY = _words("быть стоять лежать находиться жить висеть храниться сидеть валяться")
LEFT = _words("остаться стать набраться")          # «осталось шесть»

# (что было, чем это кончается). Из формы глаголов этого не вывести, поэтому список.
OPPOSITE = tuple((_words(state), _words(end)) for state, end in (
    ("болеть заболеть простудиться болезнь", "выздороветь поправиться вылечиться пройти зажить"),
    ("лежать больница госпиталь", "выписать выписаться"),       # но «окулист выписал капли» — о другом
    ("сломаться сломать работать барахлить течь", "починить отремонтировать заработать исправить"),
    ("работать служить трудиться", "уволиться уволить сократить"),
    ("жить снимать сдавать", "съехать выехать выселиться выселить"),
    ("должный долг занять одолжить", "вернуть отдать рассчитаться расплатиться"),
    ("дружить встречаться гулять", "поссориться расстаться разбежаться"),
    ("замужем женатый муж жена", "развестись разойтись"),
    ("ссориться поссориться ссора", "помириться"),
    ("искать потерять потеряться пропасть", "найти найтись отыскаться"),
    ("бояться пугаться", "привыкнуть"),
    ("продавать", "продать"), ("строить", "построить достроить"), ("чинить", "починить"),
    ("ждать", "дождаться"),
))

# ------------------------------------------------------------------ слова, которые о предмете не говорят

# Одно действие, хотя корни разные: «ходит в ясли» — «пошёл в садик».
SAME_ACTION = tuple(map(_words, ("идти ходить пойти", "ехать ездить поехать", "брать взять", "класть положить",
                                 "говорить сказать", "ложиться лечь", "садиться сесть", "ловить поймать")))
WISHES = _words("хотеть мечтать собираться планировать думать решить намереваться")
AWAY = _words("из от с со")
OWN = _words("свой себя")
ABSENT = _words("нет нету")
PLAIN = _words("новый старый другой последний первый каждый весь целый сам самый большой маленький")
MONEY = _words("рубль доллар евро копейка")
CLOCK = _words("час минута число") | talk.MONTHS
HOMEWARD = _words("домой туда сюда")
SAME_PREPOSITION = {"во": "в", "со": "с", "ко": "к", "обо": "о", "об": "о", "ото": "от", "изо": "из"}
MEASURES = talk.DAYS | talk.MONTHS | _words("""рубль копейка доллар евро процент килограмм грамм литр метр
    сантиметр километр градус штука утро вечер день ночь неделя месяц год час минута весна лето осень зима
    число""")
WHO = _words("кто кого кому кем ком")
# О том, что было или как называется, спрашивают «навсегда»: позднее событие этого не меняет.
LASTING = _words("зовут звать какой какая какое какие какого какую каком какому каким")


class Phrase:
    """Слова фразы: начальные формы, предметы, признаки, действия, части предложения."""

    def __init__(self, text):
        # «Тариф подорожал, | за телефон теперь шестьсот»: у каждой части своё действие.
        parts = [talk.words_of(part) for part in re.split(r"[,.;:!—]", str(text or ""))]
        self.words = [word for part in parts for word in part]
        self.part = [number for number, part in enumerate(parts) for _ in part]
        self.tags = [word_forms.best_tag(word) for word in self.words]
        self.pos = ["VERB" if word == "плачу" else str(tag.POS) for word, tag in zip(self.words, self.tags)]    # плачу за телефон, а не «плач»
        # «Перешли» — это и «перейти», и «переслать»: годится любой возможный разбор.
        self.lemmas = [word_forms.lemmas(word) or frozenset((word_forms.lemma(word),)) for word in self.words]
        # Незнакомое слово может оказаться опечаткой в глаголе: «Костя теперь хоидт в спортзал».
        self.unknown = {i for i, word in enumerate(self.words)
                        if not word.isdigit() and self.pos[i] != "PREP" and not word_forms.lemmas(word)}
        # «Девять тысяч» и «сорок тысяч», «в среду» и «по средам» — не один предмет разговора.
        named = [i for i, pos in enumerate(self.pos)
                 if pos in ("NOUN", "ADJF") and word_forms.weight(self.words[i]) > 0 and self.words[i] not in talk.PLACES
                 and not word_forms.is_count(self.words[i])
                 and word_forms.lemma(self.words[i]) not in word_forms.GENERIC | MEASURES | PLAIN]
        # «Участковым теперь Назаров», «занимаюсь английским»: признак здесь вместо предмета.
        self.nouns = [i for i in named
                      if self.pos[i] == "NOUN" or self.pos[i + 1:i + 2] not in (["NOUN"], ["ADJF"])]
        self.signs = [i for i in named if i not in self.nouns]
        self.verbs = [i for i, pos in enumerate(self.pos) if pos in ("VERB", "INFN", "PRTS", "ADJS")
                      and word_forms.lemma(self.words[i]) not in word_forms.GENERIC]

    def verb_in(self, place, lemmas):
        return bool(self.lemmas[place] & lemmas)

    def can_be(self, place, case):
        return case in word_forms.cases(self.words[place])

    def says(self, words):
        return bool(words & set(self.words))

    def denied(self, place):
        return place > 0 and self.words[place - 1] == "не"

    def preposition(self, place):
        """Предлог перед словом: «за прицеп», «к новому экзамену». Пусто, если его нет."""
        for i in range(place - 1, max(-1, place - 3), -1):
            if self.pos[i] == "PREP":
                return SAME_PREPOSITION.get(self.words[i], self.words[i])
            if self.pos[i] not in ("ADJF", "NUMR") or self.part[i] != self.part[place]:
                break
        return ""

    def heads_to(self, place):
        """Это «куда», а не «где»: «в сейф», «к соседу», «домой»."""
        before, cases = self.preposition(place), word_forms.cases(self.words[place])
        if word_forms.lemma(self.words[place]) in talk.DAYS | talk.MONTHS | talk.MOMENTS:
            return False                # «к празднику» — это когда
        return before == "к" or self.words[place] in HOMEWARD or (
            before in ("в", "на", "за", "под") and "accs" in cases and not cases & {"loct", "ablt"})

    def is_count(self, place):
        return self.words[place].isdigit() or bool(word_forms.is_count(self.words[place]))

    def unit(self, place):
        """Чего столько: «девять кило» → «кило», «сорок мест» → «место». Пусто, если не сказано."""
        for i in range(place + 1, len(self.words)):
            if self.part[i] != self.part[place] or not (self.is_count(i) or self.pos[i] == "NOUN"):
                break
            if not self.is_count(i):
                return word_forms.lemma(self.words[i])
        return ""


class _Pair:
    """Новая фраза рядом с вопросом и прежним ответом."""

    def __init__(self, question, old, new, same):
        self.question, self.old, self.new, self.same = question, old, new, same
        self.kind, _ = talk.wanted(" ".join(question.words))
        asked = question.nouns + question.signs
        rest = [j for j in old.nouns + old.signs
                if not any(same(question.words[i], old.words[j]) for i in asked)]
        # about — то, о чём вопрос; before — то, что было ответом: «Михаил», «Карелия».
        self.about = self._shared(new.nouns, question, asked)
        self.before = [i for i in self._shared(new.nouns + new.signs, old, rest) if i not in self.about]
        self.known = {*self.about, *self.before}
        self.strangers = [i for i in new.nouns if i not in self.known and new.can_be(i, "nomn")
                          and word_forms.is_person(new.words[i])]

    def _shared(self, places, other, others):
        return [i for i in places if any(self.same(other.words[j], self.new.words[i]) for j in others)]

    def head(self):
        """Слова новой записи о главном предмете вопроса: «билет» в «сколько стоит билет на концерт?»."""
        asked = self.question
        main = [i for i in asked.nouns if not asked.preposition(i)] or asked.nouns
        return [i for i in self.about if self.same(asked.words[main[0]], self.new.words[i]) and not self.is_place(i)]

    @property
    def vague(self):
        """Новая фраза, может быть, о другом: спросили про часы деда, а сказано просто «часы»."""
        asked = self.question
        for i in asked.nouns:
            # Слово, которое уточняет предыдущее: «часы деда», «лампы для птичника», «ключ от дачи».
            before = [j for j in asked.nouns if j < i and all(asked.pos[k] in ("PREP", "ADJF") for k in range(j + 1, i))]
            if before and not (asked.can_be(i, "nomn") and not asked.preposition(i)) and not self.before and not any(
                    self.same(asked.words[i], self.new.words[j]) for j in self.about):
                return True
        return False

    @property
    def other_person(self):
        """Спросили о Нине, а здесь о Давиде: «у Давида день рождения 2 ноября»."""
        person = lambda word: word_forms.is_name(word) or word_forms.is_person(word)
        asked = [self.question.words[i] for i in self.question.nouns if person(self.question.words[i])]
        said = [self.new.words[i] for i in self.new.nouns if person(self.new.words[i])]
        return bool(asked and said) and not self.before and not any(self.same(a, b) for a in asked for b in said)

    @property
    def apart(self):
        """Прежняя запись вообще о другом: общих слов нет ни с вопросом, ни с новой фразой."""
        spoken = lambda phrase: [phrase.words[i] for i in phrase.nouns + phrase.signs + phrase.verbs]
        return not any(self.same(word, old) for old in spoken(self.old)
                       for word in spoken(self.question) + spoken(self.new))

    @property
    def foreign(self):
        """«Аркадий продал свою дачу», «Ефим закончил ремонт у себя»: слова те же, а речь о чужом."""
        return bool(self.strangers) and any(lemmas & OWN for lemmas in self.new.lemmas)

    def verb_known(self, place):
        """Это действие уже было в вопросе или в прежней записи."""
        said = [(phrase, j) for phrase in (self.question, self.old) for j in phrase.verbs]
        if self.new.verb_in(place, WISHES) and any(phrase.verb_in(j, WISHES) for phrase, j in said):
            return True         # «хочет стать лётчиком» и «мечтает быть поваром»
        twins = [group for group in SAME_ACTION if self.new.verb_in(place, group)]
        return any(self.same(phrase.words[j], self.new.words[place])
                   or any(phrase.verb_in(j, group) for group in twins) for phrase, j in said)

    def rests(self, part, fresh=()):
        """В этой части — то же действие или просто «лежит», «стоит», «у Семёна», и всё понятно."""
        new = self.new
        return all(self.verb_known(i) or new.verb_in(i, STAY) for i in new.verbs if new.part[i] == part) and not any(
            new.part[i] == part and i not in fresh and i not in self.known for i in new.unknown)

    def patients(self, verb):
        """(предметы, действия), на которые направлен глагол."""
        new, part = self.new, self.new.part[verb]
        nouns = [i for i in new.nouns if new.part[i] == part and new.can_be(i, "accs") and not new.preposition(i) and not self.is_actor(i)]
        # «Собаку» — точно дополнение, а «стол» может оказаться и подлежащим.
        sure = [i for i in nouns if not new.can_be(i, "nomn")]
        return sure or nouns, [i for i in new.verbs if new.pos[i] == "INFN" and i != verb and new.part[i] == part]

    def near(self, verb):
        """Знакомые слова рядом с глаголом: «Михаил съехал». В чужой части рассказа они ни при чём: «выбирал подарок
        для Нины, скотч кончился». Но «гараж… ну всё, продал» — о гараже: своего предмета у глагола нет."""
        new, part = self.new, self.new.part[verb]
        here = [i for i in self.known if new.part[i] == part]
        own = any(new.part[i] == part and i != verb and (new.pos[i] == "NOUN" or new.is_count(i)) for i in range(len(new.words)))
        return here or ([] if own else [i for i in self.known if new.part[i] == part - 1])

    def touches(self, verb):
        """Глагол относится к тому, о чём речь, а не к постороннему предмету."""
        nouns, actions = self.patients(verb)
        if actions:             # «картошку закончили копать»: кончилась работа, а не картошка
            return any(self.verb_known(i) for i in actions)
        if nouns:
            return any(i in self.known for i in nouns)
        # Предмет не назван: «Семён сбросил за прицеп до …». «Печка в машине дует холодным, отдал 133» — не о машине.
        return any(not self.is_place(i) and not self.is_actor(i) for i in self.near(verb))

    def is_actor(self, place):
        """«Степан потерял …»: Степан здесь тот, кто потерял, а не то, что пропало."""
        word = self.new.words[place]
        return self.new.can_be(place, "nomn") and not self.new.preposition(place) and (word_forms.is_person(word) or word_forms.is_name(word))

    def is_place(self, place):
        """Слово только называет место: «в машине», «под телевизором»."""
        new = self.new
        return new.preposition(place) in ("в", "на", "под", "над", "перед", "за", "у", "возле", "около") and not new.heads_to(place)


def _ended(pair):
    """Прежнего больше нет."""
    new = pair.new
    for i in new.verbs:
        near = pair.near(i)
        if new.denied(i):
            if (pair.verb_known(i) or new.verb_in(i, FAILED)) and near:
                return True             # «гараж больше не сдаю», «с Карелией не вышло»
            if any(new.part[j] == new.part[i] and not new.can_be(j, "nomn") and not pair.is_place(j)
                   and (pair.kind != "место" or new.heads_to(j)) for j in pair.before):
                return True             # «к Косте не едем», но не «машину решили не продавать», если в ней изолента
            continue
        if "futr" in new.tags[i]:
            continue                    # «гараж продам весной»: ещё не продал
        if new.pos[i] == "INFN" and not any(new.part[j] == new.part[i] and "past" in new.tags[j] and not new.denied(j) for j in new.verbs):
            continue                    # «бросить не могу», «чем потерять всю птицу»
        # «Убрал в холодильник» — переложил, а не избавился.
        put = "убрать" in new.lemmas[i] and any(map(new.heads_to, range(len(new.words))))
        alien = any(new.part[j] == new.part[i] for j in pair.strangers) and not any(j in pair.about for j in near)
        if new.verb_in(i, ENDS) and not put and not alien and pair.touches(i):
            return True                 # но «Марек потерял телефон» — не тот, в котором записан пароль
        if new.verb_in(i, FADES) and any(new.can_be(j, "nomn") and not new.preposition(j) for j in near):
            return True
        if new.verb_in(i, PARTS) and any(j in near and not pair.is_place(j) for j in pair.before):
            return True
        if new.verb_in(i, LEAVES | SHIFTS) and any(new.words[j - 1] in AWAY and new.can_be(j, "gent") for j in pair.before if j and j in near):
            return True
    absent = {new.part[i] for i, word in enumerate(new.words) if word in ABSENT
              or new.denied(i) and "быть" in new.lemmas[i] and "past" in new.tags[i]}
    if any(new.denied(i) or new.part[i] in absent and not pair.is_place(i) for i in pair.before):
        return True                     # «не Гусева, а Лапина», «зелёных обоев нет», «зелёных не было»
    # «Мотоцикл покупать не буду»: отрицание стоит у «буду», а речь о действии рядом.
    will_not = any(new.denied(i) and "быть" in new.lemmas[i] and "futr" in new.tags[i] for i in range(len(new.words)))
    return will_not and (bool(pair.known) or any(pair.verb_known(i) for i in new.verbs))


def _activity_ended(pair):
    """Предметов общих нет, но кончилось само занятие, и не чужое: «бросил бегать», «уже не курю»."""
    new = pair.new
    if any(new.denied(i) and pair.verb_known(i) and new.pos[i] in ("VERB", "INFN") and "стать" not in new.lemmas[i]
           and not any(new.is_count(j) and new.part[j] == new.part[i] for j in range(len(new.words))) for i in new.verbs):
        return not new.nouns
    return not pair.strangers and any(
        new.verb_in(i, ENDS) and any(pair.verb_known(j) for j in pair.patients(i)[1]) for i in new.verbs)


def _opposite(pair):
    """Болел — выздоровел, должен — вернул, дружили — поссорились."""
    was = frozenset().union(*pair.question.lemmas, *pair.old.lemmas)
    for states, ends in OPPOSITE:
        for i in pair.new.verbs:
            if was & states and pair.near(i) and pair.new.verb_in(i, ends) and "futr" not in pair.new.tags[i]:
                nouns, _ = pair.patients(i)
                # «Костя вернул долг» при «должен пять тысяч»: долг — то самое, о чём речь.
                if not nouns or any(j in pair.known or pair.new.verb_in(j, states) for j in nouns):
                    return True
    return False


def _moved(pair, kind, fresh):
    """Вместо прежнего названо новое. Есть ли в записи то, чего ждёт вопрос, проверено раньше."""
    new = pair.new
    for i in new.verbs:
        if new.verb_in(i, MOVES) and pair.touches(i):
            return True
        if new.verb_in(i, SHIFTS) and any(new.can_be(j, "nomn") for j in pair.about):
            return True
        if kind == "число" and new.verb_in(i, LEFT):
            return True
        if "стать" in new.lemmas[i] and any(pair.verb_known(j) for j in new.verbs if j != i):
            return True
        # «Паспорт убрал в сейф»: предмет и направление. Человека увезли — это ещё не переезд.
        if kind == "место" and "past" in new.tags[i] and "tran" in new.tags[i] and any(
                new.heads_to(j) for j in range(len(new.words)) if new.part[j] == new.part[i]) and any(
                j in pair.about and not word_forms.is_person(new.words[j]) for j in pair.patients(i)[0]):
            return True
    for now in (i for i, word in enumerate(new.words) if word in NOW):
        # «Костя теперь ездит в Калугу» — не про то, где он живёт: действие другое.
        if pair.rests(new.part[now], fresh):
            return True
    return any(lemmas & {"новый", "другой"} and i + 1 in pair.about for i, lemmas in enumerate(new.lemmas))


def _begun(pair):
    """Раньше было «не», теперь без него: «дверь не закрывается» — «дверь закрывается»."""
    old, new = pair.old, pair.new
    return bool(pair.about) and any(
        old.denied(k) and any(pair.same(old.words[k], new.words[i]) and not new.denied(i) for i in new.verbs)
        for k in old.verbs)


def _fresh(pair, same_word):
    """Номера слов новой записи, которые отвечают на вопрос и не повторяют прежний ответ."""
    question, old, new = pair.question, pair.old, pair.new

    def repeats(word):
        if word.isdigit() or word_forms.is_count(word):         # «пять» и «пятнадцать» — разное
            return any(word_forms.lemma(o) == word_forms.lemma(word) for o in old.words)
        if word_forms.lemma(word) in talk.MOMENTS:              # «раз в два дня» и «каждый день» — тоже
            return how_often(new, word) & how_often(old, word)
        return word in talk.PERSONS or any(same_word(o, word) for o in old.words)

    def how_often(phrase, word):
        return {word_forms.lemma(phrase.words[i - 1]) if i else "" for i, other in enumerate(phrase.words)
                if word_forms.lemma(other) == word_forms.lemma(word)}

    places = talk.found(" ".join(question.words), " ".join(new.words),
                        lambda asked, word: same_word(asked, word) or repeats(word), pronouns=False)
    kind = pair.kind
    counts = [i for i in range(len(old.words)) if old.is_count(i)]
    out = []
    for i in places:
        if kind == "кто":
            # «На кого оформлен?» — «на маму», а не «обсуждал с Вадимом».
            who = next((j for j, word in enumerate(question.words) if word in WHO), None)
            if who is None or question.preposition(who) != new.preposition(i):
                continue
        elif new.is_count(i):
            # «Девять кило» и «двенадцать лет», «два раза» и «в два часа» — о разном.
            unit, units = new.unit(i), {old.unit(j) for j in counts}
            if unit and unit not in units and unit not in (CLOCK if kind == "время" else MONEY):
                continue
            if kind == "число" and not unit and new.preposition(i) in ("в", "к", "с"):
                continue
            if kind == "предмет" and new.preposition(i) != "до" and new.preposition(i) not in {
                    old.preposition(j) for j in counts}:
                continue
        elif kind == "предмет" and new.pos[i] != "ADJF":
            continue
        out.append(i)
    return out


def _again(pair, fresh):
    """О том же сказано заново и иначе: «встаю в семь», «за участок просим восемьсот».

    REPLACED — то же действие или «лежит», «стоит», «у него», а место, время или число другие.
    LATER — предмет тот же, а действие другое: связано ли это с вопросом, не ясно.
    """
    new, best = pair.new, None
    head = pair.head()
    if pair.question.nouns and not head:
        return None
    alive = any(word_forms.is_person(new.words[i]) or word_forms.is_name(new.words[i]) for i in head)
    if set(pair.strangers) - set(fresh):
        return None
    for i in fresh:
        clause = [j for j in range(len(new.words)) if new.part[j] == new.part[i]]
        verbs = [j for j in new.verbs if j in clause]
        acts = any(pair.verb_known(j) for j in verbs)
        near = any(j in clause for j in head)
        # «…, теперь Алевтина», «…, лежат на тумбочке»: другого предмета здесь нет, речь о том же.
        rests = pair.rests(new.part[i], fresh)
        alone = bool(head) and rests and not any(
            j in clause and j not in pair.known and j not in fresh for j in new.nouns)
        if not (acts or near or alone):
            continue
        # «Подорожал до трёх», «вырос до ста»: число сменилось.
        grew = new.is_count(i) and new.preposition(i) == "до" and any("past" in new.tags[j] for j in verbs)
        if grew and not alive:
            return REPLACED
        # «Купил в Магните» — событие, оно ничего не меняет. А «решили на август», «продлили до мая»,
        # «стали давать десятого» говорят, как будет дальше.
        event = verbs and all("past" in new.tags[j] for j in verbs) and not (
            any("стать" in new.lemmas[j] for j in verbs)
            or pair.kind == "время" and new.preposition(i) in ("на", "до"))
        if event and not acts and pair.kind != "предмет":
            continue
        # «Костя ложится в десять» — не о том, когда он встаёт. «Кот сидит под ванной» — о том, где он.
        if alive and not acts and (pair.question.verbs or not verbs or not rests):
            continue
        if rests and not event and (pair.kind in ("время", "число")
                                    or pair.kind == "место" and not new.heads_to(i)):
            return REPLACED
        best = LATER
    return best


def topic(*texts):
    """Слова, по которым искать более позднее о том же: предметы, люди и действия."""
    return list(dict.fromkeys(phrase.words[i] for phrase in map(Phrase, texts)
                              for i in phrase.nouns + phrase.verbs))


def thoughts(text):
    """Рассказ по фразам. «Тренировку перенесли. Теперь пятница» — одна мысль, «обошёл птичник 3 раза. Пух теперь
    даже в карманах» — две."""
    out = []
    for part in re.split(r"[.!?…\n]+", str(text)):
        words = talk.words_of(part)
        if not words:
            continue
        things = [word for word in words if word_forms.is_noun(word) and not (
            word_forms.is_name(word) or word_forms.is_person(word) or word_forms.is_count(word)
            or word_forms.lemma(word) in talk.DAYS | talk.MONTHS | talk.MOMENTS)]
        said = any(str(word_forms.best_tag(word).POS) in ("VERB", "INFN") for word in words)
        if out and not things and not said and words[0] not in ("как", "словно", "будто"):
            out[-1] += ". " + part.strip()
        else:
            out.append(part.strip())
    return out


def compare_told(question, old, new, same, same_word=None):
    """compare для рассказа из нескольких фраз: решает одна мысль, а не случайное соседство двух."""
    verdict = compare(question, old, new, same, same_word)
    parts = thoughts(new) if verdict else ()
    if len(parts) < 2:
        return verdict
    verdicts = {compare(question, old, part, same, same_word) for part in parts}
    return REPLACED if REPLACED in verdicts else LATER if LATER in verdicts else None


_WHICH = re.compile(r"\b([а-яё]+)\s+(от|для|на)\s+(?:[а-яё]+(?:ого|его|ой|ей|ый|ий|ую|юю|ых|их)\s+)?([а-яё]+)", re.IGNORECASE)


def _another_one(question, new, same):
    """«Ключ от подвала» и «ключ от вагончика» — два разных ключа: новый адрес одного ничего не говорит о другом."""
    words = talk.words_of(new)
    for thing, link, which in _WHICH.findall(question):
        if not (word_forms.is_noun(thing) and word_forms.weight(which) >= 1.0) or any(same(which, word) for word in words):
            continue
        if any(link.lower() == other_link.lower() and same(thing, other) and word_forms.weight(other_which) >= 1.0
               for other, other_link, other_which in _WHICH.findall(new)):
            return True
    return False


def compare(question, old, new, same, same_word=None):
    """REPLACED, LATER или None: что новая запись делает со старым ответом на вопрос.

    same(первое слово, второе) — одно ли это слово или одно ли это лицо («жена» и «Ольга»);
    same_word — только одно ли слово: на вопрос «кто?» имя жены — уже ответ.
    """
    if not word_forms.available():
        return None
    if _another_one(question, new, same):
        return None
    asked, fresh = Phrase(question), Phrase(new)
    pair = _Pair(asked, Phrase(old), fresh, same)
    if pair.foreign or pair.other_person:
        return None
    # Отменить новое может только то, о чём шла речь: «меня зовут Марат» долг Ильдара не меняет.
    replaced_now = LATER if pair.apart or pair.vague else REPLACED
    # «Кто красил забор?» не зависит от того, что с маляром стало потом. «Записана на маму» —
    # не прошлое, а то, что есть сейчас; «куда убрал?» спрашивает, где вещь лежит.
    past = any("past" in asked.tags[i] and asked.pos[i] == "VERB" for i in asked.verbs) and not asked.says({"куда"})
    lasting = asked.says(LASTING)
    values = _fresh(pair, same_word or same)
    again = None if past else _again(pair, values)
    if lasting and again:
        again = LATER
    if not pair.known:
        return replaced_now if _activity_ended(pair) or again == REPLACED else again
    kind = pair.kind
    # То, чего ждёт вопрос, в новой записи есть. Когда ждут «предмет», это видно, только если
    # то же действие названо заново: «Илья теперь мечтает быть поваром».
    if kind in ("место", "время", "число"):
        named = bool(values)
    else:
        named = talk.answers(question, new, same_word or same) and (
            kind != "предмет" or fresh.says(NOW) and any(pair.verb_known(i) for i in fresh.verbs))
    ended = _ended(pair) or _opposite(pair)
    moved = named and bool(pair.head()) and _moved(pair, kind, talk.found(question, new, same_word or same))
    if past:
        replaced = ended and pair.about and pair.before
    elif lasting:
        # «Репетитора поменяли»: сменили само то, о чём спрашивают.
        swapped = kind == "предмет" and any(fresh.verb_in(i, MOVES) and any(
            j in pair.about for j in pair.patients(i)[0]) for i in fresh.verbs)
        replaced = ended and pair.about and pair.before or moved or swapped
    else:
        replaced = ended or moved or _begun(pair)
    if replaced or again == REPLACED:
        return replaced_now
    # «Отпуск перенесли», а куда — не сказано: прежний ответ уже под вопросом.
    shaken = not past and not lasting and any(
        fresh.verb_in(i, MOVES) and set(pair.head()) & set(pair.patients(i)[0]) for i in fresh.verbs)
    signs = fresh.says(NOW) or any(
        fresh.verb_in(i, ENDS | FADES | PARTS | LEAVES | MOVES | SHIFTS) and pair.touches(i) for i in fresh.verbs)
    # Все предметы вопроса снова вместе («Илье дали отсрочку от армии») или предмет вопроса
    # вместе с прежним ответом: о том же, но что это значит, решит владелец.
    whole = len(asked.nouns) >= 2 and all(any(
        same(asked.words[j], fresh.words[i]) for i in pair.about) for j in asked.nouns)
    if again or ended or whole or shaken or pair.about and pair.before or signs and len(pair.known) >= 2:
        return LATER
    return None
