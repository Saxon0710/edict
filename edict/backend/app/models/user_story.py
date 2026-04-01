"""UserStory 模型 — 用户故事，编号规则 {模块代号}-US-{序号}。"""

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Enum, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID

from ..db import Base


class StoryStatus(str, enum.Enum):
    """用户故事状态。"""

    Todo = "todo"
    Doing = "doing"
    Done = "done"
    Cancelled = "cancelled"


class UserStory(Base):
    """用户故事表 — PRD 拆分后的可开发单元。

    编号格式: {模块代号}-US-{序号}，如 AUTH-US-001。
    沙箱内 agent 根据 story_id 查询对应模块的 PRD 内容。
    """

    __tablename__ = "user_stories"

    story_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id = Column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
        comment="所属任务 ID",
    )
    module = Column(
        String(64),
        nullable=False,
        comment="模块代号，如 AUTH、PAY",
    )
    seq = Column(
        Integer,
        nullable=False,
        comment="模块内序号",
    )
    story_code = Column(
        String(64),
        nullable=False,
        unique=True,
        comment="完整编号，如 AUTH-US-001",
    )
    title = Column(
        String(256),
        nullable=False,
        comment="用户故事标题",
    )
    description = Column(
        Text,
        nullable=False,
        default="",
        comment="故事描述 + 验收标准",
    )
    status = Column(
        Enum(StoryStatus, native_enum=False),
        nullable=False,
        default=StoryStatus.Todo,
        index=True,
    )
    priority = Column(
        String(16),
        nullable=False,
        default="normal",
        comment="优先级: low / normal / high / urgent",
    )
    assigned_to = Column(
        String(64),
        nullable=True,
        comment="分配的部/agent，如 bingbu",
    )
    output = Column(
        Text,
        nullable=True,
        comment="开发产出/结果",
    )
    created_by = Column(
        String(64),
        nullable=False,
        default="",
        comment="创建者",
    )
    completed_at = Column(
        DateTime(timezone=True),
        nullable=True,
        comment="完成时间",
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
            "ix_user_stories_task_module",
            "task_id",
            "module",
        ),
        Index(
            "ix_user_stories_assigned_status",
            "assigned_to",
            "status",
        ),
    )

    def to_dict(self, include_content: bool = True) -> dict:
        d = {
            "story_id": str(self.story_id),
            "task_id": str(self.task_id),
            "module": self.module,
            "seq": self.seq,
            "story_code": self.story_code,
            "title": self.title,
            "status": self.status.value if self.status else None,
            "priority": self.priority,
            "assigned_to": self.assigned_to,
            "created_by": self.created_by,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "meta": self.meta or {},
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_content:
            d["description"] = self.description
            d["output"] = self.output
        return d
