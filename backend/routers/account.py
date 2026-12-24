"""/api/auth/me/*：个人中心自助（新接口）。"""

from __future__ import annotations

from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import get_db
from deps import RequestMeta, active_user, current_user, request_meta, token_payload
from errors import ApiError, ErrorCode, invalid
from models import AssistantGrant, AuthLog, LoginSession, RefreshToken, User, UserBadge
from ratelimit import enforce, limiter
from schemas import AvatarConfirmBody, AvatarUploadBody, BadgeClaimBody, ChangePasswordBody, UpdateProfileBody
from security import check_password, hash_password
from services import assistants, audit, avatar, badges, sessions
from services.catalog import CLIENTS
from validation import check_password as check_password_rules, clean_name, is_zju, require

router = APIRouter(prefix="/api/auth/me", tags=["account"])


@router.patch("")
def update_profile(body: UpdateProfileBody, user: User = Depends(active_user), db: Session = Depends(get_db),
                   meta: RequestMeta = Depends(request_meta)):
    name = clean_name(body.name)
    if name != user.name:
        old = user.name
        user.name = name
        db.commit()
        audit.record(db, "update_profile", meta, user=user, detail={"name": {"from": old, "to": name}})
    return {"success": True, "message": "已保存", "user": user.to_dict()}


# 头像：浏览器直传到 OSS。先要签名地址，传完再确认
@router.post("/avatar/upload-url")
def avatar_upload_url(body: AvatarUploadBody, user: User = Depends(active_user)):
    enforce(f"avatar:{user.id}", 20, 3600, "操作太频繁，请稍后再试")
    problem = avatar.upload_problem(body.content_type, body.size)
    if problem:
        raise invalid(*problem)
    return {"success": True, **avatar.upload_url(user.id, body.content_type)}


@router.post("/avatar")
def avatar_confirm(body: AvatarConfirmBody, user: User = Depends(active_user), db: Session = Depends(get_db),
                   meta: RequestMeta = Depends(request_meta)):
    key = require(body.key, "key")
    problem = avatar.key_problem(user.id, key)
    if problem:
        raise invalid(problem, "key")
    old = user.avatar_key
    user.avatar_key = key
    db.commit()
    if old != key:
        avatar.remove(old)
    audit.record(db, "update_profile", meta, user=user, detail={"avatar": "updated"})
    return {"success": True, "message": "头像已更新", "user": user.to_dict()}


@router.delete("/avatar")
def avatar_delete(user: User = Depends(active_user), db: Session = Depends(get_db),
                  meta: RequestMeta = Depends(request_meta)):
    old = user.avatar_key
    if old:
        user.avatar_key = None
        db.commit()
        avatar.remove(old)
        audit.record(db, "update_profile", meta, user=user, detail={"avatar": "removed"})
    return {"success": True, "message": "头像已移除", "user": user.to_dict()}


@router.post("/password")
def change_password(body: ChangePasswordBody, user: User = Depends(active_user), db: Session = Depends(get_db),
                    payload: dict = Depends(token_payload), meta: RequestMeta = Depends(request_meta)):
    enforce(f"change-password:{user.id}", 6, 600, "尝试次数过多，请稍后再试")
    current = require(body.current_password, "current_password")
    new = require(body.new_password, "new_password")
    if not check_password(current, user.password_hash):
        audit.record(db, "change_password", meta, user=user, success=False,
                     error_code=ErrorCode.AUTH_INVALID_CREDENTIALS, error_message="当前密码不正确")
        raise ApiError(ErrorCode.AUTH_INVALID_CREDENTIALS, "当前密码不正确", 400, {"field": "current_password"})
    check_password_rules(new, "new_password")
    if new == current:
        raise invalid("新密码不能与当前密码相同", "new_password")
    user.password_hash = hash_password(new)
    # 精确到秒：这一秒之前签发的令牌全部作废；其他设备的登录和所有续期令牌一起作废，这台设备保留
    user.password_changed_at = datetime.utcnow().replace(microsecond=0)
    db.commit()
    current = payload.get("sid")
    sessions.revoke_user(db, user.id, keep_session=current)
    limiter.reset(f"login-fail:{user.email}")
    audit.record(db, "change_password", meta, user=user)
    data = {"success": True, "message": "密码已更新，其他设备需要重新登录", "user": user.to_dict()}
    session = db.get(LoginSession, current) if current else None
    if session:
        from routers.auth import console_token

        data["token"], data["expires_in"] = console_token(user, session)
    return data


