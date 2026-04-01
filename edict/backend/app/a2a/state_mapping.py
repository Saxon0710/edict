"""Edict TaskState ↔ A2A TaskState 双向映射。

Edict 有 11 个领域状态，A2A 有 8 个标准状态。
正向映射是多对一；反向映射需要 hint 消歧。
"""

from __future__ import annotations

from ..models.task import Task, TaskState
from .models import (
    A2ATask,
    A2ATaskState,
    A2ATaskStatus,
    A2AMessage,
    A2AArtifact,
    TextPart,
)


# ── 正向映射：Edict → A2A ──

EDICT_TO_A2A: dict[TaskState, A2ATaskState] = {
    TaskState.Pending: A2ATaskState.SUBMITTED,
    TaskState.Taizi: A2ATaskState.SUBMITTED,
    TaskState.Zhongshu: A2ATaskState.WORKING,
    TaskState.Menxia: A2ATaskState.INPUT_REQUIRED,
    TaskState.Assigned: A2ATaskState.WORKING,
    TaskState.Next: A2ATaskState.WORKING,
    TaskState.Doing: A2ATaskState.WORKING,
    TaskState.Review: A2ATaskState.INPUT_REQUIRED,
    TaskState.Done: A2ATaskState.COMPLETED,
    TaskState.Blocked: A2ATaskState.FAILED,
    TaskState.Cancelled: A2ATaskState.CANCELED,
}

# ── 反向映射：A2A → Edict（一对多） ──

_A2A_TO_EDICT: dict[A2ATaskState, list[TaskState]] = {
    A2ATaskState.SUBMITTED: [TaskState.Pending, TaskState.Taizi],
    A2ATaskState.WORKING: [TaskState.Zhongshu, TaskState.Assigned, TaskState.Next, TaskState.Doing],
    A2ATaskState.INPUT_REQUIRED: [TaskState.Menxia, TaskState.Review],
    A2ATaskState.COMPLETED: [TaskState.Done],
    A2ATaskState.FAILED: [TaskState.Blocked],
    A2ATaskState.CANCELED: [TaskState.Cancelled],
    A2ATaskState.REJECTED: [TaskState.Blocked],
    A2ATaskState.AUTH_REQUIRED: [TaskState.Blocked],
}


def edict_to_a2a(state: TaskState) -> A2ATaskState:
    """Edict TaskState → A2A TaskState。"""
    return EDICT_TO_A2A[state]


def a2a_to_edict(
    state: A2ATaskState,
    hint: TaskState | None = None,
) -> TaskState:
    """A2A TaskState → Edict TaskState。

    多对一时用 hint 消歧：
    - 若 hint 在候选列表中，返回下一个合法状态
    - 否则返回候选列表第一项
    """
    candidates = _A2A_TO_EDICT.get(state, [TaskState.Taizi])
    if len(candidates) == 1:
        return candidates[0]
    if hint is not None and hint in candidates:
        return hint
    return candidates[0]


def edict_task_to_a2a(
    task: Task,
    include_history: bool = False,
) -> A2ATask:
    """将 Edict Task 转换为 A2A Task。"""
    a2a_state = edict_to_a2a(task.state)

    # 构造 status message
    status_msg = None
    if task.now:
        status_msg = A2AMessage(
            message_id=f"status-{task.task_id}",
            context_id=task.trace_id,
            task_id=str(task.task_id),
            role="agent",
            parts=[TextPart(text=task.now)],
        )

    status = A2ATaskStatus(
        state=a2a_state,
        message=status_msg,
        timestamp=task.updated_at.isoformat() if task.updated_at else None,
    )

    # 构造 artifacts
    artifacts = None
    output = task.output or (task.meta or {}).get("output", "")
    if output:
        artifacts = [
            A2AArtifact(
                artifact_id=f"output-{task.task_id}",
                name="Task Output",
                parts=[TextPart(text=output)],
            )
        ]

    # 构造 history（从 progress_log）
    history = None
    if include_history and task.progress_log:
        history = []
        for i, entry in enumerate(task.progress_log):
            text = entry.get("text", entry.get("content", ""))
            if not text:
                continue
            history.append(
                A2AMessage(
                    message_id=f"progress-{task.task_id}-{i}",
                    context_id=task.trace_id,
                    task_id=str(task.task_id),
                    role="agent",
                    parts=[TextPart(text=text)],
                    metadata={"agent": entry.get("agent", "")},
                )
            )

    return A2ATask(
        id=str(task.task_id),
        context_id=task.trace_id,
        status=status,
        artifacts=artifacts,
        history=history,
        metadata={
            "edict_state": task.state.value,
            "assignee_org": task.assignee_org,
            "priority": task.priority,
            "source": "edict",
        },
    )
