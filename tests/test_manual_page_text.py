"""Текст страницы блоками с отметкой места ответа."""

from fastapi.testclient import TestClient

from app.main import create_app

QUESTIONS = "/api/vehicles/demo-vehicle-01/sessions/demo-session-002/questions"


def test_table_is_rebuilt_and_cited_row_is_marked(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        answer = client.post(QUESTIONS, json={"result_id": "demo-result-002", "question": "Какой зазор впускного клапана?"}).json()
        cited = answer["citations"][0]
        page = client.get(
            f"/api/manuals/demo-manual-a/demo-1/pages/{cited['pdf_page']}/text", params={"highlight": cited["citation_id"]}
        ).json()
    assert (page["pdf_page"], page["printed_page"], page["status"]) == (5, "3", "approved")
    table = next(block for block in page["blocks"] if block["kind"] == "table" and "зазоры" in block["caption"])
    assert table["headers"] == ["Параметр", "Значение", "Ед.", "Условие"]
    assert table["rows"][table["highlighted"][0]][:3] == ["Впускной клапан", "0,25–0,30", "мм"]
    assert len(table["highlighted"]) == 1
    assert sum(len(block["highlighted"]) for block in page["blocks"]) == 1


def test_continued_table_names_its_first_page_and_paragraph_can_be_marked(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        continued = client.get("/api/manuals/demo-manual-a/demo-1/pages/6/text").json()
        view = client.get("/api/vehicles/demo-vehicle-01/sessions/demo-session-002").json()
        cause = next(claim for claim in view["assessment"]["claims"] if claim["kind"] == "cause")
        page = client.get("/api/manuals/demo-manual-a/demo-1/pages/4/text", params={"highlight": cause["citation_ids"]}).json()
    table = next(block for block in continued["blocks"] if block["kind"] == "table")
    assert table["continued_from_page"] == 5 and table["highlighted"] == []
    marked = [block for block in page["blocks"] if block["highlighted"]]
    assert len(marked) == 1 and marked[0]["kind"] == "paragraph" and "причины" in marked[0]["text"].casefold()


def test_unverified_scan_text_and_contents_are_not_shown(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        scan = client.get("/api/manuals/demo-scan-a/demo-1/pages/1/text").json()
        contents = client.get("/api/manuals/demo-manual-a/demo-1/pages/2/text").json()
        assert client.get("/api/manuals/demo-manual-a/demo-1/pages/99/text").status_code == 404
        assert client.get("/api/manuals/no-such/demo-1/pages/1/text").status_code == 404
    assert scan["hidden_unverified"] > 0
    assert all(block["kind"] == "heading" for block in scan["blocks"])
    assert all("....." not in (block["text"] or "") for block in contents["blocks"])
