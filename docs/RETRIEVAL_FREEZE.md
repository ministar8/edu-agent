# 检索链路冻结基线 v1

> 冻结日期：**2026-11-09**
> 目的：把检索链路固定为常量，后续只调整**生成层**（提示词、上下文组织、答案格式），
> 避免"调回答效果"时误改检索参数，导致无法归因。
> 状态：**生效中**。改任一参数都必须升版本（v2、v3…）并留指标对比。

---

## 1. 冻结范围

| 属于「链路」（冻结） | 不属于「链路」（可调） |
|---|---|
| 召回路由与集合分配 | `knowledge/` 语料内容 |
| RRF 融合权重与阈值 | 提示词（`src/prompts/`） |
| 同 section 去重上限 | 模型选择与温度 |
| 重排 `top_n` 与相对阈值 | 上下文拼装顺序（在预算内） |
| HyDE 触发条件 | 答案格式与长度 |
| 出包策略、层保底、top-up 主题门 | 前端展示 |

**判据**：改动后 `retrieval_gate` 的九项指标若发生变化，说明动到了链路；若不变，属于生成层。

---

## 2. 参数清单（v1）

### 2.1 配置项（`src/core/settings.py`，可经 `.env` 覆盖）

| 参数 | 值 | 作用 |
|---|---:|---|
| `RERANK_ENABLED` | `True` | 是否启用重排 |
| `RERANK_MIN_SCORE` | `0.3` | 重排分数下限 |
| `RERANK_ABSOLUTE_MIN_SCORE` | `0.15` | 重排绝对分数下限 |
| `HYDE_ENABLED` | `True` | 是否启用 HyDE 兜底 |
| `HYDE_MIN_DOCS` | `2` | 证据少于此数触发 HyDE |
| `HYDE_RERANK_SCORE_THRESHOLD` | `0.25` | HyDE 触发分数阈值 |
| `HYDE_MAX_CHARS` | `500` | HyDE 生成文本上限 |
| `RETRIEVAL_SCORE_THRESHOLD` | `0.06` | RRF 融合分阈值 |
| `RERANK_EXPAND_FACTOR` | `5` | 重排候选池倍数（`coarse_k`） |
| `RRF_BASELINE_WEIGHT` | `1.5` | RRF 权重校准基准 |
| `BM25_CANDIDATE_FACTOR` | `3` | BM25 候选池 = k × 3 |
| `BM25_CANDIDATE_FLOOR` | `0` | BM25 候选池下限 |
| `SEMANTIC_CACHE_ENABLED` | `False` | 语义缓存（关闭以保证可复现） |
| `CONTEXT_TOKEN_BUDGET` | `6000` | 上下文 token 预算 |

### 2.2 代码常量

| 参数 | 值 | 位置 |
|---|---|---|
| `max_per_section` | `2` | `rag/retrieval/pipeline/_stages.py` |
| 动态 `rrf_k` | 随路由数变化（13 路由 → 36） | `rag/retrieval/pipeline/_helpers.py` |
| `top_n` | `min(top_k, len(documents))` | `rag/retrieval/reranker.py` |
| `_LAYER_FLOOR` | `{"verify": {"exams": 1}}` | `rag/retrieval/evidence_policy.py` |
| `_passes_topup_gate` | `rel ≥ 0.15` 且 `score ≥ 0.5`（仅 L3 放宽） | `rag/retrieval/layer_recall.py` |

### 2.3 索引基线

| 项 | 值 |
|---|---|
| 索引 chunk 总数 | **2,315** |
| `computer_organization` | 227 |
| `data_structure` | 190 |
| `operating_system` | 173 |
| `computer_network` | 171 |
| `code_co` | 16 |
| `code_cn` | 6 |
| 基线文件 | `evals/baselines/retrieval_baseline*.json`（六份，`indexed_chunks=2315`） |

> **新增语料的文件名必须落在 `_CHAPTER_ALIASES` 里**，否则该文件所有 chunk 在门禁的
> `kp_*` 指标中"匿名"——占 top-k 名额却不计命中，`kp_hit` 与 `kp_mrr` 会一起掉。
> 见 §7.7。

> 2026-11-09 P1 语料补充（5 处小节追加同义表述）后，chunk **总数不变**——
> 是既有 chunk 的内容更新，不是新增。但增量入库会留下旧 hash 的残留 chunk，
> 已按 `chunk_id` 清理（`computer_organization` 195 → 190，重复 0）。

---

## 3. 冻结时的指标（v1）

| 口径 | `kp_mrr` | `kp_hit@k` |
|---|---:|---:|
| fake / off | 0.7699 | 0.9487 |
| fake / on | 0.7425 | 0.8654 |
| fake / disabled | 0.7380 | 0.9295 |
| real / off | 0.7778 | 0.9423 |
| real / disabled | 0.7620 | 0.9038 |
| real / on | 0.8339 | 0.9359 |

