"""Check offline synthetic measurements against the actual API and a fixture provider."""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.chat.agent_context import compact_agent_turns
from app.chat.budget import ChatTurn
from app.chat.provider import DeltaEvent, DoneEvent, StreamEvent, _serialize_message
from app.chat.service import get_chat_provider
from app.evals.compact_benchmark import (
    MODEL,
    TOOLS,
    Scenario,
    build_scenarios,
    main,
    measure_scenario,
)
from app.models import ModelConfig
from tests.test_security_regression import FixtureProvider, account, protected_app  # noqa: F401


@pytest.mark.parametrize("case", build_scenarios(), ids=lambda c: c.name)
async def test_benchmark_matches_actual_gateway_headers(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    case: Scenario,
) -> None:
    app, _ = protected_app
    requests: list[tuple[list[ChatTurn], list[dict[str, Any]] | None]] = []

    class Provider:
        async def stream_chat(
            self,
            model: ModelConfig,
            messages: list[ChatTurn],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            requests.append((messages, tools))
            yield DeltaEvent(content="fixture result")
            # Arbitrary fixture usage, deliberately not the measured estimate.
            yield DoneEvent(prompt_tokens=42, completion_tokens=3, finish_reason="stop")

    app.dependency_overrides[get_chat_provider] = lambda: Provider()
    calculated = measure_scenario(case)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "offline-benchmark")
        for index, measurement in enumerate(calculated.requests):
            turns = list(case.turns[: measurement.turn_count])
            expected, saved = compact_agent_turns(turns, MODEL)
            stream = index == calculated.request_count_per_profile - 1
            payload = {
                "model": MODEL,
                "messages": [_serialize_message(t) for t in turns],
                "tools": TOOLS,
                "stream": stream,
                "max_tokens": 128,
                "stream_options": {"include_usage": True} if stream else None,
            }
            for path, sent_turns, estimated in (
                ("/v1/chat/completions", turns, measurement.standard_input_estimate),
                ("/v1/compact/chat/completions", expected, measurement.compact_input_estimate),
            ):
                response = await client.post(path, json=payload, headers=headers)
                assert response.status_code == 200, response.text
                assert response.headers["X-Harness-Cache"] == "MISS"
                assert requests[-1] == (sent_turns, TOOLS)
                assert int(response.headers["X-Harness-Estimated-Input"]) == estimated
                assert int(response.headers["X-Harness-Estimated-System"]) == (
                    measurement.system_tokens_estimate
                )
                assert int(response.headers["X-Harness-Estimated-Tools"]) == (
                    measurement.tool_schema_tokens_estimate
                )
                if path.startswith("/v1/compact"):
                    assert int(response.headers["X-Harness-Context-Saved-Estimate"]) == saved
                    assert saved == measurement.saved_estimate
                if stream:
                    assert "[DONE]" in response.text
                else:
                    assert response.json()["usage"]["prompt_tokens"] == 42
        assert len(requests) == 2 * calculated.request_count_per_profile


def test_benchmark_json_is_deterministic_and_honest(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["compact_benchmark", "--json"])
    main()
    first = capsys.readouterr().out
    main()
    assert capsys.readouterr().out == first
    report = json.loads(first)
    assert report["provider_calls"] == 0
    assert report["measurement"] == "synthetic_local_input_estimate"
    scenarios = {s["name"]: s for s in report["scenarios"]}
    assert scenarios["small_unique"]["saved_estimate"] == 0
    assert scenarios["different_arguments_and_mutating_results"]["saved_estimate"] == 0
    for name in ("repeated_workspace", "repeated_read", "mixed_changed_and_mutating"):
        assert scenarios[name]["saved_estimate"] > 0
    for scenario in scenarios.values():
        assert (
            scenario["standard_input_estimate"] - scenario["compact_input_estimate"]
            == (scenario["saved_estimate"])
        )
        assert scenario["request_count_per_profile"] == len(scenario["requests"])
