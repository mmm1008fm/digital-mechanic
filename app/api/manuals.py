from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.knowledge.registry import KnowledgeStore, sha256_of
from app.knowledge.suggest import suggestions


class ManualUnavailable(Exception):
    """Документ есть в реестре, но файл пропал или изменился."""


class ManualNotFound(Exception):
    pass


class PageLink(BaseModel):
    document_id: str
    revision: str
    title: str
    status: str
    pdf_page: int
    printed_page: str | None
    url: str


class Suggestions(BaseModel):
    items: list[str]


def pdf_url(document_id: str, revision: str, pdf_page: int) -> str:
    """Обозначение документа может содержать «/», пробелы и кириллицу (например, «ЗМЗ-40904.10/40905.10 РЭ»)."""
    return f"/api/manuals/{quote(document_id, safe='/')}/{quote(revision, safe='')}/pdf#page={pdf_page}"


def manual_router(store: KnowledgeStore, cards_path: Path | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/manuals", tags=["Руководства"])

    def registered_file(document_id: str, revision: str):
        record = store.document(document_id, revision)
        if record is None:
            raise ManualNotFound
        path = Path(record.path)
        if not path.is_file() or sha256_of(path) != record.sha256:
            raise ManualUnavailable
        return record, path

    # Объявлен раньше маршрутов с `{document_id:path}`, чтобы слово suggestions не приняли за документ.
    @router.get("/suggestions")
    def get_suggestions(
        engine_model: Annotated[str, Query(min_length=1, max_length=100)],
        near: Annotated[list[str] | None, Query(max_length=20)] = None,
    ) -> Suggestions:
        """Готовые вопросы по подтверждённому руководству точной модели двигателя."""
        return Suggestions(items=suggestions(store, engine_model, near, cards_path))

    @router.get("/{document_id:path}/{revision}/pdf", response_class=FileResponse)
    def get_pdf(document_id: str, revision: str) -> FileResponse:
        """PDF зарегистрированной редакции. Открывается только файл из реестра с совпадающим хешем."""
        record, path = registered_file(document_id, revision)
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=f"{document_id}--{revision}.pdf".replace("/", "_"),
            content_disposition_type="inline",
            headers={"X-Content-SHA256": record.sha256, "X-Manual-Status": record.meta.status},
        )

    @router.get("/{document_id:path}/{revision}/pages/{pdf_page}")
    def get_page(document_id: str, revision: str, pdf_page: int) -> PageLink:
        """Ссылка на физическую страницу и её печатная метка."""
        record, _ = registered_file(document_id, revision)
        if not 1 <= pdf_page <= record.page_count:
            raise ManualNotFound
        printed = {
            row["pdf_page"]: row["printed_page"] for row in store.fragments(document_id, revision)
        }.get(pdf_page)
        return PageLink(
            document_id=document_id,
            revision=revision,
            title=record.meta.title,
            status=record.meta.status,
            pdf_page=pdf_page,
            printed_page=printed,
            url=pdf_url(document_id, revision, pdf_page),
        )

    return router
