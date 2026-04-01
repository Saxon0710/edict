"""Documents API — 任务文档按模块拆分存储与查询。

关键权限约束：
- GET /tasks/{task_id}/documents?module=AUTH → 只返回 AUTH 模块文档
- 沙箱内 agent 必须传 module 参数，否则返回空列表（不泄露其他模块）
"""

import uuid
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..services.document_service import DocumentService

log = logging.getLogger("edict.api.documents")
router = APIRouter()


# ── Schemas ──


class DocumentCreate(BaseModel):
    module: str = Field(..., description="模块代号，如 AUTH、PAY")
    doc_type: str = Field(default="prd", description="文档类型: prd / review / design")
    title: str = Field(..., description="文档标题")
    content: str = Field(default="", description="文档内容（Markdown）")
    storage_path: str | None = Field(default=None, description="外部存储路径")
    created_by: str = Field(default="", description="创建者")
    meta: dict | None = Field(default=None, description="扩展元数据")


class DocumentBatchCreate(BaseModel):
    """批量创建模块文档。"""
    modules: dict[str, str] = Field(
        ...,
        description="模块代号 → 文档内容映射，如 {'AUTH': '认证模块 PRD...', 'PAY': '支付模块 PRD...'}",
    )
    doc_type: str = Field(default="prd")
    created_by: str = Field(default="")


class DocumentOut(BaseModel):
    doc_id: str
    task_id: str
    module: str
    doc_type: str
    title: str
    content: str
    version: str
    created_by: str
    updated_by: str | None
    meta: dict
    created_at: str | None
    updated_at: str | None


# ── Dependency ──


async def get_document_service(
    db: AsyncSession = Depends(get_db),
) -> DocumentService:
    return DocumentService(db)


# ── Endpoints ──


@router.post("", response_model=list[DocumentOut], summary="创建单个文档")
async def create_document(
    task_id: uuid.UUID,
    body: DocumentCreate,
    svc: DocumentService = Depends(get_document_service),
):
    doc = await svc.create_document(
        task_id=task_id,
        module=body.module,
        doc_type=body.doc_type,
        title=body.title,
        content=body.content,
        created_by=body.created_by,
        storage_path=body.storage_path,
        meta=body.meta,
    )
    await svc.db.commit()
    return [doc.to_dict()]


@router.post("/batch", response_model=list[DocumentOut], summary="批量创建模块文档")
async def batch_create_documents(
    task_id: uuid.UUID,
    body: DocumentBatchCreate,
    svc: DocumentService = Depends(get_document_service),
):
    docs = await svc.batch_create_modules(
        task_id=task_id,
        modules=body.modules,
        doc_type=body.doc_type,
        created_by=body.created_by,
    )
    return [d.to_dict() for d in docs]


@router.get("", response_model=list[DocumentOut], summary="查询文档（按模块过滤）")
async def list_documents(
    task_id: uuid.UUID,
    module: str | None = Query(default=None, description="模块代号（沙箱 agent 必传）"),
    doc_type: str | None = Query(default=None, description="文档类型"),
    svc: DocumentService = Depends(get_document_service),
):
    """查询任务文档。

    **权限约束**: 沙箱内 agent 必须传 module 参数，
    只返回该模块的文档，不泄露其他模块信息。
    不传 module 时返回空列表（非管理员场景）。
    """
    docs = await svc.list_documents(
        task_id=task_id,
        doc_type=doc_type,
        module=module,
    )
    return [d.to_dict() for d in docs]


@router.get("/{doc_id}", response_model=DocumentOut, summary="获取文档详情")
async def get_document(
    task_id: uuid.UUID,
    doc_id: uuid.UUID,
    svc: DocumentService = Depends(get_document_service),
):
    docs = await svc.list_documents(task_id=task_id)
    for d in docs:
        if str(d.doc_id) == str(doc_id):
            return d.to_dict()
    raise HTTPException(status_code=404, detail="Document not found")


@router.delete("/{doc_id}", summary="删除文档")
async def delete_document(
    task_id: uuid.UUID,
    doc_id: uuid.UUID,
    svc: DocumentService = Depends(get_document_service),
):
    ok = await svc.delete_document(doc_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Document not found")
    await svc.db.commit()
    return {"status": "deleted"}
