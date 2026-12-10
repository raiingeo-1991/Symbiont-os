"""Локальное рассуждение Сима: правила из памяти + факты -> выводы.

Детерминированно и объяснимо, без LLM (Закон: ядро отвечает без LLM).
Сим только сообщает, что следует из правил; ничего не исполняет сам.

Что умеет:
- правила вида «если/когда/при УСЛОВИЕ, (то) СЛЕДСТВИЕ» и «СЛЕДСТВИЕ, если УСЛОВИЕ»;
- любые объекты: «насос Гамма», «корпус 3», «сервер Бета», «котёл»;
- числа: ниже/выше/не ниже/не выше/равно, а также < > <= >= =; единицы %, °, бар, л, кг...;
- формы слов («перегрев» = «перегрелся»), простые синонимы («упало» = «падение»);
- отрицание («не отключено», «нет воды») и неопределённость («возможно»);
- самый новый факт об объекте решает, старый не перебивает новый;
- цепочки: следствие одного правила становится фактом для другого;
- связь с вопросом: отвечает только если вопрос касается правила;
- честный ответ, если данных нет, они противоречат условию или устарели.
"""

import os
import re
from datetime import datetime, timezone

# ------------------------------------------------------------
# Слова
# ------------------------------------------------------------

TOKEN_RE = re.compile(r"-?\d+(?:[.,]\d+)?|[a-zа-яё]+|[%°]|<=|>=|[<>=≤≥]", re.IGNORECASE)

STOP = {
    "при", "если", "когда", "то", "в", "во", "на", "из", "у", "с", "со", "к", "ко",
    "по", "за", "от", "до", "для", "и", "а", "но", "или", "же", "ли", "бы",
    "сейчас", "уже", "текущий", "текущая", "текущее", "текущие", "здании", "здание",
    "факт", "это", "этот", "эта", "эти", "все", "всё", "был", "была", "было", "были",
    "будет", "будут", "становится", "стал", "стала", "стало", "станет", "составляет",
    "составил", "составила", "равен", "равна", "равно", "около", "примерно", "случае",
    "опускается", "поднимается", "снова", "очень", "его", "её", "ее", "их", "там",
    "тут", "здесь", "нужно", "надо", "должен", "должна", "должно", "сегодня", "теперь",
    "что", "как", "так", "который", "которая", "которое", "о", "об",
}
NEGATIONS = {"не", "нет", "без"}
UNKNOWN_MARKERS = {"возможно", "предположительно", "вероятно", "кажется",
                   "наверное", "похоже", "видимо"}
QUESTION_WORDS = {"почему", "зачем", "что", "какой", "какая", "какие", "ли", "будет",
                  "ли", "скажи", "проверь", "посмотри", "объясни"}

# Корни-синонимы: слово -> смысловой корень. Пары up/down и on/off противоположны.
LEXICON = (
    ("обесточ", "off"), ("отключ", "off"), ("выключ", "off"),
    ("включ", "on"),
    ("упа", "down"), ("упал", "down"), ("паден", "down"), ("пада", "down"),
    ("сниж", "down"), ("сниз", "down"), ("пониж", "down"), ("пониз", "down"),
    ("уменьш", "down"),
    ("рост", "up"), ("вырос", "up"), ("раст", "up"), ("повыш", "up"),
    ("повыс", "up"), ("увелич", "up"),
    ("останов", "stop"), ("остановл", "stop"), ("прекращ", "stop"),
    ("перегре", "overheat"),
)
OPPOSITE = {"off": "on", "on": "off", "up": "down", "down": "up"}

ENTITY_NOUNS = (
    "сервер", "устройств", "насос", "корпус", "котел", "датчик", "поилк", "лини",
    "птичник", "склад", "бак", "вентилятор", "генератор", "аккумулятор", "цех",
    "зон", "камер", "комнат", "машин", "станци", "узел", "узл", "модул", "телефон",
    "компьютер", "кормушк", "клапан", "помещени", "этаж", "секци", "блок",
    "фильтр", "трубопровод", "резервуар", "емкост", "холодильник", "инкубатор",
    "контроллер", "роутер", "кормораздач", "ворот", "двигател", "мотор", "бункер",
    "транспортер", "конвейер", "печ", "нагревател", "охладител", "компрессор",
)

