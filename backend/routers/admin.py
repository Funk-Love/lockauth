"""/api/admin：用户、黑白名单（与旧版兼容），以及概览数据、审计日志、管理员授权、回跳地址（新）。"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from config import settings
from database import get_db
from deps import RequestMeta, admin_user, request_meta
from errors import ApiError, ErrorCode, invalid
from models import (
    AssistantGrant,
    AssistantSwitch,
    AuthLog,
    EmailBlacklist,
    EmailWhitelist,
    RedirectRule,
    RegisteredClient,
    User,
    UserBadge,
)
from ratelimit import enforce
from schemas import (
    AssistantSwitchBody,
    AvatarConfirmBody,
    AvatarUploadBody,
    BlacklistBody,
    RedirectRuleBody,
    RedirectRuleUpdateBody,
    UpdateProfileBody,
    UserRoleBody,
    UserStatusBody,
    WhitelistBody,
    WhitelistUpdateBody,
)
from services import assistants, audit, avatar, badges, sessions
from services.redirects import clean_rule, parse_rule
from validation import ZJU_DOMAIN, check_email_format, clean_name, normalize_email, require

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _page_args(page: int, per_page: int) -> tuple[int, int]:
    return max(page, 1), per_page if 1 <= per_page <= 100 else 20


def _paginate(query, page: int, per_page: int) -> tuple[list, dict]:
    total = query.order_by(None).count()
    items = query.offset((page - 1) * per_page).limit(per_page).all()
    return items, {"page": page, "per_page": per_page, "total": total, "pages": math.ceil(total / per_page) if total else 0}


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# ---------------------------------------------------------------- 用户

@router.get("/users")
def list_users(page: int = 1, per_page: int = 20, search: str = "", status: str = "",
               admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    page, per_page = _page_args(page, per_page)
    query = db.query(User)
    search = search.strip()
    if search:
        pattern = _like(search)
        query = query.filter(sa.or_(User.email.like(pattern, escape="\\"), User.name.like(pattern, escape="\\")))
    if status == "active":
        query = query.filter(User.is_active.is_(True))
    elif status == "disabled":
        query = query.filter(User.is_active.is_(False))
    elif status == "admin":
        query = query.filter(User.is_admin.is_(True))
    elif status == "alumni":
        query = query.filter(~User.email.like(f"%{ZJU_DOMAIN}"))
    elif status == "dormant":
        query = query.filter(User.last_login.is_(None))
    users, pagination = _paginate(query.order_by(User.created_at.desc()), page, per_page)
    return {"success": True, "users": [u.to_dict() for u in users], "pagination": pagination}


@router.put("/users/{user_id}/status")
def set_user_status(user_id: int, body: UserStatusBody, admin: User = Depends(admin_user),
                    db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    if body.is_active is None:
        raise invalid("请提供 is_active 字段", "is_active")
    user = db.get(User, user_id)
    if not user:
        raise invalid("用户不存在")
    if user.id == admin.id and not body.is_active:
        raise invalid("不能禁用自己的账号")
    if user.is_active != body.is_active:
        user.is_active = body.is_active
        db.commit()
        if not user.is_active:
            sessions.revoke_user(db, user.id)
        audit.record(db, "admin.enable_user" if body.is_active else "admin.disable_user", meta, user=admin,
                     detail={"target": user.brief()})
    return {"success": True, "message": "用户状态已更新", "user": user.to_dict()}


@router.put("/users/{user_id}/role")
def set_user_role(user_id: int, body: UserRoleBody, admin: User = Depends(admin_user),
                  db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    if body.is_admin is None:
        raise invalid("请提供 is_admin 字段", "is_admin")
    user = db.get(User, user_id)
    if not user:
        raise invalid("用户不存在")
    if user.id == admin.id:
        raise invalid("不能修改自己的管理员身份")
    if user.is_admin != body.is_admin:
        user.is_admin = body.is_admin
        db.commit()
        audit.record(db, "admin.grant_admin" if body.is_admin else "admin.revoke_admin", meta, user=admin,
                     detail={"target": user.brief()})
    return {"success": True, "message": "管理员身份已更新", "user": user.to_dict()}


# ---------------------------------------------------------------- 成员的名字和头像（管理员代改）

def _target(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if not user:
        raise ApiError(ErrorCode.NOT_FOUND, "用户不存在", 404)
    return user


@router.patch("/users/{user_id}")
def update_user_profile(user_id: int, body: UpdateProfileBody, admin: User = Depends(admin_user),
                        db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    """改名字，规则和本人改的一样。"""
    user = _target(db, user_id)
    name = clean_name(body.name)
    if name != user.name:
        old = user.name
        user.name = name
        db.commit()
        audit.record(db, "admin.update_profile", meta, user=admin,
                     detail={"target": user.brief(), "name": {"from": old, "to": name}})
    return {"success": True, "message": "已保存", "user": user.to_dict()}


@router.post("/users/{user_id}/avatar/upload-url")
def user_avatar_upload_url(user_id: int, body: AvatarUploadBody, admin: User = Depends(admin_user),
                           db: Session = Depends(get_db)):
    """头像和本人换的一样是浏览器直传：先要签名地址（放在这个成员的目录下），传完再确认。"""
    user = _target(db, user_id)
    enforce(f"admin-avatar:{admin.id}", 60, 3600, "操作太频繁，请稍后再试")
    problem = avatar.upload_problem(body.content_type, body.size)
    if problem:
        raise invalid(*problem)
    return {"success": True, **avatar.upload_url(user.id, body.content_type)}


@router.post("/users/{user_id}/avatar")
def user_avatar_confirm(user_id: int, body: AvatarConfirmBody, admin: User = Depends(admin_user),
                        db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    user = _target(db, user_id)
    key = require(body.key, "key")
    problem = avatar.key_problem(user.id, key)
    if problem:
        raise invalid(problem, "key")
    old = user.avatar_key
    user.avatar_key = key
    db.commit()
    if old != key:
        avatar.remove(old)
    audit.record(db, "admin.update_profile", meta, user=admin, detail={"target": user.brief(), "avatar": "updated"})
    return {"success": True, "message": "头像已更新", "user": user.to_dict()}


@router.delete("/users/{user_id}/avatar")
def user_avatar_delete(user_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db),
                       meta: RequestMeta = Depends(request_meta)):
    user = _target(db, user_id)
    old = user.avatar_key
    if old:
        user.avatar_key = None
        db.commit()
        avatar.remove(old)
        audit.record(db, "admin.update_profile", meta, user=admin, detail={"target": user.brief(), "avatar": "removed"})
    return {"success": True, "message": "头像已移除", "user": user.to_dict()}


# ---------------------------------------------------------------- 黑名单

@router.get("/blacklist")
def list_blacklist(page: int = 1, per_page: int = 20, admin: User = Depends(admin_user),
                   db: Session = Depends(get_db)):
    page, per_page = _page_args(page, per_page)
    entries, pagination = _paginate(db.query(EmailBlacklist).order_by(EmailBlacklist.blocked_at.desc()), page, per_page)
    people = {u.id: u for u in db.query(User).filter(User.id.in_({e.blocked_by for e in entries}))}
    items = []
    for entry in entries:
        data = entry.to_dict()
        blocker = people.get(entry.blocked_by)
        data["blocker"] = blocker.brief() if blocker else None
        items.append(data)
    return {"success": True, "blacklist": items, "pagination": pagination}


@router.post("/blacklist", status_code=201)
def add_blacklist(body: BlacklistBody, admin: User = Depends(admin_user), db: Session = Depends(get_db),
                  meta: RequestMeta = Depends(request_meta)):
    email = normalize_email(body.email)
    check_email_format(email)
    if email == admin.email:
        raise invalid("不能封禁自己的邮箱", "email")
    if db.query(EmailBlacklist).filter_by(email=email).first():
        raise invalid("该邮箱已在黑名单中", "email")
    reason = (body.reason or "").strip()[:500]
    entry = EmailBlacklist(email=email, reason=reason, blocked_by=admin.id, blocked_at=datetime.utcnow())
    db.add(entry)
    db.commit()
    blocked = db.query(User).filter_by(email=email).first()
    if blocked:
        sessions.revoke_user(db, blocked.id)
    audit.record(db, "admin.blacklist_add", meta, user=admin, detail={"email": email, "reason": reason or None})
    return JSONResponse({"success": True, "message": "邮箱已添加到黑名单", "blacklist": entry.to_dict()}, status_code=201)


@router.delete("/blacklist/{email:path}")
def remove_blacklist(email: str, admin: User = Depends(admin_user), db: Session = Depends(get_db),
                     meta: RequestMeta = Depends(request_meta)):
    email = email.strip().lower()
    entry = db.query(EmailBlacklist).filter_by(email=email).first()
    if not entry:
        raise invalid("该邮箱不在黑名单中")
    db.delete(entry)
    db.commit()
    audit.record(db, "admin.blacklist_remove", meta, user=admin, detail={"email": email})
    return {"success": True, "message": "邮箱已从黑名单移除"}


# ---------------------------------------------------------------- 校友白名单

def _whitelist_item(entry: EmailWhitelist, people: dict[int, User], registered: set[str]) -> dict:
    data = entry.to_dict()
    adder = people.get(entry.added_by)
    data["adder"] = adder.brief() if adder else None
    data["registered"] = entry.email in registered
    return data


@router.get("/whitelist")
def list_whitelist(page: int = 1, per_page: int = 20, search: str = "", admin: User = Depends(admin_user),
                   db: Session = Depends(get_db)):
    page, per_page = _page_args(page, per_page)
    query = db.query(EmailWhitelist)
    search = search.strip()
    if search:
        pattern = _like(search)
        query = query.filter(sa.or_(EmailWhitelist.email.like(pattern, escape="\\"),
                                    EmailWhitelist.name.like(pattern, escape="\\")))
    entries, pagination = _paginate(query.order_by(EmailWhitelist.added_at.desc()), page, per_page)
    people = {u.id: u for u in db.query(User).filter(User.id.in_({e.added_by for e in entries}))}
    registered = {row.email for row in db.query(User.email).filter(User.email.in_([e.email for e in entries]))}
    return {"success": True, "whitelist": [_whitelist_item(e, people, registered) for e in entries],
            "pagination": pagination}


@router.post("/whitelist", status_code=201)
def add_whitelist(body: WhitelistBody, admin: User = Depends(admin_user), db: Session = Depends(get_db),
                  meta: RequestMeta = Depends(request_meta)):
    email = normalize_email(body.email)
    check_email_format(email)
    if email.endswith(ZJU_DOMAIN):
        raise invalid("浙大邮箱不需要加白名单", "email")
    if db.query(EmailWhitelist).filter_by(email=email).first():
        raise invalid("该邮箱已在白名单中", "email")
    entry = EmailWhitelist(email=email, name=(body.name or "").strip()[:100] or None,
                           note=(body.note or "").strip()[:500] or None, added_by=admin.id, added_at=datetime.utcnow())
    db.add(entry)
    db.commit()
    audit.record(db, "admin.whitelist_add", meta, user=admin, detail={"email": email, "name": entry.name})
    return JSONResponse({"success": True, "message": "邮箱已添加到白名单", "whitelist": entry.to_dict()}, status_code=201)


@router.put("/whitelist/{whitelist_id}")
def update_whitelist(whitelist_id: int, body: WhitelistUpdateBody, admin: User = Depends(admin_user),
                     db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    entry = db.get(EmailWhitelist, whitelist_id)
    if not entry:
        raise invalid("白名单记录不存在")
    fields = body.model_dump(exclude_unset=True)
    if "name" in fields:
        entry.name = (fields["name"] or "").strip()[:100] or None
    if "note" in fields:
        entry.note = (fields["note"] or "").strip()[:500] or None
    db.commit()
    audit.record(db, "admin.whitelist_update", meta, user=admin, detail={"email": entry.email})
    return {"success": True, "message": "白名单已更新", "whitelist": entry.to_dict()}


@router.delete("/whitelist/{whitelist_id}")
def remove_whitelist(whitelist_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db),
                     meta: RequestMeta = Depends(request_meta)):
    entry = db.get(EmailWhitelist, whitelist_id)
    if not entry:
        raise invalid("白名单记录不存在")
    email = entry.email
    db.delete(entry)
    db.commit()
    audit.record(db, "admin.whitelist_remove", meta, user=admin, detail={"email": email})
    return {"success": True, "message": "邮箱已从白名单移除"}


# ---------------------------------------------------------------- 回跳地址（新）

def _builtin_rules() -> list[str]:
    return [str(r) for r in map(parse_rule, settings.allowed_redirect_uris) if r]


@router.get("/redirects")
def list_redirects(admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    rules = db.query(RedirectRule).order_by(RedirectRule.added_at.desc(), RedirectRule.id.desc()).all()
    people = {u.id: u for u in db.query(User).filter(User.id.in_({r.added_by for r in rules}))}
    items = []
    for rule in rules:
        data = rule.to_dict()
        adder = people.get(rule.added_by)
        data["adder"] = adder.brief() if adder else None
        items.append(data)
    return {"success": True, "builtin": _builtin_rules(), "rules": items}


@router.post("/redirects", status_code=201)
def add_redirect(body: RedirectRuleBody, admin: User = Depends(admin_user), db: Session = Depends(get_db),
                 meta: RequestMeta = Depends(request_meta)):
    rule, error = clean_rule(body.pattern)
    if error:
        raise invalid(error, "pattern")
    pattern = str(rule)
    if pattern in _builtin_rules():
        raise invalid("这是内置地址，已经生效", "pattern")
    if db.query(RedirectRule).filter_by(pattern=pattern).first():
        raise invalid("这个地址已经在列表里", "pattern")
    now = datetime.utcnow()
    entry = RedirectRule(pattern=pattern, note=(body.note or "").strip()[:200] or None,
                         enabled=body.enabled is not False, added_by=admin.id, added_at=now, updated_at=now)
    db.add(entry)
    db.commit()
    audit.record(db, "admin.redirect_add", meta, user=admin,
                 detail={"pattern": pattern, "enabled": entry.enabled})
    return JSONResponse({"success": True, "message": "已添加", "rule": entry.to_dict()}, status_code=201)


@router.put("/redirects/{rule_id}")
def update_redirect(rule_id: int, body: RedirectRuleUpdateBody, admin: User = Depends(admin_user),
                    db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    entry = db.get(RedirectRule, rule_id)
    if not entry:
        raise invalid("规则不存在")
    fields = body.model_dump(exclude_unset=True)
    action = None
    if "note" in fields:
        entry.note = (fields["note"] or "").strip()[:200] or None
        action = "admin.redirect_update"
    if fields.get("enabled") is not None and fields["enabled"] != entry.enabled:
        entry.enabled = fields["enabled"]
        action = "admin.redirect_enable" if entry.enabled else "admin.redirect_disable"
    if action:
        entry.updated_at = datetime.utcnow()
        db.commit()
        audit.record(db, action, meta, user=admin, detail={"pattern": entry.pattern})
    return {"success": True, "message": "已更新", "rule": entry.to_dict()}


@router.delete("/redirects/{rule_id}")
def remove_redirect(rule_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db),
                    meta: RequestMeta = Depends(request_meta)):
    entry = db.get(RedirectRule, rule_id)
    if not entry:
        raise invalid("规则不存在")
    pattern = entry.pattern
    db.delete(entry)
    db.commit()
    audit.record(db, "admin.redirect_remove", meta, user=admin, detail={"pattern": pattern})
    return {"success": True, "message": "已删除"}


# ---------------------------------------------------------------- AI 助手（内置清单的开关）

@router.get("/assistants")
def list_assistants(admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    """内置的 AI 助手（services/assistant_clients.json）和动态注册的、开没开、现在连着多少人次。
    动态注册的只列有人用过的和 30 天内注册的（过期没人用的不列）。"""
    off = assistants.disabled(db)
    counts = defaultdict(int)
    for (client_id,) in db.query(AssistantGrant.client_id).filter(AssistantGrant.revoked_at.is_(None)):
        counts[client_id] += 1
    items = [{"client_id": m.client_id, "name": m.name, "host": m.host, "enabled": m.client_id not in off,
              "connected": counts.get(m.client_id, 0)} for m in assistants.builtin().values()]
    now = datetime.utcnow()
    rows = db.query(RegisteredClient).filter(sa.or_(
        RegisteredClient.first_used_at.isnot(None),
        RegisteredClient.created_at > now - assistants.REGISTRATION_TTL,
    )).order_by(RegisteredClient.created_at.desc()).limit(200).all()
    registered = []
    for row in rows:
        meta = assistants.registered_meta(row)
        registered.append({"client_id": row.client_id, "name": row.client_name, "host": meta.host,
                           "enabled": row.enabled, "connected": counts.get(row.client_id, 0),
                           "created_at": row.created_at.isoformat(),
                           "used": row.first_used_at is not None})
    return {"success": True, "assistants": items, "registered": registered}


@router.put("/assistants")
def switch_assistant(body: AssistantSwitchBody, admin: User = Depends(admin_user), db: Session = Depends(get_db),
                     meta: RequestMeta = Depends(request_meta)):
    """关掉以后这个助手不能再授权、续期；已发出的访问令牌最多还能用 1 小时。同意记录保留，重新打开就恢复。"""
    if body.enabled is None:
        raise invalid("缺少 enabled")
    if assistants.is_registered_id(body.client_id):
        row = db.get(RegisteredClient, body.client_id)
        if not row:
            raise invalid("没有这个助手")
        if row.enabled != body.enabled:
            row.enabled = body.enabled
            row.updated_by = admin.id
            db.commit()
            action = "admin.assistant_enable" if body.enabled else "admin.assistant_disable"
            audit.record(db, action, meta, user=admin, detail={"assistant": row.client_name, "verified": False})
        return {"success": True, "message": "已更新", "enabled": body.enabled}
    found = assistants.builtin().get(body.client_id or "")
    if not found:
        raise invalid("没有这个助手")
    entry = db.get(AssistantSwitch, found.client_id)
    was = entry.enabled if entry else True
    if body.enabled != was:
        if entry is None:
            entry = AssistantSwitch(client_id=found.client_id)
            db.add(entry)
        entry.enabled = body.enabled
        entry.updated_by = admin.id
        entry.updated_at = datetime.utcnow()
        db.commit()
        action = "admin.assistant_enable" if body.enabled else "admin.assistant_disable"
        audit.record(db, action, meta, user=admin, detail={"assistant": found.name})
    return {"success": True, "message": "已更新", "enabled": body.enabled}


# ---------------------------------------------------------------- 概览（新）

@router.get("/overview")
def overview(admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    now = datetime.utcnow()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)

    def count(*conds) -> int:
        return db.query(sa.func.count(User.id)).filter(*conds).scalar() or 0

    users = {
        "total": count(),
        "active": count(User.is_active.is_(True)),
        "disabled": count(User.is_active.is_(False)),
        "admins": count(User.is_admin.is_(True)),
        "alumni": count(~User.email.like(f"%{ZJU_DOMAIN}")),
        "never_logged_in": count(User.last_login.is_(None)),
        "new_30d": count(User.created_at >= now - timedelta(days=30)),
        "active_7d": count(User.last_login >= now - timedelta(days=7)),
        "active_30d": count(User.last_login >= now - timedelta(days=30)),
    }

    whitelist_emails = [row.email for row in db.query(EmailWhitelist.email)]
    whitelist = {
        "total": len(whitelist_emails),
        "registered": count(User.email.in_(whitelist_emails)) if whitelist_emails else 0,
    }

    # 近 12 个月每月注册数
    months: list[str] = []
    cursor = today.replace(day=1)
    for _ in range(12):
        months.append(cursor.strftime("%Y-%m"))
        cursor = (cursor - timedelta(days=1)).replace(day=1)
    months.reverse()
    month_rows = dict(
        db.query(sa.func.strftime("%Y-%m", User.created_at), sa.func.count(User.id))
        .filter(User.created_at >= datetime.strptime(months[0], "%Y-%m"))
        .group_by(sa.func.strftime("%Y-%m", User.created_at))
        .all()
    )
    registrations = [{"month": m, "count": month_rows.get(m, 0)} for m in months]
    cumulative_before = count(User.created_at < datetime.strptime(months[0], "%Y-%m"))

    # 近 30 天每天登录的人数（按北京时间分日）
    start = today - timedelta(days=29)
    rows = (
        db.query(AuthLog.created_at, AuthLog.user_id)
        .filter(AuthLog.action.in_(("login", "sso_authorize", "service_access")), AuthLog.success.is_(True),
                AuthLog.created_at >= start - timedelta(hours=8))
        .all()
    )
    per_day: dict[str, set] = defaultdict(set)
    for created_at, uid in rows:
        per_day[(created_at + timedelta(hours=8)).strftime("%Y-%m-%d")].add(uid)
    bj_today = (now + timedelta(hours=8)).replace(hour=0, minute=0, second=0, microsecond=0)
    days = [(bj_today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(29, -1, -1)]
    daily_active = [{"date": d, "users": len(per_day.get(d, ()))} for d in days]

    service_rows = (
        db.query(AuthLog.service, sa.func.count(sa.distinct(AuthLog.user_id)))
        .filter(AuthLog.service.isnot(None), AuthLog.success.is_(True), AuthLog.created_at >= now - timedelta(days=30))
        .group_by(AuthLog.service)
        .all()
    )
    failed_logins_24h = (
        db.query(sa.func.count(AuthLog.id))
        .filter(AuthLog.action == "login", AuthLog.success.is_(False), AuthLog.created_at >= now - timedelta(days=1))
        .scalar()
    ) or 0
    tracking_since = db.query(sa.func.min(AuthLog.created_at)).scalar()

    return {
        "success": True,
        "users": users,
        "whitelist": whitelist,
        "blacklist": {"total": db.query(sa.func.count(EmailBlacklist.id)).scalar() or 0},
        "registrations": registrations,
        "registrations_before": cumulative_before,
        "daily_active": daily_active,
        "services": {k: v for k, v in service_rows},
        "failed_logins_24h": failed_logins_24h,
        "tracking_since": tracking_since.isoformat() if tracking_since else None,
    }


# ---------------------------------------------------------------- 审计日志（新）

@router.get("/logs")
def list_logs(page: int = 1, per_page: int = 30, action: str = "", search: str = "", result: str = "",
              user_id: int | None = Query(default=None), admin: User = Depends(admin_user),
              db: Session = Depends(get_db)):
    page, per_page = _page_args(page, per_page)
    query = db.query(AuthLog)
    if action == "admin":
        query = query.filter(AuthLog.action.like("admin.%"))
    elif action:
        query = query.filter(AuthLog.action == action)
    if result == "success":
        query = query.filter(AuthLog.success.is_(True))
    elif result == "failed":
        query = query.filter(AuthLog.success.is_(False))
    if user_id is not None:
        query = query.filter(AuthLog.user_id == user_id)
    search = search.strip()
    if search:
        pattern = _like(search)
        query = query.filter(sa.or_(AuthLog.email.like(pattern, escape="\\"),
                                    AuthLog.ip_address.like(pattern, escape="\\")))
    logs, pagination = _paginate(query.order_by(AuthLog.created_at.desc(), AuthLog.id.desc()), page, per_page)
    people = {u.id: u for u in db.query(User).filter(User.id.in_({l.user_id for l in logs if l.user_id}))}
    items = []
    for log in logs:
        data = log.to_dict()
        person = people.get(log.user_id) if log.user_id else None
        data["user_name"] = person.name if person else None
        items.append(data)
    return {"success": True, "logs": items, "pagination": pagination}


# ---------------------------------------------------------------- 纪念徽章

@router.get("/badges")
def list_badges(badge: str = "halloween-2026", admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    """某枚徽章的全部领取记录，按领取先后；收回的也在，带收回时间。"""
    entries = db.query(UserBadge).filter_by(badge=badge).order_by(UserBadge.claimed_at, UserBadge.id).all()
    people = {u.id: u for u in db.query(User).filter(User.id.in_({e.user_id for e in entries} | {e.revoked_by for e in entries if e.revoked_by}))}
    items = []
    for entry in entries:
        holder = people.get(entry.user_id)
        revoker = people.get(entry.revoked_by) if entry.revoked_by else None
        items.append({
            "id": entry.id,
            "user": holder.brief() if holder else None,
            "earned_at": entry.earned_at.isoformat() if entry.earned_at else None,
            "claimed_at": entry.claimed_at.isoformat(),
            "revoked_at": entry.revoked_at.isoformat() if entry.revoked_at else None,
            "revoker": revoker.brief() if revoker else None,
        })
    info = badges.CATALOG.get(badge, {"name": badge, "title": badge, "description": ""})
    return {"success": True, "badge": {"badge": badge, **info}, "holders": items,
            "available": badges.available(badge)}


@router.put("/badges/{entry_id}/revoked")
def set_badge_revoked(entry_id: int, revoked: bool = Query(...), admin: User = Depends(admin_user),
                      db: Session = Depends(get_db), meta: RequestMeta = Depends(request_meta)):
    entry = db.get(UserBadge, entry_id)
    if not entry:
        raise ApiError(ErrorCode.NOT_FOUND, "记录不存在", 404)
    entry.revoked_at = datetime.utcnow() if revoked else None
    entry.revoked_by = admin.id if revoked else None
    db.commit()
    audit.record(db, "admin.badge_revoke" if revoked else "admin.badge_restore", meta, user=admin,
                 detail={"badge": entry.badge, "user_id": entry.user_id})
    return {"success": True, "message": "已收回" if revoked else "已恢复"}


@router.get("/users/{user_id}")
def get_user(user_id: int, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise ApiError(ErrorCode.NOT_FOUND, "用户不存在", 404)
    recent = (
        db.query(AuthLog).filter(AuthLog.user_id == user.id)
        .order_by(AuthLog.created_at.desc(), AuthLog.id.desc()).limit(20).all()
    )
    blacklisted = db.query(EmailBlacklist).filter_by(email=user.email).first() is not None
    return {"success": True, "user": {**user.to_dict(), "is_blacklisted": blacklisted},
            "recent": [r.to_dict() for r in recent]}
