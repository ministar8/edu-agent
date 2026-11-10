# 计算机组成原理语料补充 · 来源清单与交接说明

> 状态：**试点（第 1 科）**｜2026-11-09
> 目的：为 `knowledge/` 的薄层补充外部高质量语料。本轮只做**来源筛选与交接**，
> 原始语料由人工下载，清洗脚本后置。
> 适用流程：`人工下载 → 放 data/corpus_raw/co/ → 脚本清洗 → ingest → 检索门禁`。

---

## 0. 结论先行

1. **不建议把「408 复习笔记仓库」直接灌进知识库**：中文 408 生态里质量最高、最贴合考纲的那批
   GitHub 笔记，几乎都**没有可再分发的授权**（详见 §3 档 B）。项目红线亦明确禁止镜像书商目录、
   写入王道页码与应试话术。
2. **优先下载「明确开放许可 + 中文 + 结构化」的语料**：中文维基百科（CC BY-SA 4.0）词条群、
   RISC-V 官方规范（CC BY 4.0）、厦门大学开放课程站。这批可合法改编，也是后续清洗脚本最省力的输入。
3. **英文开放教材作为深度补充**：MIT OCW 6.004（CC BY-NC-SA）与 computationstructures.org，
   用于流水线、ISA、存储层次等原理展开，需要翻译改写。
4. **下载后统一放 `data/corpus_raw/co/`**：该目录被 `.gitignore` 的 `data/` 规则覆盖，
   原始语料不会进入版本库，避免把授权不明的材料随项目分发。

---

## 1. 「薄」在哪里（实测基线）

| 层 | 计组现状 | 判断 |
|---|---|---|
| L1 `basic/computer_organization/` | 7 文件 / **38,990 字符** | 平均每节约 600 字符，多为「一句定义 + 一句机制」，缺公式展开、参数表、对比表、图示描述 |
| L2 `advanced/computer_organization/` | 5 文件 / **10,357 字符** | 只有方法骨架，变式与易错维度偏少 |
| L3 `exams/computer_organization.md` | 1 文件 / **25,213 字符** | 例题集四科中最厚，基本够用 |
| L3 `exams/2009–2025/` | 17 年全量 / 四科合计 **613,060 字符** | 真题层不薄 |
| `code/computer_organization/` | **0 文件**（`code/` 只有 DS、OS） | 结构性缺口：`co.jsonl` 中 10+ 个 KP 的 `typical_question_types` 含 `code` |
| KP 锚点 | **39 个** `co.*` 节点 | 讲义已挂约 36 个，但**覆盖不等于展开充分** |

对照：四科 `basic` + `advanced` 合计约 19.5 万字符，而真题层 61.3 万字符。
**结论：缺的是「讲义层的细节密度」与「计组 code 层」，不是题量。**
补充目标应是每个 KP 下的机制展开、公式/参数、易混概念对比，而非继续堆题目。

---

## 2. 下载来源清单（按优先级）

### 档 A｜开放许可，推荐优先下载

| # | 来源 | 链接 | 许可 / 形态 | 质量与适配 | 备注 |
|---|---|---|---|---|---|
| A1 | 中文维基百科（计组词条群） | <https://zh.wikipedia.org/> · 词条表见 §4 | **CC BY-SA 4.0**，可商用/可改编，需署名 + 相同方式共享 | 中文、术语准、含公式与表格；部分词条缺来源、繁简混排、公式渲染丢失 | **主力来源**。用 API 批量取纯文本，见 §4 |
| A2 | 英文维基百科 / Wikibooks | <https://en.wikipedia.org/wiki/CPU_cache> · <https://en.wikipedia.org/wiki/Instruction_pipelining> · <https://en.wikibooks.org/wiki/Microprocessor_Design> | CC BY-SA 4.0 | 深度与严谨度高于中文词条，覆盖中文维基缺的 CPI、转发、替换策略 | 需翻译改写 |
| A3 | RISC-V 官方 ISA 规范 | <https://github.com/riscv/riscv-isa-manual> · <https://riscv.org/specifications/> | **CC BY 4.0** | 权威，适配 `co.instruction.*`、`co.cpu.datapath` | 内容超出 408 范围，需裁切；中文译本见 <https://gitcode.com/gh_mirrors/ri/riscv-isa-manual> |
| A4 | MIT OCW 6.004 Computation Structures | <https://ocw.mit.edu/courses/6-004-computation-structures-spring-2017/> | **CC BY-NC-SA 4.0**（非商业 + 相同方式共享） | Lecture Notes / Labs / Problem Sets，流水线、ISA、存储层次讲得最透 | 英文；NC 条款需留意项目用途 |
| A5 | MIT 6.004x 在线教材 | <https://computationstructures.org/> | MIT 开放教材（站点声明为持续修订稿） | 与 A4 互补，含 Beta 文档与仿真实验 | 英文 |
| A6 | 厦门大学「计算机组成原理」课程站 | <https://cres.xmu.edu.cn/media/021602/index.html> | 高校公开课程页面（**授权未明示，需确认**） | 中文，章节含总线系统、外存与 I/O、输入输出系统，与 408 章节高度对应 | 建议先只作参考，不整站抓取 |
| A7 | 408 考试大纲（教育部考试中心年度公开文件） | 公开渠道检索「计算机学科专业基础 考试大纲」 | 公开文件 | 用于校准章节边界与 KP 覆盖，不产生版权风险 | 建议下载一份作为清洗脚本的章节映射依据 |

