#!/usr/bin/env bash
# 每个测试模块独立进程，避免 unittest discover 的模块重导入污染。
# pytest-only 模块用 pytest，其余用 unittest；结果写入 /tmp/isolated_tests.out。
set -uo pipefail
cd /app
pass=0
fail=0
: > /tmp/isolated_tests.out
for f in tests/test_*.py; do
  module="${f%.py}"
  module="${module//\//.}"
  if grep -qE '^(import pytest|from pytest)' "$f"; then
    cmd=(python -m pytest -q "$f")
  else
    cmd=(python -m unittest "$module")
  fi
  out="$(timeout 120s "${cmd[@]}" 2>&1)"
  rc=$?
  if [[ $rc -eq 0 ]]; then
    pass=$((pass + 1))
  else
    fail=$((fail + 1))
    echo "FAIL $module rc=$rc" >> /tmp/isolated_tests.out
    echo "$out" | tail -8 >> /tmp/isolated_tests.out
  fi
done
echo "ISOLATED_PASS=$pass ISOLATED_FAIL=$fail" >> /tmp/isolated_tests.out
tail -40 /tmp/isolated_tests.out
