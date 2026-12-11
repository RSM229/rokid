"""FastAPI 应用实例与路由注册"""
import logging
import os
import asyncio
import socket
import time
import uuid
from contextlib import suppress
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import (
    settings,
    get_cors_origins,
    check_production_security,
    check_critical_security,)
from app.services import model_gateway
from app.services import metrics
from app.routers import auth, hazard, document, knowledge, ledger, watermark, simulator, local_ai
from app.routers import work_record, task, collaboration, knowledge_graph, project
from app.routers import media, miniprogram_auth
from app.routers import signature, inspection, ws
from app.routers import acceptance_template, wechat_notice
from app.routers import knowledge_base, note
from app.routers import omni
from app.routers import model_settings
from app.routers import form_doc
from app.routers import work_session
from app.routers import provform, meeting, progress, parallel, resources, visa, equipment, archive
from app.routers import stats_company
from app.routers import szcj_push
from app.routers import szjt_sso
from app.routers import files
from app.routers import role_permissions
from app.routers import agent
from app.routers import agent_tasks
from app.routers import image_archive
from app.services.period_report_service import daily_report_worker
from app.services.daily_diary_service import diary_report_worker
from app.services.quality_guard import quality_guard_worker
from app.services import metrics
from app.db import close_db, ensure_agent_history_schema, init_db

# 项目原先没有任何 logging 配置：root logger 无 handler，于是所有 logger.info
# （RAG 预热结果、索引载入规模、增量刷新…）静默丢失，只剩 WARNING 借
# logging.lastResort 落到 stderr —— 「索引到底刷没刷」只能靠猜。
# 这里补一个最小配置：控制台（保留原效果）+ 文件轮转（持久化）。
# uvicorn 的 dictConfig 是 disable_existing_loggers=False 且不含 root 键，
# 不会覆盖它；uvicorn --reload 重启会重复执行，但 basicConfig 幂等，无害。
_LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

_logs_dir = Path(os.getenv("LOG_DIR", str(Path(os.getenv("EXPORT_DIR", "./exports")).parent / "logs")))
_logs_dir.mkdir(parents=True, exist_ok=True)
_file_handler = RotatingFileHandler(
    _logs_dir / f"app-{socket.gethostname()}-{os.getpid()}.log",
    maxBytes=int(os.getenv("LOG_MAX_BYTES", str(10 * 1024 * 1024))),  # 10MB
    backupCount=int(os.getenv("LOG_BACKUP_COUNT", "10")),
    encoding="utf-8",
)
_file_handler.setLevel(_LOG_LEVEL)
_file_handler.setFormatter(logging.Formatter(_LOG_FORMAT, _DATE_FORMAT))

logging.basicConfig(
    level=_LOG_LEVEL,
    format=_LOG_FORMAT,
    datefmt=_DATE_FORMAT,
    handlers=[logging.StreamHandler(), _file_handler],
    force=True,
)

logger = logging.getLogger(__name__)
APP_DIR = Path(__file__).resolve().parent


_scheduler_lock_handle = None


