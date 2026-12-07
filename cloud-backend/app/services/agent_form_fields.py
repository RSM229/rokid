"""表单 extra_fields 规范化（从 agent_tools 拆出）。"""
from __future__ import annotations

from typing import Any

from app.services import record_field_spec

EXTRA_ARG = "extra_fields"


def key_to_canonical(form: str) -> dict[str, str]:
    fields = record_field_spec.FORMS.get(form, {}).get("fields") or []
    mapping: dict[str, str] = {}
    for item in fields:
        key, canon = item.get("key"), item.get("canonical")
        if key and canon and str(key) != str(canon):
            mapping[str(key)] = str(canon)
    return mapping


def normalize_extra_fields(args: dict, form: str | None) -> dict:
    extra = args.get(EXTRA_ARG)
    if not isinstance(extra, dict) or not extra:
        return args
    mapping = key_to_canonical(form or "")
    out: dict[str, Any] = {}
    for key, value in extra.items():
        if not str(value if value is not None else "").strip():
            continue
        canon = mapping.get(str(key), str(key))
        if canon not in out:
            out[canon] = value
    new_args = dict(args)
    new_args[EXTRA_ARG] = out
    return new_args
