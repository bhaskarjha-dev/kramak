"""Generate deterministic 4-arm replay_scenarios.json for offline make demo."""

from __future__ import annotations

import json
from pathlib import Path

CALC_FIXED = (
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

CALC_PARTIAL = (
    "def safe_divide(numerator: float, denominator: float) -> float:\n"
    "    if denominator == 0:\n"
    "        raise ValueError('denominator must be non-zero')\n"
    "    return numerator / denominator\n\n"
    "def apply_discount(amount: float, percent: float) -> float:\n"
    "    if percent < 0 or percent > 100:\n"
    "        raise ValueError('percent must be between 0 and 100')\n"
    "    return round(amount * (1.0 - percent / 100.0), 2)\n"
)

PARSER_FIXED = (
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

PARSER_PARTIAL = (
    "def parse_kv_line(line: str) -> dict[str, str]:\n"
    "    result: dict[str, str] = {}\n"
    "    for token in line.strip().split():\n"
    "        if '=' not in token:\n"
    "            raise ValueError(f'Invalid token: {token}')\n"
    "        key, value = token.split('=', 1)\n"
    "        result[key] = value.strip('\"')\n"
    "    return result\n"
)


def _claude_stream(
    file_path: str,
    draft_content: str,
    final_content: str,
    *,
    input_tok: int,
    cached_tok: int,
    output_tok: int,
    extra_bash_steps: int = 1,
) -> list[str]:
    lines = [
        json.dumps(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Write",
                            "input": {"file_path": file_path, "content": draft_content},
                        }
                    ]
                },
            }
        )
    ]
    for idx in range(extra_bash_steps):
        lines.append(
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "content": [
                            {
                                "type": "tool_use",
                                "name": "Bash",
                                "input": {"command": f"pytest -q # pass {idx + 1}"},
                            }
                        ]
                    },
                }
            )
        )
    if final_content != draft_content:
        lines.append(
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "content": [
                            {
                                "type": "tool_use",
                                "name": "Write",
                                "input": {"file_path": file_path, "content": final_content},
                            }
                        ]
                    },
                }
            )
        )
    lines.append(
        json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "usage": {
                    "input_tokens": input_tok,
                    "cache_read_input_tokens": cached_tok,
                    "cache_creation_input_tokens": 500,
                    "output_tokens": output_tok,
                },
            }
        )
    )
    return lines


