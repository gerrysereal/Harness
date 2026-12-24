import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.provider import ChatProvider
from app.chat.service import get_chat_provider
from app.db import get_db
from app.evals.engine import STARTER_SUITE_CASES, run_eval_case, summarize_eval_results
from app.models import EvalRun, EvalSuite, ModelConfig, User
from app.schemas.eval_qa import EvalRunOut, EvalRunRequest, EvalSuiteCreate, EvalSuiteOut
from app.security.deps import require_admin, require_admin_csrf

router = APIRouter(prefix="/admin/evals", tags=["admin-evals"])


def _to_suite_out(suite: EvalSuite) -> EvalSuiteOut:
    try:
        cases = json.loads(suite.cases_json)
    except json.JSONDecodeError:
        cases = []
    return EvalSuiteOut(
        id=suite.id,
        name=suite.name,
        description=suite.description,
        cases=cases if isinstance(cases, list) else [],
        created_at=suite.created_at,
    )


def _to_run_out(run: EvalRun, suite_name: str = "") -> EvalRunOut:
    def _parse(raw: str) -> list:  # type: ignore[type-arg]
        try:
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    return EvalRunOut(
        id=run.id,
        suite_id=run.suite_id,
        suite_name=suite_name,
        model_ids=[str(x) for x in _parse(run.model_ids_json)],
        status=run.status,
        summary=_parse(run.summary_json),
        results=_parse(run.results_json),
        created_at=run.created_at,
    )


@router.get("/suites", response_model=list[EvalSuiteOut])
async def list_eval_suites(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[EvalSuiteOut]:
    rows = (await db.scalars(select(EvalSuite).order_by(EvalSuite.created_at.desc()))).all()
    return [_to_suite_out(s) for s in rows]


@router.post("/suites", response_model=EvalSuiteOut, status_code=status.HTTP_201_CREATED)
async def create_eval_suite(
    payload: EvalSuiteCreate,
    admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> EvalSuiteOut:
    suite = EvalSuite(
        name=payload.name.strip(),
        description=payload.description.strip(),
        cases_json=json.dumps([c.model_dump() for c in payload.cases], ensure_ascii=False),
        created_by=admin.id,
    )
    db.add(suite)
    await db.commit()
    await db.refresh(suite)
    return _to_suite_out(suite)


@router.post("/suites/seed", response_model=EvalSuiteOut, status_code=status.HTTP_201_CREATED)
async def seed_starter_suite(
    admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> EvalSuiteOut:
    suite = EvalSuite(
        name="Harness Quality & Coding Benchmark (ID/EN)",
        description=(
            "Uji kualitas coding SQL/FastAPI, anti-halusinasi, dan keamanan output AI Guard."
        ),
        cases_json=json.dumps(STARTER_SUITE_CASES, ensure_ascii=False),
        created_by=admin.id,
    )
    db.add(suite)
    await db.commit()
    await db.refresh(suite)
    return _to_suite_out(suite)


@router.delete("/suites/{suite_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_eval_suite(
    suite_id: uuid.UUID,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    suite = await db.get(EvalSuite, suite_id)
    if suite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Eval suite not found")
    await db.delete(suite)
    await db.commit()


@router.post("/suites/{suite_id}/run", response_model=EvalRunOut)
async def run_eval_suite(
    suite_id: uuid.UUID,
    payload: EvalRunRequest,
    admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
    provider: ChatProvider = Depends(get_chat_provider),
) -> EvalRunOut:
    suite = await db.get(EvalSuite, suite_id)
    if suite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Eval suite not found")
    cases = json.loads(suite.cases_json)
    if not isinstance(cases, list) or not cases:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Suite tidak memiliki kasus uji"
        )

    models = list(
        (
            await db.scalars(
                select(ModelConfig).where(
                    ModelConfig.id.in_(payload.model_ids),
                    ModelConfig.enabled.is_(True),
                )
            )
        ).all()
    )
    model_map = {m.id: m for m in models}
    ordered_models = [model_map[mid] for mid in payload.model_ids if mid in model_map]
    if not ordered_models:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Model terpilih tidak ditemukan/aktif"
        )

    # Detach ORM objects before upstream provider calls so DB transactions don't stay open
    suite_name = suite.name
    suite_uuid = suite.id
    admin_id = admin.id
    eval_model_ids = [m.id for m in ordered_models]
    db.expunge_all()
    await db.rollback()

    results = []
    for model in ordered_models:
        for case in cases:
            res = await run_eval_case(provider, model, case, effort=payload.effort)
            results.append(res)

    summary = summarize_eval_results(eval_model_ids, results)
    run_row = EvalRun(
        suite_id=suite_uuid,
        model_ids_json=json.dumps(eval_model_ids, ensure_ascii=False),
        status="completed",
        summary_json=json.dumps(summary, ensure_ascii=False),
        results_json=json.dumps(results, ensure_ascii=False),
        created_by=admin_id,
    )
    db.add(run_row)
    await db.commit()
    await db.refresh(run_row)
    return _to_run_out(run_row, suite_name=suite_name)


@router.get("/runs", response_model=list[EvalRunOut])
async def list_eval_runs(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[EvalRunOut]:
    suites = {s.id: s.name for s in (await db.scalars(select(EvalSuite))).all()}
    runs = (await db.scalars(select(EvalRun).order_by(EvalRun.created_at.desc()).limit(25))).all()
    return [_to_run_out(r, suite_name=suites.get(r.suite_id, "")) for r in runs]


@router.delete("/runs/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_eval_run(
    run_id: uuid.UUID,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    run = await db.get(EvalRun, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Eval run not found")
    await db.delete(run)
    await db.commit()
