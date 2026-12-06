"""Skills 加载器：渐进披露的领域指导，不执行脚本。

目录约定（参考 Codex Skills）：
  skills/<name>/SKILL.md
  skills/<name>/references/*.md
  skills/<name>/assets/*
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

SKILLS_ROOT = Path(__file__).resolve().parents[2] / "skills"
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_MAX_BODY = 20000
_MAX_RESOURCE = 100000


def _frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    header = text[3:end].strip().splitlines()
    body = text[end + 4:].lstrip("\n")
    meta: dict[str, str] = {}
    for line in header:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, body


def list_skills() -> list[dict[str, str]]:
    if not SKILLS_ROOT.is_dir():
        return []
    items: list[dict[str, str]] = []
    for directory in sorted(SKILLS_ROOT.iterdir()):
        if not directory.is_dir() or not _NAME_RE.match(directory.name):
            continue
        file = directory / "SKILL.md"
        if not file.is_file():
            continue
        meta, _ = _frontmatter(file.read_text(encoding="utf-8"))
        items.append({
            "name": meta.get("name") or directory.name,
            "description": meta.get("description") or "",
            "when_to_use": meta.get("when_to_use") or "",
        })
    return items


def catalog_for_prompt() -> str:
    skills = list_skills()
    if not skills:
        return ""
    lines = ["可用领域技能（需要时先 skill_load 加载正文，再按需 skill_read 引用）："]
    for item in skills:
        # 只下发技能名；正文/适用场景由 skill_load 返回。
        # 完整 description/when_to_use 会显著拖慢本地模型并发（16 并发实测 2.7s→10s+）。
        lines.append(f"- {item['name']}")
    return "\n".join(lines)


def _skill_dir(name: str) -> Path:
    if not _NAME_RE.match(str(name or "")):
        raise ValueError("技能名无效")
    directory = (SKILLS_ROOT / name).resolve()
    if SKILLS_ROOT.resolve() not in directory.parents:
        raise ValueError("技能路径越界")
    if not directory.is_dir():
        raise ValueError("技能不存在")
    return directory


def load_skill(name: str) -> dict[str, Any]:
    directory = _skill_dir(name)
    file = directory / "SKILL.md"
    if not file.is_file():
        raise ValueError("技能缺少 SKILL.md")
    meta, body = _frontmatter(file.read_text(encoding="utf-8"))
    return {
        "name": meta.get("name") or name,
        "description": meta.get("description") or "",
        "body": body[:_MAX_BODY],
    }


def read_resource(name: str, relative: str) -> str:
    directory = _skill_dir(name)
    candidate = (directory / str(relative or "")).resolve()
    if directory not in candidate.parents:
        raise ValueError("引用路径越界")
    if not candidate.is_file():
        raise ValueError("引用不存在")
    if candidate.stat().st_size > _MAX_RESOURCE:
        raise ValueError("引用过大")
    return candidate.read_text(encoding="utf-8")
