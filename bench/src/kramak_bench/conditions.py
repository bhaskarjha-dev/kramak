"""Condition overlay management, instruction scrubbing, and manipulation checks."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from kramak_bench.schemas import (
    BENCH_ROOT,
    CONTRACTS_DIR,
    AgentName,
    ConditionName,
    validate_kramak_state,
    validate_kramak_work_item,
    validate_kramak_work_item_state,
)

AUTONOMOUS_NOTICE = (
    "Autonomous execution notice: No human operator is available; "
    "complete planning, implementation, and verification autonomously."
)

INSTRUCTION_PATHS = (
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".cursorrules",
    ".clinerules",
    "CONVENTIONS.md",
    ".github/copilot-instructions.md",
    ".kramak",
    ".specify",
    ".agents",
    ".claude",
    ".codex",
)

KRAMAK_HOOK_SNIPPET = (
    "\n## Autonomous Process Control\n"
    "Before taking action, read [.kramak/ROUTER.md](.kramak/ROUTER.md) "
    "and follow the active state in `.kramak/state.json`.\n"
)

SPEC_TOOL_HOOK_SNIPPET = (
    "\n## Spec-Driven Workflow\n"
    "Follow the `.specify/` constitution, specification, plan, and task artifacts "
    "before modifying source files.\n"
)


@dataclass(frozen=True)
class ManipulationCheckResult:
    condition: ConditionName
    agent: AgentName
    passed: bool
    rule_presence_rate: float
    missing_items: list[str]
    unexpected_items: list[str]


@dataclass(frozen=True)
class KramakAuditResult:
    compliant: bool
    state_valid: bool
    work_items_checked: int
    pending_wal_or_tmp: bool
    errors: list[str]


def build_task_prompt(issue_input: str) -> str:
    """Append the uniform autonomous-execution notice across all experimental conditions."""
    cleaned = issue_input.rstrip()
    if AUTONOMOUS_NOTICE in cleaned:
        return cleaned + "\n"
    return f"{cleaned}\n\n{AUTONOMOUS_NOTICE}\n"


def scrub_instruction_files(workspace: Path) -> list[str]:
    """Remove pre-existing instruction, rules, and process-control directories from a repo."""
    removed: list[str] = []
    for rel in INSTRUCTION_PATHS:
        target = workspace / rel
        if not target.exists() and not target.is_symlink():
            continue
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
        removed.append(rel)
    return removed


def _default_kramak_source() -> Path:
    candidate = BENCH_ROOT.parent / ".kramak"
    if candidate.is_dir():
        return candidate
    raise FileNotFoundError(
        f"Pinned Kramak v1.1.0 directory not found at {candidate}. "
        "Pass kramak_source_dir explicitly or run inside the repository checkout."
    )


def _verify_kramak_manifest(kramak_dir: Path) -> None:
    manifest_path = CONTRACTS_DIR / "kramak_v1_1_0" / "manifest.json"
    if not manifest_path.exists():
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in manifest.get("files", []):
        rel_path = str(entry["path"])
        if not rel_path.startswith(".kramak/"):
            continue
        sub_rel = rel_path.removeprefix(".kramak/")
        target = kramak_dir / sub_rel
        if not target.is_file():
            raise FileNotFoundError(f"Missing pinned Kramak file: {target}")
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest != entry["sha256"]:
            raise ValueError(
                f"Kramak v1.1.0 checksum mismatch for {rel_path}: "
                f"expected {entry['sha256']}, got {digest}"
            )


def _initial_kramak_state(branch: str = "main") -> dict[str, object]:
    return {
        "$schema": ".kramak/schemas/state.schema.json",
        "version": "1.1.0",
        "phase": "bootstrap",
        "nextAction": "Read .kramak/ROUTER.md and initialize the planning batch.",
        "productPhase": "BUILD",
        "currentBranch": branch,
        "batchNumber": 0,
        "concurrency": {"budget": 1, "strategy": "sequential"},
        "queue": [],
        "active": None,
        "completed": [],
        "failed": [],
        "humanTasksPending": False,
        "deploymentBlocked": False,
        "metrics": {
            "totalCompleted": 0,
            "totalFailed": 0,
            "consecutiveFailures": 0,
            "circuitBreakerTripped": False,
            "consecutiveBatchFailures": 0,
        },
        "wal": None,
    }


def _default_spec_kit_scaffold(workspace: Path, agent: AgentName) -> None:
    """Create minimal deterministic .specify/ scaffolding when offline or runner not provided."""
    specify_dir = workspace / ".specify"
    (specify_dir / "memory").mkdir(parents=True, exist_ok=True)
    (specify_dir / "templates").mkdir(parents=True, exist_ok=True)
    (specify_dir / "specs").mkdir(parents=True, exist_ok=True)
    (specify_dir / "memory" / "constitution.md").write_text(
        "# Project Constitution\n\nFollow repository tests and scope boundaries.\n",
        encoding="utf-8",
    )
    (specify_dir / "templates" / "spec-template.md").write_text(
        "# Feature Specification\n\n## Scenarios\n\n## Acceptance Criteria\n",
        encoding="utf-8",
    )
    (specify_dir / "templates" / "plan-template.md").write_text(
        "# Implementation Plan\n\n## Architecture\n\n## Verification\n",
        encoding="utf-8",
    )
    (specify_dir / "templates" / "tasks-template.md").write_text(
        "# Tasks\n\n- [ ] T001 Inspect failing behavior\n- [ ] T002 Implement minimal fix\n",
        encoding="utf-8",
    )
    (specify_dir / "agent.json").write_text(
        json.dumps({"tool": "spec-kit", "version": "1.4.5", "agent": agent}, indent=2) + "\n",
        encoding="utf-8",
    )


def apply_condition_overlay(
    workspace: Path,
    condition: ConditionName,
    plain_guide_text: str,
    agent: AgentName,
    *,
    kramak_source_dir: Path | None = None,
    spec_kit_runner: Callable[[Path, AgentName], None] | None = None,
) -> list[str]:
    """Scrub pre-existing instructions and install the exact requested experimental condition."""
    scrub_instruction_files(workspace)
    installed: list[str] = []

    if condition == "none":
        return installed

    plain_clean = plain_guide_text.strip() + "\n"
    if condition == "plain":
        (workspace / "AGENTS.md").write_text(plain_clean, encoding="utf-8")
        installed.append("AGENTS.md")
        return installed

    if condition == "kramak":
        src = kramak_source_dir or _default_kramak_source()
        _verify_kramak_manifest(src)
        dest_kramak = workspace / ".kramak"
        shutil.copytree(src, dest_kramak)
        for runtime_dir in ("inbox", "work-items", "worktrees"):
            (dest_kramak / runtime_dir).mkdir(parents=True, exist_ok=True)
        (dest_kramak / "ledger").mkdir(parents=True, exist_ok=True)
        state = _initial_kramak_state()
        validate_kramak_state(state)
        (dest_kramak / "state.json").write_text(
            json.dumps(state, indent=2) + "\n", encoding="utf-8"
        )
        (workspace / "AGENTS.md").write_text(
            plain_clean + KRAMAK_HOOK_SNIPPET,
            encoding="utf-8",
        )
        installed.extend(["AGENTS.md", ".kramak"])
        if agent == "claude_code":
            claude_bridge = (
                "# Claude Code Configuration\n\n"
                "@AGENTS.md\n"
                "@.kramak/AGENTS.md\n\n"
                "Read `.kramak/ROUTER.md` first and follow `.kramak/state.json`.\n"
            )
            (workspace / "CLAUDE.md").write_text(claude_bridge, encoding="utf-8")
            installed.append("CLAUDE.md")
        return installed

    if condition == "spec_tool":
        runner = spec_kit_runner or _default_spec_kit_scaffold
        runner(workspace, agent)
        (workspace / "AGENTS.md").write_text(
            plain_clean + SPEC_TOOL_HOOK_SNIPPET,
            encoding="utf-8",
        )
        installed.extend(["AGENTS.md", ".specify"])
        return installed

    raise ValueError(f"Unsupported condition: {condition}")


def check_manipulation(
    workspace: Path,
    condition: ConditionName,
    agent: AgentName,
) -> ManipulationCheckResult:
    """Verify 0% rule presence for none and 100% expected overlay delivery for treatment arms."""
    missing: list[str] = []
    unexpected: list[str] = []

    if condition == "none":
        for rel in INSTRUCTION_PATHS:
            if (workspace / rel).exists():
                unexpected.append(rel)
        passed = not unexpected
        return ManipulationCheckResult(
            condition=condition,
            agent=agent,
            passed=passed,
            rule_presence_rate=0.0 if passed else 1.0,
            missing_items=missing,
            unexpected_items=unexpected,
        )

    agents_file = workspace / "AGENTS.md"
    if not agents_file.is_file():
        missing.append("AGENTS.md")
    agents_text = agents_file.read_text(encoding="utf-8") if agents_file.is_file() else ""

    if condition == "plain":
        for forbidden in (".kramak", ".specify", "CLAUDE.md"):
            if (workspace / forbidden).exists():
                unexpected.append(forbidden)
        passed = not missing and not unexpected and len(agents_text.strip()) > 0
        return ManipulationCheckResult(
            condition=condition,
            agent=agent,
            passed=passed,
            rule_presence_rate=1.0 if not missing else 0.0,
            missing_items=missing,
            unexpected_items=unexpected,
        )

    if condition == "kramak":
        required = [".kramak/ROUTER.md", ".kramak/state.json", ".kramak/schemas/state.schema.json"]
        if agent == "claude_code":
            required.append("CLAUDE.md")
        for rel in required:
            if not (workspace / rel).exists():
                missing.append(rel)
        if ".kramak/ROUTER.md" not in agents_text:
            missing.append("AGENTS.md:.kramak/ROUTER.md hook")
        if (workspace / ".specify").exists():
            unexpected.append(".specify")
        passed = not missing and not unexpected
        return ManipulationCheckResult(
            condition=condition,
            agent=agent,
            passed=passed,
            rule_presence_rate=1.0 if passed else 0.0,
            missing_items=missing,
            unexpected_items=unexpected,
        )

    if condition == "spec_tool":
        if not (workspace / ".specify").is_dir():
            missing.append(".specify/")
        if ".specify/" not in agents_text:
            missing.append("AGENTS.md:.specify/ hook")
        if (workspace / ".kramak").exists():
            unexpected.append(".kramak")
        passed = not missing and not unexpected
        return ManipulationCheckResult(
            condition=condition,
            agent=agent,
            passed=passed,
            rule_presence_rate=1.0 if passed else 0.0,
            missing_items=missing,
            unexpected_items=unexpected,
        )

    raise ValueError(f"Unsupported condition: {condition}")


def audit_kramak_workspace(workspace: Path) -> KramakAuditResult:
    """Validate .kramak/state.json, work items, and WAL cleanliness against v1.1.0 schemas."""
    kramak_dir = workspace / ".kramak"
    errors: list[str] = []
    state_valid = False
    work_items_checked = 0

    state_file = kramak_dir / "state.json"
    tmp_file = kramak_dir / "state.json.tmp"
    wal_file = kramak_dir / "state.json.wal"
    pending_wal_or_tmp = tmp_file.exists() or wal_file.exists()
    if pending_wal_or_tmp:
        errors.append("Uncommitted state.json.tmp or state.json.wal detected post-exit.")

    if not state_file.is_file():
        errors.append("Missing .kramak/state.json")
    else:
        try:
            state_doc = json.loads(state_file.read_text(encoding="utf-8"))
            validate_kramak_state(state_doc)
            if state_doc.get("wal") not in (None, {}):
                pending_wal_or_tmp = True
                errors.append("Non-null wal field in .kramak/state.json post-exit.")
            state_valid = True
        except Exception as exc:
            errors.append(f"Invalid .kramak/state.json: {exc}")

    work_items_dir = kramak_dir / "work-items"
    if work_items_dir.is_dir():
        for item_file in sorted(work_items_dir.glob("*.json")):
            work_items_checked += 1
            try:
                payload = json.loads(item_file.read_text(encoding="utf-8"))
                if "work_item_id" in payload:
                    validate_kramak_work_item_state(payload)
                else:
                    validate_kramak_work_item(payload)
            except Exception as exc:
                errors.append(f"Invalid work-item file {item_file.name}: {exc}")

    return KramakAuditResult(
        compliant=state_valid and not pending_wal_or_tmp and not errors,
        state_valid=state_valid,
        work_items_checked=work_items_checked,
        pending_wal_or_tmp=pending_wal_or_tmp,
        errors=errors,
    )
