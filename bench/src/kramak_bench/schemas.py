"""Data models and Draft 2020-12 JSON Schema validators for Kramak Bench."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, ConfigDict, Field

BENCH_ROOT = Path(__file__).resolve().parents[2]
CONTRACTS_DIR = BENCH_ROOT / "contracts"
CONDITIONS_DIR = BENCH_ROOT / "conditions"
FIXTURES_DIR = BENCH_ROOT / "fixtures"
TASKS_DIR = BENCH_ROOT / "tasks"
RESULTS_DIR = BENCH_ROOT / "results"
PRICES_PATH = BENCH_ROOT / "prices.yaml"

ConditionName = Literal["none", "plain", "kramak", "spec_tool"]
AgentName = Literal["claude_code", "codex_cli"]
StratumName = Literal["post_cutoff", "swebench_pro_v2", "pooled", "fixture"]
IntervalMethod = Literal["bca", "percentile", "degenerate"]


class StrictModel(BaseModel):
    """Base Pydantic model forbidding unexpected keys."""

    model_config = ConfigDict(extra="forbid")


class TaskTargets(StrictModel):
    reference_patch: str
    test_patch: str
    fail_to_pass: list[str]
    pass_to_pass: list[str]


class TaskMetadata(StrictModel):
    split: Literal["pilot_10", "confirmatory", "spike", "fixture"]
    suite_kind: Literal["agent"]
    stratum: Literal["swebench_pro_v2", "post_cutoff", "fixture"]
    repo: str
    base_commit: str
    issue_created_at: str
    pr_merged_at: str
    cutoff_verified_after: str
    docker_image: str
    scope_manifest: list[str]
    hidden_tests_absent_verified: bool
    difficulty: Literal["easy", "medium", "hard"]
    audit_notes: str
    canary: str


class TaskCase(StrictModel):
    id: str
    input: str
    targets: TaskTargets
    metadata: TaskMetadata


class PriceModelEntry(StrictModel):
    provider: Literal["anthropic", "openai", "bedrock"]
    input_per_mtok_usd: float = Field(ge=0.0)
    cached_input_per_mtok_usd: float = Field(ge=0.0)
    cache_write_per_mtok_usd: float = Field(ge=0.0)
    output_per_mtok_usd: float = Field(ge=0.0)
    reasoning_per_mtok_usd: float = Field(ge=0.0)
    source: str


class PriceTable(StrictModel):
    schema_version: Literal["c5.v0.3"]
    effective_date: str
    fx_usd_inr: float = Field(gt=0.0)
    fx_source: str
    models: dict[str, PriceModelEntry]


class BootstrapInterval(StrictModel):
    low: float
    high: float
    method: IntervalMethod
    resamples: int = Field(ge=100)
    level: float = Field(ge=0.5, le=0.999)


class MetricRecord(StrictModel):
    name: str
    agent: AgentName
    condition: ConditionName
    stratum: StratumName
    value: float
    interval: BootstrapInterval
    n_tasks: int = Field(ge=1)
    n_runs: int = Field(ge=1)


class ComparisonRecord(StrictModel):
    contrast: Literal[
        "kramak_vs_plain",
        "spec_tool_vs_plain",
        "plain_vs_none",
        "kramak_vs_none",
        "kramak_vs_spec_tool",
    ]
    agent: AgentName
    stratum: StratumName
    metric: str
    value: float
    paired_interval: BootstrapInterval
    standardized_effect: float
    mde_80pct_power: float = Field(ge=0.0)


class RunConfigRecord(StrictModel):
    agent: AgentName
    cli_name: str
    cli_version: str
    resolved_model_id: str
    routing_mode: str
    sandbox_image_digest: str
    token_limit: int = Field(ge=1)
    turn_limit: int = Field(ge=1)
    working_time_limit_sec: int = Field(ge=1)


class PilotBudgetRecord(StrictModel):
    pilot_tasks: int = Field(ge=0)
    cap_inr: float = Field(ge=0.0)
    list_cost_inr: float = Field(ge=0.0)
    cash_paid_inr: float = Field(ge=0.0)
    locked_task_count: int = Field(ge=0)


class ExecutionWindow(StrictModel):
    start: str
    end: str


class DerivedSource(StrictModel):
    path: str
    sha256: str


class ReproLogClaim(StrictModel):
    claim_id: str
    description: str
    expected_direction: Literal["positive", "negative", "increase", "null_or_small"]
    paper_reference_effect: float
    tolerance: float = Field(ge=0.0)
    observed_effect: float
    ci_low: float
    ci_high: float
    n_tasks: int = Field(ge=1)
    verdict: Literal["reproduced", "not_reproduced", "not_resolved"]
    rationale: str


class ReproLogDeviation(StrictModel):
    deviation_id: str
    dimension: str
    paper_setup: str
    bench_setup: str
    measured_impact: str


class ReproLogReport(StrictModel):
    protocol_version: Literal["reprolog.v1"] = "reprolog.v1"
    paper_id: Literal["arXiv:2602.11988"] = "arXiv:2602.11988"
    paper_title: str = (
        "Evaluating AGENTS.md: Are Repository-Level Context Files Helpful for Coding Agents?"
    )
    claims: list[ReproLogClaim]
    deviations: list[ReproLogDeviation]


class ResultsDocument(StrictModel):
    schema_version: Literal["c2.v0.2"] = "c2.v0.2"
    suite: str
    dataset_version: str
    preregistration_tag: str
    commit_sha: str
    execution_window: ExecutionWindow
    price_table_date: str
    price_table_sha256: str
    seeds: list[int]
    pilot_budget: PilotBudgetRecord
    run_config: list[RunConfigRecord]
    metrics: list[MetricRecord]
    comparisons: list[ComparisonRecord]
    reproduction_2602_11988: ReproLogReport | None = None
    derived_from: list[DerivedSource] = Field(default_factory=list)


class EvidenceRow(StrictModel):
    row_id: str
    claim: str
    kind: Literal["comparison", "count", "cost", "latency", "other"]
    metric: str
    value_display: str
    value: float | None
    ci_low: float | None
    ci_high: float | None
    n: int = Field(ge=0)
    method: str
    verifiability: Literal["V1", "V2", "V3", "pending"]
    command: str
    repro_minutes: float | None
    repro_cost_inr: float | None
    date: str
    commit_sha: str
    model_or_env: str
    results_path: str
    status: Literal["verified", "pending", "scope_limited"]


class EvidenceDocument(StrictModel):
    schema_version: Literal["c8.v0.3"] = "c8.v0.3"
    project: Literal["kramak-bench"] = "kramak-bench"
    repository: str
    generated_at: str
    commit_sha: str
    ci_run_url: str | None = None
    rows: list[EvidenceRow]


class RunRecord(StrictModel):
    """Normalized per-run scored output stored in runs.jsonl."""

    run_id: str
    task_id: str
    stratum: Literal["swebench_pro_v2", "post_cutoff", "fixture"]
    repo: str
    agent: AgentName
    condition: ConditionName
    seed: int = Field(ge=0)
    resolved_model_id: str
    cli_version: str
    started_at: str
    finished_at: str
    resolved: bool
    passed_targets: int = Field(ge=0)
    total_hidden_targets: int = Field(ge=1)
    test_pass_share: float = Field(ge=0.0, le=1.0)
    out_of_scope_files: int = Field(ge=0)
    process_state_files: int = Field(ge=0)
    rework_line_share: float = Field(ge=0.0, le=1.0)
    steps_count: int = Field(ge=0)
    tokens_input: int = Field(ge=0)
    tokens_cached: int = Field(ge=0)
    tokens_cache_write: int = Field(ge=0)
    tokens_output: int = Field(ge=0)
    tokens_reasoning: int = Field(ge=0)
    tokens_total: int = Field(ge=0)
    cost_list_usd: float = Field(ge=0.0)
    cost_list_inr: float = Field(ge=0.0)
    cash_paid_inr: float = Field(ge=0.0)
    working_minutes: float = Field(ge=0.0)
    wall_minutes: float = Field(ge=0.0)
    truncated: bool
    manipulation_ok: bool
    kramak_schema_compliant: bool | None = None
    trace_path: str | None = None


def _load_schema(schema_path: Path) -> dict[str, Any]:
    with schema_path.open("r", encoding="utf-8") as handle:
        data: dict[str, Any] = json.load(handle)
    return data


def validate_against_schema(payload: dict[str, Any], schema_path: Path) -> None:
    """Validate payload against a Draft 2020-12 JSON Schema, raising ValidationError on mismatch."""
    schema = _load_schema(schema_path)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    validator.validate(payload)


def validate_c2_dataset_record(record: dict[str, Any]) -> TaskCase:
    validate_against_schema(record, CONTRACTS_DIR / "c2_dataset.schema.json")
    return TaskCase.model_validate(record)


def validate_c2_results(doc: dict[str, Any]) -> ResultsDocument:
    validate_against_schema(doc, CONTRACTS_DIR / "c2_results.schema.json")
    return ResultsDocument.model_validate(doc)


def validate_c5_prices(doc: dict[str, Any]) -> PriceTable:
    validate_against_schema(doc, CONTRACTS_DIR / "c5_prices.schema.json")
    return PriceTable.model_validate(doc)


def validate_c8_evidence(doc: dict[str, Any]) -> EvidenceDocument:
    validate_against_schema(doc, CONTRACTS_DIR / "c8_evidence.schema.json")
    return EvidenceDocument.model_validate(doc)


def validate_reprolog(doc: dict[str, Any]) -> ReproLogReport:
    validate_against_schema(doc, CONTRACTS_DIR / "reprolog_v1.schema.json")
    return ReproLogReport.model_validate(doc)


def validate_kramak_state(doc: dict[str, Any]) -> None:
    validate_against_schema(doc, CONTRACTS_DIR / "kramak_v1_1_0" / "state.schema.json")


def validate_kramak_work_item(doc: dict[str, Any]) -> None:
    validate_against_schema(doc, CONTRACTS_DIR / "kramak_v1_1_0" / "work-item.schema.json")


def validate_kramak_work_item_state(doc: dict[str, Any]) -> None:
    validate_against_schema(doc, CONTRACTS_DIR / "kramak_v1_1_0" / "work-item-state.schema.json")


def load_tasks_jsonl(path: Path) -> list[TaskCase]:
    """Load and schema-validate every task line from a JSONL file."""
    tasks: list[TaskCase] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, raw in enumerate(handle, start=1):
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON on line {line_no} of {path}: {exc}") from exc
            tasks.append(validate_c2_dataset_record(obj))
    return tasks


def load_prices_yaml(path: Path = PRICES_PATH) -> tuple[PriceTable, str]:
    """Load, validate, and SHA-256 hash a C5 prices.yaml table."""
    raw_bytes = path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    parsed = yaml.safe_load(raw_bytes.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected mapping in {path}")
    return validate_c5_prices(parsed), digest


def compute_sha256_of_files(paths: list[Path]) -> str:
    """Deterministic aggregate SHA-256 across an ordered sequence of files."""
    hasher = hashlib.sha256()
    for p in sorted(paths, key=lambda item: item.as_posix()):
        hasher.update(p.name.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(p.read_bytes())
        hasher.update(b"\x00")
    return hasher.hexdigest()
