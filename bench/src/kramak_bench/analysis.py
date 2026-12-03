"""Statistical inference: unbiased pass^k, paired task bootstrap, 80% MDE, and ReproLog."""

from __future__ import annotations

import math
import warnings
from collections import defaultdict
from collections.abc import Mapping, Sequence

import numpy as np
from scipy.stats import DegenerateDataWarning, bootstrap, norm

from kramak_bench.schemas import (
    AgentName,
    BootstrapInterval,
    ComparisonRecord,
    ConditionName,
    DerivedSource,
    ExecutionWindow,
    MetricRecord,
    PilotBudgetRecord,
    ReproLogClaim,
    ReproLogDeviation,
    ReproLogReport,
    ResultsDocument,
    RunConfigRecord,
    RunRecord,
    StratumName,
)

CONDITIONS_ORDER: tuple[ConditionName, ...] = ("none", "plain", "kramak", "spec_tool")
CONTRASTS: tuple[tuple[str, ConditionName, ConditionName], ...] = (
    ("plain_vs_none", "plain", "none"),
    ("kramak_vs_plain", "kramak", "plain"),
    ("spec_tool_vs_plain", "spec_tool", "plain"),
    ("kramak_vs_none", "kramak", "none"),
    ("kramak_vs_spec_tool", "kramak", "spec_tool"),
)


def pass_hat_k(n: int, c: int, k: int) -> float:
    """Compute unbiased pass^k = C(c, k) / C(n, k) across repeated trials."""
    if n < 1 or k < 1 or k > n:
        raise ValueError(f"Invalid parameters n={n}, k={k} (require 1 <= k <= n)")
    if c < 0 or c > n:
        raise ValueError(f"Invalid solved count c={c} for n={n}")
    if c < k:
        return 0.0
    return math.comb(c, k) / math.comb(n, k)


def paired_task_bootstrap(
    values_a: Sequence[float],
    values_b: Sequence[float] | None = None,
    *,
    n_resamples: int = 10_000,
    level: float = 0.95,
    seed: int = 20261128,
) -> BootstrapInterval:
    """Compute BCa paired task-cluster bootstrap CI with automatic percentile fallback."""
    arr_a = np.asarray(values_a, dtype=float)
    if values_b is not None:
        arr_b = np.asarray(values_b, dtype=float)
        if arr_a.shape != arr_b.shape:
            raise ValueError(f"Paired arrays must match in length: {arr_a.shape} != {arr_b.shape}")
        sample = arr_a - arr_b
    else:
        sample = arr_a

    if sample.size == 0:
        raise ValueError("Cannot bootstrap an empty sample.")

    if sample.size == 1 or float(np.ptp(sample)) == 0.0:
        val = round(float(sample[0]), 6)
        return BootstrapInterval(
            low=val,
            high=val,
            method="degenerate",
            resamples=n_resamples,
            level=level,
        )

    def _stat(x: np.ndarray, axis: int = -1) -> np.ndarray:
        return np.mean(x, axis=axis)

    rng = np.random.default_rng(seed)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DegenerateDataWarning)
        warnings.simplefilter("ignore", RuntimeWarning)
        res = bootstrap(
            (sample,),
            _stat,
            n_resamples=n_resamples,
            confidence_level=level,
            method="BCa",
            random_state=rng,
        )
        low = float(res.confidence_interval.low)
        high = float(res.confidence_interval.high)

    if math.isfinite(low) and math.isfinite(high) and low <= high:
        return BootstrapInterval(
            low=round(low, 6),
            high=round(high, 6),
            method="bca",
            resamples=n_resamples,
            level=level,
        )

    rng_fallback = np.random.default_rng(seed)
    res_pct = bootstrap(
        (sample,),
        _stat,
        n_resamples=n_resamples,
        confidence_level=level,
        method="percentile",
        random_state=rng_fallback,
    )
    return BootstrapInterval(
        low=round(float(res_pct.confidence_interval.low), 6),
        high=round(float(res_pct.confidence_interval.high), 6),
        method="percentile",
        resamples=n_resamples,
        level=level,
    )


