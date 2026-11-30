# -*- coding: utf-8 -*-
"""企业编码解析测试：参建树 → 本方(监理)/对方(施工总包)，以及查询失败收敛。"""
from __future__ import annotations

import asyncio

import pytest

from app.services.szcj_enterprise import (
    CONTRACTOR_ROLE,
    SUPERVISION_ROLE,
    enterprises_from_tree,
    resolve_enterprise_code,
    resolve_enterprises,
)
from app.services.szcj_push_client import PushNotConfiguredError
from app.services.szcj_query_client import QueryResult

_TREE = [
    {"enterpriseCode": "ENT_GC", "enterpriseName": "施工总包", "enterpriseType": "GENERAL_CONTRACTOR"},
    {"enterpriseCode": "ENT_JL", "enterpriseName": "监理公司", "enterpriseType": "SUPERVISION"},
]


def test_tree_maps_both_roles():
    codes = enterprises_from_tree(_TREE)
    assert codes.ok
    assert (codes.supervision, codes.supervision_name) == ("ENT_JL", "监理公司")
    assert (codes.contractor, codes.contractor_name) == ("ENT_GC", "施工总包")
    assert codes.error == ""


def test_tree_multi_role_comma_list():
    codes = enterprises_from_tree([
        {"enterpriseCode": "ENT_BOTH", "enterpriseName": "兼两职",
         "enterpriseType": "GENERAL_CONTRACTOR, SUPERVISION"},
    ])
    assert codes.supervision == "ENT_BOTH"
    assert codes.contractor == "ENT_BOTH"


def test_tree_first_of_each_role_wins():
    codes = enterprises_from_tree(_TREE + [
        {"enterpriseCode": "ENT_JL2", "enterpriseName": "另一监理", "enterpriseType": "SUPERVISION"},
    ])
    assert codes.supervision == "ENT_JL"


def test_tree_without_supervision_is_not_ok():
    codes = enterprises_from_tree([
        {"enterpriseCode": "ENT_GC", "enterpriseName": "施工总包", "enterpriseType": "GENERAL_CONTRACTOR"},
    ])
    assert not codes.ok
    assert codes.contractor == "ENT_GC"
    assert "未入档" in codes.error


def test_tree_blank_enterprise_code_is_not_ok():
    codes = enterprises_from_tree([
        {"enterpriseCode": "", "enterpriseName": "未入档监理", "enterpriseType": "SUPERVISION"},
    ])
    assert not codes.ok
    assert codes.supervision == ""


def _run(coro):
    return asyncio.run(coro)


def _stub(monkeypatch, result: QueryResult):
    import app.services.szcj_enterprise as E

    async def _q(project_code, *, client=None):
        return result

    monkeypatch.setattr(E, "query_project_detail", _q)


def test_resolve_reads_fetch(monkeypatch):
    _stub(monkeypatch, QueryResult(ok=True, items=_TREE, response={"data": {"participatingTree": _TREE}}))
    codes = _run(resolve_enterprises("PRJ2026S"))
    assert codes.supervision == "ENT_JL" and codes.contractor == "ENT_GC"
    assert _run(resolve_enterprise_code("PRJ2026S", SUPERVISION_ROLE)) == "ENT_JL"
    assert _run(resolve_enterprise_code("PRJ2026S", CONTRACTOR_ROLE)) == "ENT_GC"


def test_resolve_failure_is_soft(monkeypatch):
    _stub(monkeypatch, QueryResult(ok=False, error="平台 403 无数据权限"))
    codes = _run(resolve_enterprises("PRJ2026S"))
    assert not codes.ok
    assert codes.fetched is False
    assert "403" in codes.error
    assert _run(resolve_enterprise_code("PRJ2026S", SUPERVISION_ROLE)) == ""


def test_resolve_value_error_is_soft(monkeypatch):
    import app.services.szcj_enterprise as E

    async def _q(project_code, *, client=None):
        raise ValueError("projectCode 必填")

    monkeypatch.setattr(E, "query_project_detail", _q)
    assert "projectCode" in _run(resolve_enterprises("PRJ2026S")).error


def test_resolve_credentials_raise(monkeypatch):
    import app.services.szcj_enterprise as E

    async def _q(project_code, *, client=None):
        raise PushNotConfiguredError("凭证未配置")

    monkeypatch.setattr(E, "query_project_detail", _q)
    with pytest.raises(PushNotConfiguredError):
        _run(resolve_enterprises("PRJ2026S"))


def test_unknown_role_rejected(monkeypatch):
    _stub(monkeypatch, QueryResult(ok=True, items=_TREE, response={"data": {"participatingTree": _TREE}}))
    with pytest.raises(ValueError, match="未知企业角色"):
        _run(resolve_enterprise_code("PRJ2026S", "OTHER"))


# ---------------------------------------------------------------------------
# 按项目主岗取人（SUP-028 总监审签人）
# ---------------------------------------------------------------------------

class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeSession:
    """只回放「user + 角色」查询结果，不连库：本函数只做一次 select，不写数据。"""

    def __init__(self, rows):
        self._rows = rows
        self.calls = 0

    async def execute(self, _stmt):
        self.calls += 1
        return _FakeResult(self._rows)


def _user(real_name: str, code: str | None):
    from app.models.user import User

    return User(username=real_name, real_name=real_name, role="chief_supervisor",
                password_hash="x", is_active=True, szjt_user_code=code)


def test_project_role_user_picks_bound_chief():
    from app.services.szcj_enterprise import (
        CHIEF_SUPERVISOR_ROLE, DEPUTY_CHIEF_ROLE, project_role_user,
    )

    chief = _user("总监甲", "UC_CHIEF")
    other = _user("监理员乙", "UC_OTHER")
    db = _FakeSession([(other, "inspector"), (chief, CHIEF_SUPERVISOR_ROLE)])

    got = asyncio.run(project_role_user(
        db, 1, (CHIEF_SUPERVISOR_ROLE, DEPUTY_CHIEF_ROLE)))
    assert (got.name, got.code, got.role) == ("总监甲", "UC_CHIEF", CHIEF_SUPERVISOR_ROLE)
    # 只认候选岗位：监理员不会被当成总监
    assert asyncio.run(project_role_user(db, 1, (DEPUTY_CHIEF_ROLE,))) is None
    # 没有项目上下文直接返回 None，且不再查库
    db2 = _FakeSession([(chief, CHIEF_SUPERVISOR_ROLE)])
    assert asyncio.run(project_role_user(db2, None, (CHIEF_SUPERVISOR_ROLE,))) is None
    assert db2.calls == 0


def test_project_role_user_skips_unbound_member():
    from app.services.szcj_enterprise import CHIEF_SUPERVISOR_ROLE, project_role_user

    # 总监未绑定穗建通 → 不猜、返回 None（调用方据此拒推）
    db = _FakeSession([(_user("总监乙", None), CHIEF_SUPERVISOR_ROLE)])
    assert asyncio.run(project_role_user(db, 1, (CHIEF_SUPERVISOR_ROLE,))) is None


def test_project_role_user_empty_project():
    from app.services.szcj_enterprise import CHIEF_SUPERVISOR_ROLE, project_role_user

    db = _FakeSession([])
    assert asyncio.run(project_role_user(db, 1, (CHIEF_SUPERVISOR_ROLE,))) is None
