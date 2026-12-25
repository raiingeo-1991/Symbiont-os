"""Что за звук вокруг: ровный шум, стук, сигнал или живой голос. Без сети и без модели.

Слов не разбирает и людей не различает. Звук живёт в оперативной памяти, пока его разбирают, и нигде не
сохраняется (Закон, статья 9). Небольшой лес решений обучен на записях ESC-50 с лицензией CC0.

Звук делится на окна по 512 отсчётов, окно — на 16 полос. Отдельно смотрим, что звучит всё время (фон),
и что поднимается над фоном (событие): так посторонний шум меньше мешает.
"""

from __future__ import annotations

import cmath
import gzip
import json
import math
import shutil
import subprocess
import threading
from array import array
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

WINDOW, BANDS, LOW, HIGH = 512, 16, 80.0, 7000.0
RATE = 14700                    # к такой частоте приводим звук: всё, что нужно, ниже 7 кГц
QUIET = -55.0                   # дБ от полной громкости: тише — «тихо»
SURE_KIND, SURE_NAME = 0.6, 0.5  # на проверочных записях: вид верен в 9 случаях из 10, имя — в 8
MODEL = Path(__file__).with_name("hearing_sounds.json.gz")
KIND = {"мотор": "ровный шум", "ветер": "ровный шум", "вода": "ровный шум", "гром": "ровный шум",
        "стук": "стук", "шаги": "стук", "часы": "стук", "капли": "стук", "стекло": "стук", "сигнал": "сигнал",
        "лай": "голос", "кошка": "голос", "плач": "голос", "птица": "голос", "смех": "голос", "кашель": "голос"}
# Словами, которыми об этом говорят в правилах: «если плачет ребёнок», «если разбилось стекло».
TOLD = {"мотор": "гудит мотор", "ветер": "шумит ветер", "вода": "шумит вода", "гром": "гремит гром", "стук": "стучат в дверь",
        "шаги": "слышны шаги", "часы": "тикают часы", "капли": "капает вода", "стекло": "разбилось стекло",
        "сигнал": "звучит сигнал", "лай": "лает собака", "кошка": "мяукает кошка", "плач": "плачет ребёнок", "птица": "кричит птица",
        "смех": "кто-то смеётся", "кашель": "кто-то кашляет"}


@dataclass(frozen=True)
class Sound:
    kind: str                   # «тихо», «ровный шум», «стук», «сигнал», «голос» или «» — не понял
    name: str = ""              # что именно, если уверен: «стекло», «лай»
    sure: float = 0.0

    @property
    def text(self):
        return TOLD.get(self.name, self.kind)


def recognize(samples, rate):
    """samples — отсчёты от -32768 до 32767, один канал, хотя бы секунда."""
    samples = _to_rate(samples, rate)
    if len(samples) < 20 * WINDOW:
        return Sound("")
    mean = sum(samples) / len(samples)
    loud = 10 * math.log10(sum((x - mean) ** 2 for x in samples) / len(samples) / 32768.0 ** 2 + 1e-12)
    if loud < QUIET:
        return Sound("тихо", sure=1.0)
    names, trees = _model()
    shares = [0.0] * len(names)
    signs = features(samples)
    for tree in trees:
        at = 0
        while tree[at][0] >= 0:
            sign, edge, left, right = tree[at]
            at = left if signs[sign] <= edge else right
        for number, share in tree[at][1]:
            shares[number] += share / len(trees)
    kinds = {}
    for name, share in zip(names, shares):
        kinds[KIND[name]] = kinds.get(KIND[name], 0.0) + share
    kind, sure = max(kinds.items(), key=lambda item: item[1])
    best = max(range(len(names)), key=shares.__getitem__)
    if shares[best] > SURE_NAME:
        return Sound(KIND[names[best]], names[best], shares[best])
    return Sound(kind, "", sure) if sure > SURE_KIND else Sound("", sure=sure)


@lru_cache(maxsize=1)
def _model():
    data = json.loads(gzip.decompress(MODEL.read_bytes()))
    return data["names"], data["trees"]


def _to_rate(samples, rate):
    """Среднее по соседним отсчётам: просто, но для полос до 7 кГц хватает."""
    if rate <= RATE * 1.2:
        return samples
    step = rate / RATE
    if abs(step - round(step)) < 0.02:
        step = round(step)
        return [sum(samples[i:i + step]) / step for i in range(0, len(samples) - step + 1, step)]
    return [sum(samples[int(i * step):int((i + 1) * step)]) / max(1, int((i + 1) * step) - int(i * step))
            for i in range(int(len(samples) / step))]


