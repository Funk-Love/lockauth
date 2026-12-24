"""OAuth 2.1 / OIDC：授权码 + PKCE、续期轮换与重放、换令牌、会话、兼容旧版。

对照 REQUESTS.md 第 4 条（LockCloud、LockAI 提的令牌升级）的验收项。
"""

import base64
import hashlib
import secrets
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from authlib.oidc.discovery import OpenIDProviderMetadata

from conftest import PASSWORD, auth_header, make_user
from models import AuthLog, RedirectRule, RefreshToken

ISSUER = "http://localhost:3000"
PLAN_CB = "https://plan.funk-and.love/auth/callback"
AI_CB = "https://ai.funk-and.love/auth/callback"
SECRETS = {"lockplan": "plan-secret", "lockai": "ai-secret", "lockcloud": "cloud-secret"}


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def register(db, client_id, uri):
    db.add(RedirectRule(pattern=uri, client_id=client_id, enabled=True, added_by=1))
    db.commit()


def login(client, user):
    r = client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 200
    return r.json()


def authorize(client, client_id="lockplan", redirect_uri=PLAN_CB, scope="openid profile email offline_access",
              challenge=None, **extra):
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "scope": scope,
              "state": "st-123", **extra}
    if challenge:
        params.update(code_challenge=challenge, code_challenge_method="S256")
    return client.get("/api/oauth/authorize", params=params, follow_redirects=False)


def query_of(response):
    return {k: v[0] for k, v in parse_qs(urlparse(response.headers["location"]).query).items()}


def exchange_code(client, code, verifier, client_id="lockplan", redirect_uri=PLAN_CB, secret=None):
    return client.post("/api/oauth/token", data={
        "grant_type": "authorization_code", "code": code, "code_verifier": verifier, "redirect_uri": redirect_uri,
    }, auth=(client_id, secret or SECRETS[client_id]))


def full_login(client, db, user, client_id="lockplan", redirect_uri=PLAN_CB, **extra):
    register(db, client_id, redirect_uri)
    login(client, user)
    verifier, challenge = pkce()
    r = authorize(client, client_id, redirect_uri, challenge=challenge, **extra)
    assert r.status_code == 302, r.text
    q = query_of(r)
    tokens = exchange_code(client, q["code"], verifier, client_id, redirect_uri)
    assert tokens.status_code == 200, tokens.text
    return tokens.json()


def verify_with_jwks(client, token, audience):
    """接入方的做法：从 JWKS 取公钥，校验 iss / aud / exp。"""
    jwks = jwt.PyJWKSet.from_dict(client.get("/.well-known/jwks.json").json())
    kid = jwt.get_unverified_header(token)["kid"]
    key = next(k for k in jwks.keys if k.key_id == kid)
    return jwt.decode(token, key.key, algorithms=["RS256"], audience=audience, issuer=ISSUER)


# ---------------------------------------------------------------- 发现与公钥

def test_discovery_and_jwks(client):
    meta = client.get("/.well-known/openid-configuration").json()
    OpenIDProviderMetadata(meta).validate()
    assert meta["issuer"] == ISSUER and meta["code_challenge_methods_supported"] == ["S256"]
    assert client.get("/api/.well-known/openid-configuration").json() == meta
    jwks = client.get("/.well-known/jwks.json").json()
    assert jwks["keys"] and all(k["kty"] == "RSA" and k["alg"] == "RS256" and "d" not in k and "p" not in k for k in jwks["keys"])


# ---------------------------------------------------------------- 授权码 + PKCE

