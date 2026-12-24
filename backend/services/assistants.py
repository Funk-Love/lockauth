"""私人 AI 助手（Claude、Codex、Cursor 等）经 LockAuth 授权访问各服务的 MCP。

按 MCP 授权规范（2026-07-28）：各服务的 MCP 是资源服务器，LockAuth 是授权服务器。

- 两种来路：
  1. 内置清单（Client ID Metadata Document）：助手的 client id 是一个 https 地址，地址上是它的元数据
     （名字、回调地址）。**LockAuth 不去取**：服务器在大陆，多数厂商会拒绝或跳走，所以只认随代码发布的副本
     （assistant_clients.json，来源 oauth.net 的清单）。名字可信。
  2. 动态注册（RFC 7591）：不在清单里的（Cursor、WorkBuddy、Qoder、DeepSeek Harness 等）自己来
     POST /api/oauth/register 领一个 client id。名字是它自报的，同意页标「未经核实」。
  管理员可以在后台逐个关掉。
- 一律要 PKCE（S256）。内置清单里的都是公开客户端；动态注册的可以要密钥（云端的工具）。
- 授权和换令牌都带 resource（RFC 8707，MCP 地址），按 catalog 里的对照表签出 aud=<服务 client id> 的令牌；
  一张令牌只对一个服务有效。
- 每个助手第一次访问某个服务要用户在同意页点同意（AssistantGrant）；之后不再问，断开后重新问。
- 续期令牌挂在同意记录上，不挂在浏览器会话上。
"""

from __future__ import annotations

import functools
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import hashlib
import hmac
import secrets

from sqlalchemy.orm import Session

from config import settings
from models import AssistantGrant, AssistantSwitch, RefreshToken, RegisteredClient
from services.catalog import CLIENTS, SERVICES

logger = logging.getLogger(__name__)

# 随代码发布的元数据副本
BUILTIN_FILE = Path(__file__).with_name("assistant_clients.json")
# 名字写进令牌和各服务的动态，截短
NAME_LIMIT = 50
# 动态注册：client id 前缀；回调地址最多几个、每个多长；注册后多久没人同意就作废
REGISTERED_PREFIX = "dcr-"
_MAX_REDIRECTS, _MAX_URI = 10, 500
REGISTRATION_TTL = timedelta(days=30)
REGISTER_AUTH_METHODS = ("none", "client_secret_basic", "client_secret_post")
# 同意记录的最近使用时间最多 5 分钟写一次库
_TOUCH_EVERY = timedelta(minutes=5)

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# 自定义协议的回调（RFC 8252 §7.1，如 cursor://）不能是这些
_BAD_SCHEMES = {"javascript", "data", "vbscript", "file", "about", "blob", "filesystem"}
_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class AssistantError(Exception):
    """元数据不合规：这个助手不收。error 是 RFC 7591 的错误码，动态注册时原样返回。"""

    def __init__(self, message: str, error: str = "invalid_client_metadata"):
        super().__init__(message)
        self.error = error


# ---------------------------------------------------------------- 资源地址（RFC 8707）

