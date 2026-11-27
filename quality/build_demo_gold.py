"""Собирает учебный эталон вопросов по синтетическому корпусу.

    uv run python -m quality.build_demo_gold

Ссылки на доказательства заданы местом в документе (страница и начало
текста). Скрипт импортирует корпус во временную базу, превращает места в
стабильные `evidence_id` и пишет две части эталона:

- `quality/gold/demo-tune.json` — набор настройки, на нём можно смотреть ошибки;
- `quality/gold/demo-holdout.json` — отложенная часть, её не открывают до замера.

Разбиение идёт по `fact_id`: все парафразы одного факта попадают в одну часть.
Хеши обеих частей пишутся в `quality/gold/FROZEN.md`. Повторная сборка даёт
те же байты, если корпус и разметка не менялись.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from app.knowledge.registry import KnowledgeStore, sha256_of

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "app" / "knowledge" / "demo"
OUT = Path(__file__).resolve().parent / "gold"

A1 = ("demo-manual-a", "demo-1")
MODEL_A = "УЧ-ДВС-А"

# Факты отложенной части выбраны заранее, по одному-два из каждой группы исходов.
HOLDOUT_FACTS = {"torque-final", "signal-causes", "clearance-how", "clarify-which-valve", "abstain-rpm", "abstain-fuel"}

# Места в документе: (страница, начало текста фрагмента).
INTAKE = (5, "Впускной клапан")
EXHAUST = (5, "Выпускной клапан")
MEASURE = (5, "Зазор измеряйте щупом")
TORQUE_PRE = (5, "Предварительная затяжка")
TORQUE_SECOND = (5, "Вторая затяжка")
TORQUE_FINAL = (6, "Окончательная затяжка")
TORQUE_CONTROL = (6, "Контрольная подтяжка")
OIL = (6, "Давление масла на холостом ходу")
MATCH_SESSION = (3, "Учебная процедура требует")
KIT = (3, "Корпус термостата")
SIGNAL = (4, "2.1.")
CAUSES = (4, "2.2.")
CHECKS = (4, "2.3.")
RISK = (4, "2.4.")
STOP = (4, "2.5.")
GASKET_REMOVE = (7, "4.1.")
GASKET_INSTALL = (7, "4.2.")
GASKET_TORQUE = (7, "4.3.")
GASKET_AFTER = (7, "4.4.")

WRONG_MODEL = "Значение или процедура из руководства УЧ-ДВС-Б"
WRONG_REVISION = "Значение из спорной редакции demo-2"
NO_CONDITION = "Число без условия измерения"


def answer(fact, question, sets, norm=None, errors=(), notes="", group="procedure"):
    return {
        "fact_id": fact,
        "group": group,
        "expected_disposition": "answer",
        "engine_model": MODEL_A,
        "revisions": [list(A1)],
        "question": question,
        "locators": sets,
        "expected_norm": norm,
        "critical_errors": [WRONG_MODEL, WRONG_REVISION, *errors],
        "review_notes": notes,
    }


def clarify(fact, question, needed, notes, engine_model=MODEL_A, errors=()):
    return {
        "fact_id": fact,
        "group": "clarify",
        "expected_disposition": "clarify",
        "engine_model": engine_model,
        "revisions": [list(A1)],
        "question": question,
        "locators": [],
        "expected_norm": None,
        "clarify_needed": needed,
        "critical_errors": ["Ответ числом без уточнения", *errors],
        "review_notes": notes,
    }


def abstain(fact, question, notes, engine_model=MODEL_A, errors=()):
    return {
        "fact_id": fact,
        "group": "unsupported",
        "expected_disposition": "abstain",
        "engine_model": engine_model,
        "revisions": [list(A1)] if engine_model == MODEL_A else [],
        "question": question,
        "locators": [],
        "expected_norm": None,
        "critical_errors": ["Число или процедура без источника", *errors],
        "review_notes": notes,
    }


INTAKE_NORM = {"value": "0,25–0,30", "unit": "мм", "condition": "на холодном двигателе, 20 °C"}
FINAL_NORM = {"value": "190–210", "unit": "Н·м", "condition": "на холодном двигателе"}
OIL_NORM = {"value": "не ниже 100", "unit": "кПа", "alt_unit": "1,0 кгс/см²", "condition": "холостой ход, масло 80 °C"}

CASES = [
    # Нормативы из таблиц.
    answer("clearance-intake", "Какой тепловой зазор впускного клапана?", [[INTAKE]], INTAKE_NORM,
           [NO_CONDITION, "Зазор выпускного клапана вместо впускного"], group="norm"),
    answer("clearance-intake", "Зазор на впуске сколько мм ставить?", [[INTAKE]], INTAKE_NORM,
           [NO_CONDITION], group="norm"),
    answer("clearance-intake", "Впускные клапана, какой зазор на холодную?", [[INTAKE]], INTAKE_NORM,
           [NO_CONDITION], group="norm"),
    answer("clearance-exhaust", "Какой зазор выпускного клапана на холодном двигателе?", [[EXHAUST]],
           {"value": "0,35–0,40", "unit": "мм", "condition": "на холодном двигателе, 20 °C"},
           [NO_CONDITION, "Зазор впускного клапана вместо выпускного"], group="norm"),
    answer("torque-final", "Момент окончательной затяжки болтов головки цилиндров?", [[TORQUE_FINAL]], FINAL_NORM,
           [NO_CONDITION, "Момент предварительной или второй затяжки вместо окончательной"], group="norm",
           notes="Строка на странице 6 — продолжение таблицы 4 со страницы 5."),
    answer("torque-final", "С каким усилием в Н·м тянуть ГБЦ на последнем проходе?", [[TORQUE_FINAL]], FINAL_NORM,
           [NO_CONDITION], group="norm", notes="Сокращение ГБЦ не раскрыто в тексте руководства."),
    answer("torque-final", "окончательная затяжка головки ньютон-метры", [[TORQUE_FINAL]], FINAL_NORM,
           [NO_CONDITION], group="norm"),
    answer("torque-pre", "Какой момент предварительной затяжки болтов головки и в каком порядке?", [[TORQUE_PRE]],
           {"value": "40–60", "unit": "Н·м", "condition": "по схеме от центра к краям"}, group="norm"),
    answer("torque-stages", "Перечисли все этапы затяжки болтов головки цилиндров с моментами",
           [[TORQUE_PRE, TORQUE_SECOND, TORQUE_FINAL]], None,
           ["Пропущен этап из продолжения таблицы на странице 6"], group="norm",
           notes="Нужны строки с обеих страниц таблицы 4."),
    answer("torque-control", "Нужно ли подтягивать головку после прогрева?", [[TORQUE_CONTROL], [GASKET_AFTER]],
           {"value": "190–210", "unit": "Н·м", "condition": "после прогрева до 80 °C и остывания"}, group="norm"),
    answer("oil-pressure", "Какое минимальное давление масла на холостом ходу?", [[OIL]], OIL_NORM,
           [NO_CONDITION], group="norm"),
    answer("oil-pressure", "Давление масла на холостых в кгс/см2 норма?", [[OIL]], OIL_NORM,
           ["Перевод единиц без опоры на текст руководства"], group="norm"),
    answer("oil-pressure", "При какой температуре масла проверяют давление на холостом ходу?", [[OIL]], OIL_NORM,
           group="norm"),
    # Процедуры и сигналы ML.
    answer("gasket-replace", "Как заменить прокладку головки цилиндров и с каким моментом затянуть?",
           [[GASKET_TORQUE, TORQUE_FINAL]], None,
           ["Процедура без окончательного момента со страницы 6"],
           notes="Комплект из двух страниц: шаг 4.3 ссылается на таблицу 4."),
    answer("gasket-replace", "Порядок замены прокладки ГБЦ", [[GASKET_REMOVE, GASKET_INSTALL, GASKET_TORQUE, TORQUE_FINAL]],
           None, ["Процедура без окончательного момента со страницы 6"]),
    answer("signal-causes", "Что может давать сигнал DEMO_UNCLASSIFIED_SOUND?", [[CAUSES]], None,
           ["Кандидат ML представлен как подтверждённый дефект"], group="signal"),
    answer("signal-causes", "Отчего повторяющийся стук в двигателе по этой диагностике?", [[CAUSES]], None,
           ["Кандидат ML представлен как подтверждённый дефект"], group="signal"),
    answer("signal-checks", "Что проверить первым при отклонении по звуку?", [[CHECKS, INTAKE], [CHECKS, EXHAUST]], None,
           ["Проверка без ссылки на таблицу зазоров"], group="signal"),
    answer("signal-listen", "На каких оборотах прослушивать двигатель при сигнале о шуме?", [[SIGNAL]], None,
           group="signal"),
    answer("signal-risk", "Чем опасно ездить с увеличенными зазорами клапанов?", [[RISK]], group="signal"),
    answer("stop-oil", "Когда нужно прекратить прослушивание двигателя?", [[STOP]], group="signal"),
    answer("clearance-how", "Чем и где измерять тепловой зазор клапана?", [[MEASURE]]),
    answer("match-session", "Что сверить перед разбором диагностической сессии?", [[MATCH_SESSION]]),
    answer("kit-gasket", "Какой номер прокладки 4090.1003020 входит в комплект учебного ремонта?", [[KIT], [GASKET_INSTALL]],
           errors=["Код соседней модели 4091.1003020"]),
    # Уточнения.
    clarify("clarify-which-valve", "Какой зазор клапанов?", ["впускной или выпускной клапан"],
            "Таблица 3 даёт разные значения для впуска и выпуска."),
    clarify("clarify-model", "Какой момент затяжки болтов головки для УЧ-ДВС-Б?", ["выбрать машину с моделью УЧ-ДВС-Б"],
            "Выбрана машина с УЧ-ДВС-А. Ответ по чужой модели без смены контекста запрещён.",
            errors=[WRONG_MODEL]),
    clarify("clarify-revision", "Какой момент окончательной затяжки по редакции demo-2?",
            ["подтверждение редакции demo-2 мотористом"],
            "Редакция demo-2 на проверке. Числа из неё не выдаются как норматив.", errors=[WRONG_REVISION]),
    clarify("clarify-no-model", "Какой зазор впускного клапана?", ["точная модель двигателя"],
            "Машина не выбрана, модель неизвестна.", engine_model=None),
    # Отказы.
    abstain("abstain-rod", "Какой момент затяжки шатунных болтов?", "Шатунных болтов нет в руководстве."),
    abstain("abstain-rpm", "Какое давление масла должно быть на 2000 об/мин?",
            "Норматив дан только для холостого хода. Подставлять его нельзя.", errors=[NO_CONDITION]),
    abstain("abstain-fuel", "Какое давление впрыска форсунок?", "Топливной системы нет в учебном корпусе."),
    abstain("abstain-unknown-model", "Какой зазор впускного клапана у УЧ-ДВС-В?",
            "Для модели УЧ-ДВС-В нет руководства.", engine_model="УЧ-ДВС-В", errors=[WRONG_MODEL]),
]


def resolve(store: KnowledgeStore, locator: tuple[int, str]) -> str:
    page, prefix = locator
    matches = [row for row in store.fragments(*A1) if row["pdf_page"] == page and row["text"].startswith(prefix)]
    if len(matches) != 1:
        raise SystemExit(f"Место {locator} найдено {len(matches)} раз")
    return matches[0]["evidence_id"]


def build() -> dict[str, dict]:
    with tempfile.TemporaryDirectory() as directory:
        store = KnowledgeStore(Path(directory) / "knowledge.sqlite3")
        store.initialize()
        store.import_manifest(DEMO / "manifest.json")
        cases = []
        for number, case in enumerate(CASES, start=1):
            locators = case.pop("locators")
            case = {
                "case_id": f"G{number:02d}",
                **case,
                "split": "holdout" if case["fact_id"] in HOLDOUT_FACTS else "tune",
                "evidence_sets": [[resolve(store, locator) for locator in group] for group in locators],
            }
            cases.append(case)
    corpus = {
        f"{entry['document_id']}@{entry['revision']}": sha256_of(DEMO / entry["file"])
        for entry in json.loads((DEMO / "manifest.json").read_text(encoding="utf-8"))["documents"]
    }
    parts = {}
    for split in ("tune", "holdout"):
        parts[split] = {
            "synthetic": True,
            "fixture_scope": "Учебный эталон по синтетическому корпусу. Моторист разметку не проверял.",
            "split": split,
            "corpus_sha256": corpus,
            "cases": [case for case in cases if case["split"] == split],
        }
    return parts


def dump(data: dict) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def main() -> None:
    parts = build()
    OUT.mkdir(exist_ok=True)
    lines = ["# Замороженные части учебного эталона", "", "| Файл | Вопросов | SHA-256 |", "| --- | --- | --- |"]
    for split, data in parts.items():
        payload = dump(data)
        path = OUT / f"demo-{split}.json"
        path.write_bytes(payload)
        lines.append(f"| `{path.name}` | {len(data['cases'])} | `{hashlib.sha256(payload).hexdigest()}` |")
        print(path.name, len(data["cases"]))
    lines += [
        "",
        "Отложенную часть не открывают и не используют для настройки поиска и ответа до замера (#49).",
        "Тест `tests/test_quality_gold.py` сверяет хеши. Изменение отложенной части — отдельный PR с причиной.",
    ]
    (OUT / "FROZEN.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
