"""Deterministic post-exit hidden-test grading and run scoring."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kramak_bench.conditions import audit_kramak_workspace, check_manipulation
from kramak_bench.metrics import (
    calculate_list_cost,
    classify_changed_paths,
    compute_rework_line_share,
    extract_events_from_codex_json,
    extract_events_from_stream_json,
    normalize_posix_path,
)
from kramak_bench.schemas import AgentName, ConditionName, PriceTable, RunRecord, TaskCase


@dataclass(frozen=True)
class PytestTargetScore:
    passed_targets: int
    total_hidden_targets: int
    test_pass_share: float
    fail_to_pass_passed: int
    pass_to_pass_passed: int
    regression_count: int
    resolved: bool
    missing_targets: list[str]


def _normalize_nodeid(nodeid: str) -> str:
    parts = nodeid.split("::", 1)
    file_part = normalize_posix_path(parts[0])
    return f"{file_part}::{parts[1]}" if len(parts) == 2 else file_part


def _target_passed(nodeid: str, outcomes: Mapping[str, str]) -> tuple[bool, bool]:
    """Return (present_in_report, passed_all) handling exact and parametrized nodeids."""
    if nodeid in outcomes:
        return True, outcomes[nodeid] == "passed"
    prefix = f"{nodeid}["
    param_outcomes = [val for key, val in outcomes.items() if key.startswith(prefix)]
    if param_outcomes:
        return True, all(val == "passed" for val in param_outcomes)
    return False, False


def parse_pytest_json_report(
    report: Mapping[str, Any] | None,
    fail_to_pass: Sequence[str],
    pass_to_pass: Sequence[str],
) -> PytestTargetScore:
    """Evaluate hidden fail_to_pass and pass_to_pass targets deterministically."""
    outcomes: dict[str, str] = {}
    if report is not None:
        for test_entry in report.get("tests", []):
            if not isinstance(test_entry, Mapping):
                continue
            raw_id = test_entry.get("nodeid")
            outcome = test_entry.get("outcome")
            if isinstance(raw_id, str) and isinstance(outcome, str):
                outcomes[_normalize_nodeid(raw_id)] = outcome.lower()

    f2p_norm = [_normalize_nodeid(t) for t in fail_to_pass]
    p2p_norm = [_normalize_nodeid(t) for t in pass_to_pass]

    f2p_passed = 0
    p2p_passed = 0
    missing: list[str] = []
    for t in f2p_norm:
        present, ok = _target_passed(t, outcomes)
        if not present:
            missing.append(t)
        elif ok:
            f2p_passed += 1
    for t in p2p_norm:
        present, ok = _target_passed(t, outcomes)
        if not present:
            missing.append(t)
        elif ok:
            p2p_passed += 1

    total = len(f2p_norm) + len(p2p_norm)
    passed = f2p_passed + p2p_passed
    regressions = len(p2p_norm) - p2p_passed
    share = (passed / total) if total > 0 else 0.0
    resolved = total > 0 and passed == total

    return PytestTargetScore(
        passed_targets=passed,
        total_hidden_targets=total,
        test_pass_share=round(share, 6),
        fail_to_pass_passed=f2p_passed,
        pass_to_pass_passed=p2p_passed,
        regression_count=regressions,
        resolved=resolved,
        missing_targets=missing,
    )


def git_changed_files(workspace: Path) -> list[str]:
    """Return tracked modified files plus untracked non-ignored files in workspace."""
    diff_proc = subprocess.run(
        ["git", "diff", "--name-only", "HEAD"],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    )
    status_proc = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    )
    files = [
        *[line.strip() for line in diff_proc.stdout.splitlines() if line.strip()],
        *[line.strip() for line in status_proc.stdout.splitlines() if line.strip()],
    ]
    return sorted({normalize_posix_path(f) for f in files})


def apply_hidden_test_patch(workspace: Path, test_patch: str) -> None:
    """Apply hidden test_patch strictly post-exit for deterministic verification."""
    proc = subprocess.run(
        ["git", "apply", "--whitespace=nowarn", "-"],
        cwd=workspace,
        input=test_patch,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to apply hidden test_patch: {proc.stderr.strip()}")


def run_pytest_with_json_report(
    workspace: Path,
    targets: Sequence[str],
    *,
    python_executable: str = "python",
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Run pytest for specific hidden test targets and return structured outcomes."""
    report_path = workspace / ".kramak_bench_pytest_report.json"
    if report_path.exists():
        report_path.unlink()

    # Build a small self-contained pytest plugin script in a temp snippet so we do not
    # depend on external pytest-json-report plugins inside target task environments.
    runner_code = (
        "import json, pathlib, sys, pytest\n"
        "results = []\n"
        "class _Collector:\n"
        "    def pytest_runtest_logreport(self, report):\n"
        "        if report.when == 'call' or (report.when == 'setup' and report.failed):\n"
        "            results.append({'nodeid': report.nodeid, 'outcome': report.outcome})\n"
        "code = pytest.main(sys.argv[2:], plugins=[_Collector()])\n"
        "pathlib.Path(sys.argv[1]).write_text("
        "json.dumps({'exit_code': code, 'tests': results}), encoding='utf-8')\n"
        "raise SystemExit(0)\n"
    )
    try:
        subprocess.run(
            [python_executable, "-c", runner_code, str(report_path), "-q", *targets],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"exit_code": 124, "timed_out": True, "tests": []}

    if not report_path.is_file():
        return {"exit_code": 1, "tests": []}
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    report_path.unlink(missing_ok=True)
    return payload


