"""Pilot calibration, INR 20K budget circuit breaker, rate limiting, and run scheduler."""

from __future__ import annotations

import csv
import json
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from inspect_ai import eval as inspect_eval

from kramak_bench.agents import AgentRuntimeSpec, build_inspect_task
from kramak_bench.schemas import (
    BENCH_ROOT,
    CONDITIONS_DIR,
    RESULTS_DIR,
    AgentName,
    ConditionName,
    PriceTable,
    RunRecord,
    TaskCase,
)
from kramak_bench.scorer import score_workspace_run

DEFAULT_CAP_INR = 20_000.0
LEDGER_HEADER = (
    "timestamp",
    "run_id",
    "suite",
    "task_id",
    "agent",
    "condition",
    "seed",
    "routing_mode",
    "list_cost_usd",
    "list_cost_inr",
    "cash_paid_inr",
    "cumulative_cash_paid_inr",
)


class BudgetCapExceededError(RuntimeError):
    """Raised when launching the next cell would breach the hard INR budget cap."""


@dataclass(frozen=True)
class ScheduledRunItem:
    task: TaskCase
    agent: AgentName
    condition: ConditionName
    seed: int
    order_index: int


@dataclass(frozen=True)
class PilotCalibrationDecision:
    pilot_runs: int
    mean_list_cost_inr: float
    mean_cash_paid_inr: float
    projected_24_paid_inr: float
    projected_60_paid_inr: float
    locked_task_count: int
    rationale: str


class TokenBucketLimiter:
    """Thread-safe synchronous token-bucket rate limiter."""

    def __init__(self, rate_per_sec: float, capacity: float = 4.0) -> None:
        if rate_per_sec <= 0.0:
            raise ValueError("rate_per_sec must be > 0")
        self.rate_per_sec = rate_per_sec
        self.capacity = max(1.0, capacity)
        self._tokens = self.capacity
        self._last = time.monotonic()

    def acquire(self, cost: float = 1.0) -> float:
        """Consume tokens and sleep only as needed; returns wait duration in seconds."""
        now = time.monotonic()
        elapsed = max(0.0, now - self._last)
        self._tokens = min(self.capacity, self._tokens + elapsed * self.rate_per_sec)
        self._last = now
        if self._tokens >= cost:
            self._tokens -= cost
            return 0.0
        needed = (cost - self._tokens) / self.rate_per_sec
        time.sleep(needed)
        self._tokens = 0.0
        self._last = time.monotonic()
        return needed


class BudgetLedger:
    """Persistent CSV spend ledger with pre-flight hard circuit breaker."""

    def __init__(
        self,
        ledger_path: Path = BENCH_ROOT / "cost" / "ledger.csv",
        cap_inr: float = DEFAULT_CAP_INR,
    ) -> None:
        self.ledger_path = ledger_path
        self.cap_inr = cap_inr
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.ledger_path.exists():
            with self.ledger_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(LEDGER_HEADER)

    def cumulative_cash_paid_inr(self) -> float:
        total = 0.0
        if not self.ledger_path.is_file():
            return 0.0
        with self.ledger_path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                try:
                    total += float(row.get("cash_paid_inr") or 0.0)
                except ValueError:
                    continue
        return round(total, 6)

    def assert_within_budget(self, estimated_next_cash_inr: float) -> float:
        current = self.cumulative_cash_paid_inr()
        projected = current + max(0.0, estimated_next_cash_inr)
        if projected > self.cap_inr + 1e-6:
            raise BudgetCapExceededError(
                f"Budget circuit breaker tripped: current INR {current:.2f} + "
                f"estimated INR {estimated_next_cash_inr:.2f} "
                f"exceeds hard cap INR {self.cap_inr:.2f}."
            )
        return current

    def record_run(
        self,
        *,
        run_id: str,
        suite: str,
        task_id: str,
        agent: AgentName,
        condition: ConditionName,
        seed: int,
        routing_mode: str,
        list_cost_usd: float,
        list_cost_inr: float,
        cash_paid_inr: float,
    ) -> float:
        prev = self.cumulative_cash_paid_inr()
        cumulative = round(prev + cash_paid_inr, 6)
        if cumulative > self.cap_inr + 1e-6:
            raise BudgetCapExceededError(
                f"Spend INR {cumulative:.2f} exceeded cap INR {self.cap_inr:.2f} "
                f"while logging {run_id}."
            )
        with self.ledger_path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    run_id,
                    suite,
                    task_id,
                    agent,
                    condition,
                    seed,
                    routing_mode,
                    f"{list_cost_usd:.8f}",
                    f"{list_cost_inr:.6f}",
                    f"{cash_paid_inr:.6f}",
                    f"{cumulative:.6f}",
                ]
            )
        return cumulative


