-- ============================================================
-- Edict 数据库初始化脚本
-- 生成自 Alembic 迁移: 001_initial, 002_documents_stories, 003_instincts
-- 数据库: PostgreSQL 16+
--
-- 用法 (psql):
--   psql -U postgres -f init.sql
--   -- 脚本会自动创建 edict 库并切换过去
-- ============================================================

-- ── 如果 edict 库不存在则创建 ──
SELECT 'CREATE DATABASE edict'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'edict')\gexec

\connect edict

BEGIN;

-- ============================================================
-- 字典值 / 枚举值总览
-- ============================================================
--
-- tasks.state (任务状态 - 三省六部流程):
--   Taizi      = 太子起草
--   Zhongshu   = 中书省审核
--   Menxia     = 门下省审批
--   Assigned   = 尚书省已分配
--   Next       = 待处理
--   Doing      = 执行中
--   Review     = 评审中
--   Done       = 已完成
--   Blocked    = 已阻塞
--   Cancelled  = 已取消
--   Pending    = 待定
--
-- tasks.priority (任务优先级): 低 / 中 / 高 / 紧急
-- tasks.org (当前执行部门): 太子 / 中书省 / 门下省 / 尚书省 / 六部
-- tasks.assignee_org (目标执行部门): 户部(hubu) / 礼部(libu) / 兵部(bingbu) / 刑部(xingbu) / 工部(gongbu) / 吏部(libu_hr)
--
-- todos.status (子任务状态): not-started / open / in_progress / done / cancelled
-- todos.priority (子任务优先级): low / normal / high / urgent
--
-- thoughts.type (思考类型): reasoning / query / action_intent / summary
-- thoughts.source (思考来源): llm / tool / human
--
-- task_documents.doc_type (文档类型): prd / review / design
--
-- user_stories.status (用户故事状态): todo / doing / done / cancelled
-- user_stories.priority (用户故事优先级): low / normal / high / urgent
--
-- instincts.scope (本能作用范围): agent / ministry / global
-- instincts.status (本能生命周期状态): draft / active / evolving / deprecated
-- instincts.domain (领域标签): code_review / api_design / general / ...
--


-- ============================================================
-- 001_initial
-- ============================================================

-- ── tasks 表 ── 三省六部任务核心表
CREATE TABLE IF NOT EXISTS tasks (
    task_id         UUID         NOT NULL DEFAULT gen_random_uuid(),
    trace_id        VARCHAR(64)  NOT NULL,
    title           VARCHAR(200) NOT NULL,
    description     TEXT         DEFAULT '',
    priority        VARCHAR(10)  DEFAULT '中',
    state           VARCHAR(20)  NOT NULL DEFAULT 'Taizi',
    assignee_org    VARCHAR(50),
    creator         VARCHAR(50)  DEFAULT 'emperor',
    tags            JSONB        DEFAULT '[]',
    org             VARCHAR(32)  NOT NULL DEFAULT '太子',
    official        VARCHAR(32)  DEFAULT '',
    now             TEXT         DEFAULT '',
    eta             VARCHAR(64)  DEFAULT '-',
    block           TEXT         DEFAULT '无',
    output          TEXT         DEFAULT '',
    archived        BOOLEAN      DEFAULT false,
    flow_log        JSONB        DEFAULT '[]',
    progress_log    JSONB        DEFAULT '[]',
    todos           JSONB        DEFAULT '[]',
    scheduler       JSONB        DEFAULT '{}',
    template_id     VARCHAR(64)  DEFAULT '',
    template_params JSONB        DEFAULT '{}',
    ac              TEXT         DEFAULT '',
    target_dept     VARCHAR(64)  DEFAULT '',
    meta            JSONB        DEFAULT '{}',
    created_at      TIMESTAMPTZ  DEFAULT now(),
    updated_at      TIMESTAMPTZ  DEFAULT now(),
    PRIMARY KEY (task_id)
);

COMMENT ON TABLE tasks IS '三省六部任务核心表';

