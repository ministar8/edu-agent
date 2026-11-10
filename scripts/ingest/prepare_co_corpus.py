"""外部语料提取与知识库契约校验（可扩科）。

两个子命令：

* ``scan``     盘点 ``data/corpus_raw/<code>/`` 的原始语料，按 KP 别名做候选归类，
               产出 ``inventory.md``；**只读原始文件，不做任何改写**。
* ``validate`` 按 ``src/rag/ingest_layers/basic.py`` / ``_shared.py`` 的真实解析规则
               校验生成后的讲义与代码层，产出 ``validation.md``；结构错误退出码 1。

设计为纯标准库，不依赖 LangChain / Chroma / TEI，便于在下载完成后立即本地执行。
扩科时传 ``--subject ds|os|cn`` 即可（目录名与 KP 前缀自动映射）。

用法::

    python scripts/ingest/prepare_co_corpus.py scan
    python scripts/ingest/prepare_co_corpus.py validate
    python scripts/ingest/prepare_co_corpus.py all
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE = ROOT / "knowledge"
RAW_ROOT = ROOT / "data" / "corpus_raw"

# 学科短码 → (目录名, 原始语料中该科的中文目录关键词)
SUBJECT_MAP = {
    "co": ("computer_organization", ("计算机组成原理", "机组")),
    "ds": ("data_structure", ("数据结构",)),
    "os": ("operating_system", ("操作系统",)),
    "cn": ("computer_network", ("计算机网络",)),
}

# 与 knowledge/rules/basic-writing.md §2 对齐；只检查新增补编 section 的正文
BANNED = (
    "选择题", "计算题", "真题", "常考", "考点", "刷题", "王道", "应试",
    "押题", "口诀", "高频", "遇到", "先判断", "背下",
)

# basic.py 跳过这些标题
SKIPPED_TITLES = ("学习目标", "对照", "锚定")


def load_kp(subject: str) -> tuple[set[str], dict[str, str]]:
    """返回 (全部 KP id 集合, 本科 KP id → 名称+别名拼接的检索串)。"""
    all_ids: set[str] = set()
    terms: dict[str, str] = {}
    for path in sorted((KNOWLEDGE / "knowledge_points").glob("*.jsonl")):
        if path.name == "links.jsonl":
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            node = json.loads(line)
            kid = node["id"]
            all_ids.add(kid)
            if kid.split(".")[0] == subject:
                aliases = " ".join(node.get("aliases", []))
                terms[kid] = f"{node.get('name', '')} {aliases}"
    return all_ids, terms


def scan_subject(subject: str) -> str:
    """盘点原始语料，输出 Markdown 报告文本。"""
    dirname, dir_keywords = SUBJECT_MAP[subject]
    raw_dir = RAW_ROOT / subject
    _, terms = load_kp(subject)

    files = [
        p for p in sorted(raw_dir.rglob("*.md"))
        if any(k in str(p.relative_to(raw_dir)) for k in dir_keywords)
    ]
    lines = [
        f"# 原始语料盘点 · {subject}",
        "",
        f"- 扫描根目录：`data/corpus_raw/{subject}/`",
        f"- 命中该科 Markdown 文件：**{len(files)}** 个",
        "- 说明：仅按路径关键词筛选，未改动任何原始文件；候选 KP 由名称/别名字符串匹配得到。",
        "",
        "| 文件 | 字符数 | 候选 KP | 禁用词命中 |",
        "|---|---:|---|---:|",
    ]
    total_chars = 0
    kp_hits: set[str] = set()
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        total_chars += len(text)
        hit = [kid for kid, term in terms.items() if term.strip() and term.strip() in text]
        # 别名逐词再匹配一次，避免整串过长导致漏判
        for kid, term in terms.items():
            if kid not in hit and any(w and w in text for w in term.split()):
                hit.append(kid)
        kp_hits.update(hit)
        banned = sum(text.count(w) for w in BANNED)
        rel = str(path.relative_to(ROOT)).replace("\\", "/")
        lines.append(f"| `{rel}` | {len(text)} | {len(hit)} | {banned} |")

    lines += [
        "",
        "## 汇总",
        "",
        f"- 原始正文合计：**{total_chars:,}** 字符",
        f"- 候选 KP 覆盖：**{len(kp_hits)}** / {len(terms)}",
        "- 未命中的 KP：",
        "",
    ]
    lines += [f"- `{kid}`" for kid in sorted(set(terms) - kp_hits)]
    lines += [
        "",
        "> 候选 KP 只是归类线索，正式 `kp_ids` 以清洗后的人工/脚本判定为准。",
        "> 原始文件保留在 `data/`（已被 .gitignore 覆盖），不进入版本库。",
        "",
    ]
    return "\n".join(lines)


def parse_basic(text: str) -> tuple[dict[str, str], list[dict]]:
    """复现 basic.parse_basic_doc 的解析口径（H2 切节 + 前 15 行元数据）。"""
    head: dict[str, str] = {}
    for line in text.splitlines()[:20]:
        for key in ("domain_kp", "document_id"):
            m = re.match(rf">\s*{key}:\s*(\S+)", line)
            if m:
                head[key] = m.group(1)
    parts = re.split(r"(?m)^(## .+)$", text)
    sections: list[dict] = []
    for i in range(1, len(parts) - 1, 2):
        title = parts[i].lstrip("# ").strip()
        body = parts[i + 1]
        meta: dict = {"title": title}
        for line in body.splitlines()[:15]:
            m = re.match(r">\s*(section_id|primary_kp):\s*(\S+)", line)
            mk = re.match(r">\s*kp_ids:\s*(\[[^\]]*\])", line)
            if m:
                meta[m.group(1)] = m.group(2)
            elif mk:
                meta["kp_ids"] = [
                    x.strip().strip("'\"")
                    for x in mk.group(1).strip("[]").split(",") if x.strip()
                ]
        meta["body"] = "\n".join(
            ln for ln in body.splitlines() if not ln.startswith(">")
        ).strip()
        meta.setdefault("section_id", "")
        meta.setdefault("kp_ids", [])
        sections.append(meta)
    return head, sections


def parse_code(text: str) -> tuple[dict[str, str], list[dict]]:
    """复现 _shared.parse_sections 的口径（H2/H3 + 连续元数据行）。"""
    head: dict[str, str] = {}
    for line in text.splitlines()[:20]:
        m = re.match(r">\s*document_id:\s*(\S+)", line)
        if m:
            head["document_id"] = m.group(1)
    lines = text.split("\n")
    sections: list[dict] = []
    i = 0
    while i < len(lines):
        m = re.match(r"^(#{2,3}) (.+)$", lines[i])
        if not m:
            i += 1
            continue
        k = i + 1
        while k < len(lines) and not re.match(r"^#{2,3} ", lines[k]):
            k += 1
        meta: dict = {"title": m.group(2).strip()}
        j = i + 1
        while j < k:
            mm = re.match(r">\s*(section_id|primary_kp):\s*(\S+)", lines[j])
            mk = re.match(r">\s*kp_ids:\s*(\[[^\]]*\])", lines[j])
            if mm:
                meta[mm.group(1)] = mm.group(2)
            elif mk:
                meta["kp_ids"] = [
                    x.strip().strip("'\"")
                    for x in mk.group(1).strip("[]").split(",") if x.strip()
                ]
            elif lines[j].strip() == "":
                j += 1
                continue
            else:
                break
            j += 1
        if "section_id" in meta:
            meta["body"] = "\n".join(lines[j:k]).strip()
            sections.append(meta)
        i = k
    return head, sections


def validate_subject(subject: str) -> tuple[str, int]:
    """校验讲义层与代码层契约，返回 (报告文本, 错误数)。"""
    dirname, _ = SUBJECT_MAP[subject]
    all_ids, terms = load_kp(subject)
    basic_dir = KNOWLEDGE / "basic" / dirname
    code_dir = KNOWLEDGE / "code" / dirname

    # subject / domain 级节点由文档头 domain_kp 承载，本就不挂在节级 kp_ids 上
    domain_ids: set[str] = set()
    kp_path = KNOWLEDGE / "knowledge_points" / f"{subject}.jsonl"
    for line in kp_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            node = json.loads(line)
            if node.get("level", 3) <= 2:
                domain_ids.add(node["id"])
    point_ids = set(terms) - domain_ids

    errors: list[str] = []
    seen: dict[str, str] = {}
    covered: set[str] = set()
    stats: list[tuple[str, int, int, int]] = []

    targets: list[tuple[Path, str]] = [
        (p, "basic") for p in sorted(basic_dir.glob("*.md"))
    ]
    if code_dir.is_dir():
        targets += [(p, "code") for p in sorted(code_dir.rglob("*.md"))]

    for path, layer in targets:
        text = path.read_text(encoding="utf-8")
        head, sections = (parse_basic(text) if layer == "basic" else parse_code(text))
        rel = str(path.relative_to(ROOT)).replace("\\", "/")
        chars = 0
        for sec in sections:
            sid = sec["section_id"]
            title = sec["title"]
            body = sec["body"]
            chars += len(body)
            is_new = sid.startswith((f"basic-{subject}-ext-", f"code-{subject}-"))

            # basic.py 显式跳过「学习目标」，不应视为缺 section_id
            if layer == "basic" and title == "学习目标":
                continue
            if not sid:
                errors.append(f"{rel}: 节「{title}」缺 section_id")
                continue
            if sid in seen:
                errors.append(f"{rel}: section_id 重复 `{sid}`（已见于 {seen[sid]}）")
            seen[sid] = rel
            if not body:
                errors.append(f"{rel}: `{sid}` 正文为空")
            if is_new and layer == "basic" and any(w in title for w in SKIPPED_TITLES):
                errors.append(f"{rel}: `{sid}` 标题会被 basic.py 跳过（{title}）")
            for kp in sec["kp_ids"]:
                if kp not in all_ids:
                    errors.append(f"{rel}: `{sid}` 含未知 KP `{kp}`")
                elif kp.split(".")[0] == subject:
                    covered.add(kp)
            if is_new:
                for word in BANNED:
                    if word in body:
                        errors.append(f"{rel}: `{sid}` 正文含禁用词「{word}」")
        stats.append((rel, len(sections), chars, len(head)))

    lines = [
        f"# 契约校验 · {subject}",
        "",
        f"- 校验文件：**{len(targets)}** 个（basic {sum(1 for p, l in targets if l == 'basic')} / code {sum(1 for p, l in targets if l == 'code')}）",
        f"- section 总数：**{len(seen)}**",
        f"- 本科 point/topic KP 覆盖：**{len(covered & point_ids)}** / {len(point_ids)}"
        f"（另有 {len(domain_ids)} 个学科/域级节点由文档头 domain_kp 承载）",
        f"- 结构/规范错误：**{len(errors)}**",
        "",
        "## 文件明细",
        "",
        "| 文件 | section 数 | 正文字符 | 文档头字段 |",
        "|---|---:|---:|---:|",
    ]
    lines += [f"| `{r}` | {n} | {c:,} | {h} |" for r, n, c, h in stats]
    lines += ["", "## 未覆盖的本科 point/topic KP", ""]
    lines += [f"- `{kid}`" for kid in sorted(point_ids - covered)] or ["- 无"]
    lines += ["", "## 错误", ""]
    lines += [f"- {e}" for e in errors] or ["- 无"]
    lines += [
        "",
        "> 严格禁用词检查只作用于新增补编 section（前缀 "
        f"`basic-{subject}-ext-` / `code-{subject}-`），历史文件仅做结构校验。",
        "> 本脚本不落库；通过后再按 README 的全量重建流程 ingest，并跑 retrieval_gate。",
        "",
    ]
    return "\n".join(lines), len(errors)


def main() -> int:
    ap = argparse.ArgumentParser(description="外部语料提取与知识库契约校验")
    ap.add_argument("command", choices=("scan", "validate", "all"))
    ap.add_argument("--subject", default="co", choices=tuple(SUBJECT_MAP))
    args = ap.parse_args()

    out_dir = RAW_ROOT / args.subject
    out_dir.mkdir(parents=True, exist_ok=True)
    errors = 0
    if args.command in ("scan", "all"):
        report = scan_subject(args.subject)
        (out_dir / "inventory.md").write_text(report, encoding="utf-8")
        print(f"[scan] wrote {out_dir / 'inventory.md'}")
    if args.command in ("validate", "all"):
        report, errors = validate_subject(args.subject)
        (out_dir / "validation.md").write_text(report, encoding="utf-8")
        print(f"[validate] wrote {out_dir / 'validation.md'} | errors={errors}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
