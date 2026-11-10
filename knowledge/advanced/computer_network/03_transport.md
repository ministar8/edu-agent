# 传输层 · 解题能力

> domain_kp: cn.transport
> document_id: advanced-cn-transport
> kb_depth: advanced
> doc_role: method

## 本章解决什么

- TCP 三次握手/四次挥手
- 流量控制与拥塞窗口
- 序号确认与超时
- UDP 特点

---

## TCP 连接建立与释放

> section_id: advanced-cn-transport-handshake
> kp_ids: [cn.transport.tcp_handshake, cn.transport.tcp]
> primary_kp: cn.transport.tcp_handshake
> topic_tags: [计算, 分析]
> scope: single
> difficulty: 3

**识别信号**：给三次握手的序号要求补全缺失字段；问"为什么是三次不是两次"；问 TIME_WAIT 的作用与时长；给抓包图判断处于哪个状态。

**方法步骤**：

1. **三次握手**：
   - 客户端发 `SYN=1, seq=x`（进入 SYN-SENT）；
   - 服务端回 `SYN=1, ACK=1, seq=y, ack=x+1`（进入 SYN-RCVD）；
   - 客户端回 `ACK=1, seq=x+1, ack=y+1`（双方进入 ESTABLISHED）。
   **序号消耗**：SYN 占 1 个序号，所以确认号是 `seq+1`；纯 ACK 不占序号。
2. **为什么必须三次**：两次无法让服务端确认"客户端收到了我的 SYN"。若只用两次，一个滞留在网络中的旧 SYN 到达后，服务端会单方面建立连接并分配资源，而客户端根本不认，造成资源浪费。第三次 ACK 让服务端确认双向可达。
3. **四次挥手**：
   - 主动方发 `FIN=1, seq=u`（FIN-WAIT-1）；
   - 被动方回 `ACK=1, ack=u+1`（CLOSE-WAIT），此时**半关闭**：被动方还能继续发数据；
   - 被动方数据发完，发 `FIN=1, seq=w`（LAST-ACK）；
   - 主动方回 `ACK=1, ack=w+1`（TIME-WAIT），等 2MSL 后关闭。
4. **TIME_WAIT 的作用**：① 保证最后一个 ACK 能到达（丢了可重传）；② 让本连接的旧报文在网络中消失，避免影响后续同端口的新连接。时长 **2MSL**（报文最大生存时间的两倍）。

**数值例子**：客户端 `seq=1000` → 服务端 `ack=1001, seq=2000` → 客户端 `ack=2001, seq=1001`。若第三次握手的 ACK 丢失，服务端会重传 SYN+ACK，客户端再回一次 ACK。

**易错点**：

- **SYN 和 FIN 各占 1 个序号，纯 ACK 不占**：算确认号时容易漏掉。
- **三次握手不是为了"同步两次序号"**：核心是防止旧连接的请求造成资源浪费。
- **四次挥手不能合并成三次**（除特殊情况）：被动方收到 FIN 时可能还有数据要发，ACK 与 FIN 不能合并。
- **TIME_WAIT 出现在主动关闭方**，不是被动方。
- **半关闭状态**下被动方仍可发数据，这是 TCP 全双工的体现。

**变式**：补全握手/挥手的序号字段；问某状态下收到某报文会转到哪；求 TIME_WAIT 时长；说明为什么是三次握手；判断抓包图中连接处于哪个阶段。

---

## 流量控制与拥塞控制

> section_id: advanced-cn-transport-congestion
> kp_ids: [cn.transport.tcp_flow, cn.transport.tcp_congestion]
> primary_kp: cn.transport.tcp_congestion
> topic_tags: [计算, 分析]
> scope: single
> difficulty: 3

**识别信号**：给初始 cwnd 与 ssthresh，问若干轮 RTT 后 cwnd 的值；给"第几轮发生超时"或"收到三个重复 ACK"，问后续窗口变化与发送轮次；比较 Tahoe 与 Reno 的差异。

**方法步骤**：

1. **先定实际发送窗口**：`发送窗口 = min(cwnd, rwnd)`。rwnd 由接收方通告，cwnd 由发送方按拥塞情况调整，两者取小。
2. **慢开始阶段**（`cwnd < ssthresh`）：每经过一个 RTT，cwnd **翻倍**（1→2→4→8…）。名为"慢"，实际是每 RTT 指数增长。
3. **拥塞避免阶段**（`cwnd ≥ ssthresh`）：每经过一个 RTT，cwnd **加 1 个 MSS**，线性增长。
4. **超时的处理**：`ssthresh = cwnd / 2`，`cwnd = 1`，**回到慢开始**重新指数增长。
5. **收到三个重复 ACK 的处理**：`ssthresh = cwnd / 2`。此后分两种实现——**Tahoe** 令 `cwnd = 1` 回慢开始；**Reno** 令 `cwnd = ssthresh` 直接进入**快恢复**，跳过慢开始，之后线性增长。

