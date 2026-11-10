# RAG 诊断题库设计（Diagnosis Question Bank）

> 状态：**设计稿**｜2026-11-09
> 定位：模拟真实用户问法走知识问答链路，把失败**归因到具体层**，并形成
> 「记录 → 归因 → 动作 → 回归」闭环。
> 关系：`retrieval_gate` / `probe_gate` / `task_eval` 回答「是否达标」；
> 本设计回答「**为什么不达标、卡在哪一层**」。不替代前三者。

---

## 0. 结论先行

1. **不新建诊断引擎**：项目已有 `probe_tracing.DROP_REASONS` 的七级归因
   （`not_recalled < section_dedup < rrf_threshold < rerank_topn < rel_threshold < window_expand < survived`），
   本设计只补「题库」与「归因聚合」两块。
2. **题库按故障类型组织，不按知识点组织**：同一知识点配多种问法（标准 / 口语 / 错别字 / 跨章），
   才能把「查询理解」与「召回」分开测。
3. **归因分六层**：查询理解 → 召回 → 融合 → 重排 → 出包 → 生成。前五层复用现有快照，
   第六层（生成是否用了证据）需要新增一个轻量判定。
4. **闭环的输入是真实记录**：`episodes` / `weak_topics` / 会话历史里的失败问法，反哺进题库。

---

## 1. 现有能力盘点（复用清单）

| 能力 | 入口 | 已解决 | 缺口 |
|---|---|---|---|
| 七级丢弃归因 | `evaluation/probe_tracing.py` | 目标 chunk 在哪层消失 | 探针按 KP 设计，不是用户问法 |
| 候选追踪 CLI | `evaluation/diagnostics/candidate_trace.py` | 逐层快照 + 人类可读报告 | 无聚合，无「按故障类型」视角 |
| 探针门禁 | `evaluation/gates/probe_gate.py` | 与基线比较、退 1 级告警 | 探针仅 5 条，覆盖面窄 |
| 任务级探针 | `task_eval/retrieval_probe.py` | kp_hit / category_hit / exam_hit | 只看结果，不看中间层 |
| 弱项记录 | `memory/weak_topics.py` | 按批改结果累计薄弱点 | 未反哺题库 |
| 阶段追踪 | `diagnostics/stage_trace.py` | 阶段入参/返回值一致性 | 面向重构，不面向问答质量 |

**结论**：归因引擎已有，缺的是「题库 schema」「故障分类」「聚合报告」「反哺机制」。

---

## 2. 题库设计

### 2.1 分层：按故障类型

| 层 | 题型 | 考察的故障 | 主要归因信号 |
|---|---|---|---|
| L0 单点召回 | 「Cache 的映射方式有哪些」 | 目标 chunk 能否进池 | `not_recalled` |
| L1 同义/口语 | 「缓存里数据怎么放」 | 查询理解、同义词扩展 | `not_recalled` |
| L2 跨章综合 | 「Cache 和虚拟内存什么关系」 | 多路召回与融合 | `rrf_threshold` |
| L3 易混概念 | 「写回和写直达的区别」 | 重排区分度 | `rerank_topn` / `rel_threshold` |
| L4 边界/拒答 | 「408 考量子计算吗」 | 阈值与拒答策略 | `rel_threshold` / `empty_result` |
| L5 代码类 | 「用 C 实现 LRU」 | code 集合路由 | `code_co` 召回 |
| L6 真题类 | 「进程状态考过哪些题」 | exams 路由与 top-up | `exam_hit` |

### 2.2 Schema（JSONL，一行一题）

```json
{
  "id": "co-cache-001",
  "subject": "co",
  "task_mode": "learn",
  "query": "缓存里数据到底是怎么放的？",
  "canonical_query": "Cache 的映射方式有哪些",
  "expected_kp": ["co.storage.cache_mapping"],
  "expected_source": "knowledge/basic/computer_organization/09_storage_details.md",
  "expected_section": "三种映射方式的结构差异",
  "expected_answer_points": ["直接映射", "全相联", "组相联", "冲突率", "比较次数"],
  "fault_class": "paraphrase",
  "difficulty": 2,
  "gold_status": "draft"
}
```

字段约束：

