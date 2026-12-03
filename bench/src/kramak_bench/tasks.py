"""Leak-free repository bundling, 3/3 determinism validation, and C2 dataset checks."""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from kramak_bench.conditions import scrub_instruction_files
from kramak_bench.sandbox_guards import run_preflight_audit
from kramak_bench.schemas import TASKS_DIR, TaskCase, load_tasks_jsonl
from kramak_bench.scorer import (
    apply_hidden_test_patch,
    parse_pytest_json_report,
    run_pytest_with_json_report,
)


@dataclass(frozen=True)
class TaskValidationResult:
    task_id: str
    passed: bool
    base_failed_as_expected: bool
    ref_passes_3_of_3: bool
    max_duration_sec: float
    hidden_tests_absent: bool
    errors: list[str]


def create_leak_free_repo_bundle(
    source_repo: Path,
    base_commit: str,
    dest_dir: Path,
) -> str:
    """Clone base_commit into dest_dir and purge newer git history, tags, and remotes."""
    if dest_dir.exists():
        raise FileExistsError(f"Destination directory already exists: {dest_dir}")

    subprocess.run(
        ["git", "clone", "--no-hardlinks", str(source_repo), str(dest_dir)],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "checkout", "--force", base_commit],
        cwd=dest_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    # Create a single-commit orphan history at base_commit snapshot so zero future commits,
    # branches, tags, remotes, or packfile entries remain reachable inside containers.
    subprocess.run(
        ["git", "checkout", "--orphan", "__kramak_clean_base__"],
        cwd=dest_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    scrub_instruction_files(dest_dir)
    subprocess.run(
        ["git", "add", "-A"],
        cwd=dest_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Kramak Bench",
            "-c",
            "user.email=bench@kramak.local",
            "commit",
            "-m",
            f"base snapshot ({base_commit[:12]})",
        ],
        cwd=dest_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "branch", "-M", "main"], cwd=dest_dir, check=True, capture_output=True, text=True
    )
    for tag_line in subprocess.run(
        ["git", "tag", "-l"], cwd=dest_dir, capture_output=True, text=True, check=True
    ).stdout.splitlines():
        if tag_line.strip():
            subprocess.run(
                ["git", "tag", "-d", tag_line.strip()],
                cwd=dest_dir,
                check=True,
                capture_output=True,
            )
    for remote_line in subprocess.run(
        ["git", "remote"], cwd=dest_dir, capture_output=True, text=True, check=True
    ).stdout.splitlines():
        if remote_line.strip():
            subprocess.run(
                ["git", "remote", "remove", remote_line.strip()],
                cwd=dest_dir,
                check=True,
                capture_output=True,
            )
    subprocess.run(
        ["git", "reflog", "expire", "--expire=now", "--all"],
        cwd=dest_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "gc", "--prune=now", "--aggressive"],
        cwd=dest_dir,
        check=True,
        capture_output=True,
    )
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=dest_dir, capture_output=True, text=True, check=True
    ).stdout.strip()
    return head


