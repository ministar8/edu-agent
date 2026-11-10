# Docker 部署与运行

面向「把服务跑起来 + 让别人也能跑起来」这一最小目标。深度架构说明见 `ARCHITECTURE.md`。

## 组成

| 文件 | 作用 |
|---|---|
| `docker/Dockerfile.service` | 后端镜像（FastAPI + Agent + RAG） |
| `compose.yaml` | **只编排 `agent_service`**：端口、env、volume、健康检查、开发热同步 |
| `scripts/tei_deploy.ps1` | **TEI 唯一部署入口**（`tei-embedding` + `tei-rerank`，见下文 TEI 节） |
| `.dockerignore` | 构建上下文裁剪（排除 `.venv` / `chroma_db` / `*.db` / `tests` 等） |

## 快速开始

前置：本机已装 Docker Desktop / Docker Engine，且**守护进程已在运行**。

```bash
docker compose up --build        # 构建并前台启动
docker compose up --build -d     # 后台启动
docker compose logs -f           # 跟踪日志
docker compose down              # 停止并移除容器
```

启动后访问 `http://127.0.0.1:8000/`（静态前端由 FastAPI 一并提供）。

## 镜像构建要点

Dockerfile 的关键选择及理由：

```dockerfile
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.10.7 /uv /uvx /bin/   # uv 版本钉死，可复现
ENV UV_PROJECT_ENVIRONMENT=/usr/local \                   # 装进系统 Python，不另建 venv
    UV_COMPILE_BYTECODE=1                                 # 预编译 .pyc，冷启动更快
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev        # 只用锁文件，且不装 dev 组
COPY src/ ./src/                                          # 只拷运行所需
COPY static/ ./static/
COPY knowledge/ ./knowledge/
CMD ["python", "src/run_service.py"]
```

三点值得注意：

1. **`--frozen`**：严格按 `uv.lock` 安装，构建结果可复现；lock 与 pyproject 不一致时直接失败。
2. **`--no-dev`**：`dev` 依赖组（pytest / ruff / pyrefly / pre-commit）不进镜像，减小体积。
3. **依赖先于源码 COPY**：改代码不会让依赖层缓存失效，重建更快。

## 数据与卷挂载

`compose.yaml` 挂载两项，**不打进镜像**：

| 挂载 | 说明 |
|---|---|
| `./knowledge:/app/knowledge` | 408 知识库语料（改了不用重建镜像） |
| `./chroma_db:/app/chroma_db` | ChromaDB 向量库（运行时产物，且体积大） |

`.dockerignore` 里排除 `chroma_db` / `*.db` **与** compose 挂载它们并不矛盾：
前者是「不烤进镜像层」，后者是「运行时挂载」。数据不该固化进镜像。

SQLite 库（`data/sqlite/` 下的 `edu_agent.db` / `checkpoints.db` / `store.db`）默认在容器内生成。
**若希望持久化，需自行加 volume 挂载**，否则 `docker compose down` 后会话与用户数据会丢失。

## 环境变量

`compose.yaml` 用 `env_file: .env` 注入配置。首次运行前：

```bash
cp .env.example .env     # 必填：DASHSCOPE_API_KEY 或 DEEPSEEK_API_KEY、JWT_SECRET
```

★ 容器内访问宿主机上的 TEI（embedding / reranker）时，**`localhost` 不可用**——
容器内的 localhost 指向容器自身。需改为：

- Docker Desktop（Windows/macOS）：`host.docker.internal`
- Linux：宿主机网桥 IP，或让容器使用 `network_mode: host`

即 `.env` 里的 `EMBEDDING_API_BASE` / `RERANK_LOCAL_URL` 要相应调整。这是容器化最常见的踩坑点。

## 健康检查

compose 已配置，探针打 `/health`：

```yaml
healthcheck:
  test: ["CMD", "python", "-c",
         "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"]
  interval: 30s
  timeout: 5s
  retries: 3
  start_period: 20s
```

用 `docker compose ps` 查看健康状态。