| 字段 | 用途 | 约束 |
|---|---|---|
| `query` | 真实问法（口语、可含错别字） | 必填，不得出现「考点/真题」等考试词 |
| `canonical_query` | 标准问法，作对照 | 与 `query` 成对，用于测「问法差异」 |
| `expected_source` + `expected_section` | 目标 chunk 定位 | 必须能在现有语料中精确命中，否则归因失真 |
| `expected_kp` | 知识点命中 | 必须是 `knowledge_points/*.jsonl` 的合法 id |
| `expected_answer_points` | 生成层判定 | 3–6 个要点，用于 `answer_grounded` |
| `fault_class` | 预期故障类型 | `paraphrase` / `cross_chapter` / `confusable` / `boundary` / `code` / `exam` |
| `gold_status` | 冻结状态 | `draft` 不进回归，`frozen` 才进 |

### 2.3 题量与分布

- 计组先行 **50 题**：L0 15 / L1 10 / L2 8 / L3 8 / L4 4 / L5 3 / L6 2。
- 四科扩齐 **200 题**，每科 50 题同分布。
- 每题必须**成对**：`query`（口语）+ `canonical_query`（标准），否则无法区分「问法问题」与「语料问题」。

### 2.4 与现有探针的关系

现有 `retrieval_probes.jsonl` 是**单点 chunk 探针**（一条 query 对一个 chunk），保留作为
`probe_gate` 的回归输入；本题库是**多问法、多故障类**的扩展，两者共用同一套归因引擎。

---

## 3. 诊断链路（六层归因）

| 层 | 观测点 | 失败信号 | 归因标签 | 典型修复 |
|---|---|---|---|---|
| ① 查询理解 | 分类 / 分解 / 同义词 | 分类错、子查询缺失、同义词未扩展 | `query_misclass` | 改规则、补同义词表 |
| ② 召回 | 语义 / BM25 / 元数据 / 扩展 | 目标 chunk 不在召回池 | `not_recalled` | 补语料、加别名、改切分 |
| ③ 融合 | RRF / 同 section 去重 / 阈值 | 被去重或 RRF 阈值裁掉 | `section_dedup` / `rrf_threshold` | 调 `max_per_section`、阈值 |
| ④ 重排 | rerank `top_n` / 相对阈值 | 被 top_n 截断或相对阈值筛掉 | `rerank_topn` / `rel_threshold` | 调 top_n、相对阈值 |
| ⑤ 出包 | 窗口扩展 / 策略裁剪 | 窗口合并后丢失 | `window_expand` | 查窗口与合并逻辑 |
| ⑥ 生成 | LLM 是否引用证据 | 证据在包内但答案未覆盖要点 | `answer_ungrounded` | 调 prompt、上下文预算、温度 |

前五层直接复用 `probe_tracing` 的 `StageSnapshot.rank` 与 `dropped_by`；第六层新增一个
轻量判定：用 `expected_answer_points` 与最终答案做要点覆盖（规则匹配或小模型），
不引入新的大模型评测。

### 3.1 判定优先级

```text
not_recalled → 召回问题（先补语料，不要调参）
section_dedup / rrf_threshold → 融合问题（调去重与阈值）
rerank_topn / rel_threshold → 重排问题（调 top_n 与相对阈值）
window_expand → 出包问题（查窗口）
answer_ungrounded → 生成问题（调 prompt）
```

**纪律**：上一层没通，不调下一层。召回不到时调 rerank 阈值，只会得到「更稳定地召回不到」。

---

## 4. 反馈闭环

### 4.1 单题记录

```json
{
  "case_id": "co-cache-001",
  "dropped_by": "rrf_threshold",
  "target_rank_by_stage": {"recall": 3, "section_dedup": 3, "rrf_threshold": null},
  "kp_hit": true,
  "answer_grounded": false,
  "missing_points": ["比较次数"],
  "latency_ms": 812
}
```

### 4.2 归因聚合

按 `fault_class × dropped_by` 做交叉表，输出「最大失败簇」：

```text
paraphrase      not_recalled      7/10   ← 同义词/语料问题
cross_chapter   rrf_threshold     4/8    ← 融合阈值问题
confusable      rerank_topn       3/8    ← 重排截断
```

### 4.3 动作表

| 最大簇 | 动作 | 验证 |
|---|---|---|
| `paraphrase × not_recalled` | 补同义词表 / 补口语化语料 | 该簇 `not_recalled` 下降 |
| `cross_chapter × rrf_threshold` | 调 RRF 权重 / 阈值 | `kp_mrr` 不退化 |
| `confusable × rerank_topn` | 调 `top_n` 或换 reranker | 该簇 `survived` 上升 |
| `boundary × rel_threshold` | 调相对阈值 | `empty_result_rate` 不升 |
| `answer_ungrounded` | 调 prompt / 预算 | 要点覆盖率上升 |

