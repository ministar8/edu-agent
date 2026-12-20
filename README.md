# EDU-Agent · 408 考研智能教学辅导多 Agent 系统

基于 **LangGraph v1.0 + FastAPI + RAG** 的 408 考研辅导系统，支持知识问答、智能出题与答案批改。
工程骨架对齐 [agent-service-toolkit](https://github.com/JoshuaC215/agent-service-toolkit)。

## 架构

```text
用户提问 → teaching_graph（工作记忆 → 消息窗口裁剪）
              └─ supervisor（create_supervisor 路由）
                    ├─ knowledge_agent   知识讲解（RAG 检索）
                    ├─ question_agent    出题（结构化真源 + 对话修饰）
                    └─ grading_agent     批改（结构化打分 + 对话修饰）

RAG 检索主路径（6 步）:
  ① 查询理解（归一/分类/策略/分解）
  ② 多路召回（语义 + BM25 + 元数据 + 同义词）
  ③ RRF 加权融合
  ④ 去重/阈值 → Reranker → HyDE → 窗口扩展
  ⑤ 出包（finalize + release） ⑥ 语义缓存/验证
```

**存储**：ChromaDB（向量 + 语义缓存）｜SQLite 运行库在 `data/sqlite/`：用户 `edu_agent.db`、会话 `checkpoints.db`、长期记忆 `store.db`

**流式**：`/stream` 输出 token + message 双流，并支持 custom 事件。

## 技术栈

| 层级 | 技术 |
|------|------|
| 前端 | 纯静态 HTML + CSS + JavaScript（无框架无构建） |
| 后端 | FastAPI + Uvicorn + Pydantic v2 |
| Agent | LangChain 1.x `create_agent` + LangGraph `create_supervisor` + 运行时模型覆盖中间件 |
| RAG | ChromaDB + bge-m3(TEI) + BM25 + RRF + bge-reranker-v2-m3(TEI) + HyDE + 语义缓存 |
| 记忆 | 短期 checkpointer + 消息窗口；长期 Store（画像 / episodes / weak_topics / 向量检索） |
| 评测 | ① **`task_eval`**（论文效果章 · 5 任务 × demo case）② RAGAS Layer-1（faithfulness / context_precision / context_recall / answer_relevancy）③ 检索质量门禁（`retrieval_gate` / `probe_gate`） |
| LLM | DashScope / DeepSeek（OpenAI 兼容接口） |
| 依赖管理 | uv + pyproject.toml |
| 质量 | ruff + pyrefly + 检索质量门禁（按路由比基线；本地手动执行） |

## 项目结构

```text
edu-agent/
├── pyproject.toml        # uv 依赖 + ruff/pyrefly/pytest 配置
├── langgraph.json        # LangGraph Studio 入口（teaching_graph）
├── compose.yaml          # Docker 部署（Dockerfile 见 docker/）
├── src/
│   ├── agents/           # 多 Agent：registry + orchestration/ + specialists/ + runtime/
│   ├── rag/              # 检索流水线（retriever / fusion / reranker / hyde / cache / ingest）
│   ├── core/             # Settings + LLM 工厂（get_model / get_llm）
│   ├── prompts/          # 系统提示词与模板（import 期校验 + PROMPT_SET_VERSION）
│   ├── schema/           # 协议/领域模型（questions / grading / evidence / auth …）
│   ├── memory/           # 短期窗口 + 长期 Store 业务封装
│   ├── evaluation/       # 评测（三套独立尺子）：task_eval（效果章）/ ragas（RAGAS）/ gates（检索门禁）
│   │                     #      + diagnostics（遥测报表、逐层追踪）
│   ├── db/               # SQLAlchemy User 表
│   ├── service/          # FastAPI（service / auth / threads / errors / health）
│   ├── document_processing/  # 离线文档清洗（ingest 使用，不参与运行时问答；原 tools/）
│   └── run_service.py    # 服务入口
├── static/               # 静态前端（login.html / index.html / app.js / api.js / auth.js / theme.js / style.css）
├── evals/                # 数据集（datasets/）+ 门禁基线（baselines/：6 份检索路由 + probe + policy）
├── data/                 # 运行时指标输出（gitignore）
├── knowledge/            # 408 知识库（四科讲义 + 题库 + 学习路线）
├── docker/               # Dockerfile.service
├── scripts/              # 运维/诊断/实验脚本，按域分子包（ops · mem · gates · exp · lib · ingest · datasets）
├── tests/                # 单测（379 例：memory 94 + document_processing 101 + 其他 184；本地手动跑 pytest）
└── docs/                 # 工程文档（ARCHITECTURE / ARCHITECTURE_RETRIEVAL / KB_MASTER_DESIGN / DOCKER 等）
```

### 评测与门禁入口

| 入口 | 用途 |
|---|---|
| `PYTHONPATH=src uv run python -m evaluation.task_eval` | **任务级评测（论文效果章）**：5 任务 × demo case；子命令 `run / sanity / calibrate / rejudge / reprobe / backfill`（见 `CLAUDE.md`「常用命令」） |
| `PYTHONPATH=src uv run python -m evaluation.ragas.cli` | RAGAS 组件指标（faithfulness / context_precision / context_recall / answer_relevancy） |
| `PYTHONPATH=src uv run python -m evaluation.gates.retrieval_gate` | 检索质量门禁：**九项指标**对基线（含章级 `kp_hit@k` / `kp_mrr`），**每条路由各一份基线** |
| `PYTHONPATH=src uv run python -m evaluation.gates.probe_gate` | 探针门禁（小节级）：目标 chunk 在**哪一层**丢失（对 `probe_baseline.json`） |
| `scripts/tei_deploy.ps1` | 本机 TEI 容器部署（embedding + reranker） |

> 检索门的真实口径按 `(embedding, rerank)` 组合区分：默认（假 embedding / 重排 `off`）、
> `GATE_RERANK_MODE=on`（假重排）、`GATE_RERANK_MODE=disabled`（**要求重排但部署关掉**
> —— 生产 `RERANK_ENABLED=false` 的实际口径）、`GATE_USE_REAL_EMBEDDING=1`（真实 TEI，
> **只有这条能回答语义质量问题**）。未登记的组合与跨口径比对都会被拒绝（退出码 2）。
> `GATE_USE_RERANK=1` 是 `GATE_RERANK_MODE=on` 的兼容别名。细节见 `docs/ARCHITECTURE.md`。

## 快速开始

### 1. 安装依赖

```bash
uv sync                       # 创建 .venv 并安装依赖
uv sync --group eval          # 可选：RAGAS 评测依赖
```

### 2. 配置

```bash
cp .env.example .env          # 必填：DASHSCOPE_API_KEY 或 DEEPSEEK_API_KEY、JWT_SECRET
```

### 3. 启动外部服务（Embedding / Reranker）

```powershell
.\scripts\tei_deploy.ps1    # 创建/启动 tei-embedding + tei-rerank，并做就绪巡检
```

- 容器名：`tei-embedding`（**11435**）+ `tei-rerank`（**11436**）；日常用 `docker start tei-embedding tei-rerank`。
- 校验用 `PYTHONPATH=src uv run python scripts/ops/tei_ready.py`（走项目调用路径；`/health` 200 ≠ 模型就绪）。
- 端口、镜像、启动参数与端点契约的**唯一说明**见 **[docs/DOCKER.md](docs/DOCKER.md)**「TEI」一节。

### 4. 构建知识库

```bash
uv run python -m rag.ingest            # learning_paths 增量（其余层已迁到 ingest_layers）
uv run python -m rag.ingest --rebuild  # 只重建 learning_paths，不是全量

# 全量重建（四科 + exams + code + learning_paths）：先备份/删除 chroma_db，再按序跑六层
PYTHONPATH=src uv run python -c "from rag.ingest_layers import basic,advanced,exams,exam_practice,code,learning_paths,_shared; kp=_shared.load_kp_ids(); basic.ingest(kp); advanced.ingest(kp); exams.ingest_all(kp); exam_practice.ingest(kp); code.ingest_all(kp); learning_paths.ingest()"
```

> 需 `PYTHONPATH=src` 或在 `src/` 目录下运行。

### 5. 启动服务

```bash
uv run python src/run_service.py       # http://127.0.0.1:8000
```

浏览器访问 `http://127.0.0.1:8000/`（静态前端由 FastAPI 提供服务）。

### 6. E2E 聊天演示（工程表「跑通」）

```bash
# 服务已在 8000 时：完整预检（含 TEI embedding）
.venv/Scripts/python.exe scripts/ops/e2e_chat_demo.py

# TEI 未就绪 / 只验 HTTP+SSE+Agent 图：
.venv/Scripts/python.exe scripts/ops/e2e_chat_demo.py --skip-tei

# 服务未起时自动拉起：
.venv/Scripts/python.exe scripts/ops/e2e_chat_demo.py --start-service --skip-tei
```

覆盖：注册登录 → `POST /api/stream` 三场景（讲解 / 出题 / 批改）→ 有终答回复 → `/api/history`。  
退出码 0 = PASS。**只求跑通，不求效果数字**（效果用 `task_eval`）。

## API

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/auth/register` `/login` `/logout` | 注册 / 登录（JWT）/ 退出 |
| GET | `/api/auth/me` | 当前用户 |
| GET | `/api/info` | 可用 agent 与模型（**需登录**） |
| POST | `/api/invoke` 或 `/api/{agent_id}/invoke` | 单次问答（非流式） |
| POST | `/api/stream` 或 `/api/{agent_id}/stream` | 流式问答（SSE：token + message） |
| POST | `/api/history` 或 `/api/{agent_id}/history` | 会话历史 |
| GET | `/api/threads` 或 `/api/{agent_id}/threads` | 会话线程列表 |
| GET | `/health` | 健康检查（外部依赖状态） |

请求体可选 `model`：形如 `dashscope:qwen3.8-max` / `deepseek:deepseek-v4-flash`，经运行时中间件生效。

## RAGAS 评测

```bash
uv sync --group eval
# 需 TEI embedding + 知识库 + LLM 配置
PYTHONPATH=src uv run python -m evaluation.ragas.cli --dataset evals/datasets/golden/sample_408.jsonl --limit 40
# ↑ 路径已按实仓校正：旧写法 evals/sample_408.jsonl 不存在，真实黄金集 = evals/datasets/golden/sample_408.jsonl（cli.py 的 --dataset 默认值）
```

报告输出到 `evals/results/generation/ragas/`（`ragas_<tag>.json`；`raw.jsonl` / `metrics.json` / `summary.md` 由 `scripts/ops/ragas_report.py` 派生，见 `evals/results/README.md`）。

## 代码质量

```bash
uv run ruff check src/ tests/  # Lint
uv run ruff format src/ tests/ # 格式化
uv run pyrefly check           # 类型检查（须 0 错误）
uv run pytest -q               # 单测（379 例；纯本地 I/O，无网络无密钥）
```

> 说明：`tests/` 共 **379 例全部通过**（memory 94 + document_processing 101 + 其他 184）。
> **代码覆盖率仍未恢复**，也没有覆盖率门槛。
> ★ **本仓无 CI**：CI 与 pre-commit 已于 **2026-11-06**（`ed6bf3b`）移除，
> 上述检查全部**本地手动执行**；`task_eval` 与 Memory Gate 更需要本机手动重跑
> （要真密钥、按 token 计费、模型输出有随机性）。
> ★ 论文效果章的数字没有自动兜底：改动批改链 / Memory 写链 / 评测器后请手动复跑
> （Windows 上带 `PYTHONIOENCODING=utf-8`，否则打印 ✅ 会因 GBK 崩在 `print`）。

## Docker

```bash
docker compose up --build      # 构建并启动 agent_service（http://127.0.0.1:8000）
```

镜像用 `uv sync --frozen --no-dev` 安装依赖，只 COPY `src/` `static/` `knowledge/`。
`chroma_db` 与 SQLite 库通过 volume 挂载，不打进镜像。

开发热同步：`docker compose watch`。

> 完整说明（构建要点、卷挂载、容器访问宿主 TEI 的地址问题、常见问题排查）见
> **[docs/DOCKER.md](docs/DOCKER.md)**。

## LangGraph Studio

```bash
langgraph dev                  # 打开 Studio 调试 agent 图（teaching_graph）
```

---

## 新版 Agent 模块（`src/agent/` · A2A + MCP + MySQL `edu`）

原有 `src/agents/`、`src/service/`、`src/memory/`、`src/db/` 已替换为位于 `src/agent/` 的 **A2A + MCP + Planning/ReAct** 考研 408 辅导架构（RAG 仍位于 `src/rag/`，待后续接入）：

- **主控与入口**：`src/agent/api_server.py`（`8080`）、`src/agent/chat_service.py`、`src/agent/main_prompts.py`、`src/agent/memory.py`、`src/agent/config.py`
- **A2A 子代理**（`src/agent/a2a_server/`）：`concept_server.py`（`5005`）、`problem_server.py`（`5006`）、`coach_server.py`（`5007`）
- **MCP 工具服务**（`src/agent/mcp_server/`）：`mcp_problem_server.py`（`8001`，含 IEEE 754/补码/CIDR/Cache 确定性计算与题库批改）、`mcp_concept_server.py`（`8002`）、`mcp_coach_server.py`（`8003`，含错题 SM-2/掌握度/复习计划）
- **数据库建表**：`sql/create_edu_tables.sql`（MySQL 8.0 `edu` 库，13 张表，已对齐 `knowledge/knowledge_points/*.jsonl` 的 `kp_id` 与真题 `YYYY-QN`）
- **前端**：`static/index.html`（Markdown + KaTeX + 代码高亮 + 多会话 + 考生画像）

### 启动新版 Agent

```bash
# 1. 在 MySQL 中执行 sql/create_edu_tables.sql，并在 .env 配置 MYSQL_* 与 DASHSCOPE_API_KEY
# 2. 依次启动 3 个 MCP 服务
python src/agent/mcp_server/mcp_problem_server.py
python src/agent/mcp_server/mcp_concept_server.py
python src/agent/mcp_server/mcp_coach_server.py

# 3. 依次启动 3 个 A2A 子代理
python src/agent/a2a_server/concept_server.py
python src/agent/a2a_server/problem_server.py
python src/agent/a2a_server/coach_server.py

# 4. 启动 FastAPI 入口并访问 http://127.0.0.1:8080
python src/agent/api_server.py
```

### 运行 Agent 单元测试

```bash
python -m unittest tests.test_edu_tools -v
```
