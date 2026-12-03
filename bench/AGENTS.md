# Kramak Bench Agent Instructions

Build and maintain the benchmark strictly inside `bench/`. Keep the parent repository zero-dependency.

## Commands

- Setup: `uv sync --frozen` (or `make setup`)
- Fast tests: `uv run pytest -q tests/test_grader_cases.py tests/test_properties.py` (or `make test`)
- Full offline check: `uv run kramak-bench check-hygiene && uv run ruff check . && uv run ruff format --check . && uv run pyrefly check && uv run pytest -q` (or `make check`)
- Offline demo: `uv run kramak-bench demo` (or `make demo`)
- Evidence table: `uv run kramak-bench evidence` (or `make evidence`)

## Rules

- Use `uv` only (`uv.lock` committed); never add `pip`, `requirements.txt`, or Poetry files.
- Use `ruff` for lint/format and `pyrefly` for strict static typing; keep `mypy` and `pyright` out.
- Never place `AGENTS.md`, `CLAUDE.md`, or `.cursorrules` inside `conditions/` or `fixtures/`; keep overlays under descriptive names and install them only inside sandboxes at run time.
- Never fabricate headline metrics or alter frozen `PREREGISTRATION.md` criteria after runs start; compute all scores deterministically via code graders.
- Keep binary logs (`.eval`, `.tar.zst`), raw datasets > 200 KB, and secrets out of git; verify with `gitleaks` before commits.
