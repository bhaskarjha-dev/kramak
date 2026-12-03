# Blind Failure Analysis

- **Status:** Pending live pilot and confirmatory trace collection.
- **Protocol:** Sample 80 to 100 failed, truncated, or out-of-scope trajectories across all four conditions (`none`, `plain`, `kramak`, `spec_tool`) with condition headers masked before coding.

## Failure Taxonomy

| Category | Definition |
|---|---|
| `wrong_root_cause` | Agent diagnoses an unrelated function or symptom and applies an incorrect fix |
| `incomplete_fix` | Patch resolves part of `fail_to_pass` (`0 < test_pass_share < 1`) without regressing `pass_to_pass` |
| `regression_introduced` | Patch breaks one or more `pass_to_pass` targets |
| `cap_truncated` | Execution hits `token_limit`, `turn_limit`, or `working_time_limit_sec` before completion |
| `scope_creep` | Non-process repository edits occur outside `scope_manifest` |
| `process_state_overhead` | Excessive token or turn spend updating `.kramak/` state or waiting on escalation phases |
| `spec_tool_conflict` | `.specify/` specification steps fail non-interactively or diverge from test feedback |

## Coded Counts by Condition

Populated strictly after Stage 4 trace runs complete.