任务级检索探针（`task_eval run --no-agent`）：QA `kp=0.933`、`cat=1.000`；
verify `exam@5=15/15`。

---

## 4. 变更纪律

1. **调生成层时不得改检索参数**：prompt / 上下文顺序 / 答案格式的改动，不应改变上述任何一项。
2. **确需改链路时**：
   - 先跑 `retrieval_gate` 六口径 + `probe_gate`，记录改动前指标；
   - 改动后重跑，任一指标退化即回滚；
   - 通过后重录基线，并在此文件新增「v2」小节（日期、改了什么、指标对比、原因）。
3. **不允许"顺手调一下阈值"**：阈值与提示词同时改，无法归因，等于两个变量一起动。

---

## 5. 复现命令

```bash
# 六口径检索门禁
PYTHONPATH=src uv run python -m evaluation.gates.retrieval_gate
GATE_RERANK_MODE=on PYTHONPATH=src uv run python -m evaluation.gates.retrieval_gate
GATE_RERANK_MODE=disabled PYTHONPATH=src uv run python -m evaluation.gates.retrieval_gate
GATE_USE_REAL_EMBEDDING=1 PYTHONPATH=src uv run python -m evaluation.gates.retrieval_gate
GATE_USE_REAL_EMBEDDING=1 GATE_RERANK_MODE=disabled PYTHONPATH=src uv run python -m evaluation.gates.retrieval_gate
GATE_USE_REAL_EMBEDDING=1 GATE_USE_REAL_RERANK=1 GATE_RERANK_MODE=on \
  PYTHONPATH=src uv run python -m evaluation.gates.retrieval_gate

# 小节级探针
GATE_USE_REAL_EMBEDDING=1 GATE_RERANK_MODE=on GATE_USE_REAL_RERANK=1 \
  PYTHONPATH=src uv run python -m evaluation.gates.probe_gate

# 任务级检索探针（零 LLM）
PYTHONPATH=src uv run python -m evaluation.task_eval run --no-agent
```

---

## 6. 当前数据约束（重要）

冻结后要"根据用户问答调整回答效果"，需要**真实问答记录**。现状：

| 数据源 | 现状 | 可用于调效果吗 |
|---|---|---|
| `retrieval_snapshot`（线上埋点） | 仅 1 条测试记录 | 否，样本为 0 |
| `episodes` | 只有 `grade` / `question` / `chat_topic`，**无知识问答** | 否 |
| `qa_cases.jsonl` | 15 条 demo case | 可作替身 |
| 题库（设计稿，未生成） | 0 条 | 待建 |

**结论**：目前没有真实用户问答数据。要启动"根据问答调效果"，需先二选一：

- **方案 A（快）**：用 `qa_cases.jsonl` 15 条 + 待建的计组 50 题，跑一轮采集，作为基线；
- **方案 B（真）**：等线上积累 `retrieval_snapshot` 与知识问答 `episodes`，再启动。

在数据到位前，任何"调 prompt"都只能靠主观判断，无法量化。

---

## 7. 2026-11-10 更新：端到端链路已恢复

`task_eval run`（不带 `--no-agent`）此前因 `scripts/lib/agent_behavior_smoke.py` 在
`3e20b01 "clean"` 被整包删除，全线报 `No module named 'lib'`；历史所有 task_eval
数字其实都来自 `--no-agent` 检索探针。该 harness 已恢复，回归锁见
`tests/test_evaluation/test_agent_behavior_smoke.py`。

**本冻结不受影响**：§3 六口径指标全部来自纯检索链，与 agent 无关，无需重录基线。

但 §6 的「无法量化生成侧」需要修正：现在可直接跑带 agent 的 `task_eval run`，拿到
真实 `reply` / `tool_calls` / 机械判据（Memory 四率、Verify 行为层三判据等）。
`--no-judge` 时 Final Quality 仍为 n/a —— judge 是独立的 LLM 评分，需单独开启。

首次端到端跑通（`--limit 5 --no-judge`，25 条）即暴露两个此前完全看不见的问题：

| 现象 | 实际原因 | 归属 |
|---|---|---|
| Grade `gen_ok=0.000` | 产品输出 `score: 100 / feedback: ...`，而 `_runner_support._GRADE_FIELD_RE` 只认「得分\|评分\|分数\|反馈\|评语\|扣分」 | 评测判据与输出格式口径错位 |
| Generate 主指标 `0.000` | `gen_structure` 0/5，多项判据 `missing_premise` | 生成侧质量 / 判据严格度 |

