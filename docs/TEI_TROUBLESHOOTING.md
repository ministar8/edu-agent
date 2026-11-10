# TEI 服务故障诊断记录

> 日期：2026-11-10｜现象：`localhost:11435` 间歇性返回 `502` / 连接失败（`000`），
> 重启容器后恢复。本文记录排查过程与结论。

---

## 1. 结论

**今天的"崩溃"不是 TEI 崩溃。** 服务进程一直在运行，是**请求没有到达容器**。

历史上（11-06）确实发生过一次真实故障，但性质不同：**Candle backend 启动时内存不足**。

两个问题独立，需要分开处理：

| 问题 | 时间 | 性质 | 证据 |
|---|---|---|---|
| A. 请求到不了 | 2026-11-10 | 传输层（Docker Desktop 端口转发） | 容器无日志、容器内 200 |
| B. backend 启动失败 | 2026-11-06 | 资源层（WSL2 内存不足） | 333 条 `Cannot allocate memory` |

---

## 2. 问题 A：请求到不了（2026-11-10）

### 2.1 证据

| 检查项 | 结果 | 含义 |
|---|---|---|
| `docker ps` | `Up`，6 天未重启 | 进程存活 |
| `RestartCount` | **0** | 从未异常退出（否则会被 `unless-stopped` 自动重启并计数） |
| `OOMKilled` | **false** | 未被内核 OOM killer 杀掉 |
| 崩溃时段（02:00–02:33 UTC）日志 | **0 条** | TEI 根本没收到请求 |
| `docker exec ... curl localhost:80/health` | **200** | 容器内服务正常 |
| 连续 90 次请求（60 health + 30 embedding） | **100% 200** | 当前传输层稳定 |

**推理链**：宿主机访问失败 → 但容器内健康 → 且容器无任何请求日志 → 故障点在宿主与容器之间的**端口转发层**，不在服务本身。

### 2.2 可能的两个位置

1. **Docker Desktop 端口转发（`com.docker.backend` / vpnkit）**：Windows 上 `localhost:port` 由 Docker 的转发进程代理，高并发或 WSL2 内存压力下可能短暂失效。
2. **系统代理**：环境变量 `HTTP_PROXY=http://127.0.0.1:53781` 存在，且**未设置 `NO_PROXY`**。若 httpx 的 `trust_env=True` 生效，`localhost` 请求会被送进代理。

第 2 点实测**不成立**：带代理、禁用代理、显式指定代理三种方式访问 `11435` 均返回 200，代理当前能正常转发本地请求。但**缺少 `NO_PROXY` 仍是隐患**——代理一旦重启或规则变化，本地请求就会断。

### 2.3 为什么"重启容器"能恢复

`docker restart` 会重建端口映射，等于重置了转发层。这与"TEI 崩溃后恢复"的表现一致，容易误判。

---

## 3. 问题 B：backend 启动时内存不足（2026-11-06）

### 3.1 证据

```text
2026-11-06T03:22:45Z ERROR text_embeddings_backend: Could not start Candle backend:
    Could not start backend: Cannot allocate memory (os error 12)
...（03:22–03:29 共 333 条，约每 13 秒重试一次）
```

`Could not **start**` 说明是 backend 进程启动阶段申请内存失败，TEI 反复重试了 7 分钟。

### 3.2 资源现状

| 项 | 值 |
|---|---|
| 宿主机物理内存 | 16 GB（可用 4.1 GB） |
| 已提交内存 / 上限 | 21.6 GB / 33.5 GB（已依赖页面文件） |
| WSL2 VM 内存上限 | **7.76 GB** |
| `tei-embedding` 实际占用 | 1.45 GB |
| `tei-rerank` 实际占用 | 1.42 GB |
| GPU 显存 | 8,188 MB（已用 3,842，剩余 4,115） |
| 容器内存限制 | **无限制**（`Memory=0`） |

