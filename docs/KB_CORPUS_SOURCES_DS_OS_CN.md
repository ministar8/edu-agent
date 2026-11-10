# 数据结构 / 操作系统 / 计算机网络语料补充清单

> 状态：**已执行完毕（在线读取）**｜2026-11-09
> 前置：计组已完成扩充（见 `KB_CORPUS_SOURCES_CO.md`），本文针对剩余三科。
> 流程：原计划人工下载，实际改为**我直接在线读取**（见 §0.1），无需下载。

---

## 0.1 执行结果（2026-11-09）

用户反馈"这些我都下载不了，你在线读吧"，因此改为在线读取并直接产出语料。

**实际读取的来源**

| 来源 | 访问方式 | 覆盖的薄弱 KP |
|---|---|---|
| OSTEP `vm-beyondphys-policy.pdf` | 命令行下载 + pypdf 提取 | 页面置换算法（OPT/FIFO/LRU、Belady 异常、时钟算法） |
| OSTEP `vm-tlbs.pdf` | 同上 | TLB 快表 |
| OSTEP `vm-segmentation.pdf` | 同上 | 分段管理 |
| OSTEP `vm-freespace.pdf` | 同上 | 分区分配（分裂/合并/碎片） |
| OSTEP `file-implementation.pdf` | 同上 | 文件物理结构（inode、多级索引、位图） |
| 中文维基「監視器 (程序同步化)」 | WebFetch | 管程（条件变量、Hoare/Mesa、Java synchronized） |
| 中文维基「轉譯後備緩衝區」 | WebFetch | TLB 表项、ASID、上下文切换 |
| 中文维基「IPv4」 | WebFetch | IP 分片字段、偏移单位、两次分片示例 |
| 中文维基「地址解析协议」 | WebFetch | ARP 广播请求/单播应答、免费 ARP |
| 中文维基「文件传输协议」 | WebFetch | FTP 双连接、PORT/PASV |
| 中文维基「双绞线」「光纤」 | WebFetch | 传输介质（绞合抗干扰、全反射、单模多模） |
| 中文维基「堆栈」「链表」 | WebFetch | 括号匹配、顺序表与链表取舍 |

PDF 原文落盘在 `data/corpus_raw/os/ostep/`（`.pdf` + 提取的 `.txt`），`data/` 被 gitignore。

**产出**：15 节 / 28 chunk / 40 条 `teaches` 边，全部**合并进既有章节文件**
（不新建文件，避免章标签失配）。三科"字符 < 800 的 KP"从 **15 个降为 0**。
门禁 `kp_hit@k` 持平 0.9423，`kp_mrr` fake/off 0.7687 → **0.7735**。

**未按原计划执行的部分**：OpenDSA 站点返回 404（`Books/Everything/html/StackArray.html` 不存在），
括号匹配改用维基「堆栈」的 LIFO 原理 + 通识判定规则；中文维基无「页面置换算法」词条，
该 KP 全部取自 OSTEP。

---

## 0. 结论先行

1. **三科都不缺广度**：point/topic KP 完全缺失 = 0，所有 KP 至少有一节 basic。
2. **缺的是深度**：字符 < 800 的 KP，os 有 **9** 个、cn 有 **4** 个、ds 有 **2** 个。
3. **优先级：os > cn > ds**。os 的文件系统与内存管理是重灾区（5 个 KP < 700 字）。
4. **本地已有可复用语料**：你之前下载的 `CS-Xmind-Note` 覆盖了 ds/os/cn 三科，
   `cs408-master/DS` 覆盖 ds。**这部分不需要重新下载**，我可以直接取事实。

---

## 1. 薄弱 KP 清单（扩充目标）

### os（9 个，优先级最高）

