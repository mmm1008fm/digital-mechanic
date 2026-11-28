import pytest
from fastapi.testclient import TestClient

from app.diagnostics.assessment import CardSet, manual_assessor
from app.diagnostics.compatibility import check_compatibility
from app.knowledge.registry import KnowledgeStore
from app.main import create_app
from app.workorders.context import current_actor
from app.workorders.draft import build_draft, confirm_draft
from app.workorders.toir import NotTransferable, ticket_request
from test_assessment import PlainAdapter
from test_defect_preview import put
from test_defect_requests import confirm
from test_toir_adapter import MANUALS, confirmed, diagnostic
from test_toir_delivery import Toir


@pytest.mark.parametrize(("model", "blocked"), [
    ("ЗМЗ-5234.10", {"F08", "F09", "F14"}),
    ("ЗМЗ-40904.10", {"F08", "F09", "F11"}),
    ("ЗМЗ-40905.10", {"F08", "F09", "F11"}),
    ("ЯМЗ-236М2", {"F09", "F11", "F12", "F13", "F14"}),
    ("ЯМЗ-536", {"F12", "F13", "F14"}),
    ("УЧ-ДВС-А", set()),
    ("УЧ-ДВС-Б", set()),
    ("ЯМЗ-236НЕ", set()),
])
def test_exact_engine_and_fault_code(model, blocked):
    for code in [*(f"F{i:02d}" for i in range(1, 15)), "F99", None]:
        mismatch = check_compatibility(model, code)
        assert bool(mismatch) == (code in blocked), (model, code)
        if mismatch:
            assert model in mismatch.reason and code in mismatch.reason


def test_mismatch_precedes_card_lookup_and_stays_local(tmp_path):
    result = diagnostic("F08").model_copy(update={"engine_model": "ЗМЗ-5234.10"})
    assessor = manual_assessor(KnowledgeStore(tmp_path / "absent"), CardSet(cards={}))
    answer = assessor(result)
    assert answer.disposition == "abstain" and answer.result_id == result.result_id
    assert answer.citations == answer.claims == []
    assert all(text in answer.message for text in ("ML", "F08", "карточку ТС", "повторите запись", "ручную дефектовку"))
    draft = build_draft(result, answer, None, None)
    assert draft.priority == "manual_assessment" and draft.spare_parts == []
    assert draft.summary == answer.message
    [work] = draft.checks
    assert work.citations == [] and work.instruction.startswith("Ручная дефектовка")
    payload = confirm_draft(result, draft, 1, current_actor()).model_dump()
    with pytest.raises(NotTransferable):
        ticket_request(payload, result, {})
    # Прежняя заявка могла содержать цитаты, подобранные до проверки конструкции.
    with pytest.raises(NotTransferable, match="расходится с конструкцией"):
        ticket_request(confirmed(engine_model=result.engine_model), result, MANUALS)


def test_confirmation_and_retry_never_send_incompatible_pair(tmp_path):
    result = diagnostic("F12").model_copy(update={"engine_model": "ЯМЗ-536"})
    toir = Toir()
    app = create_app(
        PlainAdapter(result), tmp_path / "snapshots.sqlite3",
        knowledge=KnowledgeStore(tmp_path / "knowledge.sqlite3"), toir=toir.client(),
    )
    with TestClient(app) as client:
        preview = put(client, None)
        assert preview.status_code == 200
        response = confirm(client, preview.json()["preview_revision"])
        assert response.status_code == 201
        body = response.json()
        assert (body["delivery_status"], body["delivery_retry"], body["ticket_id"]) == ("local", "none", None)
        retry = client.post(f"/api/defect-requests/{body['request_id']}/delivery")
        assert retry.status_code == 200 and retry.json() == body
    assert toir.sent == []
