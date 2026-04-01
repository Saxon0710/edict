"""A2A JSON-RPC Server — 处理 A2A 协议请求。

实现 Phase 1 的 4 个 JSON-RPC 方法:
- SendMessage: 创建/继续任务
- GetTask: 查询任务
- CancelTask: 取消任务
- ListTasks: 列出任务

Phase 2 方法返回 UnsupportedOperation 错误。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..services.event_bus import EventBus, get_event_bus
from ..services.task_service import TaskService
from ..models.task import TaskState, TERMINAL_STATES
from .models import (
    JsonRpcRequest,
    JsonRpcResponse,
    JsonRpcError,
    A2ATask,
    SendMessageParams,
    GetTaskParams,
    CancelTaskParams,
    A2A_TASK_NOT_FOUND,
    A2A_TASK_NOT_CANCELABLE,
    A2A_UNSUPPORTED_OPERATION,
)
from .registry import get_agent_registry
from .state_mapping import edict_task_to_a2a

log = logging.getLogger("edict.a2a.router")

router = APIRouter()


# ── 依赖注入 ──


async def _get_task_service(
    db: AsyncSession = Depends(get_db),
    bus: EventBus = Depends(get_event_bus),
) -> TaskService:
    return TaskService(db=db, event_bus=bus)


# ── 错误响应辅助 ──


def _method_not_found(request: JsonRpcRequest) -> JsonRpcResponse:
    return JsonRpcResponse(
        id=request.id,
        error=JsonRpcError(code=-32601, message=f"Method not found: {request.method}"),
    )


def _unsupported(request: JsonRpcRequest) -> JsonRpcResponse:
    return JsonRpcResponse(
        id=request.id,
        error=JsonRpcError(
            code=A2A_UNSUPPORTED_OPERATION,
            message=f"Unsupported operation: {request.method}. Available in Phase 2.",
        ),
    )


def _task_not_found(task_id: str, request: JsonRpcRequest) -> JsonRpcResponse:
    return JsonRpcResponse(
        id=request.id,
        error=JsonRpcError(code=A2A_TASK_NOT_FOUND, message=f"Task not found: {task_id}"),
    )


def _invalid_params(detail: str, request: JsonRpcRequest) -> JsonRpcResponse:
    return JsonRpcResponse(
        id=request.id,
        error=JsonRpcError(code=-32602, message=f"Invalid params: {detail}"),
    )


def _internal_error(detail: str, request: JsonRpcRequest) -> JsonRpcResponse:
    return JsonRpcResponse(
        id=request.id,
        error=JsonRpcError(code=-32603, message="Internal error", data=detail),
    )


# ── JSON-RPC 方法实现 ──


async def _handle_send_message(
    agent_id: str | None,
    params: dict[str, Any],
    request: JsonRpcRequest,
    svc: TaskService,
) -> JsonRpcResponse:
    """SendMessage: 创建新任务或添加消息到已有任务。"""
    try:
        send_params = SendMessageParams.model_validate(params)
    except Exception as e:
        return _invalid_params(str(e), request)

    message = send_params.message
    text_parts = [
        p for p in message.parts if hasattr(p, "text") and p.type == "text"
    ]
    text = " ".join(p.text for p in text_parts) or "(empty message)"

    try:
        task_id = message.task_id
        if task_id:
            # 已有任务 — 添加进度
            task_uuid = uuid.UUID(task_id)
            await svc.add_progress(task_uuid, agent="a2a_client", content=text)
            task = await svc.get_task(task_uuid)
            a2a_task = edict_task_to_a2a(task, include_history=True)
        else:
            # 新任务
            meta = {
                "a2a_mapping": {
                    "source": "a2a",
                    "target_agent": agent_id,
                    "caller_message_id": message.message_id,
                },
            }
            task = await svc.create_task(
                title=text[:200],
                description=text,
                creator="a2a_client",
                initial_state=TaskState.Taizi,
                meta=meta,
            )
            a2a_task = edict_task_to_a2a(task, include_history=False)

        return JsonRpcResponse(id=request.id, result=a2a_task.model_dump(by_alias=True))

    except ValueError as e:
        if "not found" in str(e).lower():
            return _task_not_found(task_id or "unknown", request)
        return _invalid_params(str(e), request)
    except Exception as e:
        log.error(f"SendMessage failed: {e}", exc_info=True)
        return _internal_error(str(e), request)


async def _handle_get_task(
    params: dict[str, Any],
    request: JsonRpcRequest,
    svc: TaskService,
) -> JsonRpcResponse:
    """GetTask: 查询任务状态。"""
    try:
        get_params = GetTaskParams.model_validate(params)
    except Exception as e:
        return _invalid_params(str(e), request)

    try:
        task_uuid = uuid.UUID(get_params.id)
    except ValueError:
        return _invalid_params(f"Invalid task ID: {get_params.id}", request)

    try:
        task = await svc.get_task(task_uuid)
        include_history = get_params.history_length is not None and get_params.history_length > 0
        a2a_task = edict_task_to_a2a(task, include_history=include_history)
        return JsonRpcResponse(id=request.id, result=a2a_task.model_dump(by_alias=True))
    except ValueError:
        return _task_not_found(get_params.id, request)
    except Exception as e:
        log.error(f"GetTask failed: {e}", exc_info=True)
        return _internal_error(str(e), request)


async def _handle_cancel_task(
    params: dict[str, Any],
    request: JsonRpcRequest,
    svc: TaskService,
) -> JsonRpcResponse:
    """CancelTask: 取消任务。"""
    try:
        cancel_params = CancelTaskParams.model_validate(params)
    except Exception as e:
        return _invalid_params(str(e), request)

    try:
        task_uuid = uuid.UUID(cancel_params.id)
    except ValueError:
        return _invalid_params(f"Invalid task ID: {cancel_params.id}", request)

    try:
        task = await svc.get_task(task_uuid)
        if task.state in TERMINAL_STATES:
            return JsonRpcResponse(
                id=request.id,
                error=JsonRpcError(
                    code=A2A_TASK_NOT_CANCELABLE,
                    message=f"Task is in terminal state '{task.state.value}' and cannot be canceled",
                ),
            )

        await svc.transition_state(
            task_uuid, TaskState.Cancelled, agent="a2a_client", reason="Canceled via A2A"
        )
        task = await svc.get_task(task_uuid)
        a2a_task = edict_task_to_a2a(task)
        return JsonRpcResponse(id=request.id, result=a2a_task.model_dump(by_alias=True))
    except ValueError:
        return _task_not_found(cancel_params.id, request)
    except Exception as e:
        log.error(f"CancelTask failed: {e}", exc_info=True)
        return _internal_error(str(e), request)


async def _handle_list_tasks(
    request: JsonRpcRequest,
    svc: TaskService,
) -> JsonRpcResponse:
    """ListTasks: 列出任务。"""
    try:
        tasks = await svc.list_tasks(limit=50)
        a2a_tasks = [edict_task_to_a2a(t) for t in tasks]
        return JsonRpcResponse(
            id=request.id,
            result={"tasks": [t.model_dump(by_alias=True) for t in a2a_tasks]},
        )
    except Exception as e:
        log.error(f"ListTasks failed: {e}", exc_info=True)
        return _internal_error(str(e), request)


# ── JSON-RPC 分发 ──


async def _dispatch_jsonrpc(
    request: JsonRpcRequest,
    agent_id: str | None,
    svc: TaskService,
) -> JsonRpcResponse:
    """根据 method 分发到对应处理器。"""
    method = request.method
    params = request.params or {}

    if method == "SendMessage":
        return await _handle_send_message(agent_id, params, request, svc)
    elif method == "GetTask":
        return await _handle_get_task(params, request, svc)
    elif method == "CancelTask":
        return await _handle_cancel_task(params, request, svc)
    elif method == "ListTasks":
        return await _handle_list_tasks(request, svc)
    elif method == "GetExtendedCard":
        registry = await get_agent_registry()
        card = registry.get_card(agent_id or "")
        if card is None:
            return _task_not_found(agent_id or "unknown", request)
        return JsonRpcResponse(id=request.id, result=card.model_dump(by_alias=True))
    elif method in ("SendStreamingMessage", "SubscribeToTask"):
        return _unsupported(request)
    else:
        return _method_not_found(request)


# ────────────────────────────────────────────
# FastAPI 路由端点
# ────────────────────────────────────────────


@router.get("/.well-known/agent-card.json")
async def get_well_known_agent_card(agent_id: str | None = None):
    """Agent Card 发现端点 — A2A 规范 well-known 路径。"""
    if not get_settings().a2a_enabled:
        return {"error": "A2A not enabled"}

    registry = await get_agent_registry()
    if agent_id:
        card = registry.get_card(agent_id)
        if card is None:
            return {"error": f"Agent '{agent_id}' not found"}
        return card.model_dump(by_alias=True)

    return {
        "agents": {
            aid: card.model_dump(by_alias=True)
            for aid, card in registry._cards.items()
        }
    }


@router.post("/api/a2a/{agent_id}")
async def a2a_jsonrpc_agent(
    agent_id: str,
    request: JsonRpcRequest,
    svc: TaskService = Depends(_get_task_service),
):
    """Agent 专属 JSON-RPC 端点。"""
    if not get_settings().a2a_enabled:
        return JsonRpcResponse(
            id=request.id,
            error=JsonRpcError(code=-32603, message="A2A not enabled"),
        )

    registry = await get_agent_registry()
    if not registry.is_a2a_capable(agent_id):
        return JsonRpcResponse(
            id=request.id,
            error=JsonRpcError(code=-32601, message=f"Agent not found: {agent_id}"),
        )

    return await _dispatch_jsonrpc(request, agent_id=agent_id, svc=svc)


@router.post("/api/a2a")
async def a2a_jsonrpc_default(
    request: JsonRpcRequest,
    svc: TaskService = Depends(_get_task_service),
):
    """默认 A2A JSON-RPC 端点（路由到 shangshu）。"""
    if not get_settings().a2a_enabled:
        return JsonRpcResponse(
            id=request.id,
            error=JsonRpcError(code=-32603, message="A2A not enabled"),
        )

    return await _dispatch_jsonrpc(request, agent_id="shangshu", svc=svc)