| KP | 当前字数 | 缺什么 |
|---|---:|---|
| `os.file.physical` 文件物理结构 | 341 | 连续/链接/索引三种分配的对比、inode 与 FAT 的差别 |
| `os.process.monitor` 管程 | 418 | 管程与信号量的区别、条件变量、Hoare/Mesa 语义 |
| `os.overview.feature` 基本特征 | 531 | 并发/共享/虚拟/异步的判别与关系 |
| `os.memory.tlb` TLB 快表 | 599 | TLB 命中率、与 Cache 的查找顺序、多级页表下的 TLB |
| `os.file.logical` 文件逻辑结构 | 675 | 顺序/索引/索引顺序文件的适用场景 |
| `os.file.disk_free_space` 磁盘空闲空间管理 | 683 | 位示图/空闲表/成组链接的对比 |
| `os.memory.segmentation` 分段管理 | 708 | 段表、段页式、与分页的区别 |
| `os.memory.page_replace` 页面置换算法 | 780 | OPT/FIFO/LRU/Clock 的过程与 Belady 异常 |
| `os.memory.partition` 分区分配 | 788 | 首次/最佳/最坏/邻近适应的对比 |

### cn（4 个）

| KP | 当前字数 | 缺什么 |
|---|---:|---|
| `cn.network.ip_forward` IP 转发与分片 | 360 | 分片字段计算、MTU、重组、转发流程 |
| `cn.network.arp` ARP | 741 | ARP 请求/应答、缓存、跨网段解析 |
| `cn.application.ftp` FTP | 773 | 主动/被动模式、双连接 |
| `cn.physical.medium` 传输介质 | 774 | 双绞线/同轴/光纤/无线的适用场景 |

### ds（2 个，优先级最低）

| KP | 当前字数 | 缺什么 |
|---|---:|---|
| `ds.stack_queue.match` 括号匹配 | 433 | 栈的应用、匹配过程、复杂度 |
| `ds.linear.list` 线性表概念 | 779 | 顺序与链式存储的对比、适用场景 |

---

## 2. 公开来源清单

### 档 A｜开放许可，推荐优先下载

| # | 来源 | 链接 | 许可 | 覆盖 |
|---|---|---|---|---|
| A1 | 中文维基百科（三科词条群） | <https://zh.wikipedia.org/> | **CC BY-SA 4.0** | 三科全部薄弱 KP |
| A2 | 英文维基百科 / Wikibooks | <https://en.wikibooks.org/wiki/Operating_Systems> · <https://en.wikibooks.org/wiki/Data_Structures> | CC BY-SA 4.0 | os 文件系统、ds 结构 |
| A3 | **OSTEP**（Operating Systems: Three Easy Pieces） | <https://pages.cs.wisc.edu/~remzi/OSTEP/> | 免费在线 PDF（**非商业**） | os 内存、进程、文件系统，深度最好 |
| A4 | OpenDSA（数据结构开放教材） | <https://opendsa-server.cs.vt.edu/> | CC BY-NC-SA | ds 树、图、排序、查找 |
| A5 | MIT OCW 6.033 Computer System Engineering | <https://ocw.mit.edu/courses/6-033-computer-system-engineering-spring-2018/> | CC BY-NC-SA 4.0 | os 并发、文件系统、网络分层 |
| A6 | MIT OCW 6.006 Introduction to Algorithms | <https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/> | CC BY-NC-SA 4.0 | ds 算法与复杂度 |

### 档 B｜授权受限（可下载作研究参考，不整段复制）

| # | 来源 | 链接 | 说明 |
|---|---|---|---|
| B1 | CS-Xmind-Note（**本地已有**） | `data/corpus_raw/co/reference/CS-Xmind-Note-master/` | 含 ds/os/cn 三科 Markdown，README 禁止改编 |
| B2 | cs408-master（**本地已有**） | `data/corpus_raw/co/reference/cs408-master/DS/` | 数据结构笔记与代码 |
| B3 | 王道 / 汤小丹 / 谢希仁教材 PDF | 不列下载链接 | 出版社版权；若你有合法副本可作事实校验 |
| B4 | 中国大学 MOOC / 学堂在线 | 按需检索 | 版权归开课方 |

> **档 B 使用方式**：只取"公式、参数、对比表、易混点"这类事实，表达由我重写；
> 原文不进入 `knowledge/`，原始文件留在 `data/`（gitignore）。

---

## 3. 按 KP 的词条映射表

> 中文维基存在繁简/重定向差异，**用 API 的 `titles` 参数取词**，不要手写 URL。

### os

