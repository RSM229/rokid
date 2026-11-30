"""穗建通企业编码解析（本监理单位 / 施工总包）。

平台要求 `enterpriseCode` 的 5 个接口（质量事故报告、档案移交目录、工作总结、
隐患整改通知、隐患记录）以及整改通知的 `senderEnterpriseCode` /
`reciverEnterpriseCode`，都必须是平台已存在的企业编码。本地业务表**没有**
企业编码列，所以一律从「项目参建信息查询」取，不猜、不硬编码、不拿施工总包
顶替监理单位。

口径：
- 本方 = 参建树里 `SUPERVISION` 角色节点（本监理单位）；
- 对方 = 参建树里第一个 `GENERAL_CONTRACTOR` 节点（施工总承包）；
- 任一未入档（平台允许 enterpriseCode 为空）就返回空串，调用方据此拒推。
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Iterator

from app.services.szcj_push_client import PushNotConfiguredError
from app.services.szcj_query_client import query_project_detail

from sqlalchemy import select

logger = logging.getLogger(__name__)

SUPERVISION_ROLE = "SUPERVISION"
CONTRACTOR_ROLE = "GENERAL_CONTRACTOR"

# 批量推送时同一项目的参建信息会被多个 SUP 重复查询（每次都是带退避重试的
# HTTP GET）。缓存只存活于一个请求/任务的 ContextVar，跨请求自动隔离，
# 运营修改参建信息后下一个请求即生效。失败结果也缓存，避免逐条重复退避。
_ENTERPRISE_CACHE: ContextVar[dict[str, "EnterpriseCodes"] | None] = ContextVar(
    "szcj_enterprise_cache", default=None
)


@contextmanager
def enterprise_cache_scope() -> Iterator[None]:
    """开启一次请求级的参建信息缓存（仅 push_range 批量入口使用）。"""
    token = _ENTERPRISE_CACHE.set({})
    try:
        yield
    finally:
        _ENTERPRISE_CACHE.reset(token)


@dataclass
class EnterpriseCodes:
    supervision: str = ""
    supervision_name: str = ""
    contractor: str = ""
    contractor_name: str = ""
    fetched: bool = False
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.fetched and bool(self.supervision)


def _roles(node: dict[str, Any]) -> list[str]:
    return [r.strip() for r in str(node.get("enterpriseType") or "").split(",") if r.strip()]


def _project_codes(node: dict[str, Any]) -> set[str]:
    """企业节点下的项目编码（projects + 递归 subProjects），用于对准本工程。"""
    out: set[str] = set()
    for key in ("projects", "subProjects"):
        for sub in node.get(key) or []:
            if isinstance(sub, dict):
                code = str(sub.get("projectCode") or "").strip()
                if code:
                    out.add(code)
                out |= _project_codes(sub)
    return out


def enterprises_from_tree(tree: Any, project_code: str = "") -> EnterpriseCodes:
    """参建树 → 本方（监理）/ 对方（施工总包）企业编码（纯函数，便于单测）。

    参建树里可能挂多个施工企业（总包 + 分包各为企业节点）或多个监理项目；
    给了 `project_code` 时只认「项目列表里含本项目编码」的节点，避免取到别的
    合同段的企业；没给时退回按角色顺序取第一个。
    """
    result = EnterpriseCodes(fetched=True)

    def _matches(node: dict[str, Any]) -> bool:
        if not project_code:
            return True
        return project_code in _project_codes(node)

    candidates: list[dict[str, Any]] = [
        n for n in (tree or []) if isinstance(n, dict)
    ]
    matched = [n for n in candidates if _matches(n)] or candidates
    for node in matched:
        roles = _roles(node)
        code = str(node.get("enterpriseCode") or "").strip()
        name = str(node.get("enterpriseName") or "").strip()
        if SUPERVISION_ROLE in roles and not result.supervision:
            result.supervision, result.supervision_name = code, name
        if CONTRACTOR_ROLE in roles and not result.contractor:
            result.contractor, result.contractor_name = code, name
    if not result.supervision:
        result.error = "平台参建信息中本监理单位未入档（enterpriseCode 为空）"
    return result


async def resolve_enterprises(
    project_code: str, *, client: Any = None,
) -> EnterpriseCodes:
    """查参建信息解析企业编码；查询失败收敛进 error，凭证缺失照常抛。"""
    cache = _ENTERPRISE_CACHE.get()
    if cache is not None and project_code in cache:
        return cache[project_code]
    try:
        query = await query_project_detail(project_code, client=client)
    except PushNotConfiguredError:
        # 凭证缺失不涉及网络调用，不需要缓存；继续逐条抛出以便统一收敛回执。
        raise
    except ValueError as exc:
        result = EnterpriseCodes(fetched=False, error=str(exc))
    else:
        if not query.ok:
            result = EnterpriseCodes(fetched=False, error=query.error)
        else:
            data = query.response.get("data") or {}
            result = enterprises_from_tree(data.get("participatingTree"), project_code)
    if cache is not None:
        cache[project_code] = result
    return result


async def resolve_enterprise_code(
    project_code: str, role: str, *, client: Any = None,
) -> str:
    """取指定角色的企业编码（role ∈ SUPERVISION / GENERAL_CONTRACTOR）；无则空串。"""
    codes = await resolve_enterprises(project_code, client=client)
    if role == SUPERVISION_ROLE:
        return codes.supervision
    if role == CONTRACTOR_ROLE:
        return codes.contractor
    raise ValueError(f"未知企业角色：{role}")


# 需要「按项目岗位取人」的平台角色（总监理工程师/总监代表/专业监理工程师/安全监理员）
CHIEF_SUPERVISOR_ROLE = "chief_supervisor"
DEPUTY_CHIEF_ROLE = "deputy_chief"
PROFESSIONAL_SUPERVISOR_ROLE = "professional_supervisor"
SAFETY_SUPERVISOR_ROLE = "safety_supervisor"


@dataclass
class RoleUser:
    """按项目主岗取到的人：姓名 + 穗建通 userCode + 命中岗位。"""
    name: str = ""
    code: str = ""
    role: str = ""


async def project_role_user(
    db: Any, project_id: int | None, roles: tuple[str, ...],
) -> RoleUser | None:
    """按项目**主岗**取 (姓名, 穗建通 userCode)；找不到、未绑定返回 None。

    真源是 `project_members.role`（项目级岗位），不看 `users.role`（只是全局兜底）；
    只认在岗成员（`left_at IS NULL`），按 `roles` 里的岗位顺序命中第一个已绑定
    穗建通的人。不按姓名/职务文本猜，没绑定就返回 None，由调用方决定拒推。
    """
    if not project_id:
        return None
    from app.models.project_member import ProjectMember
    from app.models.user import User
    from app.services.szcj_field_converters import user_code_for

    rows = (await db.execute(
        select(User, ProjectMember.role)
        .join(ProjectMember, ProjectMember.user_id == User.id)
        .where(
            ProjectMember.project_id == project_id,
            ProjectMember.role.in_(roles),
            ProjectMember.left_at.is_(None),
        )
        .order_by(ProjectMember.joined_at)
    )).all()
    for want in roles:
        for user, role in rows:
            if role != want:
                continue
            code = user_code_for(user)
            if code:
                return RoleUser(name=str(user.real_name or user.username or ""),
                                code=code, role=role)
    return None
