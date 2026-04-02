"""Edict 配置管理 — 从环境变量加载所有配置。"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings
from sqlalchemy.engine.url import make_url


class Settings(BaseSettings):
    # ── Postgres ──
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "edict"
    postgres_user: str = "edict"
    postgres_password: str = "edict_secret_change_me"
    database_url_override: str | None = Field(default=None, alias="DATABASE_URL")

    # ── Redis ──
    redis_url: str = "redis://localhost:6379/0"

    # ── Server ──
    backend_host: str = "0.0.0.0"
    backend_port: int = 18000
    port: int = 18000
    secret_key: str = "change-me-in-production"
    debug: bool = False

    # ── OpenClaw ──
    openclaw_gateway_url: str = "http://localhost:18789"
    openclaw_bin: str = "openclaw"
    openclaw_project_dir: str | None = None

    # ── Legacy 兼容 ──
    legacy_data_dir: str = "../data"
    legacy_tasks_file: str = "../data/tasks_source.json"

    # ── A2A 协议 ──
    a2a_enabled: bool = False
    a2a_base_url: str = "http://localhost:18000"
    a2a_agent_url_template: str = "http://localhost:18000/api/a2a/{agent_id}"
    a2a_external_agents: dict[str, str] = {}

    # ── Nacos 服务注册 ──
    nacos_enabled: bool = False
    nacos_server_addr: str = "localhost:8848"
    nacos_namespace_id: str = ""
    nacos_username: str = ""
    nacos_password: str = ""
    nacos_group_name: str = "EDICT"
    nacos_log_level: str = "WARNING"

    # ── 调度参数 ──
    stall_threshold_sec: int = 180
    max_dispatch_retry: int = 3
    dispatch_timeout_sec: int = 300
    heartbeat_interval_sec: int = 30
    scheduler_scan_interval_seconds: int = 60

    # ── Sandbox / OpenSandbox ──
    sandbox_enabled: bool = False
    sandbox_api_url: str = "http://localhost:8080"
    sandbox_api_key: str = ""
    sandbox_image: str = "edict/agent-sandbox:latest"
    sandbox_default_timeout_sec: int = 600
    sandbox_default_cpu: str = "1"
    sandbox_default_memory: str = "512Mi"
    sandbox_max_idle_sec: int = 300
    sandbox_cleanup_interval_sec: int = 60
    sandbox_api_url_from_container: str = "http://host.docker.internal:18000"
    sandbox_pool_config: dict[str, dict] = {
        "bingbu": {"min": 1, "max": 3},
        "xingbu": {"min": 1, "max": 2},
        "gongbu": {"min": 1, "max": 2},
        "hubu": {"min": 0, "max": 1},
        "libu": {"min": 0, "max": 1},
        "libu_hr": {"min": 0, "max": 1},
    }
    # 技能文件挂载路径配置
    sandbox_skills_sync_dir: str = ""   # Dispatcher 写入技能文件的目录，空=Path.home()/.openclaw
    sandbox_skills_host_dir: str = ""   # Docker daemon 看到的宿主机路径，空=与 sync_dir 相同

    # ── Learning / 持续学习 ──
    learning_enabled: bool = False
    learning_min_observations: int = 2
    learning_evolution_confidence: float = 0.7
    learning_deprecate_confidence: float = 0.2
    learning_confidence_gain: float = 0.05
    learning_confidence_loss: float = 0.10
    learning_evolution_interval_sec: int = 86400

    # ── 消息通知 ──
    notification_enabled: bool = True
    default_dispatch_channel: str = "feishu"

    @property
    def database_url(self) -> str:
        if self.database_url_override:
            return self.database_url_override
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def database_url_sync(self) -> str:
        """同步 URL，供 Alembic 使用。"""
        if self.database_url_override:
            url = make_url(self.database_url_override)
            drivername = url.drivername.split("+", 1)[0]
            return str(url.set(drivername=drivername))
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "env_prefix": "",
        "alias_generator": None,
        "populate_by_name": True,
        "extra": "ignore",
    }


@lru_cache
def get_settings() -> Settings:
    return Settings()