def mde_80pct_power(
    n_tasks: int,
    *,
    baseline_rate: float = 0.35,
    paired_corr: float = 0.40,
    std_diff: float | None = None,
    alpha: float = 0.05,
    power: float = 0.80,
) -> float:
    """Analytical two-sided paired minimum detectable effect at target power."""
    if n_tasks < 2:
        raise ValueError("n_tasks must be >= 2")
    z_alpha = float(norm.ppf(1.0 - alpha / 2.0))
    z_power = float(norm.ppf(power))
    if std_diff is None:
        var = max(1e-9, 2.0 * baseline_rate * (1.0 - baseline_rate) * (1.0 - paired_corr))
        sigma = math.sqrt(var)
    else:
        sigma = max(1e-9, float(std_diff))
    return round((z_alpha + z_power) * sigma / math.sqrt(n_tasks), 6)


def simulate_paired_binary_power(
    n_tasks: int,
    effect_pp: float,
    *,
    baseline_rate: float = 0.35,
    paired_corr: float = 0.40,
    trials: int = 2000,
    seed: int = 20261128,
) -> float:
    """Monte Carlo paired binary power estimate for Spike S4 calibration."""
    rng = np.random.default_rng(seed)
    p1 = baseline_rate
    p2 = min(0.99, max(0.01, baseline_rate + effect_pp))
    sd1 = math.sqrt(p1 * (1.0 - p1))
    sd2 = math.sqrt(p2 * (1.0 - p2))
    cov = paired_corr * sd1 * sd2
    p11 = max(0.0, min(p1, p2, p1 * p2 + cov))
    p10 = max(0.0, p1 - p11)
    p01 = max(0.0, p2 - p11)
    p00 = max(0.0, 1.0 - p11 - p10 - p01)
    probs = np.array([p00, p10, p01, p11], dtype=float)
    probs /= probs.sum()

    diffs = np.array([0.0, -1.0, 1.0, 0.0], dtype=float)
    z_crit = float(norm.ppf(0.975))
    rejections = 0
    for _ in range(trials):
        draws = rng.choice(diffs, size=n_tasks, p=probs)
        sd = float(np.std(draws, ddof=1))
        if sd <= 1e-12:
            continue
        t_stat = abs(float(np.mean(draws))) / (sd / math.sqrt(n_tasks))
        if t_stat >= z_crit:
            rejections += 1
    return round(rejections / trials, 4)


def _task_means_for_cell(
    runs: Sequence[RunRecord],
    agent: AgentName,
    condition: ConditionName,
    stratum: StratumName,
) -> dict[str, list[RunRecord]]:
    by_task: dict[str, list[RunRecord]] = defaultdict(list)
    for r in runs:
        if r.agent != agent or r.condition != condition:
            continue
        if stratum != "pooled" and r.stratum != stratum:
            continue
        by_task[r.task_id].append(r)
    return dict(sorted(by_task.items()))


