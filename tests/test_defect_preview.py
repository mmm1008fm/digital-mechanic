import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.diagnostics.adapter import DemoAdapter
from app.diagnostics.assessment import abstaining_assessor
from app.diagnostics.models import Answer, Citation, Claim
from app.main import create_app


VEHICLE = "demo-vehicle-01"
SESSIONS = f"/api/vehicles/{VEHICLE}/sessions"
PREVIEW = f"{SESSIONS}/demo-session-002/defect-preview"
RESULT = "demo-result-002"
CITATIONS = [
    Citation(
        citation_id=f"demo-citation-{number}",
        document_id="demo-manual-a",
        document_revision="demo-1",
        pdf_page=number + 2,
        printed_page=str(number),
        excerpt=f"Учебная процедура {number}.",
    )
    for number in (1, 2)
]


def sourced_assessor(result):
    return Answer(
        result_id=result.result_id,
        disposition="answer",
        message="Учебное заключение.",
        claims=[
            Claim(kind="observation", text="Повторяющийся звуковой признак.", citation_ids=[]),
            Claim(kind="cause", text="Возможная учебная причина.", citation_ids=["demo-citation-1"]),
            Claim(kind="check", text="Сверить карточку машины.", citation_ids=["demo-citation-1"]),
            Claim(
                kind="check",
                text="Проверить крепление.",
                citation_ids=["demo-citation-2", "demo-citation-1", "demo-citation-2"],
            ),
        ],
        citations=CITATIONS,
    )


@pytest.fixture(autouse=True)
def knowledge_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGITAL_MECHANIC_KNOWLEDGE_DB", str(tmp_path / "knowledge.sqlite3"))


@pytest.fixture
def path(tmp_path):
    return tmp_path / "snapshots.sqlite3"


@pytest.fixture
def client(path):
    with TestClient(create_app(db_path=path, assessor=sourced_assessor)) as session:
        yield session


def put(client, revision, url=PREVIEW, result_id=RESULT, **fields):
    return client.put(url, json={"result_id": result_id, "expected_preview_revision": revision, **fields})


def error_code(response):
    return response.json()["error"]["code"]


def stored(path):
    with closing(sqlite3.connect(path)) as database:
        return database.execute(
            "SELECT result_id, revision, comment FROM defect_previews ORDER BY revision"
        ).fetchall()


def test_first_preview_uses_sourced_checks(client, path):
    response = put(client, None)
    assert response.status_code == 200
    preview = response.json()
    assert preview["result_id"] == RESULT
    assert preview["preview_revision"] == 1
    draft = preview["draft"]
    assert draft["priority"] == "priority_review"
    assert draft["summary"] == (
        "Предполагаемая неисправность по акустической диагностике: DEMO_UNCLASSIFIED_SOUND. "
        "Акустическое отклонение двигателя УЧ-ДВС-А в сессии demo-session-002."
    )
    first, second = (citation.model_dump() for citation in CITATIONS)
    assert draft["checks"] == [
        {"instruction": "Сверить карточку машины.", "citations": [first], "manuals": []},
        {"instruction": "Проверить крепление.", "citations": [second, first], "manuals": []},
    ]
    assert stored(path) == [(RESULT, 1, None)]


def test_edit_creates_next_revision_with_comment(client, path):
    put(client, None)
    response = put(client, 1, comment="  Стук слышен на холостых.  ", priority="routine")
    assert response.status_code == 200
    preview = response.json()
    assert preview["preview_revision"] == 2
    assert preview["draft"]["priority"] == "routine"
    assert preview["draft"]["summary"].endswith("Замечание механика: Стук слышен на холостых.")
    assert stored(path) == [(RESULT, 1, None), (RESULT, 2, "Стук слышен на холостых.")]


@pytest.mark.parametrize("revisions", [[None, None], [1], [None, 1, 1], [None, 2]])
def test_revision_mismatch_is_stale_preview(client, path, revisions):
    *accepted, rejected = revisions
    for expected in accepted:
        assert put(client, expected).status_code == 200
    response = put(client, rejected)
    assert response.status_code == 409
    assert error_code(response) == "stale_preview"
    assert len(stored(path)) == len(accepted)


def test_parallel_first_previews_create_one_revision(client, path):
    with ThreadPoolExecutor(max_workers=4) as workers:
        responses = list(workers.map(lambda _: put(client, None), range(4)))
    assert sorted(response.status_code for response in responses) == [200, 409, 409, 409]
    assert stored(path) == [(RESULT, 1, None)]