两个模型稳态占用 2.87 GB，占 WSL2 上限的 37%。但**启动瞬间**要同时加载权重、初始化 CUDA 上下文，峰值远高于稳态；叠加宿主机只剩 4.1 GB 可用物理内存，就容易触发 `os error 12`。

**结论**：不是显存问题（剩余 4.1 GB），是 **WSL2 主机内存（7.76 GB）偏紧**。

---

## 4. 两个次要问题

### 4.1 模型名不匹配（每个请求都告警）

```text
WARN: The provided `model=BAAI/bge-m3` has not been found,
      the `model` parameter should be provided either empty or with `model=/data/bge-m3`
```

- 服务端：`--model-id /data/bge-m3`
- 客户端：`.env` 的 `EMBEDDING_MODEL=BAAI/bge-m3`

功能上会 fallback 到默认模型，不影响结果，但**每个请求都做一次名字比对并写日志**，高并发下是额外开销。

**修复**：`.env` 改为 `EMBEDDING_MODEL=/data/bge-m3`，或留空让客户端不传 `model`。

### 4.2 排队时间远大于计算时间

从日志统计：`queue_time` 常见 200–340 ms，而 `inference_time` 只有 10–12 ms。

**含义**：TEI 单次推理很快，瓶颈在**并发排队**。批量入库（465 chunk）和门禁（1,482 题 × 多路召回）时会瞬间打出大量请求，队列积压。

这也是"连续跑几条真实 embedding 门禁就容易失败"的原因——不是模型慢，是队列满。

---

## 5. 建议

### 5.1 立即做（零风险）——**已执行，2026-11-10**

| 动作 | 位置 | 状态 |
|---|---|---|
| 补 `NO_PROXY` | `.env` + `settings.py` 字段与导出 | **已完成** |
| 修 model 名 | `.env` / `.env.example` / `settings.py` 默认值 / `embeddings.py` 字段默认值 | **已完成** |
| 加健康检查 | `scripts/tei_deploy.ps1` 的 `--health-*` 参数 | **已完成** |

**`NO_PROXY` 的关键点**：`pydantic-settings` 读 dotenv **不会写回 `os.environ`**，
而 httpx 的 `trust_env=True` 只读 `os.environ`。所以光在 `.env` 里写 `NO_PROXY` 是**无效**的，
必须在 `settings.py` 导入期显式导出（与 `METRICS_SAMPLE_EVERY`、`LANGCHAIN_*` 同一手法）：

```python
# src/core/settings.py 模块底部
if settings.NO_PROXY:
    os.environ["NO_PROXY"] = settings.NO_PROXY
    os.environ["no_proxy"] = settings.NO_PROXY   # 部分库只认小写
```

**验证结果**

| 检查 | 结果 |
|---|---|
| `settings.EMBEDDING_MODEL` | `/data/bge-m3` |
| `os.environ["NO_PROXY"]` / `["no_proxy"]` | `localhost,127.0.0.1,::1` |
| 项目级批量 embedding（3 条） | 1024 维正常，TEI 日志**仅 Success，无 WARN** |
| 对照实验：传旧名 `BAAI/bge-m3` | 触发 WARN（证明因果成立） |
| 对照实验：传新名 `/data/bge-m3` | 无 WARN |
| `ruff check` / `format` | 通过 |
| 相关单测 | 17 passed |

> **注意**：`ragas_eval.py` 会把 `EMBEDDING_MODEL` 写进评测报告的 `embedding_model` 字段。
> 2026-11-10 之后的新报告记为 `/data/bge-m3`，与历史报告的 `BAAI/bge-m3` 字面不同，
> 对比历史实验时不要误判为换了模型。

### 5.1.1 健康检查（2026-11-10 加入）

**为什么必须加**：`restart=unless-stopped` 只在**进程退出**时重启。进程卡死
（CUDA 死锁、队列打满、backend 崩了但 HTTP 层还在）时容器仍是 `Up`，服务却不可用。
2026-11-06 那次就属于这种状态——容器没退，但推理不可用。

