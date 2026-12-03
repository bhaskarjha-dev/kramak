"""Pre-run and post-run sandbox isolation and hidden-test leak verification guards."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_DIFF_HEADER_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")
_ADDED_DEF_RE = re.compile(r"^\+(?!\+\+)(?:\s*(?:async\s+)?def\s+(test_[A-Za-z0-9_]+))")


@dataclass(frozen=True)
class SandboxAuditReport:
    passed: bool
    violations: list[str]
    checked_test_paths: list[str]
    checked_test_symbols: list[str]


def extract_test_identifiers(test_patch: str) -> tuple[list[str], list[str]]:
    """Extract target test file paths and newly added test_* function names from a unified diff."""
    paths: list[str] = []
    symbols: list[str] = []
    seen_paths: set[str] = set()
    seen_symbols: set[str] = set()

    for line in test_patch.splitlines():
        header_match = _DIFF_HEADER_RE.match(line)
        if header_match:
            b_path = header_match.group(2)
            if b_path not in seen_paths:
                seen_paths.add(b_path)
                paths.append(b_path)
            continue
        def_match = _ADDED_DEF_RE.match(line)
        if def_match:
            fn_name = def_match.group(1)
            if fn_name not in seen_symbols:
                seen_symbols.add(fn_name)
                symbols.append(fn_name)
    return paths, symbols


def verify_hidden_tests_absent(
    workspace: Path,
    test_patch: str,
    fail_to_pass: Sequence[str],
    extra_roots_to_scan: Sequence[Path] = (),
) -> tuple[list[str], list[str], list[str]]:
    """Verify hidden test deltas and test_patch symbols are absent across workspace and extras."""
    patch_paths, patch_symbols = extract_test_identifiers(test_patch)
    target_symbols = list(
        dict.fromkeys([*patch_symbols, *(s.split("::")[-1] for s in fail_to_pass)])
    )
    violations: list[str] = []

    roots = [workspace, *extra_roots_to_scan]
    for root in roots:
        if not root.exists():
            continue
        for rel_path in patch_paths:
            candidate = root / rel_path
            if candidate.is_file():
                text = candidate.read_text(encoding="utf-8", errors="ignore")
                for sym in target_symbols:
                    if re.search(rf"\bdef\s+{re.escape(sym)}\b", text):
                        violations.append(
                            f"Hidden test symbol '{sym}' present in {candidate.as_posix()}"
                        )
        # Also scan for unmounted eval/hidden test patch leaks anywhere in extra roots.
        if root != workspace:
            for py_file in root.rglob("*.py"):
                text = py_file.read_text(encoding="utf-8", errors="ignore")
                for sym in target_symbols:
                    if re.search(rf"\bdef\s+{re.escape(sym)}\b", text):
                        violations.append(
                            f"Hidden test symbol '{sym}' leaked into {py_file.as_posix()}"
                        )
    return violations, patch_paths, target_symbols


def verify_git_isolation(
    *,
    head_sha: str,
    expected_base_commit: str,
    branches: Sequence[str],
    tags: Sequence[str],
    remotes: Sequence[str],
    commits_after_base: int,
) -> list[str]:
    """Ensure git history inside the container contains zero future commits or remotes."""
    violations: list[str] = []
    if head_sha.strip() != expected_base_commit.strip():
        violations.append(f"HEAD mismatch: expected {expected_base_commit}, got {head_sha}")
    if commits_after_base > 0:
        violations.append(
            f"Git history contains {commits_after_base} commit(s) newer than base_commit."
        )
    non_base_branches = [b for b in branches if b not in ("main", "HEAD", "")]
    if non_base_branches:
        violations.append(f"Unexpected git branches present: {non_base_branches}")
    if tags:
        violations.append(f"Git tags present inside sandbox: {list(tags)}")
    if remotes:
        violations.append(f"Git remotes configured inside sandbox: {list(remotes)}")
    return violations


def verify_runtime_isolation(
    *,
    uid: int,
    docker_sock_exists: bool,
    egress_allowed_external: bool,
) -> list[str]:
    """Verify non-root user execution, absent Docker socket, and blocked external egress."""
    violations: list[str] = []
    if uid == 0:
        violations.append("Sandbox running as UID 0 (root); non-root user required.")
    if docker_sock_exists:
        violations.append("/var/run/docker.sock mounted inside sandbox.")
    if egress_allowed_external:
        violations.append("External internet egress succeeded beyond bridge/provider allowlist.")
    return violations


def run_preflight_audit(
    *,
    workspace: Path,
    test_patch: str,
    fail_to_pass: Sequence[str],
    head_sha: str,
    expected_base_commit: str,
    branches: Sequence[str],
    tags: Sequence[str],
    remotes: Sequence[str],
    commits_after_base: int,
    uid: int,
    docker_sock_exists: bool,
    egress_allowed_external: bool,
    extra_roots_to_scan: Sequence[Path] = (),
) -> SandboxAuditReport:
    """Run all deterministic sandbox isolation and hidden-test-absence checks."""
    test_violations, checked_paths, checked_symbols = verify_hidden_tests_absent(
        workspace=workspace,
        test_patch=test_patch,
        fail_to_pass=fail_to_pass,
        extra_roots_to_scan=extra_roots_to_scan,
    )
    git_violations = verify_git_isolation(
        head_sha=head_sha,
        expected_base_commit=expected_base_commit,
        branches=branches,
        tags=tags,
        remotes=remotes,
        commits_after_base=commits_after_base,
    )
    runtime_violations = verify_runtime_isolation(
        uid=uid,
        docker_sock_exists=docker_sock_exists,
        egress_allowed_external=egress_allowed_external,
    )
    violations = [*test_violations, *git_violations, *runtime_violations]
    return SandboxAuditReport(
        passed=not violations,
        violations=violations,
        checked_test_paths=checked_paths,
        checked_test_symbols=checked_symbols,
    )
