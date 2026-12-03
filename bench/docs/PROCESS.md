# Engineering Process

## Methodology

`bench/` is built directly using the repository's concise [AGENTS.md](../AGENTS.md), Architecture Decision Records (`docs/adr/`), and deterministic verification gates (`make check`, `make test`, `make demo`). `Kramak` v1.1.0 is used strictly inside isolated benchmark containers as an experimental condition under evaluation, never as the workflow governing `bench/` development.

## Spec-First and Test-Driven Workflow

1. **Contract Schemas First:** JSON Schemas (`contracts/c2_dataset.schema.json`, `c2_results.schema.json`, `c5_prices.schema.json`, `c8_evidence.schema.json`, `reprolog_v1.schema.json`, and vendored `kramak_v1_1_0/`) and Pydantic models (`src/kramak_bench/schemas.py`) precede harness logic.
2. **Pre-Registration Before Data:** Experimental hypotheses, metrics, tolerances, and power targets are committed in `PREREGISTRATION.md` before live runs start.
3. **Deterministic Instrument Verification:** `tests/test_grader_cases.py` encodes 34 hand-crafted cases covering hidden-test grading, scope separation, line-level rework, sandbox leak guards, overlay checks, `pass^k`, bootstrap fallbacks, and pricing math. `tests/test_properties.py` enforces Hypothesis invariants, and `tests/test_fixture_e2e.py` asserts byte-identical offline replay and rescore outputs.

## Verification Gates

Every change runs:

- `uv lock --check`
- `uv run ruff check .` and `uv run ruff format --check .`
- `uv run pyrefly check`
- `uv run kramak-bench check-hygiene` (secret scan via `gitleaks`, file-size cap, instruction-leak scan, evidence freshness)
- `uv run pytest -q`
- `uv run kramak-bench demo`
