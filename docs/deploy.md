# 部署手册（国内轻量服务器 + 阿里云 Embedding API）

目标形态：单台云服务器，Docker Compose 起一个应用容器，Nginx 做 TLS 与反代，
向量化走阿里云 `text-embedding-v4`（不再需要 TEI 容器）。

预计耗时：备案通过后 **1–2 小时**。

---

## 0. 前置条件

| 项目 | 说明 |
|---|---|
| 服务器 | 2C4G 起（不用再跑 TEI，2C2G 也能勉强跑） |
| 系统 | Ubuntu 22.04 / 24.04 |
| 域名 | 已实名认证，**已备案**（国内节点必须） |
| 密钥 | `DASHSCOPE_API_KEY` 至少一个；需要 DeepSeek 官方模型再配第二个 |

---

## 1. 服务器初始化

```bash
# Docker
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER && newgrp docker

# Nginx + 证书工具
sudo apt update && sudo apt install -y nginx certbot python3-certbot-nginx

# 防火墙：只放行 22 / 80 / 443
sudo ufw allow 22 && sudo ufw allow 80 && sudo ufw allow 443 && sudo ufw enable
```

> 云厂商的安全组也要同步放行 80/443，两层防火墙都要开。

---

## 2. 拉代码与配置

```bash
sudo mkdir -p /opt/edu-agent && sudo chown $USER:$USER /opt/edu-agent
git clone <你的仓库> /opt/edu-agent
cd /opt/edu-agent

cp .env.prod.example .env
# 生成 JWT_SECRET
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

编辑 `.env`，改这 4 处标 ★ 的：

1. `DASHSCOPE_API_KEY` / `EMBEDDING_API_KEY` —— 填同一个 key
2. `JWT_SECRET` —— 用上面命令生成的值
3. `CORS_ORIGINS` —— 换成 `https://你的域名`
4. `AUTH_COOKIE_SECURE` —— **先保持 false**，第 6 步再改

---

## 3. 重建向量索引（必做）

换了 embedding 服务商，**旧索引直接失效**：bge-m3 和 text-embedding-v4 的向量不在同一个空间，
余弦相似度算出来是噪音。所以必须重新入库。

```bash
docker compose run --rm agent_service python -m rag.ingest --rebuild
```

- 约 2,000 个 chunk，按 batch=10 走 API，**5–10 分钟**
- 费用可忽略（embedding 约 ¥0.0005/千 token）
- `--rebuild` 会先 `delete_collection` 再重建，并顺带清空语义缓存

如果是在本地已用 DashScope 建好索引，也可以直接把 `chroma_db/` 一起传上去，省掉这一步。

---

## 4. 启动应用

```bash
docker compose up -d --build
docker compose logs -f agent_service    # 看到 Application startup complete 即可
curl -s http://127.0.0.1:8000/health | head -c 200
```

`/health` 里 `embedding` 应为 `up`（探测的是 DashScope 域名可达性，404 也算 up），
`reranker` 为 `disabled`（配置就是关的，不是故障）。

---

## 5. Nginx + 证书

```bash
sudo cp deploy/nginx.conf /etc/nginx/sites-available/edu-agent
sudo sed -i 's/your-domain.com/你的域名/g' /etc/nginx/sites-available/edu-agent
sudo ln -s /etc/nginx/sites-available/edu-agent /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
```

先签证书，再校验配置（此时证书文件还不存在，`nginx -t` 会报错，属正常）：

```bash
sudo certbot --nginx -d 你的域名 --register-unsafely-without-email
sudo nginx -t && sudo systemctl reload nginx
```

> `deploy/nginx.conf` 里 `listen 443 ssl http2` 而不是 `http2 on;` —— 后者要求 nginx ≥ 1.25.1，
> Ubuntu 22.04/24.04 自带版本会直接报配置错误。

---

## 6. 开启 Secure Cookie

HTTPS 通了之后，回到 `.env`：

```bash
sed -i 's/^AUTH_COOKIE_SECURE=false/AUTH_COOKIE_SECURE=true/' .env
docker compose up -d          # 重建容器让配置生效
```

**顺序不能反**：先开 `true` 再配 HTTPS，会出现"登录接口返回 200，但刷新后又变未登录"——
浏览器静默丢弃了非 HTTPS 下的 Secure Cookie。

---

## 7. 备份

```bash
chmod +x deploy/backup.sh
sudo crontab -e
# 加一行：
0 3 * * * APP_DIR=/opt/edu-agent /opt/edu-agent/deploy/backup.sh >> /var/log/edu-backup.log 2>&1
```

脚本用 SQLite 的 `.backup` 在线备份 API（直接 `cp` 正在写的库可能拿到半截事务），
连同 `chroma_db/` 一起打包，默认保留 7 天。

恢复：`tar xzf edu-YYYY-MM-DD-HHMM.tgz -C /opt/edu-agent && docker compose restart agent_service`

---

## 8. 验收清单

- [ ] `https://域名` 能打开登录页，浏览器地址栏是锁标
- [ ] 注册 → 登录 → 发一条消息，回答是**逐字流式**出现（不是一次性蹦出来）
- [ ] 回答下方有引用来源，显示"科目 · 章节"而不是文件路径
- [ ] 刷新页面仍停在同一会话（不会新建）
- [ ] 侧栏删除会话可用，删当前会话后回到空白页
- [ ] 切换模型下拉后，问一个实质问题，回答风格/速度有变化
- [ ] `curl -s https://域名/health` 返回 `status: ok`
- [ ] 跑一次 `deploy/backup.sh`，`/opt/edu-agent-backup/` 下有 tgz

---

## 9. 常见问题

**登录后立刻变未登录**
`AUTH_COOKIE_SECURE=true` 但没走 HTTPS，或证书未生效。先确认 `curl -I https://域名` 正常。

**回答一次性蹦出来，没有流式**
Nginx 的 `proxy_buffering` 没关。检查 `/api/` 那个 location 是否命中（`nginx -T | grep -A5 'location /api/'`）。

**检索结果明显变差**
八成是没重建索引 —— 用 bge-m3 的旧向量去匹配 text-embedding-v4 的查询向量。
重跑第 3 步。

**入库报 400 `batch size is invalid`**
`EMBEDDING_BATCH_SIZE` 没设或大于 10。阿里云上限是 10，代码默认 16。

**`/health` 显示 embedding down**
DashScope 域名不可达（DNS/出网问题）。`curl -I https://dashscope.aliyuncs.com` 排查。

**容器重启后数据没了**
`compose.yaml` 里 `./data` 和 `./chroma_db` 两个卷没挂上，检查 `docker compose config`。
