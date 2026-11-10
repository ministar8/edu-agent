# 存储与 Cache · 解题能力

> domain_kp: co.storage
> document_id: advanced-co-storage
> kb_depth: advanced
> doc_role: method

## 本章解决什么

- Cache 映射与地址划分
- 命中率与 AMAT
- 替换/写策略
- 多体交叉与虚拟存储

---

## Cache 地址划分与映射

> section_id: advanced-co-storage-cache_mapping
> kp_ids: [co.storage.cache_mapping, co.storage.cache]
> primary_kp: co.storage.cache_mapping
> topic_tags: [计算, 分析]
> scope: single
> difficulty: 3

**识别信号**：给地址位数、块大小、Cache 容量，求标记/组号/块内地址位数。

**方法步骤**：

1. **直接映射**：地址 = 标记 + 行号 + 块内；行数 = C/B  
2. **全相联**：标记 = 块号；组号无  
3. **组相联**：地址 = 标记 + 组号 + 块内；组数 = 行数/路数  
4. 位数：块内 `log2 B`，行/组号 `log2(行数或组数)`，剩余为标记  

**易错点**：

- 组数与行数混（r 路组相联）  
- 按字节还是按字编址  
- 标记位忘了减  

**变式**：判断命中某地址在第几行；求标记位宽。

---

## 命中率与 AMAT

> section_id: advanced-co-storage-cache_amat
> kp_ids: [co.storage.cache, co.storage.hierarchy]
> primary_kp: co.storage.cache
> topic_tags: [计算, 选择]
> scope: single
> difficulty: 2

**识别信号**：求平均访问时间、比较两种 Cache 方案。

**方法步骤**：

1. **AMAT** = `t_cache + (1-h) × t_penalty`（或含多级）  
2. 多级：`AMAT = t1 + (1-h1)×(t2 + (1-h2)×t_mem)`  
3. 用命中率代入比较，注意时间单位一致  

**AMAT 公式**：`AMAT = 命中时间 + 缺失率 × 缺失代价`。命中时间是从 Cache 取数的时间，缺失代价是从下一级取数并填入的时间。

**多级 Cache 的 AMAT**：`AMAT = L1命中时间 + L1缺失率 × (L2命中时间 + L2缺失率 × 主存访问时间)`，逐级嵌套。

**三个影响因素的权衡**：容量增大 → 缺失率降但命中时间升；块增大 → 空间局部性利用好但缺失代价升；相联度增大 → 冲突缺失降但比较时间升。

**与虚存的类比**：两者都靠局部性、都有"命中/缺失"、都用 AMAT 衡量；区别在**缺失代价**（Cache 缺失是几十纳秒，缺页是几毫秒）与**替换策略的精度要求**。

**易错点**：

- 把缺失率当命中率  
- 惩罚时间含主存访问  
- 多级公式括号错  

**变式**：给访问序列算实际命中率；求达到某 AMAT 的 h。

---

## 替换与写策略

> section_id: advanced-co-storage-cache_replace_write
> kp_ids: [co.storage.cache_replace, co.storage.cache_write]
> primary_kp: co.storage.cache_replace
> topic_tags: [选择, 分析]
> scope: single
> difficulty: 2

**识别信号**：LRU/FIFO/OPT 替换哪一块；写回/写直达与一致性。

**方法步骤**：

1. **OPT**：换出未来最久不用  
2. **FIFO**：换出最早进入  
3. **LRU**：换出最久未使用  
4. **写直达**：同时写主存；**写回**：脏块换出才写  

**易错点**：

- LRU 与 FIFO 在序列题结果不同  
- 写回需脏位  
- 全相联才可任意替换，直接映射无选择  

**变式**：给访问串画 Cache 内容；比较缺页/缺失次数。

---

## 多体交叉与主存

> section_id: advanced-co-storage-main_memory
> kp_ids: [co.storage.main_memory, co.storage.hierarchy]
> primary_kp: co.storage.main_memory
> topic_tags: [计算, 选择]
> scope: single
> difficulty: 2

**识别信号**：低位交叉存取带宽、DRAM 刷新、容量扩展。

**方法步骤**：

1. **n 体低位交叉**：连续地址连续模块，可流水出字  
2. **带宽**与模 n 地址映射  
3. **容量扩展**：位扩展/字扩展/字位同时  
4. 存取周期与总线周期关系  

