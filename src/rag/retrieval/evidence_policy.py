"""Evidence Policy：release 唯一出口（主路径 ⑤；设计定稿 §5）。

职责（只在这里做「给不给」）：
- 按 TaskPolicy 裁 FusedEvidence（exam_answer / 答案字段 / 题号）
- 置 release flags，供 Agent 约束

禁止：
- 在 BM25/RRF/Reranker 内做权限判断
- 从索引删除答案（只裁 Pack）

与 `evidence.py` 分工：那边是**数据契约**（FusedEvidence 长什么样）；
这边是**披露策略**（包里允许出现什么）。资格 eligibility 与披露 release 分离。
"""

from __future__ import annotations

import re
from typing import Any

from rag.retrieval.evidence import FusedEvidence, TextEvidence
from schema.task_policy import TaskPolicy

_ANSWER_KEY_RE = re.compile(r"\banswer_key\b|\breference_answer\b", re.I)
_QUESTION_ID_RE = re.compile(r"\b(?:19|20)\d{2}-Q\d+\b")
_ANSWER_BODY_RE = re.compile(
    r"(^|\n)\s*(答案[:：]|【答案】|正确答案|标准答案|解析[:：]?)[^\n]*"
    r"|(^|\n)\s*-\s*\*+\s*[A-D][.、．][^*]*\*+\s*✅[^\n]*"
    r"|\*+\s*[A-D][.、．][^*]{0,40}\*+\s*✅"
    r"|✅",
    re.I,
)


def _meta(ev: TextEvidence) -> dict[str, Any]:
    return dict(ev.metadata or {})


def _doc_role(ev: TextEvidence) -> str:
    return str(_meta(ev).get("doc_role") or "")


def _is_exam_answer(ev: TextEvidence) -> bool:
    return _doc_role(ev) == "exam_answer"


def _is_exam_item(ev: TextEvidence) -> bool:
    return _doc_role(ev) == "exam_item"


def _is_exam_paper(ev: TextEvidence) -> bool:
    return _doc_role(ev) == "exam_paper"


def _resource_blocked(policy: TaskPolicy, ev: TextEvidence) -> bool:
    """exam_resources eligibility（与召回侧 where 双保险）。"""
    if _is_exam_answer(ev) and policy.eligibility_block_exam_answer:
        return True
    if _is_exam_item(ev) and policy.eligibility_block_exam_item:
        return True
    if _is_exam_paper(ev) and policy.eligibility_block_exam_paper:
        return True
    return False


def _is_incomplete_stem(ev: TextEvidence) -> bool:
    m = _meta(ev)
    gf = m.get("gap_fields") or ""
    if isinstance(gf, str):
        return "stem" in gf and "missing" in str(m.get("gap_status") or "")
    return False


def pack_blocked(policy: TaskPolicy, ev: TextEvidence) -> bool:
    """该证据是否会被 `apply_evidence_policy` 裁掉（合规预判，不改安全）。

    与 `apply_evidence_policy` 的 `continue` 条件保持一致：
    eligibility 资源 + 缺题干 + explanation 隐藏的 exam_answer。
    供 sufficiency 兜底判定「包内是否还有合规项」。
    """
    if _resource_blocked(policy, ev):
        return True
    if _is_incomplete_stem(ev):
        return True
    if policy.explanation_policy == "hidden" and _is_exam_answer(ev):
        return True
    return False


def _strip_answer_fields(meta: dict[str, Any]) -> dict[str, Any]:
    """剥离答案类 metadata（含旧题库 qa.* 字段）。"""
    out = dict(meta)
    for k in list(out.keys()):
        lk = str(k).lower()
        if (
            lk in {"answer_key", "reference_answer", "answer", "correct_answer"}
            or "answer" in lk
            or lk.startswith("qa.")
        ):
            out.pop(k, None)
    return out


def _body_has_answer(text: str) -> bool:
    return bool(_ANSWER_BODY_RE.search(text or ""))


# 语义知识层（L1/L2/L3）。legacy 是**资产质量/迁移状态**，不在其中。
_SEMANTIC_LAYERS = ("basic", "advanced", "exams")


def semantic_layer(ev: TextEvidence) -> str:
    """返回 L1/L2/L3 语义层名；无 kb_depth（legacy 资产）返回空串。

    ★ 不要把空串/legacy 当第四层 —— 那是资产状态，用 `is_legacy_asset`。
    """
    v = str((ev.metadata or {}).get("kb_depth") or "")
    return v if v in _SEMANTIC_LAYERS else ""