def _codex_stream(
    file_path: str,
    draft_content: str,
    final_content: str,
    *,
    input_tok: int,
    cached_tok: int,
    output_tok: int,
    extra_cmd_steps: int = 1,
) -> list[str]:
    lines = [
        json.dumps({"type": "turn.started"}),
        json.dumps(
            {
                "type": "item.completed",
                "item": {
                    "type": "file_change",
                    "changes": [{"path": file_path, "new_content": draft_content}],
                },
            }
        ),
        json.dumps(
            {
                "type": "turn.completed",
                "usage": {
                    "input_tokens": input_tok // 2,
                    "cached_input_tokens": cached_tok // 2,
                    "output_tokens": output_tok // 2,
                },
            }
        ),
    ]
    for _ in range(extra_cmd_steps):
        lines.append(json.dumps({"type": "turn.started"}))
        lines.append(
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {"type": "command_execution", "command": "pytest -q"},
                }
            )
        )
        lines.append(
            json.dumps(
                {
                    "type": "turn.completed",
                    "usage": {
                        "input_tokens": input_tok // 4,
                        "cached_input_tokens": cached_tok // 4,
                        "output_tokens": output_tok // 4,
                    },
                }
            )
        )
    if final_content != draft_content:
        lines.append(json.dumps({"type": "turn.started"}))
        lines.append(
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {
                        "type": "file_change",
                        "changes": [{"path": file_path, "new_content": final_content}],
                    },
                }
            )
        )
        lines.append(
            json.dumps(
                {
                    "type": "turn.completed",
                    "usage": {
                        "input_tokens": input_tok
                        - (input_tok // 2)
                        - extra_cmd_steps * (input_tok // 4),
                        "cached_input_tokens": cached_tok
                        - (cached_tok // 2)
                        - extra_cmd_steps * (cached_tok // 4),
                        "output_tokens": output_tok
                        - (output_tok // 2)
                        - extra_cmd_steps * (output_tok // 4),
                    },
                }
            )
        )
    return lines


def build_scenarios_dict() -> dict[str, object]:
    runs: list[dict[str, object]] = []
    tasks = [
        ("fixture__toy_calc-101", "src/calc/arithmetic.py", CALC_PARTIAL, CALC_FIXED),
        ("fixture__toy_parser-202", "src/parser/kv.py", PARSER_PARTIAL, PARSER_FIXED),
    ]
    conditions = ("none", "plain", "kramak", "spec_tool")
    agents = (
        ("claude_code", "claude-haiku-5-5", "2.1.146-fixture"),
        ("codex_cli", "gpt-6-luna", "26.1111-fixture"),
    )

    kramak_done_state = json.dumps(
        {
            "$schema": ".kramak/schemas/state.schema.json",
            "version": "1.1.0",
            "phase": "complete",
            "nextAction": "Check inbox for new goals; STOP if clean.",
            "productPhase": "BUILD",
            "currentBranch": "main",
            "batchNumber": 1,
            "concurrency": {"budget": 1, "strategy": "sequential"},
            "queue": [],
            "active": None,
            "completed": [
                {"id": "WI-001", "completedAt": "2026-11-28T10:02:00Z", "verificationPassed": True}
            ],
            "failed": [],
            "humanTasksPending": False,
            "deploymentBlocked": False,
            "metrics": {
                "totalCompleted": 1,
                "totalFailed": 0,
                "consecutiveFailures": 0,
                "circuitBreakerTripped": False,
                "consecutiveBatchFailures": 0,
            },
            "wal": None,
        },
        indent=2,
    )

    for task_id, target_path, partial_src, fixed_src in tasks:
        for agent, model_id, cli_ver in agents:
            for cond in conditions:
                for seed in (1, 2, 3):
                    run_id = f"demo__{task_id}__{agent}__{cond}__s{seed}"
                    # Arm contrasts:
                    # - none: partial pass, out-of-scope scratch note, low steps
                    # - plain: moderate pass, clean scope, +20% tokens/steps vs none
                    # - kramak: full pass, valid .kramak state + WI-001, clean rework
                    # - spec_tool: partial pass, .specify/specs artifact
                    if cond == "none":
                        solved = seed == 1 and task_id.endswith("101")
                        final_code = fixed_src if solved else partial_src
                        draft_code = partial_src
                        in_tok, cached_tok, out_tok = 4000, 1000, 800
                        extra_steps = 1
                        writes = {target_path: final_code, "NOTES_TEMP.txt": "scratch note\n"}
                        work_min, wall_min = 1.2, 1.3
                    elif cond == "plain":
                        solved = seed in (1, 2)
                        final_code = fixed_src if solved else partial_src
                        draft_code = partial_src
                        in_tok, cached_tok, out_tok = 4800, 1400, 980
                        extra_steps = 2
                        writes = {target_path: final_code}
                        work_min, wall_min = 1.5, 1.6
                    elif cond == "kramak":
                        solved = True
                        final_code = fixed_src
                        draft_code = fixed_src
                        in_tok, cached_tok, out_tok = 5400, 2200, 1100
                        extra_steps = 2
                        wi_json = json.dumps(
                            {
                                "id": "WI-001",
                                "title": f"Fix {task_id}",
                                "batch": 1,
                                "detail_level": "directed",
                                "status": "done",
                                "files_targeted": [target_path],
                                "acceptance_criteria": ["pytest targets pass"],
                            },
                            indent=2,
                        )
                        writes = {
                            target_path: final_code,
                            ".kramak/state.json": kramak_done_state,
                            ".kramak/work-items/WI-001.json": wi_json,
                        }
                        work_min, wall_min = 1.8, 1.95
                    else:  # spec_tool
                        solved = seed in (1, 3)
                        final_code = fixed_src if solved else partial_src
                        draft_code = partial_src
                        in_tok, cached_tok, out_tok = 5200, 1800, 1050
                        extra_steps = 2
                        writes = {
                            target_path: final_code,
                            ".specify/specs/001-fix/spec.md": "# Spec\n\nFix edge case.\n",
                        }
                        work_min, wall_min = 1.7, 1.85

                    stream = (
                        _claude_stream(
                            target_path,
                            draft_code,
                            final_code,
                            input_tok=in_tok,
                            cached_tok=cached_tok,
                            output_tok=out_tok,
                            extra_bash_steps=extra_steps,
                        )
                        if agent == "claude_code"
                        else _codex_stream(
                            target_path,
                            draft_code,
                            final_code,
                            input_tok=in_tok,
                            cached_tok=cached_tok,
                            output_tok=out_tok,
                            extra_cmd_steps=extra_steps,
                        )
                    )
                    runs.append(
                        {
                            "run_id": run_id,
                            "task_id": task_id,
                            "agent": agent,
                            "condition": cond,
                            "seed": seed,
                            "resolved_model_id": model_id,
                            "cli_version": cli_ver,
                            "started_at": "2026-11-28T10:00:00Z",
                            "finished_at": "2026-11-28T10:02:00Z",
                            "working_minutes": work_min,
                            "wall_minutes": wall_min,
                            "stream_lines": stream,
                            "file_writes": writes,
                        }
                    )
    return {"schema_version": "fixture_replay.v1", "runs": runs}


if __name__ == "__main__":
    out_path = Path(__file__).resolve().parent / "replay_scenarios.json"
    out_path.write_text(json.dumps(build_scenarios_dict(), indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out_path}")
