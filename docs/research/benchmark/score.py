"""Summarize a counterbalanced time-to-accepted-answer trial."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from math import ceil
from pathlib import Path
from statistics import mean, median


MODES = ("baseline", "candidate")
DISPOSITIONS = ("answer", "clarify", "abstain")
ACCEPTANCE_FLOOR = 0.90
TARGET_SPEEDUP = 5


@dataclass(frozen=True)
class Observation:
    expected: str
    elapsed: int | None
    accepted: bool
    critical: bool


def index_cases(case_pack):
    cases = {}
    for case in case_pack["cases"]:
        case_id = case["case_id"]
        if not isinstance(case_id, str) or not case_id.strip() or case_id in cases:
            raise ValueError(f"Missing or duplicate case ID: {case_id!r}")
        if case["expected_disposition"] not in DISPOSITIONS:
            raise ValueError(f"Invalid expected disposition for {case_id}")
        if not isinstance(case["group"], str) or not case["group"].strip():
            raise ValueError(f"Missing group for {case_id}")
        cases[case_id] = case
    return cases


def read_trials(cases, assignments, trials, timeout):
    planned = Counter(
        (row["participant_id"], case_id, mode)
        for row in assignments
        for mode in MODES
        for case_id in row[mode]
    )
    observations = {mode: [] for mode in MODES}
    by_participant = defaultdict(Counter)
    by_case = defaultdict(Counter)
    recorded = Counter()
    seen = set()
    for row in trials:
        participant, case_id = row["participant_id"], row["case_id"]
        mode = row["mode"]
        if not isinstance(participant, str) or not participant.strip():
            raise ValueError("Participant ID is required")
        if case_id not in cases or mode not in MODES:
            raise ValueError(f"Unknown case or mode: {case_id!r}, {mode!r}")
        if (participant, case_id) in seen:
            raise ValueError(f"{participant} was assigned {case_id} more than once")
        seen.add((participant, case_id))
        recorded[(participant, case_id, mode)] += 1

        case = cases[case_id]
        elapsed, disposition = row["elapsed_seconds"], row["disposition"]
        accepted, critical = row["judge_accepted"], row["critical_error"]
        if type(accepted) is not bool or type(critical) is not bool:
            raise ValueError(f"Missing boolean judgment for {participant}/{case_id}")
        if elapsed is None:
            if disposition is not None or accepted:
                raise ValueError(f"A missing answer cannot be accepted or classified: {participant}/{case_id}")
        elif type(elapsed) is not int or not 1 <= elapsed <= timeout or disposition not in DISPOSITIONS:
            raise ValueError(f"Invalid time or disposition for {participant}/{case_id}")

        expected = case["expected_disposition"]
        result_accepted = accepted and disposition == expected and not critical
        by_participant[(participant, case["group"], expected)][mode] += 1
        by_case[case_id][mode] += 1
        observations[mode].append(Observation(expected, elapsed, result_accepted, critical))

    if not seen:
        raise ValueError("No trials recorded")
    if recorded != planned:
        raise ValueError("Recorded trials do not match planned assignments")
    for (participant, group, expected), count in by_participant.items():
        if count["baseline"] != count["candidate"]:
            raise ValueError(f"Unbalanced assignments for {participant}/{group}/{expected}")
    for case_id, count in by_case.items():
        if count["baseline"] != count["candidate"]:
            raise ValueError(f"Case {case_id} is not balanced across modes")
    return observations


def acceptance(rows):
    accepted = sum(row.accepted for row in rows)
    rate = accepted / len(rows) if rows else None
    return {"assigned": len(rows), "accepted": accepted, "rate": rate}


def timings(values):
    if not values:
        return {"mean": None, "median": None, "p90": None}
    ordered = sorted(values)
    return {"mean": mean(values), "median": median(values), "p90": ordered[ceil(0.9 * len(values)) - 1]}


def summarize(rows, timeout):
    accepted_times = [row.elapsed for row in rows if row.accepted]
    scored_times = [row.elapsed if row.accepted else timeout for row in rows]
    return {
        **acceptance(rows),
        "no_submission": sum(row.elapsed is None for row in rows),
        "critical_errors": sum(row.critical for row in rows),
        "scored_seconds": timings(scored_times),
        "accepted_seconds": timings(accepted_times),
        "by_expected_disposition": {
            expected: acceptance([row for row in rows if row.expected == expected])
            for expected in DISPOSITIONS
        },
        "clarify_or_abstain": acceptance([row for row in rows if row.expected != "answer"]),
    }


def meets_acceptance(before, after):
    return before is not None and after is not None and after >= max(before, ACCEPTANCE_FLOOR)


def score(case_pack, run):
    if type(case_pack["synthetic"]) is not bool or type(run["synthetic"]) is not bool:
        raise ValueError("The case pack and run must declare whether they are synthetic")
    timeout = run["timeout_seconds"]
    if type(timeout) is not int or timeout <= 0:
        raise ValueError("timeout_seconds must be a positive integer")
    observations = read_trials(index_cases(case_pack), run["assignments"], run["trials"], timeout)
    results = {mode: summarize(rows, timeout) for mode, rows in observations.items()}
    before, after = results["baseline"], results["candidate"]
    speedup = before["scored_seconds"]["mean"] / after["scored_seconds"]["mean"]
    acceptance_gates = {
        expected: meets_acceptance(
            before["by_expected_disposition"][expected]["rate"],
            after["by_expected_disposition"][expected]["rate"],
        )
        for expected in DISPOSITIONS
    }
    no_critical_errors = after["critical_errors"] == 0
    return {
        "synthetic": case_pack["synthetic"] or run["synthetic"],
        "timeout_seconds": timeout,
        "speedup": speedup,
        "target_speedup": TARGET_SPEEDUP,
        "acceptance_floor": ACCEPTANCE_FLOOR,
        "acceptance_gates": acceptance_gates,
        "critical_error_gate_met": no_critical_errors,
        "gate_met_on_input": speedup >= TARGET_SPEEDUP and all(acceptance_gates.values()) and no_critical_errors,
        **results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("runs", type=Path)
    args = parser.parse_args()
    try:
        case_pack = json.loads(args.cases.read_text(encoding="utf-8"))
        run = json.loads(args.runs.read_text(encoding="utf-8"))
        result = score(case_pack, run)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
