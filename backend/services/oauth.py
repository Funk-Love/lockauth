"""OAuth 2.1 / OpenID Connect 授权服务器（协议层的错误说明按 RFC 6749 只能用 ASCII，所以是英文）：协议部分交给 Authlib，这里只接上 LockAuth 的数据和规则。

- 授权码 + PKCE（只收 S256，所有接入方都必须带）；
- 续期令牌：随机串、库里存哈希、每次续期换新；用过的再出现就整串作废（10 秒内的并发重放除外）；
- 换令牌（RFC 8693）：Authlib 没有现成实现，TokenExchangeGrant 是按 RFC 写的；
- ID 令牌（OIDC）、作废令牌（RFC 7009）、统一退出（RP-Initiated Logout）、回跳带 iss（RFC 9207）；
- 私人 AI 助手（公开客户端，client id 是元数据地址）：授权要带 resource（RFC 8707），令牌发给对应的服务，
  续期令牌挂在同意记录上。规则见 services/assistants.py。

Authlib 的回调没有数据库参数，用 contextvar 传当前请求的数据库会话、登录会话等（见 context()）。
路由在 routers/oauth.py。
"""

from __future__ import annotations

import contextvars
import hmac
import logging
import os
import secrets
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from authlib.oauth2 import AuthorizationServer
from authlib.oauth2.rfc6749 import ClientMixin, OAuth2Payload, OAuth2Request
from authlib.oauth2.rfc6749.errors import InvalidGrantError, InvalidRequestError, OAuth2Error
from authlib.oauth2.rfc6749.grants import AuthorizationCodeGrant, BaseGrant, RefreshTokenGrant, TokenEndpointMixin
from authlib.oauth2.rfc6749.util import scope_to_list
from authlib.oauth2.rfc7009 import RevocationEndpoint
from authlib.oauth2.rfc7636 import CodeChallenge
from authlib.oauth2.rfc9207 import IssuerParameter
from authlib.oidc.core.grants import OpenIDCode
from authlib.oidc.rpinitiated import EndSessionEndpoint
from sqlalchemy.orm import Session

from config import settings
from models import LoginSession, OAuthCode, RefreshToken, User
from security import TokenExpired, TokenInvalid, decode_token, issue_access_token
from services import assistants, audit, avatar, keys, sessions
from services.catalog import CLIENTS
from services.redirects import allowed_rules, is_oauth_redirect

logger = logging.getLogger(__name__)

if not settings.is_production:
    # 本地和测试用 http；生产环境的地址都是 https
    os.environ.setdefault("AUTHLIB_INSECURE_TRANSPORT", "1")

SCOPES = ["openid", "profile", "email", "offline_access"]
DEFAULT_SCOPE = "openid profile email"
EXCHANGE_GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"
ACCESS_TOKEN_TYPE_URN = "urn:ietf:params:oauth:token-type:access_token"
CLIENT_AUTH_METHODS = ["client_secret_basic", "client_secret_post"]
# 令牌和作废接口还收公开客户端（AI 助手，没有密钥，靠 PKCE）
TOKEN_AUTH_METHODS = CLIENT_AUTH_METHODS + ["none"]
# 同一张续期令牌在这么短时间内被用两次，按并发请求处理，不当作泄露
REFRESH_REUSE_GRACE = timedelta(seconds=10)


# ---------------------------------------------------------------- 请求上下文

@dataclass
class Context:
    db: Session
    meta: object = None
    session: LoginSession | None = None
    # 签发令牌时要带的东西：由各 grant 在签发前填好
    extra: dict = field(default_factory=dict)


_ctx: contextvars.ContextVar[Context] = contextvars.ContextVar("lockauth_oauth_ctx")


@contextmanager
def context(db: Session, meta=None, session: LoginSession | None = None):
    token = _ctx.set(Context(db=db, meta=meta, session=session))
    try:
        yield
    finally:
        _ctx.reset(token)


def ctx() -> Context:
    return _ctx.get()


def _digest(value: str) -> str:
    return sessions.digest(value)


def _utc_ts(value: datetime) -> int:
    """库里存的是不带时区的 UTC 时间。"""
    return int(value.replace(tzinfo=timezone.utc).timestamp())


