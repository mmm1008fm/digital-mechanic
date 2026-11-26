"""Учёт расхода чата для расчёта стоимости одного запроса.

По каждому запросу чата сохраняются модель, число запросов к LLM, входные и выходные
токены, длительность и режим. Текст вопросов и ответов в учёт не пишется.

Сводка из командной строки, цены за миллион токенов необязательны:

    uv run --locked python -m app.agent.usage data/digital-mechanic.sqlite3 --input-price 40 --output-price 160
"""

import argparse
import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

log = logging.getLogger(__name__)

Mode = Literal["agent", "fallback"]


class UsageSummary(BaseModel):
    """Средние на один запрос чата для режима и модели."""

    mode: Mode
    model: str | None
    chats: int
    llm_requests: float
    input_tokens: float
    output_tokens: float
    duration_ms: float

    def cost(self, input_price: float, output_price: float) -> float:
        """Стоимость LLM на один запрос чата при ценах за миллион токенов."""
        return (self.input_tokens * input_price + self.output_tokens * output_price) / 1_000_000


class UsageStore:
    """Учёт в той же базе SQLite, что снимки и заявки."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as database:
            database.executescript(
                """
                CREATE TABLE IF NOT EXISTS chat_usage (
                    id INTEGER PRIMARY KEY,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                    mode TEXT NOT NULL CHECK (mode IN ('agent', 'fallback')),
                    model TEXT,
                    llm_requests INTEGER NOT NULL,
                    input_tokens INTEGER NOT NULL,
                    output_tokens INTEGER NOT NULL,
                    duration_ms INTEGER NOT NULL
                );
                """
            )

    def record(
        self, mode: Mode, model: str | None, llm_requests: int, input_tokens: int, output_tokens: int, seconds: float
    ) -> None:
        """Сбой учёта не должен ломать ответ механику."""
        try:
            with closing(sqlite3.connect(self.path)) as database, database:
                database.execute(
                    """
                    INSERT INTO chat_usage (mode, model, llm_requests, input_tokens, output_tokens, duration_ms)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (mode, model, llm_requests, input_tokens, output_tokens, round(seconds * 1000)),
                )
        except sqlite3.Error as error:
            log.warning("Расход чата не записан: %r", error)

    def summary(self) -> list[UsageSummary]:
        with closing(sqlite3.connect(self.path)) as database:
            rows = database.execute(
                """
                SELECT mode, model, COUNT(*), AVG(llm_requests), AVG(input_tokens), AVG(output_tokens), AVG(duration_ms)
                FROM chat_usage GROUP BY mode, model ORDER BY mode, model
                """
            ).fetchall()
        return [
            UsageSummary(
                mode=mode,
                model=model,
                chats=chats,
                llm_requests=requests,
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                duration_ms=duration,
            )
            for mode, model, chats, requests, tokens_in, tokens_out, duration in rows
        ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Средний расход на один запрос чата.")
    parser.add_argument("database", type=Path, nargs="?", default=Path("data/digital-mechanic.sqlite3"))
    parser.add_argument("--input-price", type=float, help="цена миллиона входных токенов")
    parser.add_argument("--output-price", type=float, help="цена миллиона выходных токенов")
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error(f"нет базы {args.database}")
    for row in UsageStore(args.database).summary():
        line = (
            f"{row.mode}, модель {row.model or 'нет'}: запросов чата {row.chats}, "
            f"в среднем запросов к LLM {row.llm_requests:.2f}, токенов на входе {row.input_tokens:.0f}, "
            f"на выходе {row.output_tokens:.0f}, длительность {row.duration_ms:.0f} мс"
        )
        if args.input_price is not None and args.output_price is not None:
            line += f", стоимость LLM на запрос {row.cost(args.input_price, args.output_price):.4f}"
        print(line)


if __name__ == "__main__":
    main()