UNITS = (
    ("процент", "%"), ("%", "%"), ("градус", "°"), ("°", "°"), ("бар", "бар"),
    ("атм", "атм"), ("литр", "л"), ("л", "л"), ("килограмм", "кг"), ("кг", "кг"),
    ("тонн", "т"), ("метр", "м"), ("вольт", "в"), ("ампер", "а"), ("час", "ч"),
    ("минут", "мин"), ("секунд", "с"), ("штук", "шт"), ("шт", "шт"),
)

COMPARATORS = (
    (("не", "ниже"), ">="), (("не", "меньше"), ">="), (("не", "менее"), ">="),
    (("не", "выше"), "<="), (("не", "больше"), "<="), (("не", "более"), "<="),
    (("ниже",), "<"), (("меньше",), "<"), (("менее",), "<"),
    (("выше",), ">"), (("больше",), ">"), (("более",), ">"), (("превышает",), ">"),
    (("превысит",), ">"), (("превысила",), ">"), (("превысил",), ">"),
    (("равно",), "="), (("равен",), "="), (("равна",), "="),
    (("<=",), "<="), ((">=",), ">="), (("≤",), "<="), (("≥",), ">="),
    (("<",), "<"), ((">",), ">"), (("=",), "="),
)
OP_TEXT = {"<": "<", ">": ">", "<=": "≤", ">=": "≥", "=": "="}

GENERIC_INTENT = ("проверь", "правил", "вывод", "что будет", "что произойд",
                  "что случ", "ситуац", "статус", "состояни", "анализ", "что следует")

# Вопрос о состоянии объекта: «что с X», «как там X», «X в порядке?»
STATUS_INTENT = ("что с ", "что со ", "как там", "в порядке", "как дела", "состояни",
                 "статус", "что происходит")

STALE_HOURS_DEFAULT = 24.0
MAX_DEPTH = 4


def norm(text):
    return str(text).lower().replace("ё", "е")


def tokens(text):
    return [t for t in TOKEN_RE.findall(str(text))]


def is_number(tok):
    return bool(re.fullmatch(r"-?\d+(?:[.,]\d+)?", tok))


def to_float(tok):
    return float(tok.replace(",", "."))


def root(word):
    w = norm(word)
    for prefix, canon in LEXICON:
        if w.startswith(prefix):
            return canon
    return None


def word_match(a, b):
    """Одно и то же слово в разных формах (или синонимы из LEXICON)."""
    a, b = norm(a), norm(b)
    if a == b:
        return True
    ra, rb = root(a), root(b)
    if ra and rb:
        return ra == rb
    if is_number(a) or is_number(b):
        return False
    common = 0
    for x, y in zip(a, b):
        if x != y:
            break
        common += 1
    if common >= 5:
        return True
    shortest = min(len(a), len(b))
    return common >= 3 and common >= shortest - 2 and max(len(a), len(b)) - common <= 3


def unit_of(tok):
    t = norm(tok)
    for prefix, unit in UNITS:
        if t == prefix or (len(prefix) > 2 and t.startswith(prefix)):
            return unit
    return None


def name_key(name):
    n = norm(name)
    if is_number(n):
        return n
    for suffix in ("ой", "ей", "ом", "ем", "ам", "ям", "ою"):
        if n.endswith(suffix) and len(n) - len(suffix) >= 2:
            return n[: -len(suffix)]
    if n[-1:] in "аяыиуюеоь" and len(n) > 2:
        return n[:-1]
    return n


def noun_stem(word):
    w = norm(word)
    for stem in ENTITY_NOUNS:
        if w.startswith(stem) and len(w) - len(stem) <= 3:
            return stem
    return None