# ---------------------------------------------------------------- 请求 / 响应适配（Starlette ↔ Authlib）

class _Payload(OAuth2Payload):
    def __init__(self, values: dict[str, list[str]]):
        self._values = values

    @property
    def data(self):
        return {k: v[0] for k, v in self._values.items() if v}

    @property
    def datalist(self):
        return defaultdict(list, self._values)


class LockRequest(OAuth2Request):
    def __init__(self, method: str, uri: str, headers, query: dict[str, list[str]], form: dict[str, list[str]]):
        super().__init__(method=method, uri=uri, headers=headers)
        merged: dict[str, list[str]] = defaultdict(list)
        for source in (query, form):
            for k, v in source.items():
                merged[k].extend(v)
        self.payload = _Payload(dict(merged))
        self._args = {k: v[0] for k, v in query.items() if v}
        self._form = {k: v[0] for k, v in form.items() if v}

    @property
    def args(self):
        return self._args

    @property
    def form(self):
        return self._form


@dataclass
class OAuthResponse:
    status: int
    body: object
    headers: list

    @property
    def location(self) -> str | None:
        for k, v in self.headers:
            if k.lower() == "location":
                return v
        return None

    @location.setter
    def location(self, value: str) -> None:
        self.headers = [(k, v) for k, v in self.headers if k.lower() != "location"] + [("Location", value)]


class InvalidTargetError(OAuth2Error):
    error = "invalid_target"


# ---------------------------------------------------------------- 接入方

class _BaseClient(ClientMixin):
    client_id: str
    name: str
    is_assistant = False
    exchange_to: list[str] = []

    @property
    def client_metadata(self) -> dict:
        return {}

    def get_client_id(self):
        return self.client_id

    def get_default_redirect_uri(self):
        return None

    def get_allowed_scope(self, scope):
        if not scope:
            return DEFAULT_SCOPE
        allowed = [s for s in scope_to_list(scope) if s in SCOPES]
        return " ".join(dict.fromkeys(allowed))

    def check_response_type(self, response_type):
        return response_type == "code"


class Client(_BaseClient):
    """LockCloud、LockAI、LockPlan：机密客户端，用服务密钥证明身份。"""

    def __init__(self, conf: dict):
        self.conf = conf
        self.client_id = conf["client_id"]
        self.name = conf["name"]
        self.exchange_to = list(conf.get("exchange_to") or [])

    def check_redirect_uri(self, redirect_uri):
        # 回跳地址只有一个列表，所有接入方共用（见 services/redirects.py）
        return is_oauth_redirect(redirect_uri, allowed_rules(ctx().db))

    def check_client_secret(self, client_secret):
        expected = settings.service_keys.get(self.client_id)
        return bool(expected and client_secret) and hmac.compare_digest(expected.encode(), str(client_secret).encode())

    def check_endpoint_auth_method(self, method, endpoint):
        # 三个接入方都有后端，都用服务密钥证明身份（机密客户端）；PKCE 照样必须带
        return method in CLIENT_AUTH_METHODS

    def check_grant_type(self, grant_type):
        if grant_type == EXCHANGE_GRANT:
            return bool(self.exchange_to)
        return grant_type in ("authorization_code", "refresh_token")


class AssistantClient(_BaseClient):
    """私人 AI 助手：内置清单里的（公开客户端），或动态注册的（可以要密钥）。见 services/assistants.py。"""

    is_assistant = True

    def __init__(self, meta: assistants.Metadata):
        self.meta = meta
        self.client_id = meta.client_id
        self.name = meta.name
        self.host = meta.host

    def check_redirect_uri(self, redirect_uri):
        return assistants.redirect_allowed(redirect_uri, self.meta.redirect_uris)

    def check_client_secret(self, client_secret):
        return assistants.check_secret(self.meta, client_secret)

    def check_endpoint_auth_method(self, method, endpoint):
        return method == self.meta.auth_method

    def check_grant_type(self, grant_type):
        return grant_type in ("authorization_code", "refresh_token")


def get_client(client_id: str | None) -> _BaseClient | None:
    conf = CLIENTS.get(client_id or "")
    if conf:
        return Client(conf)
    if assistants.looks_like_metadata_url(client_id) or assistants.is_registered_id(client_id):
        meta = assistants.load(ctx().db, client_id)
        return AssistantClient(meta) if meta else None
    return None


