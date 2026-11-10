# RAG 链路阶段归因：方法与当前结果

> 面向的问题：模拟用户输入一个提问后，**证据包里为什么没有目标知识**——
> 是召回没找到，还是融合 / 重排 / 阈值 / 出包把它挤掉了。
> 设计原理见 `RAG_DIAGNOSIS_BANK_DESIGN.md` §3；本文是可执行口径与实测结果。

## 1. 口径（先说清不测什么）

`scripts/evals/diagnose_question_bank.py` 用 `probe_tracing.trace_probe` 在
`rag/retrieval/pipeline/_stages.py` 的**同一批阶段函数**上打补丁，逐阶段快照
「目标节是否还在、排第几、原始分多少」。它和产品检索共用代码，但：

- **不经过 agent / LLM**，不生成答案，因此不覆盖第六层 `answer_ungrounded`；
- 不经过线上工具层 `retrieval_snapshot` 埋点（那条只有结果级信号，无丢弃原因）；
- 结论是「目标节为何没进证据包」，不是「答案写得对不对」。生成侧另用
  `task_eval run`（已在 `RETRIEVAL_FREEZE.md` §7 恢复）或 RAGAs 测。

`boundary`（域外拒答）与 `exam`（真题召回）两类走独立判据，不进阶段漏斗。

## 2. 阶段 → 问题归属

| 阶段 | `dropped_by` | 说明 | 优先动作 |
|---|---|---|---|
| ① 召回 | `not_recalled` | 目标 chunk 从未进召回池 | 先查**集合路由 / 学科消歧**，再补语料或别名 |
| ② 融合·节去重 | `section_dedup` | 池里有目标，被同节合并挤掉 | 查 `max_per_section`、同义改写覆盖 |
| ③ 融合·RRF | `rrf_threshold` | 多路融合后分数不够 | 查 RRF 权重 / 融合阈值 |
| ④ 重排 | `rerank_topn` | 重排后没进 top-N | 查 `top_n` 或换 reranker |
| ⑤ 重排·相对阈值 | `rel_threshold` | 分数被相对阈值筛掉 | 查阈值口径，勿顺手放宽 |
| ⑥ 出包 | `window_expand` | 窗口合并后丢失 | 查窗口与合并逻辑 |
| — | `survived` | 一路活到最终证据包 | 无需处理 |

**纪律**（设计稿 §3.1）：上一层没通，不调下一层。召回不到时调 rerank 阈值，
只会「更稳定地召回不到」。任何参数改动后必须三方回归：
`candidate_trace` / `probe_gate` / `retrieval_gate`，门禁退化即回滚。

## 3. 复现命令

```bash
# 只校验题库里的 expected_source / expected_section 是否真实存在（零成本）
PYTHONPATH=src uv run python scripts/evals/diagnose_question_bank.py --validate-only

# 全量采集（约 1.5 分钟，需要 TEI embedding + rerank 两个容器）
PYTHONPATH=src uv run python scripts/evals/diagnose_question_bank.py --subject co \
  --json-out data/tmp/question_bank_current.json

# 调报告格式 / 聚合口径时不必重跑检索
PYTHONPATH=src uv run python scripts/evals/diagnose_question_bank.py --subject co \
  --from-json data/tmp/question_bank_current.json
```

报告默认写到 `data/corpus_raw/<subject>/question_bank_report.md`（该目录不入库）；
`--json-out` 落结构化结果，`--out` 可改报告路径，`--json` 输出纯 JSON 到 stdout
（进度打在 stderr，不污染）。换学科用 `--subject`，题库文件为
`evals/datasets/question_bank/<subject>.jsonl`。

报告含五节：阶段漏斗、`fault_class × 结果` 交叉表、**失败题诊断卡**（最后可见阶段的
目标排名 / 分数 / 当时 top-3 候选、消失于哪一层、跨科混入提示）、瓶颈结论、逐题明细。

