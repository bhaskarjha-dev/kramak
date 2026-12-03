# ADR-0001: Repository Selection and Contamination Controls

- **Status:** Accepted (validated in Docker `3/3` `< 120s`)
- **Context:** Kramak Bench requires at least two pure-Python repositories present in `SWE-bench Pro V2` that provide sufficient audited Pro V2 tasks, high post-cutoff merged PR density (`> 2026-05-01`), and `< 120s` pytest execution.
- **Empirical Spike S2 Metadata Probe (`2026-11-28`):**
  - `ScaleAI/SWE-bench_Pro` (`V2`, 642 total instances) yields three Python repositories: `ansible/ansible` (82 instances), `internetarchive/openlibrary` (82 instances), and `qutebrowser/qutebrowser` (73 instances).
  - GitHub post-cutoff PR probing (`cutoff = 2026-05-01`) combined with Docker `3/3` runtime verification yielded 7 valid `ansible/ansible` (`1.33s-3.06s`) and 13 valid `internetarchive/openlibrary` (`4.30s-6.26s`) post-cutoff tasks on Python `3.14.10`, plus 6 `ansible` and 6 `openlibrary` valid `SWE-bench Pro V2` tasks (`0.58s-1.30s`) after pruning 10 upstream-broken Pro V2 instances (`corrupt patch`, upstream CSV comma-split nodeids, or `pass_to_pass` failures) and 1 post-cutoff PR that passed on `base_commit`.
- **Decision:** Lock `ansible/ansible` and `internetarchive/openlibrary` as the primary two-repository pair, keeping `qutebrowser/qutebrowser` as a documented reserve.
- **Consequences:** All **32** committed tasks (`12 SWE-bench Pro V2` + `20 post_cutoff`) across `tasks/*.jsonl` are verified `hidden_tests_absent_verified=true` with `base_commit` failure and `3/3` deterministic `< 120s` reference passes inside isolated Docker containers.
- **Revisit trigger:** If additional Pro V2 tasks are added later to scale from `24` pilot tasks to `60` confirmatory tasks, validate each new candidate from the remaining 82/82 pool with `kramak-bench tasks --validate-docker` and log in `PREREGISTRATION.md`.
