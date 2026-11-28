"""Тесты предрелизного аудита перед открытием репозитория в PUBLIC (#130, #146)."""

from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path

import pytest

from scripts.preflight_public_release import ROOT, check_git_history, main, run_preflight


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)


def write_valid_xlsx(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types/>')
        archive.writestr("xl/workbook.xml", '<?xml version="1.0" encoding="UTF-8"?><workbook/>')
        archive.writestr("xl/worksheets/sheet1.xml", '<?xml version="1.0" encoding="UTF-8"?><worksheet/>')


@pytest.fixture
def clean_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "engineer@example.com")
    git(repo, "config", "user.name", "Инженер")

    (repo / ".env.example").write_text(
        "MOCK_ML_URL=http://127.0.0.1:8001\n"
        "MOCK_TOIR_URL=http://127.0.0.1:8002\n"
        "DIGITAL_MECHANIC_DB=data/digital-mechanic.sqlite3\n",
        encoding="utf-8",
    )
    app_dir = repo / "app"
    app_dir.mkdir()
    (app_dir / "config.py").write_text(
        'import os\n'
        'ML_URL = os.environ.get("MOCK_ML_URL")\n'
        'TOIR_URL = os.environ.get("MOCK_TOIR_URL")\n'
        'DB_PATH = os.environ.get("DIGITAL_MECHANIC_DB", "data/digital-mechanic.sqlite3")\n',
        encoding="utf-8",
    )
    demo_dir = app_dir / "knowledge" / "demo"
    demo_dir.mkdir(parents=True)
    (demo_dir / "demo-manual-a--demo-1.pdf").write_bytes(b"%PDF-1.4\n%demo\n")

    docs_dir = repo / "docs"
    docs_dir.mkdir()
    write_valid_xlsx(docs_dir / "cost-calculator.xlsx")
    (docs_dir / "stand.md").write_text(
        "# Стенд\n\nСм. [калькулятор](cost-calculator.xlsx) и [приложение](../app/config.py).\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text(
        "# Цифровой механик\n\nДокументация: [стенд](docs/stand.md) и [расчёт](docs/cost-calculator.xlsx).\n",
        encoding="utf-8",
    )

    git(repo, "add", ".")
    git(repo, "commit", "-m", "Начальная чистая сборка проекта")
    return repo


def test_clean_repo_passes(clean_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = run_preflight(clean_repo, check_history=True)
    assert report.status == "PASS"
    assert all(check.status == "PASS" for check in report.checks)

    exit_code = main(["--repo", str(clean_repo), "--check-history", "--json"])
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "PASS"
    assert payload["summary"] == {"pass": len(report.checks), "warn": 0, "fail": 0}


@pytest.mark.parametrize(
    ("secret_value", "expected_label"),
    [
        ("sk-ant-" + "api03-secretTokenValue12345", "sk-ant-"),
        ("sk-proj-" + "openaiProjectSecret12345", "sk-proj-"),
        ("gho_" + "githubOauthToken123456", "gho_"),
        ("ghp_" + "githubPatToken12345678", "ghp_"),
        ("AIza" + "SyGoogleApiKeyValue123456", "AIza"),
        ("-----BEGIN OPENSSH " + "PRIVATE KEY-----", "Приватный SSH/PEM ключ"),
    ],
)
def test_leaked_token_or_private_key_fails(clean_repo: Path, secret_value: str, expected_label: str) -> None:
    leaked_file = clean_repo / "app" / "leaked.py"
    leaked_file.write_text(f'TOKEN = "{secret_value}"\n', encoding="utf-8")
    git(clean_repo, "add", "app/leaked.py")

    report = run_preflight(clean_repo)
    assert report.status == "FAIL"
    secrets_check = next(check for check in report.checks if check.name == "tracked_secrets")
    assert secrets_check.status == "FAIL"
    assert any(expected_label in finding for finding in secrets_check.findings)
    assert main(["--repo", str(clean_repo)]) == 1


@pytest.mark.parametrize(
    "forbidden_rel_path",
    [
        ".env",
        ".env.production",
        "certs/private.pem",
        "certs/server.key",
        "keys/id_rsa",
        "keys/id_ed25519",
        "manuals/yamz-536_re_2016.pdf",
        "docs/manual.pdf",
        "data/vehicles.json",
        "data/fault_types.json",
        "mock_ml/app.py",
        "mock_toir/app.py",
        "docs/ТЗ_хакатон.docx",
        "data/knowledge.sqlite3",
        "data/knowledge.sqlite-wal",
        "data/knowledge.sqlite-shm",
    ],
)
def test_non_demo_pdf_or_customer_file_fails(clean_repo: Path, forbidden_rel_path: str) -> None:
    target = clean_repo / forbidden_rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"customer-content")
    git(clean_repo, "add", "-f", forbidden_rel_path)

    report = run_preflight(clean_repo)
    assert report.status == "FAIL"
    customer_check = next(check for check in report.checks if check.name == "customer_files")
    assert customer_check.status == "FAIL"
    assert any(forbidden_rel_path in finding for finding in customer_check.findings)


