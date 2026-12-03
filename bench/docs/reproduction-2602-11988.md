# Reproduction Report: arXiv:2602.11988 (ReproLog Protocol)

- **Paper:** Gloaguen, Mündler, Müller, Raychev, and Vechev (2026), *"Evaluating AGENTS.md: Are Repository-Level Context Files Helpful for Coding Agents?"* (`arXiv:2602.11988`)
- **Protocol Schema:** `contracts/reprolog_v1.schema.json` (`reprolog.v1`)
- **Baseline Contrast:** `plain` (concise human-authored `AGENTS.md`) vs `none` (no repository instruction files)

## Pre-Registered Claims and Tolerances

Committed prior to run 1 in [PREREGISTRATION.md](../PREREGISTRATION.md):

| Claim ID | Paper Reference Finding | Pre-Registered Tolerance | Observed Effect [95% CI] | n | Verdict |
|---|---|---:|---|---:|---|
| `C1_HUMAN_AGENTS_MD_SUCCESS` | Developer-authored `AGENTS.md` yields modest success gain (`+4 pp`) vs `none` | `±15 pp` | pending | 0 | pending |
| `C2_INFERENCE_COST_OVERHEAD` | Repository context files raise inference cost (`~+20%`) vs `none` | `±15 pp` | pending | 0 | pending |
| `C3_EXPLORATION_STEPS_INCREASE` | Context files prompt broader exploration and verification (`~+15%` steps) | `±15 pp` | pending | 0 | pending |

## Deviation Log

| Deviation ID | Dimension | Paper Setup | Kramak Bench Setup | Measured Impact |
|---|---|---|---|---|
| `DEV-01` | CLI harnesses and sandboxes | ETH Zurich evaluation harness on SWE-bench Lite / AGENTbench | Pinned headless Claude Code and Codex CLI inside Inspect AI Docker containers | Populated deterministically by `make rescore` |
| `DEV-02` | Task suite and baseline rules | SWE-bench Lite plus maintainer `AGENTS.md` files | Audited `SWE-bench Pro V2` Python subset + fresh post-cutoff PRs with contributor-derived `AGENTS.md` | Pre-existing rules stripped by `scrub_instruction_files` |

## Adjudication Rule

Deterministic verdict generation lives in `src/kramak_bench/analysis.py:evaluate_reprolog_2602_11988` and regenerates offline via `make rescore`.
