"""按测试文件串行隔离运行 pytest（W7 全量门禁工具）。

目的：规避跨文件全局 patch / engine 复用造成的顺序污染。
每个文件独立进程，失败文件单独列出。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# import 时 sys.exit / 建库 / 缺 OCR 资源的脚本式文件，先不纳入门禁。
EXCLUDE = {
    "test_acceptance_checklists.py",
    "test_export_project_scope.py",
    "test_image_archive_api.py",
    "test_image_archive_documents.py",
    "test_image_archive_http.py",
    "test_image_archive_service.py",
    "test_image_classification.py",
    "test_project_scope.py",
    "test_record_field_spec.py",
    "test_record_steps.py",
    "test_user_bulk_import.py",
    "test_watermark_prefill.py",
    "test_watermark_time_resolve.py",
    "test_watermark_ocr.py",
}

SUMMARY_RE = re.compile(r"(\d+) passed|(\d+) failed|(\d+) error")


def _run_file(path: Path) -> tuple[bool, str]:
    env = dict(os.environ)
    env.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(path), "-q", "--tb=line"],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    tail = "\n".join(output.strip().splitlines()[-12:])
    return proc.returncode == 0, tail


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 个文件（调试）")
    args = parser.parse_args()

    files = sorted(
        p for p in (ROOT / "tests").glob("test_*.py")
        if p.name not in EXCLUDE
    )
    if args.limit:
        files = files[: args.limit]

    ok = failed = 0
    failures: list[tuple[str, str]] = []
    passed = failed_cases = errors = 0
    for path in files:
        file_ok, tail = _run_file(path)
        if file_ok:
            ok += 1
        else:
            failed += 1
            failures.append((path.name, tail))
        for match in SUMMARY_RE.finditer(tail):
            if match.group(1):
                passed += int(match.group(1))
            elif match.group(2):
                failed_cases += int(match.group(2))
            elif match.group(3):
                errors += int(match.group(3))

    print(f"files={len(files)} ok={ok} failed_files={failed}")
    print(f"cases passed={passed} failed={failed_cases} errors={errors}")
    for name, tail in failures:
        print(f"\n--- {name}\n{tail}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
