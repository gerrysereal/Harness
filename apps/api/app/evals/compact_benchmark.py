"""Deterministic, synthetic coding-context benchmark; no network or model calls.

Run from apps/api: python -m app.evals.compact_benchmark [--json]
The API fixture tests check these estimates against the actual gateway headers.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from typing import Any

from app.chat.agent_context import compact_agent_turns
from app.chat.budget import ChatTurn, count_tokens, count_turn_tokens

MODEL = "fixture"
SYSTEM = ChatTurn(
    "system", "Work only in the requested files. Preserve existing tests and report results."
)
FILES = "\n".join(f"src/module_{i:03d}.rs" for i in range(72))
RESULT = "\n".join(f"pub const ITEM_{i:03d}: u32 = {i};" for i in range(64))
ARGS = '{"path":"src/lib.rs"}'

# Synthetic schemas, not a copy of Cline's tool definitions. Identical for both
# profiles. The gateway includes schemas in its input estimate on every call.
TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {field: {"type": "string"} for field in fields},
                "required": fields,
                "additionalProperties": False,
            },
        },
    }
    for name, description, fields in (
        ("read_file", "Read the content of a file.", ["path"]),
        ("list_files", "List files in the specified workspace directory.", ["path"]),
        ("execute_command", "Run a local test command with user approval.", ["command"]),
        ("write_to_file", "Write file contents with user approval.", ["path", "content"]),
        ("attempt_completion", "Report the task outcome.", ["result"]),
    )
]


@dataclass(frozen=True)
class Change:
    index: int  # zero based internally; reference is one based in compact text
    reference: int
    keep: tuple[str, ...] = ()


@dataclass(frozen=True)
class Scenario:
    name: str
    turns: tuple[ChatTurn, ...]
    request_ends: tuple[int, ...]
    changes: tuple[Change, ...] = ()


@dataclass(frozen=True)
class RequestMeasurement:
    turn_count: int
    standard_input_estimate: int
    compact_input_estimate: int
    saved_estimate: int
    system_tokens_estimate: int
    tool_schema_tokens_estimate: int


@dataclass(frozen=True)
class ScenarioMeasurement:
    name: str
    request_count_per_profile: int
    standard_input_estimate: int
    compact_input_estimate: int
    saved_estimate: int
    saved_percent_estimate: float
    peak_standard_input_estimate: int
    peak_compact_input_estimate: int
    requests: tuple[RequestMeasurement, ...]


def snapshot(note: str, files: str = FILES) -> ChatTurn:
    return ChatTurn(
        "user",
        f"Task update {note}\n<environment_details>\n"
        f"# Current Working Directory (fixture) Files\n{files}\n\n"
        f"# Current Time\n{note}\n</environment_details>",
    )


def tool_pair(
    call_id: str, *, name: str = "read_file", args: str = ARGS, result: str = RESULT
) -> tuple[ChatTurn, ChatTurn]:
    return (
        ChatTurn(
            "assistant",
            "",
            tool_calls=(
                {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}},
            ),
        ),
        ChatTurn("tool", result, tool_call_id=call_id),
    )


def build_scenarios() -> tuple[Scenario, ...]:
    small = Scenario(
        "small_unique",
        (
            SYSTEM,
            snapshot("first", "src/lib.rs"),
            *tool_pair("a", result="pub fn add() {}"),
            ChatTurn("user", "Preserve the original test."),
        ),
        (2, 4, 5),
    )
    workspace = Scenario(
        "repeated_workspace",
        (
            SYSTEM,
            snapshot("first"),
            ChatTurn("assistant", "Read the requested scope."),
            snapshot("second"),
            ChatTurn("assistant", "Check the test output."),
            snapshot("third"),
            ChatTurn("assistant", "Prepare the final result."),
            snapshot("fourth"),
        ),
        (2, 4, 6, 8),
        tuple(
            Change(i, 2, (f"Task update {note}", f"# Current Time\n{note}"))
            for i, note in ((3, "second"), (5, "third"), (7, "fourth"))
        ),
    )
    repeated_read = Scenario(
        "repeated_read",
        (
            SYSTEM,
            ChatTurn("user", "Read the file and verify again."),
            *tool_pair("r1"),
            ChatTurn("user", "Check the same file."),
            *tool_pair("r2"),
            ChatTurn("user", "Confirm the current file content."),
            *tool_pair("r3"),
        ),
        (2, 4, 7, 10),
        (Change(6, 4), Change(9, 4)),
    )
    mixed = Scenario(
        "mixed_changed_and_mutating",
        (
            SYSTEM,
            snapshot("first"),
            *tool_pair("m1"),
            snapshot("second"),
            *tool_pair("m2"),
            snapshot("third", FILES + "\nsrc/new.rs"),
            *tool_pair("m3", result=RESULT + "\nUnique edit: pub const NEW: u32 = 1;"),
            ChatTurn("user", "Run the existing tests."),
            *tool_pair("m4", name="execute_command", args='{"command":"cargo test --quiet"}'),
            ChatTurn("user", "Check the test result again."),
            *tool_pair("m5", name="execute_command", args='{"command":"cargo test --quiet"}'),
            ChatTurn("user", "Keep all unique changes."),
        ),
        (2, 4, 7, 10, 13, 17),
        (Change(4, 2, ("Task update second", "# Current Time\nsecond")), Change(6, 4)),
    )
    unique = Scenario(
        "different_arguments_and_mutating_results",
        (
            SYSTEM,
            ChatTurn("user", "Read two different files and run tests."),
            *tool_pair("u1"),
            *tool_pair("u2", args='{"path":"src/other.rs"}'),
            *tool_pair("u3", name="execute_command", args='{"command":"cargo test --quiet"}'),
            *tool_pair("u4", name="execute_command", args='{"command":"cargo test --quiet"}'),
        ),
        (2, 4, 6, 8, 10),
    )
    return small, workspace, repeated_read, mixed, unique


def _estimate(turns: list[ChatTurn]) -> tuple[int, int, int]:
    system = sum(count_turn_tokens(t, MODEL) for t in turns if t.role == "system")
    history = sum(count_turn_tokens(t, MODEL) for t in turns if t.role != "system")
    tools = count_tokens(json.dumps(TOOLS, separators=(",", ":")), MODEL)
    return system, history, tools


def measure_scenario(case: Scenario) -> ScenarioMeasurement:
    """Replay identical prefixes, checking that only specified copies change."""
    measurements: list[RequestMeasurement] = []
    previous: list[ChatTurn] = []
    for end in case.request_ends:
        original = list(case.turns[:end])
        compact, saved = compact_agent_turns(original, MODEL)
        expected = {c.index: c for c in case.changes if c.index < end}
        changed = {i for i, (a, b) in enumerate(zip(original, compact, strict=True)) if a != b}
        if changed != expected.keys() or compact[: len(previous)] != previous:
            raise RuntimeError(f"{case.name}: unexpected change or unstable prefix at {end}")
        for i, change in expected.items():
            old, new = original[i], compact[i]
            if (old.role, old.tool_calls, old.tool_call_id, old.images) != (
                new.role,
                new.tool_calls,
                new.tool_call_id,
                new.images,
            ):
                raise RuntimeError(f"{case.name}: tool or turn metadata changed at {i}")
            if f"message {change.reference};" not in new.content:
                raise RuntimeError(f"{case.name}: reference changed at {i}")
            if compact[change.reference - 1] != original[change.reference - 1]:
                raise RuntimeError(f"{case.name}: referenced first copy missing at {i}")
            if any(fragment not in new.content for fragment in change.keep):
                raise RuntimeError(f"{case.name}: dynamic metadata missing at {i}")
        system, history, tools = _estimate(original)
        c_system, c_history, c_tools = _estimate(compact)
        total, c_total = system + history + tools, c_system + c_history + c_tools
        if system != c_system or tools != c_tools or total - c_total != saved or saved < 0:
            raise RuntimeError(f"{case.name}: inconsistent input estimate at {end}")
        measurements.append(RequestMeasurement(end, total, c_total, saved, system, tools))
        previous = compact
    standard = sum(m.standard_input_estimate for m in measurements)
    compact_total = sum(m.compact_input_estimate for m in measurements)
    saved_total = standard - compact_total
    return ScenarioMeasurement(
        case.name,
        len(measurements),
        standard,
        compact_total,
        saved_total,
        round(100 * saved_total / standard, 2) if standard else 0.0,
        max(m.standard_input_estimate for m in measurements),
        max(m.compact_input_estimate for m in measurements),
        tuple(measurements),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit per-request JSON measurements")
    args = parser.parse_args()
    rows = [measure_scenario(case) for case in build_scenarios()]
    if args.json:
        print(
            json.dumps(
                {
                    "measurement": "synthetic_local_input_estimate",
                    "provider_calls": 0,
                    "note": "Not provider billing, model quality, or a real Cline workload.",
                    "scenarios": [asdict(row) for row in rows],
                },
                indent=2,
            )
        )
        return
    print("Offline synthetic benchmark (local input estimates, provider calls: 0)")
    print(f"{'Scenario':40} {'Req':>4} {'Standard':>10} {'Compact':>10} {'Saved':>10} {'%':>8}")
    for row in rows:
        print(
            f"{row.name:40} {row.request_count_per_profile:4} {row.standard_input_estimate:10} "
            f"{row.compact_input_estimate:10} {row.saved_estimate:10} "
            f"{row.saved_percent_estimate:8.2f}"
        )
    print("Structural checks passed; no claim about actual provider billing or model quality.")


if __name__ == "__main__":
    main()
