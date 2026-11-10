# docs/ 索引

**先读哪个**：

- 动知识库 → `KB_MASTER_DESIGN.md`（总册）
- 写论文 / 快速定位代码 → `ARCHITECTURE_RETRIEVAL.md` + `ARCHITECTURE.md`
- 改图 State / 编排 → `EDU_AGENT_STATE_DESIGN.md`
- 部署 → `DOCKER.md`（容器）/ `deploy.md`（云服务器）
- 答辩提问 / 职责边界 → `RAG_BOUNDARY_MAP.md`

---

## 现行文档

| 文件 | 作用 | 何时读 |
|------|------|--------|
| `ARCHITECTURE.md` | 系统总体设计（分层、调用链、6 步主路径 / 9 阶段检索编排、评测体系） | 理解系统结构、写论文第 3 章 |
| `ARCHITECTURE_RETRIEVAL.md` | 检索架构总览（as-built）+ 术语表 + 模块索引 + 已知局限 | 读检索代码前 |
| `KB_MASTER_DESIGN.md` | 知识库总册（L1/KP/L2/L3 + 边 + gap + ID + 现状） | 动知识库/入库前 |
| `KB_CORPUS_SOURCES_CO.md` | 计组语料补充：外部来源清单、许可核实、下载目录与清洗契约（试点第 1 科） | 补语料 / 写清洗脚本前 |
| `RAG_DIAGNOSIS_BANK_DESIGN.md` | RAG 诊断题库设计：故障分层、六层归因、反馈闭环（复用 probe_tracing） | 设计题库 / 诊断检索失败前 |
| `RAG_STAGE_DIAGNOSIS.md` | RAG 阶段归因：可执行口径、七级失败标签、当前 50 题漏斗与瓶颈结论 | 定位「召回 / 融合 / 重排 / 出包」哪一层丢了目标 |
| `RETRIEVAL_FREEZE.md` | 检索链路冻结基线 v1：参数清单、指标、变更纪律、数据约束 | 调生成效果前 / 改检索参数前 |
| `KB_CORPUS_SOURCES_DS_OS_CN.md` | 三科语料补充：薄弱 KP 清单、公开来源、词条映射与交接约定 | 补 ds/os/cn 语料前 |
| `KB_QUALITY_ASSESSMENT.md` | 四科语料质量评估：覆盖/深度/结构/规范/重复/自检索六维，含四个真问题与改进优先级 | 决定下一步补什么之前 |
| `RAG_BOUNDARY_MAP.md` | RAG 边界地图（停靠点 / 数据真源 / 技术债台账 + 答辩三十秒版本） | 答辩提问 / 判断职责归属 |
| `EDU_AGENT_STATE_DESIGN.md` | 图 State 设计方案 v5.1（三张 Schema / 字段流转 / 任务生命周期与幂等 / 并发边界） | 改 `agents/orchestration/state.py` 前 |
| `INFRA_MIGRATION_PLAN.md` | 基础设施抽离迁移记录（`infra/` 包由来、Batch A–E，**已完成**） | 判断 `infra` / `core` 边界归属时 |
| `DOCKER.md` | 容器部署、健康检查、TEI 端点契约 | 起容器 / 探活 TEI 前 |
| `deploy.md` | 云服务器部署手册（Nginx + TLS + 阿里云 embedding API） | 上生产 / 换部署环境时 |

> 历史设计文档（`RETRIEVAL_LAYER_DESIGN.md` / `RETRIEVAL_POLICY.md` / `RETRIEVAL_PLAN.md` /
> `RETRIEVAL_ROADMAP.md` / `RERANK_SWITCH_ANALYSIS.md` / `EFFECT_PLAN.md` / `EXPERIMENTS.md` /
> `KP_SKELETON.md`）**已不在本仓库**；代码注释中的同名引用仅作历史线索，不要按路径查找。

---

## 本地运行检查（本仓无 CI）

> CI 与 pre-commit 已于 **2026-11-06**（`ed6bf3b`）移除；以下检查全部**本地手动执行**。
> 当前 `tests/` 共 **379** 例（memory 94 + document_processing 101 + 其他 184），`uv run pytest -q` 全通过。

| 检查项 | 命令 | 说明 |
|--------|------|------|
| 依赖安装 | `uv sync` | 创建 `.venv` 并安装依赖 |
| 代码风格 | `uv run ruff check src/` | Lint（含 S110、C90） |
| 代码格式 | `uv run ruff format --check src/` | 格式检查（不改文件） |
| 类型检查 | `uv run pyrefly check` | 类型检查（须 0 错误） |
| 单元测试 | `uv run pytest -q` | 379 例；纯本地 I/O，无网络无密钥 |
| 启动服务 | `uv run python src/run_service.py` | http://127.0.0.1:8000 |
| 知识库构建 | `uv run python -m rag.ingest` | learning_paths 增量入库 |
| E2E 演示 | `.venv/Scripts/python.exe scripts/ops/e2e_chat_demo.py --skip-tei` | 注册→登录→问答→历史 |

> Windows 下运行带 emoji 的脚本请设置 `PYTHONIOENCODING=utf-8`，否则打印 `✅` 会因 GBK 崩溃。
