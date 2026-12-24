"""发信：信头齐全、两种加密方式、信封发件人（阿里云邮件推送要求和登录的发信地址一致）。不连真服务器。"""

import io
import os
from datetime import datetime, timedelta

import pytest

from scripts import mail_test
from services import mailer


class FakeSMTP:
    instances: list["FakeSMTP"] = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.calls = host, port, []
        FakeSMTP.instances.append(self)

    def ehlo(self):
        self.calls.append("ehlo")
        return 250, b"ok"

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def sendmail(self, sender, to, body):
        self.calls.append(("sendmail", sender, tuple(to)))
        self.body = body

    def quit(self):
        self.calls.append("quit")

    def close(self):
        pass


@pytest.fixture()
def smtp(monkeypatch):
    FakeSMTP.instances = []
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)
    s = mailer.settings
    for name, value in {
        "mail_server": "smtpdm.aliyun.com", "mail_port": 465, "mail_use_ssl": True, "mail_use_tls": False,
        "mail_username": "noreply@funk-and.love", "mail_password": "pw",
        "mail_default_sender": "Funk & Love <noreply@funk-and.love>",
    }.items():
        monkeypatch.setattr(s, name, value)
    return FakeSMTP


def _message(to="member@zju.edu.cn"):
    subject, html, text = mailer._render("123456", "register", datetime.utcnow() + timedelta(minutes=10))
    return mailer._build_message(to, subject, html, text)


def test_headers(smtp):
    msg = _message()
    assert msg["Date"]
    assert msg["Message-ID"].endswith("@funk-and.love>")
    assert "noreply@funk-and.love" in msg["From"]
    assert msg["To"] == "member@zju.edu.cn"


def test_ssl_delivery_uses_sender_address(smtp):
    mailer._deliver("member@zju.edu.cn", _message())
    (conn,) = smtp.instances
    assert (conn.host, conn.port) == ("smtpdm.aliyun.com", 465)
    assert "starttls" not in conn.calls
    assert ("login", "noreply@funk-and.love", "pw") in conn.calls
    assert ("sendmail", "noreply@funk-and.love", ("member@zju.edu.cn",)) in conn.calls


def test_starttls_delivery(smtp, monkeypatch):
    monkeypatch.setattr(mailer.settings, "mail_use_ssl", False)
    monkeypatch.setattr(mailer.settings, "mail_use_tls", True)
    monkeypatch.setattr(mailer.settings, "mail_port", 80)
    mailer._deliver("member@zju.edu.cn", _message())
    (conn,) = smtp.instances
    assert conn.calls[:3] == ["ehlo", "starttls", "ehlo"]


def test_mail_test_reads_only_mail_keys(monkeypatch):
    for key in ("MAIL_SERVER", "MAIL_PASSWORD", "JWT_SECRET_KEY"):
        monkeypatch.setenv(key, os.environ.get(key, "unchanged"))
    jwt = os.environ["JWT_SECRET_KEY"]
    monkeypatch.setattr("sys.stdin", io.StringIO(
        "# 注释\nMAIL_SERVER=smtpdm.aliyun.com\nMAIL_PASSWORD = a=b\nJWT_SECRET_KEY=nope\n\n"))
    assert mail_test._load_stdin_env() == ["MAIL_SERVER", "MAIL_PASSWORD"]
    assert os.environ["MAIL_SERVER"] == "smtpdm.aliyun.com"
    assert os.environ["MAIL_PASSWORD"] == "a=b"
    assert os.environ["JWT_SECRET_KEY"] == jwt
