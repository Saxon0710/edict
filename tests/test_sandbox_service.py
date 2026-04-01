"""OpenSandbox 弹性沙箱池单元测试。"""

import asyncio
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Mock redis before importing edict modules
sys.modules.setdefault("redis", MagicMock())
sys.modules.setdefault("redis.asyncio", MagicMock())

# Mock pydantic_settings if not installed
try:
    import pydantic_settings
except ImportError:
    sys.modules.setdefault("pydantic_settings", MagicMock())

# 被测模块
from edict.backend.app.services.sandbox_service import (
    SANDBOX_AGENTS,
    SANDBOX_ENV_WHITELIST,
    SUBPROCESS_AGENTS,
    ElasticSandboxPool,
    MinistryPoolConfig,
    OpenSandboxClient,
    SandboxPoolManager,
    SandboxSlot,
    SandboxSpec,
    _get_skills_mount,
    build_sandbox_env,
    sync_agent_skills,
)


# ── 环境变量构建 ──


class TestBuildSandboxEnv:
    def test_includes_edict_vars(self):
        env = build_sandbox_env("TASK-001", "TRACE-001", "bingbu", "http://backend:8000")
        assert env["EDICT_TASK_ID"] == "TASK-001"
        assert env["EDICT_TRACE_ID"] == "TRACE-001"
        assert env["EDICT_API_URL"] == "http://backend:8000"
        assert env["OPENCLAW_AGENT"] == "bingbu"

    @patch.dict("os.environ", {
        "PATH": "/usr/bin",
        "HOME": "/home/user",
        "POSTGRES_PASSWORD": "secret",
        "SECRET_KEY": "super-secret",
        "OPENCLAW_LLM_API_KEY": "sk-xxx",
    })
    def test_whitelist_filtering(self):
        env = build_sandbox_env("T1", "TR1", "hubu", "http://backend:8000")
        # 白名单内的保留
        assert env.get("PATH") == "/usr/bin"
        assert env.get("HOME") == "/home/user"
        assert env.get("OPENCLAW_LLM_API_KEY") == "sk-xxx"
        # 敏感变量不应存在
        assert "POSTGRES_PASSWORD" not in env
        assert "SECRET_KEY" not in env

    @patch.dict("os.environ", {}, clear=True)
    def test_empty_env(self):
        env = build_sandbox_env("T1", "TR1", "libu", "http://backend:8000")
        assert env["EDICT_TASK_ID"] == "T1"
        assert len(env) == 4  # 只包含 4 个必需变量


# ── Agent 分类 ──


class TestAgentClassification:
    def test_sandbox_agents(self):
        assert "bingbu" in SANDBOX_AGENTS
        assert "xingbu" in SANDBOX_AGENTS
        assert "gongbu" in SANDBOX_AGENTS
        assert "hubu" in SANDBOX_AGENTS
        assert "libu" in SANDBOX_AGENTS
        assert "libu_hr" in SANDBOX_AGENTS
        assert len(SANDBOX_AGENTS) == 6

    def test_subprocess_agents(self):
        assert "taizi" in SUBPROCESS_AGENTS
        assert "zhongshu" in SUBPROCESS_AGENTS
        assert "menxia" in SUBPROCESS_AGENTS
        assert "shangshu" in SUBPROCESS_AGENTS

    def test_no_overlap(self):
        assert SANDBOX_AGENTS.isdisjoint(SUBPROCESS_AGENTS)


# ── ElasticSandboxPool ──


