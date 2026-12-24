"""纪念徽章：目录、领取码核对、对外的数据格式。

2026 万圣夜（HW26）和 2026 圣诞（XM26），格式相同，前缀、时间起点、钥匙各用各的，见 SOURCES。
主站（静态站）的彩蛋做完后，在浏览器里生成领取码，如 HW26-XXXXX-XXXXX-XXXXX-XXXXX，正文 20 位 Crockford base32：

    完成时间 4 位（自当月 1 日 00:00 北京时间的分钟数，20 bit）
    本局编号 6 位（30 bit，由浏览器会话的随机盐派生，每局不同）
    签名 10 位（HMAC-SHA256(这枚的钥匙, "badge|" + 时间 + 编号) 的前 50 bit）

算法和主站 lib/halloween/eggs.ts、lib/december/store.ts 的 badgeCode 逐字对应。钥匙也在主站的前端产物里，
逆向得出就能造码——这是社团活动，接受；一个码只能领一次，管理员可以收回。
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from config import settings

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

# 领取码前缀 → 徽章、时间起点（UTC）、钥匙在 settings 里的名字
SOURCES: dict[str, tuple[str, datetime, str]] = {
    "HW26": ("halloween-2026", datetime(2026, 9, 30, 16, 0), "hw26_badge_key"),  # 2026-10-01 00:00 +08:00
    "XM26": ("christmas-2026", datetime(2026, 11, 30, 16, 0), "xm26_badge_key"),  # 2026-12-01 00:00 +08:00
}

CATALOG: dict[str, dict] = {
    "halloween-2026": {
        "name": "万圣夜 2026",
        "title": "Point 哪 Punch 哪",
        "description": "集齐五颗糖，抓满七只鬼。",
    },
    "christmas-2026": {
        "name": "圣诞 2026",
        "title": "The One",
        "description": "敲铃铛，堆雪人，点亮圣诞树。",
    },
}


@dataclass
class Claim:
    badge: str
    ref: str
    earned_at: datetime


def _base32(data: bytes, n: int) -> str:
    bits = int.from_bytes(data, "big")
    total = len(data) * 8
    return "".join(ALPHABET[(bits >> (total - 5 * (i + 1))) & 31] for i in range(n))


def _split(code: str) -> tuple[str | None, str]:
    """拆成前缀和正文。只贴了正文时前缀是 None。"""
    body = re.sub(r"[^0-9A-Z]", "", (code or "").upper())
    prefix = body[:4] if len(body) == 24 and body[:4] in SOURCES else None
    if prefix:
        body = body[4:]
    return prefix, body.replace("O", "0").replace("I", "1").replace("L", "1")


def _key(prefix: str) -> bytes | None:
    value = getattr(settings, SOURCES[prefix][2])
    return bytes.fromhex(value) if len(value) == 64 else None


def available(badge: str) -> bool:
    return any(name == badge and _key(prefix) for prefix, (name, _, _) in SOURCES.items())


def closed(code: str) -> bool:
    """这个码对应的徽章还没配钥匙；看不出是哪枚时，一枚都没配才算。"""
    prefix, _ = _split(code)
    return not any(_key(p) for p in ([prefix] if prefix else SOURCES))


def parse(code: str) -> Claim | None:
    """领取码对得上就返回徽章、正文和完成时间，否则 None。"""
    prefix, body = _split(code)
    if len(body) != 20 or any(ch not in ALPHABET for ch in body):
        return None
    head, sig = body[:10], body[10:]
    for p in [prefix] if prefix else SOURCES:
        badge, epoch, _ = SOURCES[p]
        key = _key(p)
        if not key:
            continue
        expected = _base32(hmac.new(key, f"badge|{head}".encode(), hashlib.sha256).digest(), 10)
        if hmac.compare_digest(expected, sig):
            minutes = 0
            for ch in body[:4]:
                minutes = (minutes << 5) | ALPHABET.index(ch)
            return Claim(badge=badge, ref=body, earned_at=epoch + timedelta(minutes=minutes))
    return None


def public(entry, serial: int | None = None) -> dict:
    """给本人看的徽章：目录里的文案 + 领取信息。serial 是第几位领到的。"""
    from models import iso

    info = CATALOG.get(entry.badge, {"name": entry.badge, "title": entry.badge, "description": ""})
    return {
        "badge": entry.badge,
        **info,
        "earned_at": iso(entry.earned_at),
        "claimed_at": iso(entry.claimed_at),
        "serial": serial,
    }
