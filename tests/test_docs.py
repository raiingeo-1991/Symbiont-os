"""Документы и код говорят одно и то же: файлы, имена, команды, настройки и таблицы из документов есть в коде."""
import re
import subprocess
from pathlib import Path

import pytest

from core import provenance
from core.quest_board import QUEST_STATUS_RU, Quest
from core.sss import evidence_cursor
from pgi.sandbox import attacks, borders
from ui.shell import Shell

ROOT = Path(__file__).resolve().parents[1]
PARTS = ("core", "ui", "gateway", "pgi", "experiments", "scripts", "tests")
# История не обновляется: она показывает, как было (docs/INDEX.md).
HISTORY = {"docs/law-archive/LAW-v1.0.md", "docs/DECOMPILATION_MEMORY_COGNITION_2026-12-09.md",
           "docs/DECOMPILATION_MEMORY_V2_REFRESH_RECONCILIATION_2026-12-09.md", "docs/pgi/MIGRATION_RU.md"}


def _documents():
    """Документы проекта. Свои заметки, которые владелец положил рядом, не проверяются: их знает только он."""
    found = {path.relative_to(ROOT).as_posix() for path in [*ROOT.glob("*.md"), *ROOT.glob("docs/**/*.md")]}
    try:
        known = subprocess.run(["git", "ls-files", "-z", "--", "*.md"], cwd=ROOT, capture_output=True, timeout=30, check=True)
        tracked = set(known.stdout.decode("utf-8").split("\0")) & found
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        tracked = set()
    return sorted(tracked or found)


DOCS = _documents()
LIVING = [name for name in DOCS if name not in HISTORY]
SOURCES = {path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
           for part in PARTS for path in ROOT.glob(f"{part}/**/*.py")} | {
    name: (ROOT / name).read_text(encoding="utf-8") for name in ("symbiont_core.py", "tsk.py")}
