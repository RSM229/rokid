"""知识编译器 P0 CLI：材料 → 源对象清单/覆盖率 JSON。"""
from __future__ import annotations

import argparse
from pathlib import Path

from app.services.knowledge_compiler.inventory import write_report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--desktop", default=r"C:\Users\NJHTR\Desktop")
    parser.add_argument("--inputs", nargs="*", help="显式文件列表；省略时用桌面材料清单")
    parser.add_argument("--spec", default="docs/knowledge-coverage-spec.json")
    parser.add_argument("--out", default="docs/knowledge-pack-inventory.json")
    args = parser.parse_args()

    if args.inputs:
        paths = [Path(item) for item in args.inputs]
    else:
        desktop = Path(args.desktop)
        names = [
            "旁站记录范本汇编（19类工序）.md",
            "每日资料生成_填表映射.md",
            "每日资料生成规则.md",
            "工程影像资料分类标准.md",
            "工程影像资料分类标准(1).md",
            "统表资料收集清单.md",
            "监理通各记录关键字（草稿）(1).xlsx",
            "关键工序监理验收要点表-修1.xlsx",
            "多记录生成文书与审批分流图.html",
            "个人工作记录生成与兜底规则图.html",
            "记录分流总图.html",
            "监理日志项目级自动任务机制图.html",
            "七类资料分类图.html",
            "智慧监理系统_工作记录原型_记录分流版.html",
        ]
        paths = [desktop / name for name in names]
    report = write_report(paths, Path(args.out), Path(args.spec) if args.spec else None)
    print(f"documents={report['totals']['documents']} units={report['totals']['units']} duplicates={report['totals']['duplicates']}")
    if report.get("coverage"):
        print(f"coverage_min={report['coverage_min']}")


if __name__ == "__main__":
    main()