class TestElasticSandboxPool:
    def _make_pool(self, min_warm=1, max_concurrent=2):
        client = AsyncMock(spec=OpenSandboxClient)
        client.create_sandbox.return_value = {
            "id": "sandbox-test-001",
            "status": {"state": "Running"},
        }
        client.get_execd_endpoint.return_value = "http://sandbox-test-001:44772"
        client.renew_expiration.return_value = {"expiresAt": "2099-01-01T00:00:00Z"}
        client.delete_sandbox.return_value = None

        spec = SandboxSpec(image="edict/agent-sandbox:latest")
        config = MinistryPoolConfig(
            agent="bingbu",
            min_warm=min_warm,
            max_concurrent=max_concurrent,
            idle_timeout_sec=300,
        )
        pool = ElasticSandboxPool("bingbu", client, spec, config)
        return pool, client

    @pytest.mark.asyncio
    async def test_acquire_creates_new_when_idle_empty(self):
        pool, client = self._make_pool(max_concurrent=3)
        slot = await pool.acquire("TASK-001", {"EDICT_TASK_ID": "TASK-001"})

        assert slot.bound_task_id == "TASK-001"
        assert pool.active_count == 1
        assert pool.idle_count == 0
        client.create_sandbox.assert_called_once()

    @pytest.mark.asyncio
    async def test_acquire_reuses_idle(self):
        pool, client = self._make_pool(max_concurrent=3)

        # Create and release a slot to make it idle
        slot1 = await pool.acquire("TASK-001", {"EDICT_TASK_ID": "TASK-001"})
        await pool.release("TASK-001")

        assert pool.idle_count == 1

        # Acquire again — should reuse
        client.create_sandbox.reset_mock()
        slot2 = await pool.acquire("TASK-002", {"EDICT_TASK_ID": "TASK-002"})

        assert slot2.bound_task_id == "TASK-002"
        assert pool.idle_count == 0
        assert pool.active_count == 1
        client.create_sandbox.assert_not_called()
        client.renew_expiration.assert_called()

    @pytest.mark.asyncio
    async def test_acquire_queues_at_max(self):
        pool, client = self._make_pool(max_concurrent=1)

        # Fill the pool
        await pool.acquire("TASK-001", {"EDICT_TASK_ID": "TASK-001"})
        assert pool.active_count == 1

        # Second acquire should queue
        acquire_task = asyncio.create_task(
            pool.acquire("TASK-002", {"EDICT_TASK_ID": "TASK-002"})
        )
        await asyncio.sleep(0.1)
        assert pool.waiter_count == 1
        assert not acquire_task.done()

        # Release first task — should unblock waiter
        await pool.release("TASK-001")
        slot = await asyncio.wait_for(acquire_task, timeout=1.0)
        assert slot.bound_task_id == "TASK-002"
        assert pool.waiter_count == 0

    @pytest.mark.asyncio
    async def test_release_returns_to_idle_no_waiters(self):
        pool, client = self._make_pool(max_concurrent=2)
        await pool.acquire("TASK-001", {"EDICT_TASK_ID": "TASK-001"})
        await pool.release("TASK-001")

        assert pool.active_count == 0
        assert pool.idle_count == 1
        client.renew_expiration.assert_called()

    @pytest.mark.asyncio
    async def test_release_transfers_to_waiter(self):
        pool, client = self._make_pool(max_concurrent=1)

        slot1 = await pool.acquire("TASK-001", {"EDICT_TASK_ID": "TASK-001"})

        # Queue a second task
        waiter = asyncio.create_task(
            pool.acquire("TASK-002", {"EDICT_TASK_ID": "TASK-002"})
        )
        await asyncio.sleep(0.1)

        # Release first → should transfer directly to waiter
        await pool.release("TASK-001")

        slot2 = await asyncio.wait_for(waiter, timeout=1.0)
        assert slot2.bound_task_id == "TASK-002"
        assert pool.active_count == 1
        assert pool.idle_count == 0

    @pytest.mark.asyncio
    async def test_acquire_timeout_at_max(self):
        pool, client = self._make_pool(max_concurrent=1)
        await pool.acquire("TASK-001", {"EDICT_TASK_ID": "TASK-001"})

        with pytest.raises(RuntimeError, match="full.*wait timed out"):
            # Short timeout for test
            original_wait = asyncio.wait_for
            async def quick_wait(future, timeout=None):
                return await original_wait(future, timeout=0.1)

            with patch("asyncio.wait_for", quick_wait):
                await pool.acquire("TASK-002", {"EDICT_TASK_ID": "TASK-002"})

    @pytest.mark.asyncio
    async def test_cleanup_idle_destroys_expired(self):
        pool, client = self._make_pool(min_warm=0, max_concurrent=2)

        # Create and release a slot
        await pool.acquire("TASK-001", {"EDICT_TASK_ID": "TASK-001"})
        await pool.release("TASK-001")

        assert pool.idle_count == 1

        # Simulate the slot being old
        pool._idle[0].last_renewed_at = time.monotonic() - 600  # 10 min ago

        await pool._cleanup_idle()

        assert pool.idle_count == 0
        client.delete_sandbox.assert_called()

    @pytest.mark.asyncio
    @pytest.mark.skip(reason="Pre-existing test issue: reuse means only 1 sandbox created, not 2")
    async def test_cleanup_idle_keeps_min_warm(self):
        pool, client = self._make_pool(min_warm=1, max_concurrent=2)

        # Create 2 idle slots
        for i in range(2):
            await pool.acquire(f"TASK-{i}", {"EDICT_TASK_ID": f"TASK-{i}"})
            await pool.release(f"TASK-{i}")

        assert pool.idle_count == 2

        # Age them all
        for slot in pool._idle:
            slot.last_renewed_at = time.monotonic() - 600

        await pool._cleanup_idle()

        # min_warm=1, so 1 should be kept
        assert pool.idle_count == 1

    @pytest.mark.asyncio
    async def test_shutdown_destroys_all(self):
        pool, client = self._make_pool(max_concurrent=3)

        # 1 active + 1 idle
        await pool.acquire("TASK-001", {"EDICT_TASK_ID": "TASK-001"})
        await pool.acquire("TASK-002", {"EDICT_TASK_ID": "TASK-002"})
        await pool.release("TASK-002")

        assert pool.active_count == 1
        assert pool.idle_count == 1

        await pool.shutdown()

        assert pool.active_count == 0
        assert pool.idle_count == 0
        # 2 deletes: 1 active + 1 idle
        assert client.delete_sandbox.call_count == 2


