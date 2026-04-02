"""Agent 注册中心 — 支持 Nacos 服务注册与内存 fallback。

双模式运行：
- nacos_enabled=True  → NacosAgentRegistry（NacosNamingService + 可选 AIService）
- nacos_enabled=False → AgentRegistry（内存字典，原行为）

对外接口统一，routers.py 等调用方零改动。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Protocol
from urllib.parse import urlparse

from ..config import Settings, get_settings
from .agent_card import AgentCard, generate_all_agent_cards

log = logging.getLogger("edict.a2a.registry")


# ── 协议接口 ──


class RegistryProtocol(Protocol):
    """注册中心统一接口。"""

    async def initialize(self) -> None: ...
    def get_card(self, agent_id: str) -> AgentCard | None: ...
    def list_agents(self) -> list[str]: ...
    def list_cards(self) -> list[AgentCard]: ...
    def is_a2a_capable(self, agent_id: str) -> bool: ...


# ── 内存模式（原行为） ──


class AgentRegistry:
    """A2A Agent 内存注册中心。"""

    def __init__(self):
        self._cards: dict[str, AgentCard] = {}
        self._initialized: bool = False

    async def initialize(
        self, base_url: str | None = None, url_template: str | None = None
    ) -> None:
        settings = get_settings()
        self._cards = generate_all_agent_cards(
            base_url or settings.a2a_base_url,
            url_template or settings.a2a_agent_url_template,
        )
        self._initialized = True
        log.info(f"AgentRegistry (memory) initialized: {len(self._cards)} agents loaded")

    def get_card(self, agent_id: str) -> AgentCard | None:
        return self._cards.get(agent_id)

    def list_agents(self) -> list[str]:
        return list(self._cards.keys())

    def list_cards(self) -> list[AgentCard]:
        return list(self._cards.values())

    def is_a2a_capable(self, agent_id: str) -> bool:
        return agent_id in self._cards

    @property
    def initialized(self) -> bool:
        return self._initialized


# ── Nacos 模式 ──


def _parse_host_port(url: str) -> tuple[str, int]:
    """从 URL 解析 host 和 port。"""
    parsed = urlparse(url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 18000
    return host, port


class NacosAgentRegistry:
    """基于 Nacos 的 Agent 注册中心。

    双层架构：
    - NamingService（必选）：每个 Agent 注册为服务实例
    - AIService（可选，Nacos 3.1.0+）：原生 A2A Agent Card 管理
    """

    def __init__(self, settings: Settings):
        self._settings = settings
        self._naming_client: Any = None
        self._ai_client: Any = None
        self._local_cards: dict[str, AgentCard] = {}
        self._agent_ip: str = ""
        self._agent_port: int = 18000

    async def initialize(self) -> None:
        """连接 Nacos，注册所有 Agent。"""
        # 1. 解析 a2a_base_url → ip:port
        self._agent_ip, self._agent_port = _parse_host_port(
            self._settings.a2a_base_url
        )

        # 2. 生成本地 Agent Card
        self._local_cards = generate_all_agent_cards(
            self._settings.a2a_base_url, self._settings.a2a_agent_url_template
        )
        log.info(
            f"Generated {len(self._local_cards)} agent cards from local config"
        )

        # 3. 创建 Nacos NamingService 并注册
        await self._init_naming_service()

        # 4. 尝试启用 AIService（可选）
        await self._init_ai_service()

        log.info(
            f"NacosAgentRegistry initialized: {len(self._local_cards)} agents registered"
        )

    async def _init_naming_service(self) -> None:
        """初始化 NamingService 并注册所有 Agent 实例。"""
        try:
            from v2.nacos import (
                ClientConfigBuilder,
                GRPCConfig,
                NacosNamingService,
                RegisterInstanceParam,
            )
        except ImportError:
            log.warning(
                "nacos-sdk-python not installed, falling back to local cache only"
            )
            return

        # 构建 client config
        builder = (
            ClientConfigBuilder()
            .server_address(self._settings.nacos_server_addr)
            .log_level(self._settings.nacos_log_level)
            .grpc_config(GRPCConfig())
        )
        if self._settings.nacos_namespace_id:
            builder = builder.namespace_id(self._settings.nacos_namespace_id)
        if self._settings.nacos_username and self._settings.nacos_password:
            builder = builder.username(self._settings.nacos_username).password(
                self._settings.nacos_password
            )

        client_config = builder.build()

        try:
            self._naming_client = (
                await NacosNamingService.create_naming_service(client_config)
            )
        except Exception as e:
            log.warning(f"Failed to connect to Nacos NamingService: {e}")
            self._naming_client = None
            return

        # 注册每个 Agent 为服务实例
        for agent_id, card in self._local_cards.items():
            try:
                card_json = json.dumps(
                    card.model_dump(by_alias=True), ensure_ascii=False
                )
                service_name = f"edict-agent-{agent_id}"

                await self._naming_client.register_instance(
                    request=RegisterInstanceParam(
                        service_name=service_name,
                        group_name=self._settings.nacos_group_name,
                        ip=self._agent_ip,
                        port=self._agent_port,
                        metadata={
                            "agent_card": card_json,
                            "protocol": "a2a",
                            "version": "2.0.0",
                            "agent_id": agent_id,
                        },
                        ephemeral=True,
                        enabled=True,
                        healthy=True,
                        weight=1.0,
                    )
                )
                log.debug(f"Registered agent '{agent_id}' to Nacos")
            except Exception as e:
                log.warning(f"Failed to register agent '{agent_id}': {e}")

    async def _init_ai_service(self) -> None:
        """尝试启用 Nacos AIService（需要 Nacos 3.1.0+）。"""
        try:
            from v2.nacos import ClientConfigBuilder, NacosAIService
            from v2.nacos.ai.model.ai_param import (
                DeregisterAgentEndpointParam,
                RegisterAgentEndpointParam,
                ReleaseAgentCardParam,
            )
        except ImportError:
            log.info(
                "NacosAIService not available (requires nacos-sdk-python with AI support)"
            )
            return

        builder = (
            ClientConfigBuilder()
            .server_address(self._settings.nacos_server_addr)
            .log_level(self._settings.nacos_log_level)
        )
        if self._settings.nacos_namespace_id:
            builder = builder.namespace_id(self._settings.nacos_namespace_id)
        if self._settings.nacos_username and self._settings.nacos_password:
            builder = builder.username(self._settings.nacos_username).password(
                self._settings.nacos_password
            )

        try:
            self._ai_client = await NacosAIService.create_ai_service(
                builder.build()
            )
        except Exception as e:
            log.info(
                f"NacosAIService unavailable (requires Nacos 3.1.0+): {e}"
            )
            self._ai_client = None
            return

        # 注册 Agent Card + Endpoint
        for agent_id, card in self._local_cards.items():
            try:
                card_dict = card.model_dump(by_alias=True)
                card_dict["name"] = agent_id  # Nacos 使用 name 作为标识

                await self._ai_client.release_agent_card(
                    ReleaseAgentCardParam(
                        agent_card=card_dict,
                        registration_type="service",
                        set_as_latest=True,
                    )
                )

                await self._ai_client.register_agent_endpoint(
                    RegisterAgentEndpointParam(
                        agent_name=agent_id,
                        address=self._agent_ip,
                        port=self._agent_port,
                        version="2.0.0",
                        transport="JSONRPC",
                        path=f"/api/a2a/{agent_id}",
                    )
                )
                log.debug(f"Registered agent '{agent_id}' via AIService")
            except Exception as e:
                log.warning(
                    f"AIService registration failed for '{agent_id}': {e}"
                )

    async def shutdown(self) -> None:
        """注销所有 Agent，关闭连接。"""
        # 注销 NamingService 实例
        if self._naming_client:
            for agent_id in self._local_cards:
                try:
                    from v2.nacos import DeregisterInstanceParam

                    await self._naming_client.deregister_instance(
                        request=DeregisterInstanceParam(
                            service_name=f"edict-agent-{agent_id}",
                            group_name=self._settings.nacos_group_name,
                            ip=self._agent_ip,
                            port=self._agent_port,
                            ephemeral=True,
                        )
                    )
                except Exception as e:
                    log.warning(f"Failed to deregister agent '{agent_id}': {e}")

        # 注销 AIService 端点
        if self._ai_client:
            for agent_id in self._local_cards:
                try:
                    from v2.nacos.ai.model.ai_param import (
                        DeregisterAgentEndpointParam,
                    )

                    await self._ai_client.deregister_agent_endpoint(
                        DeregisterAgentEndpointParam(
                            agent_name=agent_id,
                            address=self._agent_ip,
                            port=self._agent_port,
                            version="2.0.0",
                        )
                    )
                except Exception:
                    pass
            try:
                await self._ai_client.shutdown()
            except Exception:
                pass

        log.info("NacosAgentRegistry shutdown complete")

    # ── 统一接口（与 AgentRegistry 一致） ──

    def get_card(self, agent_id: str) -> AgentCard | None:
        return self._local_cards.get(agent_id)

    def list_agents(self) -> list[str]:
        return list(self._local_cards.keys())

    def list_cards(self) -> list[AgentCard]:
        return list(self._local_cards.values())

    def is_a2a_capable(self, agent_id: str) -> bool:
        return agent_id in self._local_cards


# ── 全局单例 ──

_registry: AgentRegistry | NacosAgentRegistry | None = None


async def get_agent_registry() -> AgentRegistry | NacosAgentRegistry:
    """获取 Agent Registry 单例（首次调用时自动初始化）。"""
    global _registry
    if _registry is not None:
        return _registry

    settings = get_settings()
    if settings.nacos_enabled:
        log.info("Initializing Nacos-based Agent Registry")
        _registry = NacosAgentRegistry(settings)
        await _registry.initialize()
    else:
        _registry = AgentRegistry()
        await _registry.initialize()
    return _registry


async def shutdown_agent_registry() -> None:
    """应用关闭时调用，执行 Nacos 注销。"""
    global _registry
    if isinstance(_registry, NacosAgentRegistry):
        await _registry.shutdown()
    _registry = None