def normalize_resource(raw: str | None) -> str | None:
    """规范化 MCP 地址：协议和主机小写、去掉默认端口和末尾斜杠。不合规返回 None。

    http 只收本机回环（本机联调）；不收 query 和 fragment。
    """
    if not raw or len(raw) > 300:
        return None
    try:
        parts = urlsplit(raw.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host or parts.query or parts.fragment or parts.username or parts.password:
        return None
    if scheme == "http":
        if host not in _LOOPBACK:
            return None
    elif scheme != "https":
        return None
    default = 443 if scheme == "https" else 80
    netloc = f"[{host}]" if ":" in host else host
    if port and port != default:
        netloc = f"{netloc}:{port}"
    path = parts.path.rstrip("/")
    return urlunsplit((scheme, netloc, path, "", ""))


def resource_map() -> dict[str, str]:
    """MCP 地址到服务 client id 的对照：catalog 里登记的 + .env 的 MCP_RESOURCES（本机联调）。"""
    table: dict[str, str] = {}
    for service in SERVICES:
        for raw in service.get("mcp_resources") or []:
            url = normalize_resource(raw)
            if url:
                table[url] = service["client_id"]
    for item in settings.mcp_resources_extra:
        raw, _, client_id = item.rpartition("=")
        url = normalize_resource(raw)
        if url and client_id.strip() in CLIENTS:
            table[url] = client_id.strip()
    return table


def audience_for(resource: str | None) -> tuple[str, str] | None:
    """(规范化的 resource, 服务 client id)；不认识返回 None。"""
    url = normalize_resource(resource)
    if not url:
        return None
    client_id = resource_map().get(url)
    return (url, client_id) if client_id else None


# ---------------------------------------------------------------- 元数据（内置副本）

def looks_like_metadata_url(client_id: str | None) -> bool:
    return bool(client_id) and client_id.startswith("https://")


def metadata_host(client_id: str) -> str | None:
    """client id 必须是 https、默认端口、带路径、不带 query 和 fragment 的地址。"""
    if len(client_id) > 300:
        return None
    try:
        parts = urlsplit(client_id)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or port not in (None, 443) or parts.query or parts.fragment \
            or parts.username or parts.password or parts.path in ("", "/"):
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    return host if _HOST_RE.match(host) else None


@dataclass
class Metadata:
    client_id: str
    host: str
    name: str
    redirect_uris: list[str]
    grant_types: list[str] = field(default_factory=lambda: ["authorization_code"])
    # 内置清单里的为 True；动态注册的名字是自报的，为 False
    verified: bool = True
    auth_method: str = "none"
    secret_hash: str | None = None

    @property
    def wants_refresh(self) -> bool:
        return "refresh_token" in self.grant_types


def _redirect_ok(uri: str) -> bool:
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    scheme = parts.scheme.lower()
    if not scheme or parts.fragment or scheme in _BAD_SCHEMES:
        return False
    if scheme == "http":
        return (parts.hostname or "").lower() in _LOOPBACK
    if scheme == "https":
        return bool(parts.hostname)
    # 桌面客户端的自定义协议（RFC 8252 §7.1）；文档来自厂商自己的网站，照它登记的收
    return True


def parse(client_id: str, data: dict) -> Metadata:
    """校验一份元数据文档。不合规抛 AssistantError。"""
    host = metadata_host(client_id or "")
    if not host:
        raise AssistantError("client_id must be an https URL with a path")
    if not isinstance(data, dict) or data.get("client_id") != client_id:
        raise AssistantError("client_id in the document does not match its URL")
    name = data.get("client_name")
    if not isinstance(name, str) or not name.strip():
        raise AssistantError("client_name is required")
    uris = data.get("redirect_uris")
    if not isinstance(uris, list) or not uris or not all(isinstance(u, str) and _redirect_ok(u) for u in uris):
        raise AssistantError("redirect_uris are missing or invalid")
    # 只支持公开客户端（PKCE）。声明了别的方式、但也列了 none 的（如 ChatGPT 的 private_key_jwt），
    # 会按 LockAuth 公布的 token_endpoint_auth_methods_supported 选 none
    method = data.get("token_endpoint_auth_method") or "none"
    supported = data.get("token_endpoint_auth_methods_supported") or []
    if method != "none" and "none" not in supported:
        raise AssistantError(f"token_endpoint_auth_method {method!r} is not supported")
    response_types = data.get("response_types") or ["code"]
    if "code" not in response_types:
        raise AssistantError("response_types must include 'code'")
    grant_types = data.get("grant_types") or ["authorization_code"]
    if not isinstance(grant_types, list):
        raise AssistantError("grant_types must be a list")
    return Metadata(client_id=client_id, host=host, name=" ".join(name.split())[:NAME_LIMIT],
                    redirect_uris=list(uris), grant_types=[str(g) for g in grant_types])


@functools.cache
def builtin() -> dict[str, Metadata]:
    """内置的助手，按名字排序。不合规的跳过并记日志（测试里保证一个都不会跳过）。"""
    raw = json.loads(BUILTIN_FILE.read_text(encoding="utf-8"))
    table: dict[str, Metadata] = {}
    for doc in raw.get("clients") or []:
        client_id = doc.get("client_id") if isinstance(doc, dict) else None
        try:
            table[client_id] = parse(client_id, doc)
        except AssistantError as exc:
            logger.error("[assistants] 内置元数据不合规，跳过 %s：%s", client_id, exc)
    return dict(sorted(table.items(), key=lambda kv: kv[1].name.lower()))


def disabled(db: Session) -> set[str]:
    return {cid for (cid,) in db.query(AssistantSwitch.client_id).filter(AssistantSwitch.enabled.is_(False))}


def is_registered_id(client_id: str | None) -> bool:
    return bool(client_id) and client_id.startswith(REGISTERED_PREFIX)


def load(db: Session, client_id: str) -> Metadata | None:
    """认得、而且没被管理员关掉的助手；否则 None（按 invalid_client 处理）。"""
    if is_registered_id(client_id):
        return _load_registered(db, client_id)
    meta = builtin().get(client_id)
    if meta is None or client_id in disabled(db):
        return None
    return meta


# ---------------------------------------------------------------- 动态注册（RFC 7591）

def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def check_secret(meta: Metadata, secret: str | None) -> bool:
    return bool(meta.secret_hash and secret) and hmac.compare_digest(meta.secret_hash, _digest(str(secret)))


def _clean_registration(data) -> dict:
    """校验注册请求，返回要存的字段。不合规抛 AssistantError。"""
    if not isinstance(data, dict):
        raise AssistantError("The request body must be a JSON object.")
    uris = data.get("redirect_uris")
    if not isinstance(uris, list) or not uris or len(uris) > _MAX_REDIRECTS:
        raise AssistantError(f"redirect_uris must list 1 to {_MAX_REDIRECTS} URIs.", "invalid_redirect_uri")
    for uri in uris:
        # https 任意主机、http 只许本机回环、桌面应用的自定义协议（RFC 8252）
        if not isinstance(uri, str) or len(uri) > _MAX_URI or uri != uri.strip() or not _redirect_ok(uri):
            raise AssistantError(f"Redirect URI not allowed: {str(uri)[:100]!r}", "invalid_redirect_uri")
    method = data.get("token_endpoint_auth_method") or "none"
    if method not in REGISTER_AUTH_METHODS:
        raise AssistantError(f"token_endpoint_auth_method must be one of {', '.join(REGISTER_AUTH_METHODS)}.")
    grant_types = data.get("grant_types") or ["authorization_code"]
    if not isinstance(grant_types, list) or "authorization_code" not in grant_types:
        raise AssistantError("grant_types must include 'authorization_code'.")
    response_types = data.get("response_types") or ["code"]
    if not isinstance(response_types, list) or "code" not in response_types:
        raise AssistantError("response_types must include 'code'.")
    name = data.get("client_name")
    name = " ".join(name.split())[:NAME_LIMIT] if isinstance(name, str) else ""
    return {
        "client_name": name or "未命名应用",
        "redirect_uris": list(dict.fromkeys(uris)),
        # 只支持这两种，别的（如 jwt-bearer）忽略
        "grant_types": [g for g in ("authorization_code", "refresh_token") if g in grant_types],
        "auth_method": method,
    }


def register(db: Session, data, ip: str | None) -> dict:
    """登记一个客户端，返回 RFC 7591 的注册响应（要密钥的，密钥只在这里出现一次）。"""
    fields = _clean_registration(data)
    now = datetime.utcnow()
    client_id = REGISTERED_PREFIX + secrets.token_urlsafe(18)
    secret = secrets.token_urlsafe(32) if fields["auth_method"] != "none" else None
    db.add(RegisteredClient(
        client_id=client_id, client_name=fields["client_name"], redirect_uris=json.dumps(fields["redirect_uris"]),
        grant_types=json.dumps(fields["grant_types"]), auth_method=fields["auth_method"],
        secret_hash=_digest(secret) if secret else None, created_at=now, created_ip=ip,
    ))
    db.commit()
    logger.info("[assistants] 动态注册 %s：%s（%s，回调 %s）", client_id, fields["client_name"],
                fields["auth_method"], ", ".join(fields["redirect_uris"]))
    body = {
        "client_id": client_id,
        "client_id_issued_at": int(time.time()),
        "client_name": fields["client_name"],
        "redirect_uris": fields["redirect_uris"],
        "grant_types": fields["grant_types"],
        "response_types": ["code"],
        "token_endpoint_auth_method": fields["auth_method"],
    }
    if secret:
        body["client_secret"] = secret
        body["client_secret_expires_at"] = 0
    return body


def registered_meta(row: RegisteredClient) -> Metadata:
    uris = json.loads(row.redirect_uris)
    return Metadata(client_id=row.client_id, host=redirect_host(uris[0]), name=row.client_name, redirect_uris=uris,
                    grant_types=json.loads(row.grant_types), verified=False, auth_method=row.auth_method,
                    secret_hash=row.secret_hash)


def registration_expired(row: RegisteredClient, now: datetime | None = None) -> bool:
    return row.first_used_at is None and (now or datetime.utcnow()) - row.created_at > REGISTRATION_TTL


def _load_registered(db: Session, client_id: str) -> Metadata | None:
    row = db.get(RegisteredClient, client_id)
    if row is None or not row.enabled or registration_expired(row):
        return None
    return registered_meta(row)


def redirect_allowed(requested: str | None, registered: list[str]) -> bool:
    """逐字匹配；本机回环的 http 地址端口可以不同（RFC 8252 §7.3，Claude Code 等每次换端口）。"""
    if not requested:
        return False
    if requested in registered:
        return True
    try:
        want = urlsplit(requested)
        want.port  # noqa: B018  端口不合法时抛 ValueError
    except ValueError:
        return False
    if want.scheme != "http" or (want.hostname or "").lower() not in _LOOPBACK or want.fragment:
        return False
    for uri in registered:
        try:
            have = urlsplit(uri)
        except ValueError:
            continue
        if have.scheme == "http" and (have.hostname or "").lower() == (want.hostname or "").lower() \
                and have.path == want.path and have.query == want.query:
            return True
    return False


def redirect_host(uri: str) -> str:
    """同意页上显示"授权后回到哪里"：本机回环统一成 localhost，自定义协议显示协议名。"""
    try:
        parts = urlsplit(uri)
    except ValueError:
        return uri
    if parts.scheme in ("http", "https"):
        host = (parts.hostname or "").lower()
        return "localhost" if host in _LOOPBACK else host
    return f"{parts.scheme}://"


# ---------------------------------------------------------------- 同意记录

def active_grant(db: Session, user_id: int, client_id: str, audience: str) -> AssistantGrant | None:
    return db.query(AssistantGrant).filter_by(user_id=user_id, client_id=client_id, audience=audience,
                                              revoked_at=None).first()


def grant(db: Session, user_id: int, meta: Metadata, audience: str) -> AssistantGrant:
    """记下同意；已经同意过就沿用，并更新名字（厂商可能改名）。"""
    now = datetime.utcnow()
    if not meta.verified:
        row = db.get(RegisteredClient, meta.client_id)
        if row is not None and row.first_used_at is None:
            row.first_used_at = now  # 有人用了，不再作废
    entry = active_grant(db, user_id, meta.client_id, audience)
    if entry:
        entry.client_name, entry.client_host = meta.name, meta.host
    else:
        entry = AssistantGrant(user_id=user_id, client_id=meta.client_id, client_name=meta.name,
                               client_host=meta.host, audience=audience, created_at=now, last_used_at=now)
        db.add(entry)
    db.commit()
    return entry


def is_active(db: Session, grant_id: int | None) -> bool:
    entry = db.get(AssistantGrant, grant_id) if grant_id else None
    return bool(entry) and entry.revoked_at is None


def touch(db: Session, grant_id: int | None) -> None:
    entry = db.get(AssistantGrant, grant_id) if grant_id else None
    now = datetime.utcnow()
    if entry and now - entry.last_used_at >= _TOUCH_EVERY:
        entry.last_used_at = now
        db.commit()


def revoke(db: Session, entry: AssistantGrant) -> None:
    """断开：同意记录作废，它下面的续期令牌全部作废。已发出的访问令牌最多还能用 1 小时。"""
    now = datetime.utcnow()
    if entry.revoked_at is None:
        entry.revoked_at = now
    db.query(RefreshToken).filter(RefreshToken.grant_id == entry.id, RefreshToken.revoked_at.is_(None)) \
        .update({RefreshToken.revoked_at: now}, synchronize_session=False)
    db.commit()


def active_for_user(db: Session, user_id: int) -> list[AssistantGrant]:
    return db.query(AssistantGrant).filter_by(user_id=user_id, revoked_at=None) \
        .order_by(AssistantGrant.last_used_at.desc()).all()


def service_key(audience: str | None) -> str | None:
    conf = CLIENTS.get(audience or "")
    return conf["key"] if conf else None
