"""私人 AI 助手接各服务的 MCP：Client ID Metadata Document、resource（RFC 8707）、同意页、续期、断开。

对照 REQUESTS.md 第 5 条的验收项（客户端注册用 CIMD 的内置副本，不现取、不做动态注册）。
"""

from urllib.parse import parse_qs, urlencode, urlparse

import jwt
import pytest

from conftest import PASSWORD, make_user
from models import AssistantGrant, AuthLog
from services import assistants
from test_oauth import ISSUER, exchange_code, pkce, query_of, verify_with_jwks

CODEX = "https://chatgpt.com/oauth/codex/client.json"
CHATGPT = "https://chatgpt.com/oauth/client.json"
CHATGPT_CB = "https://chatgpt.com/connector_platform_oauth_redirect"
PLAN_MCP = "https://plan.funk-and.love/api/mcp"
CLOUD_MCP = "https://cloud.funk-and.love/api/mcp"
LOOPBACK_CB = "http://localhost:53682/callback"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """助手的元数据只用内置副本：整个流程不许出站（本机回环放行，Windows 的事件循环自己要用）。"""
    import socket

    local = {"127.0.0.1", "::1", "localhost"}
    connect, create_connection = socket.socket.connect, socket.create_connection

    def check(address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in local:
            raise AssertionError(f"不应该有出站连接：{address}")

    def guarded_connect(self, address):
        check(address)
        return connect(self, address)

    def guarded_create(address, *args, **kwargs):
        check(address)
        return create_connection(address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "create_connection", guarded_create)


def login(client, user):
    r = client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 200
    return r.json()["token"]


def authorize(client, client_id=CODEX, redirect_uri=LOOPBACK_CB, resource=PLAN_MCP, challenge=None, **extra):
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "state": "st-9",
              "code_challenge": challenge or pkce()[1], "code_challenge_method": "S256", **extra}
    if resource is not None:
        params["resource"] = resource
    return client.get("/api/oauth/authorize", params=params, follow_redirects=False)


def consent_query(response) -> str:
    location = response.headers["location"]
    assert urlparse(location).path == "/consent", location
    return urlparse(location).query


def approve(client, query, approve=True):
    r = client.post("/api/oauth/consent", json={"query": query, "approve": approve})
    assert r.status_code == 200, r.text
    return r.json()["redirect"]


def code_from(location):
    q = {k: v[0] for k, v in parse_qs(urlparse(location).query).items()}
    return q


def token_request(client, data):
    return client.post("/api/oauth/token", data=data)


def connect(client, db, user, client_id=CODEX, redirect_uri=LOOPBACK_CB, resource=PLAN_MCP):
    """走完一遍：登录、同意、换令牌。返回令牌。"""
    login(client, user)
    verifier, challenge = pkce()
    r = authorize(client, client_id, redirect_uri, resource, challenge)
    if urlparse(r.headers["location"]).path == "/consent":
        location = approve(client, consent_query(r))
    else:
        location = r.headers["location"]
    q = code_from(location)
    assert q["state"] == "st-9" and q["iss"] == ISSUER, location
    tokens = token_request(client, {"grant_type": "authorization_code", "code": q["code"], "code_verifier": verifier,
                                    "redirect_uri": redirect_uri, "client_id": client_id, "resource": resource})
    assert tokens.status_code == 200, tokens.text
    return tokens.json()


def refresh(client, token, client_id=CODEX, **extra):
    return token_request(client, {"grant_type": "refresh_token", "refresh_token": token, "client_id": client_id,
                                  **extra})


# ---------------------------------------------------------------- 元数据