二者都在**生成侧**，不触及检索链，按 §4 纪律单独处置，不得顺手改检索参数。
Memory 侧则已给出可判分母：`memory_recalled=1.000`、`correct-use rate=0.800`
（正样本 3 条全部前置条件成立）、`memory_traceable=1.000`。

---

## 7. 优化实验记录

### 7.1 P0：放宽同 section 去重（已回滚）

- 改动：`max_per_section` 其余档 2 → 3；
- 结果：50 题失败 10 → 9（救回 1），但 boundary 误召回 2 → 4；
- 判定：**净收益为负，已回滚**；
- 原因：`section_dedup` 簇的目标排在召回池第 10–54 位，属召回问题，放宽去重救不了。

### 7.2 P1：语料补同义表述（已生效）

- 改动：5 处小节追加口语化同义表述（`09_storage_details` / `02_representation` /
  `07_io` / `11_bus_details` / `advanced/09_storage_virtual`）；
- 结果：50 题失败 10 → 9；`L1-003` 召回排名 **11 → 3**；`L1-008` 从 `section_dedup` → `survived`；
- 副作用：`L1-006` 从 `section_dedup`（rank 6）退化为 `not_recalled`（候选池变化）；
- 门禁：`fake/off` 0.7831 不变；`real/off` 0.8116 → **0.8149**；
- 判定：**小幅正向，保留**。

### 7.3 P2：域外检测（已生效）

- 改动：`rag/retrieval/api.py` 新增 `is_out_of_scope()` + 域外主题词表；
  命中则清空证据包，下游按 `status=empty` 回「知识库无相关内容」；
- **为什么不用分数阈值**：实测 4 道边界题中，GPU 题 `best_rel=0.600`、
  RISC-V 题 `top_score=0.545`，均高于部分正常题；而正常题「同步/异步场景」
  只有 `0.015` —— 任何分数阈值都会误杀后者。词表是目前唯一零误伤的信号；
- 结果：boundary **4/4 正确拒答**，正常题 **0 误伤**；
- 门禁：`fake/off` 0.7831 不变；`real/off` 0.8116（基线 0.8149，容差内）；
- 边界：词表需维护；只作用于**产品路径**（`retrieve_for_task`），
  测量路径（`aretrieve_evidence_raw`）不受影响，否则门禁看不到真实检索结果。

### 7.4 待验证：P0 + P2 组合

P2 之后 boundary 已不依赖阈值，可以重试 P0（放宽 `max_per_section` 到 3）：

- `L1-003` 已排第 3，放宽到 3 可救回；
- `L1-001` 已从 54 提到 21，仍救不回；
- boundary 由词表硬拒答，不受去重影响。

预期净收益 +1（`L1-003`），且不再伤拒答。需重跑 50 题 + 门禁确认。

### 7.5 三科语料扩充（已生效）

- 改动：补齐 ds / os / cn 的 L2 方法层与 cn 的代码层，共 **21 节 / 21 chunk**：
  - **cn**：`advanced/05_physical_app.md`（6 节，覆盖 7 个仅有 basic 的 KP）
    + `code/代码实现.md`（6 节，代码层从 0 建起）；
  - **os**：`advanced/05_overview_memory.md`（4 节，覆盖 4 个仅有 basic 的 KP）；
  - **ds**：`advanced/08_methods.md`（5 节，KMP / B 树 / 最短路径 / 排序选择 / 哈夫曼）；
- 结果：`parse_fails=0`；索引 2,103 → **2,124**；`trains` 边 +21；
  各集合 `data_structure` 139 / `operating_system` 109 / `computer_network` 132 /
  `code_cn` 6，**重复 chunk 0**；
- 门禁：六份基线重录；`kp_mrr` 降 0.02–0.03（排名稀释），
  `kp_hit@k` 0.9423 → 0.9359（fake）、0.9295 持平（real）；
  `real/off` 与 `real/on` 初次对比均超 0.02 容差，属预期内语料效应；
- 判定：**保留**，基线已更新到 2,124 chunks。

### 7.6 外部笔记直接入库（已回滚，负面实验）

- 做法：把 `CS-Xmind-Note` 的 ds / os / cn 三科 Markdown 用
  `scripts/ingest/normalize_corpus.py` 机械规范化（切节 + 挂 KP + 生成元数据），
  共 **225 节 / 332 chunk** 直接入库；
- 结果：**灾难性退化**——`kp_hit@k` 0.9423 → **0.8205**（−0.1218），
  `kp_mrr` 0.7687 → **0.5697**（−0.1990）；
- 根因：① 内容与现有讲义高度重叠（同源教材笔记），332 个重复 chunk 抢占 top-5；
  ② 新文件名 `09_from_notes` 不在 `_CHAPTER_ALIASES`，章级指标"看不见"它们，
  只贡献挤占不计命中；
