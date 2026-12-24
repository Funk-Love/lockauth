"""纪念徽章：领取码核对、领取、重复领取、收回。"""

import hashlib
import hmac

from conftest import auth_header, make_user
from models import AuthLog
from services import badges
from config import settings


def make_code(minutes: int, run: str = "ABCDEF") -> str:
    """按主站 badgeCode 的格式造一个领取码（测试钥匙）。"""
    time = "".join(badges.ALPHABET[(minutes >> ((3 - i) * 5)) & 31] for i in range(4))
    head = time + run
    sig = badges._base32(hmac.new(bytes.fromhex(settings.hw26_badge_key), f"badge|{head}".encode(), hashlib.sha256).digest(), 10)
    body = head + sig
    return "HW26-" + "-".join(body[i:i + 5] for i in range(0, 20, 5))


def test_parse_accepts_loose_input_and_rejects_tampering():
    code = make_code(41234)
    claim = badges.parse(code)
    assert claim and claim.badge == "halloween-2026"
    assert claim.earned_at.isoformat() == "2026-10-29T07:14:00"
    # 小写、空格、不带前缀都认
    assert badges.parse(code.lower().replace("-", " ")).ref == claim.ref
    assert badges.parse(code[5:]).ref == claim.ref
    tampered = code[:-1] + ("0" if code[-1] != "0" else "1")
    assert badges.parse(tampered) is None
    assert badges.parse("HW26-XXXX") is None
    assert badges.parse("") is None


def test_claim_once_and_list(client, db):
    user = make_user(db)
    code = make_code(41234)
    r = client.post("/api/auth/me/badges/claim", json={"code": code}, headers=auth_header(user))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["new"] is True
    assert body["badge"]["title"] == "Point 哪 Punch 哪"
    assert body["badge"]["serial"] == 1
    assert body["badge"]["earned_at"] == "2026-10-29T07:14:00"

    # 同一个人再领：不报错，告诉他已经有了
    again = client.post("/api/auth/me/badges/claim", json={"code": make_code(41300, "ZZZZZZ")}, headers=auth_header(user))
    assert again.status_code == 200 and again.json()["new"] is False

    listed = client.get("/api/auth/me/badges", headers=auth_header(user)).json()["badges"]
    assert [b["badge"] for b in listed] == ["halloween-2026"]
    assert db.query(AuthLog).filter_by(action="claim_badge", success=True).count() == 1


def test_code_is_single_use_and_serial_counts(client, db):
    first = make_user(db, email="a@zju.edu.cn")
    second = make_user(db, email="b@zju.edu.cn")
    code = make_code(41234)
    client.post("/api/auth/me/badges/claim", json={"code": code}, headers=auth_header(first))
    r = client.post("/api/auth/me/badges/claim", json={"code": code}, headers=auth_header(second))
    assert r.status_code == 400
    assert r.json()["error"]["message"] == "这个领取码已经被领过了"
    other = client.post("/api/auth/me/badges/claim", json={"code": make_code(41240, "QQQQQQ")}, headers=auth_header(second))
    assert other.json()["badge"]["serial"] == 2


def test_bad_code_and_auth(client, db):
    user = make_user(db)
    r = client.post("/api/auth/me/badges/claim", json={"code": "HW26-00000-00000-00000-00000"}, headers=auth_header(user))
    assert r.status_code == 400
    assert client.post("/api/auth/me/badges/claim", json={"code": make_code(1)}).status_code == 401
    assert client.get("/api/auth/me/badges").status_code == 401


def test_admin_revoke_and_restore(client, db):
    admin = make_user(db, email="admin@zju.edu.cn", admin=True)
    user = make_user(db)
    client.post("/api/auth/me/badges/claim", json={"code": make_code(41234)}, headers=auth_header(user))

    holders = client.get("/api/admin/badges", headers=auth_header(admin)).json()
    assert holders["available"] is True
    entry = holders["holders"][0]
    assert entry["user"]["email"] == user.email and entry["revoked_at"] is None
    assert client.get("/api/admin/badges", headers=auth_header(user)).status_code == 403

    assert client.put(f"/api/admin/badges/{entry['id']}/revoked?revoked=true", headers=auth_header(admin)).status_code == 200
    assert client.get("/api/auth/me/badges", headers=auth_header(user)).json()["badges"] == []
    # 被收回后换个码也领不回来
    r = client.post("/api/auth/me/badges/claim", json={"code": make_code(41300, "YYYYYY")}, headers=auth_header(user))
    assert r.status_code == 403

    client.put(f"/api/admin/badges/{entry['id']}/revoked?revoked=false", headers=auth_header(admin))
    assert len(client.get("/api/auth/me/badges", headers=auth_header(user)).json()["badges"]) == 1


def test_closed_without_key(client, db, monkeypatch):
    monkeypatch.setattr(settings, "hw26_badge_key", "")
    user = make_user(db)
    r = client.post("/api/auth/me/badges/claim", json={"code": "HW26-11111-11111-11111-11111"}, headers=auth_header(user))
    assert r.status_code == 404


# ---------- 圣诞 2026 ----------

def xm_code(minutes: int, run: str = "ABCDEF") -> str:
    time = "".join(badges.ALPHABET[(minutes >> ((3 - i) * 5)) & 31] for i in range(4))
    head = time + run
    sig = badges._base32(hmac.new(bytes.fromhex(settings.xm26_badge_key), f"badge|{head}".encode(), hashlib.sha256).digest(), 10)
    body = head + sig
    return "XM26-" + "-".join(body[i:i + 5] for i in range(0, 20, 5))


def test_christmas_parse():
    code = xm_code(34675)
    claim = badges.parse(code)
    assert claim.badge == "christmas-2026"
    assert claim.earned_at.isoformat() == "2026-12-24T17:55:00"  # 北京时间 12-25 01:55
    # 不带前缀时按签名认出是哪一枚
    assert badges.parse(code[5:]).badge == "christmas-2026"
    assert badges.parse(make_code(41234)[5:]).badge == "halloween-2026"
    # 换了前缀不能当成另一枚
    assert badges.parse("HW26" + code[4:]) is None


def test_two_badges_side_by_side(client, db):
    user = make_user(db)
    for code in (make_code(41234), xm_code(34675)):
        r = client.post("/api/auth/me/badges/claim", json={"code": code}, headers=auth_header(user))
        assert r.status_code == 200 and r.json()["new"] is True and r.json()["badge"]["serial"] == 1
    listed = client.get("/api/auth/me/badges", headers=auth_header(user)).json()["badges"]
    assert {b["badge"] for b in listed} == {"halloween-2026", "christmas-2026"}


def test_christmas_closed_alone(client, db, monkeypatch):
    monkeypatch.setattr(settings, "xm26_badge_key", "")
    user, admin = make_user(db), make_user(db, email="admin@zju.edu.cn", admin=True)
    post = lambda code: client.post("/api/auth/me/badges/claim", json={"code": code}, headers=auth_header(user)).status_code
    assert post("XM26-11111-11111-11111-11111") == 404
    assert post(make_code(41234)) == 200
    look = lambda b: client.get(f"/api/admin/badges?badge={b}", headers=auth_header(admin)).json()["available"]
    assert look("halloween-2026") is True and look("christmas-2026") is False