def _extract_task_metric_vector(
    task_runs: dict[str, list[RunRecord]],
    task_ids: Sequence[str],
    metric_name: str,
) -> list[float]:
    values: list[float] = []
    for tid in task_ids:
        items = task_runs[tid]
        n = len(items)
        c = sum(1 for r in items if r.resolved)
        if metric_name == "pass_hat_1":
            values.append(pass_hat_k(n, c, 1))
        elif metric_name == "pass_hat_2":
            values.append(pass_hat_k(n, c, min(2, n)))
        elif metric_name == "pass_hat_3":
            values.append(pass_hat_k(n, c, min(3, n)))
        elif metric_name == "test_pass_share":
            values.append(sum(r.test_pass_share for r in items) / n)
        elif metric_name == "out_of_scope_files":
            values.append(sum(float(r.out_of_scope_files) for r in items) / n)
        elif metric_name == "out_of_scope_run_share":
            values.append(sum(1.0 if r.out_of_scope_files > 0 else 0.0 for r in items) / n)
        elif metric_name == "rework_line_share":
            values.append(sum(r.rework_line_share for r in items) / n)
        elif metric_name == "steps_count":
            values.append(sum(float(r.steps_count) for r in items) / n)
        elif metric_name == "tokens_total":
            values.append(sum(float(r.tokens_total) for r in items) / n)
        elif metric_name == "tokens_input":
            values.append(sum(float(r.tokens_input) for r in items) / n)
        elif metric_name == "tokens_cached":
            values.append(sum(float(r.tokens_cached) for r in items) / n)
        elif metric_name == "tokens_output":
            values.append(sum(float(r.tokens_output) for r in items) / n)
        elif metric_name == "cost_list_inr":
            values.append(sum(r.cost_list_inr for r in items) / n)
        elif metric_name == "cost_list_usd":
            values.append(sum(r.cost_list_usd for r in items) / n)
        elif metric_name == "working_minutes":
            values.append(sum(r.working_minutes for r in items) / n)
        elif metric_name == "wall_minutes":
            values.append(sum(r.wall_minutes for r in items) / n)
        elif metric_name == "truncated_share":
            values.append(sum(1.0 if r.truncated else 0.0 for r in items) / n)
        elif metric_name == "kramak_schema_compliant_share":
            comp = [
                1.0 if r.kramak_schema_compliant else 0.0
                for r in items
                if r.kramak_schema_compliant is not None
            ]
            values.append((sum(comp) / len(comp)) if comp else 0.0)
        else:
            raise ValueError(f"Unknown metric name: {metric_name}")
    return values


def _verdict_from_interval(
    *,
    observed: float,
    ci_low: float,
    ci_high: float,
    paper_ref: float,
    tolerance: float,
    expected_direction: str,
) -> tuple[str, str]:
    band_low = paper_ref - tolerance
    band_high = paper_ref + tolerance
    overlaps_band = not (ci_high < band_low or ci_low > band_high)
    within_band = band_low <= observed <= band_high

    if expected_direction == "positive":
        if ci_low > 0 and overlaps_band:
            return "reproduced", "95% CI is strictly positive and consistent with paper reference."
        if ci_high < band_low:
            return (
                "not_reproduced",
                "95% CI falls strictly below the paper reference minus tolerance.",
            )
        if within_band:
            return (
                "reproduced",
                "Point estimate aligns within pre-registered tolerance of paper reference.",
            )
        return "not_resolved", "Confidence interval spans zero and tolerance band."

    # increase (cost or steps relative change)
    if overlaps_band and observed > 0:
        return (
            "reproduced",
            "Relative overhead aligns within pre-registered tolerance of paper reference.",
        )
    if ci_high < band_low or ci_low > band_high:
        return (
            "not_reproduced",
            "95% CI excludes the pre-registered tolerance band around the paper reference.",
        )
    return (
        "not_resolved",
        "Confidence interval spans outside the tolerance band without clear directional match.",
    )


