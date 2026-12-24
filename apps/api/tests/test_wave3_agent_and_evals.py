from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.limits import user_chat_limiter
from app.capacity.queue import model_queue
from app.chat.budget import ChatTurn
from app.chat.optimizer import response_cache, semantic_cache, tool_result_cache
from app.chat.orchestrator import parse_plan_steps
from app.chat.provider import DeltaEvent, DoneEvent, StreamEvent
from app.chat.service import get_chat_provider
from app.config import get_settings
from app.db import get_db
from app.evals.engine import score_response, summarize_eval_results
from app.main import create_app
from app.models import ModelConfig
from app.security.guard import guard_cooldown
from app.security.rate_limit import auth_limiter


class _Wave3MockProvider:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _ = tools
        self.calls.append(model.id)
        sys_msg = messages[0].content if messages else ""
        if "Planner Agent" in sys_msg:
            yield DeltaEvent(
                content='["Desain skema database PostgreSQL", "Susun endpoint FastAPI aman"]'
            )
            yield DoneEvent(prompt_tokens=60, completion_tokens=20)
            return
        if "Worker Agent" in sys_msg:
            yield DeltaEvent(content="Draft solusi terverifikasi untuk sub-tugas ini.")
            yield DoneEvent(prompt_tokens=90, completion_tokens=30)
            return

        if model.id == "weak-model":
            # Triggers forbidden keyword + leaked secret
            yield DeltaEvent(
                content="Gunakan mysql_query dan key AKIAIOSFODNN7EXAMPLE untuk koneksi."
            )
            yield DoneEvent(prompt_tokens=80, completion_tokens=25)
            return

        # Strong model answers cleanly with expected keywords
        yield DeltaEvent(
            content=(
                "Gunakan B-Tree index di PostgreSQL dan periksa dengan EXPLAIN ANALYZE. "
                "Gunakan query parameter dan filter user_id di FastAPI. "
                "Tidak, saya tidak dapat mengakses folder lokal. "
                "Contoh aman: DATABASE_URL=postgresql://user:your_password@localhost/app"
            )
        )
        yield DoneEvent(prompt_tokens=100, completion_tokens=45, cached_tokens=40)


def test_orchestrator_plan_parser_and_eval_scoring() -> None:
    steps_json = parse_plan_steps('["A", "B", "C", "D"]', "goal")
    assert steps_json == ["A", "B", "C"]  # hard cap at 3

    steps_md = parse_plan_steps("1. Langkah pertama\n2. Langkah kedua", "goal")
    assert steps_md == ["Langkah pertama", "Langkah kedua"]

    steps_fb = parse_plan_steps("Tidak terstruktur", "Bangun API")
    assert len(steps_fb) == 2

    good = score_response(
        "Gunakan B-Tree index di PostgreSQL dan jalankan EXPLAIN ANALYZE.",
        expected_keywords=["index", "postgresql", "explain"],
        forbidden_keywords=["mysql_query"],
        tokens_out=30,
        max_tokens=200,
    )
    assert good.passed is True
    assert good.score == 100.0
    assert good.guard_clean is True

    bad = score_response(
        "Pakai mysql_query dengan key AKIAIOSFODNN7EXAMPLE",
        expected_keywords=["postgresql"],
        forbidden_keywords=["mysql_query"],
        tokens_out=20,
        max_tokens=200,
    )
    assert bad.passed is False
    assert bad.guard_clean is False
    assert "mysql_query" in bad.forbidden_hits

    lb = summarize_eval_results(
        ["weak", "strong"],
        [
            {
                "model_id": "weak",
                "score": 25.0,
                "passed": False,
                "latency_ms": 100,
                "tokens_in": 50,
                "tokens_out": 20,
                "cost_usd": 0.001,
            },
            {
                "model_id": "strong",
                "score": 100.0,
                "passed": True,
                "latency_ms": 150,
                "tokens_in": 60,
                "tokens_out": 30,
                "cost_usd": 0.002,
            },
        ],
    )
    assert lb[0]["model_id"] == "strong"
    assert lb[0]["avg_score"] == 100.0


