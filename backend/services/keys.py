"""令牌签名密钥（RS256 / RSA 2048）。

OIDC 规定 ID 令牌必须支持 RS256，Google、Auth0、Okta 默认也都用它；访问令牌用同一种，只维护一类密钥。

一把密钥一个 PEM 文件：{SIGNING_KEYS_DIR}/{kid}.pem，权限 600，不进仓库、不进部署包。
kid 以创建时间开头（到秒）；新旧顺序按文件写入时间排，同一秒生成的两把也分得清。

- 公钥全部挂在 JWKS 上；
- 签名用"已经公开满 PUBLISH_DELAY 的最新一把"：新钥先公开一段时间，各服务缓存的 JWKS 刷新后才开始用它签，
  旧钥签的令牌照样能验；只有一把时直接用它；
- 撤钥：把文件改名成 .retired（scripts/keys.py retire），JWKS 就不再公开它。等它签的令牌都过期再撤（最长 1 小时）。
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from joserfc.jwk import KeySet, RSAKey

from config import settings

logger = logging.getLogger(__name__)

ALG = "RS256"
KEY_SIZE = 2048
PUBLISH_DELAY = timedelta(minutes=15)
_KID_TIME = "%Y%m%d%H%M%S"

_lock = threading.Lock()
_cache: tuple[tuple, list[RSAKey]] | None = None


def _dir() -> Path:
    return Path(settings.signing_keys_dir)


def _params(kid: str) -> dict:
    return {"kid": kid, "use": "sig", "alg": ALG}


def created_at(kid: str) -> datetime:
    try:
        return datetime.strptime(kid.split("-", 1)[0], _KID_TIME).replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def generate() -> RSAKey:
    """新建一把密钥并写盘（只有属主可读写）。"""
    directory = _dir()
    directory.mkdir(parents=True, exist_ok=True)
    kid = f"{datetime.now(timezone.utc).strftime(_KID_TIME)}-{secrets.token_hex(3)}"
    key = RSAKey.generate_key(KEY_SIZE, parameters=_params(kid), private=True)
    path = directory / f"{kid}.pem"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(key.as_pem(private=True))
    logger.info("[keys] 已生成签名密钥 %s", kid)
    _invalidate()
    return key


def _invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def load() -> list[RSAKey]:
    """目录里全部在用的密钥，按 kid 从旧到新。文件有变化时自动重读。"""
    global _cache
    directory = _dir()
    found = [(p.stat().st_mtime_ns, p.name, p) for p in directory.glob("*.pem")] if directory.exists() else []
    files = [p for _, _, p in sorted(found)]
    stamp = tuple((name, mtime) for mtime, name, _ in sorted(found))
    with _lock:
        if _cache and _cache[0] == stamp:
            return _cache[1]
    keys = [RSAKey.import_key(p.read_bytes(), parameters=_params(p.stem)) for p in files]
    with _lock:
        _cache = (stamp, keys)
    return keys


def ensure() -> None:
    """启动时调用：一把都没有就生成一把。"""
    if not load():
        generate()


def signing_key() -> RSAKey:
    keys = load()
    if not keys:
        ensure()
        keys = load()
    ready = datetime.now(timezone.utc) - PUBLISH_DELAY
    published = [k for k in keys if created_at(k.kid) <= ready]
    return published[-1] if published else keys[0]


def public_keyset() -> KeySet:
    return KeySet([RSAKey.import_key(k.as_dict(private=False)) for k in load()])


def jwks() -> dict:
    return {"keys": [k.as_dict(private=False) for k in load()]}
