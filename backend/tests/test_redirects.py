"""回跳地址：规则写法、端口范围、后台开关立即生效。"""

import pytest

from conftest import auth_header, make_user
from models import AuthLog
from services.redirects import clean_rule, is_allowed_redirect_uri

CALLBACK = "http://localhost:3005/auth/callback"


@pytest.mark.parametrize("uri,ok", [
    ("http://localhost:3000/cb", True),
    ("http://localhost:3005/auth/callback", True),
    ("http://localhost:3010/", True),
    ("http://localhost:2999/", False),
    ("http://localhost:3011/", False),
    ("http://localhost/", False),
    ("https://localhost:3005/", False),
])
def test_port_range(uri, ok):
    assert is_allowed_redirect_uri(uri, ["http://localhost:3000-3010"]) is ok


@pytest.mark.parametrize("raw,normalized", [
    ("http://localhost:3000-3010", "http://localhost:3000-3010"),
    (" HTTP://LocalHost:3005/ ", "http://localhost:3005"),
    ("http://192.168.1.20:3005", "http://192.168.1.20:3005"),
    ("http://127.0.0.1:5005/auth", "http://127.0.0.1:5005/auth"),
    ("https://*.example.com", "https://*.example.com"),
    ("https://plan.funk-and.love/auth/callback", "https://plan.funk-and.love/auth/callback"),
])
def test_clean_rule_accepts(raw, normalized):
    rule, error = clean_rule(raw)
    assert error is None and str(rule) == normalized


@pytest.mark.parametrize("raw", [
    "", "localhost:3000", "ftp://x.com", "http://evil.com", "https://*", "https://*.com", "https://a.*.com",
    "https://x*.com", "http://localhost:3010-3000", "http://localhost:70000", "https://x.com?a=1", "https://..com",
])
def test_clean_rule_rejects(raw):
    rule, error = clean_rule(raw)
    assert rule is None and error


def test_admin_rules_take_effect_immediately(client, db):
    admin = make_user(db, "admin@zju.edu.cn", admin=True)
    member = make_user(db)
    h = auth_header(admin)

    def authorize():
        return client.post("/api/auth/sso/authorize", json={"redirect_uri": CALLBACK}, headers=auth_header(member))

    assert authorize().status_code == 400

    r = client.post("/api/admin/redirects", json={"pattern": "http://localhost:3000-3010", "note": "本机开发"}, headers=h)
    assert r.status_code == 201
    rule = r.json()["rule"]
    assert rule["enabled"] is True and rule["note"] == "本机开发"
    assert authorize().status_code == 200
    login = client.post("/api/auth/login", json={"email": member.email, "password": "secret123", "redirect_uri": CALLBACK})
    assert login.json()["redirect_url"].startswith(CALLBACK + "?token=")

    off = client.put(f"/api/admin/redirects/{rule['id']}", json={"enabled": False}, headers=h).json()
    assert off["rule"]["enabled"] is False
    assert authorize().status_code == 400
    login = client.post("/api/auth/login", json={"email": member.email, "password": "secret123", "redirect_uri": CALLBACK})
    assert login.status_code == 200 and "redirect_url" not in login.json()

    client.put(f"/api/admin/redirects/{rule['id']}", json={"enabled": True}, headers=h)
    assert authorize().status_code == 200
    assert client.delete(f"/api/admin/redirects/{rule['id']}", headers=h).json()["success"]
    assert authorize().status_code == 400
    assert client.delete(f"/api/admin/redirects/{rule['id']}", headers=h).status_code == 400

    db.expire_all()
    actions = [log.action for log in db.query(AuthLog).filter(AuthLog.action.like("admin.redirect%")).order_by(AuthLog.id)]
    assert actions == ["admin.redirect_add", "admin.redirect_disable", "admin.redirect_enable", "admin.redirect_remove"]