def test_code_flow_issues_standard_tokens(client, db):
    user = make_user(db, admin=True)
    register(db, "lockplan", PLAN_CB)
    login(client, user)
    verifier, challenge = pkce()
    r = authorize(client, challenge=challenge, nonce="n-1")
    assert r.status_code == 302 and r.headers["location"].startswith(PLAN_CB + "?")
    q = query_of(r)
    # 地址里只有 code、state、iss，没有令牌和个人信息
    assert set(q) == {"code", "state", "iss"} and q["state"] == "st-123" and q["iss"] == ISSUER

    r = exchange_code(client, q["code"], verifier)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    tokens = r.json()
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 3600 and tokens["refresh_token"]
    claims = verify_with_jwks(client, tokens["access_token"], "lockplan")
    assert claims["sub"] == str(user.id) and claims["client_id"] == "lockplan" and claims["sid"]
    assert claims["exp"] - claims["iat"] == 3600 and claims["scope"] == "openid profile email offline_access"
    assert jwt.get_unverified_header(tokens["access_token"])["typ"] == "at+jwt"
    # 访问令牌拿到别的服务验不过
    with pytest.raises(jwt.InvalidAudienceError):
        verify_with_jwks(client, tokens["access_token"], "lockcloud")

    id_claims = verify_with_jwks(client, tokens["id_token"], "lockplan")
    assert id_claims["nonce"] == "n-1" and id_claims["email"] == user.email and id_claims["is_admin"] is True
    assert id_claims["sid"] == claims["sid"] and "at_hash" in id_claims

    info = client.get("/api/oauth/userinfo", headers={"Authorization": f"Bearer {tokens['access_token']}"}).json()
    assert info == {"sub": str(user.id), "name": user.name, "picture": None, "is_admin": True,
                    "email": user.email, "email_verified": True}
    assert db.query(AuthLog).filter_by(action="sso_authorize", service="plan").count() == 1


def test_no_refresh_token_without_offline_access(client, db):
    tokens = full_login(client, db, make_user(db), scope="openid email")
    assert "refresh_token" not in tokens and tokens["scope"] == "openid email"


def test_code_flow_rejections(client, db):
    user = make_user(db)
    register(db, "lockplan", PLAN_CB)
    login(client, user)
    verifier, challenge = pkce()

    # 没带 PKCE、PKCE 用 plain：带着错误跳回
    r = authorize(client)
    assert r.status_code == 302 and query_of(r)["error"] == "invalid_request" and query_of(r)["state"] == "st-123"
    r = authorize(client, code_challenge=challenge, code_challenge_method="plain")
    assert query_of(r)["error"] == "invalid_request"
    # 回跳地址不在列表里、带 query、接入方不存在：不跳回去，停在 LockAuth 的错误页
    for bad in (authorize(client, redirect_uri="https://evil.example/auth/callback", challenge=challenge),
                authorize(client, redirect_uri="https://plan.funk-and.love/auth/callback?x=1", challenge=challenge),
                authorize(client, client_id="nobody", challenge=challenge)):
        assert bad.status_code == 302 and bad.headers["location"].startswith(f"{ISSUER}/authorize?error=")

    code = query_of(authorize(client, challenge=challenge))["code"]
    # verifier 不对、redirect_uri 不一致、密钥不对：都换不到
    assert exchange_code(client, code, pkce()[0]).json()["error"] == "invalid_grant"
    code = query_of(authorize(client, challenge=challenge))["code"]
    assert exchange_code(client, code, verifier, redirect_uri=PLAN_CB + "/").json()["error"] == "invalid_grant"
    code = query_of(authorize(client, challenge=challenge))["code"]
    assert exchange_code(client, code, verifier, secret="wrong").status_code == 401
    r = client.post("/api/oauth/token", data={"grant_type": "authorization_code", "code": code,
                                              "code_verifier": verifier, "redirect_uri": PLAN_CB,
                                              "client_id": "lockplan"})
    assert r.status_code in (400, 401) and r.json()["error"] == "invalid_client"
    # 换别人的码
    register(db, "lockcloud", "https://cloud.funk-and.love/cb")
    assert exchange_code(client, code, verifier, client_id="lockcloud",
                         redirect_uri=PLAN_CB).json()["error"] == "invalid_grant"


def test_code_reuse_revokes_issued_tokens(client, db):
    user = make_user(db)
    register(db, "lockplan", PLAN_CB)
    login(client, user)
    verifier, challenge = pkce()
    code = query_of(authorize(client, challenge=challenge))["code"]
    first = exchange_code(client, code, verifier).json()
    assert exchange_code(client, code, verifier).json()["error"] == "invalid_grant"
    r = client.post("/api/oauth/token", data={"grant_type": "refresh_token", "refresh_token": first["refresh_token"]},
                    auth=("lockplan", "plan-secret"))
    assert r.json()["error"] == "invalid_grant"


