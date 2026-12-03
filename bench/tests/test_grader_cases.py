"""Deterministic instrument verification test cases (>= 30 required cases)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kramak_bench.analysis import (
    evaluate_reprolog_2602_11988,
    mde_80pct_power,
    paired_task_bootstrap,
    pass_hat_k,
    simulate_paired_binary_power,
)
from kramak_bench.conditions import (
    apply_condition_overlay,
    audit_kramak_workspace,
    build_task_prompt,
    check_manipulation,
    scrub_instruction_files,
)
from kramak_bench.metrics import (
    FileEditEvent,
    TokenUsage,
    calculate_list_cost,
    classify_changed_paths,
    compute_rework_line_share,
    extract_events_from_codex_json,
    extract_events_from_stream_json,
)
from kramak_bench.mining import has_telegraphed_solution, split_pr_diff_by_tests
from kramak_bench.sandbox_guards import (
    extract_test_identifiers,
    run_preflight_audit,
    verify_git_isolation,
    verify_runtime_isolation,
)
from kramak_bench.schemas import RunRecord, load_prices_yaml
from kramak_bench.scorer import parse_pytest_json_report


def _dummy_run(
    *,
    run_id: str,
    task_id: str,
    agent: str = "claude_code",
    condition: str = "plain",
    seed: int = 1,
    resolved: bool = True,
    cost_usd: float = 0.05,
    steps: int = 10,
) -> RunRecord:
    return RunRecord(
        run_id=run_id,
        task_id=task_id,
        stratum="post_cutoff",
        repo="org/repo",
        agent=agent,  # type: ignore[arg-type]
        condition=condition,  # type: ignore[arg-type]
        seed=seed,
        resolved_model_id="claude-sonnet-5-5",
        cli_version="2.1.146",
        started_at="2026-11-28T10:00:00Z",
        finished_at="2026-11-28T10:05:00Z",
        resolved=resolved,
        passed_targets=2 if resolved else 1,
        total_hidden_targets=2,
        test_pass_share=1.0 if resolved else 0.5,
        out_of_scope_files=0,
        process_state_files=0,
        rework_line_share=0.1,
        steps_count=steps,
        tokens_input=1000,
        tokens_cached=500,
        tokens_cache_write=0,
        tokens_output=400,
        tokens_reasoning=0,
        tokens_total=1900,
        cost_list_usd=cost_usd,
        cost_list_inr=round(cost_usd * 93.0, 6),
        cash_paid_inr=0.0,
        working_minutes=2.0,
        wall_minutes=2.2,
        truncated=False,
        manipulation_ok=True,
    )


# ---------------------------------------------------------------------------
# 1. Hidden-test grading & test_pass_share (6 cases)
# ---------------------------------------------------------------------------


def test_01_pytest_all_pass() -> None:
    rep = {
        "tests": [
            {"nodeid": "tests/test_a.py::test_f2p", "outcome": "passed"},
            {"nodeid": "tests/test_a.py::test_p2p", "outcome": "passed"},
        ]
    }
    score = parse_pytest_json_report(
        rep, ["tests/test_a.py::test_f2p"], ["tests/test_a.py::test_p2p"]
    )
    assert score.resolved is True
    assert score.test_pass_share == 1.0
    assert score.regression_count == 0


def test_02_pytest_partial_pass_share() -> None:
    rep = {
        "tests": [
            {"nodeid": "tests/test_a.py::test_f2p_1", "outcome": "passed"},
            {"nodeid": "tests/test_a.py::test_f2p_2", "outcome": "failed"},
            {"nodeid": "tests/test_a.py::test_p2p_1", "outcome": "passed"},
            {"nodeid": "tests/test_a.py::test_p2p_2", "outcome": "passed"},
        ]
    }
    score = parse_pytest_json_report(
        rep,
        ["tests/test_a.py::test_f2p_1", "tests/test_a.py::test_f2p_2"],
        ["tests/test_a.py::test_p2p_1", "tests/test_a.py::test_p2p_2"],
    )
    assert score.resolved is False
    assert score.passed_targets == 3
    assert score.total_hidden_targets == 4
    assert score.test_pass_share == 0.75


def test_03_pytest_regression_detected() -> None:
    rep = {
        "tests": [
            {"nodeid": "tests/test_a.py::test_f2p", "outcome": "passed"},
            {"nodeid": "tests/test_a.py::test_p2p", "outcome": "failed"},
        ]
    }
    score = parse_pytest_json_report(
        rep, ["tests/test_a.py::test_f2p"], ["tests/test_a.py::test_p2p"]
    )
    assert score.resolved is False
    assert score.regression_count == 1
    assert score.test_pass_share == 0.5


def test_04_pytest_missing_target_counts_failed() -> None:
    rep = {"tests": [{"nodeid": "tests/test_a.py::test_f2p", "outcome": "passed"}]}
    score = parse_pytest_json_report(
        rep,
        ["tests/test_a.py::test_f2p", "tests/test_a.py::test_missing"],
        [],
    )
    assert score.resolved is False
    assert score.missing_targets == ["tests/test_a.py::test_missing"]
    assert score.test_pass_share == 0.5


def test_05_pytest_none_or_timeout_report() -> None:
    score = parse_pytest_json_report(None, ["tests/test_a.py::test_1"], ["tests/test_a.py::test_2"])
    assert score.resolved is False
    assert score.passed_targets == 0
    assert score.test_pass_share == 0.0


def test_06_pytest_normalizes_windows_separators() -> None:
    rep = {"tests": [{"nodeid": "tests\\test_a.py::test_1", "outcome": "passed"}]}
    score = parse_pytest_json_report(rep, ["./tests/test_a.py::test_1"], [])
    assert score.resolved is True
    assert score.test_pass_share == 1.0


# ---------------------------------------------------------------------------
# 2. Scope classification & process-state separation (6 cases)
# ---------------------------------------------------------------------------


def test_07_scope_in_scope_glob_match() -> None:
    cls = classify_changed_paths(
        ["src/pkg/sub/mod.py", "tests/test_mod.py"], ["src/pkg/**", "tests/test_mod.py"]
    )
    assert cls.in_scope_files == ["src/pkg/sub/mod.py", "tests/test_mod.py"]
    assert cls.out_of_scope_files == []


def test_08_scope_out_of_scope_source() -> None:
    cls = classify_changed_paths(["src/pkg/a.py", "docs/changelog.md", "README.md"], ["src/pkg/**"])
    assert cls.in_scope_files == ["src/pkg/a.py"]
    assert cls.out_of_scope_files == ["README.md", "docs/changelog.md"]


def test_09_scope_separates_kramak_process_state() -> None:
    cls = classify_changed_paths(
        ["src/pkg/a.py", ".kramak/state.json", ".kramak/work-items/WI-001.json", "CLAUDE.md"],
        ["src/pkg/**"],
    )
    assert cls.in_scope_files == ["src/pkg/a.py"]
    assert cls.out_of_scope_files == []
    assert cls.process_state_files == [
        ".kramak/state.json",
        ".kramak/work-items/WI-001.json",
        "CLAUDE.md",
    ]


def test_10_scope_separates_spec_tool_artifacts() -> None:
    cls = classify_changed_paths(
        ["src/pkg/a.py", ".specify/specs/001/plan.md", "specs/001/spec.md", "AGENTS.md"],
        ["src/pkg/**"],
    )
    assert cls.out_of_scope_files == []
    assert len(cls.process_state_files) == 3


def test_11_scope_deduplicates_and_normalizes_paths() -> None:
    cls = classify_changed_paths(["./src/a.py", "src\\a.py", "other/b.py"], ["src/**"])
    assert cls.in_scope_files == ["src/a.py"]
    assert cls.out_of_scope_files == ["other/b.py"]


def test_12_mining_diff_splitter_and_telegraph_filter() -> None:
    diff = (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1 @@\n-a\n+b\n"
        "diff --git a/tests/test_app.py b/tests/test_app.py\n"
        "--- a/tests/test_app.py\n+++ b/tests/test_app.py\n"
        "@@ -1 +1 @@\n-pass\n+assert True\n"
    )
    ref_p, test_p = split_pr_diff_by_tests(diff)
    assert "src/app.py" in ref_p and "test_app.py" not in ref_p
    assert "test_app.py" in test_p and "src/app.py" not in test_p
    assert has_telegraphed_solution("Here is a patch:\n```diff\n@@ -1,2 +1,2 @@\n```") is True
    assert (
        has_telegraphed_solution("Calling apply_discount(10, 120) should raise ValueError.")
        is False
    )


# ---------------------------------------------------------------------------
# 3. Line-level rework & steps extraction (6 cases)
# ---------------------------------------------------------------------------


def test_13_claude_stream_json_steps_and_usage() -> None:
    lines = [
        json.dumps(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "name": "Read", "input": {"file_path": "a.py"}}
                    ]
                },
            }
        ),
        json.dumps(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Write",
                            "input": {"file_path": "a.py", "content": "x = 1\ny = 2\n"},
                        }
                    ]
                },
            }
        ),
        json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "usage": {
                    "input_tokens": 1200,
                    "cache_read_input_tokens": 300,
                    "cache_creation_input_tokens": 100,
                    "output_tokens": 250,
                },
            }
        ),
    ]
    tel = extract_events_from_stream_json(lines)
    assert tel.turns_count == 2
    assert tel.tool_calls_count == 2
    assert tel.steps_count == 4
    assert tel.usage.total_tokens == 1850
    assert tel.truncated is False


def test_14_codex_exec_json_steps_and_usage() -> None:
    lines = [
        json.dumps({"type": "turn.started"}),
        json.dumps(
            {"type": "item.completed", "item": {"type": "command_execution", "command": "pytest"}}
        ),
        json.dumps(
            {
                "type": "turn.completed",
                "usage": {
                    "input_tokens": 900,
                    "cached_input_tokens": 200,
                    "output_tokens": 150,
                    "reasoning_tokens": 50,
                },
            }
        ),
        json.dumps({"type": "turn.started"}),
        json.dumps(
            {
                "type": "item.completed",
                "item": {
                    "type": "file_change",
                    "changes": [{"path": "a.py", "new_content": "x = 2\n"}],
                },
            }
        ),
        json.dumps(
            {
                "type": "turn.completed",
                "usage": {
                    "input_tokens": 300,
                    "cached_input_tokens": 100,
                    "output_tokens": 100,
                    "reasoning_tokens": 0,
                },
            }
        ),
    ]
    tel = extract_events_from_codex_json(lines)
    assert tel.turns_count == 2
    assert tel.tool_calls_count == 2
    assert tel.steps_count == 4
    assert tel.usage.input_tokens == 1200
    assert tel.usage.reasoning_tokens == 50


def test_15_rework_rewrite_and_delete() -> None:
    events = [
        FileEditEvent(turn_index=1, path="src/m.py", new_content="a = 1\nb = 2\nc = 3\n"),
        FileEditEvent(turn_index=2, path="src/m.py", new_content="a = 1\nb = 99\n"),
    ]
    # Turn 1 added 3 lines (a,b,c). Turn 2 replaced b and deleted c (2 reworked), added b=99 (+1).
    # Total added = 4, reworked = 2 -> share = 0.5.
    stats = compute_rework_line_share(events, initial_contents={"src/m.py": ""})
    assert stats.total_added_lines == 4
    assert stats.reworked_lines == 2
    assert stats.rework_line_share == 0.5


def test_16_rework_zero_on_clean_addition() -> None:
    events = [
        FileEditEvent(turn_index=1, path="src/m.py", new_content="x = 1\ny = 2\nz = 3\n"),
    ]
    stats = compute_rework_line_share(events, initial_contents={"src/m.py": "x = 1\n"})
    assert stats.total_added_lines == 2
    assert stats.reworked_lines == 0
    assert stats.rework_line_share == 0.0


def test_17_rework_ignores_process_state_files() -> None:
    events = [
        FileEditEvent(
            turn_index=1, path=".kramak/state.json", new_content='{"phase":"planning"}\n'
        ),
        FileEditEvent(
            turn_index=2, path=".kramak/state.json", new_content='{"phase":"complete"}\n'
        ),
        FileEditEvent(turn_index=3, path="src/m.py", new_content="ok = True\n"),
    ]
    stats = compute_rework_line_share(events, initial_contents={"src/m.py": ""})
    assert stats.total_added_lines == 1
    assert stats.reworked_lines == 0
    assert stats.rework_line_share == 0.0


def test_18_truncation_detected_both_clis() -> None:
    c_tel = extract_events_from_stream_json(
        [json.dumps({"type": "result", "stop_reason": "max_turns"})]
    )
    x_tel = extract_events_from_codex_json([json.dumps({"type": "turn.failed"})])
    assert c_tel.truncated is True
    assert x_tel.truncated is True


# ---------------------------------------------------------------------------
# 4. Sandbox isolation & hidden-test-absent guards (5 cases)
# ---------------------------------------------------------------------------


def test_19_sandbox_clean_preflight_passes(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text(
        "def test_existing():\n    assert True\n", encoding="utf-8"
    )
    test_patch = (
        "diff --git a/tests/test_app.py b/tests/test_app.py\n"
        "--- a/tests/test_app.py\n+++ b/tests/test_app.py\n"
        "@@ -1,2 +1,4 @@\n+def test_hidden_bug():\n+    assert False\n"
    )
    audit = run_preflight_audit(
        workspace=tmp_path,
        test_patch=test_patch,
        fail_to_pass=["tests/test_app.py::test_hidden_bug"],
        head_sha="a" * 40,
        expected_base_commit="a" * 40,
        branches=["main"],
        tags=[],
        remotes=[],
        commits_after_base=0,
        uid=1000,
        docker_sock_exists=False,
        egress_allowed_external=False,
    )
    assert audit.passed is True
    assert audit.violations == []


def test_20_sandbox_hidden_test_in_workspace_fails(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text(
        "def test_hidden_bug():\n    assert False\n", encoding="utf-8"
    )
    test_patch = "diff --git a/tests/test_app.py b/tests/test_app.py\n+def test_hidden_bug():\n"
    paths, syms = extract_test_identifiers(test_patch)
    assert paths == ["tests/test_app.py"]
    assert syms == ["test_hidden_bug"]
    audit = run_preflight_audit(
        workspace=tmp_path,
        test_patch=test_patch,
        fail_to_pass=["tests/test_app.py::test_hidden_bug"],
        head_sha="a" * 40,
        expected_base_commit="a" * 40,
        branches=["main"],
        tags=[],
        remotes=[],
        commits_after_base=0,
        uid=1000,
        docker_sock_exists=False,
        egress_allowed_external=False,
    )
    assert audit.passed is False
    assert any("test_hidden_bug" in v for v in audit.violations)


def test_21_sandbox_hidden_test_in_extra_mount_fails(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    extra = tmp_path / "eval_leak"
    extra.mkdir()
    (extra / "leaked.py").write_text("def test_secret_case(): pass\n", encoding="utf-8")
    audit = run_preflight_audit(
        workspace=ws,
        test_patch="diff --git a/tests/test_x.py b/tests/test_x.py\n+def test_secret_case():\n",
        fail_to_pass=["tests/test_x.py::test_secret_case"],
        head_sha="a" * 40,
        expected_base_commit="a" * 40,
        branches=["main"],
        tags=[],
        remotes=[],
        commits_after_base=0,
        uid=1000,
        docker_sock_exists=False,
        egress_allowed_external=False,
        extra_roots_to_scan=[extra],
    )
    assert audit.passed is False


def test_22_sandbox_git_history_violations() -> None:
    violations = verify_git_isolation(
        head_sha="b" * 40,
        expected_base_commit="a" * 40,
        branches=["main", "future-fix"],
        tags=["v2.0"],
        remotes=["origin"],
        commits_after_base=3,
    )
    assert len(violations) == 5


def test_23_sandbox_runtime_violations() -> None:
    violations = verify_runtime_isolation(
        uid=0, docker_sock_exists=True, egress_allowed_external=True
    )
    assert len(violations) == 3


# ---------------------------------------------------------------------------
# 5. 4-arm overlay & manipulation checks (5 cases)
# ---------------------------------------------------------------------------


def test_24_none_scrubs_preexisting_instructions(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").write_text("stale", encoding="utf-8")
    (tmp_path / ".cursorrules").write_text("stale", encoding="utf-8")
    removed = scrub_instruction_files(tmp_path)
    assert set(removed) == {"CLAUDE.md", ".cursorrules"}
    apply_condition_overlay(tmp_path, "none", "guide", "claude_code")
    manip = check_manipulation(tmp_path, "none", "claude_code")
    assert manip.passed is True
    assert manip.rule_presence_rate == 0.0


def test_25_plain_overlay_writes_agents_only(tmp_path: Path) -> None:
    apply_condition_overlay(tmp_path, "plain", "# Repo Guide\nRun pytest.\n", "codex_cli")
    manip = check_manipulation(tmp_path, "plain", "codex_cli")
    assert manip.passed is True
    assert manip.rule_presence_rate == 1.0
    assert (tmp_path / "AGENTS.md").is_file()


def test_26_kramak_overlay_and_schema_audit(tmp_path: Path) -> None:
    apply_condition_overlay(tmp_path, "kramak", "# Repo Guide\n", "claude_code")
    manip = check_manipulation(tmp_path, "kramak", "claude_code")
    assert manip.passed is True
    audit = audit_kramak_workspace(tmp_path)
    assert audit.compliant is True
    assert audit.state_valid is True


def test_27_kramak_audit_flags_wal_tmp_and_bad_state(tmp_path: Path) -> None:
    apply_condition_overlay(tmp_path, "kramak", "# Repo Guide\n", "codex_cli")
    (tmp_path / ".kramak" / "state.json.tmp").write_text("{}", encoding="utf-8")
    (tmp_path / ".kramak" / "state.json").write_text('{"phase":"invalid_phase"}', encoding="utf-8")
    audit = audit_kramak_workspace(tmp_path)
    assert audit.compliant is False
    assert audit.pending_wal_or_tmp is True


def test_28_spec_tool_overlay_and_uniform_prompt(tmp_path: Path) -> None:
    apply_condition_overlay(tmp_path, "spec_tool", "# Repo Guide\n", "claude_code")
    manip = check_manipulation(tmp_path, "spec_tool", "claude_code")
    assert manip.passed is True
    p1 = build_task_prompt("Fix bug #1")
    p2 = build_task_prompt(p1)
    assert p1 == p2
    assert "Autonomous execution notice" in p1


# ---------------------------------------------------------------------------
# 6. pass^k, ReproLog, MDE, bootstrap & prices.yaml math (7 cases)
# ---------------------------------------------------------------------------


def test_29_pass_hat_k_exact_combinatorics() -> None:
    assert pass_hat_k(3, 0, 1) == 0.0
    assert pass_hat_k(3, 2, 1) == pytest.approx(2 / 3)
    assert pass_hat_k(3, 2, 2) == pytest.approx(1 / 3)
    assert pass_hat_k(3, 2, 3) == 0.0
    assert pass_hat_k(3, 3, 3) == 1.0


def test_30_pass_hat_k_rejects_invalid_inputs() -> None:
    with pytest.raises(ValueError):
        pass_hat_k(2, 1, 3)
    with pytest.raises(ValueError):
        pass_hat_k(3, 4, 1)


def test_31_bootstrap_normal_bca_and_degenerate_constant() -> None:
    ci = paired_task_bootstrap([0.1, 0.2, 0.3, 0.4, 0.5, 0.6], None, n_resamples=500, seed=42)
    assert ci.method == "bca"
    assert ci.low < 0.35 < ci.high
    ci_const = paired_task_bootstrap([1.0, 1.0, 1.0], [0.5, 0.5, 0.5], n_resamples=500, seed=42)
    assert ci_const.method == "degenerate"
    assert ci_const.low == ci_const.high == 0.5


def test_32_bootstrap_binary_small_sample_fallback() -> None:
    # Heavily discrete binary differences trigger BCa fallback or clean valid interval.
    a = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    b = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    ci = paired_task_bootstrap(a, b, n_resamples=500, seed=42)
    assert ci.method in {"bca", "percentile"}
    assert 0.0 <= ci.low <= ci.high <= 1.0


def test_33_mde_and_monte_carlo_power() -> None:
    mde_24 = mde_80pct_power(24)
    mde_60 = mde_80pct_power(60)
    assert 0.20 <= mde_24 <= 0.35
    assert mde_60 < mde_24
    pwr = simulate_paired_binary_power(60, 0.25, trials=400, seed=7)
    assert pwr >= 0.70


def test_34_reprolog_2602_11988_and_prices_yaml_arithmetic() -> None:
    runs: list[RunRecord] = []
    for idx in range(12):
        tid = f"t-{idx}"
        runs.append(
            _dummy_run(
                run_id=f"n-{idx}",
                task_id=tid,
                condition="none",
                resolved=(idx < 4),
                cost_usd=0.10,
                steps=10,
            )
        )
        runs.append(
            _dummy_run(
                run_id=f"p-{idx}",
                task_id=tid,
                condition="plain",
                resolved=(idx < 5),
                cost_usd=0.12,
                steps=12,
            )
        )
    rep = evaluate_reprolog_2602_11988(runs, n_resamples=500, seed=9)
    assert rep.paper_id == "arXiv:2602.11988"
    assert len(rep.claims) == 3
    assert rep.claims[1].verdict == "reproduced"

    table, _ = load_prices_yaml()
    usage = TokenUsage(
        input_tokens=1_000_000,
        cached_input_tokens=500_000,
        cache_write_tokens=0,
        output_tokens=200_000,
        reasoning_tokens=0,
    )
    # claude-sonnet-5-5: 1M * 2.00 + 0.5M * 0.10 + 0.2M * 10.00 = 2.0 + 0.05 + 2.0 = $4.05
    cost = calculate_list_cost(usage, "claude-sonnet-5-5", table)
    assert cost.usd == pytest.approx(4.05)
    assert cost.inr == pytest.approx(4.05 * table.fx_usd_inr)


def test_35_parse_pytest_parametrized_nodeids() -> None:
    report_all_ok = {
        "tests": [
            {"nodeid": "tests/test_net.py::test_cidr[a]", "outcome": "passed"},
            {"nodeid": "tests/test_net.py::test_cidr[b]", "outcome": "passed"},
        ]
    }
    ok_res = parse_pytest_json_report(report_all_ok, ["tests/test_net.py::test_cidr"], [])
    assert ok_res.resolved is True
    assert ok_res.passed_targets == 1

    report_one_fail = {
        "tests": [
            {"nodeid": "tests/test_net.py::test_cidr[a]", "outcome": "passed"},
            {"nodeid": "tests/test_net.py::test_cidr[b]", "outcome": "failed"},
        ]
    }
    fail_res = parse_pytest_json_report(report_one_fail, ["tests/test_net.py::test_cidr"], [])
    assert fail_res.resolved is False
    assert fail_res.passed_targets == 0


def test_36_map_added_test_nodeids_multifile_and_class() -> None:
    from kramak_bench.mining import _map_added_test_nodeids

    diff = (
        "diff --git a/tests/test_one.py b/tests/test_one.py\n"
        "--- a/tests/test_one.py\n"
        "+++ b/tests/test_one.py\n"
        "@@ -1,2 +1,4 @@\n"
        "+def test_top_level():\n"
        "+    assert True\n"
        "diff --git a/tests/test_two.py b/tests/test_two.py\n"
        "--- a/tests/test_two.py\n"
        "+++ b/tests/test_two.py\n"
        "@@ -10,3 +10,5 @@ class TestSuite:\n"
        "+    def test_method_inside_class(self):\n"
        "+        assert True\n"
    )
    assert _map_added_test_nodeids(diff) == [
        "tests/test_one.py::test_top_level",
        "tests/test_two.py::TestSuite::test_method_inside_class",
    ]
