# 存储层次与 I/O 代码实现

> document_id: code-co-storage_io
> kb_depth: code
> doc_role: code
> subject: co
> sources: 依据公开事实（Cache 查找、写策略、页表转换、中断与 DMA 流程）编写；代码为本项目原创示例
> note: P1 补编，覆盖 code 层缺失的存储与 I/O 相关 KP；本头部不属于任何 section

## 存储层次

### 直接映射 Cache 查找

> section_id: code-co-storage_io-cache_lookup
> kp_ids: [co.storage.cache]
> primary_kp: co.storage.cache

索引定位唯一行，标记比较加有效位判定命中，块内偏移选中具体字。

```c
#include <stdint.h>

#define CACHE_LINES 64          /* 2^6 行 */
#define BLOCK_WORDS 4           /* 每块 4 个字 */

typedef struct {
    uint32_t tag;
    int      valid;
    uint32_t data[BLOCK_WORDS];
} Line;

static Line cache[CACHE_LINES];

/* 返回 1 命中并写出数据，0 缺失 */
int lookup(uint32_t addr, uint32_t *out) {
    uint32_t offset = addr % BLOCK_WORDS;                    /* 块内偏移 */
    uint32_t line   = (addr / BLOCK_WORDS) % CACHE_LINES;    /* 行号 */
    uint32_t tag    = addr / (BLOCK_WORDS * CACHE_LINES);    /* 标记 */

    if (cache[line].valid && cache[line].tag == tag) {
        *out = cache[line].data[offset];
        return 1;                                            /* 标记相等且有效 */
    }
    return 0;
}

/* 缺失时从主存装入整块，并置有效位 */
void fill(uint32_t addr) {
    uint32_t line = (addr / BLOCK_WORDS) % CACHE_LINES;
    uint32_t base = (addr / (BLOCK_WORDS * CACHE_LINES)) * BLOCK_WORDS * CACHE_LINES
                  + line * BLOCK_WORDS;
    cache[line].tag   = addr / (BLOCK_WORDS * CACHE_LINES);
    cache[line].valid = 1;
    for (int i = 0; i < BLOCK_WORDS; ++i) cache[line].data[i] = mem_read(base + i);
}
```

### 写回与写直达

> section_id: code-co-storage_io-write_policy
> kp_ids: [co.storage.cache_write]
> primary_kp: co.storage.cache_write

写回只在脏块换出时写主存；写直达每次写都同步主存。脏位是写回策略的必要状态。

```c
#include <stdint.h>

typedef struct {
    uint32_t tag;
    int      valid;
    int      dirty;          /* 写回策略：载入后是否被修改 */
    uint32_t data;
} WLine;

/* 写命中：write_back=1 走写回，0 走写直达 */
void write_hit(WLine *l, uint32_t v, int write_back) {
    l->data = v;
    if (write_back) {
        l->dirty = 1;                 /* 只改 Cache，等换出时再写主存 */
    } else {
        mem_write(l->tag, v);         /* 写直达：同时更新主存 */
    }
}

/* 换出：仅脏块需要写回 */
void evict(WLine *l) {
    if (l->valid && l->dirty) mem_write(l->tag, l->data);
    l->valid = 0;
    l->dirty = 0;
}

/* 写缺失：write_allocate=1 先调入再写，否则直接写主存 */
void write_miss(uint32_t addr, uint32_t v, int write_allocate, int write_back) {
    if (write_allocate) {
        fill_line(addr);              /* 先读入整块 */
        write_hit(find_line(addr), v, write_back);
    } else {
        mem_write(addr, v);           /* 非写分配：绕过 Cache */
    }
}
```

### 两级页表地址转换

> section_id: code-co-storage_io-page_walk
> kp_ids: [co.storage.virtual_memory]
> primary_kp: co.storage.virtual_memory

虚地址拆成两级索引加页内偏移；任一级有效位为 0 即缺页。

```c
#include <stdint.h>

#define PAGE_OFF_BITS 12
#define IDX_BITS      10
#define PAGE_MASK     0xFFFu

/* 简化模型：pgdir 存二级页表基址（页框号），pgtab 为二级页表数组 */
uint32_t translate(uint32_t va, const uint32_t *pgdir, const uint32_t *pgtab) {
    uint32_t off = va & PAGE_MASK;                       /* 页内偏移，原样保留 */
    uint32_t i1  = (va >> PAGE_OFF_BITS) & 0x3FFu;       /* 一级索引 */
    uint32_t i2  = (va >> (PAGE_OFF_BITS + IDX_BITS)) & 0x3FFu;  /* 二级索引 */

    uint32_t pde = pgdir[i2];
    if ((pde & 1u) == 0) return 0xFFFFFFFFu;             /* 一级缺页 */

    uint32_t pte = pgtab[((pde >> PAGE_OFF_BITS) << IDX_BITS) + i1];
    if ((pte & 1u) == 0) return 0xFFFFFFFFu;             /* 二级缺页 */

    return (pte & ~PAGE_MASK) | off;                     /* 页框号 + 偏移 */
}
```

