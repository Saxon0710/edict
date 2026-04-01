"""TaskDocument 模型 — 任务文档（PRD、评审记录等），按模块拆分存储。"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID

from ..db import Base


class TaskDocument(Base):
    """任务文档表 — 按模块拆分，每个模块一条记录。

    太子生成 PRD 后按模块拆分存储，沙箱内 agent 只能查询自己模块的文档。
    """

    __tablename__ = "task_documents"

    doc_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id = Column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
        comment="所属任务 ID",
    )
    module = Column(
        String(64),
        nullable=False,
        comment="模块代号，如 AUTH、PAY、DEPLOY",
    )
    doc_type = Column(
        String(32),
        nullable=False,
        default="prd",
        comment="文档类型: prd / review / design",
    )
    title = Column(
        String(256),
        nullable=False,
        comment="文档标题",
    )
    content = Column(
        Text,
        nullable=False,
        default="",
        comment="文档内容（Markdown 格式）",
    )
    storage_path = Column(
        String(512),
        nullable=True,
        comment="外部存储路径（MinIO/S3），用于大文件场景",
    )
    content_hash = Column(
        String(64),
        nullable=True,
        comment="内容摘要 SHA256",
    )
    version = Column(
        String(16),
        nullable=False,
        default="1.0",
        comment="文档版本号",
    )
    created_by = Column(
        String(64),
        nullable=False,
        default="",
        comment="创建者（agent_id 或 user_id）",
    )
    updated_by = Column(
        String(64),
        nullable=True,
        comment="最后更新者",
    )
    meta = Column(
        JSONB,
        nullable=False,
        default=dict,
        comment="扩展元数据",
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index(
            "ix_task_documents_task_module",
            "task_id",
            "module",
            unique=True,
        ),
        Index(
            "ix_task_documents_task_type",
            "task_id",
            "doc_type",
        ),
    )

    def to_dict(self) -> dict:
        return {
            "doc_id": str(self.doc_id),
            "task_id": str(self.task_id),
            "module": self.module,
            "doc_type": self.doc_type,
            "title": self.title,
            "content": self.content,
            "storage_path": self.storage_path,
            "version": self.version,
            "created_by": self.created_by,
            "updated_by": self.updated_by,
            "meta": self.meta or {},
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
