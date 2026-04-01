"""Agent Card 生成与管理 — 从现有 metadata 生成 A2A Agent Card。

数据来源：
- agents.json → id, subagents.allowAgents
- AGENT_META (api/agents.py) → name, role
- agents/{id}/SOUL.md → description 补充
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

log = logging.getLogger("edict.a2a.card")


# ── camelCase 工具 ──

def _to_camel(name: str) -> str:
    parts = name.split("_")
    return parts[0] + "".join(x.title() for x in parts[1:])


_CAMEL = ConfigDict(alias_generator=_to_camel, populate_by_name=True)


# ── Agent Card 模型 ──


class AgentSkill(BaseModel):
    """Agent 技能声明。"""

    model_config = _CAMEL
    id: str
    name: str
    description: str
    tags: list[str] = []
    examples: list[str] | None = None


class AgentCapabilities(BaseModel):
    """Agent 能力声明。"""

    model_config = _CAMEL
    streaming: bool = False
    push_notifications: bool = False
    extended_agent_card: bool = False


class AgentProvider(BaseModel):
    """Agent 提供者。"""

    model_config = _CAMEL
    organization: str
    url: str | None = None


class SupportedInterface(BaseModel):
    """A2A 协议绑定。"""

    model_config = _CAMEL
    url: str
    protocol_binding: str = "json-rpc-2.0"
    protocol_version: str = "1.0.0"


class AgentCard(BaseModel):
    """A2A Agent Card — 自描述清单。"""

    model_config = _CAMEL
    name: str
    description: str
    supported_interfaces: list[SupportedInterface]
    provider: AgentProvider
    version: str = "2.0.0"
    capabilities: AgentCapabilities = AgentCapabilities()
    skills: list[AgentSkill] = []
    default_input_modes: list[str] = ["text/plain", "application/json"]
    default_output_modes: list[str] = ["text/plain", "application/json"]
    security_schemes: dict[str, Any] | None = None
    security: list[dict[str, list[str]]] | None = None


# ── Agent 技能定义 ──

AGENT_SKILLS: dict[str, list[dict[str, Any]]] = {
    "taizi": [
        {
            "id": "triage",
            "name": "消息分诊",
            "description": "接收用户消息，区分闲聊与正式任务，创建 JJC 工单",
            "tags": ["分诊", "路由", "创建任务"],
            "examples": ["帮我写个功能", "今天的新闻"],
        },
    ],
    "zhongshu": [
        {
            "id": "planning",
            "name": "方案规划",
            "description": "分析需求，制定执行方案，调用门下省审核",
            "tags": ["规划", "拆解", "方案"],
            "examples": ["拆解需求为子任务", "制定执行方案"],
        },
    ],
    "menxia": [
        {
            "id": "review",
            "name": "审核把关",
            "description": "审核方案可行性、完整性、风险，准奏或封驳",
            "tags": ["审核", "审批", "风控"],
            "examples": ["审核方案可行性", "封驳不完整方案"],
        },
    ],
    "shangshu": [
        {
            "id": "dispatch",
            "name": "执行调度",
            "description": "派发准奏方案给六部执行，汇总结果",
            "tags": ["调度", "派发", "汇总"],
            "examples": ["派发任务给工部", "汇总六部执行结果"],
        },
    ],
    "hubu": [
        {
            "id": "data-analysis",
            "name": "数据分析",
            "description": "数据统计、报表生成、成本分析、资源管理",
            "tags": ["数据", "统计", "报表", "成本"],
            "examples": ["分析Q3营收数据", "生成项目成本报告"],
        },
    ],
    "libu": [
        {
            "id": "documentation",
            "name": "文档规范",
            "description": "文档编写、UI/UX设计、对外沟通、模板管理",
            "tags": ["文档", "UI", "规范"],
            "examples": ["编写API文档", "设计交互规范"],
        },
    ],
    "bingbu": [
        {
            "id": "engineering-dev",
            "name": "工程开发",
            "description": "功能开发、架构设计、重构优化、工程工具",
            "tags": ["开发", "架构", "重构", "工具"],
            "examples": ["实现用户认证模块", "重构数据库访问层"],
        },
    ],
    "xingbu": [
        {
            "id": "quality-assurance",
            "name": "测试合规",
            "description": "代码审查、测试执行、合规审计、缺陷修复",
            "tags": ["测试", "审查", "合规", "质量"],
            "examples": ["执行回归测试", "代码安全审计"],
        },
    ],
    "gongbu": [
        {
            "id": "infrastructure",
            "name": "基础设施",
            "description": "部署运维、CI/CD、监控告警、安全加固",
            "tags": ["部署", "CI/CD", "监控", "运维"],
            "examples": ["部署新版本到生产", "配置监控告警"],
        },
    ],
    "libu_hr": [
        {
            "id": "agent-management",
            "name": "人事管理",
            "description": "Agent 管理、技能培训、质量评估、团队文化",
            "tags": ["人事", "培训", "评估"],
            "examples": ["评估Agent表现", "制定培训计划"],
        },
    ],
    "zaochao": [
        {
            "id": "news-briefing",
            "name": "新闻简报",
            "description": "搜索全球新闻，生成每日简报",
            "tags": ["新闻", "简报", "搜索"],
            "examples": ["生成今日新闻简报"],
        },
    ],
}

# ── AGENT_META (与 api/agents.py 保持一致) ──

AGENT_META: dict[str, dict[str, str]] = {
    "zaochao": {"name": "早朝（朝会主持）", "role": "朝会召集与议程管理"},
    "shangshu": {"name": "尚书令", "role": "总协调与任务监督"},
    "zhongshu": {"name": "中书省", "role": "起草诏令与方案规划"},
    "menxia": {"name": "门下省", "role": "审核与封驳"},
    "hubu": {"name": "户部", "role": "数据统计与资源管理"},
    "libu": {"name": "礼部", "role": "文档规范与对外沟通"},
    "bingbu": {"name": "兵部", "role": "工程开发与架构设计"},
    "xingbu": {"name": "刑部", "role": "测试合规与质量审查"},
    "gongbu": {"name": "工部", "role": "基础设施与部署运维"},
    "libu_hr": {"name": "吏部", "role": "人事管理与Agent培训"},
    "taizi": {"name": "太子", "role": "消息分诊与任务路由"},
}


def _load_agents_json() -> list[dict[str, Any]]:
    """加载 agents.json。"""
    # 相对于 a2a/agent_card.py 的路径
    agents_json = Path(__file__).parents[4] / "agents.json"
    if agents_json.exists():
        try:
            return json.loads(agents_json.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, IOError) as e:
            log.warning(f"Failed to load agents.json: {e}")
    return []


def _read_soul_md(agent_id: str) -> str:
    """读取 SOUL.md 的第一段作为 description 补充。"""
    soul_path = Path(__file__).parents[4] / "agents" / agent_id / "SOUL.md"
    if not soul_path.exists():
        return ""
    try:
        content = soul_path.read_text(encoding="utf-8")
        # 取第一个非空段落（跳过标题行）
        lines = content.split("\n")
        paragraphs: list[str] = []
        current: list[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("#"):
                if current:
                    paragraphs.append(" ".join(current))
                    current = []
                continue
            if stripped:
                current.append(stripped)
            elif current:
                paragraphs.append(" ".join(current))
                current = []
        if current:
            paragraphs.append(" ".join(current))

        # 返回第一段（通常是一句话描述）
        return paragraphs[0] if paragraphs else ""
    except IOError:
        return ""


def generate_agent_card(
    agent_id: str,
    base_url: str,
    url_template: str | None = None,
) -> AgentCard:
    """为单个 Agent 生成 Agent Card。"""
    meta = AGENT_META.get(agent_id, {})
    name = meta.get("name", agent_id)
    role = meta.get("role", "")

    # description = role + SOUL.md 第一段
    soul_desc = _read_soul_md(agent_id)
    description = role
    if soul_desc and soul_desc != role:
        description = f"{role}。{soul_desc}" if role else soul_desc

    # URL
    template = url_template or f"{base_url}/api/a2a/{{agent_id}}"
    interface_url = template.format(agent_id=agent_id)

    # Skills
    skills_data = AGENT_SKILLS.get(agent_id, [])
    skills = [AgentSkill(**s) for s in skills_data]

    return AgentCard(
        name=name,
        description=description,
        supported_interfaces=[
            SupportedInterface(url=interface_url),
        ],
        provider=AgentProvider(
            organization="Edict 三省六部",
        ),
        version="2.0.0",
        capabilities=AgentCapabilities(
            streaming=False,
            push_notifications=False,
        ),
        skills=skills,
        security_schemes={
            "bearerAuth": {
                "httpAuthSecurityScheme": {
                    "scheme": "Bearer",
                    "bearerFormat": "JWT",
                },
            },
        },
        security=[{"bearerAuth": []}],
    )


def generate_all_agent_cards(
    base_url: str,
    url_template: str | None = None,
) -> dict[str, AgentCard]:
    """为所有 Agent 生成 Agent Card。"""
    cards: dict[str, AgentCard] = {}
    for agent_id in AGENT_META:
        cards[agent_id] = generate_agent_card(agent_id, base_url, url_template)
    return cards