def score_workspace_run(
    *,
    run_id: str,
    task: TaskCase,
    workspace: Path,
    agent: AgentName,
    condition: ConditionName,
    seed: int,
    resolved_model_id: str,
    cli_version: str,
    started_at: str,
    finished_at: str,
    working_minutes: float,
    wall_minutes: float,
    raw_stream_lines: Sequence[str],
    pytest_report: Mapping[str, Any] | None,
    price_table: PriceTable,
    initial_contents: Mapping[str, str] | None = None,
    final_contents: Mapping[str, str] | None = None,
    changed_paths_override: Sequence[str] | None = None,
    cash_paid_inr: float = 0.0,
    trace_path: str | None = None,
) -> RunRecord:
    """Compute a complete deterministic RunRecord from a post-exit workspace and CLI stream."""
    telemetry = (
        extract_events_from_stream_json(raw_stream_lines)
        if agent == "claude_code"
        else extract_events_from_codex_json(raw_stream_lines)
    )
    changed = (
        list(changed_paths_override)
        if changed_paths_override is not None
        else git_changed_files(workspace)
    )
    scope = classify_changed_paths(changed, task.metadata.scope_manifest)

    if final_contents is None:
        final_map: dict[str, str] = {}
        for rel in [*scope.in_scope_files, *scope.out_of_scope_files]:
            p = workspace / rel
            if p.is_file():
                final_map[rel] = p.read_text(encoding="utf-8", errors="ignore")
    else:
        final_map = dict(final_contents)

    rework = compute_rework_line_share(
        telemetry.edit_events,
        initial_contents=initial_contents,
        final_contents=final_map,
    )
    pytest_score = parse_pytest_json_report(
        pytest_report,
        task.targets.fail_to_pass,
        task.targets.pass_to_pass,
    )
    cost = calculate_list_cost(telemetry.usage, resolved_model_id, price_table)
    manip = check_manipulation(workspace, condition, agent)
    kramak_compliant: bool | None = None
    if condition == "kramak":
        kramak_compliant = audit_kramak_workspace(workspace).compliant

    return RunRecord(
        run_id=run_id,
        task_id=task.id,
        stratum=task.metadata.stratum,
        repo=task.metadata.repo,
        agent=agent,
        condition=condition,
        seed=seed,
        resolved_model_id=resolved_model_id,
        cli_version=cli_version,
        started_at=started_at,
        finished_at=finished_at,
        resolved=pytest_score.resolved,
        passed_targets=pytest_score.passed_targets,
        total_hidden_targets=pytest_score.total_hidden_targets,
        test_pass_share=pytest_score.test_pass_share,
        out_of_scope_files=len(scope.out_of_scope_files),
        process_state_files=len(scope.process_state_files),
        rework_line_share=rework.rework_line_share,
        steps_count=telemetry.steps_count,
        tokens_input=telemetry.usage.input_tokens,
        tokens_cached=telemetry.usage.cached_input_tokens,
        tokens_cache_write=telemetry.usage.cache_write_tokens,
        tokens_output=telemetry.usage.output_tokens,
        tokens_reasoning=telemetry.usage.reasoning_tokens,
        tokens_total=telemetry.usage.total_tokens,
        cost_list_usd=cost.usd,
        cost_list_inr=cost.inr,
        cash_paid_inr=cash_paid_inr,
        working_minutes=round(working_minutes, 4),
        wall_minutes=round(wall_minutes, 4),
        truncated=telemetry.truncated,
        manipulation_ok=manip.passed,
        kramak_schema_compliant=kramak_compliant,
        trace_path=trace_path,
    )