def _acquire_scheduler_leader() -> bool:
    """多 worker 只允许一个进程启动后台调度；文件锁随进程退出释放。"""
    global _scheduler_lock_handle
    try:
        import fcntl
        import os
    except ImportError:
        return True
    path = os.getenv("AGENT_SCHEDULER_LOCK", "/tmp/gdjl_scheduler.lock")
    # 有 Redis 时由 scheduler_controller 做跨进程租约；文件锁只用于无 Redis 单容器。
    if os.getenv("REDIS_URL", "").strip():
        return False
    handle = open(path, "a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return False
    _scheduler_lock_handle = handle
    return True


async def _loop_lag_monitor() -> None:
    interval = 0.1
    while True:
        started = time.monotonic()
        await asyncio.sleep(interval)
        metrics.EVENT_LOOP_LAG.set(max(0.0, (time.monotonic() - started) - interval))


@asynccontextmanager
async def lifespan(app: FastAPI):
    leader = _acquire_scheduler_leader()
    if not leader:
        logger.info("[调度] 本 worker 不是 leader，跳过周期文书/日记/质量守护/RAG 增量")
    # 致命项自检：不看 DEBUG 开关，永远执行（DEBUG 漏配无法掩盖认证风险）
    for issue in check_critical_security():
        logger.critical(f"[安全检查·致命] {issue}")

    # 生产环境安全检查
    security_warnings = check_production_security()
    for w in security_warnings:
        logger.warning(f"[安全检查] {w}")
    if security_warnings and not settings.debug and settings.strict_production_config:
        raise RuntimeError(
            "生产配置检查失败：" + "；".join(security_warnings)
        )

    if os.getenv("GDJL_SKIP_DB_INIT", "false").lower() == "true":
        logger.info("本地共享业务库模式：跳过自动建表、字段迁移和种子数据初始化")
        from app.db import async_session
        from app.services.permissions import load_matrix

        async with async_session() as db:
            await load_matrix(db)
    else:
        await init_db()
    # This new, isolated table backs account-level chat history. It is safe to
    # create idempotently even when the rest of the shared-DB init is skipped.
    await ensure_agent_history_schema()
    # 2026-11-09：会话/草稿/聊天记录按项目隔离；老数据回填当前项目（best-effort）。
    from app.db import backfill_agent_project_columns

    await backfill_agent_project_columns()
    # RAG 检索预热：把嵌入模型、分词器、索引缓存提前建好，
    # 否则首个检索请求要承担 95MB 模型加载 + 建 BM25 的全部开销。
    # 预热失败不影响服务启动，检索会自动回退关键词模式。
    rag = None
    try:
        from app.services import rag_index as rag

        warm = await asyncio.to_thread(rag.warmup)
        logger.info(f"[RAG] 预热结果：{warm}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[RAG] 预热失败，检索将回退关键词模式：{exc}")

    # 后台调度：Redis 租约 leader；只有一个实例启动周期文书/日记/质量守护/RAG 增量。
    scheduler_tasks: list[asyncio.Task] = []
    scheduler_client = None

    async def start_schedulers() -> None:
        if scheduler_tasks:
            return
        if rag is not None:
            scheduler_tasks.append(asyncio.create_task(rag.incremental_worker()))
        if settings.daily_doc_auto:
            scheduler_tasks.append(asyncio.create_task(daily_report_worker()))
        if settings.diary_doc_auto:
            scheduler_tasks.append(asyncio.create_task(diary_report_worker()))
        scheduler_tasks.append(asyncio.create_task(quality_guard_worker()))
        metrics.set_scheduler_leader(True)
        logger.info("[调度] 本实例成为 leader，启动后台任务")

    async def stop_schedulers() -> None:
        for task in list(scheduler_tasks):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        scheduler_tasks.clear()
        metrics.set_scheduler_leader(False)

    async def scheduler_controller() -> None:
        nonlocal scheduler_client
        token = uuid.uuid4().hex
        key = "gdjl:scheduler:leader"
        redis_url = str(getattr(settings, "redis_url", "") or "")
        if redis_url:
            import redis.asyncio as redis_asyncio

            scheduler_client = redis_asyncio.from_url(
                redis_url, encoding="utf-8", decode_responses=True,
                socket_connect_timeout=2, socket_timeout=2,
            )
        while True:
            try:
                if not scheduler_tasks:
                    if scheduler_client is not None:
                        acquired = await scheduler_client.set(key, token, nx=True, px=30000)
                    else:
                        acquired = leader
                    if acquired:
                        await start_schedulers()
                elif scheduler_client is not None:
                    renewed = await scheduler_client.set(key, token, xx=True, px=30000)
                    if not renewed:
                        logger.warning("[调度] leader 租约丢失，停止本实例后台任务")
                        await stop_schedulers()
            except Exception:
                logger.warning("[调度] leader 租约异常，停止后台任务并重试", exc_info=True)
                await stop_schedulers()
            await asyncio.sleep(5)

    scheduler_controller_task = asyncio.create_task(scheduler_controller())
    loop_lag_task = asyncio.create_task(_loop_lag_monitor())
    try:
        yield
    finally:
        loop_lag_task.cancel()
        with suppress(asyncio.CancelledError):
            await loop_lag_task
        scheduler_controller_task.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler_controller_task
        await stop_schedulers()
        await model_gateway.close_model_gateway_http_client()
        if scheduler_client is not None:
            await scheduler_client.aclose()
        await close_db()
        global _scheduler_lock_handle
        if _scheduler_lock_handle is not None:
            _scheduler_lock_handle.close()
            _scheduler_lock_handle = None


app = FastAPI(
    title="AI眼镜工程管理应用 — 云端后端",
    description="监理行业智能体云端服务",
    version="0.1.0",
    lifespan=lifespan,
    # 接口文档只在开发态开放：/openapi.json 会完整列出全部端点、参数与权限依赖，
    # 生产暴露等于给攻击者一份现成的攻击面清单（含内部管理端点）。
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    openapi_url="/openapi.json" if settings.debug else None,
)

_cors_origins = get_cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Step 3：让浏览器端能读到权限版本头（跨域场景下不加 expose 会被挡）
    expose_headers=["X-Perm-Version"],
)
logger.info(f"CORS 允许来源: {_cors_origins}")


