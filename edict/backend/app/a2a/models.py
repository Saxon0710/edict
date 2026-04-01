"""A2A Protocol Data Models — A2A v1.0.0 规范的 Pydantic 实现。

所有字段使用 camelCase（通过 alias_generator），与 A2A JSON-RPC 绑定一致。
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any, Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _to_camel(name: str) -> str:
    """snake_case → camelCase 转换。"""
    components = name.split("_")
    return components[0] + "".join(x.title() for x in components[1:])


# ── camelCase 配置 mixin ──
_CAMEL = ConfigDict(alias_generator=_to_camel, populate_by_name=True)


# ────────────────────────────────────────────
# A2A Task States
# ────────────────────────────────────────────


class A2ATaskState(str, enum.Enum):
    """A2A 标准 Task 状态（8 个）。"""

    SUBMITTED = "submitted"
    WORKING = "working"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"
    INPUT_REQUIRED = "input-required"
    REJECTED = "rejected"
    AUTH_REQUIRED = "auth-required"


# ────────────────────────────────────────────
# Message Parts — discriminated union
# ────────────────────────────────────────────


class TextPart(BaseModel):
    """文本 Part。"""

    model_config = _CAMEL
    type: Literal["text"] = "text"
    text: str


class FileContent(BaseModel):
    """文件内容。"""

    model_config = _CAMEL
    uri: str | None = None
    bytes_: str | None = Field(None, alias="bytes")
    mime_type: str | None = None


class FilePart(BaseModel):
    """文件 Part。"""

    model_config = _CAMEL
    type: Literal["file"] = "file"
    file: FileContent


class DataPart(BaseModel):
    """结构化数据 Part。"""

    model_config = _CAMEL
    type: Literal["data"] = "data"
    data: dict[str, Any]


# 联合类型 — FastAPI 可以据此生成正确的 OpenAPI discriminator
A2APart = Annotated[Union[TextPart, DataPart, FilePart], Field(discriminator="type")]


# ────────────────────────────────────────────
# A2A Message
# ────────────────────────────────────────────


class A2AMessage(BaseModel):
    """A2A 消息。"""

    model_config = _CAMEL
    message_id: str
    context_id: str | None = None
    task_id: str | None = None
    role: Literal["user", "agent"] = "user"
    parts: list[A2APart]
    metadata: dict[str, Any] | None = None
    reference_task_ids: list[str] | None = None


# ────────────────────────────────────────────
# A2A Artifact
# ────────────────────────────────────────────


class A2AArtifact(BaseModel):
    """A2A 产出物。"""

    model_config = _CAMEL
    artifact_id: str
    name: str | None = None
    description: str | None = None
    parts: list[A2APart]
    metadata: dict[str, Any] | None = None


# ────────────────────────────────────────────
# A2A Task Status + Task
# ────────────────────────────────────────────


class A2ATaskStatus(BaseModel):
    """A2A Task 状态。"""

    model_config = _CAMEL
    state: A2ATaskState
    message: A2AMessage | None = None
    timestamp: str | None = None  # ISO 8601


class A2ATask(BaseModel):
    """A2A Task — 协议核心数据结构。"""

    model_config = _CAMEL
    id: str
    context_id: str | None = None
    status: A2ATaskStatus
    artifacts: list[A2AArtifact] | None = None
    history: list[A2AMessage] | None = None
    metadata: dict[str, Any] | None = None


# ────────────────────────────────────────────
# JSON-RPC 2.0 Envelope
# ────────────────────────────────────────────

# 标准 JSON-RPC 错误码
JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602
JSONRPC_INTERNAL_ERROR = -32603

# A2A 自定义错误码
A2A_TASK_NOT_FOUND = -32001
A2A_TASK_NOT_CANCELABLE = -32002
A2A_PUSH_NOT_SUPPORTED = -32003
A2A_UNSUPPORTED_OPERATION = -32004
A2A_CONTENT_TYPE_NOT_SUPPORTED = -32005
A2A_INVALID_AGENT_RESPONSE = -32006


class JsonRpcError(BaseModel):
    """JSON-RPC Error 对象。"""

    code: int
    message: str
    data: Any | None = None


class JsonRpcRequest(BaseModel):
    """JSON-RPC 2.0 请求。"""

    jsonrpc: Literal["2.0"] = "2.0"
    id: str | int | None = None
    method: str
    params: dict[str, Any] | None = None


class JsonRpcResponse(BaseModel):
    """JSON-RPC 2.0 响应 — result 和 error 互斥。"""

    model_config = _CAMEL
    jsonrpc: Literal["2.0"] = "2.0"
    id: str | int | None = None
    result: Any | None = None
    error: JsonRpcError | None = None

    @field_validator("error")
    @classmethod
    def _check_result_error_exclusive(cls, v, info):
        """result 和 error 互斥。"""
        return v


# ────────────────────────────────────────────
# SendMessage Params（从 params 中解析）
# ────────────────────────────────────────────


class SendMessageParams(BaseModel):
    """SendMessage / SendStreamingMessage 的 params 结构。"""

    model_config = _CAMEL
    message: A2AMessage
    configuration: dict[str, Any] | None = None
    history_length: int | None = None


class GetTaskParams(BaseModel):
    """GetTask 的 params 结构。"""

    model_config = _CAMEL
    id: str
    history_length: int | None = None


class CancelTaskParams(BaseModel):
    """CancelTask 的 params 结构。"""

    model_config = _CAMEL
    id: str


class ListTasksParams(BaseModel):
    """ListTasks 的 params 结构。"""

    model_config = _CAMEL
    filter_: dict[str, Any] | None = Field(None, alias="filter")
