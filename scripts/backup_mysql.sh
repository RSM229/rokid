#!/usr/bin/env bash
# MySQL 逻辑备份：单事务导出 gdjl，gzip 压缩，保留 7 天。
# 用法：BACKUP_DIR=/path scripts/backup_mysql.sh
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/home/baize/rokid_glass/backups}"
MYSQL_CONTAINER="${MYSQL_CONTAINER:-rokid-mysql}"
RETAIN_DAYS="${RETAIN_DAYS:-7}"
STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$BACKUP_DIR"
OUT="$BACKUP_DIR/gdjl-$STAMP.sql.gz"

docker exec "$MYSQL_CONTAINER" sh -c \
  'mysqldump -uroot -pAdmin123 --single-transaction --quick --routines --triggers gdjl' \
  | gzip -9 > "$OUT"

gzip -t "$OUT"
SIZE="$(du -h "$OUT" | cut -f1)"
echo "[backup] $OUT $SIZE"

METRIC_DIR="${METRIC_DIR:-$(dirname "$BACKUP_DIR")/var/node-exporter-textfile}"
mkdir -p "$METRIC_DIR"
TMP="$METRIC_DIR/gdjl_backup.prom.tmp"
printf '# HELP gdjl_backup_last_success_timestamp_seconds Last successful MySQL backup\n# TYPE gdjl_backup_last_success_timestamp_seconds gauge\ngdjl_backup_last_success_timestamp_seconds %s\n' "$(date +%s)" > "$TMP"
mv "$TMP" "$METRIC_DIR/gdjl_backup.prom"

find "$BACKUP_DIR" -name 'gdjl-*.sql.gz' -type f -mtime "+$RETAIN_DAYS" -print -delete
