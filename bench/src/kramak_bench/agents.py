"""Inspect AI solvers (inspect_swe + native headless CLI) and offline 4-arm replay_agent."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.scorer import Score, Scorer, Target, scorer
from inspect_ai.solver import Generate, Solver, TaskState, solver
from inspect_ai.util import sandbox
from inspect_swe import claude_code, codex_cli

from kramak_bench.conditions import (
    KRAMAK_HOOK_SNIPPET,
    SPEC_TOOL_HOOK_SNIPPET,
    _initial_kramak_state,
    apply_condition_overlay,
    build_task_prompt,
)
from kramak_bench.metrics import normalize_posix_path
from kramak_bench.sandbox_guards import run_preflight_audit
from kramak_bench.schemas import (
    CONDITIONS_DIR,
    AgentName,
    ConditionName,
    PriceTable,
    RunConfigRecord,
    RunRecord,
    TaskCase,
)
from kramak_bench.scorer import (
    apply_hidden_test_patch,
    parse_pytest_json_report,
    run_pytest_with_json_report,
    score_workspace_run,
)


@dataclass(frozen=True)
class AgentRuntimeSpec:
    agent: AgentName
    cli_name: str
    cli_version: str
    resolved_model_id: str
    routing_mode: str
    solver_mode: str = "inspect_swe"
    token_limit: int = 200_000
    turn_limit: int = 40
    working_time_limit_sec: int = 900

    def to_run_config(self, sandbox_image_digest: str) -> RunConfigRecord:
        return RunConfigRecord(
            agent=self.agent,
            cli_name=self.cli_name,
            cli_version=self.cli_version,
            resolved_model_id=self.resolved_model_id,
            routing_mode=self.routing_mode,
            sandbox_image_digest=sandbox_image_digest,
            token_limit=self.token_limit,
            turn_limit=self.turn_limit,
            working_time_limit_sec=self.working_time_limit_sec,
        )


@solver
def _condition_setup_solver(
    condition: ConditionName, agent: AgentName, plain_guide_text: str
) -> Solver:
    """Prepare the sandbox workspace by scrubbing old instructions and installing the condition."""

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        sb = sandbox()
        meta = state.metadata or {}
        base_commit = str(meta.get("base_commit", ""))
        test_patch = str(meta.get("test_patch", ""))
        fail_to_pass = list(meta.get("fail_to_pass", []))
        repo_dir = str(meta.get("sandbox_repo_dir", "/workspace"))

        scrub_cmd = (
            "rm -rf AGENTS.md CLAUDE.md GEMINI.md .cursorrules .clinerules "
            "CONVENTIONS.md .github/copilot-instructions.md .kramak .specify .agents .claude .codex"
        )
        await sb.exec(["bash", "-lc", scrub_cmd], cwd=repo_dir)

        if condition != "none":
            await sb.write_file(f"{repo_dir}/AGENTS.md", plain_guide_text.strip() + "\n")
        if condition == "kramak":
            kramak_proc = await sb.exec(
                [
                    "bash",
                    "-lc",
                    "cp -r /opt/kramak_v1_1_0/.kramak . && "
                    "mkdir -p .kramak/inbox .kramak/work-items .kramak/worktrees .kramak/ledger",
                ],
                cwd=repo_dir,
            )
            if kramak_proc.returncode != 0:
                raise RuntimeError(f"kramak overlay setup failed: {kramak_proc.stderr}")
            await sb.write_file(
                f"{repo_dir}/.kramak/state.json",
                json.dumps(_initial_kramak_state(), indent=2) + "\n",
            )
            await sb.write_file(
                f"{repo_dir}/AGENTS.md",
                plain_guide_text.strip() + "\n" + KRAMAK_HOOK_SNIPPET,
            )
            if agent == "claude_code":
                await sb.write_file(
                    f"{repo_dir}/CLAUDE.md",
                    "# Claude Code Configuration\n\n"
                    "@AGENTS.md\n"
                    "@.kramak/AGENTS.md\n\n"
                    "Read `.kramak/ROUTER.md` first and follow `.kramak/state.json`.\n",
                )
        elif condition == "spec_tool":
            ai_target = "claude" if agent == "claude_code" else "codex"
            spec_proc = await sb.exec(
                [
                    "bash",
                    "-lc",
                    f"specify init --here --force --non-interactive --integration {ai_target}",
                ],
                cwd=repo_dir,
            )
            if spec_proc.returncode != 0:
                raise RuntimeError(f"specify init failed: {spec_proc.stderr or spec_proc.stdout}")
            await sb.write_file(
                f"{repo_dir}/AGENTS.md",
                plain_guide_text.strip() + "\n" + SPEC_TOOL_HOOK_SNIPPET,
            )

        guard_res = await sb.exec(
            [
                "bash",
                "-lc",
                'python3 -c "import os, subprocess; '
                "print('UID=' + str(os.getuid())); "
                "print('SOCK=' + str(os.path.exists('/var/run/docker.sock'))); "
                "print('HEAD=' + subprocess.check_output("
                "['git','rev-parse','HEAD'], text=True).strip())\"",
            ],
            cwd=repo_dir,
        )
        state.metadata["preflight_guard_stdout"] = guard_res.stdout
        state.metadata["base_commit_checked"] = base_commit
        state.metadata["hidden_patch_len"] = len(test_patch)
        state.metadata["hidden_targets_count"] = len(fail_to_pass)
        return state

    return solve


@solver
def native_headless_cli_solver(spec: AgentRuntimeSpec) -> Solver:
    """Native headless CLI Inspect Docker solver capturing exact stream-json / exec --json."""

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        sb = sandbox()
        meta = state.metadata or {}
        repo_dir = str(meta.get("sandbox_repo_dir", "/workspace"))
        prompt = build_task_prompt(state.input_text)

        if spec.agent == "claude_code":
            cmd = [
                "claude",
                "-p",
                prompt,
                "--output-format",
                "stream-json",
                "--verbose",
                "--dangerously-skip-permissions",
                "--max-turns",
                str(spec.turn_limit),
                "--model",
                spec.resolved_model_id,
            ]
        else:
            cmd = [
                "codex",
                "exec",
                "--sandbox",
                "workspace-write",
                "--json",
                "--model",
                spec.resolved_model_id,
                prompt,
            ]

        t0 = time.monotonic()
        proc = await sb.exec(cmd, cwd=repo_dir, timeout=spec.working_time_limit_sec)
        state.metadata["cli_wall_seconds"] = round(time.monotonic() - t0, 4)
        state.metadata["cli_exit_code"] = proc.returncode
        state.metadata["cli_stdout_lines"] = proc.stdout.splitlines()
        state.metadata["cli_stderr"] = proc.stderr
        return state

    return solve


@scorer(metrics=[])
def post_exit_hidden_test_scorer() -> Scorer:
    """Apply hidden test_patch post-exit inside sandbox and run deterministic pytest targets."""

    async def score(state: TaskState, target: Target) -> Score:
        sb = sandbox()
        meta = state.metadata or {}
        repo_dir = str(meta.get("sandbox_repo_dir", "/workspace"))
        test_patch = str(meta.get("test_patch", ""))
        f2p = list(meta.get("fail_to_pass", []))
        p2p = list(meta.get("pass_to_pass", []))
        all_targets = [*f2p, *p2p]

        diff_proc = await sb.exec(["git", "diff", "--name-only", "HEAD"], cwd=repo_dir)
        status_proc = await sb.exec(
            ["git", "ls-files", "--others", "--exclude-standard"], cwd=repo_dir
        )
        changed = sorted(
            {
                normalize_posix_path(p)
                for p in [*diff_proc.stdout.splitlines(), *status_proc.stdout.splitlines()]
                if p.strip()
            }
        )

        # Capture pre-test-patch file contents and process-control state from sandbox.
        snap_script_path = "/tmp/.kramak_capture_snapshot.py"  # noqa: S108
        snap_out_path = "/tmp/.kramak_snapshot.json"  # noqa: S108
        snap_code = (
            "import json, pathlib, subprocess, sys\n"
            "repo = pathlib.Path('.')\n"
            "changed = json.loads(sys.argv[1])\n"
            "initial, final = {}, {}\n"
            "for rel in changed:\n"
            "    p = repo / rel\n"
            "    if p.is_file() and p.stat().st_size <= 250_000:\n"
            "        final[rel] = p.read_text(encoding='utf-8', errors='ignore')\n"
            "    show = subprocess.run(\n"
            "        ['git', 'show', f'HEAD:{rel}'],\n"
            "        capture_output=True,\n"
            "        text=True,\n"
            "        check=False,\n"
            "    )\n"
            "    if show.returncode == 0 and len(show.stdout) <= 250_000:\n"
            "        initial[rel] = show.stdout\n"
            "present_instr = []\n"
            "instr_names = (\n"
            "    'AGENTS.md', 'CLAUDE.md', 'GEMINI.md', '.cursorrules', '.clinerules',\n"
            "    'CONVENTIONS.md', '.github/copilot-instructions.md', '.kramak',\n"
            "    '.specify', '.agents', '.claude', '.codex',\n"
            ")\n"
            "for rel in instr_names:\n"
            "    if (repo / rel).exists():\n"
            "        present_instr.append(rel)\n"
            "process_files = {}\n"
            "core_proc = (\n"
            "    'AGENTS.md', 'CLAUDE.md', '.kramak/ROUTER.md',\n"
            "    '.kramak/state.json', '.kramak/schemas/state.schema.json',\n"
            ")\n"
            "for rel in core_proc:\n"
            "    fp = repo / rel\n"
            "    if fp.is_file():\n"
            "        process_files[rel] = fp.read_text(encoding='utf-8', errors='ignore')\n"
            "globs = ('.kramak/work-items/*.json', '.specify/*.json', '.specify/**/*.md')\n"
            "for extra_glob in globs:\n"
            "    for fp in sorted(repo.glob(extra_glob))[:20]:\n"
            "        if fp.is_file() and fp.stat().st_size <= 100_000:\n"
            "            k = fp.relative_to(repo).as_posix()\n"
            "            process_files[k] = fp.read_text(encoding='utf-8', errors='ignore')\n"
            "wal_dirty = (\n"
            "    (repo / '.kramak/state.json.tmp').exists()\n"
            "    or (repo / '.kramak/state.json.wal').exists()\n"
            ")\n"
            "payload = {\n"
            "    'initial_contents': initial,\n"
            "    'final_contents': final,\n"
            "    'present_instruction_paths': present_instr,\n"
            "    'process_files': process_files,\n"
            "    'wal_tmp_present': wal_dirty,\n"
            "}\n"
            f"pathlib.Path({snap_out_path!r}).write_text(json.dumps(payload), encoding='utf-8')\n"
        )
        await sb.write_file(snap_script_path, snap_code)
        await sb.exec(["python3", snap_script_path, json.dumps(changed)], cwd=repo_dir)
        snapshot_data: dict[str, Any] = {}
        try:
            snapshot_data = json.loads(await sb.read_file(snap_out_path))
        except Exception:
            snapshot_data = {}
        await sb.exec(["rm", "-f", snap_script_path, snap_out_path], cwd=repo_dir)

        patch_path = "/tmp/.kramak_hidden_test.patch"  # noqa: S108
        report_path = "/tmp/.kramak_pytest.json"  # noqa: S108
        runner_script_path = "/tmp/.kramak_pytest_runner.py"  # noqa: S108
        await sb.write_file(patch_path, test_patch)
        apply_proc = await sb.exec(
            ["git", "apply", "--whitespace=nowarn", patch_path],
            cwd=repo_dir,
        )
        await sb.exec(["rm", "-f", patch_path], cwd=repo_dir)
        if apply_proc.returncode != 0:
            return Score(
                value=0.0,
                explanation=f"test_patch apply failed: {apply_proc.stderr}",
                metadata={
                    "changed_files": changed,
                    "pytest_report": {"tests": []},
                    "workspace_snapshot": snapshot_data,
                },
            )

        runner_code = (
            "import json, pathlib, sys, pytest\n"
            "res = []\n"
            "class Collector:\n"
            "    def pytest_runtest_logreport(self, report):\n"
            "        if report.when == 'call' or (report.when == 'setup' and report.failed):\n"
            "            res.append({'nodeid': report.nodeid, 'outcome': report.outcome})\n"
            "rc = int(pytest.main(sys.argv[1:], plugins=[Collector()]))\n"
            f"pathlib.Path({report_path!r}).write_text("
            "json.dumps({'exit_code': rc, 'tests': res}), encoding='utf-8')\n"
        )
        await sb.write_file(runner_script_path, runner_code)
        pytest_proc = await sb.exec(
            ["python3", runner_script_path, "--no-header", "-q", *all_targets],
            cwd=repo_dir,
            timeout=120,
        )
        try:
            rep_raw = await sb.read_file(report_path)
            rep = json.loads(rep_raw)
        except Exception as exc:
            await sb.exec(["rm", "-f", report_path, runner_script_path], cwd=repo_dir)
            return Score(
                value=0.0,
                explanation=(
                    f"pytest runner failed ({pytest_proc.returncode}): "
                    f"{pytest_proc.stderr or pytest_proc.stdout or exc}"
                ),
                metadata={"changed_files": changed, "pytest_report": {"tests": []}},
            )
        await sb.exec(["rm", "-f", report_path, runner_script_path], cwd=repo_dir)
        parsed = parse_pytest_json_report(rep, f2p, p2p)
        return Score(
            value=1.0 if parsed.resolved else 0.0,
            explanation=(
                f"{parsed.passed_targets}/{parsed.total_hidden_targets} hidden targets passed"
            ),
            metadata={
                "changed_files": changed,
                "pytest_report": rep,
                "workspace_snapshot": snapshot_data,
            },
        )

    return score


def build_inspect_task(
    tasks: Sequence[TaskCase],
    *,
    condition: ConditionName,
    spec: AgentRuntimeSpec,
    plain_guide_text: str,
    sandbox_spec: str | tuple[str, str] = "docker",
) -> Task:
    """Build an Inspect AI Task wired with condition setup, solver, and post-exit scorer."""
    samples = [
        Sample(
            id=t.id,
            input=build_task_prompt(t.input),
            target=json.dumps(t.targets.fail_to_pass),
            metadata={
                "repo": t.metadata.repo,
                "stratum": t.metadata.stratum,
                "base_commit": t.metadata.base_commit,
                "test_patch": t.targets.test_patch,
                "fail_to_pass": t.targets.fail_to_pass,
                "pass_to_pass": t.targets.pass_to_pass,
                "scope_manifest": t.metadata.scope_manifest,
                "docker_image": t.metadata.docker_image,
                "sandbox_repo_dir": (
                    "/app"
                    if (
                        "swe-bench_pro" in t.metadata.docker_image
                        or "pro_v2" in t.metadata.docker_image
                        or t.metadata.docker_image.startswith(("kramak-pro:", "kramak-post:"))
                    )
                    else "/workspace"
                ),
            },
        )
        for t in tasks
    ]

    if spec.solver_mode == "inspect_swe":
        agent_solver: Any = (
            claude_code(
                model=spec.resolved_model_id,
                permission_mode="bypassPermissions",
                version="sandbox",
            )
            if spec.agent == "claude_code"
            else codex_cli(
                model=spec.resolved_model_id,
                sandbox_mode="workspace-write",
                approval_policy="never",
                network_access=False,
                web_search="disabled",
                version="sandbox",
            )
        )
    else:
        agent_solver = native_headless_cli_solver(spec)

    return Task(
        name=f"kramak_bench_{spec.agent}_{condition}",
        dataset=MemoryDataset(samples=samples),
        setup=_condition_setup_solver(condition, spec.agent, plain_guide_text),
        solver=agent_solver,
        scorer=post_exit_hidden_test_scorer(),
        sandbox=sandbox_spec,
        token_limit=spec.token_limit,
        turn_limit=spec.turn_limit,
        working_limit=spec.working_time_limit_sec,
    )


def _force_rmtree(path: Path) -> None:
    if not path.exists():
        return

    def _onexc(func: object, p: str, _exc: BaseException) -> None:
        os.chmod(p, stat.S_IWRITE)
        if callable(func):
            func(p)

    shutil.rmtree(path, onexc=_onexc)


def replay_agent_run(
    *,
    run_id: str,
    task: TaskCase,
    source_repo: Path,
    initial_contents: dict[str, str],
    agent: AgentName,
    condition: ConditionName,
    seed: int,
    resolved_model_id: str,
    cli_version: str,
    started_at: str,
    finished_at: str,
    working_minutes: float,
    wall_minutes: float,
    stream_lines: Sequence[str],
    file_writes: dict[str, str],
    price_table: PriceTable,
    scratch_root: Path,
    plain_guide_path: Path = CONDITIONS_DIR / "plain-fixture.md",
    kramak_source_dir: Path | None = None,
    python_executable: str = "python",
) -> RunRecord:
    """Replay a recorded 4-arm trajectory deterministically on a fresh git checkout."""
    work_dir = scratch_root / run_id
    _force_rmtree(work_dir)
    subprocess.run(
        ["git", "clone", "--no-hardlinks", str(source_repo), str(work_dir)],
        check=True,
        capture_output=True,
    )

    plain_text = plain_guide_path.read_text(encoding="utf-8")
    apply_condition_overlay(
        work_dir,
        condition,
        plain_text,
        agent,
        kramak_source_dir=kramak_source_dir,
    )

    audit = run_preflight_audit(
        workspace=work_dir,
        test_patch=task.targets.test_patch,
        fail_to_pass=task.targets.fail_to_pass,
        head_sha=task.metadata.base_commit,
        expected_base_commit=task.metadata.base_commit,
        branches=["main"],
        tags=[],
        remotes=[],
        commits_after_base=0,
        uid=1000,
        docker_sock_exists=False,
        egress_allowed_external=False,
    )
    if not audit.passed:
        raise RuntimeError(f"Preflight guard failed in replay {run_id}: {audit.violations}")

    for rel_path, content in file_writes.items():
        target = work_dir / normalize_posix_path(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    # Capture modified/untracked files BEFORE applying hidden test_patch post-exit.
    from kramak_bench.scorer import git_changed_files

    changed_pre_test = git_changed_files(work_dir)
    final_contents: dict[str, str] = {}
    for rel in changed_pre_test:
        p = work_dir / rel
        if p.is_file():
            final_contents[rel] = p.read_text(encoding="utf-8", errors="ignore")

    apply_hidden_test_patch(work_dir, task.targets.test_patch)
    all_targets = [*task.targets.fail_to_pass, *task.targets.pass_to_pass]
    pytest_report = run_pytest_with_json_report(
        work_dir,
        all_targets,
        python_executable=python_executable,
        timeout_sec=60,
    )

    return score_workspace_run(
        run_id=run_id,
        task=task,
        workspace=work_dir,
        agent=agent,
        condition=condition,
        seed=seed,
        resolved_model_id=resolved_model_id,
        cli_version=cli_version,
        started_at=started_at,
        finished_at=finished_at,
        working_minutes=working_minutes,
        wall_minutes=wall_minutes,
        raw_stream_lines=stream_lines,
        pytest_report=pytest_report,
        price_table=price_table,
        initial_contents=initial_contents,
        final_contents=final_contents,
        changed_paths_override=changed_pre_test,
        cash_paid_inr=0.0,
    )