**加在哪**：`scripts/tei_deploy.ps1`（项目约定的唯一部署入口，见 `docs/DOCKER.md`），
不是 compose——避免出现第二套容器管理方式。

```powershell
'--health-cmd', 'curl -fsS -m 4 http://localhost:80/health',
'--health-interval', '30s',
'--health-timeout', '5s',
'--health-retries', '3',
'--health-start-period', '180s'
```

`start-period=180s` 是关键：模型加载要 40–60s，期间 `/health` 连不上，若不设或设得太短，
容器会在正常启动过程中被判 `unhealthy`。

**验证**（2026-11-10）

| 场景 | 操作 | 结果 |
|---|---|---|
| 正常启动 | 脚本重建容器 | 启动初期 2 次 `exit=7`（模型加载中），就绪后转 **healthy** |
| 模拟卡死 | `docker pause tei-embedding`，等 100s | 状态转为 **unhealthy**（能检测到不可用） |
| 恢复 | `docker unpause`，等 40s | 自动回到 **healthy**，端口 200 |
| 幂等 | 重复跑脚本 | `[skip] already running`，不重建 |

**同时修正的漂移**：脚本默认值与现网容器已不一致，本次对齐——

| 项 | 原值 | 现值 |
|---|---|---|
| 镜像 | `...:89-1.7` | `...:89-1.9` |
| embedding 权重路径 | `D:\models\Embedding\bge-m3` | `D:\model\Embedding` |
| rerank 权重路径 | `D:\models\Reranker\bge-reranker-v2-m3` | `D:\model\Reranker` |

> 若脚本报「禁止运行脚本」，用进程级临时放开：
> `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force`（只影响当前会话）。

### 5.2 资源层（治本）

**扩大 WSL2 内存**：在 `C:\Users\<用户>\.wslconfig` 写入

```ini
[wsl2]
memory=12GB
swap=4GB
```

然后 `wsl --shutdown` 重启 Docker Desktop。宿主机 16 GB，给 WSL2 12 GB 留 4 GB 给 Windows，比默认 7.76 GB 宽裕。

**或**给容器加内存限制并留余量（避免两个容器争抢）：

```bash
docker update --memory 3g --memory-swap 4g tei-embedding
```

### 5.3 并发控制（治排队）

批量入库/跑门禁时，控制 embedding 并发（如分批 32 条 + 间隔），避免队列打满。项目侧可在 `_batch_size()` 里加自适应退避。

### 5.4 监控

记录 `queue_time / total_time` 的比值，超过 0.8 说明队列压力大，应降并发。TEI 日志已含这两个字段，可解析后落指标。

---

## 6. 一句话

**TEI 没有崩，是请求没送到；历史上唯一一次真崩是 WSL2 内存不够导致 backend 启动失败。**
把 WSL2 内存从 7.76 GB 提到 12 GB、补 `NO_PROXY`、修 model 名，这三个动作能覆盖目前所有已观测现象。

---

## 7. 排查注意事项（踩过的坑）

**`docker logs --since` 按本地时区解析，而日志时间戳是 UTC。**

排查时用 `--since 2026-11-10T02:50:00` 统计，得到 1,117 条 WARN、1,149 次请求的假象——
实际是把 `02:50` 当成 UTC+8 的凌晨 02:50（即前一天 18:50 UTC），窗口被拉长到 8 小时。

**正确用法**：用相对时间（`--since 2m`）或带时区后缀（`--since 2026-11-10T02:50:00Z`）。
判断窗口是否合理，先看同窗口的 `Success` 条数是否与预期请求数吻合。

**另一个判据**：`docker logs` 显示 0 条请求 + 容器内 `curl` 返回 200 = 故障在传输层，不在服务。
这一步能把排查范围从"模型/显存/代码"直接缩到"端口转发/代理"。
