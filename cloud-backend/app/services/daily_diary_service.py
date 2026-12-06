"""个人监理日记自动生成服务（夜间守护 + 服务端补跑共用）。

设计要点（与 period_report_service.generate_supervision_log 的区别）：
* 目标日固定为「刚结束的自然日」（东八区日期 − 1），由守护传入，不由客户端指定；
* 流水部分来自数据库确定性序列化，AI 只做归纳分析，不负责事实陈述；
* 产物同时含「按记录展开的流水」和「归纳后的总结分析」两段；
* 用 diary_generation_runs 唯一键做幂等，重复触发不会产生第二份日记。
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import async_session
from app.models.diary_generation import DiaryGenerationRun
from app.models.document import DocStatus, DocType, Document
from app.models.hazard import Hazard
from app.models.meeting import MeetingMinute
from app.models.parallel import ParallelInspection
from app.models.user import Project, User
from app.models.work_record import WorkRecord
from app.services.period_report_service import WEEKDAY_CN, _next_backoff, now_cn

logger = logging.getLogger(__name__)

# 日记流水的主来源类型；「待定 / other」类型未定，不进正式文书。
SCOPE_DIARY = "diary"
from app.services.report_scopes import SCOPE_LOG
PRIMARY_TYPES = ("巡视", "旁站", "验收", "见证")
ANALYSIS_KEYS = ("overview", "work_summary", "risk_analysis", "follow_up")
MAX_ANALYSIS_CHARS = 2000
MAX_MATERIAL_CHARS = 12000


def target_date_for(now: datetime | None = None) -> date:
    """刚结束的自然日（东八区）。"""
    return (now or now_cn()).date() - timedelta(days=settings.diary_doc_offset_days)


def recent_target_dates(now: datetime | None = None) -> list[date]:
    """目标日 + 最近 N 个自然日，用于停机补偿入队。"""
    base = (now or now_cn()).date()
    return [
        base - timedelta(days=settings.diary_doc_offset_days + back)
        for back in range(max(1, settings.diary_doc_catch_up_days))
    ]


def _day_window(target_date: date) -> tuple[datetime, datetime]:
    return (
        datetime.combine(target_date, datetime.min.time()),
        datetime.combine(target_date + timedelta(days=1), datetime.min.time()),
    )


def _record_time(r: WorkRecord, target_date: date) -> datetime:
    """流水排序时间：优先现场开始时间，其次业务日期，最后创建时间。"""
    for value in (getattr(r, "inspection_start_time", None), getattr(r, "station_start_time", None)):
        if isinstance(value, datetime):
            return value
    if getattr(r, "record_date", None):
        return datetime.combine(r.record_date, datetime.min.time())
    if isinstance(r.created_at, datetime):
        return r.created_at
    return datetime.combine(target_date, datetime.min.time())


def _time_text(value: datetime | None) -> str:
    return value.strftime("%H:%M") if isinstance(value, datetime) else ""


def _clean(text: object, limit: int = 800) -> str:
    return " ".join(str(text or "").split())[:limit]


def _entry_from_record(r: WorkRecord, target_date: date) -> dict:
    when = _record_time(r, target_date)
    place = _clean(" ".join(filter(None, [r.section, r.location])), 200)
    kind = r.record_type or "工作记录"
    if kind == "巡视":
        detail = _clean(r.work_content or r.inspection_remark)
        if r.worker_count:
            detail = f"施工人数 {r.worker_count} 人；{detail}"
    elif kind == "旁站":
        detail = _clean(r.station_content or r.work_content)
        span = "—".join(filter(None, [_time_text(r.station_start_time), _time_text(r.station_end_time)]))
        if span:
            detail = f"{span} {detail}"
        if r.station_conclusion:
            detail = f"{detail}；结论：{_clean(r.station_conclusion, 200)}"
    elif kind == "验收":
        detail = _clean(r.work_content or r.acceptance_guide_ref or "验收")
        detail = f"{detail}；结果：{_clean(r.acceptance_result, 40) or '未填写'}"
        if r.acceptance_participants:
            detail = f"{detail}；参验：{_clean(r.acceptance_participants, 200)}"
    elif kind == "见证":
        detail = _clean(
            " ".join(filter(None, [
                r.witness_material_name, r.witness_material_spec,
                f"取样 {r.witness_quantity}{r.witness_unit}" if r.witness_quantity else "",
                f"结论 {r.witness_accept_result}" if r.witness_accept_result else "",
            ])) or r.work_content
        )
    else:
        detail = _clean(r.work_content or r.remark)
    return {
        "sort_time": when,
        "time": _time_text(when),
        "type": kind,
        "place": place,
        "detail": detail or "（内容待补）",
        "problems": _clean(r.problems),
        "treatment": _clean(r.treatment),
        "source": "工作记录",
        "source_id": r.id,
    }


async def collect_diary_entries(
    db: AsyncSession, project_id: int, author_id: int, target_date: date,
) -> list[dict]:
    """确定性收集当日流水条目。只按业务过滤，不做任何推断。"""
    day_start, day_end = _day_window(target_date)
    entries: list[dict] = []

    rows = (await db.execute(
        select(WorkRecord).where(and_(
            WorkRecord.project_id == project_id,
            WorkRecord.creator_id == author_id,
            WorkRecord.record_type.in_(PRIMARY_TYPES),
            or_(
                WorkRecord.record_date == target_date,
                and_(
                    WorkRecord.record_date.is_(None),
                    WorkRecord.created_at >= day_start,
                    WorkRecord.created_at < day_end,
                ),
            ),
        ))
    )).scalars().all()
    entries.extend(_entry_from_record(r, target_date) for r in rows)

    hazards = (await db.execute(
        select(Hazard).where(and_(
            Hazard.project_id == project_id,
            Hazard.reporter_id == author_id,
            Hazard.created_at >= day_start,
            Hazard.created_at < day_end,
        ))
    )).scalars().all()
    for h in hazards:
        entries.append({
            "sort_time": h.created_at,
            "time": _time_text(h.created_at),
            "type": "隐患",
            "place": _clean(" ".join(filter(None, [h.section, h.location])), 200),
            "detail": _clean(h.top1_risk or h.remark or "安全隐患"),
            "problems": _clean(h.top1_risk),
            "treatment": _clean(f"{h.status} {h.risk_category or ''}"),
            "source": "隐患记录",
            "source_id": h.id,
        })

    parallels = (await db.execute(
        select(ParallelInspection).where(and_(
            ParallelInspection.project_id == project_id,
            ParallelInspection.user_id == author_id,
            ParallelInspection.inspect_date == target_date.isoformat(),
        ))
    )).scalars().all()
    for p in parallels:
        entries.append({
            "sort_time": datetime.combine(target_date, datetime.min.time()),
            "time": "",
            "type": "平行检查",
            "place": _clean(p.part, 200),
            "detail": _clean(f"{p.item}：{p.result_detail}"),
            "problems": _clean(p.treatment) if p.conclusion != "合格" else "",
            "treatment": _clean(p.treatment),
            "source": "平行检查",
            "source_id": p.id,
        })

    meetings = (await db.execute(
        select(MeetingMinute).where(and_(
            MeetingMinute.project_id == project_id,
            MeetingMinute.user_id == author_id,
            MeetingMinute.meeting_date == target_date.isoformat(),
        ))
    )).scalars().all()
    for m in meetings:
        entries.append({
            "sort_time": datetime.combine(target_date, datetime.min.time()),
            "time": "",
            "type": "会议",
            "place": _clean(m.location, 200),
            "detail": _clean(f"{m.title}：{m.content}"),
            "problems": "",
            "treatment": "",
            "source": "会议纪要",
            "source_id": m.id,
        })

    issued = (await db.execute(
        select(Document).where(and_(
            Document.project_id == project_id,
            Document.creator_id == author_id,
            Document.created_at >= day_start,
            Document.created_at < day_end,
            Document.doc_type.in_(("监理工程师通知单（质量类）", "安全隐患整改通知单", "安全隐患整改回复单")),
        ))
    )).scalars().all()
    for d in issued:
        entries.append({
            "sort_time": d.created_at,
            "time": _time_text(d.created_at),
            "type": "发文",
            "place": "",
            "detail": _clean(f"{d.doc_type} {d.title}（{(d.content or {}).get('doc_number') or '#' + str(d.id)}）"),
            "problems": "",
            "treatment": "",
            "source": "监理发文",
            "source_id": d.id,
        })

    entries.sort(key=lambda e: (e["sort_time"], e["source_id"]))
    return entries


def count_entries(entries: list[dict]) -> dict[str, int]:
    counts = {kind: 0 for kind in PRIMARY_TYPES}
    for e in entries:
        counts[e["type"]] = counts.get(e["type"], 0) + 1
    return counts


def build_chronicle_section(entries: list[dict]) -> str:
    """流水：逐条按时间展开，只陈述库中事实，不推断。"""
    if not entries:
        return "当日无有效工作记录。"
    lines: list[str] = []
    for idx, e in enumerate(entries, 1):
        head = f"{idx}. [{e['time'] or '时间未填'}] {e['type']}"
        if e.get("place"):
            head += f" · {e['place']}"
        line = f"{head}：{e['detail']}"
        if e.get("problems"):
            line += f"；发现问题：{e['problems']}"
        if e.get("treatment"):
            line += f"；处理：{e['treatment']}"
        line += f"（{e['source']} #{e['source_id']}）"
        lines.append(line)
    return "\n".join(lines)


def build_fallback_analysis(entries: list[dict], counts: dict[str, int]) -> dict:
    """AI 不可用时的规则归纳（仍为总结，不是逐条罗列）。"""
    parts = [f"{kind} {counts.get(kind, 0)} 条" for kind in PRIMARY_TYPES]
    overview = f"当日共收集 {len(entries)} 条记录，其中 " + "、".join(parts) + "。"
    by_type: dict[str, list[str]] = {}
    for e in entries:
        by_type.setdefault(e["type"], []).append(e["detail"])
    work_summary = "；".join(
        f"{kind}：{'、'.join(items[:3])}" for kind, items in by_type.items() if kind != "隐患"
    ) or "当日未形成施工与监理工作记录。"
    problems = [e for e in entries if e.get("problems")]
    risk_analysis = (
        "；".join(f"{e['type']} {e['place']}：{e['problems']}" for e in problems[:5])
        if problems else "当日记录中未反映需处理的问题。"
    )
    follow_up = (
        "上述发现问题建议按现有整改、复查流程继续跟踪闭环。"
        if problems else "暂无需特别跟踪事项。"
    )
    return {
        "overview": overview,
        "work_summary": work_summary[:MAX_ANALYSIS_CHARS],
        "risk_analysis": risk_analysis[:MAX_ANALYSIS_CHARS],
        "follow_up": follow_up[:MAX_ANALYSIS_CHARS],
        "llm_analyzed": False,
        "analysis_error": "",
    }


async def analyze_diary_with_ai(
    entries: list[dict], counts: dict[str, int], project_name: str, target_date: date,
) -> dict:
    """AI 只做归纳分析；输出严格四字段，失败降级为规则总结。"""
    fallback = build_fallback_analysis(entries, counts)
    if not settings.diary_doc_use_llm:
        return {**fallback, "analysis_error": "AI_DISABLED"}
    payload = {
        "project": project_name,
        "date": target_date.isoformat(),
        "counts": counts,
        "entries": [
            {k: v for k, v in e.items() if k != "sort_time"}
            for e in entries
        ],
    }
    material = json.dumps(payload, ensure_ascii=False, default=str)
    if len(material) > MAX_MATERIAL_CHARS:
        material = material[:MAX_MATERIAL_CHARS] + "…（素材已截断）"
    system = (
        "你是资深监理工程师，负责把当日工作记录归纳成监理日记的总结分析。"
        "只能使用给定素材中的事实，禁止新增数字、部位、人员或结论。"
        "输出严格 JSON 对象，仅含 overview / work_summary / risk_analysis / follow_up "
        "四个字符串字段；语言正式、客观、精炼，每段不超过 600 字。不要输出 Markdown 代码块。"
    )
    try:
        from app.services.ai_client import ai_client

        raw = await ai_client.chat_completion(
            [{"role": "system", "content": system},
             {"role": "user", "content": f"当日素材：\n{material}"}],
            temperature=0.3,
            max_tokens=1600,
        )
        cleaned = str(raw or "").strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3].strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
        parsed = json.loads(cleaned)
        if not isinstance(parsed, dict):
            raise ValueError("AI 输出不是 JSON 对象")
        result = dict(fallback)
        for key in ANALYSIS_KEYS:
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                result[key] = value.strip()[:MAX_ANALYSIS_CHARS]
        result["llm_analyzed"] = True
        result["analysis_error"] = ""
        return result
    except Exception as exc:  # noqa: BLE001 - AI 失败不能阻断日记生成
        logger.warning("监理日记 AI 总结失败，降级规则汇总：%s", exc)
        return {**fallback, "analysis_error": str(exc)[:300]}


def build_diary_brief_section(analysis: dict, counts: dict[str, int]) -> str:
    """个人日记的「小结」只作收尾：2-3 句交代总量与重点工作，细节留给流水。"""
    parts = [f"{kind} {counts.get(kind, 0)} 条" for kind in PRIMARY_TYPES if counts.get(kind)]
    extra = [f"{k} {v} 条" for k, v in counts.items() if k not in PRIMARY_TYPES and v]
    total = sum(int(v or 0) for v in counts.values())
    lead = f"当日共记录 {total} 条"
    if parts or extra:
        lead += f"（{'、'.join(parts + extra)}）"
    body = "；".join(
        text for text in (
            str(analysis.get("overview") or "").strip(),
            str(analysis.get("work_summary") or "").strip(),
        ) if text
    )
    if len(body) > 400:
        body = body[:400] + "…"
    text = f"{lead}。{body}" if body else f"{lead}。"
    if analysis.get("analysis_error"):
        text += "（小结由规则生成）"
    return text


def build_diary_markdown(content: dict, target_date: date) -> str:
    """两段落库即成品：content 中已带章节标题，避免正文与结构化字段漂移。"""
    lines = [
        "# 监理日记",
        "",
        f"- 工程名称：{content.get('project_name') or ''}",
        f"- 文书编号：{content.get('doc_number') or ''}",
        f"- 日期：{target_date.isoformat()}（{WEEKDAY_CN[target_date.weekday()]}）",
    ]
    if content.get("recorder_name"):
        lines.append(f"- 记录人：{content['recorder_name']}")
    lines.extend([
        "",
        str(content.get("chronicle_section") or "").strip(),
        "",
        "## 二、当日工作小结",
        "",
        str(content.get("diary_brief_section") or "").strip(),
        "",
        "## 三、签署",
        "",
        f"- 记录人（签字）：{content.get('recorder_name') or ''}",
        "",
    ])
    return "\n".join(lines)


async def _claim_run(
    db: AsyncSession, project_id: int, author_id: int, target_date: date, *,
    force: bool, scope: str = SCOPE_DIARY,
) -> tuple[DiaryGenerationRun | None, bool]:
    """返回 (台账行, 是否可生成)。False = 已有成功件且未 force。"""
    existing = (await db.execute(
        select(DiaryGenerationRun).where(and_(
            DiaryGenerationRun.project_id == project_id,
            DiaryGenerationRun.author_id == author_id,
            DiaryGenerationRun.target_date == target_date,
            DiaryGenerationRun.scope == scope,
        ))
    )).scalar_one_or_none()
    now = datetime.now()
    if existing is not None:
        if existing.status == "success" and not force:
            return existing, False
        existing.status = "pending"
        existing.attempts = (existing.attempts or 0) + 1
        existing.claimed_at = now
        existing.last_error = None
        await db.flush()
        return existing, True
    run = DiaryGenerationRun(
        project_id=project_id, author_id=author_id, target_date=target_date,
        scope=scope, status="pending", attempts=1, claimed_at=now,
    )
    db.add(run)
    try:
        await db.flush()
    except IntegrityError:
        # 并发：另一 worker 已抢占，本次直接跳过
        await db.rollback()
        return None, False
    return run, True


def _retry_delay(attempts: int) -> float:
    """失败重试退避：1min、2min、4min…，封顶 30min。"""
    return float(min(60 * (2 ** max(0, attempts - 1)), 1800))


async def _mark_failed(
    db: AsyncSession, project_id: int, author_id: int, target_date: date, error: Exception,
    *, scope: str = SCOPE_DIARY,
) -> None:
    """异常路径：rollback 后重新入队并设可见时间，等待下一次消费。"""
    try:
        run = (await db.execute(
            select(DiaryGenerationRun).where(and_(
                DiaryGenerationRun.project_id == project_id,
                DiaryGenerationRun.author_id == author_id,
                DiaryGenerationRun.target_date == target_date,
                DiaryGenerationRun.scope == scope,
            ))
        )).scalar_one_or_none()
        if run is not None:
            attempts = (run.attempts or 0) + 1
            run.status = "failed"
            run.attempts = attempts
            run.last_error = str(error)[:500]
            run.next_attempt_at = datetime.now() + timedelta(seconds=_retry_delay(attempts))
            run.finished_at = datetime.now()
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("日记失败台账写入失败：%s", exc)


async def enqueue_diary_tasks(
    target_date: date | None = None,
    *,
    projects: list[tuple[int, str]] | None = None,
    force: bool = False,
) -> dict:
    """0 点左右的入队动作：把当日每位有四类记录的作者排进单队列。

    队列即 diary_generation_runs 表；唯一键保证同人同日只有一项。
    已成功的不重复入队；失败项可由补跑 force=true 重新置为 queued。
    """
    day = target_date or target_date_for()
    day_start, day_end = _day_window(day)
    report: dict[str, Any] = {"date": day.isoformat(), "enqueued": [], "skipped": []}
    async with async_session() as db:
        if projects is None:
            projects = [
                (p.id, p.name)
                for p in (await db.execute(select(Project).order_by(Project.id))).scalars().all()
            ]
        for pid, _pname in projects:
            rows = (await db.execute(
                select(WorkRecord.creator_id).where(and_(
                    WorkRecord.project_id == pid,
                    WorkRecord.creator_id.isnot(None),
                    WorkRecord.record_type.in_(PRIMARY_TYPES),
                    or_(
                        WorkRecord.record_date == day,
                        and_(
                            WorkRecord.record_date.is_(None),
                            WorkRecord.created_at >= day_start,
                            WorkRecord.created_at < day_end,
                        ),
                    ),
                )).group_by(WorkRecord.creator_id)
            )).all()
            for row in rows:
                uid = row[0]
                if not uid:
                    continue
                key = f"{pid}#{uid}"
                run = (await db.execute(
                    select(DiaryGenerationRun).where(and_(
                        DiaryGenerationRun.project_id == pid,
                        DiaryGenerationRun.author_id == uid,
                        DiaryGenerationRun.target_date == day,
                        DiaryGenerationRun.scope == SCOPE_DIARY,
                    ))
                )).scalar_one_or_none()
                if run is not None and run.status == "success" and not force:
                    report["skipped"].append(f"{key}:already_generated")
                    continue
                now = datetime.now()
                if run is None:
                    run = DiaryGenerationRun(
                        project_id=pid, author_id=uid, target_date=day,
                        scope=SCOPE_DIARY, status="queued", attempts=0,
                    )
                    db.add(run)
                    try:
                        await db.flush()
                    except IntegrityError:
                        await db.rollback()
                        report["skipped"].append(f"{key}:concurrent_enqueue")
                        continue
                run.status = "queued"
                run.enqueued_at = now
                run.next_attempt_at = None
                run.last_error = None
                report["enqueued"].append(key)
        await db.commit()
    return report


async def process_one_task(
    target_date: date | None = None, *, force: bool = False,
    scope: str | None = None,
) -> dict | None:
    """从单队列取一项生成；日记与项目日志共用队列，一次只处理一项。"""
    async with async_session() as db:
        now = datetime.now()
        conditions = [
            DiaryGenerationRun.status.in_(("queued", "failed")),
            or_(
                DiaryGenerationRun.next_attempt_at.is_(None),
                DiaryGenerationRun.next_attempt_at <= now,
            ),
        ]
        if target_date is not None:
            conditions.append(DiaryGenerationRun.target_date == target_date)
        if scope is not None:
            conditions.append(DiaryGenerationRun.scope == scope)
        run = (await db.execute(
            select(DiaryGenerationRun)
            .where(and_(*conditions))
            .order_by(
                case((DiaryGenerationRun.status == "queued", 0), else_=1).asc(),
                DiaryGenerationRun.id.asc(),
            )
            .limit(1)
        )).scalar_one_or_none()
        if run is None:
            return None
        run.status = "running"
        run.started_at = now
        run.attempts = (run.attempts or 0) + 1
        await db.commit()
        item_scope = run.scope or SCOPE_DIARY
        key = f"{item_scope}:{run.project_id}#{run.author_id}"
        try:
            if item_scope == SCOPE_LOG:
                result = await generate_auto_project_log(
                    db, run.project_id, run.target_date,
                    force=force, trigger="queue", _run=run,
                )
            else:
                result = await generate_auto_diary(
                    db, run.project_id, run.author_id, run.target_date,
                    force=force, trigger="queue", _run=run,
                )
            logger.info("[文书队列] %s %s：%s", run.target_date, key,
                        result.get("reason") or result.get("doc_id"))
            return {"key": key, "target_date": run.target_date.isoformat(),
                    "scope": item_scope, **result}
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            await _mark_failed(
                db, run.project_id, run.author_id, run.target_date, exc,
                scope=item_scope,
            )
            logger.exception("[文书队列] %s 生成失败", key)
            return {"key": key, "target_date": run.target_date.isoformat(),
                    "scope": item_scope, "skipped": True,
                    "reason": "failed", "error": str(exc)[:200]}


async def process_one_diary_task(
    target_date: date | None = None, *, force: bool = False,
) -> dict | None:
    """兼容入口：只消费个人日记任务。"""
    return await process_one_task(
        target_date, force=force, scope=SCOPE_DIARY,
    )


async def generate_auto_diary(
    db: AsyncSession,
    project_id: int,
    author_id: int,
    target_date: date,
    *,
    force: bool = False,
    trigger: str = "scheduled",
    _run: DiaryGenerationRun | None = None,
) -> dict:
    """为指定作者生成目标日的监理日记。返回 {doc_id, skipped, reason, ...}。

    ``_run`` 由单队列消费者传入已抢占的 queued/running 行，跳过 _claim_run，
    保证一次只有一个消费者持有一行；API/对话入口仍走 _claim_run。
    """
    if _run is not None:
        run, can_generate = _run, True
    else:
        run, can_generate = await _claim_run(db, project_id, author_id, target_date, force=force)
    if run is None:
        return {"skipped": True, "reason": "concurrent_claim"}
    if not can_generate:
        return {
            "skipped": True,
            "reason": "already_generated",
            "doc_id": run.doc_id,
        }

    author = await db.get(User, author_id)
    project = await db.get(Project, project_id)
    if author is None or project is None:
        raise ValueError(f"作者 {author_id} 或项目 {project_id} 不存在")

    entries = await collect_diary_entries(db, project_id, author_id, target_date)
    primary = [e for e in entries if e["type"] in PRIMARY_TYPES]
    if not primary:
        run.status = "skipped"
        run.source_count = len(entries)
        run.finished_at = datetime.now()
        run.last_error = "no_primary_records"
        await db.commit()
        return {"skipped": True, "reason": "no_primary_records"}

    counts = count_entries(entries)
    analysis = await analyze_diary_with_ai(entries, counts, project.name or "", target_date)
    chronicle = build_chronicle_section(entries)
    brief = build_diary_brief_section(analysis, counts)

    doc_number = f"GD-JL-RJ-{project_id}-{target_date.strftime('%Y%m%d')}-{author_id}"
    title = f"监理日记_{target_date.isoformat()}"
    doc = None
    if run.doc_id:
        doc = await db.get(Document, run.doc_id)
    if doc is None:
        doc = Document(
            doc_type=DocType.SUPERVISION_DIARY.value,
            title=title,
            form_code="jianli_riji",
            project_id=project_id,
            creator_id=author_id,
            status=DocStatus.ARCHIVED.value,
        )
        db.add(doc)
        await db.flush()
    content = {
        "project_name": project.name or "",
        "doc_number": doc_number,
        "date": target_date.isoformat(),
        "weekday": WEEKDAY_CN[target_date.weekday()],
        "supervisor": author.real_name or "",
        "recorder_name": author.real_name or "",
        "chronicle_section": f"## 一、当日记录流水（按时间）\n\n{chronicle}",
        "diary_brief_section": brief,
        "analysis": analysis,
        "llm_analyzed": bool(analysis.get("llm_analyzed")),
        "source_count": len(entries),
        "record_type_counts": counts,
        "source_record_ids": [e["source_id"] for e in entries],
        "generation": {
            "trigger": trigger,
            "target_date": target_date.isoformat(),
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        },
        # 兼容旧键，保证 PDF/预览链路不丢栏目
        "construction_progress": "；".join(e["detail"] for e in primary[:5]),
        "supervision_section": str(analysis.get("work_summary") or ""),
        "problems_section": str(analysis.get("risk_analysis") or ""),
        "other_section": str(analysis.get("follow_up") or ""),
        "material_section": "；".join(e["detail"] for e in entries if e["type"] == "见证") or "当日无材料进场及见证取样。",
        "acceptance_section": "；".join(e["detail"] for e in entries if e["type"] == "验收") or "当日无验收记录。",
        "parallel_section": "；".join(e["detail"] for e in entries if e["type"] == "平行检查") or "当日无平行检查记录。",
        "meeting_section": "；".join(e["detail"] for e in entries if e["type"] == "会议") or "无。",
        "document_section": "；".join(e["detail"] for e in entries if e["type"] == "发文") or "无。",
        "closure_section": "无。",
        "report_section": "无。",
        "misc_section": "无。",
    }
    doc.title = title
    doc.doc_type = DocType.SUPERVISION_DIARY.value
    doc.form_code = "jianli_riji"
    doc.status = DocStatus.ARCHIVED.value
    doc.content = content

    md_text = build_diary_markdown(content, target_date)
    md_filename = f"doc_{doc.id}_监理日记_{target_date.isoformat()}.md"
    settings.export_dir.mkdir(parents=True, exist_ok=True)
    md_path = settings.export_dir / md_filename
    md_path.write_text(md_text, encoding="utf-8")
    doc.markdown_path = f"/exports/{md_filename}"

    try:
        from app.services.project_archive import sync_document_to_project_archive
        await sync_document_to_project_archive(db, doc, author)
    except Exception as exc:  # noqa: BLE001 - 归档失败不吞掉日记本体
        logger.warning("监理日记归档失败（文书已入库）：%s", exc)

    run.status = "success"
    run.doc_id = doc.id
    run.source_count = len(entries)
    run.finished_at = datetime.now()
    run.last_error = None
    await db.commit()
    return {
        "doc_id": doc.id,
        "doc_number": doc_number,
        "markdown_url": doc.markdown_path,
        "skipped": False,
        "llm_analyzed": bool(analysis.get("llm_analyzed")),
        "summary": {**counts, "total": len(entries)},
    }


async def collect_project_diaries(
    db: AsyncSession, project_id: int, target_date: date,
) -> list[dict]:
    """项目日志的唯一素材：当天该项目所有成员已生成的个人监理日记。

    不再直接汇总工作记录——个人日记已经把本人当天的巡视/旁站/验收/见证、
    隐患、平检、会议、发文整理过一遍；项目日志只做二次汇集，避免两套口径。
    """
    rows = (await db.execute(
        select(Document, User).outerjoin(User, User.id == Document.creator_id).where(and_(
            Document.project_id == project_id,
            Document.doc_type == DocType.SUPERVISION_DIARY.value,
            Document.title == f"监理日记_{target_date.isoformat()}",
        )).order_by(Document.id)
    )).all()
    # 历史 force 生成可能留下同人同日多份，只取最新一份
    latest: dict[int, tuple[Document, User | None]] = {}
    for doc, user in rows:
        latest[doc.creator_id] = (doc, user)
    diaries = []
    for doc, user in sorted(latest.values(), key=lambda item: item[0].id):
        content = doc.content or {}
        diaries.append({
            "doc_id": doc.id,
            "author_id": doc.creator_id,
            "author": (user.real_name if user else None)
            or content.get("recorder_name") or f"用户{doc.creator_id}",
            "chronicle": str(content.get("chronicle_section") or "").strip(),
            "summary": str(
                content.get("diary_brief_section")
                or content.get("summary_analysis_section")
                or ""
            ).strip(),
            "analysis": content.get("analysis") or {},
            "source_count": int(content.get("source_count") or 0),
            "record_type_counts": content.get("record_type_counts") or {},
        })
    return diaries


PROJECT_LOG_KEYS = (
    "construction_progress", "supervision_work",
    "problems_treatment", "other_matters",
)


def _merge_texts(values: list[str], limit: int = 1200) -> str:
    """去重合并同类句子，避免同一句话在日志里重复出现。"""
    seen: list[str] = []
    for value in values:
        text = str(value or "").strip().strip("。；")
        if text and text not in seen:
            seen.append(text)
    return "；".join(seen)[:limit]


def build_project_log_fallback(diaries: list[dict], counts: dict[str, int]) -> dict:
    """AI 不可用时的规则汇总：按栏目合并关键句，不罗列全部流水。"""
    total = sum(item["source_count"] for item in diaries)
    parts = [f"{kind} {counts.get(kind, 0)} 条" for kind in PRIMARY_TYPES if counts.get(kind)]
    construction = _merge_texts([
        str(item["analysis"].get("work_summary") or "") for item in diaries
    ]) or "当日各成员工作记录未形成可归纳的施工进展描述。"
    supervision = (
        f"当日共 {len(diaries)} 名监理人员形成 {total} 条有效工作记录"
        + (f"（{'、'.join(parts)}）" if parts else "")
        + "。各成员按分工完成现场巡视、旁站、验收与见证，具体情况见个人监理日记。"
    )
    problems = _merge_texts([
        str(item["analysis"].get("risk_analysis") or "") for item in diaries
    ]) or "当日未反映需处理的问题。"
    other = _merge_texts([
        str(item["analysis"].get("follow_up") or "") for item in diaries
    ]) or "无其他需说明事项。"
    return {
        "construction_progress": construction,
        "supervision_work": supervision,
        "problems_treatment": problems,
        "other_matters": other,
        "llm_analyzed": False,
        "analysis_error": "",
    }


async def analyze_project_log_with_ai(
    diaries: list[dict], counts: dict[str, int], project_name: str, target_date: date,
) -> dict:
    """把多份个人日记汇总成一篇项目日志正文，而不是逐条罗列。

    粒度原则：能合并的同类事项合并；只有影响施工/安全/验收结论的关键事项，
    才展开部位、时间、处理结果等细节。
    """
    fallback = build_project_log_fallback(diaries, counts)
    if not settings.diary_doc_use_llm:
        return {**fallback, "analysis_error": "AI_DISABLED"}
    material = json.dumps({
        "project": project_name,
        "date": target_date.isoformat(),
        "counts": counts,
        "members": [
            {
                "author": item["author"],
                "record_count": item["source_count"],
                "summary": item["summary"][:2000],
                "analysis": item["analysis"],
            }
            for item in diaries
        ],
    }, ensure_ascii=False, default=str)
    if len(material) > MAX_MATERIAL_CHARS:
        material = material[:MAX_MATERIAL_CHARS] + "…（素材已截断）"
    system = (
        "你是总监理工程师，要把多名监理人员的个人日记汇总成一篇项目监理日志。"
        "要求：以归纳总结为主，禁止逐条罗列流水、禁止按人分段抄日记；"
        "同类事项合并，概括共性；只有影响施工、安全或验收结论的关键事项才展开"
        "部位、时间、处理结果等细节。只能使用给定素材，禁止新增事实或数字。"
        "输出严格 JSON，仅含 construction_progress（施工进展）、supervision_work"
        "（监理工作情况）、problems_treatment（存在问题及处理）、other_matters"
        "（其他事项）四个字符串字段，每段 200-600 字，不要 Markdown 代码块。"
    )
    try:
        from app.services.ai_client import ai_client

        raw = await ai_client.chat_completion(
            [{"role": "system", "content": system},
             {"role": "user", "content": f"当日素材：\n{material}"}],
            temperature=0.3,
            max_tokens=1800,
        )
        cleaned = str(raw or "").strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3].strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
        parsed = json.loads(cleaned)
        if not isinstance(parsed, dict):
            raise ValueError("AI 输出不是 JSON 对象")
        result = dict(fallback)
        for key in PROJECT_LOG_KEYS:
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                result[key] = value.strip()[:MAX_ANALYSIS_CHARS]
        result["llm_analyzed"] = True
        result["analysis_error"] = ""
        return result
    except Exception as exc:  # noqa: BLE001
        logger.warning("项目监理日志 AI 汇总失败，降级规则汇总：%s", exc)
        return {**fallback, "analysis_error": str(exc)[:300]}


def build_project_log_markdown(content: dict, target_date: date) -> str:
    """项目日志正文：四段归纳，不出现逐人流水。"""
    lines = [
        "# 监理日志",
        "",
        f"- 工程名称：{content.get('project_name') or ''}",
        f"- 文书编号：{content.get('doc_number') or ''}",
        f"- 日期：{target_date.isoformat()}（{WEEKDAY_CN[target_date.weekday()]}）",
        f"- 汇总依据：{content.get('diary_count') or 0} 份个人监理日记",
        "",
        "## 一、施工进展情况",
        str(content.get("construction_progress") or "当日无施工进展记录。"),
        "",
        "## 二、监理工作情况",
        str(content.get("supervision_section") or "当日无监理工作记录。"),
        "",
        "## 三、存在问题及处理情况",
        str(content.get("problems_section") or "当日无问题记录。"),
        "",
        "## 四、其他有关事项",
        str(content.get("other_section") or "无。"),
        "",
        "## 五、签署",
        "",
        f"- 总监理工程师（签字）：{content.get('supervisor') or ''}",
        "",
    ]
    return "\n".join(lines)


MAX_DIARY_ATTEMPTS = 3


async def project_diaries_pending(
    db: AsyncSession, project_id: int, target_date: date,
) -> bool:
    """该项目当天的个人日记是否还没跑完。

    项目日志必须等所有个人日记完成后再汇集；失败超过 MAX_DIARY_ATTEMPTS 的
    单人不再无限阻塞，按已有日记出日志并在正文标注未纳入成员。
    """
    rows = (await db.execute(
        select(DiaryGenerationRun.status, DiaryGenerationRun.attempts).where(and_(
            DiaryGenerationRun.project_id == project_id,
            DiaryGenerationRun.target_date == target_date,
            DiaryGenerationRun.scope == SCOPE_DIARY,
        ))
    )).all()
    for status, attempts in rows:
        if status in ("queued", "running"):
            return True
        if status == "failed" and (attempts or 0) < MAX_DIARY_ATTEMPTS:
            return True
    return False


async def generate_auto_project_log(
    db: AsyncSession,
    project_id: int,
    target_date: date,
    *,
    force: bool = False,
    trigger: str = "queue",
    _run: DiaryGenerationRun | None = None,
) -> dict:
    """项目级监理日志：汇集当天全项目成员的个人日记，AI 归纳成文。"""
    from app.services.period_report_service import (
        daily_log_form_code, is_municipal, pick_creator,
    )

    if _run is not None:
        run, can_generate = _run, True
    else:
        signer0 = await pick_creator(db, project_id)
        if signer0 is None:
            return {"skipped": True, "reason": "no_member"}
        run, can_generate = await _claim_run(
            db, project_id, signer0.id, target_date,
            force=force, scope=SCOPE_LOG,
        )
    if run is None:
        return {"skipped": True, "reason": "concurrent_claim"}
    if not can_generate:
        return {"skipped": True, "reason": "already_generated", "doc_id": run.doc_id}

    author = await db.get(User, run.author_id)
    project = await db.get(Project, project_id)
    if author is None or project is None:
        raise ValueError(f"项目 {project_id} 或落款人 {run.author_id} 不存在")

    if await project_diaries_pending(db, project_id, target_date):
        # 还有成员日记没跑完：把日志任务延后，等日记汇集齐了再生成。
        run.status = "queued"
        run.next_attempt_at = datetime.now() + timedelta(seconds=120)
        await db.commit()
        return {"skipped": True, "reason": "waiting_for_diaries", "deferred": True}

    diaries = await collect_project_diaries(db, project_id, target_date)
    if not diaries or not any(item["source_count"] > 0 for item in diaries):
        run.status = "skipped"
        run.source_count = 0
        run.finished_at = datetime.now()
        run.last_error = "no_diaries"
        await db.commit()
        return {"skipped": True, "reason": "no_diaries"}

    counts: dict[str, int] = {}
    for item in diaries:
        for key, value in (item.get("record_type_counts") or {}).items():
            counts[key] = counts.get(key, 0) + int(value or 0)
    summary = await analyze_project_log_with_ai(
        diaries, counts, project.name or "", target_date,
    )
    title = f"监理日志_{target_date.isoformat()}"
    doc_number = f"GD-JL-{project_id}-{target_date.strftime('%Y%m%d')}"

    doc = await db.get(Document, run.doc_id) if run.doc_id else None
    if doc is None:
        doc = Document(
            doc_type=DocType.SUPERVISION_LOG.value, title=title,
            form_code="gd_b_220_rizhi", project_id=project_id,
            creator_id=author.id, status=DocStatus.DRAFT.value,
        )
        db.add(doc)
        await db.flush()
    content = {
        "project_name": project.name or "",
        "doc_number": doc_number,
        "date": target_date.isoformat(),
        "weekday": WEEKDAY_CN[target_date.weekday()],
        "supervisor": author.real_name or "",
        "supervisor_level": author.supervisor_level or "",
        "project_summary": summary,
        "llm_analyzed": bool(summary.get("llm_analyzed")),
        "source_count": sum(item["source_count"] for item in diaries),
        "source_diary_ids": [item["doc_id"] for item in diaries],
        "diary_authors": [item["author"] for item in diaries],
        "diary_count": len(diaries),
        "generation": {
            "trigger": trigger, "target_date": target_date.isoformat(),
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "scope": SCOPE_LOG,
            "assembled_from": "personal_diaries",
        },
        # 四段汇总直接落 GD-B-220 栏目，正文不再拼接逐人流水
        "construction_progress": str(summary.get("construction_progress") or ""),
        "supervision_section": str(summary.get("supervision_work") or ""),
        "problems_section": str(summary.get("problems_treatment") or ""),
        "other_section": str(summary.get("other_matters") or ""),
        "misc_section": str(summary.get("other_matters") or ""),
        "material_section": "",
        "acceptance_section": "",
        "parallel_section": "",
        "meeting_section": "",
        "document_section": "",
        "closure_section": "", "report_section": "",
    }
    doc.title = title
    doc.doc_type = DocType.SUPERVISION_LOG.value
    doc.form_code = daily_log_form_code(project) if is_municipal(project) else "gd_b_220_rizhi"
    doc.status = DocStatus.DRAFT.value
    doc.content = content
    md_filename = f"doc_{doc.id}_监理日志_{target_date.isoformat()}.md"
    settings.export_dir.mkdir(parents=True, exist_ok=True)
    (settings.export_dir / md_filename).write_text(
        build_project_log_markdown(content, target_date),
        encoding="utf-8",
    )
    doc.markdown_path = f"/exports/{md_filename}"

    # 省统表 docx→PDF：失败不阻断入库，保留 Markdown 与 content 兼容键
    try:
        from app.services.form_renderer import render_form
        render_content = dict(content)
        docx_out = await asyncio.to_thread(render_form, doc.form_code, render_content)
        doc.docx_path = f"/exports/{docx_out.name}"
        from app.services.docx2pdf import convert_docx_to_pdf
        pdf_filename = f"doc_{doc.id}_监理日志_{target_date.isoformat()}.pdf"
        await asyncio.to_thread(
            convert_docx_to_pdf, str(docx_out), str(settings.export_dir / pdf_filename)
        )
        doc.pdf_path = f"/exports/{pdf_filename}"
    except Exception as exc:  # noqa: BLE001
        logger.warning("项目监理日志省统表渲染失败（文书已入库）：%s", exc)

    try:
        from app.services.project_archive import sync_document_to_project_archive
        await sync_document_to_project_archive(db, doc, author)
    except Exception as exc:  # noqa: BLE001
        logger.warning("项目监理日志归档失败：%s", exc)

    run.status = "success"
    run.doc_id = doc.id
    run.source_count = sum(item["source_count"] for item in diaries)
    run.finished_at = datetime.now()
    run.last_error = None
    await db.commit()
    return {
        "doc_id": doc.id, "doc_number": doc_number,
        "markdown_url": doc.markdown_path, "skipped": False,
        "llm_analyzed": bool(summary.get("llm_analyzed")),
        "summary": {**counts, "total": run.source_count, "diaries": len(diaries)},
    }


async def enqueue_project_log_tasks(
    target_date: date | None = None,
    *,
    projects: list[tuple[int, str]] | None = None,
    force: bool = False,
) -> dict:
    """项目级监理日志入队：每个项目一项，落款人取项目创建人。"""
    from app.services.period_report_service import pick_creator

    day = target_date or target_date_for()
    report: dict[str, Any] = {"date": day.isoformat(), "enqueued": [], "skipped": []}
    async with async_session() as db:
        if projects is None:
            projects = [
                (p.id, p.name)
                for p in (await db.execute(select(Project).order_by(Project.id))).scalars().all()
            ]
        for pid, _pname in projects:
            signer = await pick_creator(db, pid)
            if signer is None:
                report["skipped"].append(f"{pid}:no_member")
                continue
            key = f"{pid}#{signer.id}"
            run = (await db.execute(
                select(DiaryGenerationRun).where(and_(
                    DiaryGenerationRun.project_id == pid,
                    DiaryGenerationRun.author_id == signer.id,
                    DiaryGenerationRun.target_date == day,
                    DiaryGenerationRun.scope == SCOPE_LOG,
                ))
            )).scalar_one_or_none()
            if run is not None and run.status == "success" and not force:
                report["skipped"].append(f"{key}:already_generated")
                continue
            now = datetime.now()
            if run is None:
                run = DiaryGenerationRun(
                    project_id=pid, author_id=signer.id, target_date=day,
                    scope=SCOPE_LOG, status="queued", attempts=0,
                )
                db.add(run)
                try:
                    await db.flush()
                except IntegrityError:
                    await db.rollback()
                    report["skipped"].append(f"{key}:concurrent_enqueue")
                    continue
            run.status = "queued"
            run.enqueued_at = now
            run.next_attempt_at = None
            run.last_error = None
            report["enqueued"].append(key)
        await db.commit()
    return report


async def enqueue_night_batch(target_date: date | None = None) -> dict:
    """按项目顺序入队：项目内先排全部个人日记，再排项目日志。

    FIFO 队列因此会先把该项目所有人的日记跑完，才轮到日志任务；
    加上生成前的 pending 检查，日志不会漏人。
    """
    day = target_date or target_date_for()
    async with async_session() as db:
        projects = [
            (p.id, p.name)
            for p in (await db.execute(select(Project).order_by(Project.id))).scalars().all()
        ]
    diary_total, log_total, skipped_total = 0, 0, 0
    for project in projects:
        diary = await enqueue_diary_tasks(day, projects=[project])
        log = await enqueue_project_log_tasks(day, projects=[project])
        diary_total += len(diary["enqueued"])
        log_total += len(log["enqueued"])
        skipped_total += len(diary["skipped"]) + len(log["skipped"])
    return {
        "date": day.isoformat(), "diaries": diary_total,
        "logs": log_total, "skipped": skipped_total,
    }


async def generate_diary_batch(
    target_date: date | None = None,
    *,
    projects: list[tuple[int, str]] | None = None,
    force: bool = False,
) -> dict:
    """兼容入口：先入队，再把队列排空（每次仍只处理一个人）。"""
    day = target_date or target_date_for()
    enq = await enqueue_diary_tasks(day, projects=projects, force=force)
    report: dict[str, Any] = {
        "date": day.isoformat(), "authors": len(enq["enqueued"]),
        "created": [], "skipped": list(enq["skipped"]), "errors": [],
    }
    while True:
        res = await process_one_diary_task(day, force=force)
        if res is None:
            break
        if res.get("reason") == "failed":
            report["errors"].append(f"{res['key']} {res.get('error')}")
        elif res.get("skipped"):
            report["skipped"].append(f"{res['key']}:{res.get('reason')}")
        else:
            report["created"].append(f"{res['key']}#{res.get('doc_id')}")
    return report


async def diary_report_worker() -> None:
    """夜间守护：到点入队，然后单队列逐个生成；队列持久化，重启可续跑。"""
    logger.info(
        "[文书队列] 守护启动：每日 %02d:%02d（东八区）入队前 %s 天的个人日记与项目日志，"
        "随后逐个生成（DIARY_DOC_AUTO=%s）",
        settings.diary_doc_hour, settings.diary_doc_minute,
        settings.diary_doc_offset_days, settings.diary_doc_auto,
    )
    await asyncio.sleep(settings.diary_doc_initial_delay)
    enqueued_date: date | None = None
    fail_date: str | None = None
    fail_count = 0
    while True:
        sleep_for = 60
        try:
            now = now_cn()
            today = now.date()
            due = (now.hour, now.minute) >= (settings.diary_doc_hour, settings.diary_doc_minute)
            if settings.diary_doc_auto and enqueued_date != today and due:
                # 目标日 + 最近 N 天补偿：停机/漏跑后重启也能补齐；
                # 无记录的日期不入队、已有成功日记的日期跳过，可安全重复执行。
                summary = []
                for day in recent_target_dates(now):
                    enq = await enqueue_night_batch(day)
                    summary.append(
                        f"{enq['date']}:日记{enq['diaries']}人"
                        f"/日志{enq['logs']}项目"
                    )
                enqueued_date = today
                logger.info("[文书队列] 入队完成 %s", "、".join(summary))
            # 单队列：每次只取一项；空队列或失败项未到重试时间时慢轮询。
            # 进程重启后队列仍在表里，不等到点也会继续消费。
            res = await process_one_task()
            if res is not None:
                sleep_for = settings.diary_doc_consume_delay
                fail_date, fail_count = None, 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            today_key = now_cn().date().isoformat()
            fail_date, fail_count, sleep_for = _next_backoff(today_key, fail_date, fail_count)
            logger.warning("[监理日记队列] 守护异常（第 %s 次）：%s", fail_count, exc)
        await asyncio.sleep(sleep_for)
