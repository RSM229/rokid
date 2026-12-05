#!/usr/bin/env bash
# 把最新备份导入临时库 gdjl_restore_test，校验行数后删除；不碰生产库。
set -euo pipefail
latest="$(ls -t /home/baize/rokid_glass/backups/gdjl-*.sql.gz | head -1)"
echo "BACKUP=$latest"
docker exec rokid-mysql mysql -uroot -pAdmin123 \
  -e "DROP DATABASE IF EXISTS gdjl_restore_test; CREATE DATABASE gdjl_restore_test CHARACTER SET utf8mb4"
gunzip -c "$latest" | docker exec -i rokid-mysql mysql -uroot -pAdmin123 gdjl_restore_test
docker exec rokid-mysql mysql -uroot -pAdmin123 -N -e \
  "SELECT COUNT(*) FROM gdjl_restore_test.agent_conversation_messages; SELECT COUNT(*) FROM gdjl_restore_test.agent_session_events;"
docker exec rokid-mysql mysql -uroot -pAdmin123 -e "DROP DATABASE gdjl_restore_test"
echo "RESTORE_DONE"