def test_authorize_needs_login(client, db):
    register(db, "lockplan", PLAN_CB)
    verifier, challenge = pkce()
    r = authorize(client, challenge=challenge)
    location = urlparse(r.headers["location"])
    assert r.status_code == 302 and f"{location.scheme}://{location.netloc}{location.path}" == f"{ISSUER}/login"
    target = parse_qs(location.query)
    assert target["client_id"] == ["lockplan"] and "mode" not in target
    assert target["continue"][0].startswith("http://localhost:5000/api/oauth/authorize?")
    # prompt=none：不弹登录页，直接告诉接入方没登录
    r = authorize(client, challenge=challenge, prompt="none")
    assert query_of(r)["error"] == "login_required"

    # 登录后走 continue（去掉了 prompt）就拿到码
    user = make_user(db)
    login(client, user)
    again = urlparse(target["continue"][0])
    r = client.get("/api/oauth/authorize?" + again.query, follow_redirects=False)
    assert "code" in query_of(r)
    # prompt=login：已登录也要重新输密码
    r = authorize(client, challenge=challenge, prompt="login")
    assert parse_qs(urlparse(r.headers["location"]).query)["mode"] == ["reauth"]
    r = authorize(client, challenge=challenge, prompt="select_account")
    assert parse_qs(urlparse(r.headers["location"]).query)["mode"] == ["choose"]


# ---------------------------------------------------------------- 续期

def refresh(client, token, client_id="lockplan"):
    return client.post("/api/oauth/token", data={"grant_type": "refresh_token", "refresh_token": token},
                       auth=(client_id, SECRETS[client_id]))


def test_refresh_rotation_and_reuse_detection(client, db):
    user = make_user(db)
    tokens = full_login(client, db, user)
    r1 = refresh(client, tokens["refresh_token"]).json()
    assert r1["refresh_token"] != tokens["refresh_token"] and r1["access_token"]
    assert verify_with_jwks(client, r1["access_token"], "lockplan")["sid"]
    # 别的接入方拿这张续期令牌没用
    assert refresh(client, r1["refresh_token"], "lockcloud").json()["error"] == "invalid_grant"

    # 旧的那张过了宽限期又被拿来用：整串作废，连新的那张也不能用了
    db.query(RefreshToken).filter(RefreshToken.used_at.isnot(None)).update(
        {RefreshToken.used_at: datetime.utcnow() - timedelta(seconds=30)})
    db.commit()
    assert refresh(client, tokens["refresh_token"]).json()["error"] == "invalid_grant"
    assert refresh(client, r1["refresh_token"]).json()["error"] == "invalid_grant"
    db.expire_all()
    assert db.query(AuthLog).filter_by(action="token_reuse").count() == 1


def test_refresh_concurrent_grace(client, db):
    tokens = full_login(client, db, make_user(db))
    a = refresh(client, tokens["refresh_token"]).json()
    b = refresh(client, tokens["refresh_token"]).json()  # 同一时刻两个标签页
    assert a["refresh_token"] and b["refresh_token"]
    assert refresh(client, a["refresh_token"]).status_code == 200


@pytest.mark.parametrize("how", ["password", "disable", "logout", "revoke"])
def test_refresh_stops_after_revocation(client, db, how):
    user = make_user(db)
    admin = make_user(db, "admin@zju.edu.cn", admin=True)
    tokens = full_login(client, db, user)
    if how == "password":
        console = login(client, user)["token"]
        r = client.post("/api/auth/me/password", json={"current_password": PASSWORD, "new_password": "fresh-pass-1"},
                        headers={"Authorization": f"Bearer {console}"})
        assert r.status_code == 200
    elif how == "disable":
        assert client.put(f"/api/admin/users/{user.id}/status", json={"is_active": False},
                          headers=auth_header(admin)).status_code == 200
    elif how == "logout":
        assert client.post("/api/auth/logout").status_code == 200
    else:
        assert client.post("/api/oauth/revoke", data={"token": tokens["refresh_token"]},
                           auth=("lockplan", "plan-secret")).status_code == 200
    assert refresh(client, tokens["refresh_token"]).json()["error"] == "invalid_grant"