@app.middleware("http")
async def attach_perm_version(request, call_next):
    """在每个响应上带出权限配置版本（Step 3 · 权限即时生效）。

    前端拦截器比对本地快照，发现版本变化就重新拉 ``/auth/me`` ——
    于是管理员改完权限，在线用户**下一个请求**就会更新菜单，无需重新登录。

    读的是进程内缓存值（``get_cached_perm_version``），因此这是一次纯内存
    操作，不给每个请求增加任何数据库开销。
    """
    response = await call_next(request)
    try:
        from app.services.permissions import get_cached_perm_version

        version = get_cached_perm_version()
        if version:
            response.headers["X-Perm-Version"] = str(version)
    except Exception:  # noqa: BLE001 —— 版本头失败绝不能影响正常响应
        pass
    return response

# 注：原 /uploads、/exports 的 StaticFiles 挂载已移除——静态挂载无法做身份认证，
# 曾导致未登录即可直取任意导出/上传文件（严重越权下载）。改用 app/routers/files.py
# 的受控端点（同路径、需登录 + 项目归属校验）。/simulator 是纯静态演示页，无敏感数据，
# 保留挂载。
app.mount(
    "/simulator",
    StaticFiles(directory=str(APP_DIR / "static"), html=True),
    name="simulator",
)


@app.get("/api/file-picker", include_in_schema=False)
async def file_picker_page():
    """小程序 web-view 文件选择页（纯静态 HTML）。

    微信小程序本身没有「打开系统文件管理器」的 API，只能用 web-view 内嵌 H5 的
    <input type="file">。页面内直接把文件传到 /api/media/attachment/upload，
    再把句柄用 wx.miniProgram.postMessage 交回小程序，避免二次上传。
    """
    return FileResponse(APP_DIR / "static" / "file-picker.html", media_type="text/html")