> 注意：`/health` **永远返回 200**（该端点同时供 Docker healthcheck 使用），
> 依赖状态放在响应体的 `status` 字段里。所以 `docker compose ps` 显示 healthy
> **只代表服务进程活着**，不代表 TEI / ChromaDB / SQLite 可用 —— 排查时看 body 的
> `dependencies`，其中 `sqlite` 一项会分别报告账号 / 会话 / 记忆三个库。

## TEI（Embedding + Reranker）

TEI **不在 `compose.yaml`** 里 —— 它是独立外部依赖，与 `agent_service` 分开管。
**唯一部署入口**是 `scripts/tei_deploy.ps1`；日常启停用 `docker start/stop`，**不要**反复 `docker run` 重建。

### 部署

```powershell
.\scripts\tei_deploy.ps1     # 首次创建 / 日常启动 + 就绪巡检
.\scripts\tei_deploy.ps1 -Stop
```

现网容器口径（与脚本一致，改脚本前先对齐这里）：

| 容器 | 端口 | 模型 | 启动参数要点 |
|---|---|---|---|
| `tei-embedding` | **11435→80** | `BAAI/bge-m3` | `--model-id /data/bge-m3`，挂载本地权重目录 |
| `tei-rerank` | **11436→80** | `BAAI/bge-reranker-v2-m3` | `--model-id /data/bge-reranker-v2-m3 --dtype float16 --max-batch-tokens 2048` |

- 镜像：`ghcr.io/huggingface/text-embeddings-inference:89-1.9`，`--gpus all`。
- 本地权重：`D:\model\Embedding` → `/data/bge-m3`，`D:\model\Reranker` → `/data/bge-reranker-v2-m3`（可用脚本参数覆盖）；无本地目录时回退 HuggingFace 模型 ID。
- 容器名是 **`tei-rerank`**，不是 `tei-reranker`。`restart=unless-stopped`。
- 端口必须与 `.env` 的 `EMBEDDING_API_BASE` / `RERANK_LOCAL_URL` 一致（默认 `http://localhost:11435` / `http://localhost:11436`）。

**健康检查**（2026-11-10 起由 `tei_deploy.ps1` 写入）：

| 参数 | 值 | 说明 |
|---|---|---|
| `--health-cmd` | `curl -fsS -m 4 http://localhost:80/health` | 容器内自带 curl |
| `--health-interval` | 30s | 探测间隔 |
| `--health-retries` | 3 | 连续 3 次失败才判 unhealthy |
| `--health-start-period` | 180s | 模型加载期，期间失败不计入 retries |

存在的理由：`restart=unless-stopped` **只在进程退出时**重启。进程卡死（CUDA 死锁、
队列打满、backend 崩了但 HTTP 层还在）时容器仍是 `Up`，服务却不可用——2026-11-06
出现过这种状态。有 healthcheck 后 `docker ps` 会显示 `unhealthy`，可据此告警。

```powershell
docker ps --filter "name=tei" --format "{{.Names}}\t{{.Status}}"   # 看 healthy/unhealthy
docker inspect tei-embedding --format '{{json .State.Health}}'      # 看最近几次探测结果
```

启动后模型加载约 **30~60s**。**`/health` 返回 200 ≠ 模型已就绪**，以 `scripts/ops/tei_ready.py` 为准。

```powershell
PYTHONPATH=src uv run python scripts/ops/tei_ready.py
```

### 端点契约（**探活时不要凭记忆写 curl**）

两个端口都在 `.env` 里配置，且**它们的请求体 schema 并不相同**：

| 端口（`.env` 键） | 路由 | 请求体 | 响应 |
|---|---|---|---|
| `EMBEDDING_API_BASE`（11435） | `/embed` | **TEI 原生** `{"inputs": "文本"}` | TEI 原生 |
| `EMBEDDING_API_BASE`（11435） | **`/embeddings`**、`/v1/embeddings` | **OpenAI 兼容** `{"model": ..., "input": ["文本"]}` | `data[0].embedding` |
| `RERANK_LOCAL_URL`（11436） | `/rerank` | **TEI 原生** `{"query": ..., "texts": [...], "top_n": n}` | `[{"index","score"}]` |
| 两端 | `/health` | — | 200 |