### 档 B｜质量/贴合度高，但授权受限（可下载作研究参考，**不建议入库或随项目分发**）

| # | 来源 | 链接 | 授权实况 |
|---|---|---|---|
| B1 | CS-Xmind-Note（408 四科思维导图 + Markdown 笔记） | <https://github.com/KuboKang/CS-Xmind-Note> · 国内镜像 <https://gitee.com/ShengSanYi/CS-Xmind-Note> · <https://gitcode.com/gh_mirrors/cs/CS-Xmind-Note> | 仓库带 Apache-2.0 `LICENSE`，但 **README 原文**：「由于涉及著作权的问题，对基于本笔记所做的修订、改编，目前不做任何正式授权」「未经允许，请勿用于任何商业用途」。且基于王爱英《计算机组成原理》等教材。**条款互相矛盾，改编权未授予** |
| B2 | Tippye/cs408（24 王道 408 笔记 + 代码） | <https://github.com/Tippye/cs408> | 未见 LICENSE 文件；README 无授权声明；`机组/` 下 11 个 `.md`（概述 / 数据表示与运算 / 存储系统）。按 GitHub 默认规则 = 保留所有权利 |
| B3 | jzlking/cs-408（四科分章笔记 + OneNote + 王道书/刷题本） | <https://github.com/jzlking/cs-408> | 含第三方教材与刷题本，版权风险最高 |
| B4 | Dtheme/CS-base（ohmy408 配套 Markdown 语料） | <https://github.com/Dtheme/CS-base> · <https://github.com/Dtheme/ohmy408> | 需自行确认 license；内容按学科分类的 Markdown，格式友好 |
| B5 | 教材 PDF（唐朔飞、白中英、王道、天勤） | 不列下载链接 | 出版社版权；若你已有**合法副本**，可作为事实校验源，但不得复制原文表达 |
| B6 | 中国大学 MOOC / 学堂在线 / CSDN / 知乎专栏 | 按需自行检索 | 版权归开课方或作者；CSDN/知乎反爬且碎片化，不适合批量 |

> **档 B 使用建议**：可以下载放在 `data/corpus_raw/co/` 供我提取「知识点清单、公式、易混点」这类**事实性信息**，
> 由清洗脚本**重新组织表达**后入库；不要整段复制原文，也不要把原始文件提交到仓库。

### 档 C｜不建议

- 百度百科（内容许可不明、不可自由改编）、聚合站的「教材课后答案」仓库、CSDN 下载站的扫描件。
- 理由：授权不明 + 文本噪声高 + 与项目「不臆补、不镜像书商目录」红线冲突。

---

## 3. 来源核实说明

| 来源 | 核实方式 |
|---|---|
| B1 CS-Xmind-Note | 已抓取仓库 README 全文，版权声明逐字确认 |
| B2 Tippye/cs408 | 已抓取 README，确认无 LICENSE、无授权声明、`机组/` 11 个 `.md` |
| A4 MIT OCW 6.004 | 已抓取课程主页，确认 Lecture Notes 等资源类型 |
| A1 中文维基「二補數」 | 已抓取全文，确认含模运算原理、符号扩展、溢出判断、算术移位等可补充现有讲义的细节 |
| 其余链接 | 由检索结果给出，未逐一实测可达；个别站点可能需要校园网或登录 |