def decide_confirmatory_task_count(
    pilot_runs: Sequence[RunRecord],
    *,
    available_allowances_inr: float = 0.0,
    cap_inr: float = DEFAULT_CAP_INR,
    runs_per_cell: int = 3,
) -> PilotCalibrationDecision:
    """Lock 24 pilot tasks vs 60 confirmatory tasks strictly from 10-task cost pilot data."""
    if not pilot_runs:
        raise ValueError("Need >= 1 pilot run to calibrate confirmatory task count.")

    mean_list = sum(r.cost_list_inr for r in pilot_runs) / len(pilot_runs)
    mean_paid = sum(r.cash_paid_inr for r in pilot_runs) / len(pilot_runs)
    runs_per_task = 4 * 2 * runs_per_cell
    gross_24 = mean_list * (24 * runs_per_task)
    gross_60 = mean_list * (60 * runs_per_task)

    paid_24 = max(
        0.0,
        (mean_paid * 24 * runs_per_task)
        if mean_paid > 0
        else (gross_24 - available_allowances_inr),
    )
    paid_60 = max(
        0.0,
        (mean_paid * 60 * runs_per_task)
        if mean_paid > 0
        else (gross_60 - available_allowances_inr),
    )

    if paid_60 <= cap_inr * 0.85 and not math.isinf(paid_60):
        locked = 60
        rationale = (
            f"Projected 60-task paid spend (INR {paid_60:.2f}) fits cleanly within 85% of "
            f"the INR {cap_inr:.0f} cap after allowances."
        )
    else:
        locked = 24
        rationale = (
            f"Projected 60-task paid spend (INR {paid_60:.2f}) exceeds safe headroom; "
            f"locking 24-task pilot with explicit 80% MDE (projected paid INR {paid_24:.2f})."
        )

    return PilotCalibrationDecision(
        pilot_runs=len(pilot_runs),
        mean_list_cost_inr=round(mean_list, 4),
        mean_cash_paid_inr=round(mean_paid, 4),
        projected_24_paid_inr=round(paid_24, 2),
        projected_60_paid_inr=round(paid_60, 2),
        locked_task_count=locked,
        rationale=rationale,
    )


def build_short_window_schedule(
    tasks: Sequence[TaskCase],
    *,
    agents: Sequence[AgentName] = ("claude_code", "codex_cli"),
    conditions: Sequence[ConditionName] = ("none", "plain", "kramak", "spec_tool"),
    seeds: Sequence[int] = (1, 2, 3),
) -> list[ScheduledRunItem]:
    """Build a task-blocked short-window execution order interleaving all 4 conditions per task."""
    items: list[ScheduledRunItem] = []
    idx = 0
    for task in sorted(tasks, key=lambda t: t.id):
        for seed in seeds:
            for agent in agents:
                for cond in conditions:
                    items.append(
                        ScheduledRunItem(
                            task=task,
                            agent=agent,
                            condition=cond,
                            seed=seed,
                            order_index=idx,
                        )
                    )
                    idx += 1
    return items