CREATE INDEX IF NOT EXISTS ix_tasks_state          ON tasks (state);
CREATE INDEX IF NOT EXISTS ix_tasks_trace_id       ON tasks (trace_id);
CREATE INDEX IF NOT EXISTS ix_tasks_assignee_org   ON tasks (assignee_org);
CREATE INDEX IF NOT EXISTS ix_tasks_created_at     ON tasks (created_at);
CREATE INDEX IF NOT EXISTS ix_tasks_updated_at     ON tasks (updated_at);
CREATE INDEX IF NOT EXISTS ix_tasks_state_archived ON tasks (state, archived);
CREATE INDEX IF NOT EXISTS ix_tasks_tags           ON tasks USING gin (tags);

COMMENT ON COLUMN tasks.task_id         IS '任务主键 UUID';
COMMENT ON COLUMN tasks.trace_id        IS '追踪链路 ID';
COMMENT ON COLUMN tasks.title           IS '任务标题';
COMMENT ON COLUMN tasks.description     IS '任务描述';
COMMENT ON COLUMN tasks.priority        IS '优先级: 低 / 中 / 高 / 紧急';
COMMENT ON COLUMN tasks.state           IS '任务状态 (枚举): Taizi(太子起草) / Zhongshu(中书省审核) / Menxia(门下省审批) / Assigned(已分配) / Next(待处理) / Doing(执行中) / Review(评审中) / Done(已完成) / Blocked(已阻塞) / Cancelled(已取消) / Pending(待定)';
COMMENT ON COLUMN tasks.assignee_org    IS '目标执行部门: 户部(hubu) / 礼部(libu) / 兵部(bingbu) / 刑部(xingbu) / 工部(gongbu) / 吏部(libu_hr)';
COMMENT ON COLUMN tasks.creator         IS '创建者，默认 emperor';
COMMENT ON COLUMN tasks.tags            IS '标签 JSON 数组';
COMMENT ON COLUMN tasks.org             IS '当前执行部门: 太子 / 中书省 / 门下省 / 尚书省 / 六部';
COMMENT ON COLUMN tasks.official        IS '责任官员';
COMMENT ON COLUMN tasks.now             IS '当前进展描述';
COMMENT ON COLUMN tasks.eta             IS '预计完成时间';
COMMENT ON COLUMN tasks.block           IS '阻塞原因';
COMMENT ON COLUMN tasks.output          IS '最终产出';
COMMENT ON COLUMN tasks.archived        IS '是否归档';
COMMENT ON COLUMN tasks.flow_log        IS '流转日志 JSON [{at, from, to, remark}]';
COMMENT ON COLUMN tasks.progress_log    IS '进展日志 JSON [{at, agent, text, todos}]';
COMMENT ON COLUMN tasks.todos           IS '子任务 JSON [{id, title, status, detail}]';
COMMENT ON COLUMN tasks.scheduler       IS '调度器元数据 JSON';
COMMENT ON COLUMN tasks.template_id     IS '模板ID';
COMMENT ON COLUMN tasks.template_params IS '模板参数 JSON';
COMMENT ON COLUMN tasks.ac              IS '验收标准';
COMMENT ON COLUMN tasks.target_dept     IS '目标部门';
COMMENT ON COLUMN tasks.meta            IS '扩展元数据 JSON';
COMMENT ON COLUMN tasks.created_at      IS '创建时间';
COMMENT ON COLUMN tasks.updated_at      IS '更新时间';


-- ── events 表 ── 事件持久化表，支持回放和审计
CREATE TABLE IF NOT EXISTS events (
    event_id    UUID         NOT NULL DEFAULT gen_random_uuid(),
    trace_id    VARCHAR(64)  NOT NULL,
    topic       VARCHAR(100) NOT NULL,
    event_type  VARCHAR(100) NOT NULL,
    producer    VARCHAR(100) NOT NULL,
    payload     JSONB        DEFAULT '{}',
    meta        JSONB        DEFAULT '{}',
    timestamp   TIMESTAMPTZ  DEFAULT now(),
    PRIMARY KEY (event_id)
);