# ---------------------------------------------------------------- 已登录的设备

def _device(entry: LoginSession, current: str | None, services: dict[str, set[str]]) -> dict:
    return {
        "id": entry.id,
        "current": entry.id == current,
        "created_at": entry.created_at.isoformat(),
        "last_seen_at": entry.last_seen_at.isoformat(),
        "ip_address": entry.ip_address,
        "user_agent": entry.user_agent,
        # 在这台设备上授权过、现在仍有效的服务
        "services": sorted(CLIENTS[c]["key"] for c in services.get(entry.id, set()) if c in CLIENTS),
    }


@router.get("/sessions")
def list_sessions(user: User = Depends(active_user), payload: dict = Depends(token_payload),
                  db: Session = Depends(get_db)):
    rows = sessions.active_for_user(db, user.id)
    now = datetime.utcnow()
    services: dict[str, set[str]] = {}
    for sid, client in db.query(RefreshToken.session_id, RefreshToken.client_id).filter(
            RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None), RefreshToken.used_at.is_(None),
            RefreshToken.expires_at > now, RefreshToken.session_id.isnot(None)).distinct():
        services.setdefault(sid, set()).add(client)
    current = payload.get("sid")
    rows.sort(key=lambda r: (r.id != current, -r.last_seen_at.timestamp()))
    return {"success": True, "sessions": [_device(r, current, services) for r in rows]}


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: str, user: User = Depends(active_user), payload: dict = Depends(token_payload),
                   db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    entry = db.get(LoginSession, session_id)
    if not entry or entry.user_id != user.id or entry.revoked_at:
        raise invalid("这台设备已经退出了")
    if entry.id == payload.get("sid"):
        raise invalid("要退出当前设备，请使用退出登录")
    sessions.revoke(db, entry)
    audit.record(db, "revoke_session", meta, user=user, detail={"device": (entry.user_agent or "")[:200]})
    return {"success": True, "message": "已退出这台设备"}


# ---------------------------------------------------------------- 已连接的 AI 助手

@router.get("/assistants")
def list_assistants(user: User = Depends(active_user), db: Session = Depends(get_db)):
    items = []
    for entry in assistants.active_for_user(db, user.id):
        service = CLIENTS.get(entry.audience)
        items.append({
            "id": entry.id,
            "name": entry.client_name,
            "host": entry.client_host,
            # 动态注册的名字是自报的
            "verified": not assistants.is_registered_id(entry.client_id),
            "service": service["key"] if service else entry.audience,
            "created_at": entry.created_at.isoformat(),
            "last_used_at": entry.last_used_at.isoformat(),
        })
    return {"success": True, "assistants": items}


@router.delete("/assistants/{grant_id}")
def disconnect_assistant(grant_id: int, user: User = Depends(active_user), db: Session = Depends(get_db),
                         meta: RequestMeta = Depends(request_meta)):
    entry = db.get(AssistantGrant, grant_id)
    if not entry or entry.user_id != user.id or entry.revoked_at:
        raise invalid("这个助手已经断开了")
    assistants.revoke(db, entry)
    audit.record(db, "assistant_disconnect", meta, user=user, service=assistants.service_key(entry.audience),
                 detail={"assistant": entry.client_name, "client_id": entry.client_id})
    return {"success": True, "message": "已断开"}


