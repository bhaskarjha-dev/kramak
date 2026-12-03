"""End-to-end offline 4-arm replay, byte-identical rescore, budget guard, and schema tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kramak_bench.cli import cmd_rescore, run_demo_suite
from kramak_bench.evidence import build_evidence_document, render_markdown_table
from kramak_bench.schedule import (
    BudgetCapExceededError,
    BudgetLedger,
    build_short_window_schedule,
    decide_confirmatory_task_count,
)
from kramak_bench.schemas import (
    FIXTURES_DIR,
    RunRecord,
    validate_c2_results,
    validate_c8_evidence,
    validate_reprolog,
)
from kramak_bench.tasks import validate_task_determinism


def test_offline_4arm_replay_and_byte_identical_rescore(tmp_path: Path) -> None:
    out_dir = tmp_path / "demo_out"
    res_path, payload = run_demo_suite(out_dir=out_dir, write_expected=False)
    doc = validate_c2_results(payload)
    assert doc.reproduction_2602_11988 is not None
    validate_reprolog(doc.reproduction_2602_11988.model_dump())

    expected_path = FIXTURES_DIR / "expected_results.json"
    assert expected_path.is_file()
    assert res_path.read_text(encoding="utf-8") == expected_path.read_text(encoding="utf-8")

    # Rescoring the emitted runs.jsonl offline must produce byte-identical JSON.
    rescore_dir = tmp_path / "rescore_out"
    rescore_dir.mkdir(parents=True, exist_ok=True)
    rc = cmd_rescore(out_dir / "runs.jsonl", rescore_dir, "fixture_demo")
    assert rc == 0
    assert (rescore_dir / "results.json").read_text(encoding="utf-8") == expected_path.read_text(
        encoding="utf-8"
    )


def test_fixture_repos_pass_3_of_3_determinism_validation(tmp_path: Path) -> None:
    import sys

    from fixtures.repos.toy_builder import build_toy_calc, build_toy_parser

    calc = build_toy_calc(tmp_path / "repos")
    parser = build_toy_parser(tmp_path / "repos")
    for bundle in (calc, parser):
        res = validate_task_determinism(
            bundle.task,
            source_repo=bundle.repo_dir,
            scratch_root=tmp_path / "validate",
            python_executable=sys.executable,
            max_test_seconds=60,
        )
        assert res.passed is True, res.errors
        assert res.base_failed_as_expected is True
        assert res.ref_passes_3_of_3 is True
        assert res.hidden_tests_absent is True


def test_budget_circuit_breaker_and_pilot_task_count_decision(tmp_path: Path) -> None:
    ledger = BudgetLedger(ledger_path=tmp_path / "ledger.csv", cap_inr=20_000.0)
    ledger.record_run(
        run_id="r1",
        suite="pilot",
        task_id="t1",
        agent="claude_code",
        condition="plain",
        seed=1,
        routing_mode="paid",
        list_cost_usd=100.0,
        list_cost_inr=9300.0,
        cash_paid_inr=12_000.0,
    )
    assert ledger.cumulative_cash_paid_inr() == 12_000.0
    ledger.assert_within_budget(5_000.0)
    with pytest.raises(BudgetCapExceededError):
        ledger.assert_within_budget(9_000.0)

    # Low-cost pilot fits 60 tasks; high-cost pilot locks 24 pilot tasks with MDE.
    cheap_run = RunRecord(
        run_id="c1",
        task_id="t1",
        stratum="post_cutoff",
        repo="a/b",
        agent="claude_code",
        condition="plain",
        seed=1,
        resolved_model_id="claude-haiku-5-5",
        cli_version="2.1.146",
        started_at="2026-11-28T10:00:00Z",
        finished_at="2026-11-28T10:01:00Z",
        resolved=True,
        passed_targets=1,
        total_hidden_targets=1,
        test_pass_share=1.0,
        out_of_scope_files=0,
        process_state_files=0,
        rework_line_share=0.0,
        steps_count=4,
        tokens_input=1000,
        tokens_cached=0,
        tokens_cache_write=0,
        tokens_output=200,
        tokens_reasoning=0,
        tokens_total=1200,
        cost_list_usd=0.01,
        cost_list_inr=0.93,
        cash_paid_inr=0.93,
        working_minutes=1.0,
        wall_minutes=1.1,
        truncated=False,
        manipulation_ok=True,
    )
    decision_60 = decide_confirmatory_task_count([cheap_run])
    assert decision_60.locked_task_count == 60

    expensive_run = cheap_run.model_copy(update={"cost_list_inr": 25.0, "cash_paid_inr": 25.0})
    decision_24 = decide_confirmatory_task_count([expensive_run])
    assert decision_24.locked_task_count == 24


def test_short_window_schedule_and_c8_evidence_generation(tmp_path: Path) -> None:
    from fixtures.repos.toy_builder import build_toy_calc, build_toy_parser

    calc = build_toy_calc(tmp_path / "r")
    parser = build_toy_parser(tmp_path / "r")
    sched = build_short_window_schedule([calc.task, parser.task], seeds=(1, 2, 3))
    # 2 tasks x 4 conditions x 2 agents x 3 seeds = 48 scheduled items
    assert len(sched) == 48

    empty_results_dir = tmp_path / "empty_res"
    empty_results_dir.mkdir()
    ev_pending = build_evidence_document(results_dir=empty_results_dir)
    validate_c8_evidence(ev_pending.model_dump())
    assert all(row.status == "pending" for row in ev_pending.rows)
    table = render_markdown_table(ev_pending)
    assert "| `repro-2602-11988` |" in table
    assert json.loads(json.dumps(ev_pending.model_dump()))["schema_version"] == "c8.v0.3"


def test_committed_task_datasets_match_c2_schema() -> None:
    from kramak_bench.schemas import TASKS_DIR, load_tasks_jsonl

    jsonl_files = sorted(TASKS_DIR.glob("*.jsonl"))
    assert jsonl_files, "Expected audited task JSONL files in tasks/"
    total = 0
    for jf in jsonl_files:
        assert jf.stat().st_size <= 200 * 1024, f"{jf.name} exceeds 200 KB"
        loaded = load_tasks_jsonl(jf)
        assert loaded, f"{jf.name} is empty"
        total += len(loaded)
    assert total >= 24
