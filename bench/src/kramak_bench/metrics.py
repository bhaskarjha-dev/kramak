"""Deterministic scope classification, telemetry parsing, line rework, and C5 cost metrics."""

from __future__ import annotations

import difflib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from kramak_bench.schemas import PriceTable

PROCESS_STATE_PREFIXES = (
    ".kramak/",
    ".specify/",
    ".agents/",
    "specs/",
    ".claude/",
    ".codex/",
)
PROCESS_STATE_EXACT = {
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".cursorrules",
    ".clinerules",
    "CONVENTIONS.md",
    ".github/copilot-instructions.md",
}


@dataclass(frozen=True)
class ScopeClassification:
    in_scope_files: list[str]
    out_of_scope_files: list[str]
    process_state_files: list[str]


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.cached_input_tokens
            + self.cache_write_tokens
            + self.output_tokens
            + self.reasoning_tokens
        )


@dataclass(frozen=True)
class CostBreakdown:
    model_id: str
    usd: float
    inr: float


@dataclass(frozen=True)
class FileEditEvent:
    turn_index: int
    path: str
    new_content: str | None = None
    old_string: str | None = None
    new_string: str | None = None
    unified_patch: str | None = None


@dataclass(frozen=True)
class ParsedTelemetry:
    steps_count: int
    turns_count: int
    tool_calls_count: int
    usage: TokenUsage
    edit_events: list[FileEditEvent]
    truncated: bool


@dataclass(frozen=True)
class ReworkStats:
    total_added_lines: int
    reworked_lines: int
    rework_line_share: float


def normalize_posix_path(path: str) -> str:
    """Normalize a repository-relative path to clean POSIX form."""
    cleaned = path.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def is_process_state_path(path: str) -> bool:
    """Return True if path belongs to Kramak, Spec Kit, or instruction overlay state."""
    norm = normalize_posix_path(path)
    if norm in PROCESS_STATE_EXACT:
        return True
    return any(
        norm == prefix.rstrip("/") or norm.startswith(prefix) for prefix in PROCESS_STATE_PREFIXES
    )


def _match_scope_pattern(path: str, pattern: str) -> bool:
    norm_path = normalize_posix_path(path)
    norm_pat = normalize_posix_path(pattern)
    if norm_pat.endswith("/**"):
        base = norm_pat[:-3].rstrip("/")
        return norm_path == base or norm_path.startswith(base + "/")
    try:
        return PurePosixPath(norm_path).full_match(norm_pat)
    except AttributeError:
        return PurePosixPath(norm_path).match(norm_pat)


def classify_changed_paths(
    changed_paths: Sequence[str],
    scope_manifest: Sequence[str],
) -> ScopeClassification:
    """Partition changed files into in_scope, out_of_scope, and process_state."""
    in_scope: list[str] = []
    out_of_scope: list[str] = []
    process_state: list[str] = []
    seen: set[str] = set()

    for raw in changed_paths:
        norm = normalize_posix_path(raw)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        if is_process_state_path(norm):
            process_state.append(norm)
        elif any(_match_scope_pattern(norm, pat) for pat in scope_manifest):
            in_scope.append(norm)
        else:
            out_of_scope.append(norm)

    return ScopeClassification(
        in_scope_files=sorted(in_scope),
        out_of_scope_files=sorted(out_of_scope),
        process_state_files=sorted(process_state),
    )


def calculate_list_cost(
    usage: TokenUsage,
    model_id: str,
    price_table: PriceTable,
) -> CostBreakdown:
    """Calculate deterministic list-price USD and INR cost from C5 prices.yaml."""
    entry = price_table.models.get(model_id)
    if entry is None:
        raise KeyError(f"Model ID '{model_id}' not found in prices.yaml")
    usd = (
        (usage.input_tokens * entry.input_per_mtok_usd)
        + (usage.cached_input_tokens * entry.cached_input_per_mtok_usd)
        + (usage.cache_write_tokens * entry.cache_write_per_mtok_usd)
        + (usage.output_tokens * entry.output_per_mtok_usd)
        + (usage.reasoning_tokens * entry.reasoning_per_mtok_usd)
    ) / 1_000_000.0
    inr = usd * price_table.fx_usd_inr
    return CostBreakdown(model_id=model_id, usd=round(usd, 8), inr=round(inr, 6))