---

## 4. A1 中文维基词条映射表（按 `co.jsonl` 的 KP 分组）

> 这张表既是**下载清单**，也是后续清洗脚本的 `kp_ids` 映射输入。
> 中文维基存在繁简/重定向差异，**请用 API 的 `titles` 参数取词，不要手写 URL**。

| KP 域 | 建议词条名 |
|---|---|
| `co.overview.*` | 冯·诺依曼结构、计算机体系结构、哈佛结构、指令周期、时钟频率、MIPS (单位)、基准测试、摩尔定律 |
| `co.representation.*` | 二補數（补码）、一補數、原码、移码、有符号数处理、算术溢出、浮点数、IEEE 754、二进制、ASCII、Unicode、UTF-8、GB 2312、奇偶校验位、汉明码、循环冗余校验、算术逻辑单元、加法器、进位前瞻加法器、 Booth 乘法算法、算术移位、字节序 |
| `co.storage.*` | CPU缓存（CPU快取）、存储器层次、缓存替换策略、缓存一致性、动态随机存取存储器、静态随机存取存储器、只读存储器、闪存、固态硬盘、虚拟内存、分页、页表、转译后备缓冲区、缺页中断、地址空间 |
| `co.instruction.*` | 指令集架构、寻址模式、精简指令集、复杂指令集、RISC-V、MIPS架构、ARM架构、x86、操作码、程序计数器、汇编语言 |
| `co.cpu.*` | 中央处理器、数据通路、控制器、微程序、寄存器、状态寄存器、指令流水线、流水线停顿、数据冒险、控制冒险、结构冒险、操作数转发、分支预测、超标量、乱序执行、中断、中断向量 |
| `co.bus.*` | 总线、系统总线、前端总线、PCI Express、总线带宽、总线仲裁、同步通信 |
| `co.io.*` | 直接内存访问、内存映射I/O、设备驱动程序、中断、硬盘、RAID、通道 (计算机) |

对应英文词条（补齐中文维基缺项）：
`Two's complement`、`IEEE 754`、`Carry-lookahead adder`、`CPU cache`、
`Cache replacement policies`、`Memory hierarchy`、`Translation lookaside buffer`、
`Instruction set architecture`、`Addressing mode`、`Classic RISC pipeline`、
`Hazard (computer architecture)`、`Operand forwarding`、`Branch predictor`、
`Direct memory access`、`Bus arbitration`、`Amdahl's law`。

### 批量下载命令（Git Bash 可直接用）

```bash
mkdir -p data/corpus_raw/co/wiki

# 单批最多 50 个 titles，超出请分批；redirects=1 自动处理繁简重定向
curl -sS -G "https://zh.wikipedia.org/w/api.php" \
  --data-urlencode "action=query" \
  --data-urlencode "prop=extracts" \
  --data-urlencode "explaintext=1" \
  --data-urlencode "redirects=1" \
  --data-urlencode "format=json" \
  --data-urlencode "titles=二補數|IEEE 754|CPU快取|指令流水線|虛擬記憶體|直接記憶體存取" \
  -o data/corpus_raw/co/wiki/batch_01.json
```

若要更大规模、更稳定的离线语料，可改用 Wikimedia dump：
<https://dumps.wikimedia.org/zhwiki/latest/> 的 `zhwiki-latest-pages-articles.xml.bz2`（数 GB，需再按词条过滤）。
**试点阶段不建议**：约 40–60 个词条的 API 抽取已足够补计组讲义层。

---

## 5. 交接约定

### 5.1 你下载后放这里

```text
data/corpus_raw/co/          ← 全部原始语料（.md / .txt / .html / .pdf / .json 均可）
├── wiki/                    ← A1/A2 维基抽取结果
├── ocw/                     ← A4/A5 MIT 讲义 PDF
├── riscv/                   ← A3 规范
├── reference/               ← 档 B 的参考材料（仅提取事实，不复制原文）
└── syllabus/                ← A7 考试大纲
```

`data/` 已被 `.gitignore` 覆盖（`.gitignore:78`），原始语料**不会进版本库**。
下载完成后告诉我目录路径即可，不需要整理格式。

