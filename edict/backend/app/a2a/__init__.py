"""A2A Protocol support for Edict — Phase 1 Foundation Layer."""

from .models import (
    A2ATaskState,
    A2AMessage,
    A2ATask,
    A2ATaskStatus,
    A2AArtifact,
    TextPart,
    DataPart,
    FilePart,
    FileContent,
    JsonRpcRequest,
    JsonRpcResponse,
    JsonRpcError,
)
from .agent_card import AgentCard, AgentSkill
from .client import A2AClient
from .registry import AgentRegistry, NacosAgentRegistry, get_agent_registry, shutdown_agent_registry
from .state_mapping import edict_to_a2a, a2a_to_edict, edict_task_to_a2a
