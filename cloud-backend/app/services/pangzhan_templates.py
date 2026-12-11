
"""旁站记录工序范本库（数据文件 + 用户自定义 + 动态生成）。

数据来源：
  - 内置范本：app/data/pangzhan_builtin_templates.json（19 类房建 + 市政工序）
  - 通用兜底：app/data/pangzhan_common_template.json
  - 用户自定义：文档/旁站记录范本汇编（19类工序）.md（可用 PANGZHAN_USER_TEMPLATE 覆盖）

三条通道（优先级从高到低）：
  1. 用户自定义模板：从文档目录的 md 读取，热加载（改文件即生效，无需重启）
  2. 学习模板：用户确认/修改过的项目级工序清单（数据库，越用越准）
  3. RAG 范本检索：用工序/部位/口述描述检索范本、规范与同项目历史记录
  4. 大模型生成：RAG 未命中时按工序生成检查项（提示词在 RAG 配置 dynamic 段）
  5. 内置模板：JSON 文件按工序关键词匹配，热加载（最后防线）
  6. 通用兜底：JSON 数据文件

口径（用户 2026-11-27 选定）：带出检查项清单 + 待填，不预填"符合要求"类结论。
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import re
import os
import time
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# 用户自定义模板文件（默认取仓库/部署根目录下的文档目录，可用 PANGZHAN_USER_TEMPLATE 覆盖）
_DEFAULT_USER_TEMPLATE = (
    Path(__file__).resolve().parents[3] / "文档" / "旁站记录范本汇编（19类工序）.md"
)
USER_TEMPLATE_PATH = Path(os.getenv("PANGZHAN_USER_TEMPLATE", str(_DEFAULT_USER_TEMPLATE)))

# 内置工序范本：从数据文件读取（改 JSON 即生效，不在代码里写死检查项）
_BUILTIN_TEMPLATE_PATH = Path(os.getenv(
    "PANGZHAN_BUILTIN_TEMPLATE",
    str(Path(__file__).resolve().parents[2] / "app" / "data" / "pangzhan_builtin_templates.json"),
))
_BUILTIN_CACHE: tuple[float, list[tuple[tuple[str, ...], list[str], list[str]]]] | None = None


def _load_builtin_templates() -> list[tuple[tuple[str, ...], list[str], list[str]]]:
    """读取内置工序范本：[(关键词元组, 施工情况要点, 监理情况检查项)]。"""
    global _BUILTIN_CACHE
    try:
        mtime = _BUILTIN_TEMPLATE_PATH.stat().st_mtime
    except OSError:
        return []
    if _BUILTIN_CACHE and _BUILTIN_CACHE[0] == mtime:
        return list(_BUILTIN_CACHE[1])
    try:
        obj = json.loads(_BUILTIN_TEMPLATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("读取旁站内置范本失败: %s", exc)
        return []
    entries: list[tuple[tuple[str, ...], list[str], list[str]]] = []
    for item in (obj.get("templates") or []):
        if not isinstance(item, dict):
            continue
        keywords = tuple(str(x).strip() for x in (item.get("keywords") or []) if str(x).strip())
        construction = [str(x).strip() for x in (item.get("construction") or []) if str(x).strip()]
        supervision = [str(x).strip() for x in (item.get("supervision") or []) if str(x).strip()]
        if keywords:
            entries.append((keywords, construction, supervision))
    _BUILTIN_CACHE = (mtime, entries)
    return list(entries)


# 通用兜底：从数据文件读取（改文件即生效，不在代码里写死检查项）
_COMMON_TEMPLATE_PATH = Path(os.getenv(
    "PANGZHAN_COMMON_TEMPLATE",
    str(Path(__file__).resolve().parents[2] / "app" / "data" / "pangzhan_common_template.json"),
))
_COMMON_CACHE: tuple[float, list[str], list[str], str] | None = None


def _load_common_template() -> tuple[list[str], list[str], str]:
    """读取通用兜底检查项与待填占位标记（施工情况要点 / 监理检查项 / 标记）。"""
    global _COMMON_CACHE
    try:
        mtime = _COMMON_TEMPLATE_PATH.stat().st_mtime
    except OSError:
        return [], [], ""
    if _COMMON_CACHE and _COMMON_CACHE[0] == mtime:
        return list(_COMMON_CACHE[1]), list(_COMMON_CACHE[2]), _COMMON_CACHE[3]
    try:
        obj = json.loads(_COMMON_TEMPLATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("读取旁站通用兜底模板失败: %s", exc)
        return [], [], ""
    construction = [str(x).strip() for x in (obj.get("construction") or []) if str(x).strip()]
    supervision = [str(x).strip() for x in (obj.get("supervision") or []) if str(x).strip()]
    marker = str(obj.get("pending_marker") or "").strip()
    _COMMON_CACHE = (mtime, construction, supervision, marker)
    return list(construction), list(supervision), marker


def strip_pending_marks(text: str) -> str:
    """去掉预填占位标记（标记词从数据文件读取，不写死）。"""
    marker = _load_common_template()[2]
    value = str(text or "")
    if not marker:
        return value.strip()
    return (
        value.replace(f"（{marker}）", "")
        .replace(f"({marker})", "")
        .replace(f"：{marker}", "")
        .strip()
    )


# RAG 配置：检索参数、提示词全部来自数据文件（改文件即生效）
_RAG_CONFIG_PATH = Path(os.getenv(
    "PANGZHAN_RAG_CONFIG",
    str(Path(__file__).resolve().parents[2] / "app" / "data" / "pangzhan_rag_config.json"),
))
_RAG_CONFIG_CACHE: tuple[float, dict] | None = None
_RAG_CACHE: dict[tuple[str, int | None, tuple[int, int] | None],
                 tuple[float, list[str], list[str], list[str]]] = {}


def _load_rag_config() -> dict:
    global _RAG_CONFIG_CACHE
    try:
        mtime = _RAG_CONFIG_PATH.stat().st_mtime
    except OSError:
        return {}
    if _RAG_CONFIG_CACHE and _RAG_CONFIG_CACHE[0] == mtime:
        return _RAG_CONFIG_CACHE[1]
    try:
        obj = json.loads(_RAG_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("读取旁站 RAG 配置失败: %s", exc)
        return {}
    if not isinstance(obj, dict):
        return {}
    _RAG_CONFIG_CACHE = (mtime, obj)
    return obj

# 大模型生成缓存：{工序名: (施工要点, 监理检查项, 时间戳)}
_DYNAMIC_CACHE: dict[str, tuple[list[str], list[str], float]] = {}
_DYNAMIC_ENABLED = True


def _match_builtin(process: str) -> tuple[list[str], list[str]] | None:
    text = (process or "").strip()
    for keywords, construction, supervision in _load_builtin_templates():
        if any(k in text for k in keywords):
            return list(construction), list(supervision)
    return None


def _split_checklist(text: str) -> list[str]:
    """把「1. 检查项：值」拆成纯检查项清单，供学习模板复用。"""
    items: list[str] = []
    marker = _load_common_template()[2]
    for line in str(text or "").splitlines():
        value = line.strip()
        if not value:
            continue
        value = re.sub(r"^\s*(?:\d+[.、)）]|[-•·])\s*", "", value)
        if marker:
            value = value.replace(f"（{marker}）", "").replace(f"：{marker}", "")
        value = value.split("：", 1)[0].strip()
        if value and value not in items:
            items.append(value)
    return items


def _learned_rows(project_id: int | None
                  ) -> list[tuple[list[str], list[str], list[str]]]:
    """读取项目内的学习模板：[(关键词, 施工要点, 监理检查项)]。"""
    if not project_id:
        return []
    try:
        from sqlalchemy import select

        from app.models.pangzhan_template import PangzhanLearnedTemplate
        from app.services.rag_index import get_sync_session

        session = get_sync_session()
        try:
            rows = session.execute(
                select(PangzhanLearnedTemplate).where(
                    PangzhanLearnedTemplate.project_id == int(project_id)
                )
            ).scalars().all()
            return [
                (
                    [str(x).strip() for x in (row.keywords or [row.process]) if str(x).strip()],
                    [str(x).strip() for x in (row.construction or []) if str(x).strip()],
                    [str(x).strip() for x in (row.supervision or []) if str(x).strip()],
                )
                for row in rows
            ]
        finally:
            session.close()
    except Exception as exc:  # noqa: BLE001 — 学习模板不可用不影响主流程
        logger.warning("读取旁站学习模板失败: %s", exc)
        return []


def _match_learned(process: str, project_id: int | None
                   ) -> tuple[list[str], list[str]] | None:
    """项目内已确认的工序模板优先命中（关键词互相包含即视为同工序）。"""
    text = (process or "").strip()
    if not text or not project_id:
        return None
    best: tuple[str, list[str], list[str]] | None = None
    for keywords, construction, supervision in _learned_rows(project_id):
        for keyword in keywords:
            if keyword and (keyword in text or text in keyword):
                if best is None or len(keyword) > len(best[0]):
                    best = (keyword, construction, supervision)
                break
    if best and (best[1] or best[2]):
        return best[1], best[2]
    return None


def learn_from_record(*, project_id: int | None, record_id: int | None, process: str,
                      construction_text: str, supervision_text: str) -> None:
    """把用户确认/修改后的旁站检查项沉淀为项目级学习模板（下次优先命中）。"""
    process = str(process or "").strip()
    if not project_id or not process:
        return
    construction = _split_checklist(construction_text)
    supervision = _split_checklist(supervision_text)
    if not construction and not supervision:
        return
    try:
        from sqlalchemy import select

        from app.models.pangzhan_template import PangzhanLearnedTemplate
        from app.services.rag_index import get_sync_session

        session = get_sync_session()
        try:
            row = session.execute(
                select(PangzhanLearnedTemplate).where(
                    PangzhanLearnedTemplate.project_id == int(project_id),
                    PangzhanLearnedTemplate.process == process,
                )
            ).scalar_one_or_none()
            if row is None:
                row = PangzhanLearnedTemplate(project_id=int(project_id), process=process)
                session.add(row)
            row.keywords = [process]
            if construction:
                row.construction = construction
            if supervision:
                row.supervision = supervision
            row.source_record_id = int(record_id) if record_id else None
            session.commit()
        finally:
            session.close()
    except Exception as exc:  # noqa: BLE001 — 沉淀失败不影响记录保存
        logger.warning("沉淀旁站学习模板失败: %s", exc)
        return
    _RAG_CACHE.clear()
    _DYNAMIC_CACHE.pop(process, None)


def _parse_user_template() -> list[tuple[tuple[str, ...], list[str], list[str]]]:
    """解析用户自定义范本 md（热加载，每次调用读文件）。

    格式约定（与内置范本一致）：
      ## N. 工序名（第 X 页）
      施工情况：
      - 要点1
      - 要点2
      监理情况：
      - 检查项1
      - 检查项2
    """
    try:
        if not USER_TEMPLATE_PATH.exists():
            return []
        text = USER_TEMPLATE_PATH.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        logger.warning("读取用户范本失败: %s", e)
        return []

    entries: list[tuple[tuple[str, ...], list[str], list[str]]] = []
    # 按 ## N. 标题切分
    parts = re.split(r"^##\s+\d+\.\s*(.+?)\s*$", text, flags=re.M)
    # parts = [前缀, 标题1, 内容1, 标题2, 内容2, ...]
    for i in range(1, len(parts) - 1, 2):
        title = parts[i].strip()
        body = parts[i + 1]
        # 去页码后缀
        title = re.sub(r"[（(]第\s*\d+\s*页[^）)]*[）)]", "", title).strip()
        # 提取「施工情况：」和「监理情况：」下的 - 条目
        def section_items(label: str) -> list[str]:
            m = re.search(rf"{label}[：:]\s*\n(.*?)(?=\n(?:监理情况|问题与处理|备注|签字)|$)", body, re.S)
            if not m:
                return []
            return [x.strip("- ").strip() for x in m.group(1).splitlines() if x.strip().startswith("- ")]

        construction = section_items("施工情况")
        supervision = section_items("监理情况")
        if title and (construction or supervision):
            entries.append(((title,), construction, supervision))
    return entries


def _match_user(process: str) -> tuple[list[str], list[str]] | None:
    text = (process or "").strip()
    for keywords, construction, supervision in _parse_user_template():
        if any(k in text for k in keywords):
            return list(construction), list(supervision)
    return None


def _chat_sync(messages: list[dict], **kwargs):
    """同步上下文调用异步模型网关（线程内、事件循环内都可安全使用）。"""
    from app.services.model_gateway import chat_completion

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(chat_completion(messages, **kwargs))
    # 已在事件循环内：放到独立线程跑，避免嵌套事件循环报错
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, chat_completion(messages, **kwargs)).result()


def _dynamic_generate(process: str) -> tuple[list[str], list[str]] | None:
    """未知工序：调用模型生成检查项（提示词/参数取自 RAG 配置的 dynamic 段）。"""
    global _DYNAMIC_ENABLED
    config = _load_rag_config().get("dynamic") or {}
    if not _DYNAMIC_ENABLED or not process or not config.get("enabled"):
        return None
    ttl = float(config.get("cache_ttl_seconds") or 0)
    cached = _DYNAMIC_CACHE.get(process)
    if cached and (ttl <= 0 or time.time() - cached[2] < ttl):
        return list(cached[0]), list(cached[1])
    prompt = str(config.get("prompt") or "")
    if not prompt:
        return None
    try:
        kwargs: dict = {"temperature": float(config.get("temperature") or 0)}
        if config.get("max_tokens"):
            kwargs["max_tokens"] = int(config["max_tokens"])
        answer, _ = _chat_sync(
            [{"role": "user", "content": prompt.replace("{{QUERY}}", process)}],
            **kwargs,
        )
        obj = json.loads(str(answer or "").strip().replace("```json", "").replace("```", ""))
        limit = int(config.get("max_items") or 0)

        def _clean(values) -> list[str]:
            items = [str(x).strip() for x in (values or []) if str(x).strip()]
            return items[:limit] if limit > 0 else items

        construction = _clean(obj.get("construction") if isinstance(obj, dict) else None)
        supervision = _clean(obj.get("supervision") if isinstance(obj, dict) else None)
        if construction and supervision:
            _DYNAMIC_CACHE[process] = (construction, supervision, time.time())
            if len(_DYNAMIC_CACHE) > 256:
                _DYNAMIC_CACHE.clear()
            return construction, supervision
    except Exception as e:
        logger.warning("大模型生成旁站检查项失败: %s", e)
        _DYNAMIC_ENABLED = False  # 连续失败时关闭，避免拖慢建记录
    return None


def _rag_generate(query: str, *, project_id: int | None = None
                  ) -> tuple[list[str], list[str], list[str]] | None:
    """RAG：检索范本/规范片段 → 模型抽取检查项。无命中/失败返回 None。"""
    config = _load_rag_config()
    text = (query or "").strip()
    if not config.get("enabled") or not text:
        return None
    try:
        from app.services import rag_index

        version = rag_index.index_version()
    except Exception:  # noqa: BLE001 — 检索不可用不应阻断建档
        return None
    # 缓存 key 带索引版本：知识库/历史记录有新内容入库后，旧答案自动失效
    key = (text, project_id, version)
    ttl = float(config.get("cache_ttl_seconds") or 0)
    cached = _RAG_CACHE.get(key)
    if cached and (ttl <= 0 or time.time() - cached[0] < ttl):
        return list(cached[1]), list(cached[2]), list(cached[3])

    source_types = tuple(
        str(x).strip() for x in (config.get("source_types") or []) if str(x).strip()
    )
    if not source_types:
        return None
    try:
        results = rag_index.search(
            text,
            top_k=int(config.get("top_k") or 5),
            source_types=source_types,
            project_id=project_id,
        )
    except Exception as exc:  # noqa: BLE001 — 检索不可用不应阻断建档
        logger.warning("旁站 RAG 检索失败: %s", exc)
        return None

    min_score = float(config.get("min_score") or 0)
    hits = [item for item in (results or []) if float(item.get("score") or 0) >= min_score]
    if not hits:
        return None

    max_chars = int(config.get("max_chunk_chars") or 0)
    blocks: list[str] = []
    source_names: list[str] = []
    for hit in hits:
        content = str(hit.get("content") or "").strip()
        if not content:
            continue
        name = str(hit.get("source_name") or "").strip()
        blocks.append(f"【{name}】\n{content[:max_chars] if max_chars > 0 else content}")
        if name and name not in source_names:
            source_names.append(name)
    if not blocks:
        return None

    prompt = str(config.get("prompt") or "")
    if not prompt:
        return None
    prompt = prompt.replace("{{QUERY}}", text).replace("{{CONTEXT}}", "\n\n".join(blocks))
    try:
        kwargs: dict = {"temperature": float(config.get("temperature") or 0)}
        if config.get("max_tokens"):
            kwargs["max_tokens"] = int(config["max_tokens"])
        answer, _ = _chat_sync([{"role": "user", "content": prompt}], **kwargs)
        obj = json.loads(str(answer or "").strip().replace("```json", "").replace("```", ""))
    except Exception as exc:  # noqa: BLE001 — 抽取失败回落 JSON 范本
        logger.warning("旁站 RAG 抽取失败: %s", exc)
        return None

    limit = int(config.get("max_items") or 0)

    def _clean(values) -> list[str]:
        out: list[str] = []
        for value in values or []:
            item = str(value).strip().lstrip("-").strip()
            if item and item not in out:
                out.append(item)
        return out[:limit] if limit > 0 else out

    construction = _clean(obj.get("construction") if isinstance(obj, dict) else None)
    supervision = _clean(obj.get("supervision") if isinstance(obj, dict) else None)
    if not construction and not supervision:
        return None
    _RAG_CACHE[key] = (time.time(), construction, supervision, source_names)
    if len(_RAG_CACHE) > 256:
        _RAG_CACHE.clear()
    return construction, supervision, source_names


def match_template(process: str | None, *, allow_dynamic: bool = True, use_rag: bool = False,
                   hint: str = "", project_id: int | None = None
                   ) -> tuple[list[str], list[str], str]:
    """按工序返回 (施工要点, 监理检查项, 来源)。

    启用 RAG：用户自定义 > 学习模板 > RAG 范本检索 > 大模型生成 > 内置 JSON > 通用 JSON。
    未启用 RAG：用户自定义 > 学习模板 > 内置 JSON > 大模型生成 > 通用 JSON。
    """
    text = (process or "").strip()

    hit = _match_user(text)
    if hit:
        return hit[0], hit[1], "自定义模板"

    # 项目内人工确认过的模板优先于检索/生成
    hit = _match_learned(text, project_id)
    if hit:
        return hit[0], hit[1], "学习模板"

    if use_rag:
        query = " ".join(part for part in (text, str(hint or "").strip()) if part).strip()
        rag = _rag_generate(query, project_id=project_id)
        if rag:
            label = "范本检索"
            if rag[2]:
                label = f"范本检索：{'、'.join(rag[2][:2])}"
            return rag[0], rag[1], label
        # RAG 未命中：先走大模型生成，内置 JSON 只做最后防线（2026-12-11 用户选定）
        if allow_dynamic:
            hit = _dynamic_generate(text)
            if hit:
                return hit[0], hit[1], "大模型生成"
        hit = _match_builtin(text)
        if hit:
            return hit[0], hit[1], "内置模板"
    else:
        hit = _match_builtin(text)
        if hit:
            return hit[0], hit[1], "内置模板"
        if allow_dynamic:
            hit = _dynamic_generate(text)
            if hit:
                return hit[0], hit[1], "大模型生成"

    construction, supervision, _ = _load_common_template()
    return construction, supervision, "通用兜底"


def build_prefill(process: str | None, *, allow_dynamic: bool = True, use_rag: bool = False,
                  hint: str = "", project_id: int | None = None) -> dict[str, str]:
    """生成预填内容：施工情况要点 + 监理检查项（每项带待填标记）。

    只带出"该检查什么"，不写"符合要求"等实测结论——现场结果由用户口述或图片补充。
    待填标记从 app/data/pangzhan_common_template.json 的 pending_marker 读取。
    """
    construction, supervision, source = match_template(
        process, allow_dynamic=allow_dynamic, use_rag=use_rag,
        hint=hint, project_id=project_id,
    )
    marker = _load_common_template()[2]
    content_suffix = f"（{marker}）" if marker else ""
    supervision_suffix = f"：{marker}" if marker else ""
    # 分点内容一律换行显示（2026-11-27 用户要求「凡是 1、2… 分点的都要分行」）
    construction_text = "\n".join(f"{i+1}. {x}{content_suffix}" for i, x in enumerate(construction))
    supervision_text = "\n".join(f"{i+1}. {x}{supervision_suffix}" for i, x in enumerate(supervision))
    return {
        "station_content": construction_text,
        "station_supervision_status": supervision_text,
        "source": source,
    }


def prefill_for_fields(process: str | None, fields: dict[str, str], *,
                       content: str = "", allow_dynamic: bool = True,
                       use_rag: bool = False, hint: str = "",
                       project_id: int | None = None) -> dict[str, str]:

    out = {str(key): str(value).strip() for key, value in (fields or {}).items() if str(value).strip()}
    has_content = bool(
        str(content or "").strip()
        or out.get("station_content")
        or out.get("work_content")
    )
    has_supervision = bool(out.get("station_supervision_status") or out.get("supervision"))
    if has_content and has_supervision:
        return out
    prefill = build_prefill(
        process, allow_dynamic=allow_dynamic, use_rag=use_rag,
        hint=hint, project_id=project_id,
    )
    if not has_content:
        text = re.sub(r"【[^】]*】", "", str(prefill.get("station_content") or "")).strip("。；; ")
        if text:
            out["station_content"] = text
    if not has_supervision:
        text = str(prefill.get("station_supervision_status") or "").strip()
        if text:
            out["station_supervision_status"] = text
    return out
