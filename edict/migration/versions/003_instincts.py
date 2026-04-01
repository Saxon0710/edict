"""add instincts table

Revision ID: 003_instincts
Revises: 002_documents_stories
Create Date: 2026-04-01 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "003_instincts"
down_revision: Union[str, None] = "002_documents_stories"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "instincts",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        # ── 核心字段 ──
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("domain", sa.String(64), nullable=False, server_default="general"),
        # ── 范围与目标 ──
        sa.Column("scope", sa.String(16), nullable=False, server_default="agent"),
        sa.Column("target_agents", JSONB, nullable=False, server_default="[]"),
        # ── 信心度 ──
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.3"),
        sa.Column("observation_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("success_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"),
        # ── 证据链 ──
        sa.Column("evidence", JSONB, nullable=False, server_default="[]"),
        # ── 状态 ──
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        # ── 进化关系 ──
        sa.Column("parent_id", UUID(as_uuid=True), nullable=True),
        sa.Column("child_id", UUID(as_uuid=True), nullable=True),
        # ── 来源 Agent ──
        sa.Column("source_agent", sa.String(32), nullable=False, server_default=""),
        sa.Column("last_observed_agent", sa.String(32), nullable=False, server_default=""),
        # ── 扩展 ──
        sa.Column("meta", JSONB, nullable=False, server_default="{}"),
        # ── 时间戳 ──
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_instincts_domain", "instincts", ["domain"])
    op.create_index("ix_instincts_scope", "instincts", ["scope"])
    op.create_index("ix_instincts_status", "instincts", ["status"])
    op.create_index("ix_instincts_source_agent", "instincts", ["source_agent"])
    op.create_index("ix_instincts_confidence", "instincts", ["confidence"])
    op.create_index("ix_instincts_status_confidence", "instincts", ["status", "confidence"])


def downgrade() -> None:
    op.drop_table("instincts")