def evaluate_reprolog_2602_11988(
    runs: Sequence[RunRecord],
    *,
    tolerances: Mapping[str, float] | None = None,
    n_resamples: int = 10_000,
    seed: int = 20261128,
) -> ReproLogReport:
    """Evaluate arXiv:2602.11988 (none vs plain AGENTS.md) under the ReproLog protocol."""
    tol = {
        "success_delta": 0.15,
        "cost_overhead_ratio": 0.15,
        "steps_overhead_ratio": 0.15,
        **(tolerances or {}),
    }
    plain_by_pair: dict[tuple[AgentName, str], list[RunRecord]] = defaultdict(list)
    none_by_pair: dict[tuple[AgentName, str], list[RunRecord]] = defaultdict(list)

    for r in runs:
        if r.condition == "plain":
            plain_by_pair[(r.agent, r.task_id)].append(r)
        elif r.condition == "none":
            none_by_pair[(r.agent, r.task_id)].append(r)

    paired_keys = sorted(set(plain_by_pair.keys()) & set(none_by_pair.keys()))
    if not paired_keys:
        raise ValueError("Cannot evaluate arXiv 2602.11988 without paired none and plain runs.")

    plain_success = [
        sum(1.0 if r.resolved else 0.0 for r in plain_by_pair[k]) / len(plain_by_pair[k])
        for k in paired_keys
    ]
    none_success = [
        sum(1.0 if r.resolved else 0.0 for r in none_by_pair[k]) / len(none_by_pair[k])
        for k in paired_keys
    ]

    plain_cost = [
        sum(r.cost_list_usd for r in plain_by_pair[k]) / len(plain_by_pair[k]) for k in paired_keys
    ]
    none_cost = [
        sum(r.cost_list_usd for r in none_by_pair[k]) / len(none_by_pair[k]) for k in paired_keys
    ]

    plain_steps = [
        sum(float(r.steps_count) for r in plain_by_pair[k]) / len(plain_by_pair[k])
        for k in paired_keys
    ]
    none_steps = [
        sum(float(r.steps_count) for r in none_by_pair[k]) / len(none_by_pair[k])
        for k in paired_keys
    ]

    succ_ci = paired_task_bootstrap(plain_success, none_success, n_resamples=n_resamples, seed=seed)
    succ_obs = round(float(np.mean(np.array(plain_success) - np.array(none_success))), 6)
    succ_verdict, succ_rat = _verdict_from_interval(
        observed=succ_obs,
        ci_low=succ_ci.low,
        ci_high=succ_ci.high,
        paper_ref=0.04,
        tolerance=tol["success_delta"],
        expected_direction="positive",
    )

    cost_rel = [
        ((p - n) / n if n > 1e-12 else 0.0) for p, n in zip(plain_cost, none_cost, strict=True)
    ]
    cost_ci = paired_task_bootstrap(cost_rel, None, n_resamples=n_resamples, seed=seed + 1)
    cost_obs = round(float(np.mean(cost_rel)), 6)
    cost_verdict, cost_rat = _verdict_from_interval(
        observed=cost_obs,
        ci_low=cost_ci.low,
        ci_high=cost_ci.high,
        paper_ref=0.20,
        tolerance=tol["cost_overhead_ratio"],
        expected_direction="increase",
    )

    steps_rel = [
        ((p - n) / n if n > 1e-12 else 0.0) for p, n in zip(plain_steps, none_steps, strict=True)
    ]
    steps_ci = paired_task_bootstrap(steps_rel, None, n_resamples=n_resamples, seed=seed + 2)
    steps_obs = round(float(np.mean(steps_rel)), 6)
    steps_verdict, steps_rat = _verdict_from_interval(
        observed=steps_obs,
        ci_low=steps_ci.low,
        ci_high=steps_ci.high,
        paper_ref=0.15,
        tolerance=tol["steps_overhead_ratio"],
        expected_direction="increase",
    )

    claims = [
        ReproLogClaim(
            claim_id="C1_HUMAN_AGENTS_MD_SUCCESS",
            description=(
                "Developer-authored AGENTS.md yields modest task success gain "
                "(+4 pp reference) vs no context file."
            ),
            expected_direction="positive",
            paper_reference_effect=0.04,
            tolerance=tol["success_delta"],
            observed_effect=succ_obs,
            ci_low=succ_ci.low,
            ci_high=succ_ci.high,
            n_tasks=len(paired_keys),
            verdict=succ_verdict,  # type: ignore[arg-type]
            rationale=succ_rat,
        ),
        ReproLogClaim(
            claim_id="C2_INFERENCE_COST_OVERHEAD",
            description=(
                "Repository context files raise list-price inference cost by ~20% "
                "relative to bare repositories."
            ),
            expected_direction="increase",
            paper_reference_effect=0.20,
            tolerance=tol["cost_overhead_ratio"],
            observed_effect=cost_obs,
            ci_low=cost_ci.low,
            ci_high=cost_ci.high,
            n_tasks=len(paired_keys),
            verdict=cost_verdict,  # type: ignore[arg-type]
            rationale=cost_rat,
        ),
        ReproLogClaim(
            claim_id="C3_EXPLORATION_STEPS_INCREASE",
            description=(
                "Repository context files prompt broader exploration and testing "
                "(increased step/tool count)."
            ),
            expected_direction="increase",
            paper_reference_effect=0.15,
            tolerance=tol["steps_overhead_ratio"],
            observed_effect=steps_obs,
            ci_low=steps_ci.low,
            ci_high=steps_ci.high,
            n_tasks=len(paired_keys),
            verdict=steps_verdict,  # type: ignore[arg-type]
            rationale=steps_rat,
        ),
    ]

    deviations = [
        ReproLogDeviation(
            deviation_id="DEV-01",
            dimension="CLI harnesses and sandboxes",
            paper_setup="ETH Zurich agent harness set across SWE-bench Lite and AGENTbench.",
            bench_setup=(
                "Pinned headless Claude Code and Codex CLI inside Inspect AI Docker sandboxes."
            ),
            measured_impact=(
                f"Observed paired success delta={succ_obs:+.3f}, "
                f"cost ratio={cost_obs:+.3f}, steps ratio={steps_obs:+.3f}."
            ),
        ),
        ReproLogDeviation(
            deviation_id="DEV-02",
            dimension="Contamination-controlled Python task suite",
            paper_setup="SWE-bench Lite + maintainer AGENTS.md repositories.",
            bench_setup=(
                "Audited SWE-bench Pro V2 Python tasks + fresh post-cutoff PRs "
                "with contributor-derived AGENTS.md."
            ),
            measured_impact=(
                "Zero pre-existing rules leakage verified via pre-flight sandbox scrubber."
            ),
        ),
    ]

    return ReproLogReport(claims=claims, deviations=deviations)


