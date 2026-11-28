import pytest

from app.diagnostics.adapter import DemoAdapter
from app.diagnostics.assessment import (
    MAX_FRAGMENT,
    QUOTE_LENGTH,
    SEARCH_DEPTH,
    CardSet,
    load_cards,
    manual_assessor,
    pick,
    quote,
)
from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import SearchHit, search
from app.main import DEMO_MANIFEST

CODES = [f"F{number:02}" for number in range(1, 15)]
ENGINES = {"ЯМЗ-236М2", "ЯМЗ-536", "ЗМЗ-5234.10", "ЗМЗ-40904.10", "ЗМЗ-40905.10"}
MODEL = "УЧ-ДВС-А"


@pytest.fixture(scope="module")
def knowledge(tmp_path_factory):
    store = KnowledgeStore(tmp_path_factory.mktemp("corpus") / "knowledge.sqlite3")
    store.initialize()
    store.import_manifest(DEMO_MANIFEST)
    return store


def anomaly(code="DEMO_UNCLASSIFIED_SOUND"):
    return DemoAdapter().get_result("demo-vehicle-01", "demo-session-002").model_copy(update={"anomaly_code": code})


def cards(*claims, code="DEMO_UNCLASSIFIED_SOUND"):
    return CardSet.model_validate({"cards": {code: {"title": "Проба", "message": "Проба.", "claims": list(claims)}}})


def technical(answer):
    return [claim for claim in answer.claims if claim.kind != "observation"]


def hit(evidence_id, excerpt):
    return SearchHit(1, evidence_id, MODEL, "demo-manual-a", "demo-1", 1, None, "paragraph", None, None, excerpt, 1.0)


def test_every_fault_code_has_card():
    loaded = load_cards().cards
    assert set(CODES) <= set(loaded)
    titles = [loaded[code].title for code in CODES]
    assert len(set(titles)) == len(CODES)
    for code in CODES:
        card = loaded[code]
        assert f"«{card.title}»" in card.message
        assert card.message.endswith("Вывод о неисправности делает механик после проверок.")
        assert {claim.kind for claim in card.claims} & {"cause", "check"}
        for claim in card.claims:
            assert claim.require, f"{code}: запрос «{claim.query}» без обязательных подстрок"
            assert set(claim.models) <= ENGINES


@pytest.mark.parametrize("code", ["F09", "F12", "F13", "F14"])
def test_fault_without_manual_section_recommends_defect_inspection(knowledge, code):
    answer = manual_assessor(knowledge)(anomaly(code))
    assert answer.disposition == "abstain"
    assert answer.claims == [] and answer.citations == []
    title = load_cards().cards[code].title
    assert f"В руководствах на двигатель {MODEL} нет раздела по отклонению «{title}»" in answer.message
    assert "Рекомендована дефектовка" in answer.message


def test_required_substrings_cut_off_adjacent_fragments(knowledge):
    card = load_cards().cards["F01"]
    assert any(search(knowledge, MODEL, claim.query, SEARCH_DEPTH) for claim in card.claims)
    assert manual_assessor(knowledge)(anomaly("F01")).disposition == "abstain"

    query = "тепловые зазоры клапанов"
    exhaust = {"kind": "norm", "query": query, "require": ["Выпускной клапан", "мм"]}
    answer = manual_assessor(knowledge, cards(exhaust))(anomaly())
    assert [claim.kind for claim in technical(answer)] == ["norm"]
    assert "Выпускной клапан" in technical(answer)[0].text
    absent = {"kind": "norm", "query": query, "require": ["Выпускной клапан", "гидронатяжитель"]}
    assert manual_assessor(knowledge, cards(absent))(anomaly()).disposition == "abstain"


def test_one_fragment_serves_one_claim(knowledge):
    row = {"kind": "norm", "query": "тепловой зазор впускного клапана", "require": ["Впускной клапан"]}
    answer = manual_assessor(knowledge, cards(row, {**row, "kind": "check"}))(anomaly())
    assert [claim.kind for claim in technical(answer)] == ["norm"]
    assert len(answer.citations) == 1


