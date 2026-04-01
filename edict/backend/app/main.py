"""Edict Backend — FastAPI 应用入口。

Lifespan 管理：
- startup: 连接 Redis Event Bus, 初始化数据库
- shutdown: 关闭连接

路由：
- /api/tasks — 任务 CRUD
- /api/agents — Agent 信息
- /api/events — 事件查询
- /api/admin — 管理操作
- /ws — WebSocket 实时推送
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .services.event_bus import get_event_bus
from .api import tasks, agents, events, admin, websocket
from .api import legacy
from .api import documents, stories
from .api import instincts
from .a2a.routers import router as a2a_router
from .a2a.registry import get_agent_registry, shutdown_agent_registry

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
log = logging.getLogger("edict")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理。"""
    settings = get_settings()
    log.info(f"Edict Backend starting on port {settings.port}...")

    # 连接 Event Bus
    bus = await get_event_bus()
    log.info("Event Bus connected")

    # A2A 初始化（受 a2a_enabled 开关控制）
    if settings.a2a_enabled:
        registry = await get_agent_registry()
        log.info(f"A2A protocol enabled: {len(registry.list_agents())} agents registered")

    yield

    # 清理
    if settings.a2a_enabled:
        await shutdown_agent_registry()
    await bus.close()
    log.info("Edict Backend shutdown complete")


app = FastAPI(
    title="Edict 三省六部",
    description="事件驱动的 AI Agent 协作平台",
    version="2.0.0",
    lifespan=lifespan,
)

# CORS — 开发环境允许所有来源
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(tasks.router, prefix="/api/tasks", tags=["tasks"])
app.include_router(agents.router, prefix="/api/agents", tags=["agents"])
app.include_router(events.router, prefix="/api/events", tags=["events"])
app.include_router(admin.router, prefix="/api/admin", tags=["admin"])
app.include_router(websocket.router, tags=["websocket"])
app.include_router(legacy.router, prefix="/api/tasks", tags=["legacy"])
app.include_router(documents.router, prefix="/api/tasks/{task_id}/documents", tags=["documents"])
app.include_router(stories.router, prefix="/api/tasks/{task_id}/stories", tags=["stories"])
app.include_router(instincts.router, prefix="/api/instincts", tags=["instincts"])

# A2A 路由（受 a2a_enabled 开关控制）
if get_settings().a2a_enabled:
    app.include_router(a2a_router, tags=["a2a"])


@app.get("/health")
async def health():
    return {"status": "ok", "version": "2.0.0", "engine": "edict"}


@app.get("/api")
async def api_root():
    return {
        "name": "Edict 三省六部 API",
        "version": "2.0.0",
        "endpoints": {
            "tasks": "/api/tasks",
            "agents": "/api/agents",
            "events": "/api/events",
            "admin": "/api/admin",
            "websocket": "/ws",
            "health": "/health",
        },
    }
