"""Dispatch Worker — 消费 task.dispatch 事件，执行 OpenClaw agent 调用。

混合执行模式（Mode C）：
- 核心调度层（太子/中书/门下/尚书）→ 裸子进程
- 执行层（六部）→ OpenSandbox 沙箱隔离

流程:
1. 从 task.dispatch stream 消费事件
2. 根据 agent 类型选择子进程或沙箱执行
3. 解析 agent 输出（kanban_update.py 调用结果）
4. ACK 事件
"""

import asyncio
import logging
import os
import shlex
import signal
import subprocess
import time
import uuid
from datetime import datetime, timezone

from ..config import get_settings
from ..db import async_session
from ..services.event_bus import (
    EventBus,
    TOPIC_TASK_DISPATCH,
    TOPIC_TASK_STATUS,
    TOPIC_AGENT_THOUGHTS,
    TOPIC_AGENT_HEARTBEAT,
)
from ..services.learning_service import LearningService
from ..services.sandbox_service import (
    SANDBOX_AGENTS,
    OpenSandboxClient,
    SandboxPoolManager,
    build_sandbox_env,
)

log = logging.getLogger("edict.dispatcher")

GROUP = "dispatcher"
CONSUMER = "disp-1"


class DispatchWorker:
    """Agent 派发 Worker — 调用 OpenClaw CLI 执行 agent 任务。

    混合执行模式：
    - 核心调度层 → 裸子进程（_call_openclaw）
    - 执行层（六部）→ OpenSandbox 沙箱（_call_in_sandbox）
    """

    def __init__(self, max_concurrent: int = 3):
        self.bus = EventBus()
        self._running = False
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._active_tasks: dict[str, asyncio.Task] = {}
        self._pool_manager: SandboxPoolManager | None = None

    async def start(self):
        await self.bus.connect()
        await self.bus.ensure_consumer_group(TOPIC_TASK_DISPATCH, GROUP)
        self._running = True

        # Sandbox 初始化
        settings = get_settings()
        if settings.sandbox_enabled:
            client = OpenSandboxClient(
                settings.sandbox_api_url, settings.sandbox_api_key
            )
            if await client.health_check():
                self._pool_manager = SandboxPoolManager(client, settings)
                await self._pool_manager.start()
                log.info("Dispatch worker started (mode: hybrid)")
            else:
                log.warning(
                    "OpenSandbox unreachable at %s, falling back to subprocess-only",
                    settings.sandbox_api_url,
                )
                log.info("Dispatch worker started (mode: subprocess)")
        else:
            log.info("Dispatch worker started (mode: subprocess)")

        # 恢复崩溃遗留
        await self._recover_pending()

        while self._running:
            try:
                await self._poll_cycle()
            except Exception as e:
                log.error(f"Dispatch poll error: {e}", exc_info=True)
                await asyncio.sleep(2)

    async def stop(self):
        self._running = False
        # 等待进行中的 agent 调用完成
        if self._active_tasks:
            log.info(f"Waiting for {len(self._active_tasks)} active dispatches...")
            await asyncio.gather(*self._active_tasks.values(), return_exceptions=True)
        # 清理沙箱池
        if self._pool_manager:
            await self._pool_manager.shutdown()
            self._pool_manager = None
        await self.bus.close()
        log.info("Dispatch worker stopped")

    async def _recover_pending(self):
        events = await self.bus.claim_stale(
            TOPIC_TASK_DISPATCH, GROUP, CONSUMER, min_idle_ms=60000, count=20
        )
        if events:
            log.info(f"Recovering {len(events)} stale dispatch events")
            for entry_id, event in events:
                await self._dispatch(entry_id, event)

    async def _poll_cycle(self):
        events = await self.bus.consume(
            TOPIC_TASK_DISPATCH, GROUP, CONSUMER, count=3, block_ms=2000
        )
        for entry_id, event in events:
            # 每个派发在独立任务中执行，带并发控制
            task = asyncio.create_task(self._dispatch(entry_id, event))
            task_id = event.get("payload", {}).get("task_id", entry_id)
            self._active_tasks[task_id] = task
            task.add_done_callback(lambda t, tid=task_id: self._active_tasks.pop(tid, None))

    async def _dispatch(self, entry_id: str, event: dict):
        """执行一次 agent 派发。"""
        async with self._semaphore:
            payload = event.get("payload", {})
            task_id = payload.get("task_id", "")
            agent = payload.get("agent", "")
            message = payload.get("message", "")
            trace_id = event.get("trace_id", "")
            state = payload.get("state", "")
            story_code = payload.get("story_code", "")

            log.info(f"🔄 Dispatching task {task_id} → agent '{agent}' state={state} story={story_code}")

            # 注入学习上下文（已验证经验）
            learning_context = ""
            applied_instinct_ids: list[str] = []
            settings = get_settings()
            if settings.learning_enabled:
                try:
                    async with async_session() as db:
                        svc = LearningService(db)
                        learning_context = await svc.build_instinct_context(agent)
                        applicable = await svc.get_active_for_agent(agent)
                        applied_instinct_ids = [str(i.id) for i in applicable]
                except Exception as e:
                    log.warning(f"Failed to inject learning context: {e}")

            if learning_context:
                message = f"{message}\n\n---\n{learning_context}"
                log.info(f"Injected {len(applied_instinct_ids)} instincts into agent '{agent}' context")

            # 发布心跳
            await self.bus.publish(
                topic=TOPIC_AGENT_HEARTBEAT,
                trace_id=trace_id,
                event_type="agent.dispatch.start",
                producer="dispatcher",
                payload={"task_id": task_id, "agent": agent},
            )

            try:
                # 路由：六部 → 沙箱，其余 → 子进程
                if self._pool_manager and agent in SANDBOX_AGENTS:
                    result = await self._call_in_sandbox(
                        agent, message, task_id, trace_id
                    )
                else:
                    result = await self._call_openclaw(
                        agent, message, task_id, trace_id
                    )

                # 发布 agent 输出
                await self.bus.publish(
                    topic=TOPIC_AGENT_THOUGHTS,
                    trace_id=trace_id,
                    event_type="agent.output",
                    producer=f"agent.{agent}",
                    payload={
                        "task_id": task_id,
                        "agent": agent,
                        "output": result.get("stdout", ""),
                        "return_code": result.get("returncode", -1),
                        "applied_instinct_ids": applied_instinct_ids,
                    },
                )

                if result.get("returncode") == 0:
                    log.info(f"✅ Agent '{agent}' completed task {task_id}")
                else:
                    log.warning(
                        f"⚠️ Agent '{agent}' returned non-zero for task {task_id}: "
                        f"rc={result.get('returncode')}"
                    )

                # ACK — 事件处理完毕
                await self.bus.ack(TOPIC_TASK_DISPATCH, GROUP, entry_id)

            except Exception as e:
                log.error(f"❌ Dispatch failed: task {task_id} → {agent}: {e}", exc_info=True)
                # 不 ACK → Redis 会重新投递给其他消费者

    async def _call_openclaw(
        self,
        agent: str,
        message: str,
        task_id: str,
        trace_id: str,
    ) -> dict:
        """异步调用 OpenClaw CLI — 在线程池中执行。"""
        settings = get_settings()
        cmd = [
            settings.openclaw_bin,
            "agent",
            "--agent", agent,
            "-m", message,
        ]

        env = os.environ.copy()
        env["EDICT_TASK_ID"] = task_id
        env["EDICT_TRACE_ID"] = trace_id
        env["EDICT_API_URL"] = f"http://localhost:{settings.port}"

        log.debug(f"Executing: {' '.join(cmd)}")

        def _run():
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    env=env,
                    cwd=settings.openclaw_project_dir or None,
                )
                return {
                    "returncode": proc.returncode,
                    "stdout": proc.stdout[-5000:] if proc.stdout else "",
                    "stderr": proc.stderr[-2000:] if proc.stderr else "",
                }
            except subprocess.TimeoutExpired:
                return {"returncode": -1, "stdout": "", "stderr": "TIMEOUT after 300s"}
            except FileNotFoundError:
                return {"returncode": -1, "stdout": "", "stderr": "openclaw command not found"}

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _run)

    async def _call_in_sandbox(
        self,
        agent: str,
        message: str,
        task_id: str,
        trace_id: str,
    ) -> dict:
        """在 OpenSandbox 沙箱中执行 agent 任务。"""
        settings = get_settings()
        pool = self._pool_manager.get_pool(agent)

        if pool is None:
            log.warning(
                "No sandbox pool for agent '%s', falling back to subprocess",
                agent,
            )
            return await self._call_openclaw(agent, message, task_id, trace_id)

        api_url = settings.sandbox_api_url_from_container
        env = build_sandbox_env(task_id, trace_id, agent, api_url)
        # 传递 story_code 让沙箱内 agent 知道自己的用户故事编号
        if story_code:
            env["EDICT_STORY_CODE"] = story_code
        start_time = time.monotonic()

        slot = await pool.acquire(task_id, env)
        reused = time.monotonic() - slot.last_renewed_at < 60 if slot.last_renewed_at else False

        try:
            cmd = f"openclaw agent --agent {agent} -m {shlex.quote(message)}"
            exec_result = await self._pool_manager.client.execute_command(
                slot.execd_url, cmd, env, timeout_sec=settings.dispatch_timeout_sec
            )
            duration_ms = int((time.monotonic() - start_time) * 1000)
            return {
                "returncode": exec_result.get("exit_code", -1),
                "stdout": exec_result.get("stdout", "")[-5000:],
                "stderr": exec_result.get("stderr", "")[-2000:],
                "sandbox_id": slot.sandbox_id,
                "reused": reused,
                "duration_ms": duration_ms,
            }
        except Exception as e:
            log.error(
                "Sandbox %s execution failed for task %s: %s",
                slot.sandbox_id, task_id, e,
            )
            return {
                "returncode": -1,
                "stdout": "",
                "stderr": f"SANDBOX_ERROR: {e}",
                "sandbox_id": slot.sandbox_id,
                "reused": False,
                "duration_ms": int((time.monotonic() - start_time) * 1000),
            }
        finally:
            await pool.release(task_id)


async def run_dispatcher():
    """入口函数 — 用于直接运行 worker。"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    worker = DispatchWorker()

    loop = asyncio.get_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: asyncio.create_task(worker.stop()))

    await worker.start()


if __name__ == "__main__":
    asyncio.run(run_dispatcher())
