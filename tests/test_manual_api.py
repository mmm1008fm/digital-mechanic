import hashlib
import io
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.knowledge.registry import KnowledgeStore
from app.main import create_app

DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "snapshots.sqlite3")) as session:
        yield session


def test_page_link_opens_physical_page_with_separate_printed_label(client):
    link = client.get("/api/manuals/demo-manual-a/demo-1/pages/6").json()
    assert link["url"] == "/api/manuals/demo-manual-a/demo-1/pdf#page=6"
    assert (link["pdf_page"], link["printed_page"]) == (6, "4")
    response = client.get(link["url"].split("#")[0])
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
    page = PdfReader(io.BytesIO(response.content)).pages[link["pdf_page"] - 1]
    assert "Окончательная затяжка" in page.extract_text()


def test_cover_has_no_printed_label(client):
    assert client.get("/api/manuals/demo-manual-a/demo-1/pages/1").json()["printed_page"] is None


@pytest.mark.parametrize(
    "path",
    [
        "/api/manuals/demo-manual-a/demo-9/pdf",
        "/api/manuals/demo-manual-z/demo-1/pdf",
        "/api/manuals/demo-manual-a/demo-1/pages/99",
        "/api/manuals/demo-manual-a/demo-1/pages/0",
    ],
)
def test_unknown_revision_or_page_is_404(client, path):
    response = client.get(path)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize("path", ["/api/manuals/../main.py/pdf", "/api/manuals/demo-manual-a/..%2F..%2Fmain.py/pdf"])
def test_route_serves_only_registered_files(client, path):
    response = client.get(path)
    assert response.status_code == 404
    assert b"import" not in response.content


def stored_file(client_app_db, document_id, revision):
    store = KnowledgeStore(client_app_db)
    return Path(store.document(document_id, revision).path)


def test_source_change_after_import_does_not_change_served_file(tmp_path):
    corpus = tmp_path / "corpus"
    shutil.copytree(DEMO, corpus, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3", manuals_manifest=corpus / "manifest.json")) as client:
        before = client.get("/api/manuals/demo-manual-b/demo-1/pdf")
        (corpus / "demo-manual-b--demo-1.pdf").write_bytes(b"%PDF-1.4 changed")
        (corpus / "demo-manual-b--demo-1.pdf").unlink()
        after = client.get("/api/manuals/demo-manual-b/demo-1/pdf")
        assert after.status_code == 200
        assert after.content == before.content
        assert hashlib.sha256(after.content).hexdigest() == after.headers["x-content-sha256"]


def test_changed_or_missing_stored_copy_is_reported(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        stored = stored_file(tmp_path / "knowledge.sqlite3", "demo-manual-b", "demo-1")
        assert stored.parent == tmp_path / "manuals"
        stored.write_bytes(b"%PDF-1.4 changed")
        response = client.get("/api/manuals/demo-manual-b/demo-1/pdf")
        assert response.status_code == 410
        assert response.json()["error"]["code"] == "manual_unavailable"
        assert client.get("/api/manuals/demo-manual-b/demo-1/pages/1").status_code == 410
        stored.unlink()
        assert client.get("/api/manuals/demo-manual-b/demo-1/pdf").status_code == 410


def test_old_citation_opens_old_revision_after_replacement(tmp_path):
    corpus = tmp_path / "corpus"
    shutil.copytree(DEMO, corpus, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3", manuals_manifest=corpus / "manifest.json")) as client:
        old = client.get("/api/manuals/demo-manual-a/demo-1/pdf").content
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["documents"]:
        if entry["document_id"] == "demo-manual-a":
            entry["status"] = "approved" if entry["revision"] == "demo-2" else "withdrawn"
    (corpus / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3", manuals_manifest=corpus / "manifest.json")) as client:
        response = client.get("/api/manuals/demo-manual-a/demo-1/pdf")
        assert response.status_code == 200
        assert response.content == old
        assert response.headers["x-manual-status"] == "withdrawn"
        assert client.get("/api/manuals/demo-manual-a/demo-1/pages/6").json()["status"] == "withdrawn"


def test_document_id_with_slash_space_and_cyrillic(tmp_path):
    corpus = tmp_path / "corpus"
    shutil.copytree(DEMO, corpus, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    entry = next(item for item in manifest["documents"] if item["document_id"] == "demo-manual-b")
    entry["document_id"] = "ЗМЗ-40904.10/40905.10 РЭ"
    (corpus / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3", manuals_manifest=corpus / "manifest.json")) as client:
        link = client.get("/api/manuals/ЗМЗ-40904.10/40905.10 РЭ/demo-1/pages/2").json()
        assert link["url"] == "/api/manuals/%D0%97%D0%9C%D0%97-40904.10/40905.10%20%D0%A0%D0%AD/demo-1/pdf#page=2"
        assert link["document_id"] == "ЗМЗ-40904.10/40905.10 РЭ"
        response = client.get(link["url"].split("#")[0])
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        encoded = "/api/manuals/%D0%97%D0%9C%D0%97-40904.10%2F40905.10%20%D0%A0%D0%AD/demo-1/pdf"
        assert client.get(encoded).status_code == 200
        assert client.get("/api/manuals/ЗМЗ-40904.10/demo-1/pdf").status_code == 404


def test_old_citation_opens_old_revision_after_replacement(tmp_path):
    corpus = tmp_path / "corpus"
    shutil.copytree(DEMO, corpus, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3", manuals_manifest=corpus / "manifest.json")) as client:
        old = client.get("/api/manuals/demo-manual-a/demo-1/pdf").content
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["documents"]:
        if entry["document_id"] == "demo-manual-a":
            entry["status"] = "approved" if entry["revision"] == "demo-2" else "withdrawn"
    (corpus / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3", manuals_manifest=corpus / "manifest.json")) as client:
        response = client.get("/api/manuals/demo-manual-a/demo-1/pdf")
        assert response.status_code == 200
        assert response.content == old
        assert response.headers["x-manual-status"] == "withdrawn"
        assert client.get("/api/manuals/demo-manual-a/demo-1/pages/6").json()["status"] == "withdrawn"