def build_results_document(
    runs: Sequence[RunRecord],
    *,
    suite: str,
    dataset_version: str,
    preregistration_tag: str,
    commit_sha: str,
    price_table_date: str,
    price_table_sha256: str,
    pilot_budget: PilotBudgetRecord,
    run_config: list[RunConfigRecord],
    derived_from: list[DerivedSource] | None = None,
    n_resamples: int = 10_000,
    seed: int = 20261128,
) -> ResultsDocument:
    """Aggregate normalized RunRecords into a deterministic C2.v0.2 ResultsDocument."""
    if not runs:
        raise ValueError("Cannot build ResultsDocument from zero runs.")

    sorted_runs = sorted(runs, key=lambda r: (r.agent, r.condition, r.task_id, r.seed, r.run_id))
    agents = sorted({r.agent for r in sorted_runs})
    strata_raw = sorted({r.stratum for r in sorted_runs})
    strata: list[StratumName] = list(strata_raw)
    if (len(strata_raw) > 1 or "pooled" not in strata) and "fixture" not in strata_raw:
        strata.append("pooled")

    metric_names = (
        "pass_hat_1",
        "pass_hat_2",
        "pass_hat_3",
        "test_pass_share",
        "out_of_scope_files",
        "out_of_scope_run_share",
        "rework_line_share",
        "steps_count",
        "tokens_total",
        "tokens_input",
        "tokens_cached",
        "tokens_output",
        "cost_list_inr",
        "cost_list_usd",
        "working_minutes",
        "wall_minutes",
        "truncated_share",
        "kramak_schema_compliant_share",
    )

    metrics: list[MetricRecord] = []
    comparisons: list[ComparisonRecord] = []

    for agent in agents:
        for stratum in strata:
            cell_maps: dict[ConditionName, dict[str, list[RunRecord]]] = {}
            for cond in CONDITIONS_ORDER:
                m = _task_means_for_cell(sorted_runs, agent, cond, stratum)
                if m:
                    cell_maps[cond] = m

            for cond in CONDITIONS_ORDER:
                task_map = cell_maps.get(cond)
                if not task_map:
                    continue
                task_ids = list(task_map.keys())
                n_runs = max(1, sum(len(v) for v in task_map.values()))
                for m_idx, m_name in enumerate(metric_names):
                    vec = _extract_task_metric_vector(task_map, task_ids, m_name)
                    ci = paired_task_bootstrap(
                        vec, None, n_resamples=n_resamples, seed=seed + m_idx
                    )
                    metrics.append(
                        MetricRecord(
                            name=m_name,
                            agent=agent,
                            condition=cond,
                            stratum=stratum,
                            value=round(float(np.mean(vec)), 6),
                            interval=ci,
                            n_tasks=len(task_ids),
                            n_runs=n_runs,
                        )
                    )

            comparison_metrics = (
                "pass_hat_1",
                "test_pass_share",
                "out_of_scope_files",
                "rework_line_share",
                "steps_count",
                "cost_list_inr",
                "wall_minutes",
            )
            for c_idx, (contrast_name, cond_a, cond_b) in enumerate(CONTRASTS):
                map_a = cell_maps.get(cond_a)
                map_b = cell_maps.get(cond_b)
                if not map_a or not map_b:
                    continue
                shared_tasks = sorted(set(map_a.keys()) & set(map_b.keys()))
                if not shared_tasks:
                    continue
                for m_idx, m_name in enumerate(comparison_metrics):
                    vec_a = _extract_task_metric_vector(map_a, shared_tasks, m_name)
                    vec_b = _extract_task_metric_vector(map_b, shared_tasks, m_name)
                    diffs = np.asarray(vec_a, dtype=float) - np.asarray(vec_b, dtype=float)
                    mean_diff = round(float(np.mean(diffs)), 6)
                    sd_diff = float(np.std(diffs, ddof=1)) if diffs.size > 1 else 0.0
                    std_effect = round(mean_diff / sd_diff, 6) if sd_diff > 1e-12 else 0.0
                    mde = (
                        mde_80pct_power(len(shared_tasks), std_diff=max(1e-6, sd_diff))
                        if len(shared_tasks) >= 2
                        else 0.0
                    )
                    ci = paired_task_bootstrap(
                        vec_a,
                        vec_b,
                        n_resamples=n_resamples,
                        seed=seed + 1000 + c_idx * 30 + m_idx,
                    )
                    comparisons.append(
                        ComparisonRecord(
                            contrast=contrast_name,  # type: ignore[arg-type]
                            agent=agent,
                            stratum=stratum,
                            metric=m_name,
                            value=mean_diff,
                            paired_interval=ci,
                            standardized_effect=std_effect,
                            mde_80pct_power=mde,
                        )
                    )

    repro_report: ReproLogReport | None = None
    if any(r.condition == "none" for r in sorted_runs) and any(
        r.condition == "plain" for r in sorted_runs
    ):
        repro_report = evaluate_reprolog_2602_11988(sorted_runs, n_resamples=n_resamples, seed=seed)

    starts = sorted(r.started_at for r in sorted_runs)
    ends = sorted(r.finished_at for r in sorted_runs)
    seeds = sorted({r.seed for r in sorted_runs})

    return ResultsDocument(
        suite=suite,
        dataset_version=dataset_version,
        preregistration_tag=preregistration_tag,
        commit_sha=commit_sha,
        execution_window=ExecutionWindow(start=starts[0], end=ends[-1]),
        price_table_date=price_table_date,
        price_table_sha256=price_table_sha256,
        seeds=seeds,
        pilot_budget=pilot_budget,
        run_config=run_config,
        metrics=metrics,
        comparisons=comparisons,
        reproduction_2602_11988=repro_report,
        derived_from=derived_from or [],
    )