def _check_assistant(grant_id: int | None) -> None:
    if grant_id and not assistants.is_active(ctx().db, grant_id):
        raise InvalidGrantError("The assistant has been disconnected.")


def _check_resource(request: OAuth2Request, granted: str | None) -> None:
    """换令牌时带的 resource 必须和授权时一致（不带就沿用授权时的）。"""
    values = request.payload.datalist.get("resource", [])
    if not granted or not values:
        return
    if len(values) != 1 or assistants.normalize_resource(values[0]) != granted:
        raise InvalidTargetError("The 'resource' does not match the authorization.", status_code=400)


def _check_alive(user: User | None, sid: str | None) -> User:
    """签发前最后一道检查：账号可用、所属的设备会话没被退出。"""
    c = ctx()
    if sessions.account_problem(c.db, user):
        raise InvalidGrantError("The account is disabled or blocked.")
    if sid and not sessions.is_active(c.db, sid):
        raise InvalidGrantError("The login session has ended.")
    return user


# ---------------------------------------------------------------- 令牌签发与保存

def _generate(grant_type, client, user=None, scope=None, expires_in=None, include_refresh_token=True):
    extra = ctx().extra
    scope = client.get_allowed_scope(scope)
    token, ttl = issue_access_token(
        user, extra.get("audience") or client.client_id, client_id=client.client_id, scope=scope,
        auth_time=extra.get("auth_time"), sid=extra.get("sid"), act=extra.get("act"),
        not_after=extra.get("not_after"), client_name=client.name if client.is_assistant else None,
    )
    result = {"token_type": "Bearer", "access_token": token, "expires_in": ttl, "scope": scope}
    # 三个接入方按 OIDC 的规矩，申请了 offline_access 才发；AI 助手用户点过同意就发，否则每小时要重新授权
    wants = grant_type == "refresh_token" or "offline_access" in scope.split() or client.is_assistant
    if include_refresh_token and wants:
        result["refresh_token"] = secrets.token_urlsafe(48)
    return result


def _save_token(token: dict, request: OAuth2Request) -> None:
    value = token.get("refresh_token")
    if not value:
        return
    db = ctx().db
    now = datetime.utcnow()
    old: RefreshToken | None = request.refresh_token
    code: OAuthCode | None = request.authorization_code
    source = old if old is not None else code
    if old is not None:
        family_id, family_expires, code_id = old.family_id, old.family_expires_at, old.code_id
    else:
        family_id, family_expires, code_id = secrets.token_hex(16), now + settings.refresh_absolute, code.id
    db.add(RefreshToken(
        token_hash=_digest(value), family_id=family_id, client_id=request.client.client_id, user_id=request.user.id,
        session_id=source.session_id, code_id=code_id, scope=token.get("scope") or "", auth_time=source.auth_time,
        created_at=now, expires_at=min(now + settings.refresh_idle, family_expires), family_expires_at=family_expires,
        resource=source.resource, audience=source.audience, grant_id=source.grant_id,
    ))
    db.commit()


# ---------------------------------------------------------------- 授权码

class PKCE(CodeChallenge):
    """OAuth 2.1：所有接入方都必须带 PKCE，而且只收 S256。"""

    SUPPORTED_CODE_CHALLENGE_METHOD = ["S256"]

    def validate_code_challenge(self, grant, redirect_uri):
        data = grant.request.payload.data
        if not data.get("code_challenge"):
            raise InvalidRequestError("PKCE is required: missing 'code_challenge'")
        if data.get("code_challenge_method") != "S256":
            raise InvalidRequestError("'code_challenge_method' must be S256")
        return super().validate_code_challenge(grant, redirect_uri)

    def validate_code_verifier(self, grant, result):
        if not grant.request.form.get("code_verifier"):
            raise InvalidRequestError("Missing 'code_verifier'")
        return super().validate_code_verifier(grant, result)