VERBISH = ("ется", "ются", "ится", "ятся", "ался", "алась", "алось", "ился", "илась",
           "лся", "лась", "лось", "ено", "ена", "ен", "ано", "ана", "ан", "ует", "ает",
           "яет", "ит", "ет", "ал", "ала", "ало", "ли", "ый", "ий", "ая", "ое", "ые",
           "ой", "ым", "ую")


def _plain_name_ok(tok):
    t = norm(tok)
    if t in STOP or t in NEGATIONS or t in UNKNOWN_MARKERS or unit_of(t) or root(t):
        return False
    if len(t) < 2 or not t.isalpha():
        return False
    return not any(t.endswith(e) for e in VERBISH)


# ------------------------------------------------------------
# Объекты
# ------------------------------------------------------------

def find_entities(toks, known=None):
    """[(start, end, key, display)] — упоминания объектов в токенах."""
    known = known or {}
    found = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        stem = noun_stem(tok)
        if stem and nxt is not None:
            if is_number(nxt):
                found.append((i, i + 2, f"{stem}#{nxt}", f"{norm(tok)} {nxt}"))
                i += 2
                continue
            if nxt[:1].isupper() or name_key(nxt) in known or _plain_name_ok(nxt):
                key = name_key(nxt)
                found.append((i, i + 2, key, known.get(key, f"{norm(tok)} {nxt}")))
                i += 2
                continue
        if i > 0 and tok[:1].isupper() and tok.isalpha() and norm(tok) not in STOP:
            key = name_key(tok)
            found.append((i, i + 1, key, known.get(key, tok)))
            i += 1
            continue
        if tok.isalpha() and name_key(tok) in known and norm(tok) not in STOP:
            key = name_key(tok)
            found.append((i, i + 1, key, known[key]))
        i += 1
    return found


def first_unnamed_noun(toks):
    for i, tok in enumerate(toks):
        if noun_stem(tok):
            return i
    return None


# ------------------------------------------------------------
# Условия
# ------------------------------------------------------------

def _polarity_at(toks_low, i):
    before = toks_low[max(0, i - 2):i]
    after = toks_low[i + 1:i + 2]
    if before[-1:] in (["не"], ["нет"], ["без"]):
        return "FALSE"
    if len(before) == 2 and before[0] == "не" and before[1] in ("был", "была", "было", "были", "будет"):
        return "FALSE"
    if after == ["нет"]:
        return "FALSE"
    near = toks_low[max(0, i - 2):i + 3]
    if any(w.startswith("отсутств") for w in near):
        return "FALSE"
    return "TRUE"


def content_words(toks, skip=()):
    out = []
    low = [norm(t) for t in toks]
    for i, t in enumerate(low):
        if i in skip or t in STOP or t in NEGATIONS or t in UNKNOWN_MARKERS:
            continue
        if t.startswith("отсутств") or is_number(t) or unit_of(t) and len(t) <= 3:
            continue
        if not t.isalpha() or len(t) < 2:
            continue
        out.append((i, t))
    return out


def parse_condition_part(text, known):
    toks = tokens(text)
    low = [norm(t) for t in toks]
    ents = find_entities(toks, known)
    ent_name_idx = set()
    for s, e, _, _ in ents:
        ent_name_idx.add(e - 1)
    entity = ents[-1][2] if ents else None
    # числовое условие
    for i in range(len(low)):
        for words, op in COMPARATORS:
            if tuple(low[i:i + len(words)]) == words:
                j = i + len(words)
                if j < len(low) and is_number(low[j]):
                    value = to_float(low[j])
                    unit = unit_of(low[j + 1]) if j + 1 < len(low) else None
                    qty = [w for k, w in content_words(toks[:i], ent_name_idx)
                           if not root(w) and not any(w.endswith(v) for v in ("ется", "ится"))]
                    return {"type": "numeric", "quantity": qty, "op": op, "value": value,
                            "unit": unit, "entity": entity, "text": text.strip()}
    preds = []
    for i, w in content_words(toks, ent_name_idx):
        if noun_stem(w) and (i + 1) in ent_name_idx:
            continue  # «устройство» в «устройство Альфа» — часть имени объекта
        preds.append((w, _polarity_at(low, i)))
    if not preds:
        return None
    return {"type": "text", "predicates": preds, "entity": entity, "text": text.strip()}


