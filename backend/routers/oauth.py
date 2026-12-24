"""OAuth 2.1 / OpenID Connect 的对外接口。协议逻辑在 services/oauth.py（基于 Authlib）。

| 接口 | 说明 |
|---|---|
| GET  /.well-known/openid-configuration | 发现文档（/api/.well-known/... 同样可用） |
| GET  /.well-known/oauth-authorization-server | 授权服务器元数据（RFC 8414），内容同上；MCP 客户端先找这个 |
| GET  /.well-known/jwks.json             | 验签公钥 |
| GET  /api/oauth/authorize               | 授权：已登录就直接带 code 跳回，没登录先去登录页；AI 助手第一次要先去同意页 |
| GET  /api/oauth/consent                 | 同意页读授权请求的信息（哪个助手、访问哪个服务） |
| POST /api/oauth/consent                 | 同意页点同意 / 拒绝，返回要跳去的地址 |
| POST /api/oauth/register                | 动态注册（RFC 7591）：不在内置清单里的 AI 工具领 client id |
| POST /api/oauth/token                   | 换令牌：authorization_code / refresh_token / token-exchange |
| POST /api/oauth/revoke                  | 作废续期令牌（RFC 7009） |
| GET  /api/oauth/userinfo                | 用户信息（OIDC） |
| GET  /api/oauth/logout                  | 统一退出（RP-Initiated Logout） |

Authlib 是同步的；路由也写成同步函数（FastAPI 放进线程池跑），请求体由 async 依赖先读出来。
"""

from __future__ import annotations

import json
from datetime import datetime
from urllib.parse import parse_qs, urlencode

from authlib.common.urls import add_params_to_uri
from authlib.oauth2.rfc6749.errors import OAuth2Error
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from pydantic import BaseModel

from config import settings
from database import get_db
from deps import RequestMeta, request_meta
from errors import ApiError, ErrorCode, invalid
from models import User
from ratelimit import enforce
from security import TokenExpired, TokenInvalid, decode_token
from services import assistants, audit, keys, oauth, sessions
from services.catalog import CLIENTS, service_for_client

router = APIRouter(tags=["oauth"])

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


async def _form(request: Request) -> dict[str, list[str]]:
    """令牌接口按规范收 application/x-www-form-urlencoded；也收 JSON，方便调试。"""
    if request.method != "POST":
        return {}
    body = (await request.body()).decode("utf-8", "replace")
    if not body:
        return {}
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            data = json.loads(body)
        except ValueError:
            return {}
        return {str(k): [str(v)] for k, v in data.items()} if isinstance(data, dict) else {}
    return parse_qs(body, keep_blank_values=True)


def _lock_request(request: Request, form: dict[str, list[str]]) -> oauth.LockRequest:
    # 对外地址：生产环境在 nginx 后面，后端看到的是 http://127.0.0.1
    path = request.url.path.removeprefix("/api")
    uri = settings.public_api_url + path + (f"?{request.url.query}" if request.url.query else "")
    query = parse_qs(request.url.query, keep_blank_values=True)
    return oauth.LockRequest(request.method, uri, request.headers, query, form)


def _authorize_request(request: Request, query: str) -> oauth.LockRequest:
    """同意页带回来的授权请求（原样的 query），按授权接口的请求重新校验一遍。"""
    uri = f"{settings.public_api_url}/oauth/authorize?{query}"
    return oauth.LockRequest("GET", uri, request.headers, parse_qs(query, keep_blank_values=True), {})


def _without_prompt(req: oauth.LockRequest) -> str:
    return urlencode([(k, v) for k, values in req.payload.datalist.items() if k != "prompt" for v in values])


def _respond(result: oauth.OAuthResponse | None) -> Response:
    if result is None:
        return Response(status_code=204)
    headers = dict(result.headers)
    if isinstance(result.body, dict):
        return JSONResponse(result.body, status_code=result.status, headers=headers)
    return Response(result.body or "", status_code=result.status, headers=headers)


def _error_redirect(redirect_uri: str, error: OAuth2Error, state: str | None) -> RedirectResponse:
    params = [("error", error.error)]
    if error.description:
        params.append(("error_description", error.description))
    if state:
        params.append(("state", state))
    params.append(("iss", settings.issuer))
    return RedirectResponse(add_params_to_uri(redirect_uri, params), status_code=302)


def _error_page(error: OAuth2Error) -> RedirectResponse:
    """接入方或回跳地址不对：不能跳回去（可能是钓鱼），停在 LockAuth 自己的页面上说明。"""
    query = urlencode({"error": error.error, "error_description": error.description or ""})
    return RedirectResponse(f"{settings.frontend_url}/authorize?{query}", status_code=302)


# ---------------------------------------------------------------- 发现

def _discovery() -> JSONResponse:
    return JSONResponse(oauth.discovery(), headers={"Cache-Control": "public, max-age=3600"})


def _jwks() -> JSONResponse:
    # 换钥时新公钥提前 15 分钟公开，这里缓存 10 分钟
    return JSONResponse(keys.jwks(), headers={"Cache-Control": "public, max-age=600"})


