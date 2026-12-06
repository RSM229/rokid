"""ORM 与真实 MySQL schema 对照（只读）。

用法（容器内）：
  python scripts/schema_live_diff.py
  python scripts/schema_live_diff.py --json

只做 inspect：不建表、不改列、不写数据。
"""
from __future__ import annotations

import asyncio
import importlib
import json
import pkgutil
import sys

from sqlalchemy import inspect

from app import models
from app.db import Base, engine


def load_all_models() -> None:
    for mod in pkgutil.iter_modules(models.__path__):
        try:
            importlib.import_module(f"app.models.{mod.name}")
        except Exception as exc:  # noqa: BLE001
            print(f"WARN import {mod.name}: {type(exc).__name__}: {exc}")


def _introspect(sync_conn) -> dict:
    insp = inspect(sync_conn)
    out = {}
    for table in insp.get_table_names():
        out[table] = {
            col["name"]: {
                "type": str(col["type"]),
                "nullable": bool(col.get("nullable", True)),
                "default": str(col.get("default")) if col.get("default") is not None else None,
            }
            for col in insp.get_columns(table)
        }
    return out


async def collect() -> dict:
    load_all_models()
    orm = {
        name: {
            col.name: {
                "type": str(col.type),
                "nullable": bool(col.nullable),
            }
            for col in table.columns
        }
        for name, table in Base.metadata.tables.items()
    }
    async with engine.connect() as conn:
        actual = await conn.run_sync(_introspect)
    await engine.dispose()
    missing_in_db = sorted(set(orm) - set(actual))
    extra_in_db = sorted(set(actual) - set(orm))
    column_diffs = []
    for table in sorted(set(orm) & set(actual)):
        orm_cols = set(orm[table])
        db_cols = set(actual[table])
        if orm_cols != db_cols:
            column_diffs.append({
                "table": table,
                "missing_in_db": sorted(orm_cols - db_cols),
                "extra_in_db": sorted(db_cols - orm_cols),
            })
    return {
        "orm_tables": len(orm),
        "db_tables": len(actual),
        "missing_in_db": missing_in_db,
        "extra_in_db": extra_in_db,
        "column_diffs": column_diffs,
    }


def main() -> int:
    data = asyncio.run(collect())
    if "--json" in sys.argv:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(f"orm_tables={data['orm_tables']} db_tables={data['db_tables']}")
        print(f"missing_in_db={data['missing_in_db']}")
        print(f"extra_in_db={data['extra_in_db']}")
        for diff in data["column_diffs"][:30]:
            print(f"  {diff['table']}: missing={diff['missing_in_db']} extra={diff['extra_in_db']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