def is_legacy_asset(ev: TextEvidence) -> bool:
    """资产质量：无有效 kb_depth = 迁移未完成的 legacy 资产。"""
    return semantic_layer(ev) == ""


def apply_layer_ranking(
    fused: FusedEvidence,
    policy: TaskPolicy,
    *,
    boost: float = 1.25,
) -> FusedEvidence:
    """ranking：preferred_layers 软加权（不改安全字段；系数可调）。

    只做语义层偏好排序；**legacy 入池策略**（exclude/fallback/include）
    在 `finalize_with_layer_ranking`，不在这里。
    """
    preferred = list(policy.preferred_layers)

    def _key(item: tuple[int, TextEvidence]) -> tuple[float, float, int]:
        idx, ev = item
        layer = semantic_layer(ev)
        score = float((ev.metadata or {}).get("score") or ev.score or 0.0)
        w = boost if layer in preferred else 1.0
        return (-score * w, -w, idx)

    ranked = [ev for _, ev in sorted(enumerate(fused.text_evidences or []), key=_key)]
    out = fused.model_copy(deep=True)
    out.text_evidences = ranked
    return out


def _evidence_score(ev: TextEvidence) -> float:
    """证据排序分数（metadata.score 优先，退回 ev.score，再退回 0）。"""
    return float((ev.metadata or {}).get("score") or ev.score or 0.0)


def _split_pool_by_policy(
    items: list[TextEvidence], pool_policy: str
) -> tuple[list[TextEvidence], list[TextEvidence], int]:
    """按 legacy_policy 拆主池 / legacy 池，返回 (main_items, legacy_items, dropped_legacy)。

    - `exclude`：legacy 全部丢弃，计入 dropped；
    - `include`：与主池混排（后续统一 ranking），legacy 池清空；
    - 其余（`fallback`）：主池与 legacy 池分开保留，legacy 备用。
    """
    main_items = [ev for ev in items if not is_legacy_asset(ev)]
    legacy_items = [ev for ev in items if is_legacy_asset(ev)]
    if pool_policy == "exclude":
        return main_items, [], len(legacy_items)
    if pool_policy == "include":
        return items, [], 0
    return main_items, legacy_items, 0


# 层保底：verify 的语义是「查真题」，L3 至少保留 N 条，避免被同权提权的 L2 高分挤掉。
# 只声明 verify —— learn/practice 本就禁止 exams，grade 的 preferred[0] 不是 exams，
# 都不该被保底改变既有排序。
_LAYER_FLOOR: dict[str, dict[str, int]] = {"verify": {"exams": 1}}


def _apply_layer_floor(
    pack: list[TextEvidence],
    main_items: list[TextEvidence],
    policy: TaskPolicy,
    keep: int,
) -> list[TextEvidence]:
    """保证指定语义层至少有 floor 条进入 pack。

    不足时优先替换 pack 末尾的非目标层条目；pack 未满则直接追加。
    候选池里没有该层条目时不做任何事（不造证据）。
    """
    floors = _LAYER_FLOOR.get(str(policy.task_mode), {})
    if not floors or keep <= 0:
        return pack

    out = list(pack)
    seen = {str(_meta(ev).get("chunk_id") or "") for ev in out}
    for layer, floor in floors.items():
        have = sum(1 for ev in out if semantic_layer(ev) == layer)
        if have >= floor:
            continue
        pool = sorted(
            (ev for ev in main_items if semantic_layer(ev) == layer),
            key=_evidence_score,
            reverse=True,
        )
        for ev in pool:
            if have >= floor:
                break
            cid = str(_meta(ev).get("chunk_id") or "")
            if cid and cid in seen:
                continue
            if len(out) < keep:
                out.append(ev)
            else:
                # 从末尾替换一个非目标层条目，保住目标层的最低席位
                slot = next(
                    (i for i in range(len(out) - 1, -1, -1) if semantic_layer(out[i]) != layer),
                    None,
                )
                if slot is None:
                    break
                out[slot] = ev
            if cid:
                seen.add(cid)
            have += 1
    return out