class CodeGrant(AuthorizationCodeGrant):
    TOKEN_ENDPOINT_AUTH_METHODS = TOKEN_AUTH_METHODS

    def validate_authorization_request(self):
        redirect_uri = super().validate_authorization_request()
        request = self.request
        if request.client.is_assistant:
            # AI 助手必须说明要访问哪个服务（RFC 8707），而且只能是登记过的 MCP 地址
            values = request.payload.datalist.get("resource", [])
            target = assistants.audience_for(values[0]) if len(values) == 1 else None
            if not target:
                raise InvalidTargetError("The 'resource' is missing or is not a known MCP server.",
                                         redirect_uri=redirect_uri, state=request.payload.state)
            request.resource, request.audience = target
        return redirect_uri

    def save_authorization_code(self, code, request):
        c = ctx()
        data = request.payload.data
        session = c.session
        now = datetime.utcnow()
        assistant = request.client.is_assistant
        c.db.add(OAuthCode(
            code_hash=_digest(code), client_id=request.client.client_id, user_id=request.user.id,
            # AI 助手的授权不挂在这台设备的登录上（退出这台设备不影响助手）
            session_id=session.id if session and not assistant else None, redirect_uri=request.payload.redirect_uri,
            scope=request.scope or "", nonce=data.get("nonce"), code_challenge=data["code_challenge"],
            code_challenge_method=data["code_challenge_method"],
            auth_time=session.auth_time if session else now,
            created_at=now, expires_at=now + timedelta(seconds=settings.code_ttl),
            resource=getattr(request, "resource", None) if assistant else None,
            audience=getattr(request, "audience", None) if assistant else None,
            grant_id=c.extra.get("grant_id") if assistant else None,
        ))
        c.db.commit()

    def validate_token_request(self):
        super().validate_token_request()
        _check_resource(self.request, self.request.authorization_code.resource)

    def query_authorization_code(self, code, client):
        db = ctx().db
        row = db.query(OAuthCode).filter_by(code_hash=_digest(code)).first()
        if not row or row.client_id != client.client_id:
            return None
        if row.used_at:
            # 授权码被用第二次：按 RFC 6749 §4.1.2，作废用它换出来的续期令牌
            families = {r.family_id for r in db.query(RefreshToken.family_id).filter(RefreshToken.code_id == row.id)}
            for family in families:
                sessions.revoke_family(db, family)
            logger.warning("[oauth] 授权码重放 client=%s user=%s", row.client_id, row.user_id)
            return None
        if datetime.utcnow() >= row.expires_at:
            return None
        return row

    def delete_authorization_code(self, authorization_code):
        authorization_code.used_at = datetime.utcnow()
        ctx().db.commit()

    def authenticate_user(self, authorization_code):
        _check_assistant(authorization_code.grant_id)
        return _check_alive(ctx().db.get(User, authorization_code.user_id), authorization_code.session_id)

    def create_token_response(self):
        code: OAuthCode = self.request.authorization_code
        ctx().extra.update(sid=code.session_id, auth_time=code.get_auth_time(), audience=code.audience)
        assistants.touch(ctx().db, code.grant_id)
        return super().create_token_response()


class OIDC(OpenIDCode):
    def exists_nonce(self, nonce, request):
        return ctx().db.query(OAuthCode.id).filter_by(nonce=nonce, client_id=request.payload.client_id).first() is not None

    def resolve_client_private_key(self, client):
        return keys.signing_key()

    def get_client_algorithm(self, client):
        return keys.ALG

    def get_encode_header(self, client):
        return {"alg": keys.ALG, "kid": keys.signing_key().kid, "typ": "JWT"}

    def get_client_claims(self, client):
        return {"iss": settings.issuer, "aud": client.get_client_id(),
                "exp": int(time.time()) + settings.id_token_ttl}

    def get_authorization_code_claims(self, authorization_code):
        claims = super().get_authorization_code_claims(authorization_code)
        if authorization_code.session_id:
            claims["sid"] = authorization_code.session_id
        return claims

    def generate_user_info(self, user, scope):
        return user_claims(user, scope)


def user_claims(user: User, scope: str) -> dict:
    """ID 令牌和 /userinfo 里的用户信息，按 scope 给。"""
    scopes = set(scope_to_list(scope) or [])
    claims: dict = {"sub": str(user.id)}
    if "profile" in scopes:
        claims["name"] = user.name
        claims["picture"] = avatar.url(user.avatar_key)
        claims["is_admin"] = bool(user.is_admin)
    if "email" in scopes:
        claims["email"] = user.email
        # 注册时用验证码确认过邮箱
        claims["email_verified"] = True
    return claims


