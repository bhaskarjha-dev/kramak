"""Hypothesis property-based invariant tests for graders, metrics, and statistical estimators."""

from __future__ import annotations

import itertools

from hypothesis import given, settings
from hypothesis import strategies as st

from kramak_bench.analysis import paired_task_bootstrap, pass_hat_k
from kramak_bench.metrics import (
    FileEditEvent,
    TokenUsage,
    calculate_list_cost,
    compute_rework_line_share,
)
from kramak_bench.schemas import load_prices_yaml
from kramak_bench.scorer import parse_pytest_json_report


@given(
    n=st.integers(min_value=1, max_value=10),
    c=st.integers(min_value=0, max_value=10),
)
def test_prop_pass_hat_k_bounds_and_monotonicity(n: int, c: int) -> None:
    c_bounded = min(c, n)
    vals = [pass_hat_k(n, c_bounded, k) for k in range(1, n + 1)]
    for val in vals:
        assert 0.0 <= val <= 1.0
    for earlier, later in itertools.pairwise(vals):
        assert earlier >= later - 1e-12


@given(
    f2p_outcomes=st.lists(st.booleans(), min_size=1, max_size=8),
    p2p_outcomes=st.lists(st.booleans(), min_size=0, max_size=8),
)
def test_prop_test_pass_share_consistency(
    f2p_outcomes: list[bool], p2p_outcomes: list[bool]
) -> None:
    f2p_ids = [f"tests/test_x.py::test_f{i}" for i in range(len(f2p_outcomes))]
    p2p_ids = [f"tests/test_x.py::test_p{i}" for i in range(len(p2p_outcomes))]
    tests_rep = [
        {"nodeid": nid, "outcome": "passed" if ok else "failed"}
        for nid, ok in [
            *zip(f2p_ids, f2p_outcomes, strict=True),
            *zip(p2p_ids, p2p_outcomes, strict=True),
        ]
    ]
    score = parse_pytest_json_report({"tests": tests_rep}, f2p_ids, p2p_ids)
    assert 0.0 <= score.test_pass_share <= 1.0
    assert score.resolved == (all(f2p_outcomes) and all(p2p_outcomes))
    assert score.regression_count == sum(1 for ok in p2p_outcomes if not ok)


@given(
    lines_seq=st.lists(
        st.lists(
            st.text(alphabet="abcdefghij0123456789 ", min_size=1, max_size=15),
            min_size=0,
            max_size=8,
        ),
        min_size=1,
        max_size=5,
    )
)
def test_prop_rework_share_bounds_and_process_isolation(lines_seq: list[list[str]]) -> None:
    events = [
        FileEditEvent(turn_index=i + 1, path="src/app.py", new_content="\n".join(lines) + "\n")
        for i, lines in enumerate(lines_seq)
    ]
    base_stats = compute_rework_line_share(events, initial_contents={"src/app.py": ""})
    assert 0.0 <= base_stats.rework_line_share <= 1.0
    assert base_stats.reworked_lines <= base_stats.total_added_lines

    with_process_noise = [
        *events,
        FileEditEvent(
            turn_index=99, path=".kramak/state.json", new_content='{"phase":"complete"}\n'
        ),
        FileEditEvent(turn_index=100, path=".specify/specs/plan.md", new_content="# Changed\n"),
    ]
    noisy_stats = compute_rework_line_share(with_process_noise, initial_contents={"src/app.py": ""})
    assert noisy_stats == base_stats


@given(
    a=st.lists(
        st.floats(min_value=-10.0, max_value=10.0, allow_nan=False, allow_infinity=False),
        min_size=4,
        max_size=15,
    ),
    b=st.lists(
        st.floats(min_value=-10.0, max_value=10.0, allow_nan=False, allow_infinity=False),
        min_size=4,
        max_size=15,
    ),
)
@settings(max_examples=25, deadline=None)
def test_prop_paired_bootstrap_antisymmetric(a: list[float], b: list[float]) -> None:
    n = min(len(a), len(b))
    a_s, b_s = a[:n], b[:n]
    ci_ab = paired_task_bootstrap(a_s, b_s, n_resamples=300, seed=123)
    ci_ba = paired_task_bootstrap(b_s, a_s, n_resamples=300, seed=123)
    assert ci_ab.low <= ci_ab.high + 1e-9
    assert ci_ab.low == -ci_ba.high or abs(ci_ab.low + ci_ba.high) < 0.05


@given(
    inp=st.integers(min_value=0, max_value=500_000),
    cached=st.integers(min_value=0, max_value=500_000),
    out=st.integers(min_value=0, max_value=200_000),
    scale=st.integers(min_value=1, max_value=5),
)
def test_prop_cost_linearity(inp: int, cached: int, out: int, scale: int) -> None:
    table, _ = load_prices_yaml()
    c1 = calculate_list_cost(
        TokenUsage(input_tokens=inp, cached_input_tokens=cached, output_tokens=out),
        "gpt-6-luna",
        table,
    )
    c2 = calculate_list_cost(
        TokenUsage(
            input_tokens=inp * scale, cached_input_tokens=cached * scale, output_tokens=out * scale
        ),
        "gpt-6-luna",
        table,
    )
    assert c1.usd >= 0.0
    assert c1.inr >= 0.0
    assert abs(c2.usd - c1.usd * scale) < 1e-6
