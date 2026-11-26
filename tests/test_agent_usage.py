import sqlite3
from contextlib import closing

import pytest
from agent_support import ChangingAdapter, chat, choose_tool, demo_client, demo_knowledge, model
from pydantic_ai.models.function import FunctionModel

from app.agent.usage import UsageStore, UsageSummary, main

TORQUE = "Какой момент окончательной затяжки болтов головки?"
FINAL = "demo-manual-a@demo-1:p6:3f388b148e"


@pytest.fixture(scope="module")
def knowledge(tmp_path_factory):
    return demo_knowledge(tmp_path_factory.mktemp("kb"))


def recorded(tmp_path):
    with closing(sqlite3.connect(tmp_path / "app.sqlite3")) as database:
        database.row_factory = sqlite3.Row
        return [dict(row) for row in database.execute("SELECT * FROM chat_usage ORDER BY id")]


def test_each_chat_request_is_recorded_without_texts(tmp_path, knowledge):
    def broken(messages, info):
        raise ConnectionError("LLM недоступна")

    quote = lambda _: [{"kind": "norm", "text": "Момент: 190–210; Ед.: Н·м", "citation_ids": [FINAL]}]
    for llm in (model(choose_tool, claims=quote), None, FunctionModel(broken)):
        with demo_client(tmp_path, knowledge, llm) as client:
            assert chat(client, TORQUE).status_code == 200
    agent, without, failed = recorded(tmp_path)
    assert (agent["mode"], agent["llm_requests"]) == ("agent", 2)
    assert agent["model"].startswith("function:") and agent["input_tokens"] > 0 and agent["output_tokens"] > 0
    assert agent["duration_ms"] >= 0 and agent["created_at"].endswith("Z")
    assert (without["mode"], without["model"], without["llm_requests"]) == ("fallback", None, 0)
    assert (without["input_tokens"], without["output_tokens"]) == (0, 0)
    assert (failed["mode"], failed["llm_requests"]) == ("fallback", 0) and failed["model"].startswith("function:")
    assert set(agent) == {
        "id", "created_at", "mode", "model", "llm_requests", "input_tokens", "output_tokens", "duration_ms"
    }


def test_rejected_draft_and_contract_error_are_recorded(tmp_path, knowledge):
    invented = lambda _: [{"kind": "norm", "text": "Окончательная затяжка: 250–270 Н·м.", "citation_ids": [FINAL]}]
    with demo_client(tmp_path, knowledge, model(choose_tool, claims=invented)) as client:
        assert chat(client, TORQUE).json()["notice"] is not None
    with demo_client(tmp_path, knowledge, model(choose_tool), adapter=ChangingAdapter()) as client:
        assert chat(client, "Что показала диагностика?").status_code == 409
    rows = recorded(tmp_path)
    assert [(row["mode"], row["llm_requests"]) for row in rows] == [("agent", 2), ("agent", 1)]


def test_summary_gives_average_per_chat_request(tmp_path, capsys, monkeypatch):
    store = UsageStore(tmp_path / "usage.sqlite3")
    store.initialize()
    store.record("agent", "test-model", 2, 1000, 100, 1.5)
    store.record("agent", "test-model", 4, 3000, 300, 2.5)
    store.record("fallback", None, 0, 0, 0, 0.004)
    agent, fallback = store.summary()
    assert agent == UsageSummary(
        mode="agent", model="test-model", chats=2, llm_requests=3, input_tokens=2000, output_tokens=200,
        duration_ms=2000,
    )
    assert (fallback.mode, fallback.model, fallback.chats, fallback.duration_ms) == ("fallback", None, 1, 4)
    assert agent.cost(input_price=100, output_price=500) == pytest.approx(0.3)
    assert fallback.cost(100, 500) == 0
    monkeypatch.setattr("sys.argv", ["usage", str(store.path), "--input-price", "100", "--output-price", "500"])
    main()
    printed = capsys.readouterr().out.splitlines()
    assert "test-model" in printed[0] and "стоимость LLM на запрос 0.3000" in printed[0]
    assert printed[1].startswith("fallback, модель нет: запросов чата 1")


def test_failed_record_does_not_break_reply(tmp_path, caplog):
    UsageStore(tmp_path / "missing" / "usage.sqlite3").record("fallback", None, 0, 0, 0, 0.1)
    assert "Расход чата не записан" in caplog.text


def test_summary_of_missing_database_creates_nothing(tmp_path, monkeypatch, capsys):
    missing = tmp_path / "missing.sqlite3"
    monkeypatch.setattr("sys.argv", ["usage", str(missing)])
    with pytest.raises(SystemExit):
        main()
    assert "нет базы" in capsys.readouterr().err and not missing.exists()