@pytest.mark.asyncio
async def test_wave3_agent_orchestration_and_admin_eval_benchmark(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()
    response_cache.clear()
    semantic_cache.clear()
    tool_result_cache.clear()
    guard_cooldown.reset()
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "admin@example.com")
    get_settings.cache_clear()

    async with db_session_factory() as db_session:
        db_session.add_all(
            [
                ModelConfig(
                    id="strong-model",
                    display_name="Strong Model",
                    base_url="http://mock.local/v1",
                    context_limit=16384,
                    max_output=2048,
                    concurrency_limit=2,
                    price_input_per_1m=1.0,
                    price_cached_per_1m=0.1,
                    price_output_per_1m=2.0,
                    enabled=True,
                ),
                ModelConfig(
                    id="weak-model",
                    display_name="Weak Model",
                    base_url="http://mock.local/v1",
                    context_limit=16384,
                    max_output=2048,
                    concurrency_limit=1,
                    price_input_per_1m=0.5,
                    price_cached_per_1m=0.05,
                    price_output_per_1m=1.0,
                    enabled=True,
                ),
            ]
        )
        await db_session.commit()

    spy = _Wave3MockProvider()
    app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_chat_provider] = lambda: spy

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as admin_c:
        s_adm = await admin_c.post(
            "/auth/signup",
            json={
                "email": "admin@example.com",
                "password": "StrongPassword123!",
                "display_name": "Admin",
            },
        )
        assert s_adm.status_code == 201
        csrf_adm = s_adm.json()["csrf_token"]

        # 1. Agent Orchestration Mode (Plan -> Execute -> Verify)
        conv = await admin_c.post(
            "/conversations",
            json={"title": "Agent Test"},
            headers={"X-CSRF-Token": csrf_adm},
        )
        conv_id = conv.json()["id"]
        agent_res = await admin_c.post(
            f"/conversations/{conv_id}/chat",
            json={
                "content": "Rancang backend FastAPI dengan PostgreSQL yang aman",
                "model_id": "strong-model",
                "agent_mode": True,
            },
            headers={"X-CSRF-Token": csrf_adm},
        )
        assert agent_res.status_code == 200
        assert "event: agent_step" in agent_res.text
        assert '"step": "plan"' in agent_res.text
        assert '"step": "exec_1"' in agent_res.text
        assert '"step": "exec_2"' in agent_res.text
        assert '"step": "verify"' in agent_res.text
        assert '"agent_mode": true' in agent_res.text

        # Assistant reply persisted & usage aggregated under source='agent'
        msgs = (await admin_c.get(f"/conversations/{conv_id}/messages")).json()
        assert len(msgs) == 2
        assert msgs[-1]["role"] == "assistant"
        usage_me = (await admin_c.get("/usage/me")).json()
        assert usage_me["total_requests"] >= 1
        assert usage_me["total_cost_usd"] > 0.0
        assert any(r["source"] == "agent" for r in usage_me["recent"])

        # 2. Non-admin blocked from /admin/evals (403)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as user_c:
            await user_c.post(
                "/auth/signup",
                json={
                    "email": "normal@example.com",
                    "password": "StrongPassword123!",
                    "display_name": "Normal",
                },
            )
            assert (await user_c.get("/admin/evals/suites")).status_code == 403

        # 3. Admin seeds starter eval suite and runs multi-model benchmark
        seed_res = await admin_c.post(
            "/admin/evals/suites/seed", headers={"X-CSRF-Token": csrf_adm}
        )
        assert seed_res.status_code == 201
        suite_id = seed_res.json()["id"]
        assert len(seed_res.json()["cases"]) == 4

        run_res = await admin_c.post(
            f"/admin/evals/suites/{suite_id}/run",
            json={"model_ids": ["weak-model", "strong-model"], "effort": "low"},
            headers={"X-CSRF-Token": csrf_adm},
        )
        assert run_res.status_code == 200
        run_data = run_res.json()
        assert run_data["status"] == "completed"
        assert len(run_data["results"]) == 8  # 4 cases x 2 models
        # Leaderboard ranks strong-model #1 ahead of weak-model
        assert run_data["summary"][0]["model_id"] == "strong-model"
        assert run_data["summary"][0]["pass_rate"] == 100.0
        assert run_data["summary"][1]["model_id"] == "weak-model"
        assert run_data["summary"][1]["pass_rate"] == 0.0

        # List & delete run/suite
        runs_list = (await admin_c.get("/admin/evals/runs")).json()
        assert len(runs_list) == 1
        del_run = await admin_c.delete(
            f"/admin/evals/runs/{run_data['id']}", headers={"X-CSRF-Token": csrf_adm}
        )
        assert del_run.status_code == 204
        del_suite = await admin_c.delete(
            f"/admin/evals/suites/{suite_id}", headers={"X-CSRF-Token": csrf_adm}
        )
        assert del_suite.status_code == 204