### 4.4 回归

改完必须三方对照：

```bash
python -m evaluation.diagnostics.candidate_trace   # 归因层
python -m evaluation.gates.probe_gate              # 小节级存活
python -m evaluation.gates.retrieval_gate          # 九项指标
```

任一退化即回滚，不允许「归因改善但门禁变红」。

---

## 5. 真实用户记录反哺

### 5.1 数据源

| 来源 | 字段 | 用途 |
|---|---|---|
| `episodes`（长期记忆） | 用户 query、批改结果、薄弱点 | 抽取真实问法与失败模式 |
| `weak_topics` | 薄弱 KP 列表 | 生成针对性题目 |
| 会话历史（`checkpoints.db`） | 多轮问法、追问 | 补「口语化」「追问」题型 |

### 5.2 反哺流程

```text
线上失败（批改错 / 用户追问 / 要点缺失）
  → 人工确认是否「检索导致」
  → 抽成题库条目（fault_class=real_world）
  → 进 draft，跑一轮归因
  → 确认可复现后 frozen，进回归
```

### 5.3 隐私边界

真实问法入题库前必须脱敏：去掉用户名、会话 id、任何可识别信息；只保留 query 文本与知识点。

---

## 6. 实施计划

| 阶段 | 内容 | 产出 | 验收 |
|---|---|---|---|
| P1 | 计组 50 题（含 25 对 canonical） | `evals/datasets/question_bank/co.jsonl` | 每题 `expected_source/section` 能在语料中精确命中 |
| P2 | 归因聚合脚本 | `scripts/evals/diagnose_bank.py` | 输出 `fault_class × dropped_by` 交叉表 |
| P3 | 修复最大失败簇（1–2 个） | 代码/语料改动 | 该簇指标改善，三方门禁不退化 |
| P4 | 扩三科 + 接入 probe_gate | 200 题 + 基线 | 四科交叉表稳定 |

### P1 的验收脚本

```bash
# 校验题库自身：目标 chunk 是否真的存在
PYTHONPATH=src python -m evaluation.diagnostics.candidate_trace \
  --probe evals/datasets/question_bank/co.jsonl --limit 50
```

---

## 7. 风险与边界

1. **标注成本**：`expected_source/section` 必须精确，否则归因指向错误层。建议先用现有
   `retrieval_probes.jsonl` 的 5 条做模板，逐条人工核对。
2. **`chapter_of_source` 别名盲区**：新增文件（如 `09_storage_details.md`）不在
   `_CHAPTER_ALIASES` 里，章级指标会「看不见」它。题库上线前应先补别名映射，否则
   `kp_*` 指标与归因结论会互相矛盾。
3. **生成层需要 LLM**：`answer_ungrounded` 若要跑真实生成，会产生 token 成本。
   建议 P1–P3 只测前五层（零 LLM），生成层单独开关。
4. **不能替代门禁**：题库是「诊断」，门禁是「红线」。诊断通过不等于门禁通过。

---

## 8. 与已有设计的关系

- `docs/RETRIEVAL_PLAN.md` §3⑦（已归档）：提出「探针门禁」，本设计是其**题库化扩展**；
- `probe_gate`：继续负责「小节级存活回归」；
- 本设计新增：**多问法题库**、**故障分类**、**归因聚合**、**真实记录反哺**。

---

## 附录 A：快照粒度改造（2026-11-09 已完成）

### 改造前

`StageSnapshot` 只有 `count / rank / top`，其中 `top` 是前 **3** 条的 `source::section` 字符串，
且 `_extract()` 把召回阶段的 `(doc, score)` 中的 **score 丢弃**。后果：目标被挤掉时，
只能知道「哪层丢」，不知道「被谁挤掉、差多少分」。

### 改造后

| 字段 | 内容 | 用途 |
|---|---|---|
| `top_detail` | 前 **10** 条：`rank / chunk_id / source / section / score` | 竞争者分析 |
| `target_score` | 目标在该阶段的原始分数 | 判断阈值边界 |
| `top`（保留） | 前 3 条字符串 | 向后兼容 |

`_extract()` 改为保留 `(Document, score)`；`_doc_score()` 依次取
`rerank_score → score → rrf_score → similarity`。

