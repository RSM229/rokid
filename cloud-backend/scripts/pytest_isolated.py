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

# CI 门禁核心集：架构/事务/解析/golden/关键业务回归。
CORE_FILES = (
    "test_agent_runtime_visibility.py",
    "test_agent_runtime_v2.py",
    "test_agent_runtime_schema_trim.py",
    "test_agent_runtime_text_tool_calls.py",
    "test_agent_runtime_stream_endpoint.py",
    "test_szjt_task_integration.py",
    "test_szjt_todo_hook.py",
    "test_agent_tasks.py",
    "test_task_service_uow.py",
    "test_rag_read_metrics.py",
    "test_knowledge_entity_read.py",
    "test_api_golden.py",
    "test_api_sse_golden.py",
    "test_agent_acceptance_contract.py",
    "test_agent_pending_type_change.py",
    "test_agent_split_confirm.py",
    "test_agent_photo_card.py",
    "test_agent_tbd_draft.py",
    "test_agent_tools_facade.py",
    "test_agent_undo.py",
    "test_agent_request_plan.py",
    "test_szcj_push_router.py",
    "test_form_doc_flow.py",
    "test_record_fields_repair.py",
    "test_agent_write_through.py",
    "test_provform_prefill.py",
    "test_agent_hazards.py",
    "test_hazard_rectification_agent.py",
    "test_visa_status.py",
    "test_document_signoff_roles.py",
    "test_auth_tokens.py",
    "test_permissions.py",
    "test_files_auth.py",
)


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
    parser.add_argument("--suite", choices=("all", "core"), default="all")
    args = parser.parse_args()

    if args.suite == "core":
        missing = [name for name in CORE_FILES if not (ROOT / "tests" / name).exists()]
        if missing:
            print(f"core suite 缺文件：{missing}")
            return 2
        files = [ROOT / "tests" / name for name in CORE_FILES]
    else:
        files = sorted(
            p for p in (ROOT / "tests").glob("test_*.py")
            if p.name not in EXCLUDE
        )
    if args.limit:
        files = files[: args.limit]

    ok = failed = skipped_files = 0
    failures: list[tuple[str, str]] = []
    passed = failed_cases = errors = 0
    for path in files:
        file_ok, tail = _run_file(path)
        if file_ok:
            ok += 1
        elif "no tests ran" in tail:
            skipped_files += 1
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

    print(
        f"files={len(files)} ok={ok} skipped_files={skipped_files} "
        f"failed_files={failed}"
    )
    print(f"cases passed={passed} failed={failed_cases} errors={errors}")
    for name, tail in failures:
        print(f"\n--- {name}\n{tail}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
