# Does Enforced Process Control Beat a Plain AGENTS.md?

- **Status:** Study harness verified offline; awaiting live Docker and credentialed Stage 3/4 runs.
- **Repository:** `https://github.com/bhaskarjha-dev/kramak` (`bench/`)
- **Pre-registration:** [PREREGISTRATION.md](../PREREGISTRATION.md)
- **Reproduction Report:** [reproduction-2602-11988.md](reproduction-2602-11988.md)

## Disclosure

The benchmark author also authored the `Kramak` v1.1.0 specification evaluated as an experimental treatment inside containers. Every hypothesis, metric, statistical contrast, and tolerance band was committed prior to run 1, all graders are deterministic code checks, and negative outcomes publish unmodified.

## Methodology

1. **Baseline Reproduction (`arXiv:2602.11988`):** Compares `plain` (`AGENTS.md`) against `none` across identical Python tasks, reporting success delta, cost overhead, and exploration steps under `reprolog.v1`.
2. **Controlled Four-Arm Matrix:** Compares `none`, `plain`, `kramak` (v1.1.0 enforced inside sandbox), and `spec_tool` (pinned `GitHub Spec Kit` `specify-cli==1.4.5`) across pinned `Claude Code` and `Codex CLI` blocks (`>= 3` runs per task).
3. **Budget Discipline:** A 10-task cost pilot locks confirmatory sample size (`24` pilot vs `60` tasks) inside a hard `INR 20,000` paid-spend cap after allowances and trial credits, while reporting list-price `USD` and `INR` costs from `prices.yaml`.

## Results

Every headline metric in this report binds to a row ID in `results/evidence.json` generated deterministically by `make evidence`. Tables remain pending until live Stage 3/4 executions complete.
