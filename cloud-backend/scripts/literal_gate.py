"""W8 字面量门禁：防止已收口的记录类型/状态字面量回流。

只检查已明确清理的窄集合，不做全仓硬编码扫描。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHECKS = {
    "app/services/agent_tools.py": (
        '"巡视"',
        '"验收"',
        '"旁站"',
        '"见证"',
        '"平行检验"',
        '"待定"',
        '"status": "草稿"',
    ),
    "app/services/agent_tools_hazards.py": ('"status": "草稿"',),
    "app/services/agent_tools_provform.py": ('"status": "草稿"',),
    "app/services/szcj_field_converters.py": (
        '"草稿"', '"进行中"', '"已提交"', '"已审批"', '"已驳回"', '"已归档"',
    ),
    "app/routers/visa.py": ('"草稿"', '"待审批"', '"已批准"', '"已驳回"'),
    "app/routers/auth.py": (
        '"chief_supervisor"', '"deputy_chief"', '"special_supervisor"',
        '"inspector"', '"documenter"', '"witness"', '"safety_supervisor"',
    ),
    "app/services/document_signoffs.py": (
        '"chief_supervisor"', '"deputy_chief"', '"special_supervisor"',
    ),
}


def main() -> int:
    failures: list[str] = []
    for rel, patterns in CHECKS.items():
        path = ROOT / rel
        text = path.read_text(encoding="utf-8")
        for pattern in patterns:
            if pattern in text:
                failures.append(f"{rel}: {pattern}")
    if failures:
        print("字面量门禁失败：以下已收口字面量回流")
        for item in failures:
            print(f"  - {item}")
        return 1
    print(f"字面量门禁通过：{len(CHECKS)} 个文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