def split_conditions(text):
    parts = re.split(r"\s+и\s+|\s+а также\s+", text)
    return [p for p in (x.strip(" ,") for x in parts) if p]


# ------------------------------------------------------------
# Правила
# ------------------------------------------------------------

RULE_HEAD = re.compile(r"^\s*(если|когда|в случае,? если|в случае|при)\s+", re.IGNORECASE)
RULE_TAIL = re.compile(r"^(.+?),?\s+(?:если|когда)\s+(.+)$", re.IGNORECASE)


def split_rule(text):
    """(условие, следствие) или None."""
    raw = str(text).strip().rstrip(".!")
    head = RULE_HEAD.match(raw)
    if head:
        rest = raw[head.end():]
        m = re.search(r",\s*то\s+|\s+то\s+", rest)
        if m:
            return rest[:m.start()], rest[m.end():]
        if "," in rest:
            cond, cons = rest.split(",", 1)
            return cond, cons
        if head.group(1).lower() == "при":
            toks = tokens(rest)
            ents = find_entities(toks)
            cut = ents[0][0] if ents and ents[0][0] > 0 else first_unnamed_noun(toks)
            if cut:
                words = rest.split()
                # позиция токена -> позиция слова (токены почти совпадают со словами)
                cut_word = toks[cut]
                for k, w in enumerate(words):
                    if k > 0 and norm(w).startswith(norm(cut_word)):
                        return " ".join(words[:k]), " ".join(words[k:])
        return None
    m = RULE_TAIL.match(raw)
    if m and len(m.group(1).split()) >= 2:
        return m.group(2), m.group(1)
    return None


def parse_rule(text, known=None, ref=None):
    split = split_rule(text)
    if not split:
        return None
    cond_text, cons_text = split
    known = dict(known or {})
    cons_toks = tokens(cons_text)
    cons_ents = find_entities(cons_toks, known)
    for _, _, key, display in cons_ents:
        known.setdefault(key, display)
    conditions = []
    for part in split_conditions(cond_text):
        parsed = parse_condition_part(part, known)
        if parsed is None:
            return None
        conditions.append(parsed)
    if not conditions:
        return None
    cond_ents = [c["entity"] for c in conditions if c.get("entity")]
    subject_key = cons_ents[0][2] if cons_ents else (cond_ents[0] if cond_ents else None)
    subject_display = cons_ents[0][3] if cons_ents else None
    if subject_display is None and subject_key:
        subject_display = known.get(subject_key, subject_key)
    skip = {e - 1 for _, e, _, _ in cons_ents}
    cons_low = [norm(t) for t in cons_toks]
    cons_preds = [(w, _polarity_at(cons_low, i)) for i, w in content_words(cons_toks, skip)
                  if not (noun_stem(w) and (i + 1) in skip)]
    return {
        "text": str(text).strip(),
        "conditions": conditions,
        "consequence": cons_text.strip(" ."),
        "consequence_predicates": cons_preds,
        "subject": subject_key,
        "subject_display": subject_display,
        "ref": ref,
    }


# ------------------------------------------------------------
# Факты
# ------------------------------------------------------------

SEGMENT_SPLIT = re.compile(r"[.;!?]+|,\s*(?:а|но)\s+|\n+")


