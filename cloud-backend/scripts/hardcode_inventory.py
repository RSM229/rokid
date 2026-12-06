"""硬编码/魔法值盘点（只读）。

用法：
  python scripts/hardcode_inventory.py
  python scripts/hardcode_inventory.py --all
  python scripts/hardcode_inventory.py --front
  python scripts/hardcode_inventory.py --json

不做自动“修复”。输出用于 W8-A 人工分类：
- 业务值 / 局部值 / 契约值；
- 重复字符串；
- 魔法数字；
- 路径/表单码/状态/权限等可疑硬编码。
"""
from __future__ import annotations

import ast
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"

DEFAULT_PY = [
    "app/services/agent_tools.py",
    "app/services/agent_runtime_v2.py",
    "app/routers/agent.py",
]
FRONT = "wechat-miniprogram/miniprogram/pages/agent/index.ts"

# 只做“可疑”提示，不做最终判定。
SUSPICIOUS_STR = [
    (re.compile(r"^/pages/"), "front_path"),
    (re.compile(r"^https?://"), "url"),
    (re.compile(r"^gd_b_|^gdaq|^gd_"), "form_code"),
    (re.compile(r"^(draft|pending|running|completed|failed|waiting|skipped|approved|rejected)$"), "status"),
    (re.compile(r"^(chief_supervisor|deputy_chief|member|admin|super_admin)$"), "role"),
    (re.compile(r"^[a-z_]+$"), "snake_key"),
]
SKIP_NUM = {-1, 0, 1, 2}


def iter_py_literals(path: Path):
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
                docstrings.add(id(body[0].value))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant):
            continue
        value = node.value
        if isinstance(value, str):
            if not value or id(node) in docstrings:
                continue
            yield "string", value, node.lineno
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if value in SKIP_NUM:
                continue
            yield "number", value, node.lineno


def scan_py(files: list[str]) -> dict:
    strings = Counter()
    numbers = Counter()
    suspicious = Counter()
    by_file = {}
    for rel in files:
        path = ROOT / rel
        if not path.exists():
            continue
        s = Counter()
        n = Counter()
        for kind, value, _line in iter_py_literals(path):
            if kind == "string":
                s[str(value)] += 1
                for pattern, label in SUSPICIOUS_STR:
                    if pattern.match(str(value)):
                        suspicious[label] += 1
                        break
            else:
                n[str(value)] += 1
        strings.update(s)
        numbers.update(n)
        by_file[rel] = {
            "string_literals": sum(s.values()),
            "unique_strings": len(s),
            "number_literals": sum(n.values()),
            "unique_numbers": len(n),
            "top_strings": s.most_common(10),
            "top_numbers": n.most_common(10),
        }
    return {
        "files": by_file,
        "top_strings": strings.most_common(30),
        "top_numbers": numbers.most_common(30),
        "suspicious_categories": dict(suspicious),
    }


def scan_front(path: Path) -> dict:
    if not path.exists():
        return {"exists": False}
    text = path.read_text(encoding="utf-8")
    strings = Counter(re.findall(r"'([^'\\\n]{2,80})'|\"([^\"\\\n]{2,80})\"", text))
    # findall 返回 tuple，展开
    flat = Counter()
    for a, b in strings:
        v = a or b
        if v:
            flat[v] += 1
    nums = Counter(re.findall(r"(?<![\w.])(\d{3,})(?![\w.])", text))
    return {
        "exists": True,
        "lines": len(text.splitlines()),
        "setData": text.count("setData("),
        "top_strings": flat.most_common(20),
        "top_numbers": nums.most_common(20),
    }


def main() -> int:
    files = list(DEFAULT_PY)
    if "--all" in sys.argv:
        files = [
            str(p.relative_to(ROOT)).replace("\\", "/")
            for base in (APP / "services", APP / "routers")
            for p in sorted(base.glob("*.py"))
        ]
    data = {
        "python": scan_py(files),
        "front": scan_front(ROOT / FRONT) if "--front" in sys.argv else {"exists": None},
    }
    if "--json" in sys.argv:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print("FILES")
    for rel, info in data["python"]["files"].items():
        print(f"  {rel}: strings={info['string_literals']} unique={info['unique_strings']} numbers={info['number_literals']}")
    print("TOP STRINGS")
    for value, count in data["python"]["top_strings"][:20]:
        print(f"  {count:>4}  {value[:120]!r}")
    print("TOP NUMBERS")
    for value, count in data["python"]["top_numbers"][:20]:
        print(f"  {count:>4}  {value}")
    print("SUSPICIOUS", data["python"]["suspicious_categories"])
    if data["front"].get("exists"):
        print("FRONT", {k: v for k, v in data["front"].items() if k != "top_strings"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