def validate_task_determinism(
    task: TaskCase,
    *,
    source_repo: Path,
    scratch_root: Path,
    python_executable: str = "python",
    max_test_seconds: int = 120,
) -> TaskValidationResult:
    """Verify hidden tests absent pre-run, base fails, and ref passes 3/3 (<120s)."""
    errors: list[str] = []
    bundle_dir = scratch_root / f"{task.id}_bundle"
    head = create_leak_free_repo_bundle(source_repo, task.metadata.base_commit, bundle_dir)

    audit = run_preflight_audit(
        workspace=bundle_dir,
        test_patch=task.targets.test_patch,
        fail_to_pass=task.targets.fail_to_pass,
        head_sha=head,
        expected_base_commit=head,
        branches=["main"],
        tags=[],
        remotes=[],
        commits_after_base=0,
        uid=1000,
        docker_sock_exists=False,
        egress_allowed_external=False,
    )
    if not audit.passed:
        errors.extend(audit.violations)

    # Apply hidden tests onto base commit and verify fail_to_pass fails and pass_to_pass passes.
    apply_hidden_test_patch(bundle_dir, task.targets.test_patch)
    all_targets = [*task.targets.fail_to_pass, *task.targets.pass_to_pass]
    base_report = run_pytest_with_json_report(
        bundle_dir, all_targets, python_executable=python_executable, timeout_sec=max_test_seconds
    )
    base_score = parse_pytest_json_report(
        base_report, task.targets.fail_to_pass, task.targets.pass_to_pass
    )
    base_failed = base_score.fail_to_pass_passed < len(task.targets.fail_to_pass)
    if not base_failed:
        errors.append("Base commit unexpectedly passed all fail_to_pass targets.")
    if base_score.regression_count > 0:
        errors.append(f"Base commit failed {base_score.regression_count} pass_to_pass targets.")

    # Apply reference_patch and run 3/3 consecutive checks under max_test_seconds.
    apply_hidden_test_patch(bundle_dir, task.targets.reference_patch)
    durations: list[float] = []
    pass_count = 0
    for _ in range(3):
        t0 = time.monotonic()
        rep = run_pytest_with_json_report(
            bundle_dir,
            all_targets,
            python_executable=python_executable,
            timeout_sec=max_test_seconds,
        )
        dt = time.monotonic() - t0
        durations.append(dt)
        score = parse_pytest_json_report(rep, task.targets.fail_to_pass, task.targets.pass_to_pass)
        if score.resolved and dt <= max_test_seconds:
            pass_count += 1
        else:
            errors.append(
                f"Reference patch run failed or exceeded {max_test_seconds}s: "
                f"resolved={score.resolved}, dt={dt:.2f}s"
            )

    return TaskValidationResult(
        task_id=task.id,
        passed=not errors and audit.passed and base_failed and pass_count == 3,
        base_failed_as_expected=base_failed,
        ref_passes_3_of_3=(pass_count == 3),
        max_duration_sec=round(max(durations, default=0.0), 3),
        hidden_tests_absent=audit.passed,
        errors=errors,
    )


@dataclass(frozen=True)
class DockerTaskValidationResult:
    task_id: str
    docker_image: str
    passed: bool
    base_failed_as_expected: bool
    ref_passes_3_of_3: bool
    hidden_tests_absent: bool
    run_durations_sec: list[float]
    errors: list[str]


def _resolve_docker_bin() -> str:
    import shutil

    found = shutil.which("docker")
    if found:
        return found
    win_default = Path(r"C:\Program Files\Docker\Docker\resources\bin\docker.exe")
    if win_default.is_file():
        return str(win_default)
    raise FileNotFoundError("Docker binary not found in PATH or Docker Desktop default directory.")