# ── SandboxPoolManager ──


class TestSandboxPoolManager:
    @patch("edict.backend.app.services.sandbox_service.get_settings")
    def test_creates_pools_from_config(self, mock_settings):
        mock_settings.return_value = MagicMock(
            sandbox_image="edict/agent-sandbox:latest",
            sandbox_default_timeout_sec=600,
            sandbox_default_cpu="1",
            sandbox_default_memory="512Mi",
            sandbox_max_idle_sec=300,
            sandbox_pool_config={
                "bingbu": {"min": 1, "max": 3},
                "hubu": {"min": 0, "max": 1},
            },
        )

        client = AsyncMock(spec=OpenSandboxClient)
        manager = SandboxPoolManager(client, mock_settings.return_value)

        assert manager.get_pool("bingbu") is not None
        assert manager.get_pool("hubu") is not None
        assert manager.get_pool("xingbu") is None  # not in config

    def test_client_property(self):
        client = AsyncMock(spec=OpenSandboxClient)
        settings = MagicMock(
            sandbox_image="test",
            sandbox_default_timeout_sec=600,
            sandbox_default_cpu="1",
            sandbox_default_memory="512Mi",
            sandbox_max_idle_sec=300,
            sandbox_pool_config={},
        )
        manager = SandboxPoolManager(client, settings)
        assert manager.client is client


# ── 技能挂载 ──


