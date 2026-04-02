# Edict 三省六部 — 部署手册

## 目录

1. [架构总览](#1-架构总览)
2. [前置条件](#2-前置条件)
3. [配置文件准备](#3-配置文件准备)
4. [构建镜像](#4-构建镜像)
5. [启动服务](#5-启动服务)
6. [数据库迁移](#6-数据库迁移)
7. [健康检查与验证](#7-健康检查与验证)
8. [可选功能启用](#8-可选功能启用)
9. [生产环境加固](#9-生产环境加固)
10. [运维脚本](#10-运维脚本)
11. [故障排查](#11-故障排查)

---

## 1. 架构总览

```
┌──────────────────────────────────────────────────────────────┐
│                        用户 / 飞书通知                         │
└──────────────┬─────────────────────────────────┬─────────────┘
               │ HTTP :3000                      │ WebSocket
┌──────────────▼──────────┐    ┌────────────────▼──────────────┐
│  Frontend (nginx)        │    │  Backend (FastAPI) :8000      │
│  React SPA → 静态文件     │───▶│  REST API + WebSocket 推送    │
└─────────────────────────┘    └───────┬──────────┬────────────┘
                                       │          │
                    ┌──────────────────▼──┐  ┌───▼───────────────┐
                    │  PostgreSQL 16       │  │  Redis 7           │
                    │  任务/事件/文档/本能   │  │  Streams + PubSub  │
                    └─────────────────────┘  └───┬───────────────┘
                                                 │
                    ┌────────────────────────────┼────────────────────┐
                    │                            │                    │
              ┌─────▼──────┐  ┌──────────────▼──────┐  ┌─────────▼────────┐
              │ Orchestrator │  │   Dispatcher         │  │ Learning Observer │
              │ 状态机 Worker │  │   Agent 调度 Worker   │  │  学习观察 Worker   │
              └─────────────┘  └──────┬──────────────┘  └──────────────────┘
                                      │
                    ┌─────────────────┼──────────────────┐
                    │                 │                   │
              ┌─────▼─────┐   ┌──────▼──────┐   ┌──────▼───────┐
              │ 子进程模式  │   │ OpenSandbox │   │ OpenSandbox   │
              │ 太子/中书/  │   │ 沙箱隔离    │   │ 沙箱池         │
              │ 门下/尚书   │   │ 六部 Agent  │   │ (弹性伸缩)     │
              └────────────┘   └─────────────┘   └──────────────┘
```

### 服务依赖关系

```
postgres ──► backend ──► frontend
   │            │
redis ─────► orchestrator
                │
            dispatcher ──► opensandbox (可选 profile)
                │
            learning_observer (可选)
```

---

## 2. 前置条件

| 依赖 | 最低版本 | 用途 |
|------|---------|------|
| Docker | 20.10+ | 容器运行时 |
| Docker Compose | v2.0+ | 服务编排 |
| Git | 2.x | 源码拉取 |
| curl | — | 健康检查/调试 |
| jq | — | JSON 解析（验证脚本用，可选） |

### 硬件建议

| 规模 | CPU | 内存 | 磁盘 | 说明 |
|------|-----|------|------|------|
| 开发/评估 | 2 核 | 4 GB | 20 GB | 全部容器单机 |
| 小型生产 | 4 核 | 8 GB | 50 GB | 含沙箱（3-5 并发） |
| 中型生产 | 8 核 | 16 GB | 100 GB | 含沙箱（10+ 并发） |

---

## 3. 配置文件准备

### 3.1 克隆代码

```bash
git clone <repo-url> edict && cd edict
```

### 3.2 创建环境变量文件

```bash
cp edict/.env.example edict/.env
```

编辑 `edict/.env`，**必改项**：

```bash
# ── 必改 ──
POSTGRES_PASSWORD=<strong-password>       # 数据库密码
SECRET_KEY=<random-64char-string>         # JWT/签名密钥
DEBUG=false                               # 生产环境关闭
```

### 3.3 完整环境变量参考

```bash
# ═══ PostgreSQL [必选] ═══
POSTGRES_HOST=postgres          # Docker 内用 service name
POSTGRES_PORT=5432
POSTGRES_DB=edict
POSTGRES_USER=edict
POSTGRES_PASSWORD=<strong-password>     # 必改

# ═══ Redis [必选] ═══
REDIS_URL=redis://redis:6379/0

# ═══ Backend [可选] ═══
BACKEND_HOST=0.0.0.0
BACKEND_PORT=18000
SECRET_KEY=<random-64char-string>       # 必改
DEBUG=false                              # 生产环境必改

# ═══ OpenClaw [可选] ═══
OPENCLAW_GATEWAY_URL=http://localhost:18789
OPENCLAW_BIN=openclaw
OPENCLAW_PROJECT_DIR=/app

# ═══ 调度参数 [可选] ═══
STALL_THRESHOLD_SEC=180         # 任务停滞超时（秒）
MAX_DISPATCH_RETRY=3            # 最大重试次数
DISPATCH_TIMEOUT_SEC=300        # 单次 Agent 调用超时（秒）
HEARTBEAT_INTERVAL_SEC=30       # 心跳间隔（秒）
SCHEDULER_SCAN_INTERVAL_SECONDS=60  # 调度器扫描间隔（秒）

# ═══ 沙箱模式 [可选] 启用后六部 Agent 在隔离容器中执行 ═══
SANDBOX_ENABLED=false
SANDBOX_API_URL=http://opensandbox:8080             # OpenSandbox 管理服务地址（Docker 内）
# SANDBOX_API_URL_FROM_CONTAINER=http://host.docker.internal:18000  # 沙箱容器访问 Backend 的地址

# ═══ LLM 配置 [沙箱模式必选] ═══
# OPENCLAW_LLM_API_KEY=sk-xxx
# OPENCLAW_LLM_BASE_URL=https://api.openai.com/v1
# OPENCLAW_LLM_MODEL=gpt-4o

# ═══ OpenSandbox 服务 [沙箱模式可选] ═══
# OPEN_SANDBOX_API_KEY=dev-key

# ═══ 持续学习 [可选] ═══
LEARNING_ENABLED=false

# ═══ A2A 协议 [可选] ═══
A2A_ENABLED=false

# ═══ Nacos 注册 [可选] ═══
NACOS_ENABLED=false

# ═══ 通知 [可选] ═══
NOTIFICATION_ENABLED=true
DEFAULT_DISPATCH_CHANNEL=feishu
```

---

## 4. 构建镜像

### 4.1 构建后端 + Worker 镜像

```bash
# 在 edict/ 目录下执行（docker-compose.yml 所在目录）
cd edict
docker compose build backend
```

> Orchestrator、Dispatcher 共用同一镜像，仅 `command` 不同。
> 构建上下文为项目根目录（`context: ..`），Dockerfile 为 `edict/Dockerfile`。

### 4.2 构建前端镜像

```bash
cd edict
docker compose build frontend
```

> 构建上下文为 `edict/frontend/`，Dockerfile 为 `edict/frontend/Dockerfile`。

### 4.3 构建沙箱 Agent 镜像（启用沙箱模式时）

```bash
cd edict
docker compose build sandbox
```

> 构建上下文为项目根目录（`context: ..`），Dockerfile 为 `edict/sandbox/Dockerfile`。
> 需通过 `--profile sandbox` 启用，标准模式下不需要构建。

### 4.4 一键构建全部

```bash
cd edict
docker compose build
```

---

## 5. 启动服务

### 5.1 标准模式（子进程）

适用于：开发环境、不含沙箱隔离的场景。

```bash
docker compose up -d
```

启动顺序（由 `depends_on` + `healthcheck` 自动保证）：

```
postgres + redis (并行)
        │
        ├── backend (等待 pg + redis healthy)
        ├── orchestrator (等待 pg + redis healthy)
        ├── dispatcher (等待 pg + redis healthy)
        │
        └── frontend (等待 backend 启动)
```

### 5.2 沙箱模式（混合执行）

```bash
docker compose --profile sandbox up -d
```

额外启动 OpenSandbox 服务，Dispatcher 自动路由六部 Agent 到沙箱。

### 5.3 查看启动状态

```bash
docker compose ps
```

预期输出：

```
NAME              STATUS         PORTS
edict-postgres    Up (healthy)   0.0.0.0:5432->5432/tcp
edict-redis       Up (healthy)   0.0.0.0:6379->6379/tcp
edict-backend     Up             0.0.0.0:8000->8000/tcp
edict-orchestrat  Up
edict-dispatcher  Up
edict-frontend    Up             0.0.0.0:3000->3000/tcp
```

---

## 6. 数据库初始化与迁移

Edict 使用 **PostgreSQL 16+** 作为主数据库，包含 7 张核心表：

| 表名 | 说明 |
|------|------|
| `tasks` | 三省六部任务核心表 |
| `events` | 事件持久化表（回放/审计） |
| `thoughts` | Agent 思考流记录 |
| `todos` | 结构化子任务（支持树状层级） |
| `task_documents` | 任务文档（PRD/评审/设计） |
| `user_stories` | 用户故事（PRD 拆分后的可开发单元） |
| `instincts` | Agent 本能知识库（持续学习） |

### 6.1 方式一：初始化 SQL 脚本（推荐）

项目提供一键初始化脚本 `edict/migration/init.sql`，包含：
- 自动创建 `edict` 数据库（如不存在）
- 全部 7 张表的建表语句及索引
- 所有字段的中文注释（`COMMENT ON`）
- 枚举/字典值说明
- Alembic 版本追踪记录

**在已有 PostgreSQL 服务器上执行：**

```bash
psql -U postgres -f edict/migration/init.sql
```

> 脚本会自动判断 `edict` 库是否存在，不存在则创建，然后切换到该库建表。支持重复执行（幂等）。

**枚举/字典值速查：**

| 字段 | 可选值 |
|------|--------|
| `tasks.state` | Taizi / Zhongshu / Menxia / Assigned / Next / Doing / Review / Done / Blocked / Cancelled / Pending |
| `tasks.priority` | 低 / 中 / 高 / 紧急 |
| `todos.status` | not-started / open / in_progress / done / cancelled |
| `thoughts.type` | reasoning / query / action_intent / summary |
| `task_documents.doc_type` | prd / review / design |
| `user_stories.status` | todo / doing / done / cancelled |
| `user_stories.priority` | low / normal / high / urgent |
| `instincts.scope` | agent / ministry / global |
| `instincts.status` | draft / active / evolving / deprecated |

### 6.2 方式二：Alembic 自动迁移（Docker 部署）

Backend 容器启动命令已内置：

```bash
sh -c "python -m alembic upgrade head && uvicorn app.main:app ..."
```

首次启动自动执行所有 migration。

### 6.3 方式三：Alembic 手动迁移

```bash
docker compose exec backend python -m alembic upgrade head
```

### 6.4 查看当前迁移版本

```bash
docker compose exec backend python -m alembic current
```

当前迁移版本链：

```
001_initial → 002_documents_stories → 003_instincts (latest)
```

### 6.5 历史数据迁移（旧 JSON → PostgreSQL）

如有旧版 `data/tasks_source.json` 数据：

```bash
# 预览模式
docker compose exec backend python migration/migrate_json_to_pg.py --dry-run

# 正式迁移
docker compose exec backend python migration/migrate_json_to_pg.py

# 指定文件
docker compose exec backend python migration/migrate_json_to_pg.py --file /app/data/tasks_source.json
```

---

## 7. 健康检查与验证

### 7.1 一键验证脚本

```bash
#!/bin/bash
# scripts/healthcheck.sh — Edict 部署健康检查
set -e

echo "═══ Edict 部署验证 ═══"

# 1. 基础设施
echo -n "PostgreSQL ... "
docker compose exec -T postgres pg_isready -U edict && echo "OK" || echo "FAIL"

echo -n "Redis ... "
docker compose exec -T redis redis-cli ping | grep -q PONG && echo "OK" || echo "FAIL"

# 2. Backend 健康
echo -n "Backend /health ... "
curl -sf http://localhost:8000/health | python3 -m json.tool || echo "FAIL"

# 3. 深度健康（DB + Redis 连通性）
echo -n "Backend /admin/health/deep ... "
curl -sf http://localhost:8000/api/admin/health/deep | python3 -m json.tool || echo "FAIL"

# 4. 前端
echo -n "Frontend ... "
curl -sf -o /dev/null http://localhost:3000 && echo "OK" || echo "FAIL"

# 5. Worker 日志检查
echo "Orchestrator 日志（最近 5 行）："
docker compose logs --tail=5 orchestrator

echo "Dispatcher 日志（最近 5 行）："
docker compose logs --tail=5 dispatcher

# 6. 沙箱模式（如启用）
if docker compose ps opensandbox | grep -q "Up"; then
    echo -n "OpenSandbox ... "
    curl -sf http://localhost:8080/health && echo "OK" || echo "FAIL"
fi

echo "═══ 验证完成 ═══"
```

### 7.2 手动验证清单

```bash
# 1. 健康检查
curl http://localhost:8000/health
# 预期: {"status":"ok","version":"2.0.0","engine":"edict"}

# 2. 深度健康（含 DB + Redis 连通性）
curl http://localhost:8000/api/admin/health/deep
# 预期: {"status":"ok","checks":{"postgres":true,"redis":true}}

# 3. API 根
curl http://localhost:8000/api
# 预期: 返回端点列表

# 4. 创建测试任务
curl -X POST http://localhost:8000/api/tasks \
  -H "Content-Type: application/json" \
  -d '{"title":"部署验证测试","description":"验证部署是否正常"}'
# 预期: 返回带 task_id 的 JSON

# 5. 前端页面
curl -s http://localhost:3000 | head -5
# 预期: HTML 内容

# 6. WebSocket（可选）
wscat -c ws://localhost:8000/ws
# 预期: 连接成功，收到实时事件推送
```

---

## 8. 可选功能启用

### 8.1 沙箱模式

```bash
# .env 追加
SANDBOX_ENABLED=true
SANDBOX_API_URL=http://opensandbox:8080
SANDBOX_API_KEY=<your-key>
SANDBOX_API_URL_FROM_CONTAINER=http://backend:8000

# 构建沙箱镜像
docker build -t edict/agent-sandbox:latest -f edict/sandbox/Dockerfile .

# 启动（含 sandbox profile）
docker compose --profile sandbox up -d
```

**路由规则**：

| Agent | 执行方式 | 沙箱? |
|-------|---------|------|
| 太子 (taizi) | 子进程 | — |
| 中书 (zhongshu) | 子进程 | — |
| 门下 (menxia) | 子进程 | — |
| 尚书 (shangshu) | 子进程 | — |
| 早朝 (zaochao) | 子进程 | — |
| 兵部 (bingbu) | OpenSandbox | ✓ |
| 刑部 (xingbu) | OpenSandbox | ✓ |
| 工部 (gongbu) | OpenSandbox | ✓ |
| 户部 (hubu) | OpenSandbox | ✓ |
| 礼部 (libu) | OpenSandbox | ✓ |
| 吏部 (libu_hr) | OpenSandbox | ✓ |

### 8.2 持续学习系统

```bash
# .env 追加
LEARNING_ENABLED=true
```

需额外启动 Learning Observer Worker。在 `docker-compose.yml` 中追加：

```yaml
  learning:
    build:
      context: ..
      dockerfile: edict/Dockerfile
    environment:
      DATABASE_URL: postgresql+asyncpg://edict:edict_dev_2024@postgres:5432/edict
      REDIS_URL: redis://redis:6379/0
      LEARNING_ENABLED: "true"
    depends_on:
      postgres:
        condition: service_healthy
      redis:
        condition: service_healthy
    command: python -m app.workers.learning_worker
    restart: unless-stopped
```

### 8.3 A2A 协议 + Nacos 注册

```bash
# .env 追加
A2A_ENABLED=true
NACOS_ENABLED=true
NACOS_SERVER_ADDR=nacos:8848
NACOS_NAMESPACE_ID=edict-prod
NACOS_USERNAME=nacos
NACOS_PASSWORD=nacos
```

需额外部署 Nacos Server 3.1.0+。

### 8.4 技能文件挂载（沙箱 Agent 本地技能）

当同时启用沙箱 + 学习时，Agent 技能自动通过 bind mount 注入容器：

```bash
# .env 追加（可选，默认使用 ~/.openclaw）
SANDBOX_SKILLS_SYNC_DIR=/root/.openclaw
SANDBOX_SKILLS_HOST_DIR=/home/user/.openclaw   # Docker daemon 看到的路径
```

Dispatcher 需挂载宿主机 `.openclaw` 目录：

```yaml
  dispatcher:
    volumes:
      - ${HOME}/.openclaw:/root/.openclaw    # 技能文件同步目录
```

---

## 9. 生产环境加固

### 9.1 安全清单

- [ ] `POSTGRES_PASSWORD` 使用强密码（≥32 字符随机）
- [ ] `SECRET_KEY` 使用随机 64 字符字符串
- [ ] `DEBUG=false`
- [ ] 前端 CORS 限制具体域名
- [ ] Redis 绑定内网 IP，设置 `requirepass`
- [ ] PostgreSQL 不暴露 5432 端口到公网
- [ ] `SANDBOX_API_KEY` 设置非空值
- [ ] 定期备份 PostgreSQL（见下方脚本）

### 9.2 CORS 加固

修改 `edict/backend/app/main.py`：

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://your-domain.com"],  # 替换为实际域名
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

### 9.3 Redis 密码

```yaml
# docker-compose.yml
redis:
  command: redis-server --appendonly yes --requirepass <redis-password> --maxmemory 256mb
```

```
# .env
REDIS_URL=redis://:password@redis:6379/0
```

### 9.4 资源限制

```yaml
# docker-compose.yml — 为每个服务添加资源限制
backend:
  deploy:
    resources:
      limits:
        cpus: '2.0'
        memory: 1G
      reservations:
        cpus: '0.5'
        memory: 256M

orchestrator:
  deploy:
    resources:
      limits:
        cpus: '1.0'
        memory: 512M

dispatcher:
  deploy:
    resources:
      limits:
        cpus: '2.0'
        memory: 1G
```

---

## 10. 运维脚本

### 10.1 数据库备份

```bash
#!/bin/bash
# scripts/backup_db.sh — PostgreSQL 备份
BACKUP_DIR="./backups"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
mkdir -p "$BACKUP_DIR"

docker compose exec -T postgres pg_dump -U edict edict \
  | gzip > "$BACKUP_DIR/edict_${TIMESTAMP}.sql.gz"

echo "Backup saved: edict_${TIMESTAMP}.sql.gz"
ls -lh "$BACKUP_DIR/edict_${TIMESTAMP}.sql.gz"
```

### 10.2 数据库恢复

```bash
#!/bin/bash
# scripts/restore_db.sh — PostgreSQL 恢复
BACKUP_FILE=$1
if [ -z "$BACKUP_FILE" ]; then
  echo "Usage: $0 <backup_file.sql.gz>"
  exit 1
fi

gunzip -c "$BACKUP_FILE" | docker compose exec -T postgres psql -U edict edict
echo "Restore complete from $BACKUP_FILE"
```

### 10.3 全量健康检查

```bash
#!/bin/bash
# scripts/smoke_test.sh — 部署后冒烟测试
set -e

API="http://localhost:8000"
FAIL=0

check() {
  local name=$1 url=$2 expect=${3:-200}
  local code
  code=$(curl -s -o /dev/null -w "%{http_code}" "$url") || code="000"
  if [ "$code" = "$expect" ]; then
    echo "  PASS  $name ($code)"
  else
    echo "  FAIL  $name (got $code, expected $expect)"
    FAIL=$((FAIL + 1))
  fi
}

echo "═══ Edict Smoke Test ═══"

check "Health"       "$API/health"
check "Deep Health"  "$API/api/admin/health/deep"
check "API Root"     "$API/api"
check "Task List"    "$API/api/tasks"
check "Agent List"   "$API/api/agents"
check "Event List"   "$API/api/events"
check "Instincts"    "$API/api/instincts"
check "Frontend"     "http://localhost:3000"

echo ""
if [ $FAIL -eq 0 ]; then
  echo "═══ All checks passed ═══"
else
  echo "═══ $FAIL check(s) FAILED ═══"
  exit 1
fi
```

### 10.4 日志查看

```bash
# 全部服务日志
docker compose logs -f --tail=100

# 单个服务
docker compose logs -f orchestrator
docker compose logs -f dispatcher
docker compose logs -f backend

# 按时间范围
docker compose logs --since 30m dispatcher
```

### 10.5 滚动更新

```bash
#!/bin/bash
# scripts/rolling_update.sh — 零停机滚动更新

echo "Building new images..."
docker compose build

echo "Updating workers first (no user impact)..."
docker compose up -d --no-deps orchestrator dispatcher

echo "Updating backend..."
docker compose up -d --no-deps backend

echo "Updating frontend..."
docker compose up -d --no-deps frontend

echo "Waiting for health check..."
sleep 10
curl -sf http://localhost:8000/health && echo " OK" || echo " FAILED"

echo "Rolling update complete."
```

### 10.6 清理

```bash
# 停止并删除容器（保留数据卷）
docker compose down

# 停止并删除全部（含数据卷 — 慎用！）
docker compose down -v

# 清理旧镜像
docker image prune -f
```

---

## 11. 故障排查

### 常见问题

| 症状 | 可能原因 | 排查命令 |
|------|---------|---------|
| Backend 启动失败 | DB 连接被拒 | `docker compose logs backend` |
| 任务卡在 `taizi` 状态 | Orchestrator 未启动 | `docker compose logs orchestrator` |
| Agent 不执行 | Dispatcher 未启动或 OpenClaw 未安装 | `docker compose logs dispatcher` |
| 前端 502 | Backend 未就绪 | `curl http://localhost:8000/health` |
| 沙箱创建失败 | OpenSandbox 未启动 / Docker socket 未挂载 | `curl http://localhost:8080/health` |
| Redis 连接超时 | Redis 未启动或内存不足 | `docker compose exec redis redis-cli info memory` |
| 迁移失败 | 数据库版本不匹配 | `docker compose exec backend python -m alembic current` |
| 学习系统不生效 | `LEARNING_ENABLED=false` | 检查 `.env` + `curl localhost:8000/api/admin/config` |

### 查看运行时配置

```bash
curl http://localhost:8000/api/admin/config | python3 -m json.tool
```

### 查看 Pending 事件

```bash
curl http://localhost:8000/api/admin/pending-events | python3 -m json.tool
```

---

## 附录 A：端口映射

| 服务 | 端口 | 用途 |
|------|------|------|
| Frontend | 3000 | Web UI |
| Backend API | 8000 | REST API + WebSocket |
| PostgreSQL | 5432 | 数据库 |
| Redis | 6379 | 事件总线 / 缓存 |
| OpenSandbox | 8080 | 沙箱管理 API (可选) |

## 附录 B：Docker Compose 服务拓扑

```
┌─ docker compose up ──────────────────────────────────────┐
│                                                           │
│  ┌──────────┐  ┌──────────┐                               │
│  │ postgres │  │  redis   │    基础设施层                    │
│  │ :5432    │  │  :6379   │    (自动 healthy check)         │
│  └────┬─────┘  └────┬─────┘                               │
│       │              │                                      │
│  ┌────▼──────────────▼────┐  ┌──────────────┐              │
│  │       backend          │  │  orchestrator │  Worker 层    │
│  │       :8000            │  │  (状态机)     │               │
│  └────────────────────────┘  ├──────────────┤               │
│                              │  dispatcher   │               │
│                              │  (Agent调度)  │               │
│                              └──────┬────────┘               │
│  ┌────────────────┐               │                         │
│  │   frontend     │               │ (sandbox profile only)  │
│  │   :3000        │         ┌─────▼──────────┐              │
│  └────────────────┘         │  opensandbox    │              │
│                             │  :8080          │              │
│                             └─────────────────┘              │
└──────────────────────────────────────────────────────────────┘
```

## 附录 C：环境变量速查表

| 变量名 | 默认值 | 必填 | 说明 |
|--------|--------|------|------|
| `POSTGRES_HOST` | `localhost` | Docker 内 `postgres` | DB 主机 |
| `POSTGRES_PORT` | `5432` | — | DB 端口 |
| `POSTGRES_DB` | `edict` | — | 数据库名 |
| `POSTGRES_USER` | `edict` | — | DB 用户 |
| `POSTGRES_PASSWORD` | `edict_secret_change_me` | **生产必改** | DB 密码 |
| `DATABASE_URL` | 自动拼接 | 可选 | 完整连接串（覆盖组件） |
| `REDIS_URL` | `redis://localhost:6379/0` | Docker 内改 `redis` | Redis 连接 |
| `SECRET_KEY` | `change-me-in-production` | **生产必改** | 签名密钥 |
| `DEBUG` | `false` | — | 调试模式 |
| `SANDBOX_ENABLED` | `false` | — | 沙箱开关 |
| `SANDBOX_API_URL` | `http://localhost:8080` | — | OpenSandbox 地址 |
| `SANDBOX_API_KEY` | 空 | — | 沙箱认证 Key |
| `LEARNING_ENABLED` | `false` | — | 学习系统开关 |
| `A2A_ENABLED` | `false` | — | A2A 协议开关 |
| `NACOS_ENABLED` | `false` | — | Nacos 注册开关 |