@lru_cache(maxsize=1)
def _tables():
    def mel(f):
        return 2595 * math.log10(1 + f / 700)
    top = mel(min(HIGH, RATE / 2))
    lines = [mel(LOW) + (top - mel(LOW)) * i / BANDS for i in range(BANDS + 1)]
    edges = [min(max(round(700 * (10 ** (m / 2595) - 1) * WINDOW / RATE), 1), WINDOW // 2) for m in lines]
    shape = [0.5 - 0.5 * math.cos(2 * math.pi * i / (WINDOW - 1)) for i in range(WINDOW)]
    turns = [cmath.exp(-2j * math.pi * i / WINDOW) for i in range(WINDOW // 2)]
    order = [int(format(i, f"0{WINDOW.bit_length() - 1}b")[::-1], 2) for i in range(WINDOW)]
    return edges, shape, turns, order


def _power(frame):
    """Мощность по частотам окна: быстрое преобразование Фурье."""
    _, shape, turns, order = _tables()
    row = [frame[i] * shape[i] for i in order]
    size = 2
    while size <= WINDOW:
        half, jump = size // 2, WINDOW // size
        for start in range(0, WINDOW, size):
            for k in range(half):
                a, b = row[start + k], row[start + k + half] * turns[k * jump]
                row[start + k], row[start + k + half] = a + b, a - b
        size *= 2
    return [abs(x) ** 2 + 1e-12 for x in row[:WINDOW // 2 + 1]]


def _part(values, percent):
    """Процентиль с линейной серединой, как в numpy."""
    line = sorted(values)
    place = (len(line) - 1) * percent / 100
    low = int(place)
    return line[low] + (line[min(low + 1, len(line) - 1)] - line[low]) * (place - low)


def _mean(values):
    return sum(values) / len(values) if values else 0.0


def _spread(values):
    middle = _mean(values)
    return math.sqrt(_mean([(x - middle) ** 2 for x in values]))


def features(samples):
    edges = _tables()[0]
    power = [_power([x / 32768.0 for x in samples[i:i + WINDOW]]) for i in range(0, len(samples) - WINDOW + 1, WINDOW)]
    bands = [[10 * math.log10(_mean(row[a:max(b, a + 1)])) for a, b in zip(edges, edges[1:])] for row in power]
    ceiling = max(map(max, bands)) - 60
    columns = [[max(x, ceiling) for x in column] for column in zip(*bands)]
    low, high = [_part(c, 10) for c in columns], [_part(c, 95) for c in columns]
    total = [sum(row) for row in power]
    base = _part(total, 10)
    level = [10 * math.log10(max(p - base, base * .05) + 1e-12) for p in total]
    top = max(level)
    level = [max(x - top + 30, 0.0) for x in level]                             # громкость над фоном, 0..30
    steps = [b - a for a, b in zip(level, level[1:])]
    middle = _mean(level)
    curve = [x - middle for x in level]
    whole = sum(x * x for x in curve) + 1e-9
    repeat = [sum(a * b for a, b in zip(curve, curve[k:])) / whole for k in range(3, min(45, len(curve) - 1))]
    rhythm = max(range(len(repeat)), key=repeat.__getitem__)
    loud = [x > 15 for x in level]
    runs, length = [], 0
    for on in loud + [False]:
        if on:
            length += 1
        elif length:
            runs.append(length)
            length = 0
    active = [row for row, on in zip(power, loud) if on] or power
    under = [_part(column, 10) * .9 for column in zip(*power)]
    active = [[max(x - u, 1e-12) for x, u in zip(row, under)] for row in active]
    sums = [sum(row) for row in active]
    hz = RATE / WINDOW
    centre = [sum(i * x for i, x in enumerate(row)) * hz / s / 1000 for row, s in zip(active, sums)]
    tone = [max(row) / s for row, s in zip(active, sums)]
    peak = [max(range(len(row)), key=row.__getitem__) * hz / 1000 for row in active]
    low_mean, high_mean = _mean(low), _mean(high)
    return ([x - low_mean for x in low] + [(h - l) / 10 for h, l in zip(high, low)] + [x - high_mean for x in high] + [
        _mean(loud), len(runs) / 10, _mean(runs) / 20, max(runs, default=0) / 50, _mean([abs(x) for x in steps]) / 5,
        _mean([x > 10 for x in steps]) * 10, _mean([x < -10 for x in steps]) * 10, repeat[rhythm], (rhythm + 3) / 45,
        _mean(centre), _spread(centre), _mean(tone) * 3, _spread(tone) * 3, _part(peak, 50), _spread(peak),
        _mean([h - l for h, l in zip(high, low)]) / 10, 10 * math.log10(max(total) / base) / 20])


def record(seconds):
    """Послушать микрофон: (отсчёты, частота) или None, если его нет. Файла не остаётся, звук идёт прямо в память."""
    for command in (["parec", "--raw", "--format=s16le", "--rate=16000", "--channels=1"],
                    ["arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", "16000", "-c", "1"]):
        if shutil.which(command[0]) is None:
            continue
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as run:
            limit = threading.Timer(seconds + 5, run.kill)          # микрофон молчит — не ждём вечно
            limit.start()
            try:
                data = run.stdout.read(int(seconds * 16000) * 2)
            finally:
                limit.cancel()
                run.kill()
        if len(data) >= 32000:
            return array("h", data[:len(data) // 2 * 2]), 16000
    return None


def from_wave(path):
    """(отсчёты, частота) из файла WAV: 16 бит, каналы складываются в один."""
    import wave
    with wave.open(str(path)) as sound:
        if sound.getsampwidth() != 2:
            raise ValueError("нужен WAV, 16 бит")
        data, channels, rate = array("h", sound.readframes(sound.getnframes())), sound.getnchannels(), sound.getframerate()
    return ([sum(data[i:i + channels]) / channels for i in range(0, len(data), channels)] if channels > 1 else data), rate