★ **同一个 11435 端口上同时挂着 TEI 原生与 OpenAI 兼容两套路由**，
所以「TEI 用 `inputs` 还是 `input`」**取决于打的是哪条路由**：

- 打 `/embed` 用 `{"inputs": ...}`；
- 打 `/embeddings` 用 `{"input": ...}` —— 用 `{"inputs": ...}` 会得到 **422**。

**项目代码固定用哪套**（改动前先读这几处）：

| 调用方 | 打的路由 | 请求体 |
|---|---|---|
| `infra/embeddings.py`（`_embed_single` / `_embed_batch` / 异步版） | `{EMBEDDING_API_BASE}/embeddings` | `{"model": self.model, "input": [文本]}` |
| `rag/retrieval/reranker.py`（`rerank()`） | `{RERANK_LOCAL_URL}/rerank` | `{"query", "texts", "top_n"}` |
| `service/health.py` | `{EMBEDDING_API_BASE}/health`、`{RERANK_LOCAL_URL}/health` | — |

> ⚠️ **422 不是「服务没起来」。** 2026-09-27 踩过一次：手写 curl 用 TEI 原生格式
> 打 `/embeddings` 得到 422，误判为服务故障；而同一时刻 `/rerank` 返回 200。
> **判据应看代码怎么发，而不是凭记忆。**
>
> **探活的正确姿势是复用代码路径**，不要手写 curl：
>
> ```bash
> PYTHONPATH=src .venv/Scripts/python.exe -c "
> from infra.embeddings import get_embeddings
> print(len(get_embeddings().embed_query('探活')))"
> ```
>
> ★ **这件事已有现成脚本**：`scripts/ops/tei_ready.py`（TEI 就绪巡检）——
>   它**复用项目自己的 `infra.embeddings` / `rag.retrieval.reranker`** 发最小请求，**同时覆盖两个端点**
>   （两个端点的请求体 schema 不同，见上文）。用法：
>   `PYTHONPATH=src .venv/Scripts/python.exe scripts/ops/tei_ready.py`
>   ⇒ **不要**另外手写 curl、也不要再写一个探活脚本 —— 那会造出第二份写法，迟早漂移。

## 开发热同步

```bash
docker compose watch        # 源码改动 → 同步进容器 → 自动重启
```

`compose.yaml` 的 `develop.watch` 逐包列出 `src/` 下的目录。
★ **新增包必须同步补进该列表**，否则改动不会同步、热重载形同虚设
（`2026-09-23` 就补过遗漏的 `src/prompts/`——它是运行期依赖，漏了会导致提示词改动不生效）。

## 常见问题

| 现象 | 排查方向 |
|---|---|
| `failed to connect to the docker API ... dockerDesktopLinuxEngine` | Docker 守护进程未运行。`docker --version` 只报客户端版本，不代表守护进程在跑；用 `docker ps` 或 `tasklist \| grep -i docker` 确认 |
| 构建时找不到依赖 | `uv.lock` 与 `pyproject.toml` 不一致。本地先跑 `uv lock` 再构建 |
| 容器起但检索报错 | 先跑 `scripts/ops/tei_ready.py`；容器是否在跑（`tei-embedding` / `tei-rerank`）、地址是否需 `host.docker.internal`，见「TEI」与「环境变量」 |
| 改了代码没生效 | 未用 `compose watch`，或该包不在 `develop.watch` 列表内 |
| 数据丢失 | SQLite 库未挂载 volume，`down` 后随之删除 |

## 与其他运行方式的关系

| 方式 | 命令 | 适用 |
|---|---|---|
| 本地裸跑 | `uv run python src/run_service.py` | 开发调试最快（见 README 快速开始） |
| Docker Compose | `docker compose up --build` | 演示 / 交付 / 换环境复现 |
| LangGraph Studio | `langgraph dev` | 调试 agent 图结构 |

三者共用同一份 `src/` 与配置口径，差异只在运行环境。
