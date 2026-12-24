"""请求级依赖：客户端 IP、当前用户、管理员、调用方服务。"""

from __future__ import annotations

import hmac
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from config import settings
from database import get_db
from errors import ApiError, ErrorCode
from models import EmailBlacklist, User
from security import TokenExpired, TokenInvalid, decode_token, issued_before_password_change
from services import sessions
from services.catalog import CLIENTS, CONSOLE_AUDIENCE

_TRUSTED_PROXIES = {"127.0.0.1", "::1", "localhost"}


def client_ip(request: Request) -> str:
    """nginx 在本机反代时，从它加的头里取真实 IP；直连时用对端地址。"""
    peer = request.client.host if request.client else "unknown"
    if peer in _TRUSTED_PROXIES:
        real = request.headers.get("x-real-ip")
        if real:
            return real.strip()
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            # 最右一段是 nginx 自己追加的，客户端伪造不了
            return forwarded.split(",")[-1].strip()
    return peer


@dataclass
class RequestMeta:
    ip: str
    user_agent: str | None


def request_meta(request: Request) -> RequestMeta:
    ua = request.headers.get("user-agent")
    return RequestMeta(ip=client_ip(request), user_agent=ua[:500] if ua else None)


def service_caller(request: Request) -> str:
    """服务之间调用：X-Service-Key 对上哪个服务的密钥就是哪个服务。"""
    given = request.headers.get("x-service-key") or ""
    for name, key in settings.service_keys.items():
        if given and hmac.compare_digest(given.encode(), key.encode()):
            return name
    raise ApiError(ErrorCode.AUTH_INVALID_TOKEN, "服务密钥无效", 401)


def bearer_token(request: Request) -> str:
    header = request.headers.get("authorization") or ""
    if not header.startswith("Bearer "):
        raise ApiError(ErrorCode.AUTH_INVALID_TOKEN, "缺少或无效的 Authorization 头", 401)
    return header.split(" ", 1)[1].strip()


def token_payload(request: Request) -> dict:
    try:
        return decode_token(bearer_token(request))
    except (TokenExpired, TokenInvalid):
        raise ApiError(ErrorCode.AUTH_INVALID_TOKEN, "Token 无效或已过期", 401)


def _token_user(payload: dict, db: Session) -> User:
    user = db.get(User, payload["user_id"])
    if not user:
        raise ApiError(ErrorCode.AUTH_INVALID_TOKEN, "用户不存在", 401)
    if issued_before_password_change(payload, user):
        raise ApiError(ErrorCode.AUTH_INVALID_TOKEN, "密码已修改，请重新登录", 401)
    # 新令牌挂在某台设备的登录上：那台设备退出了，令牌在这里立即失效
    if payload.get("sid") and not sessions.is_active(db, payload["sid"]):
        raise ApiError(ErrorCode.AUTH_INVALID_TOKEN, "登录已失效，请重新登录", 401)
    return user


def require_console(payload: dict) -> None:
    """改账号、管理后台只收 LockAuth 控制台自己的令牌：发给其他服务的令牌被偷了也改不了账号。"""
    if not payload.get("legacy") and payload.get("aud") != CONSOLE_AUDIENCE:
        raise ApiError(ErrorCode.PERMISSION_DENIED, "这个令牌不能用于账号管理", 403)


def current_user(payload: dict = Depends(token_payload), db: Session = Depends(get_db)) -> User:
    """只读的个人信息（资料、头像、记录）：自家服务的令牌都可以。

    AI 助手的令牌不行：用户只同意了它访问某个服务，没同意它读 LockAuth 里的资料和登录记录。
    """
    if not payload.get("legacy") and payload.get("aud") != CONSOLE_AUDIENCE \
            and payload.get("client_id") not in CLIENTS:
        raise ApiError(ErrorCode.PERMISSION_DENIED, "这个令牌不能访问 LockAuth", 403)
    return _token_user(payload, db)


def active_user(payload: dict = Depends(token_payload), db: Session = Depends(get_db)) -> User:
    """需要账号仍可用的操作（改资料、改密码等）。"""
    require_console(payload)
    user = _token_user(payload, db)
    if not user.is_active:
        raise ApiError(ErrorCode.AUTH_ACCOUNT_DISABLED, "账号已被禁用", 403)
    if db.query(EmailBlacklist).filter_by(email=user.email).first():
        raise ApiError(ErrorCode.AUTH_EMAIL_BLACKLISTED, "该邮箱已被封禁", 403)
    return user


def admin_user(payload: dict = Depends(token_payload), db: Session = Depends(get_db)) -> User:
    require_console(payload)
    user = db.get(User, payload["user_id"])
    if not user or issued_before_password_change(payload, user) or             (payload.get("sid") and not sessions.is_active(db, payload["sid"])):
        raise ApiError(ErrorCode.AUTH_INVALID_TOKEN, "Token 无效或已过期", 401)
    if not user.is_admin or not user.is_active:
        raise ApiError(ErrorCode.PERMISSION_DENIED, "权限不足，需要管理员权限", 403)
    return user
