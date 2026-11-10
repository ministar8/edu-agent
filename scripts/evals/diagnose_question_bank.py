"""计组诊断题库：目标校验 → 逐题归因 → 聚合报告。

用法::

    PYTHONPATH=src python scripts/evals/diagnose_question_bank.py --validate-only
    PYTHONPATH=src python scripts/evals/diagnose_question_bank.py
    PYTHONPATH=src python scripts/evals/diagnose_question_bank.py --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
BANK = ROOT / "evals" / "datasets" / "question_bank" / "co.jsonl"


def load_bank() -> list[dict]:
    rows: list[dict] = []
    for line in BANK.read_text(encoding="utf-8").splitlines():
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
        if not path.exists():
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
                "dropped_by": result.dropped_by,
                "stages": [
                    {"key": s.key, "rank": s.rank, "count": s.count} for s in result.stages
                ],
                "verdict": "ok" if result.dropped_by == "survived" else "loss",
            }
        )
        print(f"[{idx:02d}/{len(rows)}] {cid:12s} {result.dropped_by:16s} {query[:34]}")
    return out


def report(rows: list[dict], results: list[dict], bad: list[tuple[str, str]]) -> str:
    lines = ["# 计组诊断题库 · 采集报告", ""]
    lines.append(f"- 题量：**{len(rows)}**")
    lines.append(f"- 目标校验失败：**{len(bad)}**")
    for cid, reason in bad:
        lines.append(f"  - `{cid}`：{reason}")

    table = Counter((r["fault_class"], r.get("dropped_by") or r.get("verdict")) for r in results)
    lines += ["", "## 归因交叉表（fault_class × 结果）", "", "| fault_class | 结果 | 题数 |", "|---|---|---:|"]
    for (fault, outcome), count in sorted(table.items()):
        lines.append(f"| {fault} | {outcome} | {count} |")

    lines += ["", "## 逐题明细", "", "| id | fault_class | 结果 | 阶段轨迹 | query |", "|---|---|---|---|---|"]
    for r in results:
        stages = " → ".join(
            f"{s['key']}:{s['rank'] if s['rank'] is not None else '×'}" for s in r.get("stages", [])
        )
        lines.append(
            f"| `{r['id']}` | {r['fault_class']} | {r.get('dropped_by') or r.get('verdict')} "
            f"| {stages or r.get('signal', '')} | {r['query'][:28]} |"
        )

    loss = [r for r in results if r.get("verdict") == "loss"]
    lines += ["", "## 失败簇（按结果聚合）", ""]
    by_reason = Counter(r.get("dropped_by") for r in loss)
    for reason, count in by_reason.most_common():
        ids = [r["id"] for r in loss if r.get("dropped_by") == reason]
        lines.append(f"- **{reason}**（{count} 题）：{', '.join(ids)}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    rows = load_bank()
    if args.limit:
        rows = rows[: args.limit]
    bad = validate_targets(rows)
    print(f"题库 {len(rows)} 题，目标校验失败 {len(bad)} 条")
    for cid, reason in bad:
        print(f"  ! {cid}: {reason}")
    if args.validate_only:
        return 1 if bad else 0

    results = asyncio.run(collect(rows))
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0

    text = report(rows, results, bad)
    out = ROOT / "data" / "corpus_raw" / "co" / "question_bank_report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n[written] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
