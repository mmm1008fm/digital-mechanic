"""Collect a compact, read-only handoff context from Git and GitHub."""

import argparse
import json
import subprocess
import sys
import tomllib
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPO = "mmm1008fm/digital-mechanic"
ISSUE_FIELDS = "number,title,state,updatedAt,assignees,milestone,url"
PULL_FIELDS = "number,title,state,isDraft,updatedAt,mergedAt,headRefName,headRefOid,baseRefName,reviewDecision,url"
ISSUE_SCAN_LIMIT = 200
PULL_SCAN_LIMIT = 60
AGENT_CONFIG = ROOT / ".codex" / "agents" / "backlog-archivist.toml"
HISTORY_FILE = ROOT / "docs" / "project-history.md"


def run(*args: str) -> str:
    command = subprocess.run(
        args, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace", timeout=20
    )
    if command.returncode:
        raise RuntimeError(f"{args[0]} exited with code {command.returncode}")
    return command.stdout.strip()


def parse_time(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Time must include UTC or another explicit offset")
    return stamp.astimezone(UTC)


def since_argument(value: str) -> datetime:
    try:
        return parse_time(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Use ISO 8601 with an offset, e.g. 2026-11-26T10:41:00Z") from error


def iso_utc(stamp: datetime) -> str:
    return stamp.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def git_context(limit: int, since: datetime | None) -> dict:
    log = run("git", "log", "--all", f"-{limit}", "--format=%H%x1f%cI%x1f%s")
    commits = []
    for line in log.splitlines():
        oid, stamp, subject = line.split("\x1f", 2)
        timestamp = parse_time(stamp)
        if since is None or timestamp >= since:
            commits.append({"oid": oid, "at": iso_utc(timestamp), "subject": subject})
    return {
        "branch": run("git", "branch", "--show-current") or None,
        "head": run("git", "rev-parse", "HEAD"),
        "origin_main_at_last_fetch": run(
            "git", "for-each-ref", "--format=%(objectname)", "refs/remotes/origin/main"
        ) or None,
        "working_tree_dirty": bool(run("git", "status", "--porcelain")),
        "recent_commits": commits,
    }


def github(*args: str, warnings: list[str], label: str, lines: bool = False):
    try:
        output = run("gh", *args)
        return [json.loads(line) for line in output.splitlines()] if lines else json.loads(output)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        warnings.append(f"{label}: {type(error).__name__}. Remote state unavailable.")
        return None


def github_context(limit: int, since: datetime | None, focus: list[int], warnings: list[str]) -> dict:
    issues = github(
        "issue", "list", "--repo", REPO, "--state", "all", "--limit", str(ISSUE_SCAN_LIMIT),
        "--json", ISSUE_FIELDS, warnings=warnings, label="GitHub issues",
    )
    pulls = github(
        "pr", "list", "--repo", REPO, "--state", "all", "--limit", str(PULL_SCAN_LIMIT),
        "--json", PULL_FIELDS, warnings=warnings, label="GitHub pull requests",
    )
    branches = github(
        "api", "--paginate", f"repos/{REPO}/branches?per_page=100", "--jq",
        ".[] | {name, oid: .commit.sha}", warnings=warnings, label="GitHub branches", lines=True,
    )

    def updated(rows: list[dict]) -> list[dict]:
        ordered = sorted(rows, key=lambda row: row["updatedAt"], reverse=True)
        return [row for row in ordered if since is None or parse_time(row["updatedAt"]) >= since][:limit]

    counts = None
    recent = None
    if issues is not None:
        if len(issues) == ISSUE_SCAN_LIMIT:
            warnings.append("Issue scan hit its limit. Totals describe the loaded subset.")
        milestone_issues = [row for row in issues if row["milestone"]]
        counts = dict(Counter(row["state"] for row in milestone_issues))
        recent = [
            {**row, "assignees": [actor["login"] for actor in row["assignees"]]}
            for row in updated(issues)
        ]

    pull_counts = None
    open_pulls = None
    recent_closed_pulls = None
    if pulls is not None:
        if len(pulls) == PULL_SCAN_LIMIT:
            warnings.append("Pull request scan hit its limit. Counts and branch links may be incomplete.")
        pull_counts = dict(Counter(row["state"] for row in pulls))
        open_pulls = [row for row in pulls if row["state"] == "OPEN"]
        recent_closed_pulls = updated([row for row in pulls if row["state"] != "OPEN"])

    remote_main = None
    unlinked_branches = None
    if branches is not None:
        remote_main = next((branch["oid"] for branch in branches if branch["name"] == "main"), None)
        if pulls is not None:
            pull_heads = {row["headRefName"] for row in pulls}
            unlinked_branches = [
                branch for branch in branches if branch["name"] != "main" and branch["name"] not in pull_heads
            ]

    blockers = {
        str(number): github(
            "api", f"repos/{REPO}/issues/{number}/dependencies/blocked_by?per_page=100",
            "--jq", "[.[] | {number, state}]", warnings=warnings, label=f"Blockers for #{number}",
        )
        for number in focus
    }
    return {
        "repo": REPO,
        "remote_main": remote_main,
        "milestone_issue_counts": counts,
        "recent_issues": recent,
        "pull_request_counts": pull_counts,
        "open_pull_requests": open_pulls,
        "recent_closed_pull_requests": recent_closed_pulls,
        "branches_without_listed_pr": unlinked_branches,
        "focused_issue_blockers": blockers,
    }


def progress(snapshot: dict, limit: int) -> str:
    remote = snapshot["github"]
    repo_url = f"https://github.com/{remote['repo']}"
    lines = [f"# Прогресс проекта · {snapshot['queried_at_utc']}", ""]
    main_oid = remote["remote_main"]
    if main_oid:
        lines.append(f"- `main` на GitHub — [{main_oid[:7]}]({repo_url}/commit/{main_oid})")
    else:
        lines.append("- Текущий `main` на GitHub не проверен")
    pulls = remote["pull_request_counts"]
    if pulls is not None:
        lines.append(f"- PR открыто {pulls.get('OPEN', 0)}, слито {pulls.get('MERGED', 0)} [Список PR]({repo_url}/pulls)")
    issues = remote["milestone_issue_counts"]
    if issues is not None:
        lines.append(
            f"- Карточек в этапах открыто {issues.get('OPEN', 0)}, закрыто {issues.get('CLOSED', 0)} "
            f"[Этапы]({repo_url}/milestones)"
        )

    open_pulls = remote["open_pull_requests"]
    if open_pulls:
        ordered = sorted(
            open_pulls, key=lambda row: (row["reviewDecision"] == "APPROVED", row["updatedAt"]), reverse=True
        )
        lines.extend(["", f"## Открытые PR · {min(limit, len(ordered))} из {len(ordered)}", ""])
        for row in ordered[:limit]:
            if row["isDraft"]:
                state = "черновик"
            else:
                state = {
                    "APPROVED": "одобрен, ожидает слияния",
                    "CHANGES_REQUESTED": "запрошены правки",
                }.get(row["reviewDecision"], "ожидает ревью")
            lines.append(f"- [#{row['number']} {row['title']}]({row['url']}) → `{row['baseRefName']}` · {state}")

    merged = [row for row in remote["recent_closed_pull_requests"] or [] if row["state"] == "MERGED"]
    if merged:
        lines.extend(["", "## Недавние слияния", ""])
        for row in merged:
            lines.append(f"- [#{row['number']} {row['title']}]({row['url']}) → `{row['baseRefName']}` · {row['mergedAt']}")

    branches = remote["branches_without_listed_pr"]
    if branches:
        lines.extend(["", f"## Ветки без PR в сводке · {min(limit, len(branches))} из {len(branches)}", ""])
        for branch in branches[:limit]:
            oid = branch["oid"]
            lines.append(f"- `{branch['name']}` · [{oid[:7]}]({repo_url}/commit/{oid})")

    blockers = remote["focused_issue_blockers"]
    if blockers:
        lines.extend(["", "## Зависимости выбранных задач", ""])
        for number, rows in blockers.items():
            task = f"[#{number}]({repo_url}/issues/{number})"
            if rows is None:
                lines.append(f"- {task} · связи не проверены")
                continue
            blocking = [f"[#{row['number']}]({repo_url}/issues/{row['number']})" for row in rows if row["state"] == "open"]
            lines.append(f"- {task} · " + ("ждёт " + ", ".join(blocking) if blocking else "открытых блокеров нет"))

    if snapshot["warnings"]:
        lines.extend(["", "## Ограничения сверки", "", *(f"- {warning}" for warning in snapshot["warnings"])])
    return "\n".join(lines)


def review(snapshot: dict, executable: str) -> str:
    agent = tomllib.loads(AGENT_CONFIG.read_text(encoding="utf-8"))
    handoff, _, history = HISTORY_FILE.read_text(encoding="utf-8").partition("\n## Хронология")
    table = history.split("\n## ", 1)[0]
    rows = [line for line in table.splitlines() if line.startswith("| ")][2:][-8:]
    prompt = "\n\n".join((
        agent["developer_instructions"],
        "Короткая сверка без правок. Данные уже собраны. Используй только вложенные сведения. "
        "Верни короткую сводку в Markdown. Укажи состояние main, изменения в PR и ветках, "
        "фактически выполненные проверки и ближайшие зависимости. Свежие статусы бери из snapshot. "
        "Инструменты не вызывай.",
        "<project_history>\n" + handoff + "\n".join(rows) + "\n</project_history>",
        "<snapshot>\n" + json.dumps(snapshot, ensure_ascii=False) + "\n</snapshot>",
    ))
    reply = subprocess.run(
        [executable, "exec", "--ephemeral", "--json", "--ignore-user-config", "--sandbox", "read-only",
         "-m", agent["model"], "-c", f'model_reasoning_effort="{agent["model_reasoning_effort"]}"', "-"],
        cwd=ROOT, input=prompt, capture_output=True, encoding="utf-8", errors="replace", timeout=90,
    )
    if reply.returncode:
        raise RuntimeError(f"Codex exited with code {reply.returncode}. Check CLI and model availability.")
    messages = []
    for line in reply.stdout.splitlines():
        if line.startswith('{"'):
            event = json.loads(line)
            item = event.get("item", {})
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                messages.append(item["text"])
    if not messages:
        raise RuntimeError("Codex returned no review text")
    return messages[-1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", type=since_argument, help="Only show new activity since this ISO 8601 time")
    parser.add_argument("--limit", type=int, choices=range(1, 31), default=12, metavar="1..30")
    parser.add_argument("--issue", action="append", type=int, default=[], help="Inspect native blockers for an issue")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--progress", action="store_true", help="Show current GitHub progress as Markdown without a model")
    output.add_argument("--review", action="store_true", help="Ask the configured Codex model for a read-only handoff")
    parser.add_argument("--codex-exe", default="codex", help="Codex executable for --review")
    args = parser.parse_args()
    focus = list(dict.fromkeys(args.issue))
    if len(focus) > 5 or any(number < 1 for number in focus):
        parser.error("Specify up to five positive issue numbers")

    warnings = []
    verified_at = datetime.now(UTC)
    try:
        local = git_context(args.limit, args.since)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"Local Git context unavailable: {type(error).__name__}\n")
    remote = github_context(args.limit, args.since, focus, warnings)
    snapshot = {
        "queried_at_utc": iso_utc(verified_at),
        "since_utc": iso_utc(args.since) if args.since else None,
        "git": local,
        "github": remote,
        "warnings": warnings,
    }
    sys.stdout.reconfigure(encoding="utf-8")
    if args.review:
        try:
            print(review(snapshot, args.codex_exe))
        except RuntimeError as error:
            parser.exit(1, f"Review unavailable: {error}\n")
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            parser.exit(1, f"Review unavailable: {type(error).__name__}\n")
    elif args.progress:
        print(progress(snapshot, args.limit))
    else:
        print(json.dumps(snapshot, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