def test_claim_can_be_limited_to_engine_models(knowledge):
    row = {"kind": "norm", "query": "тепловой зазор впускного клапана", "require": ["Впускной клапан"]}
    assert manual_assessor(knowledge, cards({**row, "models": ["УЧ-ДВС-Б"]}))(anomaly()).disposition == "abstain"
    assert manual_assessor(knowledge, cards({**row, "models": [MODEL]}))(anomaly()).disposition == "answer"


def test_long_fragment_is_quoted_from_required_substring():
    filler = "Соседняя строка таблицы про другой узел. " * 30
    text = f"{filler}Стук  клапанов: проверьте\nзазор щупом. {filler}"
    cut = quote(text, ["стук клапанов", "зазор"])
    assert cut.startswith("… Стук клапанов: проверьте зазор щупом.") and cut.endswith(" …")
    assert len(cut) <= QUOTE_LENGTH + 4
    assert cut[2:-2] in " ".join(text.split())
    assert quote("Короткий  фрагмент\nцеликом.", ["фрагмент"]) == "Короткий фрагмент целиком."


def test_oversized_fragment_and_used_fragment_are_skipped():
    broken = hit("e1", "зазор клапанов " * (MAX_FRAGMENT // 10))
    good = hit("e2", "Тепловой зазор клапанов проверяют на холодном двигателе.")
    assert pick([broken, good], ["зазор клапанов"], set()) is good
    assert pick([broken, good], ["зазор клапанов"], {"e2"}) is None
    assert pick([good], ["ЗАЗОР  клапанов", "двигателе"], set()) is good


def test_capital_yo_matches_plain_e():
    good = hit("e1", "ЁМКОСТЬ системы смазки.")
    assert pick([good], ["емкость системы"], set()) is good


def test_quote_without_spaces_keeps_length_limit():
    cut = quote("а" * (QUOTE_LENGTH + 100), ["а"])
    assert cut == "а" * QUOTE_LENGTH + " …"


def synthetic_manual(tmp_path, model, *texts):
    from app.knowledge.extract import Fragment
    from app.knowledge.registry import DocumentMeta

    store = KnowledgeStore(tmp_path / "synthetic.sqlite3")
    store.initialize()
    with store.connect() as db:
        meta = DocumentMeta("РК", "1", "РК", (model,), "approved")
        db.execute("INSERT INTO documents VALUES ('РК', '1', 'РК', 'approved', 'РК', '', 12)")
        store._update_meta(db, meta)
        store._insert_fragments(db, meta, [Fragment("paragraph", 3 + n, None, 1, text) for n, text in enumerate(texts)])
        store._index(db, "РК", "1")
    return store


@pytest.mark.parametrize(("code", "model", "kind", "text"), [
    # Таблица «причина — способ устранения» разобрана одним фрагментом, а фрагмент служит одному утверждению:
    # проверка или ремонт для модели стоят в карточке раньше общей причины, иначе процедуры в заключении нет.
    ("F03", "ЗМЗ-5234.10", "check",
     "Двигатель перегревается Неисправен учебный термостат Снять термостат и проверить его работу, "
     "при необходимости заменить"),
    ("F02", "ЯМЗ-236М2", "repair",
     "Пониженное давление масла в системе смазки Загрязнение учебного фильтра Промыть фильтрующий элемент"),
    ("F03", "ЯМЗ-236М2", "check",
     "При нарушении температурного режима проверить исправность термостатов и их учебных прокладок."),
    ("F03", "ЯМЗ-536", "repair", "16.8 Неисправен водяной насос Заменить водяной насос учебного стенда"),
    ("F06", "ЗМЗ-5234.10", "repair",
     "Чрезмерный износ или разрушение накладок учебного диска Заменить ведомый диск"),
])
def test_customer_engine_gets_procedure_from_troubleshooting_fragment(tmp_path, code, model, kind, text):
    store = synthetic_manual(tmp_path, model, text)
    result = anomaly(code).model_copy(update={"engine_model": model})
    answer = manual_assessor(store)(result)
    assert answer.disposition == "answer"
    assert [(claim.kind, claim.text) for claim in technical(answer)] == [(kind, text)]
    # Чужой модели эта процедура не подставляется.
    other = "ЗМЗ-40904.10"
    foreign = manual_assessor(synthetic_manual(tmp_path / "other", other, text))(
        result.model_copy(update={"engine_model": other})
    )
    assert kind not in [claim.kind for claim in foreign.claims]