WORKING = "\n".join(text for name, text in SOURCES.items() if not name.startswith("tests/") and "/test_" not in name)
NAMES = set(re.findall(r"\w+", WORKING))
CALLED = set(re.findall(r"(?:def|class) (\w+)", WORKING))
# Появляются у владельца, а не в репозитории.
OF_THE_OWNER = ("symbiont_data/", "gateway/inbox", "gateway/outbox", "моя.txt", "forecasts.jsonl")


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def marked(name):
    """Всё, что в документе стоит в `кавычках кода`, кроме больших блоков."""
    return [one.strip() for one in re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", read(name), flags=re.S))]


def everywhere(name):
    return [*marked(name), *(line.strip() for block in re.findall(r"```\w*\n(.*?)```", read(name), re.S) for line in block.split("\n"))]


@pytest.mark.parametrize("name", DOCS)
def test_links_lead_somewhere(name):
    links = [link for link in re.findall(r"\]\(([^)#\s]+)", read(name)) if "://" not in link and not link.startswith("mailto:")]
    assert not [link for link in links if not ((ROOT / name).parent / link).exists()]


@pytest.mark.parametrize("name", LIVING)
def test_files_and_names_exist(name):
    lost = []
    for one in marked(name):
        if any(place in one for place in OF_THE_OWNER):
            continue
        if re.fullmatch(r"[\w.-]*(/[\w.-]+)+/?|[\w-]+\.(py|md|json|txt|ini|sh)", one):
            places = (ROOT, (ROOT / name).parent, ROOT / "docs", ROOT / "core" / "sce")
            if "." in one.rpartition("/")[2] + "." * one.endswith("/") or one.startswith(PARTS):
                lost += [one] if not any((place / one).exists() for place in places) else []
        elif re.fullmatch(r"[A-Za-z_][\w.]*(\(\))?", one):
            lost += [one for part in one.removesuffix("()").split(".")
                     if ("_" in part or re.search(r"[a-z][A-Z]", part) or one.endswith("()")) and part not in NAMES]
            if one.endswith("()") and one[:-2].rpartition(".")[2] not in CALLED:
                lost.append(one)
    assert not lost


@pytest.mark.parametrize("name", LIVING)
def test_commands_exist(name):
    """`команда слово`: и команда, и слово известны терминалу."""
    terminal = SOURCES["ui/shell.py"] + SOURCES["core/sce/shell.py"] + SOURCES["ui/menu.py"]
    unknown = []
    for one in everywhere(name):
        words = re.sub(r"\s{2,}.*", "", one).split()
        if len(words) < 2 or words[0] not in Shell.COMMANDS or not re.fullmatch(r"[a-zа-яё-]+", words[1]):
            continue
        if words[0] in ("remember", "memory", "say", "алиас"):                      # дальше любые слова владельца
            continue
        if not re.search(rf"(?<![\w-]){re.escape(words[1])}(?![\w-])", terminal):
            unknown.append(one)
    assert not unknown


def test_every_setting_is_documented_and_every_documented_setting_works():
    known = set(re.findall(r"SYMBIONT_[A-Z0-9_]+", WORKING)) - {"SYMBIONT_POLYGON_KEY"}        # приманка полигона
    told = {setting for name in LIVING for setting in re.findall(r"SYMBIONT_[A-Z0-9_]*[A-Z0-9]\b", read(name))}
    assert told - {"SYMBIONT_P2P"} <= known, told - known
    assert not {setting for setting in known if setting.isupper() and setting not in told and not setting.endswith("_")}


def test_programs_from_the_documents_start_with_their_options():
    options = "\n".join(text for name, text in SOURCES.items() if name.startswith("pgi/sandbox/"))
    for name in LIVING:
        for module, rest in re.findall(r"python3? -m ((?:pgi|gateway)[\w.]*)([^\n`#]*)", read(name)):
            path = module.replace(".", "/")
            assert f"{path}.py" in SOURCES or f"{path}/__main__.py" in SOURCES, (name, module)
            where = options if module.startswith("pgi") else SOURCES[f"{path}.py"]
            assert not [option for option in re.findall(r"--[a-z-]+", rest) if f'"{option}"' not in where], (name, module, rest)
        for script in re.findall(r"python3? ((?:scripts|experiments)/[\w/]+\.py)", read(name)):
            assert script in SOURCES, (name, script)


def test_the_map_of_documents_is_complete():
    index = read("docs/INDEX.md")
    linked = {((ROOT / "docs") / link).resolve() for link in re.findall(r"\]\(([^)#]+)", index)}
    assert not [name for name in DOCS if name != "docs/INDEX.md" and (ROOT / name).resolve() not in linked]


# ============================================================ таблицы

def first_column(name, header):
    table = read(name).partition(header)[2].partition("\n\n")[0]
    return set(re.findall(r"^\| `([^`]+)`", table, re.M))


def test_tables_name_exactly_what_the_code_has():
    assert first_column("docs/QUESTS.md", "| Статус | Что это значит |") == set(QUEST_STATUS_RU)
    states = {value for name, value in vars(evidence_cursor).items() if name.startswith("STATE_")}
    assert first_column("docs/EVIDENCE_DELIVERY.md", "| Состояние | Что значит |") == states
    modules = {path.name for path in (ROOT / "core" / "sce").glob("*.py")} - {"__init__.py"}
    assert first_column("docs/SCE.md", "| Модуль | Раздел концепции | Что делает |") == modules
    fields = re.findall(r"^(\w+)", read("docs/QUESTS.md").partition("Текущий объект Quest содержит:\n\n```text\n")[2].partition("```")[0], re.M)
    assert fields == list(Quest.__dataclass_fields__)
    assert set(re.findall(r"`(economy\.(?:escrow|payment)\w+)`", read("docs/docs/ECONOMY.md"))) == set(
        re.findall(r'"(economy\.(?:escrow|payment)\w+)"', SOURCES["core/economy.py"]))


def test_the_number_of_attacks_is_the_real_one():
    for name in ("docs/pgi/README_RU.md", "ROADMAP.md"):
        assert re.findall(r"(\d+) атак", read(name)) == [str(len(attacks.ALL))], name


# ============================================================ разговоры из README — настоящие

@pytest.fixture
def sim(tmp_path):
    pytest.importorskip("pymorphy3")
    world = borders.make_core(tmp_path)
    provenance.run_as(provenance.OWNER, world.sym.llm_disable)
    yield world.sym
    world.close()


def test_the_session_from_the_readme_is_real(sim):
    talk = [("Дети поехали к бабушке", "Запомнил."), ("где был ребёнок?", "С твоих слов ("), ("где лежит паспорт?", "В памяти этого нет. Расскажи — и я запомню.")]
    for asked, answer in talk:
        assert sim.converse(asked)["response"].startswith(answer)
        for name in ("README.md", "docs/README.ru.md"):
            assert re.search(rf"> {re.escape(asked)}.*\n{re.escape(answer)}", read(name)), (name, asked)


@pytest.mark.parametrize("said, asked, answer", [
    (["машина опять", "не заводится"], "что с машиной?", "машина опять не заводится"),
    (["Ольга лежит", "у неё температура", "38 и 5"], "какая температура у Ольги?", "у Ольги температура 38 и 5"),
    (["купил масло за 120", "ой, за 140"], "сколько стоило масло?", "купил масло за 140"),
    (["nasos opyat gudit"], "что с насосом?", "насос опять гудит"),
    (["паспорт лежит в синей папке"], "где мои документы?", "Думаю, ты об этом"),
])
def test_examples_from_talk_without_a_model_are_real(sim, said, asked, answer):
    for line in said:
        sim.converse(line)
    assert answer in sim.converse(asked)["response"]
    assert answer.split(",")[0] in read("docs/WITHOUT_MODEL.md")