def test_history_scan_catches_removed_token_and_customer_pdf(clean_repo: Path) -> None:
    secret_file = clean_repo / "leaked.env"
    secret_file.write_text("ANTHROPIC_API_KEY=" + "sk-ant-" + "historyLeak987654\n", encoding="utf-8")
    second_secret = clean_repo / "second_leaked.txt"
    second_secret.write_bytes(b"\x00BINARY_HEADER\x00" + b"ghp_" + b"binaryHistorySecret12345\n")
    pdf_file = clean_repo / "manuals" / "customer.pdf"
    pdf_file.parent.mkdir(parents=True, exist_ok=True)
    pdf_file.write_bytes(b"%PDF-1.4\n")
    cyrillic_docx = clean_repo / "docs" / "ТЗ_хакатон.docx"
    cyrillic_docx.write_bytes(b"PK\x03\x04docx")
    cyrillic_pdf = clean_repo / "app" / "knowledge" / "demo" / "ямз_536.pdf"
    cyrillic_pdf.write_bytes(b"%PDF-1.4\n")
    git(
        clean_repo,
        "add",
        "leaked.env",
        "second_leaked.txt",
        "manuals/customer.pdf",
        "docs/ТЗ_хакатон.docx",
        "app/knowledge/demo/ямз_536.pdf",
    )
    git(clean_repo, "commit", "-m", "Случайный коммит секрета и материалов заказчика")

    git(
        clean_repo,
        "rm",
        "leaked.env",
        "second_leaked.txt",
        "manuals/customer.pdf",
        "docs/ТЗ_хакатон.docx",
        "app/knowledge/demo/ямз_536.pdf",
    )
    git(clean_repo, "commit", "-m", "Удаление секрета и материалов заказчика из индекса")

    without_history = run_preflight(clean_repo, check_history=False)
    assert without_history.status == "PASS"

    with_history = run_preflight(clean_repo, check_history=True)
    assert with_history.status == "FAIL"
    history_check = next(check for check in with_history.checks if check.name == "git_history")
    assert history_check.status == "FAIL"
    assert any("manuals/customer.pdf" in finding for finding in history_check.findings)
    assert any("docs/ТЗ_хакатон.docx" in finding for finding in history_check.findings)
    assert any("app/knowledge/demo/ямз_536.pdf" in finding for finding in history_check.findings)
    assert any("(leaked.env):" in finding and "sk-ant-" in finding for finding in history_check.findings)
    assert any("(second_leaked.txt):" in finding and "ghp_" in finding for finding in history_check.findings)


def test_history_scan_handles_empty_repo_and_git_error(tmp_path: Path) -> None:
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    git(empty_repo, "init", "-b", "main")

    empty_result = check_git_history(empty_repo, enabled=True)
    assert empty_result.status == "WARN"

    not_a_repo = tmp_path / "not_a_repo"
    not_a_repo.mkdir()
    broken_result = check_git_history(not_a_repo, enabled=True)
    assert broken_result.status == "FAIL"