## 4. 当前结果（2026-11-10，计组 50 题，索引 2315 chunk）

50 题中 44 题走阶段追踪，6 题走 boundary/exam 独立判据；目标校验失败 0。

| 阶段 | 进入 | 本层丢失 | 通过 | 累计丢失 |
|---|---:|---:|---:|---:|
| ① 召回 | 44 | 2 | 42 | 2 |
| ② 节去重 | 42 | 2 | 40 | 4 |
| ③ RRF 阈值 | 40 | 0 | 40 | 4 |
| ④ 重排截断 | 40 | 1 | 39 | 5 |
| ⑤ 相关阈值 | 39 | 1 | 38 | 6 |
| ⑥ 窗口/出包 | 38 | 0 | 38 | 6 |
| **最终证据包** | 44 | — | **38** | **6** |

对比 11/09 22:52 的旧采集（失败 10 题）：语料扩充 + 修复 155 行 `##标题` 缺空格后，
失败降到 **6 题**。改善来自 `section_dedup` 4→2、`rerank_topn` 2→1、
`rel_threshold` 2→1；`not_recalled` 两题**没有变化**。

### 4.1 关键发现：两道「召回失败」其实是集合路由问题

`co-L3-005`（同步定时和异步定时）与 `co-L3-008`（LRU 和 FIFO 在什么访问序列下差别最大）
的 recall 阶段 top-10 里，分别有 **10 条和 9 条来自 `operating_system`**：
前者召回的是「进程间通信的四种方式」，后者召回的是「Belady 异常」「OPT/FIFO/LRU 判定」。
目标计组 chunk 连进池的机会都没有 ⇒ **补语料无效**，应查 `collections.py`
的学科路由词表（「同步」「LRU/FIFO」这类跨科共用词的消歧）。

对照组排除了「跨科混入本身就是噪声」这一解释：失败题 4/6 含跨科 chunk
（top-10 平均 4.33 条），走通题 15/38（平均 2.11 条）。跨科混入是普遍现象，
但**失败题显著更高**，且两道 `not_recalled` 达到 9–10 条的极端值。

> 这是基于候选池构成的**诊断推断**，尚未改动路由代码验证；按冻结纪律留作下一步 P0。

### 4.2 其余失败簇

- `section_dedup` 2 题（`co-L1-001` 缓存里的数据到底是怎么放的 / `co-L1-003` 小数点位置会变的数怎么表示）：
  目标在 recall 里分别排 20、6，分数 0.0711 / 0.0922，明显低于 top-1 的 0.1941 / 0.0990，
  随后在节去重阶段消失 ⇒ 融合层同节合并，属口语化改写（paraphrase）覆盖问题。
- `rerank_topn` 1 题（`co-L1-009` 程序跑飞了 CPU 怎么知道）：目标在 RRF 后 rank=13，
  重排后 top-3 全是 I/O 主题 ⇒ 查询语义漂移，需查改写/同义词。
- `rel_threshold` 1 题（`co-L3-007`）：目标 rank=8、score=0.2429，top-1 为 0.9948，
  被相对阈值筛掉 ⇒ 阈值口径，勿顺手放宽。

## 5. 已知限制

1. **题库只有计组 50 题**（`gold_status=draft`）。ds / os / cn 三科语料已扩充，但尚无题库，
   `--subject` 只是接口就绪；设计稿规划的 200 题四科覆盖未落地。
2. **第六层生成未采集**：证据进了包但答案没覆盖要点（`answer_ungrounded`）测不到。
   需要把题库 query 喂进 `task_eval run` 并用 `expected_answer_points` 做要点覆盖。
3. `rerank_topn` 是截断后快照，看不到截断前的全量 rerank 分；`query_misclass`
   （查询理解层）无候选快照，标签未落码。
4. 线上埋点 `retrieval_snapshot` 只有结果级字段，无 `dropped_by`；真实线上问题仍需
   按 query 用 `candidate_trace` 离线复现。