@router.post("/sessions/revoke-others")
def revoke_other_sessions(user: User = Depends(active_user), payload: dict = Depends(token_payload),
                          db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    current = payload.get("sid")
    for entry in sessions.active_for_user(db, user.id):
        if entry.id != current:
            sessions.revoke(db, entry)
    audit.record(db, "revoke_session", meta, user=user, detail={"others": True})
    return {"success": True, "message": "已退出其他设备"}


@router.get("/activity")
def activity(limit: int = Query(default=30, ge=1, le=100), user: User = Depends(current_user),
             db: Session = Depends(get_db)):
    logs = (
        db.query(AuthLog)
        .filter(AuthLog.user_id == user.id, AuthLog.action.in_(audit.USER_ACTIONS))
        .order_by(AuthLog.created_at.desc(), AuthLog.id.desc())
        .limit(limit)
        .all()
    )
    last_seen = dict(
        db.query(AuthLog.service, sa.func.max(AuthLog.created_at))
        .filter(AuthLog.user_id == user.id, AuthLog.success.is_(True), AuthLog.service.isnot(None))
        .group_by(AuthLog.service)
        .all()
    )
    since = datetime.utcnow() - timedelta(days=30)
    logins_30d = (
        db.query(sa.func.count(AuthLog.id))
        .filter(AuthLog.user_id == user.id, AuthLog.success.is_(True),
                AuthLog.action.in_(("login", "sso_authorize")), AuthLog.created_at >= since)
        .scalar()
    )
    return {
        "success": True,
        "logs": [_public_log(entry) for entry in logs],
        "services": {k: v.isoformat() for k, v in last_seen.items() if v},
        "stats": {
            "logins_30d": logins_30d or 0,
            "member_days": max(1, (datetime.utcnow() - user.created_at).days + 1),
            "is_alumni": not is_zju(user.email),
        },
    }


# 纪念徽章：一人一枚，领取码只能用一次，收回的不再显示

def _serial(db: Session, entry: UserBadge) -> int:
    """第几位领到这枚徽章（不算被收回的）。"""
    return db.query(sa.func.count(UserBadge.id)).filter(
        UserBadge.badge == entry.badge, UserBadge.revoked_at.is_(None), UserBadge.id <= entry.id).scalar() or 1


@router.get("/badges")
def my_badges(user: User = Depends(current_user), db: Session = Depends(get_db)):
    entries = (
        db.query(UserBadge).filter(UserBadge.user_id == user.id, UserBadge.revoked_at.is_(None))
        .order_by(UserBadge.claimed_at.desc()).all()
    )
    return {"success": True, "badges": [badges.public(e, _serial(db, e)) for e in entries]}


@router.post("/badges/claim")
def claim_badge(body: BadgeClaimBody, user: User = Depends(active_user), db: Session = Depends(get_db),
                meta: RequestMeta = Depends(request_meta)):
    enforce(f"badge-claim:{user.id}", 10, 600, "尝试次数过多，请稍后再试")
    code = require(body.code, "code")
    if badges.closed(code):
        raise ApiError(ErrorCode.NOT_FOUND, "徽章暂未开放领取", 404)
    claim = badges.parse(code)
    if not claim:
        audit.record(db, "claim_badge", meta, user=user, success=False,
                     error_code=ErrorCode.VALIDATION_ERROR, error_message="领取码无效")
        raise invalid("这个领取码对不上", "code")

    mine = db.query(UserBadge).filter_by(user_id=user.id, badge=claim.badge).first()
    if mine and mine.revoked_at:
        raise ApiError(ErrorCode.PERMISSION_DENIED, "这枚徽章已被收回", 403)
    if mine:
        return {"success": True, "new": False, "message": "这枚徽章已经是你的了",
                "badge": badges.public(mine, _serial(db, mine))}
    if db.query(UserBadge.id).filter_by(badge=claim.badge, ref=claim.ref).first():
        raise invalid("这个领取码已经被领过了", "code")

    entry = UserBadge(user_id=user.id, badge=claim.badge, ref=claim.ref, earned_at=claim.earned_at,
                      claimed_at=datetime.utcnow())
    db.add(entry)
    try:
        db.commit()
    except IntegrityError:
        # 同一时刻有人用同一个码，或本人连点了两下
        db.rollback()
        mine = db.query(UserBadge).filter_by(user_id=user.id, badge=claim.badge).first()
        if mine and not mine.revoked_at:
            return {"success": True, "new": False, "message": "这枚徽章已经是你的了",
                    "badge": badges.public(mine, _serial(db, mine))}
        raise invalid("这个领取码已经被领过了", "code")
    audit.record(db, "claim_badge", meta, user=user, detail={"badge": claim.badge})
    return {"success": True, "new": True, "message": "徽章已收下", "badge": badges.public(entry, _serial(db, entry))}


def _public_log(entry: AuthLog) -> dict:
    data = entry.to_dict()
    detail = data.get("detail") or {}
    # 给本人看的记录不需要这些；AI 助手的记录留下助手名字
    for key in ("user_id", "email", "detail"):
        data.pop(key, None)
    if isinstance(detail, dict) and isinstance(detail.get("assistant"), str):
        data["detail"] = {"assistant": detail["assistant"]}
    return data
