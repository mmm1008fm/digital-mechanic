"""Предрелизный аудит перед открытием репозитория из PRIVATE в PUBLIC (#130, #146).

    uv run python scripts/preflight_public_release.py --repo . --check-history
    uv run python scripts/preflight_public_release.py --repo . --check-history --json

Проверяет отслеживаемые файлы (`git ls-files`) и при `--check-history` историю коммитов
на отсутствие реальных API-ключей/токенов, приватных SSH-ключей, материалов заказчика
(`vehicles.json`, `fault_types.json`, `mock_ml/`, `mock_toir/`, `*.docx`, `*.pdf` вне
`app/knowledge/demo/`) и баз `*.sqlite3`; проверяет коммиты `main` на отсутствие
ИИ-трейлеров, полноту `.env.example` относительно `app/`, целостность
`docs/cost-calculator.xlsx` и локальные ссылки в `README.md` и `docs/*.md`.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import unquote

Status = Literal["PASS", "WARN", "FAIL"]

ROOT = Path(__file__).resolve().parents[1]
DEMO_PDF_PREFIX = "app/knowledge/demo/"

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Anthropic API key (sk-ant-)", re.compile(r"sk-ant-[A-Za-z0-9_-]{3,}")),
    ("OpenAI Project API key (sk-proj-)", re.compile(r"sk-proj-[A-Za-z0-9_-]{3,}")),
    ("GitHub OAuth token (gho_)", re.compile(r"gho_[A-Za-z0-9_]{3,}")),
    ("GitHub Personal Access Token (ghp_)", re.compile(r"ghp_[A-Za-z0-9_]{3,}")),
    ("Google API key (AIza)", re.compile(r"AIza[A-Za-z0-9_-]{3,}")),
    (
        "Приватный SSH/PEM ключ",
        re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"),
    ),
)

HISTORY_GREP_PATTERN = r"(sk-ant-|sk-proj-|gho_|ghp_|AIza|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----)"

CUSTOMER_PDF_PREFIXES = ("yamz-", "zmz-", "ямз_", "ямз-", "змз_", "змз-")

AI_TRAILER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Co-Authored-By", re.compile(r"(?i)\bco-authored-by\s*:?")),
    ("Generated with", re.compile(r"(?i)\bgenerated with\b")),
)

ENV_DIRECT_RE = re.compile(
    r"""(?:os\.environ(?:\.get)?|os\.getenv|\benv\.get)\(\s*["']([A-Z][A-Z0-9_]+)["']"""
    r"""|(?:os\.environ|\benv)\[\s*["']([A-Z][A-Z0-9_]+)["']\s*\]"""
    r"""|["']([A-Z][A-Z0-9_]+)["']\s+in\s+(?:os\.environ|\benv)\b"""
)
ENV_FSTRING_TUPLE_RE = re.compile(
    r"""f["']([A-Z][A-Z0-9_]*_)\{[A-Za-z_][A-Za-z0-9_]*\}["']\s+for\s+[A-Za-z_][A-Za-z0-9_]*\s+in\s+\(([^)]+)\)"""
)
ENV_EXAMPLE_ASSIGN_RE = re.compile(r"^\s*#?\s*([A-Z][A-Z0-9_]+)\s*=", re.MULTILINE)
ENV_EXAMPLE_TOKEN_RE = re.compile(r"\b([A-Z][A-Z0-9_]{2,})\b")

FENCED_CODE_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
MARKDOWN_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
EXTERNAL_SCHEMES = ("http://", "https://", "mailto:", "tel:", "data:", "javascript:")


@dataclass(frozen=True)
class CheckResult:
    name: str
    title: str
    status: Status
    detail: str
    findings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
            "findings": list(self.findings),
        }


@dataclass(frozen=True)
class PreflightReport:
    repo: str
    status: Status
    check_history: bool
    checks: list[CheckResult]

    def to_dict(self) -> dict[str, object]:
        return {
            "repo": self.repo,
            "status": self.status,
            "check_history": self.check_history,
            "summary": {
                "pass": sum(1 for item in self.checks if item.status == "PASS"),
                "warn": sum(1 for item in self.checks if item.status == "WARN"),
                "fail": sum(1 for item in self.checks if item.status == "FAIL"),
            },
            "checks": [item.to_dict() for item in self.checks],
        }


def combine_statuses(statuses: list[Status]) -> Status:
    if "FAIL" in statuses:
        return "FAIL"
    if "WARN" in statuses:
        return "WARN"
    return "PASS"