**多体交叉存储器的两种编址**：

| 方式 | 编址 | 效果 |
|---|---|---|
| **低位交叉** | 连续地址分布在**不同体** | 连续访问可并行，**提高带宽** |
| 高位交叉 | 连续地址在同一体 | 扩容方便，不提高带宽 |

**低位交叉的带宽计算**：设 m 个体、每个体存取周期 T、总线传送周期 τ。若 `m ≥ T/τ`，连续读取 m 个字的时间约为 `T + (m−1)τ`，而非 `mT`——带宽提升接近 m 倍。

**主存容量的计算**：`容量 = 存储单元数 × 每单元位数`；地址线位数决定单元数（`2^地址线`），数据线位数决定每单元位数。芯片扩展时：**位扩展**增加字长（数据线并联），**字扩展**增加容量（地址线译码）。

**易错点**：

- 低位交叉与高位交叉地址映射反  
- 字扩展时片选地址位  
- 把存储周期当存取时间  

**变式**：求最大带宽；算芯片数量。

---

## 层次存储与局部性

> section_id: advanced-co-storage-hierarchy_loc
> kp_ids: [co.storage.hierarchy, co.storage.cache]
> primary_kp: co.storage.hierarchy
> topic_tags: [分析, 选择]
> scope: single
> difficulty: 2

**识别信号**：局部性原理；层次结构动机；等效访问时间。

**方法步骤**：

1. **时间局部性**：最近访问再访问；**空间局部性**：邻近地址  
2. **层次**：寄存器→Cache→主存→辅存；容量↑ 速度↓ 成本↓  
3. **等效访问**看命中率加权  
4. 虚拟存储在主存–辅存，Cache 在 CPU–主存  

**易错点**：

- 局部性不是「一定」  
- 把虚存与 Cache 层次混  
- 多级 Cache 命中率是复合概率  

**变式**：说明循环程序局部性；算二级 Cache AMAT。

---

## 外存储器的容量与存取时间

> section_id: advanced-co-storage-external
> kp_ids: [co.storage.external]
> primary_kp: co.storage.external
> topic_tags: [计算, 分析]
> scope: single
> difficulty: 3

**识别信号**：给盘面数、磁道数、扇区数求磁盘容量；求平均存取时间；问"寻道时间与旋转延迟哪个占主导"；比较磁盘与 SSD 的特性。

**方法步骤**：

1. **算容量**：`容量 = 盘面数 × 每面磁道数 × 每道扇区数 × 扇区大小`。注意"盘面数"通常等于"记录面数"，双面盘要算 2 面。
2. **算平均存取时间**：`T = 平均寻道时间 + 平均旋转延迟 + 传输时间`。
   - 平均旋转延迟 = **半圈时间** = `60 ÷ 转速 ÷ 2`（秒）；
   - 传输时间 = `数据量 ÷ 传输速率`。
3. **算传输速率**：`速率 = 每道字节数 × 转速`（每秒转多少圈就传多少道）。
4. **比较 SSD**：SSD 无机械部件，**没有寻道与旋转延迟**，随机访问快几个数量级；但写入有擦除开销，寿命受擦写次数限制。

**数值例子**（4 个盘面、每面 1000 磁道、每道 64 扇区、每扇区 512 B）：

- 容量 = `4 × 1000 × 64 × 512 B = 131,072,000 B ≈ 125 MB`
- 若转速 7200 rpm：平均旋转延迟 = `60 ÷ 7200 ÷ 2 = 4.17 ms`
- 若平均寻道 8 ms、传输 0.1 ms：平均存取时间 ≈ `8 + 4.17 + 0.1 ≈ 12.3 ms`

**易错点**：

- **平均旋转延迟取半圈**，不是一圈——平均要转半圈才能到目标扇区。
- **容量计算别漏盘面数**：单盘片双面是 2 个记录面。
- **寻道时间占主导**：机械磁盘的随机访问瓶颈在寻道，顺序访问才接近传输速率。
- **SSD 的"随机写放大"**：擦除块大于写入页，小随机写会触发整块搬移。
- **磁盘地址的三元组**：柱面号（磁道号）、盘面号、扇区号，不是"盘面-磁道-扇区"的任意顺序。

**变式**：求磁盘容量；求平均存取时间；求传输速率；比较顺序与随机访问的差异；说明 SSD 为什么随机访问快。
