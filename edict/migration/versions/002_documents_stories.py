"""add task_documents and user_stories tables

Revision ID: 002_documents_stories
Revises: 001_initial
Create Date: 2026-03-31 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "002_documents_stories"
down_revision: Union[str, None] = "001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── task_documents 表 ──
    op.create_table(
        "task_documents",
        sa.Column(
            "doc_id",
            UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("task_id", UUID(as_uuid=True), nullable=False),
        sa.Column("module", sa.String(64), nullable=False),
        sa.Column("doc_type", sa.String(32), nullable=False, server_default="prd"),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("storage_path", sa.String(512), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("version", sa.String(16), nullable=False, server_default="1.0"),
        sa.Column("created_by", sa.String(64), nullable=False, server_default=""),
        sa.Column("updated_by", sa.String(64), nullable=True),
        sa.Column("meta", JSONB, nullable=False, server_default="{}"),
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
        sa.PrimaryKeyConstraint("doc_id"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.task_id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "ix_task_documents_task_module",
        "task_documents",
        ["task_id", "module"],
        unique=True,
    )
    op.create_index(
        "ix_task_documents_task_type",
        "task_documents",
        ["task_id", "doc_type"],
    )
    op.create_index(
        "ix_task_documents_task_id",
        "task_documents",
        ["task_id"],
    )

    # ── user_stories 表 ──
    op.create_table(
        "user_stories",
        sa.Column(
            "story_id",
            UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("task_id", UUID(as_uuid=True), nullable=False),
        sa.Column("module", sa.String(64), nullable=False),
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("story_code", sa.String(64), nullable=False),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="todo"),
        sa.Column("priority", sa.String(16), nullable=False, server_default="normal"),
        sa.Column("assigned_to", sa.String(64), nullable=True),
        sa.Column("output", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(64), nullable=False, server_default=""),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("meta", JSONB, nullable=False, server_default="{}"),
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
        sa.PrimaryKeyConstraint("story_id"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.task_id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "ix_user_stories_task_module",
        "user_stories",
        ["task_id", "module"],
    )
    op.create_index(
        "ix_user_stories_assigned_status",
        "user_stories",
        ["assigned_to", "status"],
    )
    op.create_index(
        "ix_user_stories_task_id",
        "user_stories",
        ["task_id"],
    )
    op.create_unique_constraint(
        "uq_user_stories_story_code",
        "user_stories",
        ["story_code"],
    )


def downgrade() -> None:
    op.drop_table("user_stories")
    op.drop_table("task_documents")