def test_authorization_server_metadata(client):
    for path in ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
        meta = client.get(path).json()
        assert meta["client_id_metadata_document_supported"] is True
        assert "none" in meta["token_endpoint_auth_methods_supported"]
        assert meta["code_challenge_methods_supported"] == ["S256"]
        assert meta["registration_endpoint"] == "http://localhost:5000/api/oauth/register"
    # 浏览器里的客户端能跨域读元数据、调换令牌接口；不带 cookie
    r = client.get("/.well-known/oauth-authorization-server", headers={"Origin": "https://inspector.example"})
    assert r.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in r.headers
    pre = client.options("/api/oauth/token", headers={"Origin": "https://inspector.example",
                                                      "Access-Control-Request-Method": "POST"})
    assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == "*"
    # 其他接口照旧只放行登记过的来源
    pre = client.options("/api/auth/login", headers={"Origin": "https://inspector.example",
                                                     "Access-Control-Request-Method": "POST"})
    assert pre.headers.get("access-control-allow-origin") != "*"


# ---------------------------------------------------------------- 正常流程


def test_full_flow(client, db):
    user = make_user(db)
    # 没登录：先去登录页，登录页上显示要访问的服务
    r = authorize(client)
    target = urlparse(r.headers["location"])
    assert target.path == "/login"
    assert parse_qs(target.query)["client_id"] == ["lockplan"]

    login(client, user)
    verifier, challenge = pkce()
    r = authorize(client, challenge=challenge, prompt="consent")
    query = consent_query(r)
    assert "prompt" not in parse_qs(query)
    info = client.get(f"/api/oauth/consent?{query}").json()
    assert info["assistant"] == {"name": "Codex", "host": "chatgpt.com", "verified": True}
    assert info["service"] == {"key": "plan", "name": "LockPlan"}
    assert info["redirect_host"] == "localhost"

    q = code_from(approve(client, query))
    assert q["state"] == "st-9" and q["iss"] == ISSUER
    assert urlparse(LOOPBACK_CB).port == 53682
    # 公开客户端：不带密钥，靠 PKCE
    tokens = token_request(client, {"grant_type": "authorization_code", "code": q["code"], "code_verifier": verifier,
                                    "redirect_uri": LOOPBACK_CB, "client_id": CODEX, "resource": PLAN_MCP})
    assert tokens.status_code == 200, tokens.text
    body = tokens.json()
    assert body["refresh_token"]
    claims = verify_with_jwks(client, body["access_token"], "lockplan")
    assert claims["sub"] == str(user.id)
    assert claims["client_id"] == CODEX and claims["client_name"] == "Codex"
    assert "act" not in claims and "sid" not in claims
    # 发给 LockPlan 的令牌 LockCloud 不收
    with pytest.raises(jwt.InvalidAudienceError):
        verify_with_jwks(client, body["access_token"], "lockcloud")

    log = db.query(AuthLog).filter_by(action="assistant_connect").one()
    assert log.service == "plan" and "Codex" in log.detail

    # 第二次：同意过了，直接拿到授权码
    r = authorize(client)
    assert code_from(r.headers["location"]).get("code")

    # 续期：换新的，aud 不变；带 resource 也行，但必须一致
    again = refresh(client, body["refresh_token"], resource=PLAN_MCP)
    assert again.status_code == 200, again.text
    assert verify_with_jwks(client, again.json()["access_token"], "lockplan")["client_name"] == "Codex"
    wrong = refresh(client, again.json()["refresh_token"], resource=CLOUD_MCP)
    assert wrong.status_code == 400 and wrong.json()["error"] == "invalid_target"


def test_one_token_per_service(client, db):
    user = make_user(db)
    plan = connect(client, db, user, resource=PLAN_MCP)
    cloud = connect(client, db, user, resource=CLOUD_MCP)
    music = connect(client, db, user, resource="https://music.funk-and.love/api/mcp")
    verify_with_jwks(client, plan["access_token"], "lockplan")
    verify_with_jwks(client, cloud["access_token"], "lockcloud")
    verify_with_jwks(client, music["access_token"], "lockmusic")
    assert db.query(AssistantGrant).filter_by(user_id=user.id).count() == 3


def test_web_client_and_resource_normalization(client, db):
    user = make_user(db)
    tokens = connect(client, db, user, CHATGPT, CHATGPT_CB,
                     "HTTPS://Plan.Funk-and.love/api/mcp/")
    verify_with_jwks(client, tokens["access_token"], "lockplan")