def validate_task_in_docker(
    task: TaskCase,
    *,
    repo_dir_in_container: str = "/app",
    max_test_seconds: int = 120,
    docker_bin: str | None = None,
) -> DockerTaskValidationResult:
    """Validate hidden-test absence, base failure, and 3/3 <120s pytest passes inside Docker."""
    import contextlib
    import json
    import shlex
    import subprocess
    import tempfile
    import time

    docker_exe = docker_bin or _resolve_docker_bin()
    errors: list[str] = []
    run_durations: list[float] = []
    f2p = list(task.targets.fail_to_pass)
    p2p = list(task.targets.pass_to_pass)
    all_targets = [*f2p, *p2p]

    if not f2p:
        return DockerTaskValidationResult(
            task_id=task.id,
            docker_image=task.metadata.docker_image,
            passed=False,
            base_failed_as_expected=False,
            ref_passes_3_of_3=False,
            hidden_tests_absent=False,
            run_durations_sec=[],
            errors=["Task has no fail_to_pass targets."],
        )

    with tempfile.TemporaryDirectory(prefix="kramak_docker_val_") as td_str:
        td = Path(td_str)
        work_out = td / "out"
        work_out.mkdir()
        (td / "test.patch").write_text(task.targets.test_patch, encoding="utf-8", newline="\n")
        (td / "ref.patch").write_text(task.targets.reference_patch, encoding="utf-8", newline="\n")
        runner_py = (
            "import json, os, pathlib, sys, pytest\n"
            "res = []\n"
            "class Collector:\n"
            "    def pytest_runtest_logreport(self, report):\n"
            "        if report.when == 'call' or (report.when == 'setup' and report.failed):\n"
            "            res.append({'nodeid': report.nodeid, 'outcome': report.outcome})\n"
            "rc = int(pytest.main(sys.argv[1:], plugins=[Collector()]))\n"
            "pathlib.Path(os.environ['KRAMAK_REPORT']).write_text("
            "json.dumps({'exit_code': rc, 'tests': res}), encoding='utf-8')\n"
        )
        (td / "runner.py").write_text(runner_py, encoding="utf-8", newline="\n")
        quoted_targets = " ".join(shlex.quote(t) for t in all_targets)
        quoted_f2p = " ".join(shlex.quote(t) for t in f2p)
        timeout_s = max_test_seconds
        script = f"""set -e
cd {shlex.quote(repo_dir_in_container)}
echo "HEAD=$(git rev-parse HEAD)"
echo "TAGS=$(git tag | wc -l)"
echo "REMOTES=$(git remote | wc -l)"
if git apply --check --reverse /patches/test.patch >/dev/null 2>&1; then
  echo "HIDDEN_ALREADY_APPLIED=1"
  exit 10
fi
echo "HIDDEN_ALREADY_APPLIED=0"
git apply --whitespace=nowarn /patches/test.patch
KRAMAK_REPORT=/work/base.json timeout -k 10s {timeout_s} \\
  python3 /patches/runner.py --no-header -q {quoted_f2p} || true
git apply --whitespace=nowarn /patches/ref.patch
for i in 1 2 3; do
  t0=$(python3 -c 'import time; print(time.monotonic())')
  KRAMAK_REPORT=/work/ref_$i.json timeout -k 10s {timeout_s} \\
    python3 /patches/runner.py --no-header -q {quoted_targets}
  t1=$(python3 -c 'import time; print(time.monotonic())')
  python3 -c "print('DURATION_' + '$i' + '=' + str(round(float('$t1') - float('$t0'), 4)))"
done
"""
        (td / "run.sh").write_text(script, encoding="utf-8", newline="\n")
        t_start = time.monotonic()
        try:
            proc = subprocess.run(
                [
                    docker_exe,
                    "run",
                    "--rm",
                    "-v",
                    f"{td}:/patches:ro",
                    "-v",
                    f"{work_out}:/work:rw",
                    "--entrypoint",
                    "bash",
                    task.metadata.docker_image,
                    "/patches/run.sh",
                ],
                capture_output=True,
                text=True,
                timeout=max(180, max_test_seconds * 4 + 60),
                check=False,
            )
        except subprocess.TimeoutExpired:
            return DockerTaskValidationResult(
                task_id=task.id,
                docker_image=task.metadata.docker_image,
                passed=False,
                base_failed_as_expected=False,
                ref_passes_3_of_3=False,
                hidden_tests_absent=False,
                run_durations_sec=[],
                errors=[f"Container pytest execution exceeded timeout budget ({timeout_s}s/pass)."],
            )
        _ = t_start

        from kramak_bench.scorer import parse_pytest_json_report

        hidden_absent = "HIDDEN_ALREADY_APPLIED=0" in proc.stdout
        if not hidden_absent:
            errors.append("Hidden test_patch appears already applied or git apply --check failed.")

        base_failed = False
        base_file = work_out / "base.json"
        if base_file.is_file():
            base_rep = json.loads(base_file.read_text(encoding="utf-8"))
            base_parsed = parse_pytest_json_report(base_rep, f2p, [])
            base_failed = not base_parsed.resolved
            if not base_failed:
                errors.append("Base commit unexpectedly passed all fail_to_pass targets.")
        else:
            errors.append("Missing base pytest JSON report.")

        ref_ok_all = proc.returncode == 0
        for i in (1, 2, 3):
            ref_file = work_out / f"ref_{i}.json"
            if not ref_file.is_file():
                ref_ok_all = False
                errors.append(f"Missing ref pytest JSON report {i}/3.")
                continue
            rep = json.loads(ref_file.read_text(encoding="utf-8"))
            parsed = parse_pytest_json_report(rep, f2p, p2p)
            if not parsed.resolved:
                ref_ok_all = False
                errors.append(
                    f"Reference patch failed pass {i}/3: "
                    f"{parsed.passed_targets}/{parsed.total_hidden_targets} "
                    f"(missing={parsed.missing_targets})"
                )
        for line in proc.stdout.splitlines():
            if line.startswith("DURATION_"):
                _, _, val = line.partition("=")
                with contextlib.suppress(ValueError):
                    run_durations.append(float(val))
        if proc.returncode != 0 and proc.stderr.strip():
            errors.append(proc.stderr.strip()[-400:])

    passed = hidden_absent and base_failed and ref_ok_all and len(run_durations) == 3
    return DockerTaskValidationResult(
        task_id=task.id,
        docker_image=task.metadata.docker_image,
        passed=passed,
        base_failed_as_expected=base_failed,
        ref_passes_3_of_3=ref_ok_all and len(run_durations) == 3,
        hidden_tests_absent=hidden_absent,
        run_durations_sec=run_durations,
        errors=errors,
    )


