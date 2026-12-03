# Pre-Registration: Kramak Bench Controlled Study

Status: Frozen prior to live pilot or confirmatory execution.

## 1. Research Questions and Hypotheses

1. **RQ1 (Replication of arXiv:2602.11988):** On audited Python tasks from `SWE-bench Pro V2` and fresh post-cutoff merged PRs, does adding a concise, human-authored `AGENTS.md` (`plain`) compared to a bare repository (`none`) reproduce the published findings of Gloaguen et al. (`arXiv:2602.11988`)?
   - **H1a:** `plain` produces at most a modest positive task-resolution delta relative to `none` (reference `+4 pp`, pre-committed equivalence/reproduction tolerance `±15 pp`).
   - **H1b:** `plain` increases list-price inference cost relative to `none` (reference `+20%`, tolerance `±15 pp`).
   - **H1c:** `plain` increases exploration and verification activity measured by `steps_count` (reference `+15%`, tolerance `±15 pp`).
2. **RQ2 (Process Control vs Context Files):** Conditional on the replication baseline, do `kramak` (enforced 9-state Plan, Execute, Audit finite state machine from `bhaskarjha-dev/kramak` `v1.1.0`) or `spec_tool` (pinned `GitHub Spec Kit` `specify-cli==1.4.5`) change hidden-test resolution (`pass^1`, `pass^k`), partial correctness (`test_pass_share`), scope discipline (`out_of_scope_files`), and `rework_line_share` relative to `plain AGENTS.md`?
   - **H2a (Primary):** `kramak` reduces `out_of_scope_files` and `rework_line_share` relative to `plain`, with either positive or null effect on `pass^1`.
   - **H2b:** `spec_tool` increases `steps_count` and `cost_list_inr` due to upfront specification artifacts, with secondary effect on `pass^1` and `test_pass_share`.
   - **Null Policy:** Both positive and negative/null contrasts publish unaltered with full paired bootstrap intervals.

## 2. Primary and Secondary Metrics (Code-Graded Only)

All metrics are calculated deterministically by `src/kramak_bench/scorer.py`, `metrics.py`, and `analysis.py` without LLM judges:

| Role | Metric | Definition |
|---|---|---|
| Primary | `pass_hat_1`, `pass_hat_k` | Binary post-exit pass of all `fail_to_pass` and `pass_to_pass` targets; unbiased `C(c, k) / C(n, k)` across `n >= 3` trials |
| Primary | `test_pass_share` | Continuous fraction `passed_hidden_targets / total_hidden_targets` per run |
| Secondary | `out_of_scope_files`, `out_of_scope_run_share` | Modified non-ignored repo files outside `scope_manifest` (`.kramak/**` and `.specify/**` tracked separately as `process_state_files`) |
| Secondary | `rework_line_share` | Fraction of added non-process source lines subsequently overwritten or deleted before container exit |
| Secondary | `steps_count` | Total assistant turns plus executed tool invocations parsed uniformly from `stream-json` / `exec --json` |
| Secondary | `tokens_*`, `cost_list_usd`, `cost_list_inr` | Input, cached, cache-write, output, reasoning tokens priced at dated `prices.yaml` list rates |
| Secondary | `working_minutes`, `wall_minutes` | Active CLI runtime and total container wall time |

## 3. Experimental Design, Sample Size Rule, and Power

- **Design:** `4 conditions` (`none`, `plain`, `kramak`, `spec_tool`) x `2 agent blocks` (`claude_code`, `codex_cli`, analyzed per block without cross-agent ranking) x `3` repeated seeds per task inside one contiguous execution window on pinned CLI versions and model snapshots.
- **Task Suite:** `>= 2` pure-Python repositories present in `SWE-bench Pro V2` (`ansible/ansible`, `internetarchive/openlibrary`, or `qutebrowser/qutebrowser`), balanced evenly across `SWE-bench Pro V2` and fresh post-cutoff merged PRs (`issue_created_at` and `pr_merged_at` after `cutoff_verified_after`).
- **Pilot Calibration Rule (10-Task Cost Pilot):** Prior to confirmatory execution, a 10-task cost pilot measures empirical per-run spend (exhausting free allowances and cloud trial credits first). If projected 60-task paid spend fits inside `85%` of the `INR 20,000` hard cap (`<= INR 17,000`), confirmatory runs lock `60` tasks (`1,440` runs); otherwise confirmatory runs lock `24` tasks (`576` runs), labelled explicitly as a pilot with stated 80% power Minimum Detectable Effect (`MDE`).
- **Power Reference (Analytical Two-Sided Paired, alpha = 0.05, power = 0.80, p = 0.35, rho = 0.40):**
  - `n = 24` pilot tasks: `~29.9 pp` MDE on binary `pass_hat_1`.
  - `n = 60` confirmatory tasks: `~18.9 pp` MDE on binary `pass_hat_1`.

## 4. Statistical Analysis and Deviations Log

- **Resampling:** Task is the resampling unit (`10,000` paired task-cluster bootstrap draws using `scipy.stats.bootstrap` `BCa` with deterministic fallback to `percentile` when jackknife acceleration degenerates on discrete binary data).
- **Deviation Logging:** Any departure from this frozen plan (CLI version shift, repo substitution during validation, or proxy fallback) must be appended to the deviations table below and inside `docs/reproduction-2602-11988.md` without altering raw traces.

| Date | Deviation | Rationale | Impact |
|---|---|---|---|
| (none yet) | | | |
