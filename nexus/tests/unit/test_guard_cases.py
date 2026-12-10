"""Android P2-5a：nexus/net/guard_cases.json 共用案例（Python 這邊；Kotlin 是 android/app/src/test/.../UrlGuardTest.kt）"""
import json
import os

import pytest

from nexus.net import guard

CASES = json.load(open(os.path.join(os.path.dirname(guard.__file__), "guard_cases.json"), encoding="utf-8"))


def _code(url, kind):
    try:
        guard.static_check(url, kind=kind)
        return None
    except guard.NetBlocked as e:
        return e.code


@pytest.mark.parametrize("c", CASES["common"], ids=lambda c: c["url"][:60] or "(empty)")
def test_common_static_check(c):
    assert _code(c["url"], c["kind"]) == c["expect"]


@pytest.mark.parametrize("c", CASES["ip"], ids=lambda c: c["ip"] or "(empty)")
def test_ip_is_public(c):
    assert guard.ip_is_public(c["ip"]) is c["public"]


def test_case_file_shape():
    assert {"common", "native_strict", "ip", "site_match"} <= set(CASES)
    assert len(CASES["common"]) >= 25 and len(CASES["ip"]) >= 30