| KP | 建议词条 |
|---|---|
| `os.file.physical` | 文件系统、inode、文件分配表、连续分配、链式分配、索引分配 |
| `os.process.monitor` | 管程、条件变量、信号量 |
| `os.overview.feature` | 操作系统、并发计算、资源共享 |
| `os.memory.tlb` | 转译后备缓冲区、分页、页表 |
| `os.file.logical` | 文件系统、文件 |
| `os.file.disk_free_space` | 空闲空间管理、位图、文件系统 |
| `os.memory.segmentation` | 内存分段、分段错误、分页 |
| `os.memory.page_replace` | 页面置换算法、最佳置换算法、LRU、Belady 异常 |
| `os.memory.partition` | 动态内存分配、内存碎片 |

### cn

| KP | 建议词条 |
|---|---|
| `cn.network.ip_forward` | IP分片、最大传输单元、IP地址、路由 |
| `cn.network.arp` | 地址解析协议、ARP欺骗 |
| `cn.application.ftp` | 文件传输协议、主动模式、被动模式 |
| `cn.physical.medium` | 传输介质、双绞线、同轴电缆、光纤、无线电 |

### ds

| KP | 建议词条 |
|---|---|
| `ds.stack_queue.match` | 栈、括号匹配 |
| `ds.linear.list` | 线性表、数组、链表 |

### 批量下载命令（Git Bash）

```bash
mkdir -p data/corpus_raw/os/wiki data/corpus_raw/cn/wiki data/corpus_raw/ds/wiki

curl -sS -G "https://zh.wikipedia.org/w/api.php" \
  --data-urlencode "action=query" --data-urlencode "prop=extracts" \
  --data-urlencode "explaintext=1" --data-urlencode "redirects=1" \
  --data-urlencode "format=json" \
  --data-urlencode "titles=文件系统|inode|文件分配表|管程|条件变量|信号量|操作系统|并发计算|转译后备缓冲区|分页|页表|内存分段|页面置换算法|最佳置换算法|LRU|动态内存分配|内存碎片" \
  -o data/corpus_raw/os/wiki/batch_01.json

curl -sS -G "https://zh.wikipedia.org/w/api.php" \
  --data-urlencode "action=query" --data-urlencode "prop=extracts" \
  --data-urlencode "explaintext=1" --data-urlencode "redirects=1" \
  --data-urlencode "format=json" \
  --data-urlencode "titles=IP分片|最大传输单元|地址解析协议|文件传输协议|传输介质|双绞线|同轴电缆|光纤" \
  -o data/corpus_raw/cn/wiki/batch_01.json
```

> 注意：本机命令行访问外网曾出现 `CONNECT tunnel failed 502`，若上述命令失败，
> 用浏览器逐条打开词条另存为 `.html` / `.txt` 即可。

---

## 4. 交接约定

### 4.1 放哪里

```text
data/corpus_raw/
├── os/
│   ├── wiki/        中文维基词条
│   ├── ostep/       OSTEP 章节 PDF（可选）
│   └── reference/   本地已有 CS-Xmind-Note 操作系统（可复制过来）
├── cn/
│   ├── wiki/
│   └── reference/
└── ds/
    ├── wiki/
    ├── opendsa/     OpenDSA 章节（可选）
    └── reference/
```

`data/` 已被 `.gitignore` 覆盖，原始语料不进版本库。

### 4.2 我会做什么

1. 盘点 + 按 KP 归类；
2. 按 `basic-writing.md` / `advanced` 契约重写，补进对应层的薄弱 KP；
3. 校验（`parse_fails=0`）→ 增量入库 → 查重复 chunk → 重录六份基线；
4. 跑 `retrieval_gate` 六口径，确认不退化。

### 4.3 预期产出

| 科 | 预计补 | 目标 |
|---|---:|---|
| os | 9 个 KP × 1–2 节 | 全部 KP ≥ 800 字 |
| cn | 4 个 KP × 1 节 | 同上 |
| ds | 2 个 KP × 1 节 | 同上 |

合计约 **15–20 节**，预计新增 8,000–10,000 字。

---

## 5. 合规提示

- 中文维基 CC BY-SA 4.0：可改编，需署名并以相同方式共享；若项目不采用 SA，
  只取事实、表达全部重写。
- OSTEP 免费在线但**非商业**；OpenDSA / MIT OCW 为 CC BY-NC-SA，同样限非商业。
- 无 LICENSE 的仓库（如 CS-Xmind-Note）默认保留所有权利，只可作事实参考。
- 原始文件一律留在 `data/`，不提交、不随镜像打包。