### 5.2 我接下来会做的处理

1. **盘点**：按文件类型/篇幅/语言统计，标出可抽取的章节与噪声（导航、广告、代码高亮、公式残片）。
2. **建立映射**：以 `knowledge/knowledge_points/co.jsonl` 的 39 个节点为锚，给每段素材打 `kp_ids`；
   无法归类的进 `co/` 域级或标记丢弃。
3. **按契约清洗**（规则见 §6），产出可直接 ingest 的 Markdown：
   - `knowledge/basic/computer_organization/08_*.md` 起的补充讲义（机制展开、公式表、参数表、易混对比）
   - `knowledge/advanced/computer_organization/06_*.md` 起的方法补充
   - `knowledge/code/computer_organization/代码实现.md`（补齐缺失层；`code.py` 要求 `code_<科>` 集合）
4. **校验**：跑 `basic.build(kp_ids)` / `advanced.build(...)` 检查 `WARN unknown KP` 与 section_id 冲突；
   再按 `README.md` 的全量重建流程入库。
5. **门禁**：跑 `evaluation.gates.retrieval_gate`（九项指标对基线）确认新增语料未拉低检索质量；
   本仓改动检索相关内容后必须本地手动执行。

### 5.3 清洗脚本的输入契约（供后续实现）

来自 `src/rag/ingest_layers/basic.py` / `_shared.py` / `advanced.py` 的**真实解析约束**：

| 约束 | 说明 |
|---|---|
| 扫描范围 | `knowledge/basic/<subject>/*.md`，`sorted(glob)`；**新增文件自动入库，无需改代码** |
| 文档头 | 前 20 行内需有 `> domain_kp:`、`> document_id:`（另加 `> kb_depth:` / `> doc_role:` 供人读） |
| 节边界 | 每个 `## ` 标题 = 一个 Document；标题为「学习目标」或含「对照」「锚定」的节**会被跳过** |
| 节元数据 | 节内前 15 行需有 `> section_id:`；`> kp_ids: [a, b]`；可选 `> primary_kp:` |
| 正文 | 所有以 `>` 开头的行会从 body 中**剔除**（所以来源标注可放文档头或引用块，不进 chunk） |
| KP 合法性 | `kp_ids` 必须命中 `knowledge_points/*.jsonl`，否则打 `WARN unknown KP` 并**跳过该边**（chunk 仍入库） |
| ID 唯一 | `section_id` 全集合唯一；`chunk_id` 自动生成 `<section_id>-NNN` |
| L2 附加 | `topic_tags` / `scope`（`cross` ⇒ kp_ids ≥ 2）/ `difficulty` / `related_exams` |
| 写作红线 | 禁 `选择题 计算题 真题 常考 考点 刷题 王道 应试` 等考试导向词；禁口诀与「遇到××先…」；KP id 不得进正文；L1 只写是什么/为什么/怎么工作 |
| 去重 | `add_documents(dedup=True)` 按 `content_hash` 跳过重复正文，重跑幂等 |
| 关系边 | ingest 自动 `merge_links` 写 `basic:<sid> ──teaches──→ KP` / `advanced:<sid> ──trains──→ KP` |

### 5.4 合规红线

- **CC BY-SA 4.0**（维基）：改编需署名并以相同方式共享 → 清洗产物文件头注明来源与许可；
  若项目整体不打算采用 SA，则只抽取**事实**（公式、参数、定义），表达全部重写。
- **CC BY 4.0**（RISC-V）：署名即可。
- **CC BY-NC-SA 4.0**（MIT OCW）：非商业 + 署名 + SA；请确认项目用途是否落入 NC 范围。
- **无 LICENSE 的 GitHub 仓库**：默认为「保留所有权利」，不可整段复制。
- 原始下载文件一律留在 `data/corpus_raw/co/`，不提交、不随镜像打包（`Dockerfile.service` 只 COPY `src/ static/ knowledge/`）。

---

## 6. 扩展到另外三科

本清单的筛选口径、下载目录、清洗契约对 `ds` / `os` / `cn` 同样适用：
把 `co` 换成对应目录与 `knowledge_points/{ds,os,cn}.jsonl` 即可，词条映射表按各科 KP 重写。
建议先按计组跑通「下载 → 清洗 → ingest → 门禁」全链路，确认检索指标不退化后再批量复制。