# ---------------------------------------------------------------- 续期

class RefreshGrant(RefreshTokenGrant):
    TOKEN_ENDPOINT_AUTH_METHODS = TOKEN_AUTH_METHODS
    INCLUDE_NEW_REFRESH_TOKEN = True

    def authenticate_refresh_token(self, refresh_token):
        c = ctx()
        row = c.db.query(RefreshToken).filter_by(token_hash=_digest(refresh_token)).first()
        if not row or row.revoked_at:
            return None
        if row.used_at and datetime.utcnow() - row.used_at > REFRESH_REUSE_GRACE:
            # 已经换过新的了还拿旧的来：可能泄露，整串作废
            sessions.revoke_family(c.db, row.family_id)
            audit.record(c.db, "token_reuse", c.meta, user=c.db.get(User, row.user_id), success=False,
                         error_code="TOKEN_REUSE", error_message="续期令牌被重复使用，已全部作废",
                         service=_service_key(row.audience or row.client_id))
            return None
        if row.is_expired():
            return None
        return row

    def authenticate_user(self, refresh_token):
        _check_assistant(refresh_token.grant_id)
        return _check_alive(ctx().db.get(User, refresh_token.user_id), refresh_token.session_id)

    def validate_token_request(self):
        super().validate_token_request()
        _check_resource(self.request, self.request.refresh_token.resource)

    def revoke_old_credential(self, refresh_token):
        if not refresh_token.used_at:
            refresh_token.used_at = datetime.utcnow()
            ctx().db.commit()

    def create_token_response(self):
        row: RefreshToken = self.request.refresh_token
        ctx().extra.update(sid=row.session_id, auth_time=_utc_ts(row.auth_time), audience=row.audience)
        assistants.touch(ctx().db, row.grant_id)
        return super().create_token_response()


# ---------------------------------------------------------------- 换令牌（RFC 8693）

class TokenExchangeGrant(BaseGrant, TokenEndpointMixin):
    """服务 A 代用户调服务 B：拿用户发给 A 的令牌，换一张发给 B 的。只允许 catalog 里登记过的组合。"""

    GRANT_TYPE = EXCHANGE_GRANT
    TOKEN_ENDPOINT_AUTH_METHODS = CLIENT_AUTH_METHODS

    def validate_token_request(self):
        client = self.authenticate_token_endpoint_client()
        if not client.check_grant_type(self.GRANT_TYPE):
            raise InvalidTargetError("This client may not exchange tokens.", status_code=400)
        form = self.request.form
        subject_token = form.get("subject_token")
        if not subject_token:
            raise InvalidRequestError("Missing 'subject_token'")
        if form.get("subject_token_type") != ACCESS_TOKEN_TYPE_URN:
            raise InvalidRequestError("'subject_token_type' must be " + ACCESS_TOKEN_TYPE_URN)
        requested = form.get("requested_token_type")
        if requested and requested != ACCESS_TOKEN_TYPE_URN:
            raise InvalidRequestError("Only access tokens can be requested")
        audiences = self.request.payload.datalist.get("audience", [])
        if len(audiences) != 1:
            raise InvalidRequestError("Exactly one 'audience' is required")
        audience = audiences[0]
        if audience not in client.exchange_to:
            raise InvalidTargetError("The requested audience is not allowed for this client.", status_code=400)
        try:
            claims = decode_token(subject_token)
        except (TokenExpired, TokenInvalid) as exc:
            raise InvalidGrantError("The subject_token is invalid or expired.") from exc
        aud = claims.get("aud")
        if claims.get("legacy") or (aud != client.client_id and client.client_id not in (aud or [])):
            raise InvalidGrantError("The subject_token was not issued to this client.")
        self.request.client = client
        self.request.user = _check_alive(ctx().db.get(User, claims["user_id"]), claims.get("sid"))
        self.request.credential = claims
        self._audience = audience

    def create_token_response(self):
        claims = self.request.credential
        client = self.request.client
        ctx().extra.update(audience=self._audience, act={"sub": client.client_id}, not_after=claims["exp"],
                           sid=claims.get("sid"), auth_time=claims.get("auth_time"))
        token = self.generate_token(user=self.request.user, scope=claims.get("scope") or "",
                                    include_refresh_token=False)
        token["issued_token_type"] = ACCESS_TOKEN_TYPE_URN
        self.save_token(token)
        return 200, token, self.TOKEN_RESPONSE_HEADER


