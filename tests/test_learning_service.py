"""持续学习系统单元测试。

纯逻辑测试 — 不依赖数据库，通过 mock 隔离。
"""

import sys
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Clean cached modules for fresh import
for key in list(sys.modules.keys()):
    if key.startswith("edict.backend"):
        del sys.modules[key]

# Mock redis
sys.modules.setdefault("redis", MagicMock())
sys.modules.setdefault("redis.asyncio", MagicMock())

# Mock pydantic_settings if not installed
try:
    import pydantic_settings
except ImportError:
    sys.modules.setdefault("pydantic_settings", MagicMock())

# Patch settings before db.py gets imported
import edict.backend.app.config as config_mod

_original_settings = config_mod.Settings


class _TestSettings(_original_settings):
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "test"
    postgres_user: str = "test"
    postgres_password: str = "test"


config_mod.get_settings = MagicMock(return_value=_TestSettings())

# Now import
from edict.backend.app.models.instinct import (
    Instinct,
    InstinctScope,
    InstinctStatus,
)
from edict.backend.app.services.learning_service import (
    CONFIDENCE_MAX,
    CONFIDENCE_MIN,
    LearningService,
)
from edict.backend.app.workers.learning_worker import LearningObserver


# ── Fixtures ──


def make_instinct(
    trigger="需要修改代码",
    action="先读取现有代码再修改",
    domain="code_edit",
    source_agent="bingbu",
    confidence=0.3,
    observation_count=1,
    status=InstinctStatus.active,
    target_agents=None,
):
    return Instinct(
        id=uuid.uuid4(),
        trigger=trigger,
        action=action,
        domain=domain,
        scope=InstinctScope.agent,
        target_agents=target_agents or [source_agent],
        confidence=confidence,
        observation_count=observation_count,
        success_count=0,
        failure_count=0,
        evidence=[],
        status=status,
        source_agent=source_agent,
        last_observed_agent=source_agent,
    )


# ── Instinct Model ──


class TestInstinctModel:
    def test_scope_enum(self):
        assert InstinctScope.agent.value == "agent"
        assert InstinctScope.ministry.value == "ministry"
        assert InstinctScope.global_.value == "global"

    def test_status_enum(self):
        assert InstinctStatus.draft.value == "draft"
        assert InstinctStatus.active.value == "active"
        assert InstinctStatus.evolving.value == "evolving"
        assert InstinctStatus.deprecated.value == "deprecated"

    def test_to_dict(self):
        d = make_instinct().to_dict()
        assert d["trigger"] == "需要修改代码"
        assert d["domain"] == "code_edit"
        assert d["scope"] == "agent"
        assert d["confidence"] == 0.3
        assert isinstance(d["id"], str)


# ── Confidence Bounds ──


class TestConfidenceBounds:
    def test_min(self):
        assert CONFIDENCE_MIN == 0.2

    def test_max(self):
        assert CONFIDENCE_MAX == 0.95


# ── LearningService ──


class TestObserve:
    @pytest.mark.asyncio
    async def test_create_new(self):
        db = AsyncMock()
        svc = LearningService(db)
        svc._find_similar = AsyncMock(return_value=None)
        await svc.observe("t", "a", "d", "agent")
        assert db.add.called

    @pytest.mark.asyncio
    async def test_merge_similar(self):
        existing = make_instinct(observation_count=2)
        db = AsyncMock()
        svc = LearningService(db)
        svc._find_similar = AsyncMock(return_value=existing)
        r = await svc.observe("t", "a", "d", "agent")
        assert r.observation_count == 3
        assert not db.add.called


class TestConfidence:
    @pytest.mark.asyncio
    async def test_success_increases(self):
        inst = make_instinct(confidence=0.5)
        db = AsyncMock()
        db.get = AsyncMock(return_value=inst)
        svc = LearningService(db)
        r = await svc.record_success(inst.id)
        assert r.confidence == pytest.approx(0.55)

    @pytest.mark.asyncio
    async def test_capped_at_max(self):
        inst = make_instinct(confidence=0.93)
        db = AsyncMock()
        db.get = AsyncMock(return_value=inst)
        svc = LearningService(db)
        r = await svc.record_success(inst.id)
        assert r.confidence == CONFIDENCE_MAX

    @pytest.mark.asyncio
    async def test_failure_decreases(self):
        inst = make_instinct(confidence=0.6)
        db = AsyncMock()
        db.get = AsyncMock(return_value=inst)
        svc = LearningService(db)
        r = await svc.record_failure(inst.id, reason="bad")
        assert r.confidence == pytest.approx(0.5)

    @pytest.mark.asyncio
    async def test_deprecated_on_low(self):
        inst = make_instinct(confidence=0.25)
        db = AsyncMock()
        db.get = AsyncMock(return_value=inst)
        svc = LearningService(db)
        r = await svc.record_failure(inst.id)
        assert r.status == InstinctStatus.deprecated

    @pytest.mark.asyncio
    async def test_not_found(self):
        db = AsyncMock()
        db.get = AsyncMock(return_value=None)
        svc = LearningService(db)
        assert await svc.record_success(uuid.uuid4()) is None