COMMENT ON TABLE events IS '事件持久化表，支持回放和审计';

CREATE INDEX IF NOT EXISTS ix_events_trace_id  ON events (trace_id);
CREATE INDEX IF NOT EXISTS ix_events_topic     ON events (topic);
CREATE INDEX IF NOT EXISTS ix_events_timestamp ON events (timestamp);

COMMENT ON COLUMN events.event_id    IS '事件主键 UUID';
COMMENT ON COLUMN events.trace_id    IS '关联任务链路 ID';
COMMENT ON COLUMN events.topic       IS '事件主题，如 task.created';
COMMENT ON COLUMN events.event_type  IS '事件类型，如 state.changed';
COMMENT ON COLUMN events.producer    IS '事件生产者，如 orchestrator:v1';
COMMENT ON COLUMN events.payload     IS '事件负载 JSON';
COMMENT ON COLUMN events.meta        IS '元数据 JSON {priority, model, version}';
COMMENT ON COLUMN events.timestamp   IS '事件时间戳';


-- ── thoughts 表 ── Agent 思考流持久化
CREATE TABLE IF NOT EXISTS thoughts (
    thought_id  UUID         NOT NULL DEFAULT gen_random_uuid(),
    trace_id    VARCHAR(64)  NOT NULL,
    agent       VARCHAR(50)  NOT NULL,
    step        INTEGER      DEFAULT 0,
    type        VARCHAR(30)  NOT NULL,
    content     TEXT         NOT NULL,
    tokens      INTEGER      DEFAULT 0,
    confidence  FLOAT,
    meta        JSONB        DEFAULT '{}',
    created_at  TIMESTAMPTZ  DEFAULT now(),
    PRIMARY KEY (thought_id)
);

COMMENT ON TABLE thoughts IS 'Agent 思考流持久化表';

CREATE INDEX IF NOT EXISTS ix_thoughts_trace_id ON thoughts (trace_id);
CREATE INDEX IF NOT EXISTS ix_thoughts_agent    ON thoughts (agent);

COMMENT ON COLUMN thoughts.thought_id IS '思考记录主键 UUID';
COMMENT ON COLUMN thoughts.trace_id   IS '关联任务链路 ID';
COMMENT ON COLUMN thoughts.agent      IS 'Agent 标识，如 taizi / zhongshu / menxia';
COMMENT ON COLUMN thoughts.step       IS '思考步骤序号';
COMMENT ON COLUMN thoughts.type       IS '思考类型 (枚举): reasoning(推理) / query(查询) / action_intent(行动意图) / summary(总结)';
COMMENT ON COLUMN thoughts.content    IS '思考内容';
COMMENT ON COLUMN thoughts.tokens     IS '消耗 token 数';
COMMENT ON COLUMN thoughts.confidence IS '置信度 0-1';
COMMENT ON COLUMN thoughts.meta       IS '扩展元数据 JSON';
COMMENT ON COLUMN thoughts.created_at IS '创建时间';


-- ── todos 表 ── 结构化子任务
CREATE TABLE IF NOT EXISTS todos (
    todo_id     UUID         NOT NULL DEFAULT gen_random_uuid(),
    task_id     UUID         NOT NULL,
    parent_id   UUID,
    title       VARCHAR(200) NOT NULL,
    status      VARCHAR(20)  DEFAULT 'not-started',
    priority    INTEGER      DEFAULT 0,
    assignee    VARCHAR(50),
    detail      TEXT         DEFAULT '',
    checkpoints JSONB        DEFAULT '[]',
    metadata    JSONB        DEFAULT '{}',
    created_at  TIMESTAMPTZ  DEFAULT now(),
    updated_at  TIMESTAMPTZ  DEFAULT now(),
    PRIMARY KEY (todo_id),
    FOREIGN KEY (task_id)   REFERENCES tasks (task_id)  ON DELETE CASCADE,
    FOREIGN KEY (parent_id) REFERENCES todos (todo_id)  ON DELETE SET NULL
);

