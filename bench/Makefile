.PHONY: setup check test demo tasks data eval rescore repro evidence

CONDITION ?= plain
AGENT ?= claude_code
SUITE ?= pilot

setup:
	uv sync --frozen
	uv lock --check
	uv run kramak-bench setup

test:
	uv run pytest -q tests/test_grader_cases.py tests/test_properties.py

check:
	uv lock --check
	uv run ruff check .
	uv run ruff format --check .
	uv run pyrefly check
	uv run kramak-bench check-hygiene
	uv run pytest -q

demo:
	uv run kramak-bench demo

tasks:
	uv run kramak-bench tasks

data:
	uv run kramak-bench data

eval:
	uv run kramak-bench eval --suite $(SUITE)

rescore:
	uv run kramak-bench rescore

repro:
	uv run kramak-bench repro --condition $(CONDITION) --agent $(AGENT)

evidence:
	uv run kramak-bench evidence
