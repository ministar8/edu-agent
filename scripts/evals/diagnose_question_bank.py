"""诊断题库：目标校验 → 逐题阶段归因 → 漏斗 / 失败簇 / 候选明细报告。

模拟用户提问，用 `probe_tracing.trace_probe` 在**产品检索链的同一批阶段函数**
上打补丁，逐阶段记录「目标节还在不在、排第几、多少分」，从而定位问题出在
召回 / 节去重 / RRF 阈值 / 重排截断 / 相关阈值 / 窗口出包 的哪一层。

用法::

    PYTHONPATH=src python scripts/evals/diagnose_question_bank.py --validate-only
    PYTHONPATH=src python scripts/evals/diagnose_question_bank.py
    PYTHONPATH=src python scripts/evals/diagnose_question_bank.py --subject co --json > diag.json
    PYTHONPATH=src python scripts/evals/diagnose_question_bank.py --limit 5

★ 口径：走的是离线复现的产品检索链（`pipeline._stages`），**不经过 agent/LLM**；
  它回答「证据包里为什么没有目标」，不是「答案写得对不对」。
  第六层 `answer_ungrounded`（生成）需另用 `task_eval run` / RAGAs 测。
★ 判定优先级（`docs/RAG_DIAGNOSIS_BANK_DESIGN.md` §3.1）：上一层没通，不调下一层。
  召回不到时调 rerank 阈值，只会「更稳定地召回不到」。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
BANK_DIR = ROOT / "evals" / "datasets" / "question_bank"

# (阶段 key, 显示名, 该层的 dropped_by 标签)。顺序即管线序，与 probe_tracing.DROP_REASONS 对齐。
STAGES = (
    ("recall", "① 召回", "not_recalled"),
    ("section_dedup", "② 节去重", "section_dedup"),
    ("rrf_threshold", "③ RRF 阈值", "rrf_threshold"),
    ("rerank_topn", "④ 重排截断", "rerank_topn"),
    ("rel_threshold", "⑤ 相关阈值", "rel_threshold"),
    ("window_expand", "⑥ 窗口/出包", "window_expand"),
)
STAGE_BY_REASON = {reason: key for key, _label, reason in STAGES}

SUBJECT_DIR = {
    "co": "computer_organization",
    "ds": "data_structure",
    "os": "operating_system",
    "cn": "computer_network",
}

ADVICE = {
    "not_recalled": (
        "召回层",
        "目标 chunk 根本没进召回池 ⇒ 补语料 / 加别名 / 改切分；**先别调下游参数**",
    ),
    "section_dedup": (
        "融合层（节去重）",
        "召回池里有目标，被同节合并挤掉 ⇒ 查 `max_per_section` 与同义改写覆盖度",
    ),
    "rrf_threshold": ("融合层（RRF）", "多路融合后分数不够 ⇒ 查 RRF 权重 / 融合阈值"),
    "rerank_topn": ("重排层", "重排后没进 top-N ⇒ 查 `top_n` 或换 reranker"),
    "rel_threshold": ("重排层（相对阈值）", "分数被相对阈值筛掉 ⇒ 查阈值口径，勿顺手放宽"),
    "window_expand": ("出包层", "窗口合并后被挤掉 ⇒ 查窗口与合并逻辑"),
}


def bank_path(subject: str) -> Path:
    return BANK_DIR / f"{subject}.jsonl"


def load_bank(subject: str = "co") -> list[dict]:
    rows: list[dict] = []
    for line in bank_path(subject).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("{"):
            rows.append(json.loads(line))
    return rows


def validate_targets(rows: list[dict]) -> list[tuple[str, str]]:
    """校验 expected_source / expected_section 是否真实存在。"""
    bad: list[tuple[str, str]] = []
    for row in rows:
        src = str(row.get("expected_source") or "")
        sec = str(row.get("expected_section") or "")
        if not src or not sec:
            continue
        path = ROOT / src
        if path.is_dir():
            continue  # exams 目录类目标：只校验节，不读目录
        if not path.is_file():
            bad.append((row["id"], f"source 不存在：{src}"))
            continue
        text = path.read_text(encoding="utf-8")
        if f"## {sec}" not in text and f"### {sec}" not in text:
            bad.append((row["id"], f"section 不存在：{sec}"))
    return bad


async def collect(rows: list[dict]) -> list[dict]:
    from evaluation.probe_tracing import Probe, trace_probe
    from evaluation.task_eval.retrieval_probe import probe_retrieval

    out: list[dict] = []
    for idx, row in enumerate(rows, 1):
        cid = row["id"]
        query = row["query"]
        fault = row["fault_class"]
        if fault == "boundary":
            # 走**产品路径**（retrieve_for_task），才能覆盖域外检测；
            # 测量路径（probe_retrieval）不经过 is_out_of_scope，看不到拒答行为。
            from rag.retrieval.api import retrieve_for_task

            bundle = await retrieve_for_task(query, agent_prior="learn")
            n = len(bundle.pack.text_evidences or [])
            ctx = (bundle.pack.final_context or "").strip()
            status = "empty" if not ctx else "ok"
            out.append(
                {
                    "id": cid,
                    "fault_class": fault,
                    "query": query,
                    "signal": f"status={status}, evidence={n}",
                    "verdict": "ok" if status == "empty" else "not_empty",
                }
            )
            continue
        if fault == "exam":
            probe = await probe_retrieval(query, task_mode="verify", k=5)
            hit = any(item.is_exam for item in probe.top_k(5))
            out.append(
                {
                    "id": cid,
                    "fault_class": fault,
                    "query": query,
                    "signal": f"exam_hit={hit}, evidence={probe.evidence_count}",
                    "verdict": "ok" if hit else "miss",
                }
            )
            continue

        p = Probe(
            id=idx,
            query=query,
            expect_source=str(row["expected_source"]),
            expect_section=str(row["expected_section"]),
            note=cid,
        )
        result = await trace_probe(p, k=5, use_rerank=True)
        out.append(
            {
                "id": cid,
                "fault_class": fault,
                "query": query,
                "target": f"{row['expected_source']} :: {row['expected_section']}",
                "expected_kp": row.get("expected_kp") or [],
                "dropped_by": result.dropped_by,
                "plan": result.plan,
                "rerank_scored": result.rerank_scored,
                "rerank_note": result.rerank_note,
                # ★ 保留细粒度快照：只有 top3 字符串时，无法回答「被谁挤掉、差多少分」。
                "stages": [
                    {
                        "key": s.key,
                        "rank": s.rank,
                        "count": s.count,
                        "target_score": s.target_score,
                        "top_detail": s.top_detail[:10],
                    }
                    for s in result.stages
                ],
                "verdict": "ok" if result.dropped_by == "survived" else "loss",
            }
        )
        print(
            f"[{idx:02d}/{len(rows)}] {cid:12s} {result.dropped_by:16s} {query[:34]}",
            file=sys.stderr,
        )
    return out


def _fmt_candidates(stage: dict | None, k: int = 3) -> str:
    if not stage:
        return "（该阶段无快照）"
    items = stage.get("top_detail") or []
    if not items:
        return "（无候选明细）"
    parts = []
    for it in items[:k]:
        src = Path(str(it.get("source") or "?")).name
        sec = str(it.get("section") or "?")[:18]
        parts.append(f"`{it.get('rank')}. {src} :: {sec}` ({it.get('score')})")
    return "；".join(parts)


def _foreign_subjects(stage: dict | None, subject: str) -> tuple[int, list[str]]:
    """候选池里混进了多少别的学科 chunk？返回 ``(条数, 学科名列表)``。

    跨科混淆往往不是「语料不够」，而是集合路由没消歧 —— 尤其当 top-10 被别科
    占满时，目标学科 chunk 连进池的机会都没有，此时补语料完全无效。
    """
    if not stage:
        return 0, []
    own = SUBJECT_DIR.get(subject, subject)
    found: set[str] = set()
    count = 0
    for it in stage.get("top_detail") or []:
        parts = Path(str(it.get("source") or "")).parts
        if len(parts) >= 3 and parts[0] == "knowledge" and parts[2] != own:
            count += 1
            found.add(parts[2])
    return count, sorted(found)


def report(rows: list[dict], results: list[dict], bad: list[tuple[str, str]], subject: str) -> str:
    traced = [r for r in results if "dropped_by" in r]
    special = [r for r in results if "dropped_by" not in r]
    n = len(traced)
    loss = [r for r in traced if r["dropped_by"] != "survived"]
    survived = n - len(loss)
    reasons = Counter(r["dropped_by"] for r in loss)

    lines = [
        f"# {subject.upper()} 诊断题库 · 阶段归因报告",
        "",
        f"- 采集时间：`{datetime.now().astimezone().isoformat(timespec='seconds')}`",
        f"- 题量：**{len(rows)}**（走阶段追踪 {n} 题；boundary/exam 独立判据 {len(special)} 题）",
        f"- 目标校验失败：**{len(bad)}**",
        f"- 全链路走通：**{survived}/{n}**；中途丢失：**{len(loss)}**",
        "",
        "> 口径：离线复现产品检索链（`pipeline._stages` 打补丁），不经过 agent/LLM。",
        "> 回答的是「证据包里为什么没有目标节」，不含生成层。",
    ]
    for cid, reason in bad:
        lines.append(f"  - `{cid}`：{reason}")

    # ── 一、阶段漏斗 ──────────────────────────────────────
    lines += [
        "",
        "## 一、阶段漏斗（哪一层丢了多少）",
        "",
        "| 阶段 | 进入 | 本层丢失 | 通过 | 累计丢失 |",
        "|---|---:|---:|---:|---:|",
    ]
    cum = 0
    for key, label, reason in STAGES:
        lost = reasons.get(reason, 0)
        entered = n - cum
        cum += lost
        lines.append(f"| {label} `{key}` | {entered} | {lost} | {n - cum} | {cum} |")
    other = sum(v for k, v in reasons.items() if k not in STAGE_BY_REASON)
    if other:
        lines.append(f"| 其它未归类 | — | {other} | — | {cum + other} |")
    lines.append(f"| **最终证据包** | {n} | — | **{survived}** | **{len(loss)}** |")

    # ── 二、交叉表 ────────────────────────────────────────
    table = Counter((r["fault_class"], r.get("dropped_by") or r.get("verdict")) for r in results)
    lines += ["", "## 二、故障分层 × 归因（交叉表）", "", "| fault_class | 结果 | 题数 |", "|---|---|---:|"]
    for (fault, outcome), count in sorted(table.items()):
        lines.append(f"| {fault} | {outcome} | {count} |")

    # ── 三、失败题诊断卡 ──────────────────────────────────
    lines += ["", "## 三、失败题诊断卡（目标被谁挤掉 / 差多少分）", ""]
    if not loss:
        lines.append("本轮无失败题。")
    for r in loss:
        reason = r["dropped_by"]
        layer, action = ADVICE.get(reason, ("未归类", "人工检查阶段快照"))
        stages = r.get("stages", [])
        last_seen = next((s for s in reversed(stages) if s.get("rank") is not None), None)
        gone = next((s for s in stages if s.get("key") == STAGE_BY_REASON.get(reason)), None)
        traj = " → ".join(
            f"{s['key']}:{s['rank'] if s['rank'] is not None else '×'}" for s in stages
        )
        lines += [
            f"### `{r['id']}` · {r['fault_class']} · **{reason}**",
            "",
            f"- query：{r['query']}",
            f"- 目标：`{r['target']}`",
            f"- 轨迹：`{traj}`",
        ]
        if last_seen:
            lines.append(
                f"- 最后可见 **{last_seen['key']}**：目标 rank={last_seen['rank']}、"
                f"score={last_seen.get('target_score')}、池内 {last_seen.get('count')} 条"
            )
            lines.append(f"  - 当时 top-3：{_fmt_candidates(last_seen)}")
        if gone:
            lines.append(f"- 消失于 **{gone['key']}**：池内 top-3：{_fmt_candidates(gone)}")
        foreign_n, foreign = _foreign_subjects(last_seen or gone, subject)
        if foreign:
            lines.append(
                f"- ⚠️ 召回池 top-10 混入其它学科 {foreign_n} 条：{', '.join(foreign)} "
                "⇒ 优先查集合路由 / 学科消歧"
            )
        if reason == "not_recalled" and foreign_n >= 5:
            # top-10 被别科占满 ⇒ 目标连进池的机会都没有，补语料无效。
            layer = "召回层（集合路由 / 学科消歧）"
            action = (
                "召回池几乎被其它学科占满 ⇒ 先查 `collections.py` 的路由词表与"
                "学科消歧；**补语料 / 调下游阈值都无效**"
            )
        if not r.get("rerank_scored", True):
            lines.append("- ⚠️ `rerank_scored=False`：重排没真正打分，本层归因需复核")
        lines += [f"- **判定**：{layer}。{action}", ""]

    # ── 四、瓶颈结论 ──────────────────────────────────────
    lines += ["", "## 四、瓶颈结论与动作（按 §3.1 优先级）", ""]
    if not loss:
        lines.append("无链路丢失。")
    else:
        def _foreign_count(r: dict) -> int:
            recall = next((s for s in r.get("stages", []) if s["key"] == "recall"), None)
            return _foreign_subjects(recall, subject)[0]

        for reason, count in reasons.most_common():
            layer, action = ADVICE.get(reason, ("未归类", "人工检查"))
            group = [r for r in loss if r["dropped_by"] == reason]
            ids = ", ".join(r["id"] for r in group)
            routed = sum(_foreign_count(r) >= 5 for r in group)
            if reason == "not_recalled" and routed:
                layer = f"召回层（其中 {routed} 题为集合路由 / 学科消歧）"
                action = "先查 `collections.py` 路由词表；被别科占满的那些题补语料无效"
            lines.append(f"1. **{reason}**（{count} 题，{layer}）：{action} —— `{ids}`")

        ok_rows = [r for r in traced if r["dropped_by"] == "survived"]
        lf = sum(_foreign_count(r) for r in loss)
        of = sum(_foreign_count(r) for r in ok_rows)
        lines += [
            "",
            f"**集合路由体检**：失败题 {sum(_foreign_count(r) > 0 for r in loss)}/{len(loss)} "
            f"含跨科 chunk（recall top-10 平均 {lf / max(len(loss), 1):.2f} 条）；"
            f"走通题 {sum(_foreign_count(r) > 0 for r in ok_rows)}/{len(ok_rows)} "
            f"（平均 {of / max(len(ok_rows), 1):.2f} 条）。"
            "跨科混入本身是普遍现象，只有失败题**显著更高**时才构成路由证据。",
            "",
            "纪律：上层未通不调下层；任一参数改动后必须三方回归 "
            "(`candidate_trace` / `probe_gate` / `retrieval_gate`)，门禁退化即回滚。",
        ]

    # ── 五、逐题明细 ──────────────────────────────────────
    lines += ["", "## 五、逐题明细", "", "| id | fault_class | 结果 | 阶段轨迹 | query |", "|---|---|---|---|---|"]
    for r in results:
        stages = " → ".join(
            f"{s['key']}:{s['rank'] if s['rank'] is not None else '×'}" for s in r.get("stages", [])
        )
        lines.append(
            f"| `{r['id']}` | {r['fault_class']} | {r.get('dropped_by') or r.get('verdict')} "
            f"| {stages or r.get('signal', '')} | {r['query'][:28]} |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--subject", default="co", help="题库学科（默认 co；文件 = <subject>.jsonl）")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--json", action="store_true", help="stdout 输出纯 JSON（进度走 stderr）")
    parser.add_argument("--json-out", default="", help="额外把结构化结果落盘到该路径")
    parser.add_argument("--out", default="", help="报告路径（默认 data/corpus_raw/<subject>/question_bank_report.md）")
    parser.add_argument("--from-json", default="", help="从已有结构化结果重出报告（零检索成本）")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    if args.from_json:
        # 调报告格式 / 改聚合口径时不必重跑 1.5 分钟检索。
        results = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        rows = results
        bad: list[tuple[str, str]] = []
        print(f"从 {args.from_json} 载入 {len(results)} 条结果（跳过检索）", file=sys.stderr)
    else:
        path = bank_path(args.subject)
        if not path.exists():
            print(f"题库不存在：{path}", file=sys.stderr)
            return 2
        rows = load_bank(args.subject)
        if args.limit:
            rows = rows[: args.limit]
        bad = validate_targets(rows)
        print(f"题库 {len(rows)} 题，目标校验失败 {len(bad)} 条", file=sys.stderr)
        for cid, reason in bad:
            print(f"  ! {cid}: {reason}", file=sys.stderr)
        if args.validate_only:
            return 1 if bad else 0

        results = asyncio.run(collect(rows))
        if args.json_out:
            p = Path(args.json_out)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0

    text = report(rows, results, bad, args.subject)
    out = Path(args.out) if args.out else ROOT / "data" / "corpus_raw" / args.subject / "question_bank_report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n[written] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