def extract_facts(text, created_at, known, ref=None, derived_from=None, only_numbers=False):
    facts = []
    for clause in SEGMENT_SPLIT.split(str(text)):
        if not clause.strip():
            continue
        toks = tokens(clause)
        ents = find_entities(toks, known)
        if len(ents) <= 1:
            pieces = [(0, len(toks), ents[0] if ents else None)]
        else:
            pieces = []
            for n, ent in enumerate(ents):
                start = 0 if n == 0 else ent[0]
                end = ents[n + 1][0] if n + 1 < len(ents) else len(toks)
                pieces.append((start, end, ent))
        for start, end, ent in pieces:
            seg = toks[start:end]
            if not seg:
                continue
            name_idx = set()
            if ent:
                name_idx.add(ent[1] - 1 - start)
            low = [norm(t) for t in seg]
            measurements = []
            for i, t in enumerate(low):
                if not is_number(t) or i in name_idx:
                    continue
                unit = unit_of(low[i + 1]) if i + 1 < len(low) else None
                qty = [w for k, w in content_words(seg[:i], name_idx)]
                if not qty:
                    qty = [w for k, w in content_words(seg, name_idx)
                           if k != i + 1 and not unit_of(w)]
                measurements.append({"value": to_float(t), "unit": unit, "quantity": qty})
            if only_numbers and not measurements:
                continue
            facts.append({
                "entity": ent[2] if ent else None,
                "tokens": low,
                "name_idx": name_idx,
                "measurements": measurements,
                "uncertain": any(w in UNKNOWN_MARKERS for w in low)
                or ("не" in low and any(w.startswith("подтвержд") or w.startswith("исключ") for w in low)),
                "created_at": str(created_at or ""),
                "text": " ".join(seg) if derived_from is None else str(text),
                "source_text": str(text).strip(),
                "ref": ref,
                "derived_from": derived_from,
                "only_numbers": only_numbers,
            })
    return facts


# ------------------------------------------------------------
# Проверка условий
# ------------------------------------------------------------

def _compare(a, op, b):
    return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b, "=": a == b}[op]


def _scope(cond, rule):
    if cond.get("entity"):
        return {cond["entity"]}, False
    return ({rule["subject"]} if rule["subject"] else set()), True


def _in_scope(fact, keys, allow_global):
    if fact["entity"] is None:
        return allow_global
    return fact["entity"] in keys


def _ordered(facts):
    return sorted(facts, key=lambda f: f["created_at"], reverse=True)


def check_numeric(cond, rule, facts):
    keys, allow_global = _scope(cond, rule)
    if not keys and not allow_global:
        allow_global = True
    for fact in _ordered(facts):
        if not _in_scope(fact, keys, allow_global):
            continue
        for m in fact["measurements"]:
            if cond["unit"] and m["unit"] and cond["unit"] != m["unit"]:
                continue
            if cond["quantity"]:
                if not any(word_match(q, w) for q in cond["quantity"] for w in m["quantity"]):
                    continue
            elif not (cond["unit"] and m["unit"]):
                continue
            unit = cond["unit"] or m["unit"] or ""
            shown = f"{m['value']:g}{unit} {OP_TEXT[cond['op']]} {cond['value']:g}{unit}"
            if fact["uncertain"]:
                return {"status": "UNKNOWN", "fact": fact, "detail": shown}
            ok = _compare(m["value"], cond["op"], cond["value"])
            return {"status": "TRUE" if ok else "FALSE", "fact": fact, "detail": shown}
    return {"status": "MISSING", "fact": None, "detail": None}


def _fact_polarity(fact, word):
    toks = fact["tokens"]
    hits = [i for i, t in enumerate(toks) if i not in fact["name_idx"] and word_match(word, t)]
    if not hits:
        r = root(word)
        if r in OPPOSITE and any(root(t) == OPPOSITE[r] for t in toks):
            return "FALSE"
        return None
    if fact["uncertain"]:
        return "UNKNOWN"
    return _polarity_at(toks, hits[0])