**数值推演**（初始 `cwnd = 1`、`ssthresh = 8`，单位 MSS）：

| RTT | 阶段 | cwnd |
|---:|---|---:|
| 1 | 慢开始 | 1 |
| 2 | 慢开始 | 2 |
| 3 | 慢开始 | 4 |
| 4 | 慢开始（达到 ssthresh） | 8 |
| 5 | 拥塞避免 | 9 |
| 6 | 拥塞避免 | 10 |
| 7 | 拥塞避免 | 11 |
| 8 | 拥塞避免 | 12 ← 此处发生超时 |

超时后：`ssthresh = 12 / 2 = 6`、`cwnd = 1`，重新慢开始 → 1、2、4、8（8 ≥ 6，转拥塞避免）→ 9、10…

若第 8 轮不是超时而是收到三个重复 ACK：Reno 下 `ssthresh = 6`、`cwnd = 6`（快恢复），下一轮直接 7、8、9…，**不回到 1**；Tahoe 下仍 `cwnd = 1`。

**易错点**：

- **超时与三重复 ACK 的处理不同**：超时最严厉（cwnd→1），三重复 ACK 只减半。混用会算错后续所有轮次。
- **ssthresh 的基准是"事件发生时的 cwnd"**，不是上一轮的 ssthresh，也不是初始 ssthresh。
- **达到 ssthresh 的那一轮仍属慢开始**，下一轮才开始线性增长。
- **rwnd 与 cwnd 是两个独立机制**：rwnd 防接收方缓冲区溢出（流量控制），cwnd 防网络拥塞（拥塞控制），实际窗口取两者较小值。
- **单位是 MSS 不是字节**：题目若给字节，要先换算成 MSS 再套规则。

**变式**：给丢包轮次求第 n 轮的 cwnd；求发送完一定数据量所需的最少轮数；比较 Tahoe 与 Reno 在同一丢包序列下的窗口差异；给 rwnd 变化曲线求实际发送窗口；问"何时从慢开始转入拥塞避免"。
---

## UDP 的特点与适用场景

> section_id: advanced-cn-transport-udp
> kp_ids: [cn.transport.udp, cn.transport.tcp]
> primary_kp: cn.transport.udp
> topic_tags: [计算, 选择]
> scope: single
> difficulty: 2

**识别信号**：给应用场景问该用 UDP 还是 TCP；求 UDP 首部长度与开销；问 UDP 校验和的计算范围；问"UDP 是否真的不可靠"。

**方法步骤**：

1. **记首部结构**：只有 **8 字节**——源端口 2 B、目的端口 2 B、长度 2 B（含首部）、校验和 2 B。对比 TCP 的 20 B 固定首部。
2. **判断是否用 UDP**：看三个条件——**能容忍丢包**（视频、语音）、**要求低时延**（游戏、DNS）、**应用自己实现可靠性**（QUIC、TFTP）。三者满足其二通常选 UDP。
3. **算开销**：传 100 B 数据，UDP 总长 108 B，开销率 8%；TCP 最少 120 B，开销率 20%。
4. **理解校验和**：UDP 校验和覆盖**伪首部 + UDP 首部 + 数据**。伪首部含源/目的 IP、协议号、UDP 长度，用于验证"这个报文确实到了正确的主机与协议"。校验和可选（全 0 表示不校验）。
5. **分清"不可靠"的含义**：UDP 不保证送达、不保证顺序、不做流量控制与拥塞控制；但它**仍然校验数据完整性**，错了就丢，不重传。

**数值例子**：DNS 查询一次通常几十字节，用 UDP 省掉三次握手的 1.5 RTT；若响应超过 512 B（传统限制）则改用 TCP 或 EDNS0。

**易错点**：

- **UDP 首部固定 8 字节**，不会因为选项变长（它没有选项字段）。
- **长度字段含首部**，不是只有数据长度。
- **校验和覆盖伪首部**：算的时候要把 IP 层的源/目的地址也算进去，容易漏。
- **UDP 不是"完全不检查"**：校验和可关，但默认开，错了就丢包。
- **UDP 无拥塞控制**：这在拥塞时会加剧网络负担，是它与 TCP 最本质的差别之一。

**变式**：给场景选 UDP/TCP；求首部开销与有效载荷率；问校验和的计算范围；说明 DNS 为什么用 UDP；比较 UDP 与 TCP 的可靠性与时延。

---

