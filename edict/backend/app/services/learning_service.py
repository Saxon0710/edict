"""LearningService — 本能知识库 CRUD + 信心度计算 + SOUL.md 注入。

核心职责：
- 本能的创建、合并、查询
- 信心度演进（成功 +0.05 / 失败 -0.10）
- 模式匹配：判断新观察是否与现有 Instinct 相似
- SOUL.md 增强：将高信心度 Instinct 注入 Agent 上下文
"""

import logging
import uuid
from pathlib import Path
from datetime import datetime, timezone
from difflib import SequenceMatcher

from sqlalchemy import and_, select, func
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models.instinct import Instinct, InstinctScope, InstinctStatus

log = logging.getLogger("edict.learning")

# ── 信心度边界 ──
CONFIDENCE_MIN = 0.2
CONFIDENCE_MAX = 0.95


class LearningService:
    """持续学习服务。"""

    def __init__(self, db: AsyncSession):
        self.db = db
        self._settings = get_settings()

    # ── 创建 / 合并 ──

    async def observe(
        self,
        trigger: str,
        action: str,
        domain: str,
        source_agent: str,
        evidence_entry: dict | None = None,
        target_agents: list[str] | None = None,
    ) -> Instinct:
        """观察到一个新的行为模式。

        如果存在相似 Instinct（trigger + action 相似度 > 阈值），
        合并到现有记录并增加 observation_count，否则新建。
        """
        similar = await self._find_similar(trigger, action, domain)

        if similar:
            similar.observation_count += 1
            similar.last_observed_agent = source_agent
            if evidence_entry:
                evidence = similar.evidence or []
                evidence.append(evidence_entry)
                similar.evidence = evidence
            similar.updated_at = datetime.now(timezone.utc)
            await self.db.flush()
            log.info(
                f"Merged observation into instinct {similar.id}: "
                f"domain={domain}, agent={source_agent}, count={similar.observation_count}"
            )
            return similar

        instinct = Instinct(
            trigger=trigger,
            action=action,
            domain=domain,
            scope=InstinctScope.agent,
            target_agents=target_agents or [source_agent],
            confidence=0.3,
            observation_count=1,
            success_count=0,
            failure_count=0,
            evidence=[evidence_entry] if evidence_entry else [],
            status=InstinctStatus.draft,
            source_agent=source_agent,
            last_observed_agent=source_agent,
        )
        self.db.add(instinct)
        await self.db.flush()

        if instinct.observation_count >= self._settings.learning_min_observations:
            instinct.status = InstinctStatus.active
            await self.db.flush()

        log.info(
            f"Created instinct {instinct.id}: domain={domain}, "
            f"agent={source_agent}, trigger={trigger[:50]}..."
        )
        return instinct

    # ── 信心度演进 ──

    async def record_success(self, instinct_id: uuid.UUID) -> Instinct | None:
        """记录成功验证，提升信心度。"""
        instinct = await self.db.get(Instinct, instinct_id)
        if not instinct:
            return None

        gain = self._settings.learning_confidence_gain
        instinct.success_count += 1
        instinct.confidence = min(CONFIDENCE_MAX, instinct.confidence + gain)
        instinct.updated_at = datetime.now(timezone.utc)

        evidence = instinct.evidence or []
        evidence.append({
            "outcome": "success",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        instinct.evidence = evidence

        # 达到进化阈值 → 标记为 evolving
        if (
            instinct.confidence >= self._settings.learning_evolution_confidence
            and instinct.observation_count >= self._settings.learning_min_observations
            and instinct.status == InstinctStatus.active
        ):
            instinct.status = InstinctStatus.evolving
            log.info(f"Instinct {instinct_id} marked as evolving: confidence={instinct.confidence:.2f}")

        await self.db.flush()
        return instinct

    async def record_failure(
        self, instinct_id: uuid.UUID, reason: str = ""
    ) -> Instinct | None:
        """记录失败，降低信心度。"""
        instinct = await self.db.get(Instinct, instinct_id)
        if not instinct:
            return None

        loss = self._settings.learning_confidence_loss
        instinct.failure_count += 1
        instinct.confidence = max(CONFIDENCE_MIN, instinct.confidence - loss)
        instinct.updated_at = datetime.now(timezone.utc)

        evidence = instinct.evidence or []
        evidence.append({
            "outcome": "failure",
            "reason": reason,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        instinct.evidence = evidence

        if instinct.confidence <= CONFIDENCE_MIN:
            instinct.status = InstinctStatus.deprecated
            log.warning(f"Instinct {instinct_id} deprecated: confidence={instinct.confidence:.2f}")

        await self.db.flush()
        return instinct

    async def record_task_outcome(
        self, task_id: str, trace_id: str, outcome: str, reason: str = ""
    ) -> list[Instinct]:
        """任务完成/退回时，更新所有相关 Instinct 的信心度。

        通过 evidence 中的 task_id 查找关联的 Instinct。
        """
        stmt = (
            select(Instinct)
            .where(Instinct.status.in_([InstinctStatus.active, InstinctStatus.draft, InstinctStatus.evolving]))
        )
        result = await self.db.execute(stmt)
        all_instincts = result.scalars().all()

        related = []
        for inst in all_instincts:
            ev = inst.evidence or []
            if any(e.get("task_id") == task_id for e in ev):
                related.append(inst)

        for inst in related:
            if outcome == "success":
                await self.record_success(inst.id)
            elif outcome == "failure":
                await self.record_failure(inst.id, reason)

        return related

    # ── 查询 ──

    async def get_instinct(self, instinct_id: uuid.UUID) -> Instinct | None:
        return await self.db.get(Instinct, instinct_id)

    async def list_instincts(
        self,
        domain: str | None = None,
        scope: InstinctScope | None = None,
        status: InstinctStatus | None = None,
        source_agent: str | None = None,
        min_confidence: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Instinct]:
        stmt = select(Instinct)
        conditions = []
        if domain:
            conditions.append(Instinct.domain == domain)
        if scope:
            conditions.append(Instinct.scope == scope)
        if status:
            conditions.append(Instinct.status == status)
        if source_agent:
            conditions.append(Instinct.source_agent == source_agent)
        if min_confidence is not None:
            conditions.append(Instinct.confidence >= min_confidence)
        if conditions:
            stmt = stmt.where(and_(*conditions))
        stmt = stmt.order_by(Instinct.confidence.desc()).limit(limit).offset(offset)
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def count_instincts(self, status: InstinctStatus | None = None) -> int:
        stmt = select(func.count(Instinct.id))
        if status:
            stmt = stmt.where(Instinct.status == status)
        result = await self.db.execute(stmt)
        return result.scalar_one()

    async def get_active_for_agent(
        self, agent: str, domain: str | None = None
    ) -> list[Instinct]:
        """获取适用于指定 agent 的所有 active Instinct。"""
        stmt = (
            select(Instinct)
            .where(Instinct.status == InstinctStatus.active)
            .where(Instinct.confidence >= 0.5)
        )
        if domain:
            stmt = stmt.where(Instinct.domain == domain)
        result = await self.db.execute(stmt)
        all_instincts = result.scalars().all()

        applicable = []
        for inst in all_instincts:
            targets = inst.target_agents or []
            if inst.scope == InstinctScope.global_ or agent in targets:
                applicable.append(inst)
        return applicable

    # ── 进化 ──

    async def get_ready_for_evolution(self) -> list[Instinct]:
        """获取满足进化条件的 Instinct（由吏部评估并进化为 Skill）。"""
        threshold = self._settings.learning_evolution_confidence
        min_obs = self._settings.learning_min_observations
        stmt = (
            select(Instinct)
            .where(Instinct.status == InstinctStatus.active)
            .where(Instinct.confidence >= threshold)
            .where(Instinct.observation_count >= min_obs)
            .where(Instinct.child_id.is_(None))
            .order_by(Instinct.confidence.desc())
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def promote_instinct(
        self,
        instinct_id: uuid.UUID,
        new_scope: InstinctScope,
        new_target_agents: list[str] | None = None,
    ) -> Instinct | None:
        """提升 Instinct 的作用范围（agent → ministry → global）。"""
        instinct = await self.db.get(Instinct, instinct_id)
        if not instinct:
            return None

        instinct.scope = new_scope
        if new_target_agents is not None:
            instinct.target_agents = new_target_agents
        instinct.updated_at = datetime.now(timezone.utc)
        await self.db.flush()

        log.info(
            f"Promoted instinct {instinct_id} to scope={new_scope.value}, "
            f"targets={new_target_agents}"
        )
        return instinct

    async def deprecate_instinct(
        self, instinct_id: uuid.UUID, reason: str = ""
    ) -> Instinct | None:
        """废弃一个 Instinct。"""
        instinct = await self.db.get(Instinct, instinct_id)
        if not instinct:
            return None

        instinct.status = InstinctStatus.deprecated
        instinct.updated_at = datetime.now(timezone.utc)
        if reason:
            meta = instinct.meta or {}
            meta["deprecate_reason"] = reason
            instinct.meta = meta
        await self.db.flush()
        return instinct

    # ── 统计 ──

    async def get_stats(self) -> dict:
        """获取学习系统统计信息。"""
        total = await self.count_instincts()
        active = await self.count_instincts(InstinctStatus.active)
        draft = await self.count_instincts(InstinctStatus.draft)
        evolving = await self.count_instincts(InstinctStatus.evolving)
        deprecated = await self.count_instincts(InstinctStatus.deprecated)

        stmt = (
            select(Instinct.domain, func.count(Instinct.id))
            .where(Instinct.status == InstinctStatus.active)
            .group_by(Instinct.domain)
        )
        result = await self.db.execute(stmt)
        by_domain = {row[0]: row[1] for row in result.all()}

        stmt = select(func.avg(Instinct.confidence)).where(
            Instinct.status == InstinctStatus.active
        )
        result = await self.db.execute(stmt)
        avg_confidence = result.scalar_one() or 0.0

        return {
            "total": total,
            "active": active,
            "draft": draft,
            "evolving": evolving,
            "deprecated": deprecated,
            "avg_confidence": round(avg_confidence, 3),
            "by_domain": by_domain,
        }

    # ── SOUL.md 注入 ──

    async def build_instinct_context(self, agent: str) -> str:
        """构建注入 Agent 上下文的已验证经验文本。

        用于 SOUL.md 动态增强或 dispatch 时的额外 prompt。
        """
        instincts = await self.get_active_for_agent(agent)
        if not instincts:
            return ""

        lines = ["## 已验证经验 (Verified Instincts)", ""]
        for inst in sorted(instincts, key=lambda x: x.confidence, reverse=True)[:10]:
            confidence_pct = int(inst.confidence * 100)
            lines.append(
                f"- [{confidence_pct}% 信心] 当 {inst.trigger} 时 -> {inst.action}"
            )
        lines.append("")
        return "\n".join(lines)

    # ── 技能文件导出 ──

    async def materialize_skills_file(self, agent: str, output_path) -> int:
        """将 agent 的 active instincts 导出为 SKILLS.md 文件。

        Args:
            agent: Agent ID（如 bingbu）
            output_path: 输出文件路径（Path 对象或 str）

        Returns:
            写入的 instinct 数量。
        """
        from pathlib import Path

        instincts = await self.get_active_for_agent(agent)
        if not instincts:
            return 0

        lines = ["# 已验证经验\n"]
        for inst in sorted(instincts, key=lambda i: i.confidence, reverse=True):
            pct = int(inst.confidence * 100)
            lines.append(f"## [{pct}% 信心] {inst.domain}")
            lines.append(f"- **触发条件**: {inst.trigger}")
            lines.append(f"- **推荐行为**: {inst.action}")
            lines.append(f"- **观测次数**: {inst.observation_count}")
            lines.append(f"- **成功/失败**: {inst.success_count}/{inst.failure_count}")
            lines.append("")

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        # 原子写入：先写临时文件再重命名
        tmp = output_path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines), encoding="utf-8")
        tmp.replace(output_path)
        return len(instincts)

    # ── 内部 ──

    async def _find_similar(
        self, trigger: str, action: str, domain: str
    ) -> Instinct | None:
        """在相同 domain 内查找相似的 Instinct。

        使用 SequenceMatcher 计算 trigger+action 的文本相似度。
        """
        threshold = 0.7
        stmt = (
            select(Instinct)
            .where(Instinct.domain == domain)
            .where(Instinct.status.in_([InstinctStatus.active, InstinctStatus.draft]))
        )
        result = await self.db.execute(stmt)
        candidates = result.scalars().all()

        best_match = None
        best_score = 0.0

        query_text = f"{trigger} {action}"
        for candidate in candidates:
            cand_text = f"{candidate.trigger} {candidate.action}"
            score = SequenceMatcher(None, query_text, cand_text).ratio()
            if score > best_score and score >= threshold:
                best_score = score
                best_match = candidate

        return best_match