def pro_v2_overlay_tag(base_image: str) -> str:
    """Return deterministic local Docker tag for an overlaid SWE-bench Pro V2 image."""
    import hashlib

    digest = hashlib.sha256(base_image.encode("utf-8")).hexdigest()[:12]
    return f"kramak-pro:{digest}"


def build_pro_v2_overlay_image(
    base_image: str,
    *,
    tools_image: str = "kramak-bench:tools",
    docker_bin: str | None = None,
) -> str:
    """Build lightweight overlay image with Node 25, agent CLIs, and Spec Kit."""
    import subprocess

    from kramak_bench.schemas import BENCH_ROOT

    docker_exe = docker_bin or _resolve_docker_bin()
    tag = pro_v2_overlay_tag(base_image)
    inspect = subprocess.run(
        [docker_exe, "image", "inspect", tag],
        capture_output=True,
        text=True,
        check=False,
    )
    if inspect.returncode == 0:
        return tag

    tools_check = subprocess.run(
        [docker_exe, "image", "inspect", tools_image],
        capture_output=True,
        text=True,
        check=False,
    )
    if tools_check.returncode != 0:
        subprocess.run(
            [
                docker_exe,
                "build",
                "-f",
                str(BENCH_ROOT / "docker" / "Dockerfile.tools"),
                "-t",
                tools_image,
                str(BENCH_ROOT),
            ],
            check=True,
        )

    subprocess.run(
        [
            docker_exe,
            "build",
            "-f",
            str(BENCH_ROOT / "docker" / "Dockerfile.pro_v2_overlay"),
            "--build-arg",
            f"BASE_IMAGE={base_image}",
            "--build-arg",
            f"TOOLS_IMAGE={tools_image}",
            "-t",
            tag,
            str(BENCH_ROOT),
        ],
        check=True,
    )
    return tag


def post_cutoff_env_tag(repo: str) -> str:
    """Return local cached Python 3.14 environment image tag for a repository."""
    slug = repo.split("/")[-1].lower()
    return f"kramak-env:{slug}-314"


def ensure_post_cutoff_env_image(
    repo: str,
    *,
    docker_bin: str | None = None,
) -> str:
    """Build cached Python 3.14 dependency environment image for post-cutoff tasks."""
    import subprocess

    from kramak_bench.schemas import BENCH_ROOT

    docker_exe = docker_bin or _resolve_docker_bin()
    slug = repo.split("/")[-1].lower()
    tag = post_cutoff_env_tag(repo)
    insp = subprocess.run(
        [docker_exe, "image", "inspect", tag],
        capture_output=True,
        check=False,
    )
    if insp.returncode == 0:
        return tag

    base_check = subprocess.run(
        [docker_exe, "image", "inspect", "kramak-bench:base"],
        capture_output=True,
        check=False,
    )
    if base_check.returncode != 0:
        subprocess.run(
            [
                docker_exe,
                "build",
                "-f",
                str(BENCH_ROOT / "docker" / "Dockerfile.base"),
                "-t",
                "kramak-bench:base",
                str(BENCH_ROOT),
            ],
            check=True,
        )

    dockerfile = BENCH_ROOT / "docker" / f"Dockerfile.env_{slug}_314"
    if not dockerfile.is_file():
        raise FileNotFoundError(f"Missing post-cutoff env Dockerfile for {repo}: {dockerfile}")
    subprocess.run(
        [docker_exe, "build", "-f", str(dockerfile), "-t", tag, str(BENCH_ROOT)],
        check=True,
    )
    return tag