def test_without_sources_only_manual_assessment(path):
    with TestClient(create_app(db_path=path, assessor=abstaining_assessor)) as client:
        response = put(client, None)
        assert response.status_code == 200
        [work] = response.json()["draft"]["checks"]
        assert work["citations"] == []
        assert work["instruction"].startswith("Ручная дефектовка по коду DEMO_UNCLASSIFIED_SOUND.")
        # У учебного двигателя руководства есть: работа называет их целиком и говорит, что раздела нет.
        assert "Ссылки на раздел руководства нет" in work["instruction"]
        assert work["instruction"].endswith("с первой страницы: demo-manual-a, demo-scan-a.")
        assert work["manuals"] == [
            {"document_id": "demo-manual-a", "document_revision": "demo-1"},
            {"document_id": "demo-scan-a", "document_revision": "demo-1"},
        ]
        assert response.json()["draft"]["priority"] == "manual_assessment"
        assert put(client, 1, priority="manual_assessment").json()["preview_revision"] == 2
        for priority in ("routine", "priority_review"):
            response = put(client, 2, priority=priority)
            assert response.status_code == 422
            assert error_code(response) == "invalid_input"
    assert len(stored(path)) == 2


def test_demo_assessment_gives_sourced_checks(path):
    with TestClient(create_app(db_path=path)) as client:
        draft = put(client, None).json()["draft"]
    assert draft["priority"] == "priority_review"
    assert draft["checks"]
    assert all(check["citations"] for check in draft["checks"])


@pytest.mark.parametrize("number", [1, 3, 4, 5])
def test_preview_requires_usable_anomaly(client, path, number):
    url = f"{SESSIONS}/demo-session-{number:03d}/defect-preview"
    response = put(client, None, url=url, result_id=f"demo-result-{number:03d}")
    assert response.status_code == 409
    assert error_code(response) == "request_not_allowed"
    assert stored(path) == []


class SwitchingAdapter(DemoAdapter):
    def __init__(self):
        super().__init__()
        self.result_id = RESULT

    def get_result(self, vehicle_id, session_id):
        result = super().get_result(vehicle_id, session_id)
        if session_id == "demo-session-002":
            return result.model_copy(update={"result_id": self.result_id})
        return result


def test_old_or_foreign_result_is_stale(path):
    adapter = SwitchingAdapter()
    with TestClient(create_app(adapter, path, sourced_assessor)) as client:
        assert put(client, None).status_code == 200
        adapter.result_id = "demo-result-002-new"
        for result_id in (RESULT, "demo-result-001"):
            response = put(client, 1, result_id=result_id)
            assert response.status_code == 409
            assert error_code(response) == "stale_result"
        assert put(client, None, result_id="demo-result-002-new").json()["preview_revision"] == 1
        assert put(client, None, url=f"{SESSIONS}/unknown/defect-preview").status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"result_id": RESULT},
        {"result_id": RESULT, "expected_preview_revision": 0},
        {"result_id": RESULT, "expected_preview_revision": "1"},
        {"result_id": RESULT, "expected_preview_revision": None, "comment": " "},
        {"result_id": RESULT, "expected_preview_revision": None, "priority": "urgent"},
        {"result_id": RESULT, "expected_preview_revision": None, "draft": {}},
    ],
)
def test_invalid_preview_input(client, path, body):
    response = client.put(PREVIEW, json=body)
    assert response.status_code == 422
    assert error_code(response) == "invalid_input"
    assert stored(path) == []


def only(*kinds):
    """Заключение `sourced_assessor`, в котором остались утверждения только этих типов."""

    def assess(result):
        answer = sourced_assessor(result)
        extra = [Claim(kind=kind, text=f"Текст {kind}.", citation_ids=["demo-citation-2"]) for kind in kinds]
        claims = [claim for claim in (*answer.claims, *extra) if claim.kind in (*kinds, "observation")]
        return answer.model_copy(update={"claims": claims})

    return assess


@pytest.mark.parametrize(
    ("kinds", "works"),
    [
        (("cause", "repair", "norm"), ["Возможный ремонт по руководству: Текст repair."]),
        (
            ("cause", "norm", "risk"),
            [
                "Проверить возможную причину по руководству: Возможная учебная причина.",
                "Проверить возможную причину по руководству: Текст cause.",
                "Сверить с нормативом руководства: Текст norm.",
                "Учесть ограничение из руководства: Текст risk.",
            ],
        ),
    ],
)
def test_without_checks_works_come_from_other_sourced_claims(path, kinds, works):
    with TestClient(create_app(db_path=path, assessor=only(*kinds))) as client:
        draft = put(client, None).json()["draft"]
        assert [check["instruction"] for check in draft["checks"]] == works
        assert all(check["citations"] for check in draft["checks"])
        assert draft["priority"] == "manual_assessment"
        assert put(client, 1, priority="routine").json()["draft"]["priority"] == "routine"
