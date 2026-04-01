"""User Stories API — 用户故事 CRUD + 状态管理。

编号规则: {模块代号}-US-{序号}，如 AUTH-US-001。
沙箱内 agent 通过 story_code 查询故事 + 获取对应模块文档。
"""

import uuid
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..services.story_service import StoryService
from ..services.document_service import DocumentService
from ..models.user_story import StoryStatus

log = logging.getLogger("edict.api.stories")
router = APIRouter()


# ── Schemas ──


class StoryCreate(BaseModel):
    module: str = Field(..., description="模块代号")
    title: str = Field(..., description="故事标题")
    description: str = Field(default="", description="故事描述 + 验收标准")
    priority: str = Field(default="normal", description="优先级: low/normal/high/urgent")
    assigned_to: str | None = Field(default=None, description="分配的部/agent")
    created_by: str = Field(default="")
    meta: dict | None = None


class StoryBatchCreate(BaseModel):
    stories: list[StoryCreate] = Field(..., description="用户故事列表")
    created_by: str = Field(default="")


class StoryStatusUpdate(BaseModel):
    status: str = Field(..., description="新状态: todo/doing/done/cancelled")
    output: str | None = Field(default=None, description="产出/结果")
    updated_by: str = Field(default="")


class StoryAssign(BaseModel):
    assigned_to: str = Field(..., description="分配的部/agent")


class StoryOut(BaseModel):
    story_id: str
    task_id: str
    module: str
    seq: int
    story_code: str
    title: str
    description: str
    status: str
    priority: str
    assigned_to: str | None
    created_by: str
    output: str | None
    completed_at: str | None
    meta: dict
    created_at: str | None
    updated_at: str | None


class StoryContextOut(BaseModel):
    """沙箱内 agent 查询上下文 — 故事 + 对应模块文档。"""
    story: StoryOut
    module_document: dict | None = None


# ── Dependencies ──


async def get_story_service(
    db: AsyncSession = Depends(get_db),
) -> StoryService:
    return StoryService(db)


async def get_doc_service(
    db: AsyncSession = Depends(get_db),
) -> DocumentService:
    return DocumentService(db)


# ── Endpoints ──


@router.post("", response_model=list[StoryOut], summary="批量创建用户故事")
async def create_stories(
    task_id: uuid.UUID,
    body: StoryBatchCreate,
    svc: StoryService = Depends(get_story_service),
):
    stories_data = [s.model_dump() for s in body.stories]
    stories = await svc.batch_create_stories(
        task_id=task_id,
        stories=stories_data,
        created_by=body.created_by,
    )
    return [s.to_dict() for s in stories]


@router.get("", response_model=list[StoryOut], summary="列出用户故事")
async def list_stories(
    task_id: uuid.UUID,
    module: str | None = Query(default=None, description="按模块过滤"),
    status: str | None = Query(default=None, description="按状态过滤"),
    assigned_to: str | None = Query(default=None, description="按分配过滤"),
    svc: StoryService = Depends(get_story_service),
):
    status_enum = None
    if status:
        try:
            status_enum = StoryStatus(status)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")

    stories = await svc.list_stories(
        task_id=task_id,
        module=module,
        status=status_enum,
        assigned_to=assigned_to,
    )
    return [s.to_dict() for s in stories]


@router.get("/context/{story_code}", response_model=StoryContextOut, summary="获取故事上下文（沙箱内 agent 使用）")
async def get_story_context(
    task_id: uuid.UUID,
    story_code: str,
    story_svc: StoryService = Depends(get_story_service),
    doc_svc: DocumentService = Depends(get_doc_service),
):
    """沙箱内 agent 通过 story_code 获取完整上下文：

    1. 用户故事详情
    2. 该模块的 PRD 文档（仅此模块，不泄露其他模块）
    """
    story = await story_svc.get_story_by_code(task_id, story_code)
    if not story:
        raise HTTPException(status_code=404, detail=f"Story {story_code} not found")

    # 只返回该故事所属模块的文档
    module_docs = await doc_svc.list_documents(
        task_id=task_id,
        module=story.module,
    )
    module_doc = module_docs[0].to_dict() if module_docs else None

    return StoryContextOut(
        story=StoryOut(**story.to_dict()),
        module_document=module_doc,
    )


@router.get("/{story_id}", response_model=StoryOut, summary="获取用户故事详情")
async def get_story(
    task_id: uuid.UUID,
    story_id: uuid.UUID,
    svc: StoryService = Depends(get_story_service),
):
    story = await svc.get_story(story_id)
    if not story or str(story.task_id) != str(task_id):
        raise HTTPException(status_code=404, detail="Story not found")
    return story.to_dict()


@router.patch("/{story_id}/status", response_model=StoryOut, summary="更新故事状态")
async def update_story_status(
    task_id: uuid.UUID,
    story_id: uuid.UUID,
    body: StoryStatusUpdate,
    svc: StoryService = Depends(get_story_service),
):
    try:
        status_enum = StoryStatus(body.status)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid status: {body.status}")

    story = await svc.update_status(
        story_id=story_id,
        status=status_enum,
        output=body.output,
    )
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")
    await svc.db.commit()
    return story.to_dict()


@router.patch("/{story_id}/assign", response_model=StoryOut, summary="分配故事")
async def assign_story(
    task_id: uuid.UUID,
    story_id: uuid.UUID,
    body: StoryAssign,
    svc: StoryService = Depends(get_story_service),
):
    story = await svc.assign_story(story_id, body.assigned_to)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")
    await svc.db.commit()
    return story.to_dict()