def build_post_cutoff_task_image(
    task: TaskCase,
    *,
    env_base_image: str | None = None,
    docker_bin: str | None = None,
) -> str:
    """Build isolated Python 3.14 snapshot image at exact task base_commit."""
    import hashlib
    import shlex
    import subprocess
    import tempfile

    docker_exe = docker_bin or _resolve_docker_bin()
    digest = hashlib.sha256(f"{task.id}:{task.metadata.base_commit}:314".encode()).hexdigest()[:12]
    tag = f"kramak-post:{digest}"
    inspect = subprocess.run(
        [docker_exe, "image", "inspect", tag],
        capture_output=True,
        text=True,
        check=False,
    )
    if inspect.returncode == 0:
        return tag

    env_img = env_base_image or ensure_post_cutoff_env_image(
        task.metadata.repo, docker_bin=docker_exe
    )
    repo_url = f"https://github.com/{task.metadata.repo}.git"
    base_sha = task.metadata.base_commit
    slug = task.metadata.repo.split("/")[-1].lower()
    if slug == "ansible":
        post_setup = "uv pip install --system --no-deps -e /app"
    elif slug == "openlibrary":
        post_setup = (
            "git -C /app submodule update --init --depth 1 "
            "&& rm -rf /app/vendor/*/.git "
            "&& uv pip install --system -r /app/requirements_test.txt "
            "&& make -C /app i18n"
        )
    else:
        post_setup = "true"

    dockerfile_text = f"""FROM {env_img}
USER root
WORKDIR /
RUN rm -rf /app && mkdir -p /app && cd /app \\
    && git init -b main \\
    && git remote add origin {shlex.quote(repo_url)} \\
    && git fetch --depth 1 origin {shlex.quote(base_sha)} \\
    && git checkout -B main FETCH_HEAD \\
    && {post_setup} \\
    && git remote remove origin \\
    && git reflog expire --expire=now --all \\
    && git gc --prune=now \\
    && chown -R 1000:1000 /app \\
    && git config --system --add safe.directory /app
USER 1000:1000
WORKDIR /app
"""
    with tempfile.TemporaryDirectory(prefix="kramak_post_build_") as td_str:
        td = Path(td_str)
        df = td / "Dockerfile"
        df.write_text(dockerfile_text, encoding="utf-8", newline="\n")
        subprocess.run(
            [docker_exe, "build", "-f", str(df), "-t", tag, str(td)],
            check=True,
        )
    return tag