def check_text(cond, rule, facts):
    keys, allow_global = _scope(cond, rule)
    if not keys:
        allow_global = True
    for fact in _ordered(facts):
        if fact.get("only_numbers") or not _in_scope(fact, keys, allow_global):
            continue
        results = [(w, want, _fact_polarity(fact, w)) for w, want in cond["predicates"]]
        mentioned = [r for r in results if r[2] is not None]
        if not mentioned:
            continue
        if any(got == "UNKNOWN" for _, _, got in mentioned):
            return {"status": "UNKNOWN", "fact": fact, "detail": None}
        if len(mentioned) == len(results) and all(got == want for _, want, got in results):
            return {"status": "TRUE", "fact": fact, "detail": None}
        if any(got != want for _, want, got in mentioned):
            return {"status": "FALSE", "fact": fact, "detail": None}
        return {"status": "NOT_CONFIRMED", "fact": fact, "detail": None}
    return {"status": "MISSING", "fact": None, "detail": None}


def check_rule(rule, facts):
    checks = []
    for cond in rule["conditions"]:
        fn = check_numeric if cond["type"] == "numeric" else check_text
        checks.append((cond, fn(cond, rule, facts)))
    return checks


# ------------------------------------------------------------
# Время
# ------------------------------------------------------------

def parse_time(value):
    try:
        text = str(value).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def short_time(value):
    dt = parse_time(value)
    if not dt:
        return "?"
    try:
        dt = dt.astimezone()  # местное время телефона, а не UTC
    except Exception:
        pass
    return dt.strftime("%d.%m %H:%M")


def stale_hours():
    try:
        return float(os.environ.get("SYMBIONT_REASONING_STALE_HOURS", STALE_HOURS_DEFAULT))
    except ValueError:
        return STALE_HOURS_DEFAULT


# ------------------------------------------------------------
# Рассуждение
# ------------------------------------------------------------

FACT_KINDS = {"general", "fact", "observation", "state", "event", "status"}


def _rec(record, name, default=""):
    if isinstance(record, dict):
        return record.get(name, default)
    return getattr(record, name, default)


