# ADR-0002: Uniform Steps, Test-Pass Share, and Line Rework Metrics

- **Status:** Accepted
- **Context:** Claude Code (`-p --output-format stream-json`) and Codex CLI (`exec --json`) emit structurally different event schemas. Comparing `steps`, partial test progress, and rework across conditions requires identical semantics.
- **Decision:** Define `steps_count = turns_count + tool_calls_count`, `test_pass_share = passed_hidden_targets / total_hidden_targets` from an embedded deterministic pytest report collector, and `rework_line_share` via `difflib.SequenceMatcher` line-instance tracking across turn file edits while excluding `.kramak/`, `.specify/`, and instruction files (`process_state_files`) from code scope and rework totals.
- **Consequences:** Process framework artifacts do not artificially inflate `out_of_scope_files` or source rework, while `process_state_files` remains reported separately for full transparency.
- **Revisit trigger:** If `Spike S3` finds shell redirections bypassing structured edit events on either CLI (`< 95%` capture), replay final diff delta as a closing turn in `compute_rework_line_share` (already implemented) and log deviation.