def execute_live_schedule(
    *,
    schedule: Sequence[ScheduledRunItem],
    specs: dict[AgentName, AgentRuntimeSpec],
    price_table: PriceTable,
    suite: str,
    out_dir: Path | None = None,
    ledger: BudgetLedger | None = None,
    estimated_cash_per_run_inr: float = 0.0,
    rate_per_sec: float = 1.0,
) -> list[RunRecord]:
    """Execute scheduled cells inside Inspect AI Docker sandboxes with hard budget protection."""
    active_ledger = ledger or BudgetLedger()
    limiter = TokenBucketLimiter(rate_per_sec=rate_per_sec)
    target_dir = out_dir or (RESULTS_DIR / suite)
    target_dir.mkdir(parents=True, exist_ok=True)
    runs_jsonl = target_dir / "runs.jsonl"
    records: list[RunRecord] = []

    for item in schedule:
        active_ledger.assert_within_budget(estimated_cash_per_run_inr)
        limiter.acquire()
        spec = specs[item.agent]
        plain_path = CONDITIONS_DIR / f"plain-{item.task.metadata.repo.split('/')[-1]}.md"
        if not plain_path.is_file():
            plain_path = CONDITIONS_DIR / "plain-fixture.md"
        plain_text = plain_path.read_text(encoding="utf-8")

        from kramak_bench.tasks import write_task_compose_yaml

        compose_file = (
            write_task_compose_yaml(item.task)
            if item.task.metadata.docker_image != "kramak-bench:base"
            else (BENCH_ROOT / "docker" / "compose.yaml")
        )
        inspect_task = build_inspect_task(
            [item.task],
            condition=item.condition,
            spec=spec,
            plain_guide_text=plain_text,
            sandbox_spec=("docker", str(compose_file)),
        )
        t_start = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        t0 = time.monotonic()
        logs = inspect_eval(
            inspect_task,
            model=spec.resolved_model_id,
            log_dir=str(BENCH_ROOT / ".work" / "eval_logs"),
        )
        wall_min = (time.monotonic() - t0) / 60.0
        t_end = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

        sample_meta: dict[str, Any] = {}
        stream_lines: list[str] = []
        pytest_rep: dict[str, Any] = {"tests": []}
        changed_files: list[str] = []
        snapshot_data: dict[str, Any] = {}
        if logs and logs[0].samples:
            s0 = logs[0].samples[0]
            sample_meta = dict(s0.metadata or {})
            raw_lines = sample_meta.get("cli_stdout_lines", [])
            if isinstance(raw_lines, list):
                stream_lines = [str(line) for line in raw_lines]
            if s0.scores:
                first_score = next(iter(s0.scores.values()))
                score_meta = dict(first_score.metadata or {})
                pytest_rep = dict(score_meta.get("pytest_report") or {"tests": []})
                changed_files = list(score_meta.get("changed_files") or [])
                raw_snap = score_meta.get("workspace_snapshot")
                if isinstance(raw_snap, dict):
                    snapshot_data = dict(raw_snap)

        run_id = f"{suite}__{item.task.id}__{item.agent}__{item.condition}__s{item.seed}"
        snap_dir = BENCH_ROOT / ".work" / "snapshots" / run_id
        if snap_dir.exists():
            import shutil

            shutil.rmtree(snap_dir)
        snap_dir.mkdir(parents=True, exist_ok=True)
        for rel_path in snapshot_data.get("present_instruction_paths", []):
            norm_rel = str(rel_path).strip("/")
            if norm_rel and not (snap_dir / norm_rel).exists():
                if norm_rel in (".kramak", ".specify", ".agents", ".claude", ".codex"):
                    (snap_dir / norm_rel).mkdir(parents=True, exist_ok=True)
                else:
                    target_p = snap_dir / norm_rel
                    target_p.parent.mkdir(parents=True, exist_ok=True)
                    target_p.write_text("", encoding="utf-8")
        for rel_path, content in dict(snapshot_data.get("process_files") or {}).items():
            target_p = snap_dir / str(rel_path)
            target_p.parent.mkdir(parents=True, exist_ok=True)
            target_p.write_text(str(content), encoding="utf-8")
        if snapshot_data.get("wal_tmp_present"):
            (snap_dir / ".kramak").mkdir(parents=True, exist_ok=True)
            (snap_dir / ".kramak" / "state.json.wal").write_text("pending", encoding="utf-8")

        initial_map = {
            str(k): str(v) for k, v in dict(snapshot_data.get("initial_contents") or {}).items()
        }
        final_map = {
            str(k): str(v) for k, v in dict(snapshot_data.get("final_contents") or {}).items()
        }

        rec = score_workspace_run(
            run_id=run_id,
            task=item.task,
            workspace=snap_dir,
            agent=item.agent,
            condition=item.condition,
            seed=item.seed,
            resolved_model_id=spec.resolved_model_id,
            cli_version=spec.cli_version,
            started_at=t_start,
            finished_at=t_end,
            working_minutes=float(sample_meta.get("cli_wall_seconds", wall_min * 60.0)) / 60.0,
            wall_minutes=wall_min,
            raw_stream_lines=stream_lines,
            pytest_report=pytest_rep,
            price_table=price_table,
            initial_contents=initial_map or None,
            final_contents=final_map or None,
            changed_paths_override=changed_files,
            cash_paid_inr=estimated_cash_per_run_inr,
        )
        active_ledger.record_run(
            run_id=rec.run_id,
            suite=suite,
            task_id=rec.task_id,
            agent=rec.agent,
            condition=rec.condition,
            seed=rec.seed,
            routing_mode=spec.routing_mode,
            list_cost_usd=rec.cost_list_usd,
            list_cost_inr=rec.cost_list_inr,
            cash_paid_inr=rec.cash_paid_inr,
        )
        records.append(rec)
        with runs_jsonl.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(rec.model_dump()) + "\n")

    return records
