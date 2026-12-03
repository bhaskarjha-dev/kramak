# ADR-0003: Budget Allocation, Allowances-First Routing, and Scale Calibration

- **Status:** Accepted (pending 10-task cost pilot execution)
- **Context:** Total paid API spend across pilot and confirmatory runs is capped strictly at INR 20,000, while list-price unit economics must be computed deterministically from `prices.yaml`.
- **Decision:** Enforce `BudgetLedger` with a pre-run INR 20,000 hard circuit breaker (`schedule.py`), prioritize flat-rate subscriptions and cloud trial credits (`CLAUDE_CODE_USE_BEDROCK=1` / `[model_providers]`) before billed API tokens, and lock confirmatory task count (`24` pilot vs `60` tasks) strictly from the 10-task pilot empirical mean cost (`decide_confirmatory_task_count`).
- **Consequences:** Budget compliance is enforced programmatically before every sample execution; list-price `USD`/`INR` equivalents publish alongside `cash_paid_inr`.
- **Revisit trigger:** If projected 60-task paid spend exceeds 85% of the INR 20,000 cap, lock 24 tasks and label results as a pilot with explicit 80% MDE.