# ---------------------------------------------------------------- 拒绝的情况


@pytest.mark.parametrize("resource", [None, "https://evil.example/api/mcp", "https://plan.funk-and.love/other",
                                      "http://plan.funk-and.love/api/mcp"])
def test_resource_is_required(client, db, resource):
    login(client, make_user(db))
    r = authorize(client, resource=resource)
    q = query_of(r)
    assert r.headers["location"].startswith("http://localhost:53682/callback")
    assert q["error"] == "invalid_target" and q["state"] == "st-9"


@pytest.mark.parametrize("client_id", [
    "https://evil.example/client.json",          # 不在内置清单里
    "https://chatgpt.com/oauth/not-found",       # 同一个厂商，但清单里没有
    "https://chatgpt.com/",
    "http://chatgpt.com/oauth/codex/client.json",
])
def test_untrusted_or_invalid_client(client, db, client_id):
    login(client, make_user(db))
    r = authorize(client, client_id=client_id)
    target = urlparse(r.headers["location"])
    # 不跳回去（可能是钓鱼），停在 LockAuth 的错误页
    assert target.path == "/authorize" and "invalid_client" in target.query


@pytest.mark.parametrize("uri", ["http://evil.example/callback", "http://localhost:53682/other", CHATGPT_CB])
def test_redirect_uri_must_match(client, db, uri):
    login(client, make_user(db))
    r = authorize(client, redirect_uri=uri)
    assert urlparse(r.headers["location"]).path == "/authorize"


def test_deny(client, db):
    user = make_user(db)
    login(client, user)
    location = approve(client, consent_query(authorize(client)), approve=False)
    q = code_from(location)
    assert q["error"] == "access_denied" and q["state"] == "st-9" and q["iss"] == ISSUER
    assert db.query(AssistantGrant).count() == 0
    assert db.query(AuthLog).filter_by(action="assistant_deny").count() == 1


def test_prompt_none_needs_consent(client, db):
    login(client, make_user(db))
    q = query_of(authorize(client, prompt="none"))
    assert q["error"] == "consent_required"


