"""token、Host、Origin 檢查與靜態檔。"""

from __future__ import annotations

import re

import pytest

from smartcut import __version__
from smartcut.core.models import CONTRACT_VERSION
from smartcut.server import security
from test_server_support import (  # noqa: F401
    BASE_URL,
    PORT,
    TOKEN,
    client,
    facade,
    fake_core,
    make_client,
)


@pytest.fixture
def anonymous(facade):  # noqa: F811
    with make_client(facade, token=None) as test_client:
        yield test_client


def test_health_needs_no_token(anonymous):
    response = anonymous.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "version": __version__, "contract_version": CONTRACT_VERSION}


@pytest.mark.parametrize("path", ["/api/env", "/api/project", "/media/video", "/", "/js/app.js", "/nope"])
def test_token_required(anonymous, path):
    for headers in ({}, {"X-Smartcut-Token": "wrong"}, {"Cookie": "smartcut_token=wrong"}):
        response = anonymous.get(path, headers=headers)
        assert response.status_code == 401, (path, headers)
        assert response.json()["detail"]["code"] == "TOKEN_REQUIRED"


def test_write_requests_need_token(anonymous):
    assert anonymous.post("/api/project/save").status_code == 401
    assert anonymous.put("/api/settings", json={}).status_code == 401


def test_header_and_cookie_accepted(anonymous):
    assert anonymous.get("/api/env", headers={"X-Smartcut-Token": TOKEN}).status_code == 200
    assert anonymous.get("/api/env", headers={"Cookie": f"smartcut_token={TOKEN}"}).status_code == 200


def test_query_token_sets_cookie_and_redirects(anonymous):
    response = anonymous.get(f"/?token={TOKEN}", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"smartcut_token={TOKEN};")
    assert "HttpOnly" in cookie and "Path=/" in cookie and re.search("samesite=strict", cookie, re.I)
    # 之後只靠 cookie
    page = anonymous.get("/")
    assert page.status_code == 200
    assert "smartcut" in page.text and 'src="js/app.js"' in page.text
    script = anonymous.get("/js/app.js")
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")


def test_query_token_only_on_root(anonymous):
    for path in ("/api/env", "/index.html", "/js/app.js"):
        assert anonymous.get(f"{path}?token={TOKEN}").status_code == 401
    assert anonymous.get("/?token=wrong", follow_redirects=False).status_code == 401
    assert anonymous.post(f"/?token={TOKEN}").status_code == 401


@pytest.mark.parametrize(
    "host", ["evil.example:8765", f"127.0.0.1:{PORT + 1}", "127.0.0.1", "localhost", f"127.0.0.1.nip.io:{PORT}"]
)
def test_bad_host_is_rejected(client, host):  # noqa: F811
    for path in ("/api/health", "/api/env", "/"):
        response = client.get(path, headers={"Host": host})
        assert response.status_code == 421, (host, path)


def test_localhost_host_is_accepted(client):  # noqa: F811
    assert client.get("/api/env", headers={"Host": f"localhost:{PORT}"}).status_code == 200


def test_cross_origin_cookie_write_is_rejected(anonymous):
    cookie = {"Cookie": f"smartcut_token={TOKEN}"}
    other = {**cookie, "Origin": "http://127.0.0.1:9999"}
    assert anonymous.post("/api/project/save", headers=other).status_code == 403
    assert anonymous.get("/api/env", headers=other).status_code == 200
    # 同源（或沒有 Origin）照常處理：沒有專案 → 404
    assert anonymous.post("/api/project/save", headers={**cookie, "Origin": BASE_URL}).status_code == 404
    assert anonymous.post("/api/project/save", headers=cookie).status_code == 404


def test_make_token_is_random():
    first, second = security.make_token(), security.make_token()
    assert first != second and len(first) >= 32


def test_check_path_allowed(tmp_path):
    target = tmp_path / "a.srt"
    target.write_text("x")
    link = tmp_path / "link.srt"
    link.symlink_to(target)
    allowed = {str(target)}
    assert security.check_path_allowed(str(target), allowed)
    assert security.check_path_allowed(str(tmp_path / "sub" / ".." / "a.srt"), allowed)
    assert security.check_path_allowed(str(link), allowed)
    assert not security.check_path_allowed(str(tmp_path / "b.srt"), allowed)
    assert not security.check_path_allowed("", allowed)
    assert not security.check_path_allowed("a\0b", allowed)
