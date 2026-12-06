#!/usr/bin/env bash
# 逐副本滚动重启：先重启一个，等待 healthcheck healthy，再处理下一个。
# 依赖 nginx 被动 max_fails/另一副本承接流量；失败立即退出，不再动剩余副本。
set -euo pipefail

NAMES="${BACKEND_NAMES:-rokid_glass-backend-1 rokid_glass-backend-2 rokid_glass-backend-3}"
WAIT_SECONDS="${WAIT_SECONDS:-90}"

for name in $NAMES; do
  echo "[rollout] restart $name"
  docker restart "$name" >/dev/null
  deadline=$((SECONDS + WAIT_SECONDS))
  while (( SECONDS < deadline )); do
    status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$name" 2>/dev/null || echo missing)
    if [[ "$status" == "healthy" ]]; then
      echo "[rollout] $name healthy"
      break
    fi
    if [[ "$status" == "unhealthy" || "$status" == "missing" ]]; then
      echo "[rollout] $name $status; abort" >&2
      exit 1
    fi
    sleep 2
  done
  if (( SECONDS >= deadline )); then
    echo "[rollout] $name timeout; abort" >&2
    exit 1
  fi
done
if docker exec rokid-nginx nginx -t >/dev/null 2>&1; then
  docker exec rokid-nginx nginx -s reload >/dev/null
  echo "[rollout] nginx reloaded"
else
  echo "[rollout] nginx config invalid after rollout; abort" >&2
  exit 1
fi
echo "[rollout] done"