COMMENT ON TABLE todos IS '结构化子任务表，支持层级结构';

CREATE INDEX IF NOT EXISTS ix_todos_task_id ON todos (task_id);
CREATE INDEX IF NOT EXISTS ix_todos_status  ON todos (status);

COMMENT ON COLUMN todos.todo_id     IS '子任务主键 UUID';
COMMENT ON COLUMN todos.task_id     IS '所属任务 ID (外键 → tasks.task_id)';
COMMENT ON COLUMN todos.parent_id   IS '父级 todo_id，支持树状结构 (外键 → todos.todo_id)';
COMMENT ON COLUMN todos.title       IS '子任务标题';
COMMENT ON COLUMN todos.status      IS '状态 (枚举): not-started / open / in_progress / done / cancelled';
COMMENT ON COLUMN todos.priority    IS '优先级数值';
COMMENT ON COLUMN todos.assignee    IS '负责人';
COMMENT ON COLUMN todos.detail      IS '详细描述';
COMMENT ON COLUMN todos.checkpoints IS '检查点 JSON [{name, status}]';
COMMENT ON COLUMN todos.metadata    IS '扩展元数据 JSON';
COMMENT ON COLUMN todos.created_at  IS '创建时间';
COMMENT ON COLUMN todos.updated_at  IS '更新时间';


-- ============================================================
-- 002_documents_stories
-- ============================================================

-- ── task_documents 表 ── 任务文档（PRD、评审记录等）
CREATE TABLE IF NOT EXISTS task_documents (
    doc_id        UUID          NOT NULL DEFAULT gen_random_uuid(),
    task_id       UUID          NOT NULL,
    module        VARCHAR(64)   NOT NULL,
    doc_type      VARCHAR(32)   NOT NULL DEFAULT 'prd',
    title         VARCHAR(256)  NOT NULL,
    content       TEXT          NOT NULL DEFAULT '',
    storage_path  VARCHAR(512),
    content_hash  VARCHAR(64),
    version       VARCHAR(16)   NOT NULL DEFAULT '1.0',
    created_by    VARCHAR(64)   NOT NULL DEFAULT '',
    updated_by    VARCHAR(64),
    meta          JSONB         NOT NULL DEFAULT '{}',
    created_at    TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ   NOT NULL DEFAULT now(),
    PRIMARY KEY (doc_id),
    FOREIGN KEY (task_id) REFERENCES tasks (task_id) ON DELETE CASCADE
);

COMMENT ON TABLE task_documents IS '任务文档表，按模块拆分存储 PRD/评审/设计文档';

CREATE UNIQUE INDEX IF NOT EXISTS ix_task_documents_task_module ON task_documents (task_id, module);
CREATE INDEX IF NOT EXISTS ix_task_documents_task_type          ON task_documents (task_id, doc_type);
CREATE INDEX IF NOT EXISTS ix_task_documents_task_id            ON task_documents (task_id);

COMMENT ON COLUMN task_documents.doc_id       IS '文档主键 UUID';
COMMENT ON COLUMN task_documents.task_id      IS '所属任务 ID (外键 → tasks.task_id)';
COMMENT ON COLUMN task_documents.module       IS '模块代号，如 AUTH、PAY、DEPLOY';
COMMENT ON COLUMN task_documents.doc_type     IS '文档类型 (枚举): prd(需求文档) / review(评审记录) / design(设计文档)';
COMMENT ON COLUMN task_documents.title        IS '文档标题';
COMMENT ON COLUMN task_documents.content      IS '文档内容 (Markdown 格式)';
COMMENT ON COLUMN task_documents.storage_path IS '外部存储路径 (MinIO/S3)，用于大文件场景';
COMMENT ON COLUMN task_documents.content_hash IS '内容摘要 SHA256';
COMMENT ON COLUMN task_documents.version      IS '文档版本号';
COMMENT ON COLUMN task_documents.created_by   IS '创建者 (agent_id 或 user_id)';
COMMENT ON COLUMN task_documents.updated_by   IS '最后更新者';
COMMENT ON COLUMN task_documents.meta         IS '扩展元数据 JSON';
COMMENT ON COLUMN task_documents.created_at   IS '创建时间';
COMMENT ON COLUMN task_documents.updated_at   IS '更新时间';