# ---------------------------------------------------------------- 作废、退出、iss

class Revocation(RevocationEndpoint):
    CLIENT_AUTH_METHODS = TOKEN_AUTH_METHODS

    def query_token(self, token_string, token_type_hint):
        # 访问令牌是自包含的，作废不了（最多活 1 小时）；只处理续期令牌
        return ctx().db.query(RefreshToken).filter_by(token_hash=_digest(token_string)).first()

    def revoke_token(self, token, request):
        sessions.revoke_family(ctx().db, token.family_id)


class EndSession(EndSessionEndpoint):
    def get_server_jwks(self):
        return keys.jwks()

    def _is_valid_post_logout_redirect_uri(self, client, post_logout_redirect_uri):
        return is_oauth_redirect(post_logout_redirect_uri, allowed_rules(ctx().db))

    def is_post_logout_redirect_uri_legitimate(self, request, post_logout_redirect_uri, client, logout_hint):
        return True

    def end_session(self, end_session_request):
        c = ctx()
        if c.session:
            sessions.revoke(c.db, c.session)
            audit.record(c.db, "logout", c.meta, user=c.db.get(User, c.session.user_id),
                         service=_service_key(getattr(end_session_request.client, "client_id", None)))


class Issuer(IssuerParameter):
    def get_issuer(self):
        return settings.issuer


def _service_key(client_id: str | None) -> str | None:
    conf = CLIENTS.get(client_id or "")
    return conf["key"] if conf else None


# ---------------------------------------------------------------- 服务器

class Server(AuthorizationServer):
    def __init__(self):
        super().__init__(scopes_supported=SCOPES)
        self.register_token_generator("default", _generate)
        self.register_grant(CodeGrant, [PKCE(), OIDC(require_nonce=False)])
        self.register_grant(RefreshGrant)
        self.register_grant(TokenExchangeGrant)
        self.register_endpoint(Revocation)
        self.register_endpoint(EndSession)
        self.register_extension(Issuer())

    def query_client(self, client_id):
        return get_client(client_id)

    def save_token(self, token, request):
        _save_token(token, request)

    def create_oauth2_request(self, request):
        return request

    def create_json_request(self, request):
        raise NotImplementedError

    def handle_response(self, status, body, headers):
        return OAuthResponse(status, body, list(headers or []))

    def send_signal(self, name, *args, **kwargs):
        return None


server = Server()


def discovery() -> dict:
    """OIDC 发现文档，也是 OAuth 授权服务器元数据（RFC 8414）：两个地址返回同一份。"""
    api = settings.public_api_url
    return {
        "issuer": settings.issuer,
        "authorization_endpoint": f"{api}/oauth/authorize",
        "token_endpoint": f"{api}/oauth/token",
        "userinfo_endpoint": f"{api}/oauth/userinfo",
        "jwks_uri": f"{settings.issuer}/.well-known/jwks.json",
        "revocation_endpoint": f"{api}/oauth/revoke",
        # 不在内置清单里的 AI 工具（Cursor、WorkBuddy、Qoder 等）动态注册（RFC 7591）
        "registration_endpoint": f"{api}/oauth/register",
        "end_session_endpoint": f"{api}/oauth/logout",
        "scopes_supported": SCOPES,
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token", EXCHANGE_GRANT],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": [keys.ALG],
        "token_endpoint_auth_methods_supported": TOKEN_AUTH_METHODS,
        "revocation_endpoint_auth_methods_supported": TOKEN_AUTH_METHODS,
        "code_challenge_methods_supported": ["S256"],
        # AI 助手用元数据地址当 client id（MCP 授权规范推荐的注册方式），只认内置副本里的
        "client_id_metadata_document_supported": True,
        "claims_supported": ["iss", "sub", "aud", "exp", "iat", "auth_time", "nonce", "sid", "name", "picture",
                             "email", "email_verified", "is_admin"],
        "authorization_response_iss_parameter_supported": True,
        "prompt_values_supported": ["none", "login", "select_account"],
    }