router.add_api_route("/.well-known/openid-configuration", _discovery, methods=["GET"], include_in_schema=False)
router.add_api_route("/api/.well-known/openid-configuration", _discovery, methods=["GET"])
router.add_api_route("/.well-known/oauth-authorization-server", _discovery, methods=["GET"], include_in_schema=False)
router.add_api_route("/api/.well-known/oauth-authorization-server", _discovery, methods=["GET"])
router.add_api_route("/.well-known/jwks.json", _jwks, methods=["GET"], include_in_schema=False)
router.add_api_route("/api/.well-known/jwks.json", _jwks, methods=["GET"])


# ---------------------------------------------------------------- 授权

@router.get("/api/oauth/authorize")
def authorize(request: Request, db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    enforce(f"oauth-authorize:{meta.ip}", 60, 60)
    req = _lock_request(request, {})
    data = req.payload.data
    session = sessions.read(db, request, meta)
    user = db.get(User, session.user_id) if session else None

    with oauth.context(db, meta, session):
        try:
            grant = oauth.server.get_consent_grant(req, end_user=user)
        except OAuth2Error as error:
            if error.redirect_uri:
                return _error_redirect(error.redirect_uri, error, data.get("state"))
            return _error_page(error)
        redirect_uri = grant.redirect_uri
        client = grant.request.client
        audience = getattr(grant.request, "audience", None)

        prompts = set((data.get("prompt") or "").split())
        max_age = data.get("max_age")
        too_old = False
        if max_age is not None and session:
            try:
                age = (datetime.utcnow() - session.auth_time).total_seconds()
                too_old = age > int(max_age)
            except ValueError:
                return _error_redirect(redirect_uri, OAuth2Error("Invalid 'max_age'", error="invalid_request"),
                                       data.get("state"))
        need_login = user is None or "login" in prompts or too_old
        choose = "select_account" in prompts
        if "none" in prompts and (need_login or choose):
            code = "login_required" if need_login else "account_selection_required"
            return _error_redirect(redirect_uri, OAuth2Error(error=code), data.get("state"))
        if need_login or choose:
            # 去登录页；登录完回到这个地址（去掉 prompt，免得来回跳）再发授权码。
            # AI 助手来的，登录页上显示要访问的服务
            again = f"{settings.public_api_url}/oauth/authorize?{_without_prompt(req)}"
            target = {"continue": again, "client_id": audience if client.is_assistant else data.get("client_id", "")}
            if user is not None:
                target["mode"] = "choose" if choose and not need_login else "reauth"
            return RedirectResponse(f"{settings.frontend_url}/login?{urlencode(target)}", status_code=302)

        if client.is_assistant:
            # AI 助手：这个人没同意过它访问这个服务，先去同意页
            entry = assistants.active_grant(db, user.id, client.client_id, audience)
            if entry is None:
                if "none" in prompts:
                    return _error_redirect(redirect_uri, OAuth2Error(error="consent_required"), data.get("state"))
                return RedirectResponse(f"{settings.frontend_url}/consent?{_without_prompt(req)}", status_code=302)
            oauth.ctx().extra["grant_id"] = entry.id

        result = oauth.server.create_authorization_response(req, grant_user=user, grant=grant)
    if result.status == 302 and "code=" in (result.location or ""):
        if client.is_assistant:
            audit.record(db, "sso_authorize", meta, user=user, service=assistants.service_key(audience),
                         detail=_assistant_detail(client))
        else:
            audit.record(db, "sso_authorize", meta, user=user, service=service_for_client(data.get("client_id")))
    return _respond(result)


def _assistant_detail(client) -> dict:
    detail = {"assistant": client.name, "client_id": client.client_id}
    if not client.meta.verified:
        detail["verified"] = False
    return detail


# ---------------------------------------------------------------- 动态注册（RFC 7591）

# 同一个 IP 每小时最多注册这么多次（WorkBuddy 这类云端工具从同一批 IP 来，留够余量）；全站每天封顶
REGISTER_PER_IP, REGISTER_PER_DAY = 30, 500


async def _json(request: Request):
    try:
        return json.loads(await request.body() or b"null")
    except ValueError:
        return None


@router.post("/api/oauth/register", status_code=201)
def register(data=Depends(_json), db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    """不需要登录：谁都能注册，但注册只是领一个 client id，真正访问还要成员本人在同意页点同意。"""
    enforce(f"oauth-register:{meta.ip}", REGISTER_PER_IP, 3600)
    enforce("oauth-register:all", REGISTER_PER_DAY, 86400)
    try:
        body = assistants.register(db, data, meta.ip)
    except assistants.AssistantError as error:
        return JSONResponse({"error": error.error, "error_description": str(error)}, status_code=400,
                            headers=_NO_STORE)
    return JSONResponse(body, status_code=201, headers=_NO_STORE)


# ---------------------------------------------------------------- 同意页（AI 助手）

def _consent_grant(request: Request, db: Session, meta: RequestMeta, query: str):
    """校验同意页带回来的授权请求。返回 (登录会话, 用户, 授权请求)。"""
    session = sessions.read(db, request, meta)
    if not session:
        raise ApiError(ErrorCode.AUTH_INVALID_TOKEN, "请先登录", 401)
    user = db.get(User, session.user_id)
    req = _authorize_request(request, query)
    with oauth.context(db, meta, session):
        try:
            grant = oauth.server.get_consent_grant(req, end_user=user)
        except OAuth2Error as error:
            raise invalid(f"授权请求无效：{error.error}") from error
    if not grant.request.client.is_assistant:
        raise invalid("授权请求无效：不是 AI 助手")
    return session, user, grant


@router.get("/api/oauth/consent")
def consent_info(request: Request, db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    enforce(f"oauth-consent:{meta.ip}", 60, 60)
    _, user, grant = _consent_grant(request, db, meta, request.url.query)
    client = grant.request.client
    audience = grant.request.audience
    return {
        "success": True,
        "assistant": {"name": client.name, "host": client.host, "verified": client.meta.verified},
        "service": {"key": CLIENTS[audience]["key"], "name": CLIENTS[audience]["name"]},
        "redirect_host": assistants.redirect_host(grant.redirect_uri),
        "user": user.brief(),
        "authorize_url": f"{settings.public_api_url}/oauth/authorize?{request.url.query}",
    }


class ConsentBody(BaseModel):
    query: str
    approve: bool


@router.post("/api/oauth/consent")
def consent_decide(body: ConsentBody, request: Request, db: Session = Depends(get_db),
                   meta: RequestMeta = Depends(request_meta)):
    from routers.auth import _check_origin

    _check_origin(request)
    enforce(f"oauth-consent:{meta.ip}", 60, 60)
    session, user, grant = _consent_grant(request, db, meta, body.query)
    client = grant.request.client
    audience = grant.request.audience
    service = assistants.service_key(audience)
    state = grant.request.payload.state
    if not body.approve:
        audit.record(db, "assistant_deny", meta, user=user, service=service, detail=_assistant_detail(client))
        denied = _error_redirect(grant.redirect_uri, OAuth2Error(error="access_denied"), state)
        return {"success": True, "redirect": denied.headers["location"]}

    entry = assistants.grant(db, user.id, client.meta, audience)
    audit.record(db, "assistant_connect", meta, user=user, service=service, detail=_assistant_detail(client))
    with oauth.context(db, meta, session):
        oauth.ctx().extra["grant_id"] = entry.id
        result = oauth.server.create_authorization_response(grant.request, grant_user=user, grant=grant)
    return {"success": True, "redirect": result.location}


# ---------------------------------------------------------------- 令牌

@router.post("/api/oauth/token")
def token(request: Request, form: dict = Depends(_form), db: Session = Depends(get_db),
          meta: RequestMeta = Depends(request_meta)):
    enforce(f"oauth-token:{meta.ip}", 120, 60)
    with oauth.context(db, meta):
        result = oauth.server.create_token_response(_lock_request(request, form))
    response = _respond(result)
    response.headers.update(_NO_STORE)
    return response


@router.post("/api/oauth/revoke")
def revoke(request: Request, form: dict = Depends(_form), db: Session = Depends(get_db),
           meta: RequestMeta = Depends(request_meta)):
    enforce(f"oauth-revoke:{meta.ip}", 120, 60)
    with oauth.context(db, meta):
        result = oauth.server.create_endpoint_response("revocation", _lock_request(request, form))
    return _respond(result)


# ---------------------------------------------------------------- 用户信息

def _bearer_error(error: str, description: str, status: int = 401) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status_code=status, headers={
        "WWW-Authenticate": f'Bearer error="{error}", error_description="{description}"', **_NO_STORE})


@router.api_route("/api/oauth/userinfo", methods=["GET", "POST"])
def userinfo(request: Request, db: Session = Depends(get_db)):
    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        return _bearer_error("invalid_request", "missing bearer token")
    try:
        payload = decode_token(header.split(" ", 1)[1].strip())
    except (TokenExpired, TokenInvalid):
        return _bearer_error("invalid_token", "token is invalid or expired")
    user = db.get(User, payload["user_id"])
    if sessions.account_problem(db, user) or (payload.get("sid") and not sessions.is_active(db, payload["sid"])):
        return _bearer_error("invalid_token", "token is no longer valid")
    scope = payload.get("scope") or ("openid profile email" if payload.get("legacy") else "openid")
    return JSONResponse(oauth.user_claims(user, scope), headers=_NO_STORE)


# ---------------------------------------------------------------- 统一退出

@router.get("/api/oauth/logout")
def end_session(request: Request, db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    session = sessions.read(db, request)
    with oauth.context(db, meta, session):
        result = oauth.server.create_endpoint_response("end_session", _lock_request(request, {}))
    if result is None:
        response = RedirectResponse(f"{settings.frontend_url}/login?signed_out=1", status_code=302)
    else:
        response = _respond(result)
    sessions.clear_cookie(response)
    return response