-- ── user_stories 表 ── 用户故事，编号规则 {模块代号}-US-{序号}
CREATE TABLE IF NOT EXISTS user_stories (
    story_id     UUID         NOT NULL DEFAULT gen_random_uuid(),
    task_id      UUID         NOT NULL,
    module       VARCHAR(64)  NOT NULL,
    seq          INTEGER      NOT NULL,
    story_code   VARCHAR(64)  NOT NULL,
    title        VARCHAR(256) NOT NULL,
    description  TEXT         NOT NULL DEFAULT '',
    status       VARCHAR(32)  NOT NULL DEFAULT 'todo',
    priority     VARCHAR(16)  NOT NULL DEFAULT 'normal',
    assigned_to  VARCHAR(64),
    output       TEXT,
    created_by   VARCHAR(64)  NOT NULL DEFAULT '',
    completed_at TIMESTAMPTZ,
    meta         JSONB        NOT NULL DEFAULT '{}',
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (story_id),
    FOREIGN KEY (task_id) REFERENCES tasks (task_id) ON DELETE CASCADE,
    CONSTRAINT uq_user_stories_story_code UNIQUE (story_code)
);

COMMENT ON TABLE user_stories IS '用户故事表，PRD 拆分后的可开发单元，编号格式如 AUTH-US-001';

CREATE INDEX IF NOT EXISTS ix_user_stories_task_module     ON user_stories (task_id, module);
CREATE INDEX IF NOT EXISTS ix_user_stories_assigned_status ON user_stories (assigned_to, status);
CREATE INDEX IF NOT EXISTS ix_user_stories_task_id         ON user_stories (task_id);

COMMENT ON COLUMN user_stories.story_id     IS '用户故事主键 UUID';
COMMENT ON COLUMN user_stories.task_id      IS '所属任务 ID (外键 → tasks.task_id)';
COMMENT ON COLUMN user_stories.module       IS '模块代号，如 AUTH、PAY';
COMMENT ON COLUMN user_stories.seq          IS '模块内序号';
COMMENT ON COLUMN user_stories.story_code   IS '完整编号，如 AUTH-US-001';
COMMENT ON COLUMN user_stories.title        IS '用户故事标题';
COMMENT ON COLUMN user_stories.description  IS '故事描述 + 验收标准';
COMMENT ON COLUMN user_stories.status       IS '状态 (枚举): todo(待办) / doing(进行中) / done(已完成) / cancelled(已取消)';
COMMENT ON COLUMN user_stories.priority     IS '优先级 (枚举): low / normal / high / urgent';
COMMENT ON COLUMN user_stories.assigned_to  IS '分配的部/agent，如 bingbu';
COMMENT ON COLUMN user_stories.output       IS '开发产出/结果';
COMMENT ON COLUMN user_stories.created_by   IS '创建者';
COMMENT ON COLUMN user_stories.completed_at IS '完成时间';
COMMENT ON COLUMN user_stories.meta         IS '扩展元数据 JSON';
COMMENT ON COLUMN user_stories.created_at   IS '创建时间';
COMMENT ON COLUMN user_stories.updated_at   IS '更新时间';


-- ============================================================
-- 003_instincts
-- ============================================================

