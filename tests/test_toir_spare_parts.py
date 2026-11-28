import pytest

from app.diagnostics.models import Answer, Citation, Claim
from app.workorders.context import current_actor
from app.workorders.draft import build_draft, confirm_draft
from app.workorders.models import Check, DefectRequest, Draft
from app.workorders.parts import extract_spare_parts
from app.workorders.toir import ticket_request
from test_toir_adapter import MANUALS, citation, diagnostic


def check(instruction, *excerpts):
    return Check(instruction=instruction, citations=[
        Citation.model_validate(citation(i) | {"excerpt": excerpt}) for i, excerpt in enumerate(excerpts, 1)
    ])


@pytest.mark.parametrize(("excerpt", "parts"), [
    ("Проверить натяжение ремня привода генератора и подшипник ролика.",
     ["Ремень привода генератора", "Подшипник ролика"]),
    ("Натянуть ремень привода вентилятора и насоса ГУР.", ["Ремень привода вентилятора и насоса ГУР"]),
    ("На стенде натяжение ремня привода агрегатов регулировать прокладками.", ["Ремень привода агрегатов"]),
    ("Заменить ролик натяжной, направляющий ролик и щётки генератора.",
     ["Натяжной ролик", "Направляющий ролик", "Щётки генератора"]),
    ("Заменяемые детали: прокладка ГБЦ, прокладка клапанной крышки и уплотнительное кольцо.",
     ["Прокладка головки блока цилиндров", "Прокладка клапанной крышки", "Уплотнительное кольцо"]),
    ("Осмотреть выпускные клапаны, пружины клапанов и гидротолкатели.",
     ["Выпускной клапан", "Пружина клапана", "Гидротолкатель клапана"]),
    ("Проверить цепь ГРМ, гидронатяжитель, башмак натяжителя цепи и успокоитель цепи.",
     ["Цепь ГРМ", "Гидронатяжитель цепи", "Башмак натяжителя цепи", "Успокоитель цепи"]),
    ("Заменить звёздочку привода ГРМ и сальник.", ["Звёздочка привода ГРМ", "Сальник"]),
    ("Осмотреть крышку заливной горловины и шланг системы охлаждения.",
     ["Крышка заливной горловины", "Шланг системы охлаждения"]),
    ("Проверить термостат, водяной насос и датчик температуры охлаждающей жидкости.",
     ["Термостат", "Водяной насос", "Датчик температуры ОЖ"]),
    ("Проверить редукционный клапан системы смазки, масляный насос и масляный фильтр.",
     ["Редукционный клапан системы смазки", "Масляный насос", "Масляный фильтр"]),
    ("При неисправном датчике проверить давление масла.", ["Датчик давления масла"]),
    ("Осмотреть ведомый диск сцепления, фрикционные накладки и корзину сцепления.",
     ["Ведомый диск сцепления", "Фрикционная накладка", "Нажимной диск сцепления"]),
    ("Проверить муфту выключения сцепления и выжимной подшипник.",
     ["Муфта выключения сцепления", "Подшипник выключения сцепления"]),
    ("Осмотреть подшипник КПП, сальник КПП и синхронизатор.",
     ["Подшипник КПП", "Сальник КПП", "Синхронизатор КПП"]),
    ("Проверить форсунки и ТНВД. Заменить топливный фильтр.", ["Топливная форсунка", "ТНВД", "Топливный фильтр"]),
    ("Электробензонасос заменить. Проверить регулятор давления топлива.",
     ["Электробензонасос", "Регулятор давления топлива"]),
    ("Проверьте катушки зажигания, свечи зажигания и высоковольтные провода.",
     ["Катушка зажигания", "Свеча зажигания", "Высоковольтный провод"]),
    ("Проверить турбокомпрессор. Заменить прокладку выпускного коллектора.",
     ["Турбокомпрессор", "Прокладка выпускного коллектора"]),
    ("Проверить клапан EGR и воздушный фильтр.", ["Клапан рециркуляции отработавших газов", "Воздушный фильтр"]),
    ("Проверить компрессор пневмотормозов и насос гидроусилителя руля.",
     ["Компрессор пневмотормозов", "Насос ГУР"]),
])
def test_parts_in_synthetic_manual_procedures(excerpt, parts):
    assert extract_spare_parts([check("Выполнить работу по руководству.", excerpt)]) == parts


def test_unrelated_mentions_and_uncited_work_are_excluded():
    instruction = "Заменить термостат и катушку зажигания."
    assert extract_spare_parts([
        check(instruction),
        check(instruction, "Термостат расположен спереди. Проверить давление масла."),
        check(instruction, "Проверить микротермостат и термостатический элемент."),
        check(instruction, "Заменить крепёж термостата. Не заменять воздушный фильтр."),
        check(instruction, "Турбокомпрессор проверять не требуется."),
        check(instruction, "Замена термостата не требуется."),
        check(instruction, "Рядом с термостатом проверить кронштейн. Здесь расположен генератор, заменить кронштейн."),
        check(instruction, "Проверить форсунки охлаждения поршней."),
    ]) == []


def test_deduplication_cap_and_instruction_priority_within_its_own_citations():
    first = "Заменить термостат, ТНВД, электробензонасос, воздушный фильтр и топливный фильтр."
    second = "Заменить свечи зажигания, масляный фильтр, сальник и водяной насос."
    work = check("Проверить водяной насос и термостат.", first, second)
    assert extract_spare_parts([work, work]) == [
        "Водяной насос", "Термостат", "ТНВД", "Электробензонасос", "Воздушный фильтр", "Топливный фильтр",
        "Свеча зажигания", "Масляный фильтр",
    ]


def test_confirmed_parts_reach_ticket_and_legacy_payloads_still_load():
    result = diagnostic()
    work = check("Проверить форсунки.", "Выполнить тест форсунок. Проверить ТНВД.")
    answer = Answer(result_id=result.result_id, disposition="answer", message="Учебная проверка.",
                    claims=[Claim(kind="check", text=work.instruction, citation_ids=[work.citations[0].citation_id])],
                    citations=work.citations)
    draft = build_draft(result, answer, "Заменить термостат.", None)
    confirmed = confirm_draft(result, draft, 1, current_actor())
    ticket = ticket_request(confirmed.model_dump(), result, MANUALS)
    assert draft.spare_parts == confirmed.spare_parts == ticket.spare_parts == ["Топливная форсунка", "ТНВД"]
    assert Draft.model_validate(draft.model_dump(exclude={"spare_parts"})).spare_parts == []
    old = confirmed.model_dump(exclude={"spare_parts"})
    assert DefectRequest.model_validate(old).spare_parts == ticket_request(old, result, MANUALS).spare_parts == []