## 异常与 I/O

### 中断向量与优先级

> section_id: code-co-storage_io-interrupt_vector
> kp_ids: [co.io.interrupt_io]
> primary_kp: co.io.interrupt_io

在指令边界检测请求，按优先级判优后取向量跳转；屏蔽字决定能否被更高优先级打断。

```c
#include <stdint.h>

typedef struct {
    int  irq;
    int  priority;               /* 数值越大优先级越高 */
    void (*handler)(void);
} IrqEntry;

static const IrqEntry vector_table[] = {
    {0, 1, timer_isr},
    {1, 3, disk_isr},
    {2, 2, net_isr},
};
#define IRQ_N ((int)(sizeof(vector_table) / sizeof(vector_table[0])))

static volatile int pending[IRQ_N];
static uint32_t     irq_mask;    /* 1 表示屏蔽该源 */

void irq_dispatch(void) {
    int best = -1;
    for (int i = 0; i < IRQ_N; ++i) {
        if (!pending[i] || (irq_mask & (1u << vector_table[i].irq))) continue;
        if (best < 0 || vector_table[i].priority > vector_table[best].priority) best = i;
    }
    if (best >= 0) {
        pending[best] = 0;
        vector_table[best].handler();   /* 保存现场由入口代码完成 */
    }
}
```

### 异常现场保存与返回

> section_id: code-co-storage_io-exception_context
> kp_ids: [co.cpu.exception]
> primary_kp: co.cpu.exception

缺页等异常返回并重新执行触发指令；外部中断返回到下一条指令，二者保存的 PC 不同。

```c
#include <stdint.h>

typedef struct {
    uint32_t pc;
    uint32_t psr;
} Context;

/* fault=1 表示异常：保存当前指令 PC，处理完重试 */
Context save_context(uint32_t cur_pc, uint32_t next_pc, uint32_t psr, int fault) {
    Context c;
    c.pc  = fault ? cur_pc : next_pc;   /* 异常重试，中断继续 */
    c.psr = psr;
    return c;
}

void restore_context(const Context *c, uint32_t *pc, uint32_t *psr) {
    *pc  = c->pc;
    *psr = c->psr;
}

/* 处理程序入口：按异常类型取向量，保存现场后跳转 */
void trap_handler(int type, uint32_t cur_pc, uint32_t next_pc, uint32_t psr) {
    Context c = save_context(cur_pc, next_pc, psr, type != IRQ_EXTERNAL);
    uint32_t pc, new_psr;
    restore_context(&c, &pc, &new_psr);
    jump_to(vector_of(type), pc, new_psr);
}
```

### DMA 传输模拟

> section_id: code-co-storage_io-dma_transfer
> kp_ids: [co.io.dma]
> primary_kp: co.io.dma

初始化后由控制器自增地址、递减计数；周期窃取只在 CPU 不访存的周期插入一个 DMA 周期。

```c
#include <stdint.h>

typedef struct {
    uint32_t src;      /* 设备或主存起始地址 */
    uint32_t dst;      /* 主存或设备起始地址 */
    uint32_t count;    /* 剩余传送字数 */
    int      dir;      /* 0: 设备->主存, 1: 主存->设备 */
    int      mode;     /* 0: 周期窃取, 1: 成组传送 */
} DmaDesc;

/* 单字搬运：地址自增、计数递减 */
int dma_step(DmaDesc *d) {
    if (d->count == 0) return 0;
    if (d->dir == 0) mem[d->dst++] = dev_read();
    else             dev_write(mem[d->src++]);
    d->count--;
    return 1;
}

/* 成组传送：整批独占总线；周期窃取：每个空闲总线周期走一步 */
void dma_run(DmaDesc *d) {
    if (d->mode == 1) {
        bus_request();                       /* 申请并独占总线 */
        while (dma_step(d)) { /* 每周期一字 */ }
        bus_release();
        raise_irq(DMA_DONE);                 /* 结束后中断通知 CPU */
    } else {
        while (d->count) {
            if (bus_idle()) dma_step(d);     /* 偷一个空闲周期 */
            cpu_cycle();
        }
        raise_irq(DMA_DONE);
    }
}
```
