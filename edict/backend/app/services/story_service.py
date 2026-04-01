"""用户故事服务层 — CRUD + 编号生成 + 状态管理。

编号规则: {模块代号}-US-{三位序号}，如 AUTH-US-001。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.user_story import UserStory, StoryStatus

log = logging.getLogger("edict.story_service")


class StoryService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_story(
        self,
        task_id: str | uuid.UUID,
        module: str,
        title: str,
        description: str = "",
        priority: str = "normal",
        assigned_to: str | None = None,
        created_by: str = "",
        meta: dict | None = None,
    ) -> UserStory:
        """创建单个用户故事，自动生成编号。"""
        task_uuid = uuid.UUID(str(task_id)) if isinstance(task_id, str) else task_id

        # 查询当前模块最大序号
        max_seq_stmt = select(func.coalesce(func.max(UserStory.seq), 0)).where(
            UserStory.task_id == task_uuid,
            UserStory.module == module,
        )
        max_seq = (await self.db.execute(max_seq_stmt)).scalar() or 0
        next_seq = max_seq + 1

        story_code = f"{module}-US-{next_seq:03d}"

        story = UserStory(
            task_id=task_uuid,
            module=module,
            seq=next_seq,
            story_code=story_code,
            title=title,
            description=description,
            status=StoryStatus.Todo,
            priority=priority,
            assigned_to=assigned_to,
            created_by=created_by,
            meta=meta or {},
        )
        self.db.add(story)
        await self.db.flush()
        log.info(f"Created story {story_code} for task {task_id}")
        return story

    async def batch_create_stories(
        self,
        task_id: str | uuid.UUID,
        stories: list[dict],
        created_by: str = "",
    ) -> list[UserStory]:
        """批量创建用户故事。

        stories: [
            {"module": "AUTH", "title": "用户名密码登录", "description": "...", "assigned_to": "bingbu"},
            {"module": "AUTH", "title": "OAuth 第三方登录", "assigned_to": "bingbu"},
            {"module": "PAY", "title": "支付回调接口", "assigned_to": "bingbu"},
        ]
        """
        results = []
        for s in stories:
            story = await self.create_story(
                task_id=task_id,
                module=s["module"],
                title=s["title"],
                description=s.get("description", ""),
                priority=s.get("priority", "normal"),
                assigned_to=s.get("assigned_to"),
                created_by=created_by,
                meta=s.get("meta"),
            )
            results.append(story)
        await self.db.commit()
        return results

    async def get_story(
        self, story_id: str | uuid.UUID
    ) -> UserStory | None:
        """获取用户故事详情。"""
        story_uuid = uuid.UUID(str(story_id)) if isinstance(story_id, str) else story_id
        stmt = select(UserStory).where(UserStory.story_id == story_uuid)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_story_by_code(
        self, task_id: str | uuid.UUID, story_code: str
    ) -> UserStory | None:
        """通过编号查询用户故事（如 AUTH-US-001）。"""
        stmt = select(UserStory).where(UserStory.story_code == story_code)
        task_uuid = uuid.UUID(str(task_id)) if isinstance(task_id, str) else task_id
        stmt = stmt.where(UserStory.task_id == task_uuid)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def list_stories(
        self,
        task_id: str | uuid.UUID,
        module: str | None = None,
        status: StoryStatus | None = None,
        assigned_to: str | None = None,
    ) -> list[UserStory]:
        """列出任务的用户故事，支持按模块/状态/分配过滤。"""
        task_uuid = uuid.UUID(str(task_id)) if isinstance(task_id, str) else task_id
        stmt = select(UserStory).where(UserStory.task_id == task_uuid)
        if module:
            stmt = stmt.where(UserStory.module == module)
        if status:
            stmt = stmt.where(UserStory.status == status)
        if assigned_to:
            stmt = stmt.where(UserStory.assigned_to == assigned_to)
        stmt = stmt.order_by(UserStory.module, UserStory.seq)
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def update_status(
        self,
        story_id: str | uuid.UUID,
        status: StoryStatus,
        output: str | None = None,
    ) -> UserStory | None:
        """更新用户故事状态。"""
        story = await self.get_story(story_id)
        if not story:
            return None
        story.status = status
        if output is not None:
            story.output = output
        if status == StoryStatus.Done:
            story.completed_at = datetime.now(timezone.utc)
        await self.db.flush()
        log.info(f"Story {story.story_code} → {status.value}")
        return story

    async def assign_story(
        self,
        story_id: str | uuid.UUID,
        assigned_to: str,
    ) -> UserStory | None:
        """分配用户故事给某个部/agent。"""
        story = await self.get_story(story_id)
        if not story:
            return None
        story.assigned_to = assigned_to
        await self.db.flush()
        return story

    async def get_module_for_story(
        self, task_id: str | uuid.UUID, story_code: str
    ) -> str | None:
        """获取用户故事所属模块（用于权限校验）。"""
        story = await self.get_story_by_code(task_id, story_code)
        return story.module if story else None