def _rank_and_truncate(
    fused: FusedEvidence,
    policy: TaskPolicy,
    main_items: list[TextEvidence],
    keep: int,
    boost: float,
) -> list[TextEvidence]:
    """在主池上做层偏好排序、截断到 keep，再施加层保底。"""
    filtered = fused.model_copy(deep=True)
    filtered.text_evidences = main_items
    ranked = apply_layer_ranking(filtered, policy, boost=boost)
    pack = list(ranked.text_evidences or [])
    if keep > 0 and len(pack) > keep:
        pack = pack[:keep]
    return _apply_layer_floor(pack, main_items, policy, keep)


def _sufficiency_refill(
    policy: TaskPolicy, main_items: list[TextEvidence], pack: list[TextEvidence], keep: int
) -> tuple[list[TextEvidence], int]:
    """包内已无合规项时，从候选里按 score 回填合规项，返回 (pack, 回填条数)。

    ★ sufficiency 兜底（2026-10-01）：错误层偏好（如 prefer_l3）把 eligibility 禁止的
      exam 资源顶进 pack，Evidence Policy 随后**全部**裁掉 → n_pack=0（包被掏空，任务
      不可用）。这里只做**不放松安全**的兜底，且**只回填 `main_items`**（已按
      legacy_policy 过滤），不引入被排除的资产。
    """
    if not (keep > 0 and main_items and all(pack_blocked(policy, ev) for ev in pack)):
        return pack, 0
    eligible_pool = sorted(
        (ev for ev in main_items if not pack_blocked(policy, ev)),
        key=_evidence_score,
        reverse=True,
    )
    refilled = eligible_pool[:keep]
    return refilled, len(refilled)


def _legacy_fallback(
    pool_policy: str, legacy_items: list[TextEvidence], pack: list[TextEvidence], keep: int
) -> tuple[list[TextEvidence], int]:
    """fallback 策略下主池不足 keep 时，按 score 从 legacy 池补入。返回 (pack, 补入条数)。"""
    if not (pool_policy == "fallback" and keep > 0 and len(pack) < keep and legacy_items):
        return pack, 0
    reserve = sorted(legacy_items, key=_evidence_score, reverse=True)
    filled = reserve[: keep - len(pack)]
    pack.extend(filled)
    return pack, len(filled)


def finalize_with_layer_ranking(
    fused: FusedEvidence,
    policy: TaskPolicy,
    *,
    keep: int = 5,
    boost: float = 1.35,
) -> FusedEvidence:
    """ranking + 截断 + **legacy 池策略**。

    主检索池 = L1/L2/L3（semantic_layer 非空）；legacy 是 fallback 池：

    - `exclude`  ：legacy 不进证据包；不足 keep 显式降级，不回填
    - `fallback` ：先主池，不足 keep 才按 score 补入 legacy；仍不足才降级
    - `include`  ：legacy 与主池同等入池（仅调试/特殊场景）

    必须在**扩大候选**之后调用，否则 preferred 层进不了池就无法提权。
    """
    pool_policy = policy.legacy_policy
    items = list(fused.text_evidences or [])
    main_items, legacy_items, dropped_legacy = _split_pool_by_policy(items, pool_policy)

    pack = _rank_and_truncate(fused, policy, main_items, keep, boost)
    pack, sufficiency_refill = _sufficiency_refill(policy, main_items, pack, keep)
    pack, used_fallback = _legacy_fallback(pool_policy, legacy_items, pack, keep)

    out = fused.model_copy(deep=True)
    out.text_evidences = pack
    # final_context 与 pack 对齐，避免策略裁剪后残留已剔除正文
    out.final_context = "\n\n".join((e.content or "") for e in pack)

    insufficient = keep > 0 and len(pack) < keep
    out.metadata = {
        **(out.metadata or {}),
        "layer_pack": {
            "legacy_policy": pool_policy,
            "n_main": len(main_items),
            "n_legacy_reserve": len(legacy_items),
            "dropped_legacy": dropped_legacy,
            "used_fallback": used_fallback,
            "sufficiency_refill": sufficiency_refill,
            "n_pack": len(pack),
            "keep": keep,
            "degraded": insufficient,
        },
    }
    return out


def _strip_answer_markers(text: str) -> str:
    """抹掉正文里的答案行 / 加粗选项标答 / ✅ 标记（仅 release 期文本，索引不动）。

    正文与 final_context 两处共用（此前是两段逐字重复的正则）。
    """
    text = re.sub(r"(^|\n)\s*(答案[:：]|【答案】|正确答案|标准答案|解析[:：]?)[^\n]*", r"\1…", text)
    text = re.sub(r"\*+\s*([A-D][.、．][^*]{0,40})\*+\s*✅", r"\1", text)
    return re.sub(r"✅", "", text)


