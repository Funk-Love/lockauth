"""密码哈希与令牌。

两种令牌并存（过渡期）：
- 新令牌：RS256 签名，头里带 kid、typ=at+jwt（RFC 9068），有 iss / aud，1 小时。公钥在 /.well-known/jwks.json；
- 旧令牌：HS256，和 Flask 版（flask-jwt-extended 4.6）签发的一模一样，7 天，没有 aud。
  只在旧版 ?redirect_uri= 回跳和 /refresh 里继续签发，等各服务都切到授权码登录后停用。
decode_token 两种都认，返回的载荷里 legacy 标明是哪种。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import bcrypt
import jwt
from joserfc import jwt as jose_jwt
from joserfc.errors import ExpiredTokenError, JoseError

from config import settings
from services import keys

_BCRYPT_ROUNDS = 12


def _pw_bytes(password: str) -> bytes:
    # bcrypt 只看前 72 字节。旧版 bcrypt 4.x 静默截断，5.x 起超长会报错，这里显式截断保持旧行为
    return password.encode("utf-8")[:72]


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_pw_bytes(password), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("utf-8")


def check_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(_pw_bytes(password), password_hash.encode("utf-8"))
    except ValueError:
        return False


# 用户不存在时也跑一次 bcrypt，让"邮箱不存在"和"密码错"的耗时一样
_DUMMY_HASH = hash_password("lockauth-timing-equalizer")


def burn_password_check(password: str) -> None:
    check_password(password, _DUMMY_HASH)


def create_legacy_token(user) -> str:
    """旧版 HS256 令牌，只给还没切换的接入方用。"""
    now = datetime.now(timezone.utc)
    payload = {
        "fresh": False,
        "iat": now,
        "jti": str(uuid.uuid4()),
        "type": "access",
        "sub": str(user.id),
        "nbf": now,
        "exp": now + settings.jwt_expires,
        "user_id": user.id,
        "email": user.email,
        "name": user.name,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm="HS256")


class TokenExpired(Exception):
    pass


class TokenInvalid(Exception):
    pass


ACCESS_TOKEN_TYPE = "at+jwt"


def issue_access_token(user, audience: str, *, client_id: str, scope: str = "", auth_time: int | None = None,
                       sid: str | None = None, act: dict | None = None, not_after: int | None = None,
                       client_name: str | None = None) -> tuple[str, int]:
    """新版访问令牌（RFC 9068）。返回 (令牌, 有效秒数)。not_after 用来让换出来的令牌不比原令牌活得久。

    client_name：AI 助手的名字（来自内置的元数据副本），各服务写动态时标来源用。
    """
    now = int(datetime.now(timezone.utc).timestamp())
    exp = now + settings.access_token_ttl
    if not_after is not None:
        exp = min(exp, int(not_after))
    claims = {
        "iss": settings.issuer,
        "sub": str(user.id),
        "aud": audience,
        "client_id": client_id,
        "scope": scope,
        "iat": now,
        "nbf": now,
        "exp": exp,
        "jti": uuid.uuid4().hex,
        "auth_time": auth_time or now,
        # 兼容旧接入方读惯了的字段
        "type": "access",
        "user_id": user.id,
        "email": user.email,
        "name": user.name,
    }
    if sid:
        claims["sid"] = sid
    if act:
        claims["act"] = act
    if client_name:
        claims["client_name"] = client_name
    key = keys.signing_key()
    header = {"alg": keys.ALG, "kid": key.kid, "typ": ACCESS_TOKEN_TYPE}
    return jose_jwt.encode(header, claims, key), max(0, exp - now)


def _decode_new(token: str) -> dict:
    try:
        decoded = jose_jwt.decode(token, keys.public_keyset(), algorithms=[keys.ALG])
    except JoseError as exc:
        raise TokenInvalid(str(exc)) from exc
    if (decoded.header.get("typ") or "").lower() != ACCESS_TOKEN_TYPE:
        # ID 令牌也是同一把钥匙签的，不能拿来当访问令牌用
        raise TokenInvalid("not an access token")
    registry = jose_jwt.JWTClaimsRegistry(leeway=10, iss={"essential": True, "value": settings.issuer},
                                          exp={"essential": True}, sub={"essential": True},
                                          aud={"essential": True})
    try:
        registry.validate(decoded.claims)
    except ExpiredTokenError as exc:
        raise TokenExpired(str(exc)) from exc
    except JoseError as exc:
        raise TokenInvalid(str(exc)) from exc
    payload = dict(decoded.claims)
    payload["legacy"] = False
    return payload


def decode_token(token: str) -> dict:
    """校验签名、有效期和类型；失败抛 TokenExpired / TokenInvalid。新旧两种令牌都认。"""
    if not token or not isinstance(token, str):
        raise TokenInvalid("empty token")
    try:
        alg = jwt.get_unverified_header(token).get("alg")
    except jwt.PyJWTError as exc:
        raise TokenInvalid(str(exc)) from exc
    if alg == keys.ALG:
        payload = _decode_new(token)
    elif alg == "HS256":
        payload = _decode_legacy(token)
    else:
        raise TokenInvalid("unsupported alg")
    user_id = payload.get("user_id", payload.get("sub"))
    try:
        payload["user_id"] = int(user_id)
    except (TypeError, ValueError) as exc:
        raise TokenInvalid("bad subject") from exc
    return payload


def _decode_legacy(token: str) -> dict:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=["HS256"],
            options={"require": ["exp", "sub"]},
            leeway=10,
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpired(str(exc)) from exc
    except jwt.PyJWTError as exc:
        raise TokenInvalid(str(exc)) from exc
    if payload.get("type", "access") != "access":
        raise TokenInvalid("not an access token")
    payload["legacy"] = True
    return payload


def issued_before_password_change(payload: dict, user) -> bool:
    """改过密码的账号，早于那一刻签发的 Token 作废（按秒比较）。"""
    changed = getattr(user, "password_changed_at", None)
    if not changed:
        return False
    iat = payload.get("iat")
    if not isinstance(iat, (int, float)):
        return False
    return int(iat) < int(changed.replace(tzinfo=timezone.utc).timestamp())
