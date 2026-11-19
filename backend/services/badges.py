"""纪念徽章：目录、领取码核对、对外的数据格式。

现在只有一枚：2026 万圣夜。主站（静态站）的彩蛋进阶后，在浏览器里生成领取码
HW26-XXXXX-XXXXX-XXXXX-XXXXX，正文 20 位 Crockford base32：

    完成时间 4 位（自 2026-10-01 00:00 北京时间的分钟数，20 bit）
    本局编号 6 位（30 bit，由浏览器会话的随机盐派生，每局不同）
    签名 10 位（HMAC-SHA256(HW26_BADGE_KEY, "badge|" + 时间 + 编号) 的前 50 bit）

算法和主站 lib/halloween/eggs.ts 的 badgeCode 逐字对应。钥匙也在主站的前端产物里，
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
HW26_EPOCH = datetime(2026, 9, 30, 16, 0)  # 2026-10-01 00:00 +08:00，存 UTC

CATALOG: dict[str, dict] = {
    "halloween-2026": {
        "name": "万圣夜 2026",
        "title": "Point 哪 Punch 哪",
        "description": "集齐五颗糖，抓满七只鬼。",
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


def _normalize(code: str) -> str:
    body = re.sub(r"[^0-9A-Z]", "", (code or "").upper())
    if len(body) == 24 and body.startswith("HW26"):
        body = body[4:]
    return body.replace("O", "0").replace("I", "1").replace("L", "1")


def hw26_available() -> bool:
    return len(settings.hw26_badge_key) == 64


def parse(code: str) -> Claim | None:
    """领取码对得上就返回徽章、正文和完成时间，否则 None。"""
    if not hw26_available():
        return None
    body = _normalize(code)
    if len(body) != 20 or any(ch not in ALPHABET for ch in body):
        return None
    head, sig = body[:10], body[10:]
    key = bytes.fromhex(settings.hw26_badge_key)
    expected = _base32(hmac.new(key, f"badge|{head}".encode(), hashlib.sha256).digest(), 10)
    if not hmac.compare_digest(expected, sig):
        return None
    minutes = 0
    for ch in body[:4]:
        minutes = (minutes << 5) | ALPHABET.index(ch)
    return Claim(badge="halloween-2026", ref=body, earned_at=HW26_EPOCH + timedelta(minutes=minutes))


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
