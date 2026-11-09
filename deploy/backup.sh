#!/usr/bin/env bash
# ================================================================
# 备份脚本：SQLite（用户/会话/长期记忆）+ 向量库
#
# 安装：
#   sudo cp deploy/backup.sh /opt/edu-agent/deploy/backup.sh
#   sudo chmod +x /opt/edu-agent/deploy/backup.sh
#   sudo crontab -e
#   0 3 * * * APP_DIR=/opt/edu-agent /opt/edu-agent/deploy/backup.sh >> /var/log/edu-backup.log 2>&1
#
# 为什么不直接 cp：
#   SQLite 正在写入时直接复制文件，可能拿到「半截事务」的库，
#   恢复时会报 database disk image is malformed。必须走 .backup 在线备份 API。
#
# 恢复：
#   tar xzf edu-YYYY-MM-DD-HHMM.tgz -C /opt/edu-agent
#   docker compose restart agent_service
# ================================================================
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/edu-agent}"
BACKUP_DIR="${BACKUP_DIR:-${APP_DIR}-backup}"
KEEP_DAYS="${KEEP_DAYS:-7}"
SERVICE="${SERVICE:-agent_service}"
STAMP="$(date +%F-%H%M)"

cd "$APP_DIR"

echo "[$(date '+%F %T')] start backup"

# 1) 容器内做 SQLite 在线备份（宿主机不一定装了 sqlite3，容器里一定有 python）
docker compose exec -T "$SERVICE" python - <<'PY'
import pathlib
import sqlite3
from contextlib import closing

src_dir = pathlib.Path("/app/data/sqlite")
dst_dir = pathlib.Path("/app/data/backups")
dst_dir.mkdir(parents=True, exist_ok=True)

for src in sorted(src_dir.glob("*.db")):
    dst = dst_dir / src.name
    with closing(sqlite3.connect(src)) as s, closing(sqlite3.connect(dst)) as d:
        s.backup(d)
    print(f"  backed up {src.name} ({dst.stat().st_size // 1024} KB)")
PY

# 2) 打包（向量库是本地目录，直接 tar 即可 —— 它只读不写，没有事务问题）
mkdir -p "$BACKUP_DIR"
tar czf "$BACKUP_DIR/edu-$STAMP.tgz" -C "$APP_DIR" data/backups chroma_db

# 3) 清掉容器内的临时副本，避免卷里存两份
rm -rf "$APP_DIR/data/backups"

# 4) 滚动删除
find "$BACKUP_DIR" -name 'edu-*.tgz' -mtime +"$KEEP_DAYS" -delete

SIZE="$(du -h "$BACKUP_DIR/edu-$STAMP.tgz" | cut -f1)"
echo "[$(date '+%F %T')] done: $BACKUP_DIR/edu-$STAMP.tgz ($SIZE)"
