# ══════════════════════════════════════════════════════
# Edict Agent Sandbox — OpenSandbox 容器镜像
# 包含 OpenClaw CLI + Agent 配置 + 看板脚本
# ══════════════════════════════════════════════════════

FROM python:3.11-slim

WORKDIR /app

# 系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl xz-utils \
    && rm -rf /var/lib/apt/lists/*

# 安装 OpenClaw CLI
RUN curl -fsSL --proto '=https' --tlsv1.2 https://openclaw.ai/install-cli.sh \
    | bash -s -- --prefix /opt/openclaw

ENV PATH="/opt/openclaw/bin:${PATH}" \
    OPENCLAW_HOME=/app \
    OPENCLAW_STATE_DIR=/app/.openclaw

# Python 最小依赖
COPY edict/sandbox/requirements-agent.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

# Agent 配置 + SOUL.md
COPY docker/demo_data/openclaw.json /app/.openclaw/openclaw.json
COPY agents/ /tmp/agents/
RUN set -eu; \
    for soul in /tmp/agents/*/SOUL.md; do \
        agent="$(basename "$(dirname "$soul")")"; \
        workspace="/app/.openclaw/workspace-${agent}"; \
        mkdir -p "${workspace}/skills"; \
        cp "$soul" "${workspace}/SOUL.md"; \
    done; \
    rm -rf /tmp/agents

# 看板脚本
COPY scripts/kanban_update_edict.py /app/scripts/kanban_update.py
COPY scripts/kanban_update.py /app/scripts/kanban_update_legacy.py

# 非 root 用户
RUN groupadd -r agent && useradd -r -g agent -d /app agent \
    && chown -R agent:agent /app
USER agent

# 入口点：OpenSandbox 会在容器内执行命令
# tail -f /dev/null 保持容器运行
ENTRYPOINT ["tail", "-f", "/dev/null"]
