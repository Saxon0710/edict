"""Learning Observer Worker — 旁路观察 Agent 行为，提取学习信号。

消费事件:
- agent.thoughts → 分析 Agent 推理，提取行为模式
- task.completed → 成功信号，提升相关 Instinct 信心度
- task.status → 退回信号（如 menxia→zhongshu），降低信心度
- task.stalled → 停滞信号

纯旁路 Worker：
- 不 ACK 主流程事件（独立消费者组）
- 失败不影响任务执行
- 通过 Redis Streams 的消费者组隔离实现
"""

import asyncio
import json
import logging
import re
import signal
import uuid
from collections import Counter
from datetime import datetime, timezone

from ..config import get_settings
from ..db import async_session
from ..models.instinct import InstinctStatus
from ..models.task import TaskState
from ..services.event_bus import (
    EventBus,
    TOPIC_AGENT_THOUGHTS,
    TOPIC_TASK_STATUS,
    TOPIC_TASK_COMPLETED,
    TOPIC_TASK_STALLED,
)
from ..services.learning_service import LearningService

log = logging.getLogger("edict.learning_observer")

GROUP = "learning"
CONSUMER = "learn-1"

WATCHED_TOPICS = [
    TOPIC_AGENT_THOUGHTS,
    TOPIC_TASK_STATUS,
    TOPIC_TASK_COMPLETED,
    TOPIC_TASK_STALLED,
]

# ── Thought type 序列模式 ──
# 用于从 Agent 推理流中提取可复用模式
COMMON_PATTERNS = {
    "read_then_write": {
        "trigger": "需要修改代码文件",
        "action": "先读取现有代码，理解结构后再修改，减少出错率",
        "domain": "code_edit",
    },
    "test_first": {
        "trigger": "开发新 API 或功能",
        "action": "先写测试用例定义预期行为，再实现功能代码",
        "domain": "api_design",
    },
    "schema_first": {
        "trigger": "设计数据库或 API 接口",
        "action": "先定义 Schema/类型，再实现路由和业务逻辑",
        "domain": "api_design",
    },
    "error_path_first": {
        "trigger": "进行代码审查",
        "action": "优先检查错误处理路径和边界条件",
        "domain": "code_review",
    },
    "search_before_create": {
        "trigger": "需要实现某个通用功能",
        "action": "先搜索项目中是否已有类似实现，优先复用",
        "domain": "code_edit",
    },
}

# kanban_update 命令序列模式
KANBAN_PATTERN = re.compile(r"kanban_update\w*\.py\s+(state|flow|done|block|progress|todo|create|skills)")