- 处置：按 `document_id` 删除 332 chunk、清理 122 条边、文件移出 `knowledge/`
  保留在 `data/corpus_raw/co/normalized/`；门禁恢复 0.9423 / 0.7687；
- 教训：**语料不是越多越好**。互补内容降 0.02–0.03，重复内容降 0.12–0.20。

### 7.7 三科薄弱 KP 补充（已生效）

- 目标：把 ds / os / cn 中正文 < 800 字的 **15 个 KP** 补到 ≥ 800 字
  （os 9 个、cn 4 个、ds 2 个）；
- 来源：**在线读取**——OSTEP 五个章节（`vm-beyondphys-policy` / `vm-tlbs` /
  `vm-segmentation` / `vm-freespace` / `file-implementation`，PDF 落盘到
  `data/corpus_raw/os/ostep/`）+ 中文维基八个词条（監視器、轉譯後備緩衝區、
  記憶體分段、IPv4、地址解析协议、文件传输协议、双绞线、光纤、堆栈、链表）；
- 产出：**15 节 / 28 chunk / 40 条 `teaches` 边**，`basic` 解析 `chunks=465`、
  无未知 KP；
- 关键处置：**首版失败并返工**。最初把 15 节写成三个新文件
  （`06_weak_kp_detail.md` / `10_weak_kp_detail.md` / `11_weak_kp_detail.md`），
  门禁立刻退化：`kp_hit@k` 0.9423 → 0.9167、`kp_mrr` 0.7687 → 0.7394。
  原因是文件名 `weak_kp_detail` 不在 `_CHAPTER_ALIASES`，28 个 chunk 匿名占位。
  改为**把各节拆分合并进对应的既有章节文件**（`01_overview` / `02_process` /
  `03_memory` / `04_file` / `02_physical` / `04_network` / `06_application` /
  `02_linear_list` / `03_stack_queue`），文件名不变、章标签正确；
- 结果：索引 2,124 → **2,152**（ds +4 / os +16 / cn +8），**重复 chunk 0**；
  `kp_hit@k` **0.9423 持平**，`kp_mrr` fake/off **0.7687 → 0.7735（升）**，
  real/off **0.7865 → 0.7860（容差内持平）**；六份基线重录到 2152 chunks；
- 判定：**保留**。
- 复用规则（写进 §2.3）：**新增 basic 语料一律合并进已有章节文件**，
  不要新建文件；确需新建时必须同步补 `_CHAPTER_ALIASES`。

### 7.8 os 的 L2 补写 + 学科路由修复（已生效）

**补写**：13 个节覆盖 14 个 P0 KP（内核态/系统调用/分页/分段/虚存/文件分配/
空闲空间/磁盘调度/信号量/经典同步/PV 设值/进程状态/死锁），每节 400–700 字、
四段结构（识别信号 / 方法步骤 / 易错点 / 变式），含数值例子。
os 的 L2 不达标率 **90% → 43%**。

**路由修复**（本次的意外发现，影响面比补语料更大）：

首轮用 10 个具体问题验证，只有 8/10 命中，且两个未命中的 case
**候选池里根本没有 os 的节**（不是排序靠后）：

```text
「32 位地址 4KB 页，页表有多大」      → 只 2 条证据，全是 CO 的
「缺页率 0.1% 时有效访问时间是多少」  → 6 条里 4 条是 CO 的 AMAT / Cache 性能
```

根因：`COLLECTION_KEYWORDS` 把「页表」「虚拟存储器」只归给 `computer_organization`，
`operating_system` 只有「分页 / 分段 / 虚拟内存」。`_infer_subject_collections`
命中 CO 关键词后只返回 `['computer_organization']`，路由直接收窄到计组。

修复：给 `operating_system` 补「页表 / 缺页 / 有效访问时间 / 工作集 / 抖动 / 分区分配」。
两科都命中时返回两科，由排序决定。

| 项 | 修复前 | 修复后 |
|---|---|---|
| 10 个问题命中数 | 8/10 | **10/10** |
| fake/off `kp_hit@k` | 0.9423 | **0.9487** |
| fake/off `kp_mrr` | 0.7740 | **0.7804** |
| real/off `kp_hit@k` | 0.9231 | **0.9295** |
| real/off `kp_mrr` | 0.7726 | **0.7759** |

**指标不降反升**，且纯计组查询未受影响（`cache 的映射方式` 仍只路由到计组）。

**结论**：索引 2,161 → **2,184**（os 132 → 154），六份基线重录到 2184 chunks。

**新的排查顺序**：语料召回异常时，先看「证据条数是否 ≤2 且全为单一学科」——
若是，查 `COLLECTION_KEYWORDS` 词表覆盖，而不是先调融合权重。
词表补词的风险远小于改 RRF。