-- ── instincts 表 ── Agent 持续学习的本能知识库
CREATE TABLE IF NOT EXISTS instincts (
    id                  UUID         NOT NULL DEFAULT gen_random_uuid(),
    trigger             TEXT         NOT NULL,
    action              TEXT         NOT NULL,
    domain              VARCHAR(64)  NOT NULL DEFAULT 'general',
    scope               VARCHAR(16)  NOT NULL DEFAULT 'agent',
    target_agents       JSONB        NOT NULL DEFAULT '[]',
    confidence          FLOAT        NOT NULL DEFAULT 0.3,
    observation_count   INTEGER      NOT NULL DEFAULT 1,
    success_count       INTEGER      NOT NULL DEFAULT 0,
    failure_count       INTEGER      NOT NULL DEFAULT 0,
    evidence            JSONB        NOT NULL DEFAULT '[]',
    status              VARCHAR(16)  NOT NULL DEFAULT 'draft',
    parent_id           UUID,
    child_id            UUID,
    source_agent        VARCHAR(32)  NOT NULL DEFAULT '',
    last_observed_agent VARCHAR(32)  NOT NULL DEFAULT '',
    meta                JSONB        NOT NULL DEFAULT '{}',
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (id)
);

COMMENT ON TABLE instincts IS 'Agent 本能知识库，从执行历史中提取的可复用行为模式';

CREATE INDEX IF NOT EXISTS ix_instincts_domain             ON instincts (domain);
CREATE INDEX IF NOT EXISTS ix_instincts_scope              ON instincts (scope);
CREATE INDEX IF NOT EXISTS ix_instincts_status             ON instincts (status);
CREATE INDEX IF NOT EXISTS ix_instincts_source_agent       ON instincts (source_agent);
CREATE INDEX IF NOT EXISTS ix_instincts_confidence         ON instincts (confidence);
CREATE INDEX IF NOT EXISTS ix_instincts_status_confidence  ON instincts (status, confidence);

COMMENT ON COLUMN instincts.id                  IS '本能记录主键 UUID';
COMMENT ON COLUMN instincts.trigger             IS '触发条件（自然语言描述，何时应用此经验）';
COMMENT ON COLUMN instincts.action              IS '推荐行为（自然语言描述，应该怎么做）';
COMMENT ON COLUMN instincts.domain              IS '领域标签 (枚举): code_review / api_design / general / ...';
COMMENT ON COLUMN instincts.scope               IS '作用范围 (枚举): agent(单个Agent专属) / ministry(部门级) / global(全局所有Agent)';
COMMENT ON COLUMN instincts.target_agents       IS '适用 agent 列表 JSON，如 ["bingbu", "xingbu"]';
COMMENT ON COLUMN instincts.confidence          IS '信心度 0.2~0.95，经过多次验证后提升';
COMMENT ON COLUMN instincts.observation_count   IS '被观察到的次数';
COMMENT ON COLUMN instincts.success_count       IS '成功验证次数';
COMMENT ON COLUMN instincts.failure_count       IS '失败计数';
COMMENT ON COLUMN instincts.evidence            IS '证据链 JSON [{task_id, thought_id, outcome, timestamp}]';
COMMENT ON COLUMN instincts.status              IS '生命周期状态 (枚举): draft(刚提取待确认) / active(已激活) / evolving(进化为Skill中) / deprecated(已替代)';
COMMENT ON COLUMN instincts.parent_id           IS '进化来源 UUID（哪个 Instinct 演化而来）';
COMMENT ON COLUMN instincts.child_id            IS '进化去向 UUID（进化为哪个 Skill/Instinct）';
COMMENT ON COLUMN instincts.source_agent        IS '首次观察到的 Agent';
COMMENT ON COLUMN instincts.last_observed_agent IS '最近一次观察到的 Agent';
COMMENT ON COLUMN instincts.meta                IS '扩展字段 JSON';
COMMENT ON COLUMN instincts.created_at          IS '创建时间';
COMMENT ON COLUMN instincts.updated_at          IS '更新时间';


-- ============================================================
-- Alembic 版本追踪表
-- ============================================================
CREATE TABLE IF NOT EXISTS alembic_version (
    version_num VARCHAR(32) NOT NULL,
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

INSERT INTO alembic_version (version_num) VALUES ('003_instincts')
ON CONFLICT DO NOTHING;

COMMIT;
