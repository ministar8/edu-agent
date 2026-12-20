-- ============================================================
-- 考研 408 辅导 Agent 全量建表脚本（已对齐 edu-agent RAG 数据契约）
-- 数据库: edu（MySQL 8.0+）
-- 说明:
--   1. 仅创建数据库与空表结构，不插入示例数据；可重复执行
--   2. 科目代码与 edu-agent 统一用小写: ds / co / os / cn / cross
--   3. 知识点主键直接复用 edu-agent 的 kp_id（如 os.file.disk_free_space）
--   4. 真题主键直接复用 edu-agent 的 question_id（如 2019-Q11），真题正文与解析
--      由 RAG(Chroma exams 集合) 作为主数据源，MySQL 仅存轻量索引 + 自建/AI 题正文
-- 表清单（按外键依赖顺序，共 13 张）:
--   一、用户层:   users, user_profiles
--   二、会话记忆: chat_sessions, chat_messages, query_history
--   三、题库知识: knowledge_points, questions, question_knowledge_map
--   四、学情计划: attempt_records, wrong_questions, knowledge_mastery, study_plans, plan_tasks
-- ============================================================

CREATE DATABASE IF NOT EXISTS edu
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE edu;


-- ############################################################
-- 一、用户层
-- ############################################################

-- ==================== 1. 用户账号表 ====================
CREATE TABLE IF NOT EXISTS users (
    user_id       VARCHAR(64)      NOT NULL COMMENT '用户唯一ID（UUID 或默认标识）',
    username      VARCHAR(50)      NOT NULL COMMENT '登录用户名（唯一）',
    email         VARCHAR(100)     DEFAULT NULL COMMENT '邮箱（可选，唯一）',
    password_hash VARCHAR(255)     DEFAULT NULL COMMENT '密码哈希（bcrypt/argon2，未接登录时可空）',
    nickname      VARCHAR(50)      DEFAULT NULL COMMENT '展示昵称',
    avatar_url    VARCHAR(255)     DEFAULT NULL COMMENT '头像地址（可选）',
    role          VARCHAR(20)      NOT NULL DEFAULT 'user' COMMENT '角色：user / admin',
    status        TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '状态：1-正常，0-禁用',
    last_login_at DATETIME         DEFAULT NULL COMMENT '最近登录时间',
    created_at    TIMESTAMP        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at    TIMESTAMP        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (user_id),
    UNIQUE KEY uk_username (username),
    UNIQUE KEY uk_email (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='用户账号表';

-- ==================== 2. 考生画像表（与 users 1:1） ====================
CREATE TABLE IF NOT EXISTS user_profiles (
    user_id           VARCHAR(64)       NOT NULL COMMENT '用户ID（关联 users.user_id）',
    exam_year         SMALLINT UNSIGNED DEFAULT NULL COMMENT '目标考研年份，如 2027',
    target_school     VARCHAR(100)      DEFAULT NULL COMMENT '目标院校',
    target_major      VARCHAR(100)      DEFAULT NULL COMMENT '目标专业',
    target_score_408  SMALLINT UNSIGNED DEFAULT NULL COMMENT '408 目标分数（0-150）',
    current_level     VARCHAR(20)       NOT NULL DEFAULT 'unknown' COMMENT '当前基础：unknown/beginner/intermediate/advanced',
    study_stage       VARCHAR(20)       NOT NULL DEFAULT 'foundation' COMMENT '备考阶段：foundation(基础)/enhance(强化)/sprint(冲刺)',
    daily_minutes     SMALLINT UNSIGNED DEFAULT NULL COMMENT '每日可用 408 学习时长（分钟）',
    weak_subjects     JSON              DEFAULT NULL COMMENT '薄弱科目列表，如 ["co","os"]',
    weak_kp_ids       JSON              DEFAULT NULL COMMENT '薄弱知识点 kp_id 列表，如 ["os.process.pv"]',
    tutor_mode        VARCHAR(20)       NOT NULL DEFAULT 'direct' COMMENT '辅导风格：direct(直接解答)/socratic(苏格拉底引导)',
    extra_preferences JSON              DEFAULT NULL COMMENT '扩展偏好 KV（如代码语言偏好、讲解详略等）',
    created_at        TIMESTAMP         NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at        TIMESTAMP         NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (user_id),
    CONSTRAINT fk_profiles_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='考生画像表';


-- ############################################################
-- 二、会话记忆层
-- ############################################################

-- ==================== 3. 对话会话表 ====================
CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id      VARCHAR(64)  NOT NULL COMMENT '会话ID（UUID）',
    user_id         VARCHAR(64)  NOT NULL COMMENT '所属用户',
    title           VARCHAR(200) DEFAULT NULL COMMENT '会话标题（可由首条消息自动生成）',
    subject         VARCHAR(10)  DEFAULT NULL COMMENT '主要科目：ds/co/os/cn/cross，空表示不限',
    summary         TEXT         DEFAULT NULL COMMENT '会话滚动摘要（长对话压缩记忆）',
    status          VARCHAR(20)  NOT NULL DEFAULT 'active' COMMENT '状态：active / archived',
    last_message_at DATETIME     DEFAULT NULL COMMENT '最后一条消息时间',
    created_at      TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at      TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (session_id),
    KEY idx_sessions_user_time (user_id, last_message_at),
    CONSTRAINT fk_sessions_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='对话会话表';

-- ==================== 4. 对话消息表 ====================
CREATE TABLE IF NOT EXISTS chat_messages (
    id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    session_id    VARCHAR(64)     NOT NULL COMMENT '所属会话',
    user_id       VARCHAR(64)     NOT NULL COMMENT '所属用户（冗余，便于按用户检索）',
    role          VARCHAR(20)     NOT NULL COMMENT '角色：user / assistant / system',
    content       MEDIUMTEXT      NOT NULL COMMENT '消息内容（可含 Markdown/LaTeX/代码）',
    intent_types  JSON            DEFAULT NULL COMMENT '本轮识别出的意图列表（仅 user 消息）',
    metadata      JSON            DEFAULT NULL COMMENT '扩展信息：调用的子代理、规划步骤、耗时、token 等',
    message_order INT UNSIGNED    NOT NULL COMMENT '会话内消息序号',
    created_at    TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_messages_session_order (session_id, message_order),
    KEY idx_messages_user_time (user_id, created_at),
    CONSTRAINT fk_messages_session FOREIGN KEY (session_id) REFERENCES chat_sessions (session_id) ON DELETE CASCADE,
    CONSTRAINT fk_messages_user    FOREIGN KEY (user_id)    REFERENCES users (user_id)            ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='对话消息表';

-- ==================== 5. 意图查询历史表（实体记忆） ====================
CREATE TABLE IF NOT EXISTS query_history (
    id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    user_id       VARCHAR(64)     NOT NULL COMMENT '所属用户',
    session_id    VARCHAR(64)     DEFAULT NULL COMMENT '所属会话（会话删除后置空，保留学习轨迹）',
    intent_type   VARCHAR(30)     NOT NULL COMMENT '意图类型：concept/problem/grading/wrong_book/plan 等',
    subject       VARCHAR(10)     DEFAULT NULL COMMENT '涉及科目：ds/co/os/cn/cross',
    query_content JSON            NOT NULL COMMENT '改写后的查询与抽取实体（kp_id、question_id、年份等）',
    query_time    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '查询时间',
    PRIMARY KEY (id),
    KEY idx_history_user_time (user_id, query_time),
    KEY idx_history_session (session_id),
    CONSTRAINT fk_history_user    FOREIGN KEY (user_id)    REFERENCES users (user_id)            ON DELETE CASCADE,
    CONSTRAINT fk_history_session FOREIGN KEY (session_id) REFERENCES chat_sessions (session_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='意图查询历史表';


-- ############################################################
-- 三、题库索引与知识点骨架层（与 edu-agent 直接对齐）
-- ############################################################

-- ==================== 6. 考纲知识点树（直接同步自 edu-agent knowledge_points/*.jsonl） ====================
CREATE TABLE IF NOT EXISTS knowledge_points (
    kp_id                  VARCHAR(100)     NOT NULL COMMENT '知识点唯一ID（与 edu-agent 一致，如 os.file.disk_free_space）',
    name                   VARCHAR(100)     NOT NULL COMMENT '中文规范名',
    subject                VARCHAR(10)      NOT NULL COMMENT '科目：ds/co/os/cn',
    parent_id              VARCHAR(100)     DEFAULT NULL COMMENT '父 KP 的 kp_id，学科根为空',
    level                  TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '分类树深度 1-4',
    node_kind              VARCHAR(20)      NOT NULL COMMENT '节点类型：subject/domain/topic/point',
    kp_type                VARCHAR(20)      NOT NULL DEFAULT 'concept' COMMENT '知识类型：concept/principle/algorithm/structure/protocol/method/term',
    importance             VARCHAR(20)      NOT NULL DEFAULT 'major' COMMENT '知识体系地位：core/major/minor',
    typical_question_types JSON             DEFAULT NULL COMMENT '典型考法：choice/fill/calculation/comprehensive/code/design',
    aliases                JSON             DEFAULT NULL COMMENT '同义名、英文、俗称列表',
    tags                   JSON             DEFAULT NULL COMMENT '标签，如 ["易错","易混"]',
    status                 VARCHAR(20)      NOT NULL DEFAULT 'active' COMMENT '状态：active / deprecated',
    replaced_by            JSON             DEFAULT NULL COMMENT '废弃后迁移目标 kp_id 列表（支持 1 拆 N）',
    created_at             TIMESTAMP        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at             TIMESTAMP        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (kp_id),
    KEY idx_kp_subject_parent (subject, parent_id),
    KEY idx_kp_kind_status (node_kind, status),
    CONSTRAINT fk_kp_parent FOREIGN KEY (parent_id) REFERENCES knowledge_points (kp_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='考纲知识点树（对齐 edu-agent KP 体系）';

-- ==================== 7. 题目表（真题轻量索引 + 自建/AI 题完整存储） ====================
CREATE TABLE IF NOT EXISTS questions (
    question_id     VARCHAR(64)       NOT NULL COMMENT '题目唯一ID：真题直接用 2019-Q11；自定义/AI 题用 custom-<uuid>/gen-<uuid>',
    source_type     VARCHAR(20)       NOT NULL COMMENT '来源：real_exam(真题)/mock(模拟)/custom(用户录入)/ai_generated(AI生成)',
    batch_id        VARCHAR(64)       DEFAULT NULL COMMENT '出题批次ID（AI 一次生成多题时共用，便于批改闭环关联）',
    exam_year       SMALLINT UNSIGNED DEFAULT NULL COMMENT '真题年份，如 2019',
    subject         VARCHAR(10)       NOT NULL COMMENT '科目：ds/co/os/cn/cross',
    question_type   VARCHAR(20)       NOT NULL COMMENT '题型：choice/fill/short_answer/comprehensive',
    difficulty      VARCHAR(20)       DEFAULT NULL COMMENT '难度：basic/medium/hard',
    score           DECIMAL(5,1)      DEFAULT NULL COMMENT '分值（单选 2 分，综合题按原卷）',
    primary_kp      VARCHAR(100)      DEFAULT NULL COMMENT '主考点 kp_id（关联 knowledge_points.kp_id）',
    has_figure      TINYINT UNSIGNED  NOT NULL DEFAULT 0 COMMENT '是否含图：1-是 0-否',
    rag_section_id  VARCHAR(100)      DEFAULT NULL COMMENT '对齐 edu-agent Chroma section_id，如 exam-2019-Q11',
    answer_key      VARCHAR(20)       DEFAULT NULL COMMENT '选择题标准选项（A/B/C/D），真题建议同步以便本地秒判',
    stem            MEDIUMTEXT        DEFAULT NULL COMMENT '题干（真题可空、按 rag_section_id 从 RAG 取；custom/ai_generated 必填）',
    options         JSON              DEFAULT NULL COMMENT '选项 JSON（可选；真题可空）',
    standard_answer TEXT              DEFAULT NULL COMMENT '标准答案（真题可同步 reference_answer；custom/ai_generated 必填）',
    explanation     MEDIUMTEXT        DEFAULT NULL COMMENT '详细解析（真题可空、由 RAG exam_answer 提供；custom/ai_generated 必填）',
    created_by      VARCHAR(64)       DEFAULT NULL COMMENT '录入人（custom/ai_generated 关联用户，官方真题为空）',
    status          TINYINT UNSIGNED  NOT NULL DEFAULT 1 COMMENT '状态：1-启用，0-下架',
    created_at      TIMESTAMP         NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at      TIMESTAMP         NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (question_id),
    UNIQUE KEY uk_questions_rag_section (rag_section_id),
    KEY idx_questions_filter (subject, question_type, difficulty),
    KEY idx_questions_year (exam_year, source_type),
    KEY idx_questions_primary_kp (primary_kp),
    KEY idx_questions_batch (batch_id),
    KEY idx_questions_creator (created_by),
    CONSTRAINT fk_questions_kp      FOREIGN KEY (primary_kp) REFERENCES knowledge_points (kp_id) ON DELETE SET NULL,
    CONSTRAINT fk_questions_creator FOREIGN KEY (created_by) REFERENCES users (user_id)          ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='题目表（真题轻量索引 + 自建/AI 题正文）';

-- ==================== 8. 题目-知识点关联表（直接同步自 links.jsonl 的 assesses 边） ====================
CREATE TABLE IF NOT EXISTS question_knowledge_map (
    question_id VARCHAR(64)      NOT NULL COMMENT '题目ID（如 2019-Q11）',
    kp_id       VARCHAR(100)     NOT NULL COMMENT '知识点ID（如 os.file.disk_free_space）',
    is_primary  TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '是否主考点：1-是 0-否',
    PRIMARY KEY (question_id, kp_id),
    KEY idx_qkm_kp (kp_id),
    CONSTRAINT fk_qkm_question FOREIGN KEY (question_id) REFERENCES questions (question_id)  ON DELETE CASCADE,
    CONSTRAINT fk_qkm_kp       FOREIGN KEY (kp_id)       REFERENCES knowledge_points (kp_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='题目-知识点关联表';


-- ############################################################
-- 四、学情、错题与复习计划层
-- ############################################################

-- ==================== 9. 作答记录表（流水） ====================
CREATE TABLE IF NOT EXISTS attempt_records (
    id             BIGINT UNSIGNED  NOT NULL AUTO_INCREMENT COMMENT '主键',
    user_id        VARCHAR(64)      NOT NULL COMMENT '作答用户',
    session_id     VARCHAR(64)      DEFAULT NULL COMMENT '发生作答的会话（可空）',
    question_id    VARCHAR(64)      NOT NULL COMMENT '题目ID',
    batch_id       VARCHAR(64)      DEFAULT NULL COMMENT '所属出题批次ID（可选，用于出题-批改闭环）',
    user_answer    MEDIUMTEXT       DEFAULT NULL COMMENT '用户答案（选择题为选项，大题为文本/代码）',
    is_correct     TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '结果：0-错误 1-正确 2-部分正确',
    score          DECIMAL(5,1)     DEFAULT NULL COMMENT '得分',
    max_score      DECIMAL(5,1)     DEFAULT NULL COMMENT '满分',
    time_spent_sec INT UNSIGNED     DEFAULT NULL COMMENT '用时（秒）',
    grading_mode   VARCHAR(20)      NOT NULL DEFAULT 'auto' COMMENT '批改方式：auto(规则)/llm(大模型)/self(自评)',
    error_reason   VARCHAR(20)      DEFAULT NULL COMMENT '错因：concept/calculation/careless/timeout/unfamiliar/other',
    feedback       MEDIUMTEXT       DEFAULT NULL COMMENT '批改反馈/点评',
    attempted_at   DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '作答时间',
    PRIMARY KEY (id),
    KEY idx_attempts_user_time (user_id, attempted_at),
    KEY idx_attempts_user_question (user_id, question_id),
    KEY idx_attempts_question (question_id),
    KEY idx_attempts_batch (batch_id),
    KEY idx_attempts_session (session_id),
    CONSTRAINT fk_attempts_user     FOREIGN KEY (user_id)     REFERENCES users (user_id)            ON DELETE CASCADE,
    CONSTRAINT fk_attempts_session  FOREIGN KEY (session_id)  REFERENCES chat_sessions (session_id) ON DELETE SET NULL,
    CONSTRAINT fk_attempts_question FOREIGN KEY (question_id) REFERENCES questions (question_id)    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='作答记录表';

-- ==================== 10. 错题本（含 SM-2 间隔重复字段） ====================
CREATE TABLE IF NOT EXISTS wrong_questions (
    id              BIGINT UNSIGNED  NOT NULL AUTO_INCREMENT COMMENT '主键',
    user_id         VARCHAR(64)      NOT NULL COMMENT '用户ID',
    question_id     VARCHAR(64)      NOT NULL COMMENT '题目ID（真题为 YYYY-QN，外部题先以 custom 写入 questions）',
    error_reason    VARCHAR(20)      DEFAULT NULL COMMENT '最近一次错因：concept/calculation/careless/timeout/unfamiliar/other',
    note            TEXT             DEFAULT NULL COMMENT '用户笔记/反思',
    wrong_count     INT UNSIGNED     NOT NULL DEFAULT 1 COMMENT '累计做错次数',
    correct_streak  INT UNSIGNED     NOT NULL DEFAULT 0 COMMENT '复习连续答对次数',
    mastery_status  VARCHAR(20)      NOT NULL DEFAULT 'new' COMMENT '状态：new(新错题)/reviewing(复习中)/mastered(已掌握)/archived(移出)',
    ease_factor     DECIMAL(4,2)     NOT NULL DEFAULT 2.50 COMMENT 'SM-2 难度系数',
    interval_days   INT UNSIGNED     NOT NULL DEFAULT 0 COMMENT '当前复习间隔（天）',
    next_review_at  DATETIME         DEFAULT NULL COMMENT '下次复习时间',
    last_wrong_at   DATETIME         DEFAULT NULL COMMENT '最近一次做错时间',
    last_review_at  DATETIME         DEFAULT NULL COMMENT '最近一次复习时间',
    created_at      TIMESTAMP        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '加入错题本时间',
    updated_at      TIMESTAMP        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_wrong_user_question (user_id, question_id),
    KEY idx_wrong_review (user_id, mastery_status, next_review_at),
    KEY idx_wrong_question (question_id),
    CONSTRAINT fk_wrong_user     FOREIGN KEY (user_id)     REFERENCES users (user_id)         ON DELETE CASCADE,
    CONSTRAINT fk_wrong_question FOREIGN KEY (question_id) REFERENCES questions (question_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='错题本';

-- ==================== 11. 知识点掌握度（聚合表） ====================
CREATE TABLE IF NOT EXISTS knowledge_mastery (
    user_id           VARCHAR(64)     NOT NULL COMMENT '用户ID',
    kp_id             VARCHAR(100)    NOT NULL COMMENT '知识点ID（关联 knowledge_points.kp_id）',
    mastery_score     DECIMAL(5,2)    NOT NULL DEFAULT 0.00 COMMENT '掌握度 0-100',
    practice_count    INT UNSIGNED    NOT NULL DEFAULT 0 COMMENT '练习次数',
    correct_count     INT UNSIGNED    NOT NULL DEFAULT 0 COMMENT '答对次数',
    wrong_count       INT UNSIGNED    NOT NULL DEFAULT 0 COMMENT '答错次数',
    last_practiced_at DATETIME        DEFAULT NULL COMMENT '最近练习时间',
    updated_at        TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (user_id, kp_id),
    KEY idx_mastery_user_score (user_id, mastery_score),
    KEY idx_mastery_kp (kp_id),
    CONSTRAINT fk_mastery_user FOREIGN KEY (user_id) REFERENCES users (user_id)          ON DELETE CASCADE,
    CONSTRAINT fk_mastery_kp   FOREIGN KEY (kp_id)   REFERENCES knowledge_points (kp_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='知识点掌握度';

-- ==================== 12. 复习计划（计划头） ====================
CREATE TABLE IF NOT EXISTS study_plans (
    id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    user_id      VARCHAR(64)     NOT NULL COMMENT '用户ID',
    title        VARCHAR(200)    NOT NULL COMMENT '计划名称，如 "OS 强化 4 周计划"',
    stage        VARCHAR(20)     DEFAULT NULL COMMENT '对应阶段：foundation/enhance/sprint',
    goal         TEXT            DEFAULT NULL COMMENT '计划目标描述',
    start_date   DATE            NOT NULL COMMENT '开始日期',
    end_date     DATE            NOT NULL COMMENT '结束日期',
    status       VARCHAR(20)     NOT NULL DEFAULT 'active' COMMENT '状态：active/completed/abandoned',
    generated_by VARCHAR(20)     NOT NULL DEFAULT 'agent' COMMENT '生成方：agent / user',
    created_at   TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at   TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    KEY idx_plans_user_status (user_id, status),
    CONSTRAINT fk_plans_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='复习计划';

-- ==================== 13. 计划任务（每日任务明细） ====================
CREATE TABLE IF NOT EXISTS plan_tasks (
    id                    BIGINT UNSIGNED   NOT NULL AUTO_INCREMENT COMMENT '主键',
    plan_id               BIGINT UNSIGNED   NOT NULL COMMENT '所属计划',
    user_id               VARCHAR(64)       NOT NULL COMMENT '用户ID（冗余，便于查"今日任务"）',
    task_date             DATE              NOT NULL COMMENT '任务日期',
    subject               VARCHAR(10)       DEFAULT NULL COMMENT '科目：ds/co/os/cn/cross',
    kp_id                 VARCHAR(100)      DEFAULT NULL COMMENT '关联知识点 kp_id（可空）',
    task_type             VARCHAR(20)       NOT NULL COMMENT '类型：learn(学新)/practice(刷题)/review_wrong(复习错题)/mock(模考)',
    title                 VARCHAR(200)      NOT NULL COMMENT '任务标题',
    description           TEXT              DEFAULT NULL COMMENT '任务说明',
    target_minutes        SMALLINT UNSIGNED DEFAULT NULL COMMENT '计划时长（分钟）',
    actual_minutes        SMALLINT UNSIGNED DEFAULT NULL COMMENT '实际时长（分钟）',
    target_question_count SMALLINT UNSIGNED DEFAULT NULL COMMENT '目标题量',
    status                VARCHAR(20)       NOT NULL DEFAULT 'pending' COMMENT '状态：pending/done/skipped',
    sort_order            INT               NOT NULL DEFAULT 0 COMMENT '当日排序',
    completed_at          DATETIME          DEFAULT NULL COMMENT '完成时间',
    created_at            TIMESTAMP         NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at            TIMESTAMP         NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    KEY idx_tasks_user_date (user_id, task_date, status),
    KEY idx_tasks_plan (plan_id, task_date),
    KEY idx_tasks_kp (kp_id),
    CONSTRAINT fk_tasks_plan FOREIGN KEY (plan_id) REFERENCES study_plans (id)       ON DELETE CASCADE,
    CONSTRAINT fk_tasks_user FOREIGN KEY (user_id) REFERENCES users (user_id)        ON DELETE CASCADE,
    CONSTRAINT fk_tasks_kp   FOREIGN KEY (kp_id)   REFERENCES knowledge_points (kp_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='计划任务';

