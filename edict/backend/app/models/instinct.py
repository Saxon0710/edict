"""Instinct 模型 — Agent 持续学习的本能知识库。

本能 (Instinct) 是从 Agent 执行历史中提取的可复用行为模式：
- trigger: 触发条件（何时应用此经验）
- action: 推荐行为（应该怎么做）
- confidence: 信心度（经过多次验证后提升）
- scope: 作用范围（agent → ministry → global）

进化路径: Observation → Instinct → Skill → SOUL.md 注入
"""

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Enum, Float, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID

from ..db import Base


class InstinctScope(str, enum.Enum):
    """本能作用范围。"""
    agent = "agent"        # 单个 Agent 专属
    ministry = "ministry"  # 部门级（六部通用）
    global_ = "global"     # 全局所有 Agent


class InstinctStatus(str, enum.Enum):
    """本能生命周期状态。"""
    draft = "draft"            # 刚提取，待确认
    active = "active"          # 已激活，注入 Agent 上下文
    evolving = "evolving"      # 正在被吏部进化为 Skill
    deprecated = "deprecated"  # 已被替代或信心度过低


class Instinct(Base):
    """Agent 本能知识。"""
    __tablename__ = "instincts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # ── 核心字段 ──
    trigger = Column(Text, nullable=False, comment="触发条件（自然语言描述）")
    action = Column(Text, nullable=False, comment="推荐行为（自然语言描述）")
    domain = Column(String(64), nullable=False, default="general",
                    comment="领域标签: code_review, api_design, ...")

    # ── 范围与目标 ──
    scope = Column(
        Enum(InstinctScope, name="instinct_scope", native_enum=False, validate_strings=True),
        nullable=False,
        default=InstinctScope.agent,
        comment="作用范围",
    )
    target_agents = Column(JSONB, default=list,
                           comment="适用 agent 列表，如 ['bingbu', 'xingbu']")

    # ── 信心度 ──
    confidence = Column(Float, nullable=False, default=0.3, comment="信心度 0.2~0.95")
    observation_count = Column(Integer, nullable=False, default=1, comment="被观察到的次数")
    success_count = Column(Integer, nullable=False, default=0, comment="成功验证次数")
    failure_count = Column(Integer, nullable=False, default=0, comment="失败计数")

    # ── 证据链 ──
    evidence = Column(JSONB, default=list,
                      comment="证据列表 [{task_id, thought_id, outcome, timestamp}]")

    # ── 状态 ──
    status = Column(
        Enum(InstinctStatus, name="instinct_status", native_enum=False, validate_strings=True),
        nullable=False,
        default=InstinctStatus.draft,
        comment="生命周期状态",
    )

    # ── 进化关系 ──
    parent_id = Column(UUID(as_uuid=True), nullable=True,
                       comment="进化来源（哪个 Instinct 演化而来）")
    child_id = Column(UUID(as_uuid=True), nullable=True,
                      comment="进化去向（进化为哪个 Skill/Instinct）")

    # ── 来源 Agent ──
    source_agent = Column(String(32), nullable=False, default="",
                          comment="首次观察到的 Agent")
    last_observed_agent = Column(String(32), nullable=False, default="",
                                 comment="最近一次观察到的 Agent")

    # ── 扩展 ──
    meta = Column(JSONB, default=dict, comment="扩展字段")

    # ── 时间戳 ──
    created_at = Column(DateTime(timezone=True), nullable=False,
                        default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime(timezone=True), nullable=False,
                        default=lambda: datetime.now(timezone.utc),
                        onupdate=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("ix_instincts_domain", "domain"),
        Index("ix_instincts_scope", "scope"),
        Index("ix_instincts_status", "status"),
        Index("ix_instincts_source_agent", "source_agent"),
        Index("ix_instincts_confidence", "confidence"),
        Index("ix_instincts_status_confidence", "status", "confidence"),
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "trigger": self.trigger,
            "action": self.action,
            "domain": self.domain,
            "scope": self.scope.value if isinstance(self.scope, InstinctScope) else str(self.scope),
            "target_agents": self.target_agents or [],
            "confidence": self.confidence,
            "observation_count": self.observation_count,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "evidence": self.evidence or [],
            "status": self.status.value if isinstance(self.status, InstinctStatus) else str(self.status),
            "parent_id": str(self.parent_id) if self.parent_id else None,
            "child_id": str(self.child_id) if self.child_id else None,
            "source_agent": self.source_agent,
            "last_observed_agent": self.last_observed_agent,
            "meta": self.meta or {},
            "created_at": self.created_at.isoformat() if self.created_at else "",
            "updated_at": self.updated_at.isoformat() if self.updated_at else "",
        }
