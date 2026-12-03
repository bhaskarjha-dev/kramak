"""Deterministic C8 evidence.json generator and README.md evidence table renderer."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from kramak_bench.schemas import (
    BENCH_ROOT,
    RESULTS_DIR,
    EvidenceDocument,
    EvidenceRow,
    ResultsDocument,
    validate_c2_results,
    validate_c8_evidence,
)

TABLE_START = "<!-- EVIDENCE_TABLE_START -->"
TABLE_END = "<!-- EVIDENCE_TABLE_END -->"


def current_git_sha(repo_root: Path = BENCH_ROOT) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--short=12", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    sha = proc.stdout.strip()
    return sha if sha else "0000000"


def _find_metric(
    doc: ResultsDocument, name: str, condition: str
) -> tuple[float, float, float, int] | None:
    for m in doc.metrics:
        if m.name == name and m.condition == condition and m.stratum in ("pooled", "fixture"):
            return (m.value, m.interval.low, m.interval.high, m.n_tasks)
    for m in doc.metrics:
        if m.name == name and m.condition == condition:
            return (m.value, m.interval.low, m.interval.high, m.n_tasks)
    return None


def _pending_rows() -> list[EvidenceRow]:
    skeleton = [
        (
            "repro-2602-11988",
            "arXiv 2602.11988 reproduction",
            "comparison",
            "plain vs none delta",
            "make rescore",
        ),
        (
            "cost-pilot-10",
            "10-task cost pilot and cap lock",
            "cost",
            "INR/run, task count, MDE",
            "make rescore",
        ),
        (
            "task-suite",
            "Validated hidden-test task suite",
            "count",
            "Pro V2 + post-cutoff tasks",
            "make tasks",
        ),
        (
            "design-balance",
            "Factorial completion across 4x2x3 cells",
            "count",
            "completed runs in short window",
            "make rescore",
        ),
        (
            "hidden-test-success",
            "Hidden-test pass^1 per condition",
            "comparison",
            "pass^1 & contrast delta",
            "make rescore",
        ),
        (
            "tests-passed-share",
            "Share of hidden tests passed",
            "comparison",
            "test_pass_share",
            "make rescore",
        ),
        (
            "scope-steps-rework",
            "Out-of-scope edits, steps, rework",
            "other",
            "scope, steps, rework_line_share",
            "make rescore",
        ),
        (
            "tokens-cost-wall",
            "Tokens, list-price cost, wall time",
            "cost",
            "INR/USD (prices.yaml), minutes",
            "make rescore",
        ),
        (
            "one-command-repro",
            "Single-condition reproduction",
            "other",
            "make repro parity & trace SHA-256",
            "make repro",
        ),
        (
            "preregistration-order",
            "Pre-registration before run 1",
            "other",
            "tag timestamp & cap ledger",
            "git log",
        ),
    ]
    return [
        EvidenceRow(
            row_id=row_id,
            claim=claim,
            kind=kind,  # type: ignore[arg-type]
            metric=metric,
            value_display="pending",
            value=None,
            ci_low=None,
            ci_high=None,
            n=0,
            method="Deterministic code grader (awaiting live runs)",
            verifiability="pending",
            command=command,
            repro_minutes=None,
            repro_cost_inr=None,
            date="-",
            commit_sha="-",
            model_or_env="-",
            results_path="-",
            status="pending",
        )
        for row_id, claim, kind, metric, command in skeleton
    ]


def _rows_from_results(doc: ResultsDocument, results_rel_path: str) -> list[EvidenceRow]:
    env_str = ", ".join(f"{rc.agent}:{rc.resolved_model_id}" for rc in doc.run_config)
    date_str = doc.execution_window.end[:10]
    rows: list[EvidenceRow] = []

    if doc.reproduction_2602_11988 is not None and doc.reproduction_2602_11988.claims:
        c1 = doc.reproduction_2602_11988.claims[0]
        rows.append(
            EvidenceRow(
                row_id="repro-2602-11988",
                claim="arXiv 2602.11988 reproduction",
                kind="comparison",
                metric=f"{c1.claim_id} ({c1.verdict})",
                value_display=f"{c1.observed_effect:+.3f} [{c1.ci_low:+.3f}, {c1.ci_high:+.3f}]",
                value=c1.observed_effect,
                ci_low=c1.ci_low,
                ci_high=c1.ci_high,
                n=c1.n_tasks,
                method="ReproLog paired bootstrap",
                verifiability="V1",
                command="make rescore",
                repro_minutes=1.0,
                repro_cost_inr=0.0,
                date=date_str,
                commit_sha=doc.commit_sha,
                model_or_env=env_str,
                results_path=results_rel_path,
                status="verified",
            )
        )

    rows.append(
        EvidenceRow(
            row_id="cost-pilot-10",
            claim="10-task cost pilot and cap lock",
            kind="cost",
            metric="cash_paid_inr / list_cost_inr",
            value_display=(
                f"INR {doc.pilot_budget.cash_paid_inr:.2f} paid / "
                f"INR {doc.pilot_budget.list_cost_inr:.2f} list "
                f"(cap {doc.pilot_budget.cap_inr:.0f})"
            ),
            value=doc.pilot_budget.cash_paid_inr,
            ci_low=None,
            ci_high=None,
            n=doc.pilot_budget.locked_task_count,
            method="Ledger + prices.yaml",
            verifiability="V1",
            command="make rescore",
            repro_minutes=1.0,
            repro_cost_inr=0.0,
            date=date_str,
            commit_sha=doc.commit_sha,
            model_or_env=env_str,
            results_path=results_rel_path,
            status="verified",
        )
    )

    kramak_pass = _find_metric(doc, "pass_hat_1", "kramak")
    plain_pass = _find_metric(doc, "pass_hat_1", "plain")
    if kramak_pass is not None and plain_pass is not None:
        rows.append(
            EvidenceRow(
                row_id="hidden-test-success",
                claim="Hidden-test pass^1 (kramak vs plain)",
                kind="comparison",
                metric="pass_hat_1",
                value_display=(
                    f"kramak {kramak_pass[0]:.3f} [{kramak_pass[1]:.3f}, {kramak_pass[2]:.3f}] "
                    f"vs plain {plain_pass[0]:.3f} [{plain_pass[1]:.3f}, {plain_pass[2]:.3f}]"
                ),
                value=kramak_pass[0],
                ci_low=kramak_pass[1],
                ci_high=kramak_pass[2],
                n=kramak_pass[3],
                method="10k paired task bootstrap",
                verifiability="V1",
                command="make rescore",
                repro_minutes=1.0,
                repro_cost_inr=0.0,
                date=date_str,
                commit_sha=doc.commit_sha,
                model_or_env=env_str,
                results_path=results_rel_path,
                status="verified",
            )
        )

    kramak_share = _find_metric(doc, "test_pass_share", "kramak")
    if kramak_share is not None:
        rows.append(
            EvidenceRow(
                row_id="tests-passed-share",
                claim="Share of hidden tests passed",
                kind="comparison",
                metric="test_pass_share",
                value_display=(
                    f"{kramak_share[0]:.3f} [{kramak_share[1]:.3f}, {kramak_share[2]:.3f}]"
                ),
                value=kramak_share[0],
                ci_low=kramak_share[1],
                ci_high=kramak_share[2],
                n=kramak_share[3],
                method="10k paired task bootstrap",
                verifiability="V1",
                command="make rescore",
                repro_minutes=1.0,
                repro_cost_inr=0.0,
                date=date_str,
                commit_sha=doc.commit_sha,
                model_or_env=env_str,
                results_path=results_rel_path,
                status="verified",
            )
        )

    return rows


def build_evidence_document(
    *,
    results_dir: Path = RESULTS_DIR,
    repository: str = "https://github.com/bhaskarjha-dev/kramak",
    commit_sha: str | None = None,
    generated_at: str | None = None,
) -> EvidenceDocument:
    """Build C8 EvidenceDocument strictly from committed results files."""
    sha = commit_sha or current_git_sha()
    gen_at = generated_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    candidates = sorted(
        p
        for p in results_dir.rglob("results.json")
        if not any("fixture" in part or "demo" in part for part in p.parts)
    )
    rows: list[EvidenceRow] = []
    if candidates:
        latest_path = candidates[-1]
        payload = json.loads(latest_path.read_text(encoding="utf-8"))
        doc = validate_c2_results(payload)
        if doc.suite in {"fixture_demo", "demo"}:
            rows = _pending_rows()
        else:
            rel_path = latest_path.relative_to(BENCH_ROOT).as_posix()
            rows = _rows_from_results(doc, rel_path)
    else:
        rows = _pending_rows()

    ev = EvidenceDocument(
        repository=repository,
        generated_at=gen_at,
        commit_sha=sha,
        rows=rows,
    )
    validate_c8_evidence(ev.model_dump())
    return ev


def render_markdown_table(evidence: EvidenceDocument) -> str:
    """Render EvidenceDocument rows into a clean first-screen Markdown table."""
    lines = [
        "| Row ID | Claim | Metric | Value [95% CI] | n | Method | Command | Date | Commit | "
        "Model / Env |",
        "|---|---|---|---|---:|---|---|---|---|---|",
    ]
    for row in evidence.rows:
        lines.append(
            f"| `{row.row_id}` | {row.claim} | {row.metric} | {row.value_display} | "
            f"{row.n} | {row.method} | `{row.command}` | {row.date} | "
            f"{row.commit_sha} | {row.model_or_env} |"
        )
    return "\n".join(lines)


def write_evidence_outputs(
    *,
    results_dir: Path = RESULTS_DIR,
    readme_path: Path = BENCH_ROOT / "README.md",
    evidence_path: Path | None = None,
    generated_at: str | None = None,
) -> EvidenceDocument:
    """Write results/evidence.json and update the README.md evidence block in place."""
    target_evidence = evidence_path or (results_dir / "evidence.json")
    target_evidence.parent.mkdir(parents=True, exist_ok=True)
    ev = build_evidence_document(results_dir=results_dir, generated_at=generated_at)
    target_evidence.write_text(json.dumps(ev.model_dump(), indent=2) + "\n", encoding="utf-8")

    table_md = render_markdown_table(ev)
    readme_text = readme_path.read_text(encoding="utf-8")
    if TABLE_START not in readme_text or TABLE_END not in readme_text:
        raise ValueError(f"Missing evidence markers {TABLE_START}/{TABLE_END} in {readme_path}")
    before, remainder = readme_text.split(TABLE_START, 1)
    _, after = remainder.split(TABLE_END, 1)
    updated = f"{before}{TABLE_START}\n{table_md}\n{TABLE_END}{after}"
    readme_path.write_text(updated, encoding="utf-8")
    return ev


def verify_evidence_fresh(
    *,
    results_dir: Path = RESULTS_DIR,
    readme_path: Path = BENCH_ROOT / "README.md",
    evidence_path: Path | None = None,
) -> list[str]:
    """Check that committed evidence.json and README.md match generated output."""
    target_evidence = evidence_path or (results_dir / "evidence.json")
    errors: list[str] = []
    if not target_evidence.is_file():
        return [f"Missing {target_evidence}"]

    committed = json.loads(target_evidence.read_text(encoding="utf-8"))
    ev = validate_c8_evidence(committed)
    expected = build_evidence_document(
        results_dir=results_dir,
        commit_sha=ev.commit_sha,
        generated_at=ev.generated_at,
    )
    if committed != expected.model_dump():
        errors.append("results/evidence.json is out of sync with committed results/ files.")

    expected_table = render_markdown_table(ev)
    readme_text = readme_path.read_text(encoding="utf-8")
    if expected_table not in readme_text:
        errors.append("README.md evidence table does not match results/evidence.json.")
    return errors
