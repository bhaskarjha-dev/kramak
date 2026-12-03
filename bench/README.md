# Kramak Bench

Controlled empirical benchmark measuring whether repository context files, spec-driven workflows, and enforced finite-state process control improve coding-agent task resolution, scope adherence, and cost efficiency over bare repositories.

## Disclosure and Scope

The benchmark author also created the `Kramak` v1.1.0 specification studied here as an experimental condition. To guard against experimenter degrees of freedom, hypotheses, primary metrics, and statistical plans are frozen in `PREREGISTRATION.md` before run 1, all graders are deterministic code checks with zero LLM judges, the static context baseline (`none` vs `plain AGENTS.md`) reproduces `arXiv:2602.11988` first under a structured verdict and deviation log, and all negative or null findings publish intact. `Kramak` is evaluated strictly inside isolated benchmark containers; `bench/` itself is developed directly under plain [AGENTS.md](AGENTS.md) instructions documented in `docs/PROCESS.md`.

### Non-Claims

- **No cross-agent or cross-model ranking:** `Claude Code` and `Codex CLI` pair distinct harnesses with distinct model families; each agent is an experimental block rather than a head-to-head comparison.
- **No universal generalization:** Results cover audited Python repositories (`SWE-bench Pro V2` subset plus fresh post-cutoff tasks), four fixed repository conditions, and pinned CLI snapshots within one execution window.
- **Pilot precision:** At 24 pilot tasks, binary task-success intervals carry ~24 to 30 percentage points MDE at 80% power; non-significant contrasts bound plausible effect sizes rather than establishing equivalence unless scaled to 60+ tasks.
- **No SWE-bench leaderboard claim:** Tasks follow contamination-controlled selection across two repositories rather than full-suite leaderboard submission.
- **Runtime vs human velocity:** Wall-time metrics record autonomous container runtime only, not human developer productivity.

## Evidence Summary

<!-- EVIDENCE_TABLE_START -->
| Row ID | Claim | Metric | Value [95% CI] | n | Method | Command | Date | Commit | Model / Env |
|---|---|---|---|---:|---|---|---|---|---|
| `repro-2602-11988` | arXiv 2602.11988 reproduction | plain vs none delta | pending | 0 | Deterministic code grader (awaiting live runs) | `make rescore` | - | - | - |
| `cost-pilot-10` | 10-task cost pilot and cap lock | INR/run, task count, MDE | pending | 0 | Deterministic code grader (awaiting live runs) | `make rescore` | - | - | - |
| `task-suite` | Validated hidden-test task suite | Pro V2 + post-cutoff tasks | pending | 0 | Deterministic code grader (awaiting live runs) | `make tasks` | - | - | - |
| `design-balance` | Factorial completion across 4x2x3 cells | completed runs in short window | pending | 0 | Deterministic code grader (awaiting live runs) | `make rescore` | - | - | - |
| `hidden-test-success` | Hidden-test pass^1 per condition | pass^1 & contrast delta | pending | 0 | Deterministic code grader (awaiting live runs) | `make rescore` | - | - | - |
| `tests-passed-share` | Share of hidden tests passed | test_pass_share | pending | 0 | Deterministic code grader (awaiting live runs) | `make rescore` | - | - | - |
| `scope-steps-rework` | Out-of-scope edits, steps, rework | scope, steps, rework_line_share | pending | 0 | Deterministic code grader (awaiting live runs) | `make rescore` | - | - | - |
| `tokens-cost-wall` | Tokens, list-price cost, wall time | INR/USD (prices.yaml), minutes | pending | 0 | Deterministic code grader (awaiting live runs) | `make rescore` | - | - | - |
| `one-command-repro` | Single-condition reproduction | make repro parity & trace SHA-256 | pending | 0 | Deterministic code grader (awaiting live runs) | `make repro` | - | - | - |
| `preregistration-order` | Pre-registration before run 1 | tag timestamp & cap ledger | pending | 0 | Deterministic code grader (awaiting live runs) | `git log` | - | - | - |
<!-- EVIDENCE_TABLE_END -->

## Quick Start

```bash
cd bench
make setup     # install uv.lock environment and verify Docker availability
make test      # fast offline unit, property, and schema contract tests (<60s)
make check     # lint (Ruff), type check (pyrefly), secret scan, and full test suite
make demo      # offline 4-arm replay demo on toy repositories (zero API keys)
make rescore   # recompute all metrics, CIs, and reproduction verdicts from traces
make evidence  # regenerate results/evidence.json and this evidence table
```

To rerun a single experimental condition end to end with your own provider credentials:

```bash
make repro CONDITION=plain AGENT=claude_code
```

## Repository Layout

- `contracts/`: Draft 2020-12 JSON Schemas (`C2`, `C5`, `C8`, ReproLog, and pinned `Kramak` v1.1.0 schemas)
- `conditions/`: Scrubbed overlay definitions (`plain`, `kramak_overlay.yaml`, `spec_tool_overlay.yaml`)
- `src/kramak_bench/`: Task miner, sandbox isolation guards, CLI solvers, deterministic scorers, bootstrap/MDE analysis, and trace redaction
- `fixtures/`: Offline toy git repositories and 4-arm replay trajectories for zero-key verification
- `tests/`: Instrument verification suite (`>= 30` deterministic grader cases, Hypothesis properties, and E2E replay tests)