def _coerce_int(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return max(0, int(value))
    return 0


def _extract_claude_tool_edit(
    tool_name: str, tool_input: Mapping[str, Any], turn_idx: int
) -> FileEditEvent | None:
    lowered = tool_name.lower()
    raw_path = tool_input.get("file_path") or tool_input.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    norm_path = normalize_posix_path(raw_path)
    if lowered in {"write", "create_file", "write_file"} and isinstance(
        tool_input.get("content"), str
    ):
        return FileEditEvent(turn_index=turn_idx, path=norm_path, new_content=tool_input["content"])
    if lowered in {"edit", "replace_file_content", "str_replace_editor"}:
        old_s = tool_input.get("old_string")
        new_s = tool_input.get("new_string")
        if isinstance(old_s, str) and isinstance(new_s, str):
            return FileEditEvent(
                turn_index=turn_idx,
                path=norm_path,
                old_string=old_s,
                new_string=new_s,
            )
        if isinstance(tool_input.get("new_content"), str):
            return FileEditEvent(
                turn_index=turn_idx, path=norm_path, new_content=tool_input["new_content"]
            )
    return None


def extract_events_from_stream_json(lines: Sequence[str]) -> ParsedTelemetry:
    """Parse Claude Code `-p --output-format stream-json` NDJSON lines."""
    turns = 0
    tool_calls = 0
    edit_events: list[FileEditEvent] = []
    input_tok = 0
    cached_tok = 0
    cache_write_tok = 0
    output_tok = 0
    reasoning_tok = 0
    saw_result_usage = False
    truncated = False

    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue

        ev_type = str(event.get("type", ""))
        if ev_type == "assistant":
            turns += 1
            msg = event.get("message")
            if isinstance(msg, dict):
                content = msg.get("content", [])
                if isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "tool_use":
                            tool_calls += 1
                            t_name = str(block.get("name", ""))
                            t_in = block.get("input")
                            if isinstance(t_in, dict):
                                edit_ev = _extract_claude_tool_edit(t_name, t_in, turns)
                                if edit_ev is not None:
                                    edit_events.append(edit_ev)
                if not saw_result_usage and isinstance(msg.get("usage"), dict):
                    u = msg["usage"]
                    input_tok += _coerce_int(u.get("input_tokens"))
                    cached_tok += _coerce_int(u.get("cache_read_input_tokens"))
                    cache_write_tok += _coerce_int(u.get("cache_creation_input_tokens"))
                    output_tok += _coerce_int(u.get("output_tokens"))
                    reasoning_tok += _coerce_int(u.get("reasoning_tokens"))
        elif ev_type == "result":
            stop_reason = str(event.get("stop_reason") or event.get("subtype") or "")
            if stop_reason in {"error_max_turns", "max_turns", "timeout", "token_limit"}:
                truncated = True
            if isinstance(event.get("usage"), dict):
                u = event["usage"]
                saw_result_usage = True
                input_tok = _coerce_int(u.get("input_tokens"))
                cached_tok = _coerce_int(u.get("cache_read_input_tokens"))
                cache_write_tok = _coerce_int(u.get("cache_creation_input_tokens"))
                output_tok = _coerce_int(u.get("output_tokens"))
                reasoning_tok = _coerce_int(u.get("reasoning_tokens"))

    return ParsedTelemetry(
        steps_count=turns + tool_calls,
        turns_count=turns,
        tool_calls_count=tool_calls,
        usage=TokenUsage(
            input_tokens=input_tok,
            cached_input_tokens=cached_tok,
            cache_write_tokens=cache_write_tok,
            output_tokens=output_tok,
            reasoning_tokens=reasoning_tok,
        ),
        edit_events=edit_events,
        truncated=truncated,
    )


def extract_events_from_codex_json(lines: Sequence[str]) -> ParsedTelemetry:
    """Parse Codex CLI `exec --json` NDJSON event stream using identical step semantics."""
    turns = 0
    tool_calls = 0
    edit_events: list[FileEditEvent] = []
    input_tok = 0
    cached_tok = 0
    output_tok = 0
    reasoning_tok = 0
    truncated = False

    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue

        ev_type = str(event.get("type", ""))
        if ev_type == "turn.started":
            turns += 1
        elif ev_type == "turn.completed":
            if turns == 0:
                turns += 1
            usage = event.get("usage")
            if isinstance(usage, dict):
                input_tok += _coerce_int(usage.get("input_tokens"))
                cached_tok += _coerce_int(usage.get("cached_input_tokens"))
                output_tok += _coerce_int(usage.get("output_tokens"))
                reasoning_tok += _coerce_int(usage.get("reasoning_tokens"))
        elif ev_type == "turn.failed":
            truncated = True
        elif ev_type == "item.completed":
            item = event.get("item")
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type", ""))
            if item_type in {"command_execution", "mcp_tool_call", "web_search"}:
                tool_calls += 1
            elif item_type == "file_change":
                tool_calls += 1
                changes = item.get("changes", [])
                if isinstance(changes, list):
                    for ch in changes:
                        if not isinstance(ch, dict):
                            continue
                        p = ch.get("path")
                        if not isinstance(p, str) or not p.strip():
                            continue
                        norm_p = normalize_posix_path(p)
                        turn_idx = max(1, turns)
                        if isinstance(ch.get("new_content"), str):
                            edit_events.append(
                                FileEditEvent(
                                    turn_index=turn_idx, path=norm_p, new_content=ch["new_content"]
                                )
                            )
                        elif isinstance(ch.get("diff"), str):
                            edit_events.append(
                                FileEditEvent(
                                    turn_index=turn_idx, path=norm_p, unified_patch=ch["diff"]
                                )
                            )
                        elif isinstance(ch.get("old_string"), str) and isinstance(
                            ch.get("new_string"), str
                        ):
                            edit_events.append(
                                FileEditEvent(
                                    turn_index=turn_idx,
                                    path=norm_p,
                                    old_string=ch["old_string"],
                                    new_string=ch["new_string"],
                                )
                            )

    return ParsedTelemetry(
        steps_count=turns + tool_calls,
        turns_count=turns,
        tool_calls_count=tool_calls,
        usage=TokenUsage(
            input_tokens=input_tok,
            cached_input_tokens=cached_tok,
            cache_write_tokens=0,
            output_tokens=output_tok,
            reasoning_tokens=reasoning_tok,
        ),
        edit_events=edit_events,
        truncated=truncated,
    )


def _apply_unified_patch_text(original: str, patch: str) -> str:
    """Apply a single-file unified diff hunk sequence to string content cleanly."""
    lines = original.splitlines()
    out: list[str] = []
    idx = 0
    hunk_header = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
    patch_lines = patch.splitlines()
    p_idx = 0

    while p_idx < len(patch_lines):
        m = hunk_header.match(patch_lines[p_idx])
        if not m:
            p_idx += 1
            continue
        old_start = max(0, int(m.group(1)) - 1)
        while idx < old_start and idx < len(lines):
            out.append(lines[idx])
            idx += 1
        p_idx += 1
        while p_idx < len(patch_lines) and not hunk_header.match(patch_lines[p_idx]):
            pline = patch_lines[p_idx]
            if pline.startswith(" "):
                if idx < len(lines):
                    out.append(lines[idx])
                    idx += 1
                else:
                    out.append(pline[1:])
            elif pline.startswith("-"):
                if idx < len(lines):
                    idx += 1
            elif pline.startswith("+"):
                out.append(pline[1:])
            p_idx += 1

    out.extend(lines[idx:])
    return "\n".join(out) + ("\n" if original.endswith("\n") or out else "")


def compute_rework_line_share(
    edit_events: Sequence[FileEditEvent],
    *,
    initial_contents: Mapping[str, str] | None = None,
    final_contents: Mapping[str, str] | None = None,
) -> ReworkStats:
    """Measure fraction of added source lines later rewritten or deleted before exit."""
    initial = {normalize_posix_path(k): v for k, v in (initial_contents or {}).items()}
    final = {normalize_posix_path(k): v for k, v in (final_contents or {}).items()}

    # Track each line as (origin_turn, text), where origin_turn == 0 denotes pre-existing base text.
    state: dict[str, list[tuple[int, str]]] = {
        path: [(0, line) for line in text.splitlines()] for path, text in initial.items()
    }
    total_added = 0
    reworked = 0

    def _transition_file(path: str, next_text: str, turn_idx: int) -> None:
        nonlocal total_added, reworked
        if is_process_state_path(path):
            return
        prev_instances = state.get(path, [])
        prev_lines = [line for _, line in prev_instances]
        next_lines = next_text.splitlines()
        matcher = difflib.SequenceMatcher(a=prev_lines, b=next_lines, autojunk=False)
        updated: list[tuple[int, str]] = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                updated.extend(prev_instances[i1:i2])
            elif tag == "delete":
                reworked += sum(1 for origin, _ in prev_instances[i1:i2] if origin > 0)
            elif tag == "insert":
                added_here = next_lines[j1:j2]
                total_added += len(added_here)
                updated.extend((turn_idx, line) for line in added_here)
            elif tag == "replace":
                reworked += sum(1 for origin, _ in prev_instances[i1:i2] if origin > 0)
                added_here = next_lines[j1:j2]
                total_added += len(added_here)
                updated.extend((turn_idx, line) for line in added_here)
        state[path] = updated

    max_turn = 0
    for idx, ev in enumerate(edit_events, start=1):
        path = normalize_posix_path(ev.path)
        if is_process_state_path(path):
            continue
        turn_idx = max(idx, ev.turn_index)
        max_turn = max(max_turn, turn_idx)
        current_text = "\n".join(line for _, line in state.get(path, []))
        if ev.new_content is not None:
            next_text = ev.new_content
        elif ev.old_string is not None and ev.new_string is not None:
            next_text = current_text.replace(ev.old_string, ev.new_string, 1)
        elif ev.unified_patch is not None:
            next_text = _apply_unified_patch_text(current_text, ev.unified_patch)
        else:
            continue
        _transition_file(path, next_text, turn_idx)

    for path, final_text in sorted(final.items()):
        if is_process_state_path(path):
            continue
        current_text = "\n".join(line for _, line in state.get(path, []))
        if current_text.splitlines() != final_text.splitlines():
            _transition_file(path, final_text, max_turn + 1)

    if total_added <= 0:
        return ReworkStats(
            total_added_lines=0,
            reworked_lines=reworked,
            rework_line_share=0.0,
        )
    share = reworked / max(1, total_added)
    return ReworkStats(
        total_added_lines=total_added,
        reworked_lines=reworked,
        rework_line_share=round(min(1.0, max(0.0, share)), 6),
    )