def test_logout_invalidates_access_tokens_at_lockauth(client, db):
    user = make_user(db)
    tokens = full_login(client, db, user)
    bearer = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert client.post("/api/auth/verify-token", json={"token": tokens["access_token"]}).json()["valid"] is True
    client.post("/api/auth/logout")
    assert client.post("/api/auth/verify-token", json={"token": tokens["access_token"]}).json()["valid"] is False
    assert client.get("/api/oauth/userinfo", headers=bearer).status_code == 401


# ---------------------------------------------------------------- 换令牌

def exchange(client, subject, audience="lockcloud", client_id="lockai", secret=None):
    data = {"grant_type": "urn:ietf:params:oauth:grant-type:token-exchange", "subject_token": subject,
            "subject_token_type": "urn:ietf:params:oauth:token-type:access_token", "audience": audience}
    auth = (client_id, secret or SECRETS.get(client_id, "x")) if client_id else None
    return client.post("/api/oauth/token", data=data, auth=auth)


def test_token_exchange(client, db):
    user = make_user(db)
    ai = full_login(client, db, user, client_id="lockai", redirect_uri=AI_CB)
    r = exchange(client, ai["access_token"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["issued_token_type"] == "urn:ietf:params:oauth:token-type:access_token" and "refresh_token" not in body
    claims = verify_with_jwks(client, body["access_token"], "lockcloud")
    original = verify_with_jwks(client, ai["access_token"], "lockai")
    assert claims["sub"] == str(user.id) and claims["act"] == {"sub": "lockai"}
    assert claims["exp"] <= original["exp"]

    assert exchange(client, ai["access_token"], client_id=None).status_code == 401
    assert exchange(client, ai["access_token"], secret="wrong").status_code == 401
    music = exchange(client, ai["access_token"], audience="lockmusic")
    assert music.status_code == 200, music.text
    assert verify_with_jwks(client, music.json()["access_token"], "lockmusic")["act"] == {"sub": "lockai"}
    assert exchange(client, ai["access_token"], audience="lockgames").json()["error"] == "invalid_target"
    assert exchange(client, ai["access_token"], audience="lockauth").json()["error"] == "invalid_target"
    # LockCloud 不能换令牌；拿发给别人的令牌、旧版令牌来换都不行
    assert exchange(client, ai["access_token"], audience="lockai", client_id="lockcloud").status_code == 400
    plan = full_login(client, db, user)
    assert exchange(client, plan["access_token"]).json()["error"] == "invalid_grant"
    legacy = auth_header(user)["Authorization"][7:]
    assert exchange(client, legacy).json()["error"] == "invalid_grant"
    # 账号停用后换不到
    user.is_active = False
    db.commit()
    assert exchange(client, ai["access_token"]).json()["error"] == "invalid_grant"


# ---------------------------------------------------------------- LockAuth 自己的会话

def test_console_session_lifecycle(client, db):
    user = make_user(db)
    body = login(client, user)
    assert client.cookies.get("lockauth_session")
    claims = jwt.decode(body["token"], options={"verify_signature": False})
    assert claims["aud"] == "lockauth" and claims["sid"]
    again = client.post("/api/auth/session").json()
    assert again["user"]["id"] == user.id and again["token"]

    # 第二台设备
    from fastapi.testclient import TestClient
    from app import app
    with TestClient(app) as other:
        login(other, user)
        devices = client.get("/api/auth/me/sessions", headers={"Authorization": f"Bearer {again['token']}"}).json()
        assert [d["current"] for d in devices["sessions"]] == [True, False]
        r = client.post("/api/auth/me/sessions/revoke-others", headers={"Authorization": f"Bearer {again['token']}"})
        assert r.status_code == 200
        assert other.post("/api/auth/session").status_code == 401

    client.post("/api/auth/logout")
    assert client.post("/api/auth/session").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['token']}"}).status_code == 401


def test_cross_site_cookie_calls_are_rejected(client, db):
    login(client, make_user(db))
    r = client.post("/api/auth/session", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_service_tokens_cannot_manage_account(client, db):
    user = make_user(db)
    tokens = full_login(client, db, user)
    bearer = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert client.get("/api/auth/me", headers=bearer).status_code == 200
    assert client.patch("/api/auth/me", json={"name": "改名"}, headers=bearer).status_code == 403
    assert client.post("/api/auth/sso/authorize", json={"redirect_uri": PLAN_CB}, headers=bearer).status_code == 403
    # 新令牌不能换成 7 天的旧令牌
    assert client.post("/api/auth/refresh", headers=bearer).status_code == 401


def test_legacy_session_upgrade_is_gone(client, db):
    """2.2.0 以前存在浏览器里的旧令牌早已过期，换会话的入口 2.3.0 下线。"""
    user = make_user(db)
    assert client.post("/api/auth/session/upgrade", headers=auth_header(user)).status_code == 404


def test_end_session(client, db):
    user = make_user(db)
    full_login(client, db, user)
    r = client.get("/api/oauth/logout", params={"client_id": "lockplan",
                                                "post_logout_redirect_uri": "https://plan.funk-and.love/",
                                                "state": "bye"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://plan.funk-and.love/?state=bye"
    assert client.post("/api/auth/session").status_code == 401
    # 没登记的地址不跳
    login(client, user)
    r = client.get("/api/oauth/logout", params={"client_id": "lockplan",
                                                "post_logout_redirect_uri": "https://evil.example/"},
                   follow_redirects=False)
    assert r.headers["location"] == f"{ISSUER}/login?signed_out=1"


# ---------------------------------------------------------------- 兼容旧版

def test_legacy_flows_still_work(client, db):
    user = make_user(db)
    r = client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD,
                                             "redirect_uri": "https://cloud.funk-and.love/auth/callback"}).json()
    legacy = parse_qs(urlparse(r["redirect_url"]).query)["token"][0]
    assert jwt.get_unverified_header(legacy)["alg"] == "HS256"
    assert client.post("/api/auth/verify-token", json={"token": legacy}).json()["valid"] is True
    assert client.post("/api/auth/refresh", headers={"Authorization": f"Bearer {legacy}"}).status_code == 200
    console = r["token"]
    assert jwt.get_unverified_header(console)["alg"] == "RS256"
    assert client.post("/api/auth/verify-token", json={"token": console}).json()["valid"] is True
    # 控制台的"继续前往"（旧版跳转）仍然可用，带出去的是旧令牌
    r = client.post("/api/auth/sso/authorize", json={"redirect_uri": "https://cloud.funk-and.love/auth/callback"},
                    headers={"Authorization": f"Bearer {console}"})
    assert r.status_code == 200 and "token=" in r.json()["redirect_url"]


def test_signing_key_never_leaks(client, db):
    user = make_user(db)
    tokens = full_login(client, db, user)
    from services import keys
    private = keys.signing_key().as_dict(private=True)["d"]
    for path in ("/.well-known/jwks.json", "/.well-known/openid-configuration"):
        assert private not in client.get(path).text
    assert private not in str(tokens)


def test_one_redirect_list_for_all_clients(client, db):
    """本机调试开一个端口，LockPlan、LockCloud 都能用（2.3.0 起不按接入方分）。"""
    db.add(RedirectRule(pattern="http://localhost:3005", enabled=True, added_by=1))
    db.commit()
    login(client, make_user(db))
    for client_id in ("lockplan", "lockcloud"):
        verifier, challenge = pkce()
        r = authorize(client, client_id, "http://localhost:3005/api/auth/callback", challenge=challenge)
        q = query_of(r)
        assert r.headers["location"].startswith("http://localhost:3005/api/auth/callback?") and q["code"]
        tokens = exchange_code(client, q["code"], verifier, client_id, "http://localhost:3005/api/auth/callback")
        assert tokens.status_code == 200, tokens.text
    # 关掉之后两个都不行
    db.query(RedirectRule).update({RedirectRule.enabled: False})
    db.commit()
    r = authorize(client, "lockcloud", "http://localhost:3005/api/auth/callback", challenge=pkce()[1])
    assert r.headers["location"].startswith(f"{ISSUER}/authorize?error=")