def test_consent_needs_login_and_same_site(client, db):
    user = make_user(db)
    login(client, user)
    query = consent_query(authorize(client))
    r = client.post("/api/oauth/consent", json={"query": query, "approve": True},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    client.cookies.clear()
    assert client.get(f"/api/oauth/consent?{query}").status_code == 401
    assert client.post("/api/oauth/consent", json={"query": query, "approve": True}).status_code == 401


def test_consent_rejects_confidential_clients(client, db):
    login(client, make_user(db))
    query = urlencode({"response_type": "code", "client_id": "lockplan", "redirect_uri": "https://x.example/cb",
                       "code_challenge": pkce()[1], "code_challenge_method": "S256"})
    assert client.get(f"/api/oauth/consent?{query}").status_code == 400


def test_public_auth_is_only_for_assistants(client, db):
    """机密接入方不能只报 client id、不带密钥。"""
    from test_oauth import full_login

    tokens = full_login(client, db, make_user(db))
    r = token_request(client, {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                               "client_id": "lockplan"})
    assert r.status_code in (400, 401) and r.json()["error"] == "invalid_client"


def test_code_must_be_redeemed_by_same_assistant(client, db):
    login(client, make_user(db))
    verifier, challenge = pkce()
    q = code_from(approve(client, consent_query(authorize(client, challenge=challenge))))
    r = token_request(client, {"grant_type": "authorization_code", "code": q["code"], "code_verifier": verifier,
                               "redirect_uri": CHATGPT_CB, "client_id": CHATGPT})
    assert r.status_code == 400


# ---------------------------------------------------------------- 续期和断开


def test_device_logout_does_not_disconnect_assistant(client, db):
    user = make_user(db)
    tokens = connect(client, db, user)
    # 在 LockAuth 退出这台设备：助手不受影响
    assert client.post("/api/auth/logout").status_code == 200
    assert refresh(client, tokens["refresh_token"]).status_code == 200


def test_disconnect(client, db):
    user = make_user(db)
    tokens = connect(client, db, user)
    console = {"Authorization": f"Bearer {login(client, user)}"}
    listed = client.get("/api/auth/me/assistants", headers=console).json()["assistants"]
    assert [(a["name"], a["host"], a["service"]) for a in listed] == [("Codex", "chatgpt.com", "plan")]

    r = client.delete(f"/api/auth/me/assistants/{listed[0]['id']}", headers=console)
    assert r.status_code == 200
    assert client.get("/api/auth/me/assistants", headers=console).json()["assistants"] == []
    r = refresh(client, tokens["refresh_token"])
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    # 断开后再连要重新同意
    assert urlparse(authorize(client).headers["location"]).path == "/consent"
    assert db.query(AuthLog).filter_by(action="assistant_disconnect").count() == 1


def test_password_change_revokes_assistant(client, db):
    user = make_user(db)
    tokens = connect(client, db, user)
    console = {"Authorization": f"Bearer {login(client, user)}"}
    r = client.post("/api/auth/me/password", json={"current_password": PASSWORD, "new_password": "newpass456"},
                    headers=console)
    assert r.status_code == 200, r.text
    assert refresh(client, tokens["refresh_token"]).json()["error"] == "invalid_grant"


def test_disabled_account_cannot_refresh(client, db):
    user = make_user(db)
    tokens = connect(client, db, user)
    user.is_active = False
    db.commit()
    assert refresh(client, tokens["refresh_token"]).json()["error"] == "invalid_grant"


def test_assistant_can_revoke_its_refresh_token(client, db):
    tokens = connect(client, db, make_user(db))
    r = client.post("/api/oauth/revoke", data={"token": tokens["refresh_token"], "client_id": CODEX})
    assert r.status_code == 200
    assert refresh(client, tokens["refresh_token"]).status_code == 400


def test_assistant_token_cannot_read_lockauth(client, db):
    tokens = connect(client, db, make_user(db))
    bearer = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert client.get("/api/auth/me", headers=bearer).status_code == 403
    assert client.get("/api/auth/me/activity", headers=bearer).status_code == 403
    assert client.get("/api/auth/me/assistants", headers=bearer).status_code == 403


def test_refresh_reuse_still_detected(client, db):
    tokens = connect(client, db, make_user(db))
    first = refresh(client, tokens["refresh_token"]).json()
    from datetime import datetime, timedelta

    from models import RefreshToken
    from services.sessions import digest

    row = db.query(RefreshToken).filter_by(token_hash=digest(tokens["refresh_token"])).one()
    row.used_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    assert refresh(client, tokens["refresh_token"]).status_code == 400
    # 整串作废
    assert refresh(client, first["refresh_token"]).status_code == 400


# ---------------------------------------------------------------- 内置清单、管理员开关


def test_builtin_documents():
    """内置副本每一份都合规（一份都不能被跳过），client id 不重复。"""
    import json

    raw = json.loads(assistants.BUILTIN_FILE.read_text(encoding="utf-8"))["clients"]
    ids = [doc["client_id"] for doc in raw]
    assert len(ids) == len(set(ids))
    for doc in raw:
        assistants.parse(doc["client_id"], doc)
    table = assistants.builtin()
    assert len(table) == len(raw)
    assert table[CODEX].name == "Codex" and table[CODEX].host == "chatgpt.com"
    # ChatGPT 声明 private_key_jwt，但也列了 none：按公开客户端收
    assert table[CHATGPT].redirect_uris == [CHATGPT_CB]


@pytest.mark.parametrize("doc, why", [
    ({"client_id": "https://x.example/other", "client_name": "X", "redirect_uris": ["http://localhost/cb"]},
     "match"),
    ({"client_id": "https://x.example/c.json", "client_name": " ", "redirect_uris": ["http://localhost/cb"]},
     "client_name"),
    ({"client_id": "https://x.example/c.json", "client_name": "X", "redirect_uris": ["http://x.example/cb"]},
     "redirect_uris"),
    ({"client_id": "https://x.example/c.json", "client_name": "X", "redirect_uris": ["javascript:alert(1)"]},
     "redirect_uris"),
    ({"client_id": "https://x.example/c.json", "client_name": "X", "redirect_uris": ["http://localhost/cb"],
      "token_endpoint_auth_method": "client_secret_basic"}, "not supported"),
    ({"client_id": "https://x.example/c.json", "client_name": "X", "redirect_uris": ["http://localhost/cb"],
      "response_types": ["token"]}, "response_types"),
])
def test_parse_rejects(doc, why):
    with pytest.raises(assistants.AssistantError, match=why):
        assistants.parse("https://x.example/c.json", doc)


def test_admin_switch(client, db):
    user = make_user(db)
    tokens = connect(client, db, user)
    admin = make_user(db, email="admin@zju.edu.cn", admin=True)
    console = {"Authorization": f"Bearer {login(client, admin)}"}

    listed = client.get("/api/admin/assistants", headers=console).json()["assistants"]
    assert len(listed) == len(assistants.builtin())
    codex = next(a for a in listed if a["client_id"] == CODEX)
    assert codex == {"client_id": CODEX, "name": "Codex", "host": "chatgpt.com", "enabled": True, "connected": 1}

    assert client.put("/api/admin/assistants", json={"client_id": "https://evil.example/c.json", "enabled": False},
                      headers=console).status_code == 400
    r = client.put("/api/admin/assistants", json={"client_id": CODEX, "enabled": False}, headers=console)
    assert r.status_code == 200, r.text
    assert next(a for a in client.get("/api/admin/assistants", headers=console).json()["assistants"]
                if a["client_id"] == CODEX)["enabled"] is False
    # 关掉以后：不能授权，也不能续期
    login(client, user)
    assert urlparse(authorize(client).headers["location"]).path == "/authorize"
    assert refresh(client, tokens["refresh_token"]).json()["error"] == "invalid_client"
    # 其他助手不受影响
    assert urlparse(authorize(client, CHATGPT, CHATGPT_CB).headers["location"]).path == "/consent"

    # 重新打开：同意记录还在，直接拿到授权码
    console = {"Authorization": f"Bearer {login(client, admin)}"}  # 同一个浏览器换了人，管理员重新登录
    r = client.put("/api/admin/assistants", json={"client_id": CODEX, "enabled": True}, headers=console)
    assert r.status_code == 200, r.text
    login(client, user)
    assert code_from(authorize(client).headers["location"]).get("code")
    assert refresh(client, tokens["refresh_token"]).status_code == 200
    actions = [a for (a,) in db.query(AuthLog.action).filter(AuthLog.action.like("admin.assistant%"))]
    assert sorted(actions) == ["admin.assistant_disable", "admin.assistant_enable"]


# ---------------------------------------------------------------- 动态注册（RFC 7591）


def register(client, **body):
    data = {"client_name": "Qoder", "redirect_uris": ["http://127.0.0.1/callback"], **body}
    return client.post("/api/oauth/register", json=data)


def test_register_and_connect(client, db):
    r = register(client, grant_types=["authorization_code", "refresh_token"])
    assert r.status_code == 201, r.text
    reg = r.json()
    assert reg["client_id"].startswith("dcr-") and reg["token_endpoint_auth_method"] == "none"
    assert "client_secret" not in reg and reg["redirect_uris"] == ["http://127.0.0.1/callback"]

    user = make_user(db)
    login(client, user)
    verifier, challenge = pkce()
    cb = "http://127.0.0.1:61234/callback"
    r = authorize(client, reg["client_id"], cb, challenge=challenge)
    query = consent_query(r)
    info = client.get(f"/api/oauth/consent?{query}").json()
    # 名字是它自报的：同意页要标出来
    assert info["assistant"] == {"name": "Qoder", "host": "localhost", "verified": False}
    q = code_from(approve(client, query))
    tokens = token_request(client, {"grant_type": "authorization_code", "code": q["code"], "code_verifier": verifier,
                                    "redirect_uri": cb, "client_id": reg["client_id"], "resource": PLAN_MCP})
    assert tokens.status_code == 200, tokens.text
    claims = verify_with_jwks(client, tokens.json()["access_token"], "lockplan")
    assert claims["client_id"] == reg["client_id"] and claims["client_name"] == "Qoder"
    assert refresh(client, tokens.json()["refresh_token"], client_id=reg["client_id"]).status_code == 200

    console = {"Authorization": f"Bearer {login(client, user)}"}
    listed = client.get("/api/auth/me/assistants", headers=console).json()["assistants"]
    assert [(a["name"], a["verified"]) for a in listed] == [("Qoder", False)]
    log = db.query(AuthLog).filter_by(action="assistant_connect").one()
    assert '"verified": false' in log.detail


def test_register_confidential(client, db):
    """云端的工具（如 WorkBuddy）要密钥：只在注册响应里出现一次，换令牌时要带。"""
    cb = "https://agent.example.com/oauth/callback"
    reg = register(client, client_name="WorkBuddy", redirect_uris=[cb],
                   token_endpoint_auth_method="client_secret_post").json()
    assert reg["client_secret"] and reg["client_secret_expires_at"] == 0
    login(client, make_user(db))
    verifier, challenge = pkce()
    q = code_from(approve(client, consent_query(authorize(client, reg["client_id"], cb, challenge=challenge))))
    data = {"grant_type": "authorization_code", "code": q["code"], "code_verifier": verifier, "redirect_uri": cb,
            "client_id": reg["client_id"]}
    assert token_request(client, data).json()["error"] == "invalid_client"
    assert token_request(client, {**data, "client_secret": "wrong"}).json()["error"] == "invalid_client"
    ok = token_request(client, {**data, "client_secret": reg["client_secret"]})
    assert ok.status_code == 200, ok.text


@pytest.mark.parametrize("body, error", [
    ({"redirect_uris": []}, "invalid_redirect_uri"),
    ({"redirect_uris": "http://127.0.0.1/callback"}, "invalid_redirect_uri"),
    ({"redirect_uris": ["http://evil.example/cb"]}, "invalid_redirect_uri"),      # http 只许本机
    ({"redirect_uris": ["javascript:alert(1)"]}, "invalid_redirect_uri"),
    ({"redirect_uris": ["https://x.example/cb#frag"]}, "invalid_redirect_uri"),
    ({"token_endpoint_auth_method": "private_key_jwt"}, "invalid_client_metadata"),
    ({"grant_types": ["client_credentials"]}, "invalid_client_metadata"),
    ({"response_types": ["token"]}, "invalid_client_metadata"),
])
def test_register_rejects(client, body, error):
    r = register(client, **body)
    assert r.status_code == 400 and r.json()["error"] == error
    assert client.post("/api/oauth/register", content=b"not json",
                       headers={"content-type": "application/json"}).json()["error"] == "invalid_client_metadata"


def test_register_redirect_must_match(client, db):
    reg = register(client).json()
    login(client, make_user(db))
    for uri in ("http://127.0.0.1:5555/other", "http://localhost:5555/callback", "https://evil.example/callback"):
        assert urlparse(authorize(client, reg["client_id"], uri).headers["location"]).path == "/authorize"


def test_register_rate_limit_and_cors(client):
    from routers.oauth import REGISTER_PER_IP

    for _ in range(REGISTER_PER_IP):
        assert register(client).status_code == 201
    assert register(client).status_code == 429
    pre = client.options("/api/oauth/register", headers={"Origin": "https://inspector.example",
                                                         "Access-Control-Request-Method": "POST"})
    assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == "*"


def test_unused_registration_expires(client, db):
    from datetime import datetime, timedelta

    from models import RegisteredClient

    unused, used = register(client).json(), register(client).json()
    user = make_user(db)
    connect(client, db, user, used["client_id"], "http://127.0.0.1:5555/callback")
    for cid in (unused["client_id"], used["client_id"]):
        db.get(RegisteredClient, cid).created_at = datetime.utcnow() - timedelta(days=31)
    db.commit()
    login(client, user)
    # 没人同意过的作废；用过的不受影响
    assert urlparse(authorize(client, unused["client_id"], "http://127.0.0.1:5555/callback")
                    .headers["location"]).path == "/authorize"
    assert code_from(authorize(client, used["client_id"], "http://127.0.0.1:5555/callback")
                     .headers["location"]).get("code")
    assert db.query(RegisteredClient).count() == 2  # 记录都留着


def test_admin_lists_and_disables_registered(client, db):
    reg = register(client).json()
    user = make_user(db)
    tokens = connect(client, db, user, reg["client_id"], "http://127.0.0.1:5555/callback")
    admin = make_user(db, email="admin@zju.edu.cn", admin=True)
    console = {"Authorization": f"Bearer {login(client, admin)}"}
    listed = client.get("/api/admin/assistants", headers=console).json()["registered"]
    assert [(a["name"], a["host"], a["enabled"], a["connected"], a["used"]) for a in listed] == \
        [("Qoder", "localhost", True, 1, True)]
    r = client.put("/api/admin/assistants", json={"client_id": reg["client_id"], "enabled": False}, headers=console)
    assert r.status_code == 200
    assert refresh(client, tokens["refresh_token"], client_id=reg["client_id"]).json()["error"] == "invalid_client"
    log = db.query(AuthLog).filter_by(action="admin.assistant_disable").one()
    assert "Qoder" in log.detail


# ---------------------------------------------------------------- 工具函数


def test_normalize_resource():
    n = assistants.normalize_resource
    assert n("https://Plan.Funk-and.love:443/api/mcp/") == "https://plan.funk-and.love/api/mcp"
    assert n("http://localhost:5005/api/mcp") == "http://localhost:5005/api/mcp"
    assert n("http://example.com/api/mcp") is None
    assert n("https://plan.funk-and.love/api/mcp#x") is None
    assert n("https://plan.funk-and.love/api/mcp?x=1") is None
    assert n("ftp://plan.funk-and.love/api/mcp") is None


def test_loopback_redirect_matching():
    ok = assistants.redirect_allowed
    registered = ["http://127.0.0.1/callback", CHATGPT_CB, "cursor://anysphere/cb"]
    assert ok("http://127.0.0.1:49152/callback", registered)
    assert ok(CHATGPT_CB, registered)
    assert ok("cursor://anysphere/cb", registered)
    assert not ok("http://localhost:49152/callback", registered)        # 主机要一样
    assert not ok("http://127.0.0.1:49152/other", registered)
    assert not ok("https://chatgpt.com:8443/connector_platform_oauth_redirect", registered)
    assert not ok("http://127.0.0.1:49152/callback#x", registered)


def test_extra_resources_from_env(monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "mcp_resources_extra", ["http://localhost:5005/api/mcp=lockplan",
                                                         "http://localhost:6000/mcp=nobody"])
    assert assistants.audience_for("http://localhost:5005/api/mcp") == ("http://localhost:5005/api/mcp", "lockplan")
    assert assistants.audience_for("http://localhost:6000/mcp") is None


def test_own_activity_names_the_assistant(client, db):
    user = make_user(db)
    connect(client, db, user)
    console = {"Authorization": f"Bearer {login(client, user)}"}
    logs = client.get("/api/auth/me/activity", headers=console).json()["logs"]
    entry = next(log for log in logs if log["action"] == "assistant_connect")
    assert entry["detail"] == {"assistant": "Codex"} and entry["service"] == "plan"
    # 其他记录不带 detail
    assert all("detail" not in log for log in logs if log["action"] == "login")
