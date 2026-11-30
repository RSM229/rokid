"""穗建通公共字段转换器单测（projectCode / userCode / 时间 / 状态 / 照片）。"""
from __future__ import annotations

from datetime import date, datetime

import pytest

from app.services import szcj_field_converters as C


class _User:
    def __init__(self, code: str = "", uid: str = ""):
        self.szjt_user_code = code
        self.platform_user_id = uid
        self.real_name = "测试用户"
        self.username = "tester"


def test_project_code_for(monkeypatch):
    # patch 转换器持有的 settings：router 测试会在收集期重载 app.*，
    # 从 app.config 再 import 拿到的是另一个实例。
    monkeypatch.setattr(C.settings, "szcj_project_codes", {"7": "PRJ202600000854"}, raising=False)
    assert C.project_code_for(7) == "PRJ202600000854"
    assert C.project_code_for(8) == ""
    assert C.project_code_for(None) == ""


def test_user_code_for_prefers_stored_then_derives():
    assert C.user_code_for(_User(code="UCSTORED", uid="999")) == "UCSTORED"
    assert C.user_code_for(_User(uid="1461613321869462235")) == "UC1461613321869462235"
    assert C.user_code_for(_User()) == ""


@pytest.mark.parametrize(
    "value,expected",
    [
        (datetime(2026, 11, 26, 9, 5), "2026-11-26"),
        (date(2026, 11, 26), "2026-11-26"),
        ("2026/11/26", "2026-11-26"),
        ("", ""),
    ],
)
def test_fmt_date(value, expected):
    assert C.fmt_date(value) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        (datetime(2026, 11, 26, 9, 5, 3), "09:05:03"),
        ("09:05", "09:05:00"),
        ("09:05:03", "09:05:03"),
    ],
)
def test_fmt_time(value, expected):
    assert C.fmt_time(value) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        (datetime(2026, 11, 26, 9, 5, 3), "2026-11-26 09:05:03"),
        ("2026-11-26T09:05:03", "2026-11-26 09:05:03"),
    ],
)
def test_fmt_datetime(value, expected):
    assert C.fmt_datetime(value) == expected


def test_status_of():
    assert C.status_of({"status": "已提交"}) == 2
    assert C.status_of({"status": "已归档"}) == 3
    assert C.status_of({"status": "未知"}) == 1
    assert C.status_of({}) == 1


def test_public_file_url(monkeypatch):
    monkeypatch.setattr(C.settings, "public_api_base_url", "http://cdn.example.com/", raising=False)
    assert C.public_file_url("/uploads/a.jpg") == "http://cdn.example.com/uploads/a.jpg"
    assert C.public_file_url("https://cdn.example.com/b.jpg") == "https://cdn.example.com/b.jpg"
    assert C.public_file_url("") == ""


def test_photo_urls_filters_and_transforms():
    assert C.photo_urls(
        ["/uploads/a.jpg", None, "", 123, "https://cdn.example.com/b.jpg"],
        lambda p: "https://cdn.example.com" + p if p.startswith("/") else p,
    ) == ["https://cdn.example.com/uploads/a.jpg", "https://cdn.example.com/b.jpg"]
