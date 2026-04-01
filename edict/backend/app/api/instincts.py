"""Instinct API — 本能知识库查询、统计、手动管理。

提供 REST 端点：
- GET /api/instincts — 列表查询（支持过滤）
- GET /api/instincts/stats — 统计信息
- GET /api/instincts/{id} — 详情
- POST /api/instincts/{id}/promote — 提升作用范围
- POST /api/instincts/{id}/deprecate — 废弃
- GET /api/instincts/evolution-candidates — 待进化候选
- GET /api/instincts/context/{agent} — 获取 Agent 注入上下文
"""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models.instinct import InstinctScope, InstinctStatus
from ..services.learning_service import LearningService

log = logging.getLogger("edict.api.instincts")
router = APIRouter()


# ── Schemas ──


class InstinctOut(BaseModel):
    id: str
    trigger: str
    action: str
    domain: str
    scope: str
    target_agents: list[str]
    confidence: float
    observation_count: int
    success_count: int
    failure_count: int
    evidence: list[dict]
    status: str
    parent_id: str | None = None
    child_id: str | None = None
    source_agent: str
    last_observed_agent: str
    meta: dict
    created_at: str | None = None
    updated_at: str | None = None


class InstinctStatsOut(BaseModel):
    total: int
    active: int
    draft: int
    evolving: int
    deprecated: int
    avg_confidence: float
    by_domain: dict[str, int]


class PromoteRequest(BaseModel):
    scope: str = Field(..., description="新作用范围: agent / ministry / global")
    target_agents: list[str] | None = Field(default=None, description="目标 agent 列表")


class DeprecateRequest(BaseModel):
    reason: str = Field(default="", description="废弃原因")


class InstinctContextOut(BaseModel):
    agent: str
    context: str
    instinct_count: int


# ── Dependencies ──


async def get_learning_service(
    db: AsyncSession = Depends(get_db),
) -> LearningService:
    return LearningService(db)


# ── Endpoints ──


@router.get("", response_model=list[InstinctOut], summary="列表查询本能")
async def list_instincts(
    domain: str | None = Query(default=None, description="按领域过滤"),
    scope: str | None = Query(default=None, description="按范围过滤: agent/ministry/global"),
    status: str | None = Query(default=None, description="按状态过滤"),
    source_agent: str | None = Query(default=None, description="按来源 Agent 过滤"),
    min_confidence: float | None = Query(default=None, description="最低信心度"),
    limit: int = Query(default=50, ge=0, le=50),
    offset: int = Query(default=0, ge=0),
    svc: LearningService = Depends(get_learning_service),
):
    scope_enum = None
    if scope:
        try:
            scope_enum = InstinctScope(scope)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid scope: {scope}")

    status_enum = None
    if status:
        try:
            status_enum = InstinctStatus(status)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")

    instincts = await svc.list_instincts(
        domain=domain,
        scope=scope_enum,
        status=status_enum,
        source_agent=source_agent,
        min_confidence=min_confidence,
        limit=limit,
        offset=offset,
    )
    return [i.to_dict() for i in instincts]


@router.get("/stats", response_model=InstinctStatsOut, summary="获取学习系统统计")
async def get_stats(
    svc: LearningService = Depends(get_learning_service),
):
    stats = await svc.get_stats()
    return stats


@router.get("/evolution-candidates", response_model=list[InstinctOut],
         summary="获取待进化候选本能")
async def get_evolution_candidates(
    svc: LearningService = Depends(get_learning_service),
):
    instincts = await svc.get_ready_for_evolution()
    return [i.to_dict() for i in instincts]


@router.get("/context/{agent}", response_model=InstinctContextOut,
         summary="获取 Agent 的学习注入上下文")
async def get_agent_context(
    agent: str,
    svc: LearningService = Depends(get_learning_service),
):
    context = await svc.build_instinct_context(agent)
    applicable = await svc.get_active_for_agent(agent)
    return InstinctContextOut(
        agent=agent,
        context=context,
        instinct_count=len(applicable),
    )


@router.get("/{instinct_id}", response_model=InstinctOut, summary="获取本能详情")
async def get_instinct(
    instinct_id: uuid.UUID,
    svc: LearningService = Depends(get_learning_service),
):
    instinct = await svc.get_instinct(instinct_id)
    if not instinct:
        raise HTTPException(status_code=404, detail="Instinct not found")
    return instinct.to_dict()


@router.post("/{instinct_id}/promote", response_model=InstinctOut,
             summary="提升本能作用范围")
async def promote_instinct(
    instinct_id: uuid.UUID,
    body: PromoteRequest,
    svc: LearningService = Depends(get_learning_service),
):
    try:
        new_scope = InstinctScope(body.scope)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid scope: {body.scope}")

    instinct = await svc.promote_instinct(
        instinct_id, new_scope, body.target_agents
    )
    if not instinct:
        raise HTTPException(status_code=404, detail="Instinct not found")
    await svc.db.commit()
    return instinct.to_dict()


@router.post("/{instinct_id}/deprecate", response_model=InstinctOut,
             summary="废弃本能")
async def deprecate_instinct(
    instinct_id: uuid.UUID,
    body: DeprecateRequest,
    svc: LearningService = Depends(get_learning_service),
):
    instinct = await svc.deprecate_instinct(instinct_id, body.reason)
    if not instinct:
        raise HTTPException(status_code=404, detail="Instinct not found")
    await svc.db.commit()
    return instinct.to_dict()
