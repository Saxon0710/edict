"""OpenSandbox 弹性沙箱池服务。

混合执行模式（Mode C）：
- 核心调度层（太子/中书/门下/尚书）→ 裸子进程
- 执行层（六部）→ OpenSandbox 沙箱隔离

每个部维护一个弹性池 (ElasticSandboxPool)：
- min_warm 个常驻预热沙箱
- max_concurrent 个最大并发沙箱
- acquire 时绑定 task_id，release 时解绑
- 复用时调用 renew-expiration 续期
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from ..config import Settings, get_settings
from ..db import async_session

log = logging.getLogger("edict.sandbox")

# ── Agent 分类 ──

SANDBOX_AGENTS = frozenset({"bingbu", "xingbu", "gongbu", "hubu", "libu", "libu_hr"})
SUBPROCESS_AGENTS = frozenset({"taizi", "zhongshu", "menxia", "shangshu", "zaochao"})

# ── 环境变量白名单 ──

SANDBOX_ENV_WHITELIST = frozenset({
    "PATH", "HOME", "LANG", "LC_ALL", "PYTHONPATH",
    "OPENCLAW_LLM_API_KEY", "OPENCLAW_LLM_BASE_URL", "OPENCLAW_LLM_MODEL",
})


# ── 数据类 ──


@dataclass
class SandboxSpec:
    """创建沙箱的不可变规格。"""
    image: str
    timeout_sec: int = 600
    cpu: str = "1"
    memory: str = "512Mi"


@dataclass
class MinistryPoolConfig:
    """单个部的弹性池配置。"""
    agent: str
    min_warm: int = 1
    max_concurrent: int = 2
    idle_timeout_sec: int = 300


@dataclass
class SandboxSlot:
    """池中的单个沙箱实例。"""
    sandbox_id: str
    agent: str
    execd_url: str
    created_at: float = field(default_factory=time.monotonic)
    bound_task_id: str | None = None
    bound_at: float | None = None
    last_renewed_at: float = field(default_factory=time.monotonic)

    @property
    def is_idle(self) -> bool:
        return self.bound_task_id is None


@dataclass
class SandboxResult:
    """沙箱执行结果。"""
    returncode: int
    stdout: str
    stderr: str
    sandbox_id: str
    reused: bool
    duration_ms: int


@dataclass
class PoolStats:
    """池统计信息。"""
    created: int = 0
    reused: int = 0
    released: int = 0
    destroyed: int = 0
    queued_waits: int = 0
    queue_timeouts: int = 0


# ── 环境变量构建 ──


def build_sandbox_env(
    task_id: str,
    trace_id: str,
    agent: str,
    api_url: str,
    story_code: str = "",
) -> dict[str, str]:
    """构建沙箱内最小环境变量集。

    只保留白名单中的系统变量 + Edict/Agent 必需变量，
    避免将 POSTGRES_PASSWORD、SECRET_KEY 等泄露到沙箱。
    """
    env = {k: v for k, v in os.environ.items() if k in SANDBOX_ENV_WHITELIST}
    env.update({
        "EDICT_TASK_ID": task_id,
        "EDICT_TRACE_ID": trace_id,
        "EDICT_API_URL": api_url,
        "OPENCLAW_AGENT": agent,
    })

    if story_code:
        env["EDICT_STORY_CODE"] = story_code

    return env


# ── 技能文件同步 ──


async def sync_agent_skills(agent: str) -> str | None:
    """将 agent 的 active instincts 同步到宿主机技能文件。

    在沙箱创建前调用，生成 SKILLS.md 供 bind mount 注入容器。

    Returns:
        宿主机技能目录路径（用于 mount），或 None。
    """
    settings = get_settings()
    if not settings.learning_enabled:
        return None

    sync_root = (
        Path(settings.sandbox_skills_sync_dir)
        if settings.sandbox_skills_sync_dir
        else Path.home() / ".openclaw"
    )
    skills_dir = sync_root / f"workspace-{agent}" / "skills" / "instinct"
    skill_file = skills_dir / "SKILLS.md"

    try:
        from ..services.learning_service import LearningService

        async with async_session() as db:
            svc = LearningService(db)
            count = await svc.materialize_skills_file(agent, skill_file)
            await db.commit()
        if count > 0:
            log.info(f"Synced {count} skills for {agent} -> {skill_file}")
        return str(sync_root / f"workspace-{agent}" / "skills")
    except Exception as e:
        log.warning(f"Failed to sync skills for {agent}: {e}")
        return None


def _get_skills_mount(agent: str) -> list[dict] | None:
    """构建技能目录的 bind mount 配置。

    Returns:
        OpenSandbox mounts 列表，或 None（目录不存在时）。
    """
    settings = get_settings()
    host_dir = (
        settings.sandbox_skills_host_dir
        or settings.sandbox_skills_sync_dir
        or str(Path.home() / ".openclaw")
    )
    host_skills = Path(host_dir) / f"workspace-{agent}" / "skills"
    if not host_skills.exists():
        return None
    return [{
        "type": "bind",
        "source": str(host_skills),
        "target": f"/app/.openclaw/workspace-{agent}/skills",
        "read_only": True,
    }]


# ── OpenSandbox HTTP 客户端 ──


class OpenSandboxClient:
    """OpenSandbox REST API 异步客户端。"""

    def __init__(self, base_url: str, api_key: str = "", timeout: float = 30.0):
        headers = {}
        if api_key:
            headers["OPEN-SANDBOX-API-KEY"] = api_key
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=timeout,
        )
        self._base_url = base_url.rstrip("/")

    async def health_check(self) -> bool:
        """探测 OpenSandbox 服务是否可达。"""
        try:
            resp = await self._http.get("/health")
            return resp.status_code == 200
        except Exception:
            return False

    async def create_sandbox(
        self,
        image: str,
        timeout_sec: int,
        entrypoint: list[str] | None = None,
        env: dict[str, str] | None = None,
        metadata: dict[str, str] | None = None,
        cpu: str = "1",
        memory: str = "512Mi",
        mounts: list[dict] | None = None,
    ) -> dict[str, Any]:
        """POST /v1/sandboxes — 创建沙箱。"""
        body: dict[str, Any] = {
            "image": {"uri": image},
            "timeout": timeout_sec,
            "resourceLimits": {"cpu": cpu, "memory": memory},
            "entrypoint": entrypoint or ["tail", "-f", "/dev/null"],
        }
        if env:
            body["env"] = env
        if metadata:
            body["metadata"] = metadata
        if mounts:
            body["mounts"] = mounts

        resp = await self._http.post("/v1/sandboxes", json=body)
        resp.raise_for_status()
        return resp.json()

    async def renew_expiration(
        self, sandbox_id: str, new_expires_at: str
    ) -> dict[str, Any]:
        """POST /v1/sandboxes/{id}/renew-expiration — 续期。"""
        resp = await self._http.post(
            f"/v1/sandboxes/{sandbox_id}/renew-expiration",
            json={"expiresAt": new_expires_at},
        )
        resp.raise_for_status()
        return resp.json()

    async def delete_sandbox(self, sandbox_id: str) -> None:
        """DELETE /v1/sandboxes/{id} — 销毁沙箱。"""
        resp = await self._http.delete(f"/v1/sandboxes/{sandbox_id}")
        if resp.status_code not in (204, 404):
            resp.raise_for_status()

    async def get_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        """GET /v1/sandboxes/{id} — 查询沙箱信息。"""
        resp = await self._http.get(f"/v1/sandboxes/{sandbox_id}")
        resp.raise_for_status()
        return resp.json()

    async def execute_command(
        self,
        execd_url: str,
        command: str,
        env: dict[str, str] | None = None,
        timeout_sec: int = 300,
    ) -> dict[str, Any]:
        """在沙箱 execd 端点执行命令。

        execd 端点运行在沙箱容器的 44772 端口上，
        接受 JSON body 并返回执行结果。
        """
        body: dict[str, Any] = {
            "command": command,
            "timeout": timeout_sec,
        }
        if env:
            body["env"] = env

        # execd_url 是完整 URL（如 http://sandbox-host:44772）
        # 不经过 base_url，直接请求
        client = httpx.AsyncClient(timeout=timeout_sec + 10)
        try:
            resp = await client.post(
                f"{execd_url}/exec",
                json=body,
            )
            resp.raise_for_status()
            return resp.json()
        finally:
            await client.aclose()

    async def get_execd_endpoint(
        self, sandbox_id: str, port: int = 44772
    ) -> str:
        """获取沙箱 execd 端点的可访问 URL。"""
        resp = await self._http.get(
            f"/v1/sandboxes/{sandbox_id}/endpoints/{port}"
        )
        resp.raise_for_status()
        data = resp.json()
        return data["endpoint"]

    async def close(self) -> None:
        await self._http.aclose()


# ── 弹性沙箱池 ──


class ElasticSandboxPool:
    """单个部的弹性沙箱池。

    管理该部的所有沙箱实例，支持：
    - acquire(task_id) → 获取沙箱（idle 复用 / 新建 / 排队等待）
    - release(task_id) → 释放沙箱（转交等待者 / 归 idle）
    - 后台任务：清理超时 idle 沙箱、保持 min_warm 预热
    """

    def __init__(
        self,
        agent: str,
        client: OpenSandboxClient,
        spec: SandboxSpec,
        config: MinistryPoolConfig,
    ):
        self._agent = agent
        self._client = client
        self._spec = spec
        self._config = config
        self._lock = asyncio.Lock()
        self._idle: list[SandboxSlot] = []
        self._active: dict[str, SandboxSlot] = {}  # task_id → slot
        self._waiters: deque[tuple[str, asyncio.Future]] = deque()
        self._background_tasks: list[asyncio.Task] = []
        self._stats = PoolStats()
        self._running = False

    @property
    def stats(self) -> PoolStats:
        return self._stats

    @property
    def active_count(self) -> int:
        return len(self._active)

    @property
    def idle_count(self) -> int:
        return len(self._idle)

    @property
    def waiter_count(self) -> int:
        return len(self._waiters)

    async def start_background_tasks(self) -> None:
        """启动后台清理和预热任务。"""
        self._running = True
        settings = get_settings()
        cleanup_interval = settings.sandbox_cleanup_interval_sec

        self._background_tasks.append(
            asyncio.create_task(self._cleanup_loop(cleanup_interval))
        )
        self._background_tasks.append(
            asyncio.create_task(self._warmup_loop(cleanup_interval))
        )
        log.info(
            f"Pool[{self._agent}] started: min={self._config.min_warm}, "
            f"max={self._config.max_concurrent}, idle_timeout={self._config.idle_timeout_sec}s"
        )

    async def acquire(self, task_id: str, env: dict[str, str]) -> SandboxSlot:
        """获取一个沙箱并绑定 task_id。

        优先级：idle 复用 > 新建 > 排队等待
        """
        async with self._lock:
            # 1. 有 idle → 弹出，续期，绑定
            if self._idle:
                slot = self._idle.pop()
                try:
                    await self._renew(slot)
                except Exception as e:
                    log.warning(
                        f"Pool[{self._agent}] renew failed for idle slot "
                        f"{slot.sandbox_id}, creating new: {e}"
                    )
                    await self._safe_delete(slot.sandbox_id)
                    slot = await self._create(task_id, env)
                else:
                    # 刷新技能文件（bind mount 自动同步到容器）
                    await sync_agent_skills(self._agent)
                    slot.bound_task_id = task_id
                    slot.bound_at = time.monotonic()
                    self._active[task_id] = slot
                    self._stats.reused += 1
                    log.debug(
                        f"Pool[{self._agent}] reused {slot.sandbox_id} for {task_id}"
                    )
                    return slot

            # 2. 无 idle，未达 max → 新建
            if len(self._active) < self._config.max_concurrent:
                slot = await self._create(task_id, env)
                self._active[task_id] = slot
                return slot

            # 3. 已达 max → 入队等待
            future = asyncio.get_event_loop().create_future()
            self._waiters.append((task_id, future))
            self._stats.queued_waits += 1
            log.info(
                f"Pool[{self._agent}] at max capacity ({self._config.max_concurrent}), "
                f"task {task_id} queued ({len(self._waiters)} waiters)"
            )

        # 在 lock 外等待
        try:
            return await asyncio.wait_for(future, timeout=300)
        except asyncio.TimeoutError:
            # 超时，从等待队列中移除
            async with self._lock:
                self._waiters = deque(
                    (tid, f) for tid, f in self._waiters if tid != task_id
                )
            self._stats.queue_timeouts += 1
            raise RuntimeError(
                f"Pool[{self._agent}] full, task {task_id} wait timed out"
            )

    async def release(self, task_id: str) -> None:
        """释放沙箱，解绑 task_id。"""
        async with self._lock:
            slot = self._active.pop(task_id, None)
            if not slot:
                return
            slot.bound_task_id = None
            slot.bound_at = None

            # 有等待者 → 直接转交
            if self._waiters:
                waiter_task_id, future = self._waiters.popleft()
                slot.bound_task_id = waiter_task_id
                slot.bound_at = time.monotonic()
                self._active[waiter_task_id] = slot
                if not future.done():
                    future.set_result(slot)
                log.debug(
                    f"Pool[{self._agent}] transferred {slot.sandbox_id} "
                    f"from {task_id} to waiting {waiter_task_id}"
                )
                return

            # 无等待者 → 续期归 idle
            try:
                await self._renew(slot)
            except Exception as e:
                log.warning(
                    f"Pool[{self._agent}] renew on release failed, "
                    f"destroying {slot.sandbox_id}: {e}"
                )
                await self._safe_delete(slot.sandbox_id)
                return

            self._idle.append(slot)
            self._stats.released += 1
            log.debug(
                f"Pool[{self._agent}] released {slot.sandbox_id} from {task_id} → idle"
            )

    async def _create(self, task_id: str, env: dict[str, str]) -> SandboxSlot:
        """创建新沙箱并绑定 task_id。"""
        # 同步技能文件到宿主机
        await sync_agent_skills(self._agent)
        mounts = _get_skills_mount(self._agent)

        result = await self._client.create_sandbox(
            image=self._spec.image,
            timeout_sec=self._spec.timeout_sec,
            cpu=self._spec.cpu,
            memory=self._spec.memory,
            metadata={
                "agent": self._agent,
                "task_id": task_id,
                "pool": "edict",
            },
            mounts=mounts,
        )
        sandbox_id = result["id"]

        # 获取 execd 端点
        try:
            execd_url = await self._client.get_execd_endpoint(sandbox_id, 44772)
        except Exception:
            # fallback: 使用 sandbox_id 构造
            execd_url = f"http://{sandbox_id}:44772"

        slot = SandboxSlot(
            sandbox_id=sandbox_id,
            agent=self._agent,
            execd_url=execd_url,
            bound_task_id=task_id,
            bound_at=time.monotonic(),
        )
        self._stats.created += 1
        log.info(
            f"Pool[{self._agent}] created sandbox {sandbox_id} for task {task_id}"
        )
        return slot

    async def _renew(self, slot: SandboxSlot) -> None:
        """续期沙箱 TTL。"""
        import datetime as dt

        new_expires = (
            datetime.now(timezone.utc) + dt.timedelta(seconds=self._spec.timeout_sec)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        await self._client.renew_expiration(slot.sandbox_id, new_expires)
        slot.last_renewed_at = time.monotonic()

    async def _safe_delete(self, sandbox_id: str) -> None:
        """安全删除沙箱，忽略错误。"""
        try:
            await self._client.delete_sandbox(sandbox_id)
            self._stats.destroyed += 1
        except Exception as e:
            log.warning(f"Failed to delete sandbox {sandbox_id}: {e}")

    async def _cleanup_loop(self, interval_sec: int) -> None:
        """后台任务：清理超时 idle 沙箱，保底 min_warm 个。"""
        while self._running:
            await asyncio.sleep(interval_sec)
            try:
                await self._cleanup_idle()
            except Exception as e:
                log.error(f"Pool[{self._agent}] cleanup error: {e}")

    async def _cleanup_idle(self) -> None:
        """清理超时的 idle 沙箱。"""
        now = time.monotonic()
        to_keep: list[SandboxSlot] = []
        to_destroy: list[SandboxSlot] = []

        async with self._lock:
            for slot in self._idle:
                age = now - slot.last_renewed_at
                # 保底 min_warm 个最新的
                if len(to_keep) < self._config.min_warm:
                    to_keep.append(slot)
                elif age > self._config.idle_timeout_sec:
                    to_destroy.append(slot)
                else:
                    to_keep.append(slot)

            self._idle = to_keep

        for slot in to_destroy:
            await self._safe_delete(slot.sandbox_id)
            log.debug(
                f"Pool[{self._agent}] destroyed idle sandbox "
                f"{slot.sandbox_id} (age={now - slot.last_renewed_at:.0f}s)"
            )

    async def _warmup_loop(self, interval_sec: int) -> None:
        """后台任务：确保 min_warm 个预热沙箱。"""
        while self._running:
            await asyncio.sleep(interval_sec)
            try:
                await self._ensure_min_warm()
            except Exception as e:
                log.error(f"Pool[{self._agent}] warmup error: {e}")

    async def _ensure_min_warm(self) -> None:
        """确保 min_warm 个预热沙箱存在。"""
        async with self._lock:
            total = len(self._idle) + len(self._active)
            needed = self._config.min_warm - total

        for _ in range(max(0, needed)):
            try:
                # 预热沙箱也同步技能
                await sync_agent_skills(self._agent)
                mounts = _get_skills_mount(self._agent)

                result = await self._client.create_sandbox(
                    image=self._spec.image,
                    timeout_sec=self._spec.timeout_sec,
                    cpu=self._spec.cpu,
                    memory=self._spec.memory,
                    metadata={"agent": self._agent, "pool": "edict", "warm": "true"},
                    mounts=mounts,
                )
                sandbox_id = result["id"]
                try:
                    execd_url = await self._client.get_execd_endpoint(
                        sandbox_id, 44772
                    )
                except Exception:
                    execd_url = f"http://{sandbox_id}:44772"

                slot = SandboxSlot(
                    sandbox_id=sandbox_id,
                    agent=self._agent,
                    execd_url=execd_url,
                )
                async with self._lock:
                    self._idle.append(slot)
                self._stats.created += 1
                log.debug(
                    f"Pool[{self._agent}] warmup created sandbox {sandbox_id}"
                )
            except Exception as e:
                log.warning(f"Pool[{self._agent}] warmup create failed: {e}")

    async def shutdown(self) -> None:
        """销毁所有沙箱（active + idle），取消等待者。"""
        self._running = False

        # 取消后台任务
        for task in self._background_tasks:
            task.cancel()
        await asyncio.gather(*self._background_tasks, return_exceptions=True)
        self._background_tasks.clear()

        # 取消等待者
        async with self._lock:
            for task_id, future in self._waiters:
                if not future.done():
                    future.set_exception(
                        RuntimeError(f"Pool[{self._agent}] shutting down")
                    )
            self._waiters.clear()

            # 销毁所有 active
            for slot in self._active.values():
                await self._safe_delete(slot.sandbox_id)
            self._active.clear()

            # 销毁所有 idle
            for slot in self._idle:
                await self._safe_delete(slot.sandbox_id)
            self._idle.clear()

        log.info(
            f"Pool[{self._agent}] shutdown: "
            f"created={self._stats.created}, reused={self._stats.reused}, "
            f"destroyed={self._stats.destroyed}"
        )


# ── 池管理器 ──


class SandboxPoolManager:
    """管理六个部的弹性沙箱池。"""

    def __init__(self, client: OpenSandboxClient, settings: Settings):
        self._client = client
        self._settings = settings
        self._pools: dict[str, ElasticSandboxPool] = {}

        spec = SandboxSpec(
            image=settings.sandbox_image,
            timeout_sec=settings.sandbox_default_timeout_sec,
            cpu=settings.sandbox_default_cpu,
            memory=settings.sandbox_default_memory,
        )

        for agent_id, cfg in settings.sandbox_pool_config.items():
            pool_config = MinistryPoolConfig(
                agent=agent_id,
                min_warm=cfg.get("min", 1),
                max_concurrent=cfg.get("max", 2),
                idle_timeout_sec=settings.sandbox_max_idle_sec,
            )
            self._pools[agent_id] = ElasticSandboxPool(
                agent=agent_id,
                client=client,
                spec=spec,
                config=pool_config,
            )

    async def start(self) -> None:
        """启动所有池的后台任务。"""
        for pool in self._pools.values():
            await pool.start_background_tasks()
        log.info(
            f"SandboxPoolManager started with {len(self._pools)} ministry pools"
        )

    def get_pool(self, agent: str) -> ElasticSandboxPool | None:
        """获取指定部的沙箱池。"""
        return self._pools.get(agent)

    @property
    def client(self) -> OpenSandboxClient:
        """获取底层 OpenSandbox 客户端。"""
        return self._client

    def pool_stats(self) -> dict[str, dict]:
        """返回所有池的统计信息。"""
        return {
            agent: {
                "active": pool.active_count,
                "idle": pool.idle_count,
                "waiters": pool.waiter_count,
                "stats": {
                    "created": pool.stats.created,
                    "reused": pool.stats.reused,
                    "destroyed": pool.stats.destroyed,
                    "queued_waits": pool.stats.queued_waits,
                    "queue_timeouts": pool.stats.queue_timeouts,
                },
            }
            for agent, pool in self._pools.items()
        }

    async def shutdown(self) -> None:
        """关闭所有池，销毁所有沙箱。"""
        for pool in self._pools.values():
            await pool.shutdown()
        await self._client.close()
        log.info("SandboxPoolManager shutdown complete")
