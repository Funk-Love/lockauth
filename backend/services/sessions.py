"""这台设备上的 LockAuth 登录（会话），以及挂在它下面的续期令牌的作废。

cookie：生产环境叫 __Host-lockauth_session（Secure、Path=/、不带 Domain，只发给 auth.funk-and.love），
httpOnly、SameSite=Lax。值是 "{会话 id}.{随机串}"，库里只存随机串的哈希。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from fastapi import Request, Response
from sqlalchemy.orm import Session

from config import settings
from errors import ErrorCode
from models import EmailBlacklist, LoginSession, RefreshToken, User

# last_seen_at 最多每 5 分钟写一次库
_TOUCH_EVERY = timedelta(minutes=5)


def cookie_name() -> str:
    return "__Host-lockauth_session" if settings.cookie_secure else "lockauth_session"


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def account_problem(db: Session, user: User | None) -> tuple[str, str] | None:
    """账号还能不能用。返回 (错误码, 提示) 或 None。"""
    if user is None:
        return ErrorCode.AUTH_INVALID_TOKEN, "用户不存在"
    if not user.is_active:
        return ErrorCode.AUTH_ACCOUNT_DISABLED, "账号已被禁用"
    if db.query(EmailBlacklist.id).filter_by(email=user.email).first():
        return ErrorCode.AUTH_EMAIL_BLACKLISTED, "该邮箱已被封禁"
    return None


def create(db: Session, user: User, meta, auth_time: datetime | None = None) -> tuple[LoginSession, str]:
    now = datetime.utcnow()
    secret = secrets.token_urlsafe(32)
    entry = LoginSession(
        id=secrets.token_hex(16),
        user_id=user.id,
        secret_hash=digest(secret),
        created_at=now,
        auth_time=auth_time or now,
        last_seen_at=now,
        expires_at=now + settings.session_absolute,
        ip_address=meta.ip[:45] if meta else None,
        user_agent=meta.user_agent if meta else None,
    )
    db.add(entry)
    db.commit()
    return entry, f"{entry.id}.{secret}"


def _alive(entry: LoginSession | None, now: datetime) -> bool:
    return bool(entry) and entry.revoked_at is None and now < entry.expires_at \
        and now < entry.last_seen_at + settings.session_idle


def is_active(db: Session, sid: str | None) -> bool:
    if not sid:
        return False
    return _alive(db.get(LoginSession, sid), datetime.utcnow())


def read(db: Session, request: Request, meta=None) -> LoginSession | None:
    """从 cookie 取当前会话；无效、过期、账号不可用都返回 None。顺手续上空闲时间。"""
    raw = request.cookies.get(cookie_name()) or ""
    sid, _, secret = raw.partition(".")
    if not sid or not secret:
        return None
    entry = db.get(LoginSession, sid)
    now = datetime.utcnow()
    if not _alive(entry, now) or not hmac.compare_digest(entry.secret_hash, digest(secret)):
        return None
    if account_problem(db, db.get(User, entry.user_id)):
        return None
    if now - entry.last_seen_at >= _TOUCH_EVERY:
        entry.last_seen_at = now
        if meta:
            entry.ip_address = meta.ip[:45]
            entry.user_agent = meta.user_agent
        db.commit()
    return entry


def set_cookie(response: Response, value: str) -> None:
    response.set_cookie(cookie_name(), value, max_age=int(settings.session_absolute.total_seconds()),
                        path="/", secure=settings.cookie_secure, httponly=True, samesite="lax")


def clear_cookie(response: Response) -> None:
    response.delete_cookie(cookie_name(), path="/", secure=settings.cookie_secure, httponly=True, samesite="lax")


# ---------------------------------------------------------------- 作废

def revoke_family(db: Session, family_id: str) -> None:
    now = datetime.utcnow()
    db.query(RefreshToken).filter(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None)) \
        .update({RefreshToken.revoked_at: now}, synchronize_session=False)
    db.commit()


def revoke(db: Session, entry: LoginSession) -> None:
    """退出这台设备：会话和挂在它下面的续期令牌一起作废。"""
    now = datetime.utcnow()
    if entry.revoked_at is None:
        entry.revoked_at = now
    db.query(RefreshToken).filter(RefreshToken.session_id == entry.id, RefreshToken.revoked_at.is_(None)) \
        .update({RefreshToken.revoked_at: now}, synchronize_session=False)
    db.commit()


def revoke_user(db: Session, user_id: int, keep_session: str | None = None) -> None:
    """改密码、重置密码、停用、封禁：其他设备的会话和这个人所有的续期令牌全部作废。"""
    now = datetime.utcnow()
    query = db.query(LoginSession).filter(LoginSession.user_id == user_id, LoginSession.revoked_at.is_(None))
    if keep_session:
        query = query.filter(LoginSession.id != keep_session)
    query.update({LoginSession.revoked_at: now}, synchronize_session=False)
    db.query(RefreshToken).filter(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)) \
        .update({RefreshToken.revoked_at: now}, synchronize_session=False)
    db.commit()


def active_for_user(db: Session, user_id: int) -> list[LoginSession]:
    now = datetime.utcnow()
    rows = db.query(LoginSession).filter(LoginSession.user_id == user_id, LoginSession.revoked_at.is_(None),
                                         LoginSession.expires_at > now) \
        .order_by(LoginSession.last_seen_at.desc()).all()
    return [r for r in rows if _alive(r, now)]
