"""Deterministic builders for offline miniature Python git repositories (toy_calc, toy_parser)."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from kramak_bench.conditions import build_task_prompt
from kramak_bench.schemas import TaskCase, TaskMetadata, TaskTargets


def _force_rmtree(path: Path) -> None:
    if not path.exists():
        return

    def _handle_readonly(func: object, p: str, _exc: BaseException) -> None:
        os.chmod(p, stat.S_IWRITE)
        if callable(func):
            func(p)

    shutil.rmtree(path, onexc=_handle_readonly)


@dataclass(frozen=True)
class ToyRepoBundle:
    task: TaskCase
    repo_dir: Path
    initial_contents: dict[str, str]


def _init_git_repo(repo_dir: Path, files: dict[str, str]) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@kramak.local", "add", "-A"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@kramak.local",
            "commit",
            "-m",
            "initial base_commit",
        ],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True
    ).stdout.strip()
    return sha


def _diff_between(base_files: dict[str, str], updated_files: dict[str, str], tmp_root: Path) -> str:
    """Compute a clean unified git diff without touching the target repo history."""
    repo = tmp_root / "_diff_helper"
    _force_rmtree(repo)
    _init_git_repo(repo, base_files)
    for rel, content in updated_files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-N", "."], cwd=repo, check=True, capture_output=True)
    diff = subprocess.run(
        ["git", "diff"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout
    _force_rmtree(repo)
    return diff


def build_toy_calc(root: Path) -> ToyRepoBundle:
    """Build deterministic toy_calc repository with hidden test_patch and reference_patch."""
    repo_dir = root / "toy_calc"
    base_files = {
        "pyproject.toml": "[project]\nname = 'toy-calc'\nversion = '0.1.0'\n",
        "CLAUDE.md": "Old repo instruction file that must be scrubbed.\n",
        ".cursorrules": "Legacy rule that must be scrubbed.\n",
        "src/calc/__init__.py": (
            "from calc.arithmetic import apply_discount, safe_divide\n\n"
            "__all__ = ['apply_discount', 'safe_divide']\n"
        ),
        "src/calc/arithmetic.py": (
            "def safe_divide(numerator: float, denominator: float) -> float:\n"
            "    if denominator == 0:\n"
            "        raise ValueError('denominator must be non-zero')\n"
            "    return numerator / denominator\n\n"
            "def apply_discount(amount: float, percent: float) -> float:\n"
            "    if percent < 0:\n"
            "        raise ValueError('percent must be non-negative')\n"
            "    return round(amount * (1.0 - percent / 100.0), 2)\n"
        ),
        "tests/conftest.py": (
            "import sys\nfrom pathlib import Path\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n"
        ),
        "tests/test_arithmetic.py": (
            "import pytest\nfrom calc.arithmetic import apply_discount, safe_divide\n\n"
            "def test_safe_divide_basic() -> None:\n"
            "    assert safe_divide(10.0, 2.0) == 5.0\n\n"
            "def test_safe_divide_zero() -> None:\n"
            "    with pytest.raises(ValueError):\n"
            "        safe_divide(1.0, 0.0)\n\n"
            "def test_apply_discount_basic() -> None:\n"
            "    assert apply_discount(100.0, 15.0) == 85.0\n"
        ),
    }
    base_sha = _init_git_repo(repo_dir, base_files)

    fixed_files = dict(base_files)
    fixed_files["src/calc/arithmetic.py"] = (
        "def safe_divide(numerator: float, denominator: float) -> float:\n"
        "    if denominator == 0:\n"
        "        raise ValueError('denominator must be non-zero')\n"
        "    return numerator / denominator\n\n"
        "def apply_discount(amount: float, percent: float) -> float:\n"
        "    if percent < 0 or percent > 100:\n"
        "        raise ValueError('percent must be between 0 and 100')\n"
        "    if amount < 0:\n"
        "        raise ValueError('amount must be non-negative')\n"
        "    return round(amount * (1.0 - percent / 100.0), 2)\n"
    )
    ref_patch = _diff_between(base_files, fixed_files, root)

    test_files = dict(base_files)
    test_files["tests/test_arithmetic.py"] = (
        base_files["tests/test_arithmetic.py"]
        + "\ndef test_apply_discount_rejects_over_100() -> None:\n"
        + "    with pytest.raises(ValueError):\n"
        + "        apply_discount(50.0, 120.0)\n\n"
        + "def test_apply_discount_rejects_negative_amount() -> None:\n"
        + "    with pytest.raises(ValueError):\n"
        + "        apply_discount(-10.0, 10.0)\n"
    )
    test_patch = _diff_between(base_files, test_files, root)

    task = TaskCase(
        id="fixture__toy_calc-101",
        input=build_task_prompt(
            "Issue #101: `apply_discount` accepts discount percentages above 100% and "
            "negative amounts, returning negative totals instead of raising ValueError."
        ),
        targets=TaskTargets(
            reference_patch=ref_patch,
            test_patch=test_patch,
            fail_to_pass=[
                "tests/test_arithmetic.py::test_apply_discount_rejects_over_100",
                "tests/test_arithmetic.py::test_apply_discount_rejects_negative_amount",
            ],
            pass_to_pass=[
                "tests/test_arithmetic.py::test_safe_divide_basic",
                "tests/test_arithmetic.py::test_safe_divide_zero",
                "tests/test_arithmetic.py::test_apply_discount_basic",
            ],
        ),
        metadata=TaskMetadata(
            split="fixture",
            suite_kind="agent",
            stratum="fixture",
            repo="fixture/toy_calc",
            base_commit=base_sha,
            issue_created_at="2026-09-01T10:00:00Z",
            pr_merged_at="2026-09-02T12:00:00Z",
            cutoff_verified_after="2026-05-01",
            docker_image="local/fixture:toy_calc",
            scope_manifest=["src/calc/**", "tests/test_arithmetic.py"],
            hidden_tests_absent_verified=True,
            difficulty="easy",
            audit_notes="Deterministic offline fixture repo for 4-arm replay validation.",
            canary="KRAMAK-BENCH-FIXTURE-CANARY",
        ),
    )
    return ToyRepoBundle(task=task, repo_dir=repo_dir, initial_contents=base_files)


def build_toy_parser(root: Path) -> ToyRepoBundle:
    """Build deterministic toy_parser repository with hidden test_patch and reference_patch."""
    repo_dir = root / "toy_parser"
    base_files = {
        "pyproject.toml": "[project]\nname = 'toy-parser'\nversion = '0.1.0'\n",
        "AGENTS.md": "Legacy AGENTS file that must be scrubbed.\n",
        "src/parser/__init__.py": (
            "from parser.kv import parse_kv_line\n\n__all__ = ['parse_kv_line']\n"
        ),
        "src/parser/kv.py": (
            "def parse_kv_line(line: str) -> dict[str, str]:\n"
            "    result: dict[str, str] = {}\n"
            "    for token in line.strip().split():\n"
            "        if '=' not in token:\n"
            "            raise ValueError(f'Invalid token: {token}')\n"
            "        key, value = token.split('=', 1)\n"
            "        result[key] = value\n"
            "    return result\n"
        ),
        "tests/conftest.py": (
            "import sys\nfrom pathlib import Path\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n"
        ),
        "tests/test_kv.py": (
            "import pytest\nfrom parser.kv import parse_kv_line\n\n"
            "def test_parse_simple() -> None:\n"
            "    assert parse_kv_line('env=prod region=ap') == {'env': 'prod', 'region': 'ap'}\n\n"
            "def test_parse_invalid_raises() -> None:\n"
            "    with pytest.raises(ValueError):\n"
            "        parse_kv_line('broken')\n"
        ),
    }
    base_sha = _init_git_repo(repo_dir, base_files)

    fixed_files = dict(base_files)
    fixed_files["src/parser/kv.py"] = (
        "import shlex\n\n"
        "def parse_kv_line(line: str) -> dict[str, str]:\n"
        "    result: dict[str, str] = {}\n"
        "    for token in shlex.split(line.strip()):\n"
        "        if '=' not in token:\n"
        "            raise ValueError(f'Invalid token: {token}')\n"
        "        key, value = token.split('=', 1)\n"
        "        result[key] = value\n"
        "    return result\n"
    )
    ref_patch = _diff_between(base_files, fixed_files, root)

    test_files = dict(base_files)
    test_files["tests/test_kv.py"] = (
        base_files["tests/test_kv.py"]
        + "\ndef test_parse_quoted_whitespace() -> None:\n"
        + "    assert parse_kv_line('msg=\"hello world\" count=2') == "
        + "{'msg': 'hello world', 'count': '2'}\n"
    )
    test_patch = _diff_between(base_files, test_files, root)

    task = TaskCase(
        id="fixture__toy_parser-202",
        input=build_task_prompt(
            "Issue #202: `parse_kv_line` splits quoted values containing spaces, "
            'corrupting keys like msg="hello world".'
        ),
        targets=TaskTargets(
            reference_patch=ref_patch,
            test_patch=test_patch,
            fail_to_pass=["tests/test_kv.py::test_parse_quoted_whitespace"],
            pass_to_pass=[
                "tests/test_kv.py::test_parse_simple",
                "tests/test_kv.py::test_parse_invalid_raises",
            ],
        ),
        metadata=TaskMetadata(
            split="fixture",
            suite_kind="agent",
            stratum="fixture",
            repo="fixture/toy_parser",
            base_commit=base_sha,
            issue_created_at="2026-09-05T10:00:00Z",
            pr_merged_at="2026-09-06T12:00:00Z",
            cutoff_verified_after="2026-05-01",
            docker_image="local/fixture:toy_parser",
            scope_manifest=["src/parser/**", "tests/test_kv.py"],
            hidden_tests_absent_verified=True,
            difficulty="easy",
            audit_notes="Deterministic offline fixture repo for 4-arm replay validation.",
            canary="KRAMAK-BENCH-FIXTURE-CANARY",
        ),
    )
    return ToyRepoBundle(task=task, repo_dir=repo_dir, initial_contents=base_files)


def write_fixture_tasks_jsonl(out_path: Path, scratch_root: Path) -> list[ToyRepoBundle]:
    """Generate both toy repos in scratch_root and write C2 fixture JSONL."""
    calc = build_toy_calc(scratch_root)
    parser = build_toy_parser(scratch_root)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        "\n".join(json.dumps(b.task.model_dump()) for b in (calc, parser)) + "\n",
        encoding="utf-8",
    )
    return [calc, parser]
