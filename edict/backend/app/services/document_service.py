"""文档服务层 — PRD 等文档按模块拆分存储、查询。

模块级权限控制：沙箱内 agent 只能查询自己用户故事所属模块的文档。
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.document import TaskDocument

log = logging.getLogger("edict.document_service")


class DocumentService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_document(
        self,
        task_id: str | uuid.UUID,
        module: str,
        doc_type: str,
        title: str,
        content: str,
        created_by: str = "",
        storage_path: str | None = None,
        meta: dict | None = None,
    ) -> TaskDocument:
        """创建或更新文档（同一 task + module + doc_type 唯一）。"""
        task_uuid = uuid.UUID(str(task_id)) if isinstance(task_id, str) else task_id

        # 查询是否已存在
        stmt = select(TaskDocument).where(
            TaskDocument.task_id == task_uuid,
            TaskDocument.module == module,
            TaskDocument.doc_type == doc_type,
        )
        existing = (await self.db.execute(stmt)).scalar_one_or_none()

        content_hash = hashlib.sha256(content.encode()).hexdigest()[:64]

        if existing:
            existing.title = title
            existing.content = content
            existing.content_hash = content_hash
            existing.storage_path = storage_path
            existing.updated_by = created_by
            existing.meta = meta or existing.meta or {}
            await self.db.flush()
            log.info(f"Updated document {existing.doc_id} for task {task_id} module {module}")
            return existing

        doc = TaskDocument(
            task_id=task_uuid,
            module=module,
            doc_type=doc_type,
            title=title,
            content=content,
            storage_path=storage_path,
            content_hash=content_hash,
            created_by=created_by,
            meta=meta or {},
        )
        self.db.add(doc)
        await self.db.flush()
        log.info(f"Created document {doc.doc_id} for task {task_id} module {module}")
        return doc

    async def batch_create_modules(
        self,
        task_id: str | uuid.UUID,
        modules: dict[str, str],
        doc_type: str = "prd",
        created_by: str = "",
    ) -> list[TaskDocument]:
        """批量创建模块文档。

        modules: {"AUTH": "认证模块 PRD 内容...", "PAY": "支付模块 PRD 内容..."}
        """
        docs = []
        for module, content in modules.items():
            doc = await self.create_document(
                task_id=task_id,
                module=module,
                doc_type=doc_type,
                title=f"{module} 模块文档",
                content=content,
                created_by=created_by,
            )
            docs.append(doc)
        await self.db.commit()
        return docs

    async def get_document(
        self,
        task_id: str | uuid.UUID,
        module: str,
        doc_type: str = "prd",
    ) -> TaskDocument | None:
        """获取指定模块的文档。"""
        task_uuid = uuid.UUID(str(task_id)) if isinstance(task_id, str) else task_id
        stmt = select(TaskDocument).where(
            TaskDocument.task_id == task_uuid,
            TaskDocument.module == module,
            TaskDocument.doc_type == doc_type,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def list_documents(
        self,
        task_id: str | uuid.UUID,
        doc_type: str | None = None,
        module: str | None = None,
    ) -> list[TaskDocument]:
        """列出任务的所有文档，可按类型和模块过滤。

        沙箱内 agent 调用时必须传 module 参数，
        只返回该模块的文档，不泄露其他模块信息。
        """
        task_uuid = uuid.UUID(str(task_id)) if isinstance(task_id, str) else task_id
        stmt = select(TaskDocument).where(TaskDocument.task_id == task_uuid)
        if doc_type:
            stmt = stmt.where(TaskDocument.doc_type == doc_type)
        if module:
            stmt = stmt.where(TaskDocument.module == module)
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def delete_document(self, doc_id: str | uuid.UUID) -> bool:
        """删除文档。"""
        doc_uuid = uuid.UUID(str(doc_id)) if isinstance(doc_id, str) else doc_id
        stmt = select(TaskDocument).where(TaskDocument.doc_id == doc_uuid)
        doc = (await self.db.execute(stmt)).scalar_one_or_none()
        if doc:
            await self.db.delete(doc)
            await self.db.flush()
            return True
        return False