### 报告端

`candidate_trace` 现在会打印：

```text
重排top_n截断后           6 条 | 目标 缺失 ✗
⇒ dropped_by = rerank_topn
★ 「重排top_n截断后」前 6 条（目标不在其中）：
    #1  0.9004  advanced/operating_system/01_process_sync.md :: [经典同步问题]
    #2  0.7928  advanced/operating_system/01_process_sync.md :: [信号量 PV 填空]
    #3  0.2953  basic/operating_system/02_process.md :: [管程与经典同步问题]
```

可直接看出「目标被同文件的两条高分内容挤出 top_n」，而不是只知道"在重排层丢了"。

### 验证

- `ruff check` / `format`：通过；
- 相关单测：6 passed；
- `probe_gate`（真实 embedding + rerank）：**通过**，`dropped_by` 与基线一致；
- `candidate_trace --limit 2`：`#4 survived`、`#18 rerank_topn`，明细与分数正常输出。

### 仍未覆盖

- **rerank 截断前的完整打分列表**：当前 `rerank_topn` 快照是截断后的结果，
  截断前的候选可用上一阶段 `rrf_threshold` 快照近似，但看不到"每条候选的 rerank 分"。
  要补需要改 `rerank()` 内部记录，风险高于收益，暂缓。
- **聚合表与参数实验器**：见 §4.2 / §6 的 P2、P3，尚未实现。

---

## 附录 B：线上检索埋点（2026-11-09 已完成）

### 位置

`src/agents/runtime/tools/_search.py::retrieve_payload()`——所有检索类工具
（`knowledge_search` / `text_search` / `search_standard_answer` / `search_question_templates`）
的唯一出口。检索成功后调用 `_record_retrieval_snapshot()`。

### 写入

复用 `infra.metrics.emit`，落到 `data/metrics/rag_metrics.jsonl`（与现有指标同流）：

```json
{"event": "retrieval_snapshot", "stage": "retrieval", "status": "ok",
 "duration_ms": 7038.085,
 "tags": {"thread_id": "...", "task_mode": "", "query": "Cache 的映射方式有哪些",
          "top1_source": "knowledge/basic/computer_organization/09_storage_details.md",
          "top1_section": "[三种映射方式的结构差异]", "verification": "pass"},
 "values": {"evidence_count": 5, "top1_score": 0.9942,
            "kp_ids": ["co.storage.cache", "co.storage.cache_mapping"], "source_count": 4}}
```

### 字段

| 字段 | 含义 | 用途 |
|---|---|---|
| `thread_id` | 会话 id（`thread_id_from_config(None)` 回落 LangGraph 上下文） | 与 `episodes` 关联 |
| `status` | `ok` / `empty` / `error` | 区分"没召回"与"检索失败" |
| `evidence_count` | 证据条数 | 判断是否"包太薄" |
| `top1_score` | 首条证据分数 | 判断阈值边界 |
| `top1_source` / `top1_section` | 首条来源与小节 | 判断"召回到了什么" |
| `kp_ids` | 证据覆盖的知识点 | 与 `expected_kp` 对比 |
| `verification` | 证据校验 verdict | pass / warn / fail |

### 设计约束

- **不写正文**：只记来源、小节、分数、KP，避免把用户问答内容落进指标流；
- **不阻断主流程**：整个函数体包在 `try/except` 里，失败只打 debug 日志；
- **不采样**：`retrieval_snapshot` 不在采样率表里，默认全量写入。

### 已知限制

1. `task_mode` 目前记录的是**工具传入参数**，不是 classifier 的实际分类结果；
   直接调用（无 task_mode）时为空。要补需从 `bundle` 里回传 plan。
2. 直接调用 `retrieve_payload`（无 LangGraph 上下文）时 `thread_id` 为空，
   线上经 Agent 调用会由 `get_config()` 回落到真实会话 id。
3. `dropped_by` **不在线上埋点内**——它需要跑完整阶段快照，成本高；
   线上只记"结果级"信号，`dropped_by` 由离线 `candidate_trace` 复现。

### 下一步

离线复现脚本：按 `thread_id` 把 `retrieval_snapshot` 与 `episodes`（`score < 60`
或 `error_analysis` 非空）join，筛出失败样本，用其 `query` 跑 `candidate_trace`
拿到 `dropped_by` 与 top-10 竞争者。
