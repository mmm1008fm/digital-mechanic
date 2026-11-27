"""Вердикт по отклонению (F3) и заявка в ТОиР (F7): риск и рекомендация с источником,
название неисправности в заключении, номер ТОиР в чате, работы без строк оглавления."""

import pytest
from agent_support import SESSIONS, chat, demo_client, demo_knowledge
from test_defect_preview import CITATIONS, put
from test_defect_requests import confirm
from test_toir_adapter import confirmed, diagnostic
from test_toir_delivery import MANUAL, FaultAdapter, Toir, app

from app.diagnostics.adapter import demo_result
from app.diagnostics.assessment import abstaining_assessor, pick, without_content
from app.diagnostics.models import Answer, Claim
from app.diagnostics.presentation import MESSAGES, MORE_BELOW, present_result
from app.knowledge.search import SearchHit
from app.workorders.draft import build_draft, engine_manuals, works
from app.workorders.models import ManualRef
from app.workorders.toir import NO_MANUAL_REFERENCE, ticket_request

CONTENTS = (
    "26 Дополнительные работы . . . . . . . . . . . . . . .. . . 26 Сезонное техническое обслуживание . . . . . 27 "
    "ПРОВЕРКА И РЕГУЛИРОВКА УГЛА ОПЕРЕЖЕНИЯ ВПРЫСКИВАНИЯ ТОПЛИВА . . . . . . 28"
)
HEADING = "Снятие трубки рециркуляции"
STEP = "2. Проверить исправность генератора по амперметру."
RISK = "Не пускать двигатель при незаполненной системе питания: это может привести к выходу насоса из строя."
SESSION = f"{SESSIONS}/demo-session-002"


@pytest.fixture(autouse=True)
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGITAL_MECHANIC_KNOWLEDGE_DB", str(tmp_path / "knowledge.sqlite3"))
    monkeypatch.delenv("MOCK_TOIR_URL", raising=False)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "snapshots.sqlite3"


def answer(*claims: tuple[str, str]) -> Answer:
    return Answer(
        result_id="demo-result-002",
        disposition="answer",
        message="Учебное заключение.",
        claims=[Claim(kind=kind, text=text, citation_ids=["demo-citation-1"]) for kind, text in claims],
        citations=CITATIONS[:1],
    )


def fault(title: str | None = "Дизельная топливоподача"):
    return demo_result(2, "anomaly").model_copy(update={"anomaly_code": "F08", "anomaly_title": title})


def hit(rank: int, excerpt: str) -> SearchHit:
    return SearchHit(rank, f"evidence-{rank}", "УЧ-ДВС-А", "demo-manual-a", "demo-1", 3, "1", "paragraph", None, None, excerpt, 0.0)


@pytest.mark.parametrize(
    ("text", "empty"),
    [
        (CONTENTS, True),
        (HEADING, True),
        ("Система рециркуляции отработавших газов (    EGR)", True),
        ("… Снятие компрессора  пневматического  тормоза", True),
        (STEP, False),
        ("– если стук не прекратился, повторить цикл до 5 раз;", False),
        ("Проверить натяжение ремня", False),
        ("Таблица 3. Причины неисправности: 41.1 Изношены или сломаны Заменить вышедшие из строя", False),
        ("Насос гидроусилителя руля устанавливать заглушками к верху! (как показано на рисунке 2)", False),
        (RISK, False),
    ],
)
def test_contents_lines_and_bare_headings_carry_no_content(text, empty):
    assert without_content(text) is empty


def test_assessment_skips_contents_line_and_takes_next_fragment():
    section = "ПРОВЕРКА И РЕГУЛИРОВКА УГЛА ОПЕРЕЖЕНИЯ ВПРЫСКИВАНИЯ ТОПЛИВА Вращать коленчатый вал по часовой стрелке."
    hits = [hit(1, CONTENTS), hit(2, "ПРОВЕРКА И РЕГУЛИРОВКА УГЛА ОПЕРЕЖЕНИЯ"), hit(3, section)]
    assert pick(hits, ["ПРОВЕРКА И РЕГУЛИРОВКА УГЛА ОПЕРЕЖЕНИЯ"], set()).excerpt == section
    assert pick(hits[:2], ["ПРОВЕРКА И РЕГУЛИРОВКА УГЛА ОПЕРЕЖЕНИЯ"], set()) is None


def test_works_drop_contents_lines_and_headings():
    found = works(fault(), answer(("check", CONTENTS), ("check", STEP), ("repair", HEADING)))
    assert [work.instruction for work in found] == [STEP]
    # Проверок с содержанием нет: работы берутся из следующего типа утверждений.
    found = works(fault(), answer(("check", CONTENTS), ("repair", HEADING), ("cause", "Причина: ранний впрыск топлива.")))
    assert [work.instruction for work in found] == ["Проверить возможную причину по руководству: Причина: ранний впрыск топлива."]