def resolve_post_cutoff_nodeids_in_docker(
    task: TaskCase,
    *,
    repo_dir_in_container: str = "/app",
    docker_bin: str | None = None,
) -> TaskCase:
    """Resolve unclassed `file.py::test_fn` nodeids to `file.py::Class::test_fn` via static AST."""
    import json
    import shlex
    import subprocess
    import tempfile

    targets = list(task.targets.fail_to_pass)
    if not targets or all(t.count("::") >= 2 for t in targets):
        return task

    docker_exe = docker_bin or _resolve_docker_bin()
    resolver_py = (
        "import ast, json, pathlib, sys\n"
        "out = []\n"
        "for item in json.loads(sys.argv[1]):\n"
        "    parts = item.split('::')\n"
        "    if len(parts) != 2:\n"
        "        out.append(item)\n"
        "        continue\n"
        "    rel, fn = parts\n"
        "    fp = pathlib.Path(rel)\n"
        "    if not fp.is_file():\n"
        "        out.append(item)\n"
        "        continue\n"
        "    tree = ast.parse(fp.read_text(encoding='utf-8', errors='ignore'))\n"
        "    resolved = item\n"
        "    for node in tree.body:\n"
        "        is_top_fn = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))\n"
        "        if is_top_fn and node.name == fn:\n"
        "            resolved = item\n"
        "            break\n"
        "        if isinstance(node, ast.ClassDef):\n"
        "            hit = any(\n"
        "                isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name == fn\n"
        "                for m in node.body\n"
        "            )\n"
        "            if hit:\n"
        "                resolved = f'{rel}::{node.name}::{fn}'\n"
        "                break\n"
        "    out.append(resolved)\n"
        "print(json.dumps(out))\n"
    )
    with tempfile.TemporaryDirectory(prefix="kramak_ast_") as td_str:
        td = Path(td_str)
        (td / "test.patch").write_text(task.targets.test_patch, encoding="utf-8", newline="\n")
        (td / "ast_res.py").write_text(resolver_py, encoding="utf-8", newline="\n")
        cmd = (
            f"cd {shlex.quote(repo_dir_in_container)} "
            "&& git apply --whitespace=nowarn /p/test.patch "
            f"&& python3 /p/ast_res.py {shlex.quote(json.dumps(targets))}"
        )
        proc = subprocess.run(
            [
                docker_exe,
                "run",
                "--rm",
                "-v",
                f"{td}:/p:ro",
                "--entrypoint",
                "bash",
                task.metadata.docker_image,
                "-lc",
                cmd,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            new_f2p = json.loads(proc.stdout.strip().splitlines()[-1])
            if isinstance(new_f2p, list) and new_f2p != targets:
                return task.model_copy(
                    update={"targets": task.targets.model_copy(update={"fail_to_pass": new_f2p})}
                )
    return task


def write_task_compose_yaml(
    task: TaskCase,
    *,
    out_dir: Path | None = None,
    build_if_missing: bool = True,
    docker_bin: str | None = None,
) -> Path:
    """Materialize a per-task Inspect AI compose.yaml targeting the overlaid sandbox image."""
    from kramak_bench.schemas import BENCH_ROOT

    target_dir = out_dir or (BENCH_ROOT / ".work" / "compose")
    target_dir.mkdir(parents=True, exist_ok=True)
    raw_img = task.metadata.docker_image
    if raw_img.startswith("ghcr.io/scaleapi/swe-bench_pro-v2:"):
        image_ref = (
            build_pro_v2_overlay_image(raw_img, docker_bin=docker_bin)
            if build_if_missing
            else pro_v2_overlay_tag(raw_img)
        )
        repo_dir = "/app"
    else:
        image_ref = raw_img
        repo_dir = "/app" if ("pro" in raw_img or "kramak-post:" in raw_img) else "/workspace"

    kramak_mount = (BENCH_ROOT.parent / ".kramak").resolve().as_posix()
    compose_path = target_dir / f"{task.id}.yaml"
    compose_text = (
        "services:\n"
        "  default:\n"
        f"    image: {image_ref}\n"
        '    command: ["sleep", "infinity"]\n'
        "    init: true\n"
        f"    working_dir: {repo_dir}\n"
        '    user: "1000:1000"\n'
        "    network_mode: bridge\n"
        "    cap_drop:\n"
        "      - ALL\n"
        "    security_opt:\n"
        "      - no-new-privileges:true\n"
        "    volumes:\n"
        f"      - {kramak_mount}:/opt/kramak_v1_1_0/.kramak:ro\n"
        "    mem_limit: 4g\n"
        "    cpus: 2.0\n"
    )
    compose_path.write_text(compose_text, encoding="utf-8", newline="\n")
    return compose_path


def validate_tasks_directory(tasks_dir: Path = TASKS_DIR) -> dict[str, object]:
    """Validate all committed task JSONL files against C2 schema and stratum balance."""
    jsonl_files = sorted(tasks_dir.glob("*.jsonl")) if tasks_dir.is_dir() else []
    summary: dict[str, object] = {"files": [], "total_tasks": 0, "repos": [], "strata": {}}
    all_tasks: list[TaskCase] = []
    for jf in jsonl_files:
        loaded = load_tasks_jsonl(jf)
        all_tasks.extend(loaded)
        file_list = summary["files"]
        assert isinstance(file_list, list)
        file_list.append({"path": jf.name, "count": len(loaded)})

    repos = sorted({t.metadata.repo for t in all_tasks})
    strata: dict[str, int] = {}
    for t in all_tasks:
        strata[t.metadata.stratum] = strata.get(t.metadata.stratum, 0) + 1
    summary["total_tasks"] = len(all_tasks)
    summary["repos"] = repos
    summary["strata"] = strata
    return summary


def write_tasks_audit_summary(tasks_dir: Path = TASKS_DIR) -> dict[str, object]:
    summary = validate_tasks_directory(tasks_dir)
    if tasks_dir.is_dir():
        (tasks_dir / "audit_summary.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )
    return summary