def test_admin_redirects_list_and_validation(client, db):
    admin = make_user(db, "admin@zju.edu.cn", admin=True)
    h = auth_header(admin)
    assert client.get("/api/admin/redirects", headers=auth_header(make_user(db))).status_code == 403

    listed = client.get("/api/admin/redirects", headers=h).json()
    assert "https://*.funk-and.love" in listed["builtin"] and listed["rules"] == []

    bad = client.post("/api/admin/redirects", json={"pattern": "http://evil.com"}, headers=h)
    assert bad.status_code == 400 and bad.json()["error"]["details"]["field"] == "pattern"
    assert client.post("/api/admin/redirects", json={"pattern": "https://*.funk-and.love"}, headers=h).status_code == 400

    r = client.post("/api/admin/redirects", json={"pattern": "http://LOCALHOST:5173/", "enabled": False}, headers=h)
    assert r.status_code == 201 and r.json()["rule"]["pattern"] == "http://localhost:5173"
    assert r.json()["rule"]["enabled"] is False
    assert client.post("/api/admin/redirects", json={"pattern": "http://localhost:5173"}, headers=h).status_code == 400

    rules = client.get("/api/admin/redirects", headers=h).json()["rules"]
    assert rules[0]["adder"]["id"] == admin.id
    upd = client.put(f"/api/admin/redirects/{rules[0]['id']}", json={"note": "  Vite  "}, headers=h).json()
    assert upd["rule"]["note"] == "Vite" and upd["rule"]["enabled"] is False


@pytest.mark.parametrize("raw,ok", [
    ("https://plan.funk-and.love/auth/callback", True),
    ("http://localhost:3000-3010", True),
    ("http://192.168.1.20:3000-3010", True),
    ("https://*.example.com", True),
    ("http://example.com", False),
    ("https://a.*.example.com", False),
])
def test_admin_rules(raw, ok):
    rule, error = clean_rule(raw)
    assert (rule is not None) is ok and (error is None) is ok


@pytest.mark.parametrize("uri,ok", [
    ("https://plan.funk-and.love/auth/callback", True),
    ("https://PLAN.funk-and.love/auth/callback", True),
    ("https://plan.funk-and.love/other", False),
    ("https://plan.funk-and.love/auth/callback?x=1", False),
    ("https://plan.funk-and.love/auth/callback#x", False),
    (" https://plan.funk-and.love/auth/callback", False),
    ("http://localhost:3005/api/auth/callback", True),
    ("http://localhost:3011/api/auth/callback", False),
    ("https://cloud.funk-and.love/api/auth/callback", False),
])
def test_oauth_redirects_use_the_one_list(uri, ok):
    from services.redirects import is_oauth_redirect
    rules = ["https://plan.funk-and.love/auth/callback", "http://localhost:3000-3010"]
    assert is_oauth_redirect(uri, rules) is ok


def test_key_rotation_prepublishes(monkeypatch):
    import os
    import tempfile
    from datetime import datetime, timedelta, timezone
    from pathlib import Path

    from config import settings
    from services import keys

    tmp_path = Path(tempfile.mkdtemp(prefix="rotate-", dir=os.path.join(os.path.dirname(__file__), "..", ".pytest_cache")))
    monkeypatch.setattr(settings, "signing_keys_dir", tmp_path)
    keys._invalidate()
    first = keys.generate()
    assert keys.signing_key().kid == first.kid
    second = keys.generate()
    # 新钥刚生成：已经公开，但还不用它签
    assert {k["kid"] for k in keys.jwks()["keys"]} == {first.kid, second.kid}
    assert keys.signing_key().kid == first.kid
    later = datetime.now(timezone.utc) + keys.PUBLISH_DELAY + timedelta(minutes=1)
    monkeypatch.setattr(keys, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: later),
                                                          "strptime": datetime.strptime, "min": datetime.min}))
    assert keys.signing_key().kid == second.kid
    keys._invalidate()