def test_only_contents_line_leaves_manual_inspection():
    """Пример заказчика M333YK47 / S-0005 / F08: единственной проверкой была строка оглавления."""
    assessment = answer(("check", CONTENTS))
    [work] = works(fault(), assessment)
    assert work.citations == [] and work.manuals == []
    assert work.instruction.startswith("Ручная дефектовка по коду F08 «Дизельная топливоподача». Ссылки на руководство нет")
    draft = build_draft(fault(), assessment, None, None)
    assert (draft.priority, draft.checks) == ("manual_assessment", [work])


def test_conclusion_names_fault_from_diagnostics():
    summary = build_draft(fault(), answer(("check", STEP)), "Стук на холостых", None).summary
    assert summary == (
        "Предполагаемая неисправность по акустической диагностике: F08 «Дизельная топливоподача». "
        "Акустическое отклонение двигателя УЧ-ДВС-А в сессии demo-session-002. Замечание механика: Стук на холостых"
    )
    # Название, похожее на команду, отсев убирает: в заключении остаётся код.
    screened = build_draft(fault(None), answer(("check", STEP)), None, None).summary
    assert screened.startswith("Предполагаемая неисправность по акустической диагностике: F08. Акустическое")


def test_conclusion_reaches_toir_with_fault_title(path):
    toir = Toir()
    with app(path, toir) as client:
        put(client, None)
        body = confirm(client, 1).json()
    assert body["ticket_id"] == "TKT-0001"
    assert toir.sent[0]["conclusion"] == body["payload"]["summary"]
    assert toir.sent[0]["conclusion"].startswith("Предполагаемая неисправность по акустической диагностике: F08.")


def test_ticket_without_section_names_engine_manuals_from_first_page():
    manuals = [ManualRef(document_id="demo-training-document", document_revision="demo-1")]
    work = works(fault(), abstaining_assessor(fault()), manuals)[0]
    assert "Ссылки на раздел руководства нет" in work.instruction
    assert work.instruction.endswith("указано целиком, с первой страницы: demo-training-document.")
    request = confirmed(checks=[work.model_dump(mode="json")], priority="manual_assessment")
    ticket = ticket_request(request, diagnostic(), {"demo-training-document": "УЧ-ДВС-А РЭ"})
    assert ticket.model_dump()["references"] == [{"manual": "УЧ-ДВС-А РЭ", "pdf_page": 1}]
    assert ticket.operations == [work.instruction]
    # Двигатель без утверждённого руководства: документ не называется.
    bare = works(fault(), abstaining_assessor(fault()))[0]
    request = confirmed(checks=[bare.model_dump(mode="json")], priority="manual_assessment")
    assert ticket_request(request, diagnostic(), {}).model_dump()["references"] == [
        {"manual": NO_MANUAL_REFERENCE, "pdf_page": 1}
    ]


def test_engine_manuals_lists_approved_documents(tmp_path):
    knowledge = demo_knowledge(tmp_path)
    assert [manual.document_id for manual in engine_manuals(knowledge, "УЧ-ДВС-А")] == ["demo-manual-a", "demo-scan-a"]
    assert engine_manuals(knowledge, "НЕТ-ТАКОГО") == []


def test_verdict_takes_risk_and_recommendation_from_cited_claims():
    view = present_result(fault(), answer(("cause", "Причина: ранний впрыск."), ("risk", RISK), ("check", STEP), ("repair", HEADING)))
    verdict = view.verdict
    assert (verdict.anomaly_code, verdict.anomaly_title, verdict.confidence) == ("F08", "Дизельная топливоподача", 0.61)
    assert [(part.source, part.text, part.citations) for part in verdict.risk] == [("manual", RISK, CITATIONS[:1])]
    assert [(part.source, part.text, part.citations) for part in verdict.recommendation] == [("manual", STEP, CITATIONS[:1])]
    assert view.message == (
        f"{MESSAGES['anomaly']} Риск по руководству demo-manual-a, стр. 3: «{RISK}». "
        f"Рекомендация по руководству demo-manual-a, стр. 3: «{STEP}». {MORE_BELOW}"
    )


def test_verdict_without_cited_claims_says_so_and_marks_diagnostic_advice():
    # Причина со ссылкой есть, но риска и проверки нет; заголовок и оглавление рекомендацией не становятся.
    view = present_result(fault(), answer(("cause", "Причина: ранний впрыск."), ("check", CONTENTS), ("repair", HEADING)))
    [risk] = view.verdict.risk
    assert (risk.source, risk.citations) == ("none", [])
    assert risk.text == "В руководствах на двигатель УЧ-ДВС-А сведений о риске по этому отклонению не найдено."
    missing, advice = view.verdict.recommendation
    assert (missing.source, advice.source, advice.citations) == ("none", "diagnostic", [])
    assert advice.text.startswith("По данным диагностики, а не руководства: сервис отнёс запись к типу F08 «Дизельная")
    assert "по руководству" not in view.message and MORE_BELOW not in view.message
    assert view.message == (
        f"{MESSAGES['anomaly']} Риск: в руководствах на двигатель УЧ-ДВС-А сведений о риске по этому отклонению "
        "не найдено. Рекомендация: в руководствах на двигатель УЧ-ДВС-А порядка проверки по этому отклонению "
        f"не найдено. {advice.text}"
    )