class Reasoner:
    def __init__(self, records, request="", now=None):
        self.request = str(request or "")
        self.now = now or datetime.now(timezone.utc)
        self.known = {}
        self.rules = []
        self.facts = []
        self.conclusions = []
        self._load(records)

    def _load(self, records):
        seen = set()
        unique = []
        for r in records or []:
            key = _rec(r, "memory_id") or _rec(r, "text")
            if key in seen:
                continue
            seen.add(key)
            unique.append(r)
        candidates = []
        for r in unique:
            text = str(_rec(r, "text"))
            if split_rule(text):
                candidates.append(r)
        # имена объектов из правил известны заранее — так «альфа» узнаётся и строчными
        for r in candidates:
            for _, _, key, disp in find_entities(tokens(_rec(r, "text")), self.known):
                self.known.setdefault(key, disp)
        for r in candidates:
            rule = parse_rule(_rec(r, "text"), self.known,
                              ref={"memory_id": _rec(r, "memory_id"), "created_at": _rec(r, "created_at")})
            if rule:
                self.rules.append(rule)
        rule_texts = {id(r) for r in candidates}
        for r in unique:
            if id(r) in rule_texts:
                continue
            if str(_rec(r, "kind", "general")).lower() not in FACT_KINDS:
                continue
            self.facts.extend(extract_facts(
                _rec(r, "text"), _rec(r, "created_at"), self.known,
                ref={"memory_id": _rec(r, "memory_id")}))
        if self.request:
            now_iso = self.now.isoformat()
            for fact in extract_facts(self.request, now_iso, self.known, only_numbers=True):
                fact["from_request"] = True
                self.facts.append(fact)

    def run(self):
        fired = set()
        facts = list(self.facts)
        for _ in range(MAX_DEPTH):
            new = False
            for idx, rule in enumerate(self.rules):
                if idx in fired:
                    continue
                checks = check_rule(rule, facts)
                if not all(res["status"] == "TRUE" for _, res in checks):
                    continue
                fired.add(idx)
                new = True
                times = [res["fact"]["created_at"] for _, res in checks]
                conclusion = {
                    "rule": rule, "checks": checks, "id": len(self.conclusions),
                    "created_at": max(times) if times else "",
                }
                self.conclusions.append(conclusion)
                derived = extract_facts(rule["consequence"], conclusion["created_at"],
                                        self.known, derived_from=conclusion["id"])
                for d in derived:
                    if d["entity"] is None and rule["subject"]:
                        d["entity"] = rule["subject"]
                facts.extend(derived)
            if not new:
                break
        self.all_facts = facts
        return self.conclusions

    # ---------------- связь с вопросом ----------------

    def _request_words(self):
        return [w for _, w in content_words(tokens(self.request))
                if w not in QUESTION_WORDS]

    def generic(self):
        low = norm(self.request)
        return any(p in low for p in GENERIC_INTENT)

    def _rule_words(self, rule):
        words = [w for w, _ in rule["consequence_predicates"]]
        for cond in rule["conditions"]:
            if cond["type"] == "numeric":
                words.extend(cond["quantity"])
            else:
                words.extend(w for w, _ in cond["predicates"])
        return words

    def _names(self, rule):
        keys = {rule["subject"]} | {c["entity"] for c in rule["conditions"] if c.get("entity")}
        return {k for k in keys if k}

    def relevance(self, rule):
        """2 — вопрос о следствии/условии, 1 — только об объекте, 0 — не о нём."""
        req = self._request_words()
        req_keys = {e[2] for e in find_entities(tokens(self.request), self.known)}
        req_keys |= {name_key(w) for w in req}
        names = self._names(rule)
        about_object = bool(names & req_keys)
        about_rule = any(word_match(a, b) for a in req for b in self._rule_words(rule))
        if about_rule and (about_object or not names):
            return 2
        if about_object and any(p in norm(self.request) + " " for p in STATUS_INTENT):
            return 2
        if about_rule and not req_keys & set(self.known):
            return 2
        return 1 if about_object else 0

    # ---------------- ответ ----------------

    def answer(self):
        self.run()
        generic = self.generic()
        used_as_premise = set()
        for c in self.conclusions:
            for _, res in c["checks"]:
                if res["fact"] and res["fact"].get("derived_from") is not None:
                    used_as_premise.add(res["fact"]["derived_from"])
        picked = []
        for c in self.conclusions:
            rel = self.relevance(c["rule"])
            if rel >= 1 or (generic and c["id"] not in used_as_premise):
                picked.append((rel, c))
        if picked:
            picked.sort(key=lambda x: (-x[0], -x[1]["id"]))
            chosen = [c for _, c in picked[:3]]
            return {"kind": "conclusion", "text": self._format_conclusions(chosen),
                    "conclusions": chosen}
        gaps = [r for r in self.rules if self.relevance(r) == 2]
        if gaps:
            checked = [(r, check_rule(r, self.all_facts)) for r in gaps[:2]]
            return {"kind": "gap", "text": self._format_gaps(checked), "gaps": checked}
        return None

    def _fact_line(self, res):
        fact = res["fact"]
        if fact.get("derived_from") is not None:
            prev = self.conclusions[fact["derived_from"]]
            return f"выведено выше: {prev['rule']['consequence']}"
        where = "из твоего вопроса" if fact.get("from_request") else short_time(fact["created_at"])
        line = f"факт ({where}): «{fact['source_text'].rstrip('.')}»"
        if res.get("detail"):
            line += f" → {res['detail']}"
        return line

    def _is_stale(self, fact):
        if fact is None or fact.get("from_request") or fact.get("derived_from") is not None:
            return False
        dt = parse_time(fact["created_at"])
        if dt is None:
            return False
        return (self.now - dt).total_seconds() / 3600.0 > stale_hours()

    def _chain_lines(self, conclusion, depth=0, seen=None):
        seen = seen if seen is not None else set()
        if conclusion["id"] in seen:
            return []
        seen.add(conclusion["id"])
        pad = "  " * depth
        lines = [f"{pad}• правило: «{conclusion['rule']['text'].rstrip('.')}»"]
        for _, res in conclusion["checks"]:
            fact = res["fact"]
            if fact.get("derived_from") is not None:
                prev = self.conclusions[fact["derived_from"]]
                lines.append(f"{pad}• выведено: {prev['rule']['consequence']}, потому что:")
                lines.extend(self._chain_lines(prev, depth + 1, seen))
            else:
                lines.append(f"{pad}• {self._fact_line(res)} ✓")
        return lines

    def _stale_facts(self, conclusion, out):
        for _, res in conclusion["checks"]:
            fact = res["fact"]
            if fact.get("derived_from") is not None:
                self._stale_facts(self.conclusions[fact["derived_from"]], out)
            elif self._is_stale(fact):
                out.append(fact)
        return out

    def _format_conclusions(self, chosen):
        blocks = []
        for c in chosen:
            lines = [f"Вывод: {c['rule']['consequence']}.", "Почему:"]
            lines.extend(self._chain_lines(c))
            stale = self._stale_facts(c, [])
            if stale:
                oldest = min(stale, key=lambda f: f["created_at"])
                lines.append(f"⚠ Данные старше {stale_hours():g} ч (от {short_time(oldest['created_at'])}) — "
                             "проверь, актуальны ли они.")
            if any(res["fact"].get("from_request") for _, res in c["checks"]):
                lines.append("Это вывод по значению из твоего вопроса, а не по сохранённому факту.")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def _format_gaps(self, checked):
        blocks = []
        for rule, checks in checked:
            lines = [f"По правилу «{rule['text'].rstrip('.')}» вывод «{rule['consequence']}» сейчас сделать нельзя:"]
            missing = []
            for cond, res in checks:
                status = res["status"]
                if status == "TRUE":
                    lines.append(f"• {cond['text']} — да ({self._fact_line(res)})")
                elif status == "FALSE":
                    lines.append(f"• {cond['text']} — не выполнено: {self._fact_line(res)}")
                elif status == "UNKNOWN":
                    lines.append(f"• {cond['text']} — неясно, факт неуверенный: {self._fact_line(res)}")
                elif status == "NOT_CONFIRMED":
                    lines.append(f"• {cond['text']} — последний факт этого не подтверждает: {self._fact_line(res)}")
                else:
                    if cond["type"] == "numeric" and cond["quantity"]:
                        what = "текущее значение: " + " ".join(cond["quantity"])
                    else:
                        what = "есть ли сейчас: " + cond["text"]
                    if rule["subject_display"]:
                        what += f" ({rule['subject_display']})"
                    lines.append(f"• {cond['text']} — нет данных")
                    missing.append(what)
            if missing:
                lines.append("Сообщи: " + "; ".join(missing) + " — и я проверю.")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)


