"""ORM schema 盘点（只读，不连数据库）。

用法：
  python scripts/schema_inventory.py
  python scripts/schema_inventory.py --json
  python scripts/schema_inventory.py --table QualityHazard

输出用于 W9-A：
- 每个模型的列/类型/FK/可空/默认；
- 基础字段缺失；
- 可疑字符串绑定/JSON/CSV/Text 引用。
真实 MySQL 与 ORM 的差异由后续 live diff 脚本完成。
"""
from __future__ import annotations

import ast
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "app" / "models"


def literal(node):
    if isinstance(node, ast.Constant):
        return node.value
    return None


def call_kw(call: ast.Call, name: str):
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def call_src(node, text: str) -> str:
    src = ast.get_source_segment(text, node) or ""
    return " ".join(src.split())


def fk_targets(node, text: str) -> list[str]:
    out = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == "ForeignKey":
            if sub.args:
                val = literal(sub.args[0])
                if isinstance(val, str):
                    out.append(val)
        elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "ForeignKey":
            if sub.args:
                val = literal(sub.args[0])
                if isinstance(val, str):
                    out.append(val)
    return out


def annotation_name(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return annotation_name(node.value) + "[" + annotation_name(node.slice) + "]"
    return ""


def parse_model(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    out: list[dict] = []
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        bases = {getattr(b, "id", getattr(b, "attr", "")) for b in cls.bases}
        if "Base" not in bases:
            continue
        table = None
        columns = []
        for stmt in cls.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == "__tablename__":
                table = literal(stmt.value)
                continue
            name = None
            value = None
            annotation = None
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                name = stmt.target.id
                value = stmt.value
                annotation = ast.get_source_segment(text, stmt.annotation)
            elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                name = stmt.targets[0].id
                value = stmt.value
            if not name or name.startswith("_") or not isinstance(value, ast.Call):
                continue
            func = value.func
            fname = getattr(func, "id", getattr(func, "attr", ""))
            if fname not in {"mapped_column", "Column"}:
                continue
            type_src = annotation or (call_src(value.args[0], text) if value.args else "")
            nullable = call_kw(value, "nullable")
            default = call_kw(value, "default")
            server_default = call_kw(value, "server_default")
            index = call_kw(value, "index")
            unique = call_kw(value, "unique")
            columns.append({
                "name": name,
                "type": type_src,
                "fk": fk_targets(value, text),
                "nullable": call_src(nullable, text) if nullable is not None else None,
                "default": call_src(default, text) if default is not None else None,
                "server_default": call_src(server_default, text) if server_default is not None else None,
                "index": call_src(index, text) if index is not None else None,
                "unique": call_src(unique, text) if unique is not None else None,
                "source": call_src(value, text)[:300],
            })
        out.append({"file": path.name, "class": cls.name, "table": table, "columns": columns})
    return out


def main() -> int:
    models: list[dict] = []
    for p in sorted(MODELS.glob("*.py")):
        models.extend(parse_model(p))
    if "--table" in sys.argv:
        idx = sys.argv.index("--table")
        if idx + 1 < len(sys.argv):
            wanted = sys.argv[idx + 1]
            models = [m for m in models if m["class"] == wanted or m["table"] == wanted]
    all_cols = [(m["class"], c) for m in models for c in m["columns"]]
    names = Counter(c["name"] for _, c in all_cols)
    fk_count = sum(1 for _, c in all_cols if c["fk"])
    json_count = sum(1 for _, c in all_cols if "JSON" in c["type"] or "JSON" in c["source"])
    suffix_counts = Counter()
    for _, c in all_cols:
        for suffix in ("_id", "_name", "_code", "_type", "_json", "_status"):
            if c["name"].endswith(suffix):
                suffix_counts[suffix] += 1
    candidates = []
    for cls, c in all_cols:
        n = c["name"]
        if n.endswith(("_name", "_code", "_ref")) or n in {"source_id", "record_id", "field_name"} or n.startswith("related_") or n.endswith("_urls"):
            candidates.append({"class": cls, "column": n, "type": c["type"], "fk": c["fk"], "source": c["source"]})
    data = {
        "models": models,
        "summary": {
            "tables": len(models),
            "columns": len(all_cols),
            "fk_columns": fk_count,
            "json_columns": json_count,
            "suffix_counts": dict(suffix_counts),
            "classes_without_id": [m["class"] for m in models if not any(c["name"] == "id" for c in m["columns"])],
            "classes_without_created_at": [m["class"] for m in models if not any(c["name"] == "created_at" for c in m["columns"])],
            "classes_without_updated_at": [m["class"] for m in models if not any(c["name"] == "updated_at" for c in m["columns"])],
            "classes_without_deleted_at": [m["class"] for m in models if not any(c["name"] in {"deleted_at", "is_deleted"} for c in m["columns"])],
            "duplicate_column_names": {k: v for k, v in names.items() if v > 1},
            "string_binding_candidates": candidates,
        },
    }
    if "--json" in sys.argv:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    s = data["summary"]
    print(f"tables={s['tables']} columns={s['columns']} fk={s['fk_columns']} json={s['json_columns']}")
    print(f"suffixes={s['suffix_counts']}")
    print(f"without created_at={len(s['classes_without_created_at'])} updated_at={len(s['classes_without_updated_at'])} deleted={len(s['classes_without_deleted_at'])}")
    print("STRING BINDING CANDIDATES")
    for item in s["string_binding_candidates"]:
        print(f"  {item['class']}.{item['column']} type={item['type']} fk={item['fk']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
