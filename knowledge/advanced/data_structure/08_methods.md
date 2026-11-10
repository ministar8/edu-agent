# 核心算法方法 · 解题能力

> domain_kp: ds
> document_id: advanced-ds-ext
> kb_depth: advanced
> doc_role: method
> sources: 依据公开事实（KMP、B 树、最短路径、排序稳定性、哈夫曼）编写；表达为本项目重写
> note: 补齐 ds 的 L2 方法层薄弱项；本头部不属于任何 section

## KMP 的 next 数组

> section_id: advanced-ds-ext-kmp_next
> kp_ids: [ds.string.kmp, ds.string.match]
> primary_kp: ds.string.kmp
> topic_tags: [计算, 分析]
> scope: single
> difficulty: 4

**识别信号**：给出模式串，要求写 `next` 或 `nextval` 数组，或求某趟匹配的比较次数。

**方法步骤**：

1. `next[j]` = 模式串前 j-1 个字符中，最长相等前后缀的长度 + 1；`next[1] = 0`。
2. 手算时对每个位置，找"前缀 = 后缀"的最长长度，再 +1。
3. `nextval` 优化：若 `P[j] == P[next[j]]`，则 `nextval[j] = nextval[next[j]]`，否则等于 `next[j]`。
4. 匹配时主串指针不回退，失配则 `j = next[j]` 继续比较。
5. 比较次数按"主串指针移动次数 + 失配跳转次数"统计。

**易错点**：

- 下标从 0 开始时，`next` 整体差 1。
- 把"最长相等前后缀长度"直接当 `next`，忘记 +1。
- `nextval` 只在字符相同时才继承，条件写反。

**变式**：给 `ababaa` 写 `next` 与 `nextval`；求匹配一趟的比较次数；问 KMP 相比朴素匹配省在哪。

---

## B 树的查找与插入

> section_id: advanced-ds-ext-btree
> kp_ids: [ds.search.b_tree, ds.search.b_plus_tree]
> primary_kp: ds.search.b_tree
> topic_tags: [计算, 分析]
> scope: single
> difficulty: 4

**识别信号**：给出阶数 m 与关键字插入序列，要求画出插入后的 B 树，或求树高、最少关键字数。

**方法步骤**：

1. m 阶 B 树：每个结点最多 m 棵子树、m-1 个关键字；根至少 2 棵子树，其余结点至少 ⌈m/2⌉ 棵。
2. 插入：按大小找到叶子位置插入；若关键字数超过 m-1，则分裂。
3. 分裂：取中间关键字上移到父结点，左右两半成为两个结点。
4. 父结点若也溢出，继续向上分裂，直到根；根分裂则树高 +1。
5. B+ 树：所有关键字都出现在叶子，叶子间用指针串联，非叶结点只作索引。

**易错点**：

- 把"m 阶"理解为"最多 m 个关键字"（应为 m-1）。
- 分裂时上移的不是中间关键字。
- 混淆 B 树与 B+ 树的查找终止位置（B+ 树必须到叶子）。

**变式**：给 5 阶树插入序列画最终结构；求含 n 个关键字的树高范围；问 B+ 树为何更适合范围查询。

---

## 最短路径算法的选择

> section_id: advanced-ds-ext-shortest_path
> kp_ids: [ds.graph.shortest_path]
> primary_kp: ds.graph.shortest_path
> topic_tags: [计算, 选择]
> scope: single
> difficulty: 3

**识别信号**：给出带权图与源点，要求求最短路径，或根据权值特征选择算法。

**方法步骤**：

1. 单源、权非负：Dijkstra，每次选当前距离最小的未确定顶点，松弛其邻边。
2. 单源、含负权（无负环）：Bellman-Ford，做 n-1 轮松弛。
3. 多源（任意两点）：Floyd，三重循环 `k` 在最外层。
4. 判断依据：源点个数 + 是否有负权 + 数据规模。
5. 复杂度：Dijkstra O(n²)（邻接矩阵）、Floyd O(n³)、Bellman-Ford O(nm)。

**易错点**：

- 用 Dijkstra 处理负权边，得到错误结果。
- Floyd 把 `k` 放在最内层，破坏"经过前 k 个点"的递推含义。
- 松弛时用 `dist[u] + w` 与 `dist[v]` 比较的方向写反。

**变式**：给图求从 A 出发的最短路径表；问为何 Dijkstra 不能处理负权；给稀疏图选实现方式。

---

## 排序算法的稳定性与选择

> section_id: advanced-ds-ext-sort_choice
> kp_ids: [ds.sort.quick_sort, ds.sort.heap, ds.sort.merge, ds.sort.insertion]
> primary_kp: ds.sort.quick_sort
> topic_tags: [选择, 分析]
> scope: cross
> difficulty: 3

**识别信号**：给出场景（要求稳定、数据规模、初始有序度、是否链表），要求选择排序算法，或判断某趟排序结果。

**方法步骤**：

1. 稳定：直接插入、冒泡、归并、基数；不稳定：快排、堆排、简单选择、希尔。
2. 时间：快排平均 O(n log n)、最坏 O(n²)；堆排与归并稳定在 O(n log n)。
3. 空间：归并 O(n)；快排 O(log n)（递归栈）；堆排 O(1)。
4. 初始有序度高时，插入排序接近 O(n)；快排退化为 O(n²) 的风险最高。
5. 链表适合归并排序（无需随机访问）；数据量大且要求最坏可控时选堆排。

**易错点**：

- 认为快排"总是最快"——最坏情况与初始有序度有关。
- 把堆排当作稳定排序。
- 忽略归并排序的 O(n) 额外空间。

**变式**：给序列写快排一趟结果；问哪种排序适合几乎有序的数据；问外部排序为何用归并。

---

## 哈夫曼编码的构造

> section_id: advanced-ds-ext-huffman
> kp_ids: [ds.tree.huffman]
> primary_kp: ds.tree.huffman
> topic_tags: [计算, 分析]
> scope: single
> difficulty: 3

**识别信号**：给出字符权值，要求构造哈夫曼树、写编码、求带权路径长度 WPL。

**方法步骤**：

1. 把每个权值看作单结点树，放入集合。
2. 每次取两个最小权值合并，新结点权值为二者之和，放回集合。
3. 重复直到只剩一棵树；左分支记 0、右分支记 1（或相反，需与题目约定一致）。
4. 编码 = 从根到叶的路径；WPL = Σ(权值 × 该叶深度)。
5. 校验：WPL 也等于所有非叶结点权值之和。

**易错点**：

- 合并后忘记把新结点放回集合并重新排序。
- 编码方向与题目约定相反。
- WPL 用叶子权值乘"边数"时数错层数。

**变式**：给 5 个权值构造树并写编码；用"非叶结点权值和"验算 WPL；问哈夫曼编码为何是前缀码。
