# Kramak Bench Architecture and Design

## Overview

Kramak Bench isolates the causal impact of repository-level agent scaffolding across four treatments (`none`, `plain`, `kramak`, `spec_tool`) inside disposable Docker containers managed by Inspect AI.

```mermaid
flowchart LR
  Tasks["tasks/*.jsonl (C2)"] --> Overlay["conditions.py (scrub + 4-arm overlay)"]
  Overlay --> Guard["sandbox_guards.py (0 egress, truncated git, no hidden tests)"]
  Guard --> Agent["agents.py (pinned Claude Code / Codex CLI)"]
  Agent --> Scorer["scorer.py (post-exit test_patch + pytest + diff)"]
  Scorer --> Metrics["metrics.py (scope, line rework, steps, C5 cost)"]
  Metrics --> Analysis["analysis.py (ReproLog 2602.11988, pass^k, 10k bootstrap, MDE)"]
  Analysis --> Evidence["evidence.py (C8 evidence.json + README table)"]
```

## Core Design Invariants

1. **Contamination and Leak Prevention (`sandbox_guards.py`, `tasks.py`):**
   - Container repos are built from an orphan commit at `base_commit` with all remotes, tags, reflogs, and newer packfile commits purged.
   - Pre-existing agent files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`, `.kramak`, `.specify`) are removed before any overlay runs.
   - Hidden `test_patch` deltas and added `test_*` symbols remain absent from container filesystems until the agent exits.
2. **Treatment Isolation (`conditions.py`):**
   - `none`: empty rule state (`0%` instruction presence).
   - `plain`: minimal contributor-derived `AGENTS.md`.
   - `kramak`: `plain` plus pinned `Kramak v1.1.0` `.kramak/` FSM, Path A router hook, and JSON Schema Draft 2020-12 initialized `state.json`.
   - `spec_tool`: `plain` plus pinned `specify-cli==1.4.5` non-interactive `.specify/` scaffolding.
   - All four arms receive the identical autonomous-execution notice appended to task prompts.
3. **Uniform Telemetry and Deterministic Grading (`scorer.py`, `metrics.py`):**
   - `steps_count` sums assistant turns and executed tool calls identically across Claude Code `stream-json` and Codex CLI `exec --json`.
   - `out_of_scope_files` tracks repository changes outside `scope_manifest`, separating `.kramak/**` and `.specify/**` into `process_state_files`.
   - `rework_line_share` computes the fraction of newly added source lines subsequently modified or removed across turns.
   - `cost_list_usd` and `cost_list_inr` derive strictly from `prices.yaml` dated rates without runtime proxy distortion.
4. **Offline Rescoring and Reproducibility:**
   - All published tables and CIs regenerate deterministically via `make rescore` and `make evidence` with zero API keys.
   - Offline fixtures (`fixtures/repos/`, `fixtures/traces/`) exercise the complete 4-arm grading and statistical pipeline under `make demo`.