def test_repair_is_recommended_when_manual_has_no_check():
    repair = "Отрегулировать угол опережения впрыскивания топлива."
    view = present_result(fault(), answer(("repair", repair)))
    assert [(part.source, part.text) for part in view.verdict.recommendation] == [("manual", repair)]
    assert view.verdict.risk[0].source == "none"
    assert "Рекомендация по руководству demo-manual-a, стр. 3" in view.message and MORE_BELOW in view.message


@pytest.mark.parametrize(("number", "state"), [(1, "normal"), (3, "retry_recording"), (4, "retry_recording"), (5, "review_recording")])
def test_no_verdict_without_usable_anomaly(number, state):
    status = "normal" if number == 1 else "check_failed" if number == 3 else "anomaly"
    quality = {1: "pass", 3: "fail", 4: "fail", 5: "unknown"}[number]
    view = present_result(demo_result(number, status, quality, "DEMO_BACKGROUND_NOISE" if quality == "fail" else None))
    assert (view.state, view.verdict, view.message) == (state, None, MESSAGES[state])


def test_demo_session_shows_manual_risk_with_page(path):
    with app(path, None, assessor=None, code="DEMO_UNCLASSIFIED_SOUND") as client:
        view = client.get(SESSION).json()
    verdict = view["verdict"]
    assert {part["source"] for part in verdict["risk"]} == {"manual"} and len(verdict["risk"]) == 2
    assert all(part["citations"] and part["citations"][0]["excerpt"] == part["text"] for part in verdict["risk"])
    assert {part["source"] for part in verdict["recommendation"]} == {"manual"}
    page = verdict["risk"][0]["citations"][0]["pdf_page"]
    assert f"Риск по руководству demo-manual-a, стр. {page}: «" in view["message"]
    assert "Ещё выдержек: 1." in view["message"] and view["ticket_id"] is None


def test_chat_and_session_report_toir_ticket_after_confirmation(tmp_path):
    knowledge = demo_knowledge(tmp_path)
    toir = Toir()
    with demo_client(tmp_path, knowledge, adapter=FaultAdapter(), toir=toir.client()) as client:
        preview = chat(client, "Создай заявку").json()["preview"]
        assert toir.sent == []
        body = {"result_id": preview["result_id"], "preview_revision": preview["preview_revision"]}
        created = client.post(f"{SESSION}/defect-requests", json=body).json()
        assert (created["ticket_id"], len(toir.sent)) == ("TKT-0001", 1)

        reply = chat(client, "Создай заявку").json()
        assert reply["preview"] is None
        assert (reply["confirmed_request_id"], reply["confirmed_ticket_id"]) == (created["request_id"], "TKT-0001")
        expected = f"Заявка TKT-0001 создана в ТОиР по этому результату. Номер в приложении: {created['request_id']}."
        assert reply["answer"]["message"] == expected and reply["tools"][0]["detail"] == expected
        view = client.get(SESSION).json()
        assert (view["defect_request_id"], view["ticket_id"]) == (created["request_id"], "TKT-0001")
        assert len(toir.sent) == 1


def test_chat_reports_local_request_without_toir(tmp_path):
    knowledge = demo_knowledge(tmp_path)
    with demo_client(tmp_path, knowledge) as client:
        preview = chat(client, "Создай заявку").json()["preview"]
        body = {"result_id": preview["result_id"], "preview_revision": preview["preview_revision"]}
        created = client.post(f"{SESSION}/defect-requests", json=body).json()
        reply = chat(client, "Создай заявку").json()
        assert (reply["confirmed_request_id"], reply["confirmed_ticket_id"]) == (created["request_id"], None)
        assert reply["answer"]["message"] == (
            f"Заявка по этому результату уже подтверждена: № {created['request_id']}. "
            "Заявка сохранена в приложении, в ТОиР не передавалась."
        )
        assert client.get(SESSION).json()["ticket_id"] is None


def test_chat_reports_rejected_delivery_without_ticket(tmp_path):
    knowledge = demo_knowledge(tmp_path)
    toir = Toir(404)
    with demo_client(tmp_path, knowledge, adapter=FaultAdapter(), toir=toir.client()) as client:
        preview = chat(client, "Создай заявку").json()["preview"]
        body = {"result_id": preview["result_id"], "preview_revision": preview["preview_revision"]}
        created = client.post(f"{SESSION}/defect-requests", json=body).json()
        reply = chat(client, "Создай заявку").json()
        assert reply["confirmed_ticket_id"] is None and "TKT" not in reply["answer"]["message"]
        assert reply["answer"]["message"].endswith(created["delivery_message"])


def test_manual_names_are_document_titles_for_toir(path):
    """Заявка без утверждений со ссылкой уходит в ТОиР с названием руководства двигателя, а не с заглушкой."""
    toir = Toir()
    with app(path, toir, abstaining_assessor) as client:
        put(client, None)
        confirm(client, 1)
    assert toir.sent[0]["references"][0] == {"manual": MANUAL, "pdf_page": 1}
