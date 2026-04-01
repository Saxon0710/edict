"""A2A HTTP Client — 通过 JSON-RPC 2.0 调用远程 A2A Agent。

基于 httpx.AsyncClient，用于 Edict Agent 调用外部 A2A 兼容 Agent。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, AsyncIterator

import httpx

from .models import (
    A2ATask,
    A2AMessage,
    A2ATaskState,
    JsonRpcRequest,
    JsonRpcResponse,
    JsonRpcError,
)

log = logging.getLogger("edict.a2a.client")


class A2AClientError(Exception):
    """A2A 调用错误。"""

    def __init__(self, code: int, message: str, data: Any = None):
        self.code = code
        self.message = message
        self.data = data
        super().__init__(f"A2A error {code}: {message}")


class A2AClient:
    """异步 A2A JSON-RPC 客户端。"""

    def __init__(self, timeout: float = 300.0):
        self._client: httpx.AsyncClient | None = None
        self._timeout = timeout

    async def connect(self) -> None:
        """初始化 HTTP 客户端。"""
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout),
            headers={
                "Content-Type": "application/json",
                "A2A-Version": "1.0",
            },
        )

    async def close(self) -> None:
        """关闭 HTTP 客户端。"""
        if self._client:
            await self._client.aclose()
            self._client = None

    async def send_message(
        self,
        agent_url: str,
        message: A2AMessage,
        history_length: int | None = None,
    ) -> A2ATask:
        """发送消息给远程 Agent。"""
        params: dict[str, Any] = {
            "message": message.model_dump(by_alias=True, exclude_none=True),
        }
        if history_length is not None:
            params["historyLength"] = history_length

        result = await self._jsonrpc_call(agent_url, "SendMessage", params)
        return A2ATask.model_validate(result["task"])

    async def get_task(
        self,
        agent_url: str,
        task_id: str,
        history_length: int | None = None,
    ) -> A2ATask:
        """查询远程 Agent 的任务状态。"""
        params: dict[str, Any] = {"id": task_id}
        if history_length is not None:
            params["historyLength"] = history_length

        result = await self._jsonrpc_call(agent_url, "GetTask", params)
        return A2ATask.model_validate(result["task"])

    async def cancel_task(
        self,
        agent_url: str,
        task_id: str,
    ) -> A2ATask:
        """取消远程 Agent 的任务。"""
        result = await self._jsonrpc_call(agent_url, "CancelTask", {"id": task_id})
        return A2ATask.model_validate(result["task"])

    async def list_tasks(
        self,
        agent_url: str,
    ) -> list[A2ATask]:
        """列出远程 Agent 的任务。"""
        result = await self._jsonrpc_call(agent_url, "ListTasks", {})
        return [A2ATask.model_validate(t) for t in result.get("tasks", [])]

    # ── 内部 ──

    async def _jsonrpc_call(
        self,
        agent_url: str,
        method: str,
        params: dict[str, Any] | None = None,
    ) -> dict:
        """执行 JSON-RPC 2.0 调用。"""
        if not self._client:
            await self.connect()

        request = JsonRpcRequest(
            id=str(uuid.uuid4()),
            method=method,
            params=params,
        )

        resp = await self._client.post(  # type: ignore[union-attr]
            agent_url,
            json=request.model_dump(exclude_none=True),
        )
        resp.raise_for_status()

        rpc_response = JsonRpcResponse.model_validate(resp.json())

        if rpc_response.error:
            raise A2AClientError(
                code=rpc_response.error.code,
                message=rpc_response.error.message,
                data=rpc_response.error.data,
            )

        return rpc_response.result or {}