def redact_secret(raw: str) -> str:
    if raw.startswith("-----BEGIN"):
        return raw
    if len(raw) <= 8:
        return raw[:4] + "***"
    return f"{raw[:7]}***"


def run_git(repo: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def git_tracked_files(repo: Path) -> list[str]:
    proc = run_git(repo, ["ls-files", "-z"])
    if proc.returncode != 0:
        raise RuntimeError(f"Не удалось выполнить git ls-files в {repo}: {proc.stderr.strip()}")
    return [entry for entry in proc.stdout.split("\0") if entry]


def git_untracked_files(repo: Path) -> list[str]:
    proc = run_git(repo, ["ls-files", "--others", "--exclude-standard", "-z"])
    if proc.returncode != 0:
        return []
    return [entry for entry in proc.stdout.split("\0") if entry]


def scan_text_for_secrets(text: str, source_label: str) -> list[str]:
    findings: list[str] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        for label, pattern in SECRET_PATTERNS:
            for match in pattern.finditer(line):
                findings.append(f"{source_label}:{line_no}: {label} ({redact_secret(match.group(0))})")
    return findings


def classify_forbidden_path(rel_path: str) -> str | None:
    normalized = rel_path.replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.lstrip("/")
    if not normalized:
        return None
    parts = Path(normalized).parts
    name = Path(normalized).name
    lower_name = name.lower()

    if lower_name == ".env" or (lower_name.startswith(".env.") and lower_name != ".env.example"):
        return "локальный файл окружения (.env)"
    if lower_name.endswith((".pem", ".key")) or lower_name in ("id_rsa", "id_ed25519"):
        return "ключевой файл (*.pem/*.key/SSH)"
    if lower_name == "vehicles.json":
        return "файл автопарка заказчика (vehicles.json)"
    if lower_name == "fault_types.json":
        return "справочник неисправностей заказчика (fault_types.json)"
    if "mock_ml" in parts:
        return "сервис-заглушка заказчика (mock_ml/)"
    if "mock_toir" in parts:
        return "сервис-заглушка заказчика (mock_toir/)"
    if lower_name.endswith(".docx"):
        return "документ заказчика (*.docx)"
    if lower_name.endswith(".pdf"):
        if not normalized.startswith(DEMO_PDF_PREFIX):
            return "PDF вне учебного корпуса app/knowledge/demo/"
        if lower_name.startswith(CUSTOMER_PDF_PREFIXES):
            return "PDF заказчика внутри app/knowledge/demo/"
    if lower_name.endswith(
        (".sqlite3", ".sqlite", ".sqlite3-wal", ".sqlite3-shm", ".sqlite-wal", ".sqlite-shm")
    ):
        return "база данных SQLite (*.sqlite3)"
    return None


def check_tracked_secrets(repo: Path, tracked: list[str], untracked: list[str]) -> CheckResult:
    findings: list[str] = []
    for rel_path in tracked:
        file_path = repo / rel_path
        if not file_path.is_file():
            continue
        text = file_path.read_bytes().decode("utf-8", errors="ignore")
        findings.extend(scan_text_for_secrets(text, rel_path))

    if findings:
        return CheckResult(
            name="tracked_secrets",
            title="Секреты и ключи в отслеживаемых файлах",
            status="FAIL",
            detail=f"Обнаружено совпадений с токенами или приватными ключами: {len(findings)}.",
            findings=findings,
        )

    untracked_findings: list[str] = []
    for rel_path in untracked:
        file_path = repo / rel_path
        if not file_path.is_file():
            continue
        text = file_path.read_bytes().decode("utf-8", errors="ignore")
        untracked_findings.extend(scan_text_for_secrets(text, f"[untracked] {rel_path}"))

    if untracked_findings:
        return CheckResult(
            name="tracked_secrets",
            title="Секреты и ключи в отслеживаемых файлах",
            status="WARN",
            detail="В отслеживаемых файлах секретов нет, но найдены секреты в неотслеживаемых файлах рабочего каталога.",
            findings=untracked_findings,
        )

    return CheckResult(
        name="tracked_secrets",
        title="Секреты и ключи в отслеживаемых файлах",
        status="PASS",
        detail=f"Проверено отслеживаемых файлов: {len(tracked)}, ключей и токенов не найдено.",
    )


def check_customer_files(repo: Path, tracked: list[str], untracked: list[str]) -> CheckResult:
    findings: list[str] = []
    for rel_path in tracked:
        reason = classify_forbidden_path(rel_path)
        if reason is not None:
            findings.append(f"{rel_path}: {reason}")

    if findings:
        return CheckResult(
            name="customer_files",
            title="Материалы заказчика и базы SQLite в отслеживаемых файлах",
            status="FAIL",
            detail=f"В индексе Git обнаружены запрещённые файлы: {len(findings)}.",
            findings=findings,
        )

    untracked_findings: list[str] = []
    for rel_path in untracked:
        reason = classify_forbidden_path(rel_path)
        if reason is not None:
            untracked_findings.append(f"[untracked] {rel_path}: {reason}")

    if untracked_findings:
        return CheckResult(
            name="customer_files",
            title="Материалы заказчика и базы SQLite в отслеживаемых файлах",
            status="WARN",
            detail="В индексе Git запрещённых файлов нет, но в рабочем каталоге есть неигнорируемые файлы.",
            findings=untracked_findings,
        )

    demo_pdfs = [path for path in tracked if path.startswith(DEMO_PDF_PREFIX) and path.lower().endswith(".pdf")]
    return CheckResult(
        name="customer_files",
        title="Материалы заказчика и базы SQLite в отслеживаемых файлах",
        status="PASS",
        detail=(
            f"Запрещённых материалов заказчика и баз *.sqlite3 нет "
            f"(учебных PDF в {DEMO_PDF_PREFIX}: {len(demo_pdfs)})."
        ),
    )


def check_git_history(repo: Path, enabled: bool) -> CheckResult:
    if not enabled:
        return CheckResult(
            name="git_history",
            title="История коммитов (секреты, файлы заказчика, базы)",
            status="PASS",
            detail="Глубокая проверка истории не запрошена (флаг --check-history не указан).",
        )

    findings: list[str] = []

    names_proc = run_git(repo, ["log", "--all", "--root", "--name-only", "--pretty=format:COMMIT:%H"])
    if names_proc.returncode != 0:
        err = names_proc.stderr.strip() or "ошибка git log --name-only"
        if "does not have any commits yet" in err.lower():
            return CheckResult(
                name="git_history",
                title="История коммитов (секреты, файлы заказчика, базы)",
                status="WARN",
                detail="В репозитории ещё нет коммитов для проверки истории.",
            )
        return CheckResult(
            name="git_history",
            title="История коммитов (секреты, файлы заказчика, базы)",
            status="FAIL",
            detail=f"Не удалось прочитать историю файлов в Git: {err}",
            findings=[err],
        )

    if not names_proc.stdout.strip() and not resolve_commit_refs(repo):
        return CheckResult(
            name="git_history",
            title="История коммитов (секреты, файлы заказчика, базы)",
            status="WARN",
            detail="В репозитории ещё нет коммитов для проверки истории.",
        )

    current_commit = ""
    seen_path_hits: set[tuple[str, str]] = set()
    for raw_line in names_proc.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("COMMIT:"):
            current_commit = line.removeprefix("COMMIT:")[:12]
            continue
        reason = classify_forbidden_path(line)
        if reason is not None and (current_commit, line) not in seen_path_hits:
            seen_path_hits.add((current_commit, line))
            findings.append(f"commit {current_commit}: {line} ({reason})")

    diff_proc = run_git(
        repo,
        ["log", "--all", "--root", "--text", "-G", HISTORY_GREP_PATTERN, "-p", "--pretty=format:COMMIT:%H"],
    )
    if diff_proc.returncode != 0:
        err = diff_proc.stderr.strip() or "ошибка git log -p"
        if "does not have any commits yet" in err.lower():
            return CheckResult(
                name="git_history",
                title="История коммитов (секреты, файлы заказчика, базы)",
                status="WARN",
                detail="В репозитории ещё нет коммитов для проверки истории.",
            )
        return CheckResult(
            name="git_history",
            title="История коммитов (секреты, файлы заказчика, базы)",
            status="FAIL",
            detail=f"Не удалось прочитать историю патчей в Git: {err}",
            findings=[err],
        )

    if diff_proc.stdout:
        current_commit = ""
        current_file = "<history>"
        old_file = "<history>"
        seen_secret_hits: set[tuple[str, str, str]] = set()
        for line in diff_proc.stdout.splitlines():
            if line.startswith("COMMIT:"):
                current_commit = line.removeprefix("COMMIT:")[:12]
                current_file = "<history>"
                old_file = "<history>"
                continue
            if line.startswith("diff --git "):
                current_file = "<history>"
                old_file = "<history>"
                continue
            if line.startswith("--- a/"):
                old_file = line.removeprefix("--- a/")
                current_file = old_file
                continue
            if line.startswith("+++ b/"):
                current_file = line.removeprefix("+++ b/")
                continue
            if line.startswith("+++ /dev/null"):
                current_file = old_file
                continue
            if not (line.startswith("+") or line.startswith("-")) or line.startswith(("+++", "---")):
                continue
            content = line[1:]
            for label, pattern in SECRET_PATTERNS:
                for match in pattern.finditer(content):
                    redacted = redact_secret(match.group(0))
                    key = (current_commit, current_file, label)
                    if key not in seen_secret_hits:
                        seen_secret_hits.add(key)
                        findings.append(f"commit {current_commit} ({current_file}): {label} ({redacted})")

    if findings:
        return CheckResult(
            name="git_history",
            title="История коммитов (секреты, файлы заказчика, базы)",
            status="FAIL",
            detail=f"В истории коммитов обнаружены утечки: {len(findings)}.",
            findings=findings,
        )

    return CheckResult(
        name="git_history",
        title="История коммитов (секреты, файлы заказчика, базы)",
        status="PASS",
        detail="История коммитов проверена: секретов, файлов заказчика и баз *.sqlite3 не обнаружено.",
    )


def resolve_commit_refs(repo: Path) -> list[str]:
    refs: list[str] = []
    for candidate in ("main", "origin/main", "HEAD"):
        proc = run_git(repo, ["rev-parse", "--verify", "--quiet", candidate])
        if proc.returncode == 0:
            refs.append(candidate)
    return refs


def check_commit_trailers(repo: Path) -> CheckResult:
    refs = resolve_commit_refs(repo)
    if not refs:
        return CheckResult(
            name="commit_trailers",
            title="Отсутствие ИИ-трейлеров в коммитах main",
            status="WARN",
            detail="В репозитории ещё нет коммитов для проверки.",
        )

    proc = run_git(repo, ["log", *refs, "--pretty=format:%H%x1f%s%x1f%B%x1e"])
    if proc.returncode != 0:
        return CheckResult(
            name="commit_trailers",
            title="Отсутствие ИИ-трейлеров в коммитах main",
            status="WARN",
            detail="Не удалось прочитать историю коммитов.",
        )

    findings: list[str] = []
    commit_count = 0
    for record in proc.stdout.split("\x1e"):
        record = record.strip()
        if not record:
            continue
        parts = record.split("\x1f", 2)
        if len(parts) != 3:
            continue
        sha, subject, body = parts
        commit_count += 1
        for label, pattern in AI_TRAILER_PATTERNS:
            if pattern.search(body):
                findings.append(f"commit {sha[:12]} ({subject}): найден трейлер «{label}»")

    if findings:
        return CheckResult(
            name="commit_trailers",
            title="Отсутствие ИИ-трейлеров в коммитах main",
            status="WARN",
            detail=f"В истории коммитов обнаружены ИИ-трейлеры ({len(findings)} из {commit_count} коммитов).",
            findings=findings,
        )

    return CheckResult(
        name="commit_trailers",
        title="Отсутствие ИИ-трейлеров в коммитах main",
        status="PASS",
        detail=f"Проверено коммитов: {commit_count}, трейлеров Co-Authored-By и Generated with нет.",
    )


def extract_app_env_vars(app_dir: Path) -> set[str]:
    if not app_dir.is_dir():
        return set()
    variables: set[str] = set()
    for py_file in sorted(app_dir.rglob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        for match in ENV_DIRECT_RE.finditer(text):
            name = next((group for group in match.groups() if group), None)
            if name:
                variables.add(name)
        for match in ENV_FSTRING_TUPLE_RE.finditer(text):
            prefix, raw_items = match.group(1), match.group(2)
            for item in re.findall(r"""["']([A-Z0-9_]+)["']""", raw_items):
                variables.add(f"{prefix}{item}")
    return variables


def check_env_example(repo: Path) -> CheckResult:
    env_example = repo / ".env.example"
    if not env_example.is_file():
        return CheckResult(
            name="env_example",
            title="Полнота .env.example относительно app/",
            status="FAIL",
            detail="Файл .env.example отсутствует.",
            findings=[".env.example: файл не найден"],
        )

    env_text = env_example.read_text(encoding="utf-8")
    assigned_vars = set(ENV_EXAMPLE_ASSIGN_RE.findall(env_text))
    mentioned_vars = set(ENV_EXAMPLE_TOKEN_RE.findall(env_text))

    app_vars = extract_app_env_vars(repo / "app")
    missing = sorted(app_vars - mentioned_vars)
    comment_only = sorted((app_vars & mentioned_vars) - assigned_vars)

    if missing or comment_only:
        findings = [f"Не описана в .env.example: {name}" for name in missing] + [
            f"Только в комментарии .env.example: {name}" for name in comment_only
        ]
        covered = len(app_vars) - len(missing)
        return CheckResult(
            name="env_example",
            title="Полнота .env.example относительно app/",
            status="WARN",
            detail=(
                f"В .env.example отражено {covered} из {len(app_vars)} переменных app/; "
                f"требуют внимания: {', '.join(missing + comment_only)}."
            ),
            findings=findings,
        )

    return CheckResult(
        name="env_example",
        title="Полнота .env.example относительно app/",
        status="PASS",
        detail=f"Все переменные окружения из app/ ({len(app_vars)}) отражены в .env.example.",
    )


def check_cost_calculator(repo: Path) -> CheckResult:
    xlsx_path = repo / "docs" / "cost-calculator.xlsx"
    if not xlsx_path.is_file():
        return CheckResult(
            name="cost_calculator",
            title="Таблица расчёта экономики docs/cost-calculator.xlsx",
            status="FAIL",
            detail="Файл docs/cost-calculator.xlsx отсутствует.",
            findings=["docs/cost-calculator.xlsx: файл не найден"],
        )

    if xlsx_path.stat().st_size == 0 or not zipfile.is_zipfile(xlsx_path):
        return CheckResult(
            name="cost_calculator",
            title="Таблица расчёта экономики docs/cost-calculator.xlsx",
            status="FAIL",
            detail="Файл docs/cost-calculator.xlsx не является валидным архивом ZIP/XLSX.",
            findings=["docs/cost-calculator.xlsx: повреждённый или не-ZIP файл"],
        )

    try:
        with zipfile.ZipFile(xlsx_path) as archive:
            corrupted = archive.testzip()
            names = set(archive.namelist())
    except (zipfile.BadZipFile, OSError) as error:
        return CheckResult(
            name="cost_calculator",
            title="Таблица расчёта экономики docs/cost-calculator.xlsx",
            status="FAIL",
            detail=f"Ошибка чтения docs/cost-calculator.xlsx: {error}.",
            findings=[f"docs/cost-calculator.xlsx: {error}"],
        )

    if corrupted is not None:
        return CheckResult(
            name="cost_calculator",
            title="Таблица расчёта экономики docs/cost-calculator.xlsx",
            status="FAIL",
            detail=f"В архиве docs/cost-calculator.xlsx повреждён элемент {corrupted}.",
            findings=[f"docs/cost-calculator.xlsx: повреждён {corrupted}"],
        )

    required_entries = {"xl/workbook.xml", "[Content_Types].xml"}
    missing_entries = sorted(required_entries - names)
    has_sheet = any(name.startswith("xl/worksheets/") and name.endswith(".xml") for name in names)
    if missing_entries or not has_sheet:
        return CheckResult(
            name="cost_calculator",
            title="Таблица расчёта экономики docs/cost-calculator.xlsx",
            status="FAIL",
            detail="Архив docs/cost-calculator.xlsx не содержит обязательной структуры книги Excel (xl/workbook.xml).",
            findings=[f"docs/cost-calculator.xlsx: нет элементов {', '.join(missing_entries or ['xl/worksheets/*.xml'])}"],
        )

    return CheckResult(
        name="cost_calculator",
        title="Таблица расчёта экономики docs/cost-calculator.xlsx",
        status="PASS",
        detail=f"Файл docs/cost-calculator.xlsx валиден ({len(names)} элементов в архиве XLSX).",
    )


def strip_code_blocks(markdown_text: str) -> str:
    without_fenced = FENCED_CODE_RE.sub("", markdown_text)
    return INLINE_CODE_RE.sub("", without_fenced)


def normalize_link_target(raw_target: str) -> str:
    target = raw_target.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1].strip()
    elif " " in target:
        target = target.split(" ", 1)[0].strip()
    return target


def is_tracked_path_or_dir(rel_target: str, tracked_set: set[str]) -> bool:
    if rel_target == ".":
        return bool(tracked_set)
    if rel_target in tracked_set:
        return True
    prefix = f"{rel_target.rstrip('/')}/"
    return any(item.startswith(prefix) for item in tracked_set)


def check_markdown_links(repo: Path, tracked: set[str] | list[str] | None = None) -> CheckResult:
    repo_root = repo.resolve()
    tracked_set = set(git_tracked_files(repo_root)) if tracked is None else set(tracked)
    readme = repo / "README.md"
    if not readme.is_file():
        return CheckResult(
            name="markdown_links",
            title="Локальные ссылки в README.md и docs/*.md",
            status="FAIL",
            detail="Корневой файл README.md отсутствует.",
            findings=["README.md: файл не найден"],
        )

    docs_dir = repo / "docs"
    md_files = [readme]
    if docs_dir.is_dir():
        md_files.extend(sorted(docs_dir.glob("*.md")))

    broken: list[str] = []
    checked_links = 0
    for md_file in md_files:
        rel_md = md_file.relative_to(repo).as_posix()
        cleaned = strip_code_blocks(md_file.read_text(encoding="utf-8"))
        for match in MARKDOWN_LINK_RE.finditer(cleaned):
            target = normalize_link_target(match.group(1))
            if not target or target.startswith("#") or target.lower().startswith(EXTERNAL_SCHEMES):
                continue
            path_part = unquote(target.split("#", 1)[0].split("?", 1)[0]).strip()
            if not path_part:
                continue
            checked_links += 1
            candidate = (repo_root / path_part.lstrip("/")) if path_part.startswith("/") else (md_file.parent / path_part)
            resolved = candidate.resolve()
            if (
                not resolved.is_relative_to(repo_root)
                or not resolved.exists()
                or not is_tracked_path_or_dir(resolved.relative_to(repo_root).as_posix(), tracked_set)
            ):
                broken.append(f"{rel_md} -> {target}")

    if broken:
        return CheckResult(
            name="markdown_links",
            title="Локальные ссылки в README.md и docs/*.md",
            status="FAIL",
            detail=f"Найдены битые локальные ссылки в документации: {len(broken)}.",
            findings=broken,
        )

    return CheckResult(
        name="markdown_links",
        title="Локальные ссылки в README.md и docs/*.md",
        status="PASS",
        detail=f"Проверено файлов документации: {len(md_files)}, локальных ссылок: {checked_links}, битых ссылок нет.",
    )


def run_preflight(repo: Path, *, check_history: bool = False) -> PreflightReport:
    repo_path = repo.resolve()
    tracked = git_tracked_files(repo_path)
    untracked = git_untracked_files(repo_path)

    checks = [
        check_tracked_secrets(repo_path, tracked, untracked),
        check_customer_files(repo_path, tracked, untracked),
        check_git_history(repo_path, check_history),
        check_commit_trailers(repo_path),
        check_env_example(repo_path),
        check_cost_calculator(repo_path),
        check_markdown_links(repo_path, set(tracked)),
    ]
    overall = combine_statuses([item.status for item in checks])
    return PreflightReport(
        repo=str(repo_path),
        status=overall,
        check_history=check_history,
        checks=checks,
    )


def format_report(report: PreflightReport) -> str:
    lines = [
        f"Предрелизный аудит публичного репозитория: {report.status}",
        f"Репозиторий: {report.repo}",
        f"Проверка истории коммитов: {'включена' if report.check_history else 'выключена'}",
        "",
    ]
    for check in report.checks:
        lines.append(f"[{check.status}] {check.title}: {check.detail}")
        for finding in check.findings:
            lines.append(f"  - {finding}")
    data = report.to_dict()["summary"]
    assert isinstance(data, dict)
    lines.append("")
    lines.append(f"Итог: {report.status} (PASS: {data['pass']}, WARN: {data['warn']}, FAIL: {data['fail']})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="preflight_public_release",
        description="Предрелизный аудит перед открытием репозитория из PRIVATE в PUBLIC (#130, #146)",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=ROOT,
        help="Путь к проверяемому Git-репозиторию (по умолчанию корень проекта)",
    )
    parser.add_argument(
        "--check-history",
        action="store_true",
        help="Сканировать всю историю коммитов на утечки ключей и материалов заказчика",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Вывести отчёт в формате JSON",
    )
    args = parser.parse_args(argv)

    report = run_preflight(args.repo, check_history=args.check_history)
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 1 if report.status == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