def test_broken_markdown_link_fails(clean_repo: Path) -> None:
    (clean_repo / "docs" / "stand.md").write_text(
        "# Стенд\n\nБитая ссылка: [несуществующий документ](missing-guide.md).\n",
        encoding="utf-8",
    )
    git(clean_repo, "add", "docs/stand.md")

    report = run_preflight(clean_repo)
    assert report.status == "FAIL"
    links_check = next(check for check in report.checks if check.name == "markdown_links")
    assert links_check.status == "FAIL"
    assert any("docs/stand.md -> missing-guide.md" in finding for finding in links_check.findings)


def test_markdown_link_to_untracked_or_gitignored_file_fails(clean_repo: Path) -> None:
    (clean_repo / ".gitignore").write_text("/app/web/demo.webm\n", encoding="utf-8")
    ignored_video = clean_repo / "app" / "web" / "demo.webm"
    ignored_video.parent.mkdir(parents=True, exist_ok=True)
    ignored_video.write_bytes(b"webm-bytes")
    untracked_doc = clean_repo / "docs" / "local-draft.md"
    untracked_doc.write_text("# Черновик\n", encoding="utf-8")

    (clean_repo / "docs" / "stand.md").write_text(
        "# Стенд\n\nСсылки: [ролик](/app/web/demo.webm) и [черновик](local-draft.md).\n",
        encoding="utf-8",
    )
    git(clean_repo, "add", ".gitignore", "docs/stand.md")

    report = run_preflight(clean_repo)
    assert report.status == "FAIL"
    links_check = next(check for check in report.checks if check.name == "markdown_links")
    assert links_check.status == "FAIL"
    assert any("docs/stand.md -> /app/web/demo.webm" in finding for finding in links_check.findings)
    assert any("docs/stand.md -> local-draft.md" in finding for finding in links_check.findings)


def test_invalid_xlsx_and_missing_env_example_fail(clean_repo: Path) -> None:
    (clean_repo / "docs" / "cost-calculator.xlsx").write_bytes(b"not-a-valid-zip")
    (clean_repo / ".env.example").unlink()
    git(clean_repo, "add", "-A")

    report = run_preflight(clean_repo)
    assert report.status == "FAIL"
    by_name = {check.name: check for check in report.checks}
    assert by_name["env_example"].status == "FAIL"
    assert by_name["cost_calculator"].status == "FAIL"


def test_undocumented_env_var_and_ai_trailer_produce_warn(clean_repo: Path) -> None:
    (clean_repo / "app" / "config.py").write_text(
        'import os\n'
        'ML_URL = os.environ.get("MOCK_ML_URL")\n'
        'TOIR_URL = os.environ.get("MOCK_TOIR_URL")\n'
        'DB_PATH = os.environ.get("DIGITAL_MECHANIC_DB")\n'
        'EXTRA = os.environ.get("UNDOCUMENTED_OPTION")\n',
        encoding="utf-8",
    )
    git(clean_repo, "add", "app/config.py")
    trailer = "Co-Authored" + "-By: AI Assistant <ai@example.com>"
    git(clean_repo, "commit", "-m", f"Тестовый коммит\n\n{trailer}")

    report = run_preflight(clean_repo)
    assert report.status == "WARN"
    by_name = {check.name: check for check in report.checks}
    assert by_name["env_example"].status == "WARN"
    assert any("UNDOCUMENTED_OPTION" in item for item in by_name["env_example"].findings)
    assert by_name["commit_trailers"].status == "WARN"
    assert main(["--repo", str(clean_repo)]) == 0


def test_untracked_customer_file_produces_warn(clean_repo: Path) -> None:
    (clean_repo / "vehicles.json").write_text('{"vehicles": []}\n', encoding="utf-8")

    report = run_preflight(clean_repo)
    assert report.status == "WARN"
    customer_check = next(check for check in report.checks if check.name == "customer_files")
    assert customer_check.status == "WARN"
    assert main(["--repo", str(clean_repo)]) == 0


def test_current_repository_has_no_release_blockers() -> None:
    report = run_preflight(ROOT, check_history=True)
    assert report.status in ("PASS", "WARN")
    by_name = {check.name: check for check in report.checks}
    assert by_name["tracked_secrets"].status == "PASS"
    assert by_name["customer_files"].status == "PASS"
    assert by_name["git_history"].status == "PASS"
    assert by_name["cost_calculator"].status == "PASS"
    assert by_name["markdown_links"].status == "PASS"