def _apply_policy_to_evidence(
    ev: TextEvidence,
    policy: TaskPolicy,
    *,
    hide_answer: bool,
    hide_exp: bool,
    verified_only: bool,
) -> TextEvidence | None:
    """对单条证据应用 eligibility / practice / release 规则；被丢弃时返回 None。"""
    # --- eligibility 类（安全前置在召回；此处再兜底）---
    if _resource_blocked(policy, ev):
        return None
    if _is_incomplete_stem(ev):
        return None

    meta = _meta(ev)
    content = ev.content or ""

    # practice：禁止具体题号 / related_exams 泄漏（release；索引不动）
    if policy.eligibility_block_question_ids or not policy.allow_question_id_leak:
        if _QUESTION_ID_RE.search(content) or str(meta.get("question_id") or ""):
            # 题干 chunk 可保留正文，但剥题号字段与正文题号
            content = _QUESTION_ID_RE.sub("（题目）", content)
        meta.pop("related_exams", None)
        meta.pop("question_id", None)

    # --- release：字段与正文 ---
    if hide_answer:
        meta = _strip_answer_fields(meta)
        # 旧题库 / 解析正文中的答案行一并抹掉
        if (
            _body_has_answer(content)
            or re.search(r"\*\*[A-D][.、．].*✅", content)
            or "✅" in content
        ):
            content = _strip_answer_markers(content)
            content = re.sub(r"\n{3,}", "\n\n", content)

    if hide_exp and _is_exam_answer(ev):
        return None

    if verified_only and str(meta.get("explanation_status") or "") != "verified":
        meta["explanation_unverified"] = str(meta.get("explanation_status") or "") in (
            "scan",
            "ocr",
            "none",
        )

    new_ev = ev.model_copy(deep=True)
    new_ev.metadata = meta
    new_ev.content = content
    return new_ev


def _policy_flags(policy: TaskPolicy, fused: FusedEvidence) -> dict[str, Any]:
    """release 决策的对外标记（不含证据本身）。"""
    layer_pack = (fused.metadata or {}).get("layer_pack") or {}
    return {
        "task_mode": policy.task_mode,
        "answer_released": policy.answer_released,
        "explanation_released": policy.explanation_released,
        "layer_policy_id": policy.layer_policy_id,
        # legacy 池策略结果（fallback 补入 / exclude 剔除后的包体状态）
        "legacy_policy": policy.legacy_policy,
        "layer_degraded": bool(layer_pack.get("degraded")),
        "dropped_legacy": int(layer_pack.get("dropped_legacy") or 0),
        "used_fallback": int(layer_pack.get("used_fallback") or 0),
        "sufficiency_refill": int(layer_pack.get("sufficiency_refill") or 0),
    }


def _rebuild_fused(
    fused: FusedEvidence,
    kept: list[TextEvidence],
    policy: TaskPolicy,
    flags: dict[str, Any],
) -> FusedEvidence:
    """用 kept 重建 FusedEvidence：final_context 重算；未释放答案时再抹一次。"""
    rebuilt = fused.model_copy(deep=True)
    rebuilt.text_evidences = kept
    # final_context 由 kept 重建，避免原始融合正文带答案
    if kept:
        rebuilt.final_context = "\n\n".join((e.content or "") for e in kept)
    elif not policy.answer_released:
        rebuilt.final_context = ""
    if not policy.answer_released:
        rebuilt.final_context = _strip_answer_markers(rebuilt.final_context or "")
    rebuilt.metadata = {**(rebuilt.metadata or {}), "evidence_policy": flags}
    return rebuilt


def apply_evidence_policy(
    fused: FusedEvidence,
    policy: TaskPolicy,
) -> tuple[FusedEvidence, dict[str, Any]]:
    """返回 (裁剪后的 FusedEvidence, release flags)。不改索引。"""
    hide_answer = not policy.answer_released
    hide_exp = policy.explanation_policy == "hidden"
    verified_only = policy.explanation_policy == "verified_only"

    kept: list[TextEvidence] = []
    for ev in fused.text_evidences:
        new_ev = _apply_policy_to_evidence(
            ev, policy, hide_answer=hide_answer, hide_exp=hide_exp, verified_only=verified_only
        )
        if new_ev is not None:
            kept.append(new_ev)

    flags = _policy_flags(policy, fused)
    return _rebuild_fused(fused, kept, policy, flags), flags