# 路由注册
app.include_router(auth.router, prefix="/api/auth", tags=["认证鉴权"])
app.include_router(hazard.router, prefix="/api/hazard", tags=["隐患识别"])
app.include_router(document.router, prefix="/api/document", tags=["监理文书"])
app.include_router(knowledge.router, prefix="/api/knowledge", tags=["知识库"])
app.include_router(knowledge_base.router, prefix="/api/kb", tags=["个人/共享知识库"])
app.include_router(note.router, prefix="/api/notes", tags=["笔记"])
app.include_router(ledger.router, prefix="/api/ledger", tags=["台账管理"])
app.include_router(watermark.router, prefix="/api/watermark", tags=["水印服务"])
app.include_router(simulator.router, prefix="/api", tags=["眼镜端模拟器"])
app.include_router(local_ai.router, prefix="/api/local", tags=["本地AI服务"])
app.include_router(work_record.router, prefix="/api/work-record", tags=["工作记录"])
app.include_router(task.router, prefix="/api/task", tags=["派单管理"])
app.include_router(collaboration.router, prefix="/api/collaboration", tags=["协作待办"])
app.include_router(knowledge_graph.router, prefix="/api/kg", tags=["知识图谱"])
app.include_router(project.router, prefix="/api/project", tags=["项目管理"])
app.include_router(
    miniprogram_auth.router,
    prefix="/api/miniprogram/auth",
    tags=["微信小程序认证"],
)
app.include_router(media.router, prefix="/api/media", tags=["统一媒体"])
app.include_router(image_archive.router, prefix="/api/image-archive", tags=["工程影像归档"])
app.include_router(signature.router, prefix="/api", tags=["电子签章"])
app.include_router(inspection.router, prefix="/api/inspection", tags=["云端巡检"])
app.include_router(ws.router, prefix="/api/ws", tags=["WebSocket实时推送"])
app.include_router(
    acceptance_template.router,
    prefix="/api/acceptance-templates",
    tags=["验收流程模板"],
)
app.include_router(
    wechat_notice.router,
    prefix="/api/wechat",
    tags=["微信服务通知"],
)
app.include_router(omni.router, prefix="/api/omni", tags=["语音交互兼容接口"])
app.include_router(
    model_settings.router,
    prefix="/api/model-settings",
    tags=["模型调用设置"],
)
app.include_router(
    form_doc.router,
    prefix="/api/form-docs",
    tags=["省统表文书"],
)
app.include_router(
    work_session.router,
    prefix="/api/work-session",
    tags=["眼镜端工作会话"],
)
app.include_router(
    provform.router,
    prefix="/api/provform",
    tags=["省统表schema"],
)
app.include_router(
    meeting.router,
    prefix="/api/meeting",
    tags=["会议纪要"],
)
app.include_router(
    progress.router,
    prefix="/api/progress",
    tags=["进度记录"],
)
app.include_router(
    parallel.router,
    prefix="/api/parallel",
    tags=["平行检验"],
)
app.include_router(
    resources.router,
    prefix="/api/resources",
    tags=["资源投入"],
)
app.include_router(
    visa.router,
    prefix="/api/visa",
    tags=["工程签证"],
)
app.include_router(
    equipment.router,
    prefix="/api/equipment",
    tags=["测量设备"],
)
app.include_router(
    archive.router,
    prefix="/api/archive",
    tags=["资料记录"],
)
app.include_router(
    stats_company.router,
    prefix="/api/stats",
    tags=["公司级看板"],
)
app.include_router(
    szcj_push.router,
    prefix="/api/szcj",
    tags=["穗建通数据推送"],
)
app.include_router(
    szjt_sso.router,
    prefix="/api/szjt/sso",
    tags=["穗建通SSO登录"],
)
app.include_router(
    role_permissions.router,
    prefix="/api/permissions",
    tags=["角色权限配置"],
)
app.include_router(
    agent.router,
    prefix="/api/agent",
    tags=["智能体（聊天即操作）"],
)
app.include_router(
    agent_tasks.router,
    prefix="/api/agent",
    tags=["Agent 异步任务与质量守护"],
)

# 受控文件服务：取代原先无鉴权的 /uploads、/exports StaticFiles 挂载
# （未登录即可直取任意导出/上传文件的严重越权漏洞）。根路径、需登录 + 项目归属校验。
app.include_router(files.router)


@app.middleware("http")
async def metrics_middleware(request, call_next):
    started = metrics.timer()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        metrics.observe_http(
            request.method, request.url.path, status, metrics.timer() - started,
        )


@app.get("/health")
async def health():
    return {"status": "ok", "service": "gdjl-cloud-backend"}


@app.get("/health/live")
async def health_live():
    return {"status": "alive", "service": "gdjl-cloud-backend"}


@app.get("/health/ready")
async def health_ready():
    try:
        from sqlalchemy import text

        from app.db import async_session

        async with async_session() as db:
            await db.scalar(text("SELECT 1"))
        redis_url = str(getattr(settings, "redis_url", "") or "")
        if redis_url:
            import redis.asyncio as redis_asyncio

            client = redis_asyncio.from_url(
                redis_url, socket_connect_timeout=2, socket_timeout=2,
            )
            try:
                await client.ping()
            finally:
                await client.aclose()
        return {"status": "ready", "service": "gdjl-cloud-backend"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("readiness check failed", exc_info=True)
        return JSONResponse(
            {"status": "not_ready", "error": type(exc).__name__},
            status_code=503,
        )


@app.get("/metrics")
async def metrics_endpoint():
    await metrics.refresh_external_gauges()
    return PlainTextResponse(metrics.render(), media_type="text/plain; version=0.0.4")