class TestScope:
    @pytest.mark.asyncio
    async def test_promote(self):
        inst = make_instinct(target_agents=["bingbu"])
        db = AsyncMock()
        db.get = AsyncMock(return_value=inst)
        svc = LearningService(db)
        r = await svc.promote_instinct(inst.id, InstinctScope.ministry, ["bingbu", "xingbu"])
        assert r.scope == InstinctScope.ministry
        assert "xingbu" in r.target_agents

    @pytest.mark.asyncio
    async def test_deprecate(self):
        inst = make_instinct()
        db = AsyncMock()
        db.get = AsyncMock(return_value=inst)
        svc = LearningService(db)
        r = await svc.deprecate_instinct(inst.id, reason="old")
        assert r.status == InstinctStatus.deprecated


class TestContext:
    @pytest.mark.asyncio
    async def test_empty(self):
        svc = LearningService(AsyncMock())
        svc.get_active_for_agent = AsyncMock(return_value=[])
        assert await svc.build_instinct_context("x") == ""

    @pytest.mark.asyncio
    async def test_with_data(self):
        i1 = make_instinct(trigger="t1", action="a1", confidence=0.85)
        i2 = make_instinct(trigger="t2", action="a2", confidence=0.7)
        svc = LearningService(AsyncMock())
        svc.get_active_for_agent = AsyncMock(return_value=[i1, i2])
        ctx = await svc.build_instinct_context("bingbu")
        assert "85% 信心" in ctx
        assert "70% 信心" in ctx


class TestFilter:
    @pytest.mark.asyncio
    async def test_agent_scope(self):
        i1 = make_instinct(source_agent="bingbu", target_agents=["bingbu"])
        i2 = make_instinct(source_agent="xingbu", target_agents=["xingbu"])
        mr = MagicMock()
        mr.scalars.return_value.all.return_value = [i1, i2]
        db = AsyncMock()
        db.execute = AsyncMock(return_value=mr)
        svc = LearningService(db)
        r = await svc.get_active_for_agent("bingbu")
        assert len(r) == 1

    @pytest.mark.asyncio
    async def test_global_scope(self):
        inst = make_instinct()
        inst.scope = InstinctScope.global_
        inst.target_agents = []
        mr = MagicMock()
        mr.scalars.return_value.all.return_value = [inst]
        db = AsyncMock()
        db.execute = AsyncMock(return_value=mr)
        svc = LearningService(db)
        assert len(await svc.get_active_for_agent("any")) == 1


class TestSimilarity:
    @pytest.mark.asyncio
    async def test_high_similarity(self):
        ex = make_instinct(trigger="修改代码文件", action="先读取再修改")
        mr = MagicMock()
        mr.scalars.return_value.all.return_value = [ex]
        db = AsyncMock()
        db.execute = AsyncMock(return_value=mr)
        svc = LearningService(db)
        r = await svc._find_similar("修改代码文件", "先读取再修改", "code_edit")
        assert r is not None

    @pytest.mark.asyncio
    async def test_different_domain(self):
        ex = make_instinct(trigger="t", action="a")
        mr = MagicMock()
        mr.scalars.return_value.all.return_value = [ex]
        db = AsyncMock()
        db.execute = AsyncMock(return_value=mr)
        svc = LearningService(db)
        assert await svc._find_similar("x", "y", "other") is None


class TestObserver:
    def test_kanban_regex(self):
        import re
        p = re.compile(r"kanban_update\w*\.py\s+(state|flow|done|block|progress|todo|create|skills)")
        assert p.search("kanban_update_edict.py state JJC-001 Doing")
        assert p.search("kanban_update_edict.py skills")
        assert not p.search("other.py state")

    def test_buffer(self):
        obs = LearningObserver()
        obs._buffer_thought("t1", {"type": "query"})
        obs._buffer_thought("t1", {"type": "reasoning"})
        obs._buffer_thought("t1", {"type": "action_intent"})
        assert len(obs._thought_buffer["t1"]) == 3
        assert obs._analyze_thought_sequence("t1")

    def test_eviction(self):
        obs = LearningObserver()
        for i in range(105):
            obs._buffer_thought(f"t{i}", {"type": "query"})
        assert len(obs._thought_buffer) <= 101
