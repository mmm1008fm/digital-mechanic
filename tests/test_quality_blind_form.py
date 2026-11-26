import csv
import json
from pathlib import Path

import pytest

from quality.blind_form import FORM_FIELDS, main, make_form, score

GOLD = json.loads((Path(__file__).resolve().parents[1] / "quality" / "gold" / "demo-tune.json").read_text("utf-8"))
CITATION = {"document_id": "demo-manual-a", "document_revision": "demo-1", "pdf_page": 5, "printed_page": "3"}


def answers():
    result = []
    for case in GOLD["cases"][:4]:
        for mode in ("baseline-secret", "b0-secret"):
            result.append({"case_id": case["case_id"], "mode": mode, "disposition": "answer",
                           "message": f"Ответ {case['case_id']}", "citations": [CITATION]})
    return result


def test_form_hides_mode_and_shuffles():
    rows, key = make_form(GOLD, answers(), seed=7)
    text = json.dumps(rows, ensure_ascii=False)
    assert "secret" not in text
    assert set(rows[0]) == set(FORM_FIELDS)
    assert [row["case_id"] for row in rows] != [answer["case_id"] for answer in answers()]
    assert {entry["mode"] for entry in key.values()} == {"baseline-secret", "b0-secret"}
    assert "стр. PDF 5 (печатная 3)" in rows[0]["citations"]


def test_form_is_reproducible_with_seed():
    assert make_form(GOLD, answers(), seed=7) == make_form(GOLD, answers(), seed=7)


def test_unknown_case_is_rejected():
    with pytest.raises(ValueError):
        make_form(GOLD, [{"case_id": "X99", "mode": "m"}], seed=1)


def test_score_needs_every_verdict_and_counts_by_mode():
    rows, key = make_form(GOLD, answers(), seed=7)
    with pytest.raises(ValueError):
        score(rows, key)
    for row in rows:
        row["verdict"] = "accept" if key[row["item"]]["mode"] == "b0-secret" else "critical"
    result = score(rows, key)
    assert result["b0-secret"] == {"total": 4, "accepted": 4, "critical": 0, "accept_rate": 1.0}
    assert result["baseline-secret"]["critical"] == 4


def test_cli_round_trip(tmp_path, capsys):
    (tmp_path / "answers.json").write_text(json.dumps(answers(), ensure_ascii=False), encoding="utf-8")
    gold = Path(__file__).resolve().parents[1] / "quality" / "gold" / "demo-tune.json"
    main(["make", "--gold", str(gold), "--answers", str(tmp_path / "answers.json"),
          "--form", str(tmp_path / "form.csv"), "--key", str(tmp_path / "key.json"), "--seed", "3"])
    assert "secret" not in (tmp_path / "form.csv").read_text(encoding="utf-8")
    with (tmp_path / "form.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        row["verdict"] = "reject"
    with (tmp_path / "form.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, FORM_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    capsys.readouterr()
    main(["score", "--form", str(tmp_path / "form.csv"), "--key", str(tmp_path / "key.json")])
    assert json.loads(capsys.readouterr().out)["b0-secret"]["accepted"] == 0


def test_score_rejects_form_that_lost_or_repeated_rows():
    import pytest

    from quality.blind_form import score

    key = {"F001": {"case_id": "G01", "mode": "b0"}, "F002": {"case_id": "G01", "mode": "b1"}}
    row = {"item": "F001", "verdict": "accept"}
    with pytest.raises(ValueError, match="не совпадает с ключом"):
        score([row], key)
    with pytest.raises(ValueError, match="не совпадает с ключом"):
        score([row, row, {"item": "F002", "verdict": "accept"}], key)
