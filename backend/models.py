"""数据模型。表名、列名、类型与线上 auth.db 一一对应（Flask 版建的表）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from database import Base

CODE_TTL = timedelta(minutes=10)


def iso(value: datetime | None) -> str | None:
    """和 Flask 版一样输出不带时区的 UTC 时间。"""
    return value.isoformat() if value else None


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    email: Mapped[str] = mapped_column(sa.String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    name: Mapped[str] = mapped_column(sa.String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    last_login: Mapped[datetime | None] = mapped_column(sa.DateTime)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    is_admin: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    # 新增：改密码 / 重置密码的时间，早于它签发的 Token 作废
    password_changed_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    # 头像在公共资源桶里的 key：avatars/{id}/{uuid}.{ext}
    avatar_key: Mapped[str | None] = mapped_column(sa.String(500))

    def to_dict(self) -> dict:
        from services.avatar import url as avatar_url

        return {
            "id": self.id,
            "email": self.email,
            "name": self.name,
            "created_at": iso(self.created_at),
            "last_login": iso(self.last_login),
            "is_active": self.is_active,
            "is_admin": self.is_admin,
            "avatar_url": avatar_url(self.avatar_key, "avatarlg"),
        }

    def brief(self) -> dict:
        return {"id": self.id, "name": self.name, "email": self.email}


class UserBadge(Base):
    """成员领到的纪念徽章。一人一枚；同一个领取码只能用一次。收回时不删记录，只记收回时间。"""

    __tablename__ = "user_badges"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "badge", name="uq_user_badges_user_badge"),
        sa.UniqueConstraint("badge", "ref", name="uq_user_badges_badge_ref"),
    )

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("users.id"), nullable=False, index=True)
    badge: Mapped[str] = mapped_column(sa.String(50), nullable=False, index=True)
    # 领取码去掉分隔符后的正文
    ref: Mapped[str | None] = mapped_column(sa.String(64))
    # 彩蛋完成的时刻（领取码里带的）
    earned_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    claimed_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    revoked_by: Mapped[int | None] = mapped_column(sa.Integer)


class VerificationCode(Base):
    __tablename__ = "verification_codes"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(sa.String(255), nullable=False, index=True)
    code: Mapped[str] = mapped_column(sa.String(6), nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, index=True)
    used: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)

    @classmethod
    def issue(cls, email: str, code: str) -> "VerificationCode":
        now = datetime.utcnow()
        return cls(email=email, code=code, created_at=now, expires_at=now + CODE_TTL, used=False)

    def is_expired(self) -> bool:
        return datetime.utcnow() > self.expires_at


class EmailBlacklist(Base):
    __tablename__ = "email_blacklist"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(sa.String(255), unique=True, nullable=False, index=True)
    reason: Mapped[str | None] = mapped_column(sa.String(500))
    blocked_by: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("users.id"), nullable=False)
    blocked_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "email": self.email,
            "reason": self.reason,
            "blocked_by": self.blocked_by,
            "blocked_at": iso(self.blocked_at),
        }


class EmailWhitelist(Base):
    """校友白名单：非 @zju.edu.cn 邮箱要在这里才能注册。"""

    __tablename__ = "email_whitelist"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    email: Mapped[str] = mapped_column(sa.String(255), unique=True, nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(sa.String(100))
    note: Mapped[str | None] = mapped_column(sa.String(500))
    added_by: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("users.id"), nullable=False)
    added_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "email": self.email,
            "name": self.name,
            "note": self.note,
            "added_by": self.added_by,
            "added_at": iso(self.added_at),
        }


class RedirectRule(Base):
    """管理员在后台加的回跳地址规则，可以随时开关。.env 里的 ALLOWED_REDIRECT_URIS 是内置规则，不在这张表里。"""

    __tablename__ = "redirect_rules"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    # 规范化后的规则，写法见 services/redirects.py
    pattern: Mapped[str] = mapped_column(sa.String(300), unique=True, nullable=False)
    # 2.2.0 曾按接入方分组，2.3.0 起所有接入方共用一个列表，这一列不再使用（留着，不删旧数据）
    client_id: Mapped[str | None] = mapped_column(sa.String(50), index=True)
    note: Mapped[str | None] = mapped_column(sa.String(200))
    enabled: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    added_by: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("users.id"), nullable=False)
    added_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "pattern": self.pattern,
            "note": self.note,
            "enabled": self.enabled,
            "added_by": self.added_by,
            "added_at": iso(self.added_at),
            "updated_at": iso(self.updated_at),
        }


class LoginSession(Base):
    """这台设备上的 LockAuth 登录（httpOnly cookie）。各服务的授权都挂在它下面，退出这台设备就一起失效。"""

    __tablename__ = "sessions"

    # 对外的会话 id（随机串）；cookie 里是 "{id}.{secret}"，库里只存 secret 的哈希
    id: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("users.id"), nullable=False, index=True)
    secret_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    # 最近一次输入密码的时间（OIDC auth_time）
    auth_time: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False)
    ip_address: Mapped[str | None] = mapped_column(sa.String(45))
    user_agent: Mapped[str | None] = mapped_column(sa.Text)
    revoked_at: Mapped[datetime | None] = mapped_column(sa.DateTime)


class AssistantSwitch(Base):
    """管理员对某个内置 AI 助手的开关。没有记录就是开着。"""

    __tablename__ = "assistant_switches"

    client_id: Mapped[str] = mapped_column(sa.String(300), primary_key=True)
    enabled: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    updated_by: Mapped[int | None] = mapped_column(sa.Integer, sa.ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)


class RegisteredClient(Base):
    """动态注册（RFC 7591）的 AI 工具：不在内置清单里的（Cursor、WorkBuddy、Qoder 等）自己来注册。
    名字是它自报的，同意页标「未经核实」。注册后 30 天没人同意过就作废（记录留着）。"""

    __tablename__ = "registered_clients"

    client_id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    client_name: Mapped[str] = mapped_column(sa.String(100), nullable=False)
    redirect_uris: Mapped[str] = mapped_column(sa.Text, nullable=False)  # JSON 数组
    grant_types: Mapped[str] = mapped_column(sa.Text, nullable=False)  # JSON 数组
    # none（公开客户端）/ client_secret_basic / client_secret_post（云端的工具，如 WorkBuddy）
    auth_method: Mapped[str] = mapped_column(sa.String(30), nullable=False, default="none")
    secret_hash: Mapped[str | None] = mapped_column(sa.String(64))  # sha256，只存摘要
    enabled: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    created_ip: Mapped[str | None] = mapped_column(sa.String(45))
    # 第一次有人点同意的时间；空表示还没人用过
    first_used_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    updated_by: Mapped[int | None] = mapped_column(sa.Integer, sa.ForeignKey("users.id"))


class AssistantGrant(Base):
    """用户同意某个 AI 助手访问某个服务（同一人、同一助手、同一服务一条）。

    助手的续期令牌挂在这里，不挂在浏览器会话上：退出某台设备不影响，断开、改密码、停用才失效。
    """

    __tablename__ = "assistant_grants"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("users.id"), nullable=False, index=True)
    # 助手的 client id（Client ID Metadata Document 的地址）
    client_id: Mapped[str] = mapped_column(sa.String(300), nullable=False)
    # 同意时元数据里的名字和来源域名，列表里显示用
    client_name: Mapped[str] = mapped_column(sa.String(100), nullable=False)
    client_host: Mapped[str] = mapped_column(sa.String(253), nullable=False)
    # 访问的服务（它的 client id，也是令牌的 aud）
    audience: Mapped[str] = mapped_column(sa.String(50), nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    last_used_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(sa.DateTime)


class OAuthCode(Base):
    """授权码：一次性，60 秒内有效。用过不删，留着识别重放。"""

    __tablename__ = "oauth_codes"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    code_hash: Mapped[str] = mapped_column(sa.String(64), unique=True, nullable=False)
    client_id: Mapped[str] = mapped_column(sa.String(300), nullable=False)
    user_id: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    session_id: Mapped[str | None] = mapped_column(sa.String(32))
    redirect_uri: Mapped[str] = mapped_column(sa.String(500), nullable=False)
    scope: Mapped[str] = mapped_column(sa.String(200), nullable=False, default="")
    nonce: Mapped[str | None] = mapped_column(sa.String(200), index=True)
    code_challenge: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    code_challenge_method: Mapped[str] = mapped_column(sa.String(10), nullable=False)
    auth_time: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    # AI 助手：请求的 MCP 地址（RFC 8707）、对应的服务、同意记录。三个接入方自己的授权码这几列为空
    resource: Mapped[str | None] = mapped_column(sa.String(300))
    audience: Mapped[str | None] = mapped_column(sa.String(50))
    grant_id: Mapped[int | None] = mapped_column(sa.Integer)

    # ---- Authlib 需要的接口
    def get_redirect_uri(self) -> str:
        return self.redirect_uri

    def get_scope(self) -> str:
        return self.scope

    def get_nonce(self) -> str | None:
        return self.nonce

    def get_auth_time(self) -> int:
        return int(self.auth_time.replace(tzinfo=timezone.utc).timestamp())

    def get_acr(self):
        return None

    def get_amr(self):
        return None


class RefreshToken(Base):
    """续期令牌（随机串，库里只存哈希）。每次续期换新，同一串共享 family_id；用过的再出现就整串作废。"""

    __tablename__ = "oauth_refresh_tokens"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(sa.String(64), unique=True, nullable=False)
    family_id: Mapped[str] = mapped_column(sa.String(32), nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(sa.String(300), nullable=False)
    user_id: Mapped[int] = mapped_column(sa.Integer, nullable=False, index=True)
    session_id: Mapped[str | None] = mapped_column(sa.String(32), index=True)
    code_id: Mapped[int | None] = mapped_column(sa.Integer, index=True)
    scope: Mapped[str] = mapped_column(sa.String(200), nullable=False, default="")
    auth_time: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False)
    family_expires_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    # AI 助手的续期令牌：MCP 地址、服务、同意记录（session_id 为空，不挂在浏览器会话上）
    resource: Mapped[str | None] = mapped_column(sa.String(300))
    audience: Mapped[str | None] = mapped_column(sa.String(50))
    grant_id: Mapped[int | None] = mapped_column(sa.Integer, index=True)

    # ---- Authlib 需要的接口
    def check_client(self, client) -> bool:
        return self.client_id == client.get_client_id()

    def get_scope(self) -> str:
        return self.scope

    def get_expires_in(self) -> int:
        return max(0, int((self.expires_at - datetime.utcnow()).total_seconds()))

    def is_expired(self) -> bool:
        now = datetime.utcnow()
        return now >= self.expires_at or now >= self.family_expires_at

    def is_revoked(self) -> bool:
        return self.revoked_at is not None


class AuthLog(Base):
    """登录与操作记录。表在旧库里早就建好了，这一版才开始写。"""

    __tablename__ = "auth_logs"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(sa.Integer, index=True)
    email: Mapped[str | None] = mapped_column(sa.String(255), index=True)
    action: Mapped[str] = mapped_column(sa.String(50), nullable=False, index=True)
    ip_address: Mapped[str | None] = mapped_column(sa.String(45))
    user_agent: Mapped[str | None] = mapped_column(sa.Text)
    success: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    error_code: Mapped[str | None] = mapped_column(sa.String(50))
    error_message: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow, index=True)
    # 新增：经由哪个服务（cloud / ai / ...），以及操作对象等补充信息（JSON）
    service: Mapped[str | None] = mapped_column(sa.String(50))
    detail: Mapped[str | None] = mapped_column(sa.Text)

    def to_dict(self) -> dict:
        import json

        return {
            "id": self.id,
            "user_id": self.user_id,
            "email": self.email,
            "action": self.action,
            "ip_address": self.ip_address,
            "user_agent": self.user_agent,
            "success": self.success,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "service": self.service,
            "detail": json.loads(self.detail) if self.detail else None,
            "created_at": iso(self.created_at),
        }