class LearningObserver:
    """旁路学习观察器 — 不干扰主流程。"""

    def __init__(self):
        self.bus = EventBus()
        self._running = False
        # 缓存：trace_id → [{type, content, agent, step}]
        self._thought_buffer: dict[str, list[dict]] = {}

    async def start(self):
        """启动 Worker。"""
        settings = get_settings()
        if not settings.learning_enabled:
            log.info("Learning observer disabled (learning_enabled=False)")
            return

        await self.bus.connect()
        for topic in WATCHED_TOPICS:
            await self.bus.ensure_consumer_group(topic, GROUP)

        self._running = True
        log.info("Learning observer started")

        await self._recover_pending()

        while self._running:
            try:
                await self._poll_cycle()
            except Exception as e:
                log.error(f"Learning poll error: {e}", exc_info=True)
                await asyncio.sleep(2)

    async def stop(self):
        self._running = False
        await self.bus.close()
        log.info("Learning observer stopped")

    async def _recover_pending(self):
        for topic in WATCHED_TOPICS:
            events = await self.bus.claim_stale(
                topic, GROUP, CONSUMER, min_idle_ms=60000, count=20
            )
            if events:
                log.info(f"Recovering {len(events)} stale learning events from {topic}")
                for entry_id, event in events:
                    await self._handle_event(topic, entry_id, event)

    async def _poll_cycle(self):
        for topic in WATCHED_TOPICS:
            events = await self.bus.consume(
                topic, GROUP, CONSUMER, count=5, block_ms=1000
            )
            for entry_id, event in events:
                try:
                    await self._handle_event(topic, entry_id, event)
                    await self.bus.ack(topic, GROUP, entry_id)
                except Exception as e:
                    log.error(
                        f"Error handling learning event {entry_id} from {topic}: {e}",
                        exc_info=True,
                    )

    async def _handle_event(self, topic: str, entry_id: str, event: dict):
        event_type = event.get("event_type", "")
        trace_id = event.get("trace_id", "")
        payload = event.get("payload", {})

        log.debug(f"Learning: {topic}/{event_type} trace={trace_id}")

        if topic == TOPIC_AGENT_THOUGHTS:
            await self._on_agent_output(payload, trace_id)
        elif topic == TOPIC_TASK_COMPLETED:
            await self._on_task_completed(payload, trace_id)
        elif topic == TOPIC_TASK_STATUS:
            await self._on_task_status(event_type, payload, trace_id)
        elif topic == TOPIC_TASK_STALLED:
            await self._on_task_stalled(payload, trace_id)

    # ── Agent 输出分析 ──

    async def _on_agent_output(self, payload: dict, trace_id: str):
        """Agent 完成输出后，分析 Thought 提取模式。"""
        agent = payload.get("agent", "")
        output = payload.get("output", "")
        task_id = payload.get("task_id", "")

        if not output or not agent:
            return

        # 1. 分析 kanban 命令序列
        kanban_commands = KANBAN_PATTERN.findall(output)
        if kanban_commands:
            await self._extract_kanban_pattern(agent, kanban_commands, task_id, trace_id)

        # 2. 分析 Thought type 序列模式
        # （依赖 Thought 持久化，此处从 output 中检测关键词）
        await self._extract_behavior_patterns(agent, output, task_id, trace_id)

    async def _extract_kanban_pattern(
        self,
        agent: str,
        commands: list[str],
        task_id: str,
        trace_id: str,
    ):
        """从 kanban 命令序列中提取行为模式。"""
        # 常见模式：state Doing → progress → flow 完成
        if "state" in commands and "progress" in commands and "flow" in commands:
            await self._observe_pattern(
                trigger="接收到子任务并开始执行",
                action="按 state → progress → flow 顺序更新看板，保持进度可见",
                domain="kanban_workflow",
                agent=agent,
                task_id=task_id,
                trace_id=trace_id,
            )

        if "block" in commands:
            await self._observe_pattern(
                trigger="任务执行遇到阻塞",
                action="立即更新看板为 Blocked 状态并上报原因，避免静默卡住",
                domain="kanban_workflow",
                agent=agent,
                task_id=task_id,
                trace_id=trace_id,
            )

        if "skills" in commands:
            await self._observe_pattern(
                trigger="开始执行新任务",
                action="先查询已学习的技能和经验，参考历史最佳实践再执行",
                domain="learning_awareness",
                agent=agent,
                task_id=task_id,
                trace_id=trace_id,
            )

    async def _extract_behavior_patterns(
        self,
        agent: str,
        output: str,
        task_id: str,
        trace_id: str,
    ):
        """从 Agent 输出文本中检测行为模式。"""
        output_lower = output.lower()

        for _name, pattern in COMMON_PATTERNS.items():
            # 简单关键词匹配
            trigger_keywords = pattern["trigger"]
            if any(kw in output_lower for kw in trigger_keywords.split()):
                # 检查 output 中是否包含对应 action 的迹象
                action_keywords = pattern["action"].split()
                action_match_count = sum(1 for kw in action_keywords if kw in output_lower)
                if action_match_count >= 2:  # 至少匹配 2 个关键词
                    await self._observe_pattern(
                        trigger=pattern["trigger"],
                        action=pattern["action"],
                        domain=pattern["domain"],
                        agent=agent,
                        task_id=task_id,
                        trace_id=trace_id,
                    )

    async def _observe_pattern(
        self,
        trigger: str,
        action: str,
        domain: str,
        agent: str,
        task_id: str,
        trace_id: str,
    ):
        """将观察到的模式写入 LearningService。"""
        async with async_session() as db:
            try:
                svc = LearningService(db)
                evidence_entry = {
                    "task_id": task_id,
                    "trace_id": trace_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                await svc.observe(
                    trigger=trigger,
                    action=action,
                    domain=domain,
                    source_agent=agent,
                    evidence_entry=evidence_entry,
                )
                await db.commit()
            except Exception as e:
                log.error(f"Failed to observe pattern: {e}", exc_info=True)
                await db.rollback()

    # ── 任务结果 ──

    async def _on_task_completed(self, payload: dict, trace_id: str):
        """任务成功完成 → 关联的 Instinct 信心度提升。"""
        task_id = payload.get("task_id", "")
        if not task_id:
            return

        async with async_session() as db:
            try:
                svc = LearningService(db)
                related = await svc.record_task_outcome(task_id, trace_id, "success")
                if related:
                    log.info(f"Task {task_id} completed: updated {len(related)} instincts")
                await db.commit()
            except Exception as e:
                log.error(f"Failed to record task success: {e}", exc_info=True)
                await db.rollback()

    async def _on_task_status(self, event_type: str, payload: dict, trace_id: str):
        """状态变更事件 — 检测退回信号。"""
        from_state = payload.get("from", "")
        to_state = payload.get("to", "")
        reason = payload.get("reason", "")
        task_id = payload.get("task_id", "")

        # 退回信号：menxia → zhongshu（审核不通过）
        if from_state == "Menxia" and to_state == "Zhongshu":
            async with async_session() as db:
                try:
                    svc = LearningService(db)
                    related = await svc.record_task_outcome(
                        task_id, trace_id, "failure",
                        reason=f"Review rejected: {reason}"
                    )
                    if related:
                        log.info(
                            f"Task {task_id} rejected (Menxia→Zhongshu): "
                            f"penalized {len(related)} instincts"
                        )
                    await db.commit()
                except Exception as e:
                    log.error(f"Failed to record task rejection: {e}", exc_info=True)
                    await db.rollback()

    async def _on_task_stalled(self, payload: dict, trace_id: str):
        """任务停滞信号。"""
        task_id = payload.get("task_id", "")
        log.warning(f"Task {task_id} stalled — learning signal recorded")

    # ── Thought 缓冲 ──

    def _buffer_thought(self, trace_id: str, thought: dict):
        """缓存 Thought 用于后续模式分析。"""
        if trace_id not in self._thought_buffer:
            self._thought_buffer[trace_id] = []
        self._thought_buffer[trace_id].append(thought)

        # 限制缓存大小
        if len(self._thought_buffer) > 100:
            oldest = list(self._thought_buffer.keys())[0]
            del self._thought_buffer[oldest]

    def _analyze_thought_sequence(self, trace_id: str) -> list[dict]:
        """分析 Thought 序列，返回检测到的模式列表。"""
        thoughts = self._thought_buffer.get(trace_id, [])
        if len(thoughts) < 3:
            return []

        patterns = []
        type_seq = [t.get("type", "") for t in thoughts]

        # 检测 query → reasoning → action_intent 序列
        if "query" in type_seq and "reasoning" in type_seq and "action_intent" in type_seq:
            patterns.append({
                "trigger": "需要分析并执行复杂任务",
                "action": "先查询上下文，再推理分析，最后执行具体操作",
                "domain": "task_execution",
            })

        return patterns


async def run_learning_observer():
    """入口函数。"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    observer = LearningObserver()

    loop = asyncio.get_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: asyncio.create_task(observer.stop()))

    await observer.start()


if __name__ == "__main__":
    asyncio.run(run_learning_observer())