def journal_payload(request, result):
    if result["kind"] == "conclusion":
        first = result["conclusions"][0]
        rule = first["rule"]
        steps = []
        for c in result["conclusions"]:
            for cond, res in c["checks"]:
                steps.append({
                    "rule": c["rule"]["text"][:200],
                    "condition": cond["text"][:200],
                    "status": res["status"],
                    "fact": (res["fact"] or {}).get("source_text", "")[:200],
                    "fact_memory_id": ((res["fact"] or {}).get("ref") or {}).get("memory_id"),
                    "derived": (res["fact"] or {}).get("derived_from") is not None,
                })
        return {
            "request": str(request)[:300],
            "subject": rule["subject_display"],
            "inference": {
                "subject": rule["subject_display"],
                "condition": " И ".join(c["text"] for c in rule["conditions"]),
                "consequence": rule["consequence"],
            },
            "conclusions": [c["rule"]["consequence"][:200] for c in result["conclusions"]],
            "steps": steps,
            "llm_required": False,
        }
    return {
        "request": str(request)[:300],
        "rules": [r["text"][:200] for r, _ in result["gaps"]],
        "conditions": [
            {"condition": cond["text"][:200], "status": res["status"]}
            for _, checks in result["gaps"] for cond, res in checks
        ],
        "llm_required": False,
    }


def reason(request, records, now=None):
    """Главная точка входа: dict(kind, text, ...) или None."""
    try:
        return Reasoner(records, request=request, now=now).answer()
    except Exception:
        return None