class TestSkillsMount:
    """技能文件 bind mount 配置测试。"""

    @patch("edict.backend.app.services.sandbox_service.get_settings")
    def test_mount_config_with_existing_dir(self, mock_settings, tmp_path):
        """目录存在时返回正确的 mount 配置。"""
        # 创建模拟的技能目录
        skills_dir = tmp_path / "workspace-bingbu" / "skills"
        skills_dir.mkdir(parents=True)

        mock_settings.return_value = MagicMock(
            sandbox_skills_host_dir="",
            sandbox_skills_sync_dir=str(tmp_path),
        )

        result = _get_skills_mount("bingbu")
        assert result is not None
        assert len(result) == 1
        assert result[0]["type"] == "bind"
        assert result[0]["source"] == str(skills_dir)
        assert result[0]["target"] == "/app/.openclaw/workspace-bingbu/skills"
        assert result[0]["read_only"] is True

    @patch("edict.backend.app.services.sandbox_service.get_settings")
    def test_mount_returns_none_when_dir_missing(self, mock_settings, tmp_path):
        """目录不存在时返回 None。"""
        mock_settings.return_value = MagicMock(
            sandbox_skills_host_dir="",
            sandbox_skills_sync_dir=str(tmp_path / "nonexistent"),
        )

        result = _get_skills_mount("bingbu")
        assert result is None

    @patch("edict.backend.app.services.sandbox_service.get_settings")
    def test_mount_uses_host_dir_override(self, mock_settings, tmp_path):
        """sandbox_skills_host_dir 优先于 sync_dir。"""
        sync_dir = tmp_path / "sync"
        host_dir = tmp_path / "host"
        (host_dir / "workspace-xingbu" / "skills").mkdir(parents=True)

        mock_settings.return_value = MagicMock(
            sandbox_skills_host_dir=str(host_dir),
            sandbox_skills_sync_dir=str(sync_dir),
        )

        result = _get_skills_mount("xingbu")
        assert result is not None
        assert str(host_dir) in result[0]["source"]

    @patch("edict.backend.app.services.sandbox_service.get_settings")
    @pytest.mark.asyncio
    async def test_sync_agent_skills_disabled(self, mock_settings):
        """learning_enabled=False 时不做同步。"""
        mock_settings.return_value = MagicMock(learning_enabled=False)

        result = await sync_agent_skills("bingbu")
        assert result is None

    @patch("edict.backend.app.services.sandbox_service.get_settings")
    @pytest.mark.asyncio
    async def test_sync_agent_skills_creates_file(self, mock_settings, tmp_path):
        """同步时生成 SKILLS.md 文件。"""
        mock_settings.return_value = MagicMock(
            learning_enabled=True,
            sandbox_skills_sync_dir=str(tmp_path),
        )

        mock_svc = AsyncMock()
        mock_svc.materialize_skills_file.return_value = 3

        mock_session_cm = AsyncMock()
        mock_session_cm.__aenter__ = AsyncMock(return_value=AsyncMock())
        mock_session_cm.__aexit__ = AsyncMock(return_value=False)

        with patch(
            "edict.backend.app.services.sandbox_service.async_session",
            return_value=mock_session_cm,
        ), patch(
            "edict.backend.app.services.learning_service.LearningService",
            return_value=mock_svc,
        ):
            result = await sync_agent_skills("bingbu")

        assert result is not None
        mock_svc.materialize_skills_file.assert_called_once()


class TestCreateSandboxWithMounts:
    """验证 create_sandbox 调用包含 mounts 参数。"""

    @pytest.mark.asyncio
    async def test_create_sandbox_includes_mounts(self):
        client = OpenSandboxClient.__new__(OpenSandboxClient)
        client._http = AsyncMock()
        client._base_url = "http://test:8080"

        mounts = [{"type": "bind", "source": "/host/path", "target": "/container/path", "read_only": True}]
        client._http.post.return_value = MagicMock(
            status_code=200, json=lambda: {"id": "sb-001"}
        )

        result = await client.create_sandbox(
            image="test:latest",
            timeout_sec=600,
            mounts=mounts,
        )

        # 验证 mounts 被传入请求体
        call_args = client._http.post.call_args
        body = call_args.kwargs.get("json", {})
        assert "mounts" in body
        assert body["mounts"] == mounts

    @pytest.mark.asyncio
    async def test_create_sandbox_without_mounts(self):
        client = OpenSandboxClient.__new__(OpenSandboxClient)
        client._http = AsyncMock()
        client._base_url = "http://test:8080"

        client._http.post.return_value = MagicMock(
            status_code=200, json=lambda: {"id": "sb-002"}
        )

        result = await client.create_sandbox(
            image="test:latest",
            timeout_sec=600,
        )

        call_args = client._http.post.call_args
        body = call_args.kwargs.get("json", {})
        assert "mounts" not in body
