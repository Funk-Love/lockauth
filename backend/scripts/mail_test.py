"""发信自检：用后端同一段代码（services/mailer.py）发一封验证码邮件，逐步打印对方服务器的原话。

在 backend/ 目录下运行（和后端同一个 conda 环境）：

    python -m scripts.mail_test --to 你的邮箱                 # 用 .env 里现在的发信配置
    python -m scripts.mail_test --to 你的邮箱 --env-stdin < 新配置文件   # 先试新配置，不改 .env

--env-stdin 从标准输入读 MAIL_* 开头的 KEY=VALUE 行，盖过 .env 里的同名项（只在这次运行里生效）。
换发信方式前先用它试发，收到了再改 .env（link-ai 上见 deploy/linkai/mail-switch.sh）。

信的样子和真的注册验证码一样（验证码是随机的、不能用），垃圾邮件过滤才会给出同样的判断。
不打印密码；不写数据库。成功退出码 0，失败 1。
"""

from __future__ import annotations

import argparse
import os
import secrets
import ssl
import sys
from datetime import datetime, timedelta


def _load_stdin_env() -> list[str]:
    keys = []
    for raw in sys.stdin.read().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("MAIL_"):
            os.environ[key] = value.strip()
            keys.append(key)
    return keys


def _say(step: str, code, text) -> None:
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    print(f"[{step}] {code} {' | '.join(str(text).splitlines())}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="LockAuth 发信自检")
    ap.add_argument("--to", required=True, help="收件人")
    ap.add_argument("--env-stdin", action="store_true", help="从标准输入读 MAIL_* 配置，盖过 .env")
    args = ap.parse_args()

    if args.env_stdin:
        print("用标准输入的配置：" + (" ".join(_load_stdin_env()) or "（一项都没有）"))

    # 环境变量要在导入 config 之前设好（load_dotenv 不覆盖已有的环境变量）
    from config import settings
    from email.utils import parseaddr
    from services import mailer

    sender = parseaddr(settings.mail_default_sender)[1] or settings.mail_default_sender
    mode = "SSL" if settings.mail_use_ssl else ("STARTTLS" if settings.mail_use_tls else "明文")
    print(f"服务器 {settings.mail_server}:{settings.mail_port}（{mode}），登录 {settings.mail_username or '（空）'}，"
          f"发件人 {settings.mail_default_sender}，收件人 {args.to}")
    if not settings.mail_password:
        print("[错误] MAIL_PASSWORD 是空的")
        return 1

    code = "".join(secrets.choice("0123456789") for _ in range(6))
    subject, html, text = mailer._render(code, "register", datetime.utcnow() + timedelta(minutes=10))
    msg = mailer._build_message(args.to, subject, html, text)
    print("信头：" + "、".join(msg.keys()))

    smtp = None
    try:
        try:
            smtp = mailer._open_smtp(ssl.create_default_context())
        except ssl.SSLCertVerificationError as e:
            print(f"[提醒] 证书校验失败（{e}），后端会改用不校验的连接，这里照做")
            smtp = mailer._open_smtp(ssl._create_unverified_context())  # noqa: S323
        _say("EHLO", *smtp.ehlo())
        _say("登录", *smtp.login(settings.mail_username, settings.mail_password))
        for step, send in (("MAIL FROM", lambda: smtp.mail(sender)), ("RCPT TO", lambda: smtp.rcpt(args.to))):
            code, resp = send()
            _say(step, code, resp)
            if code not in (250, 251):
                raise RuntimeError(f"{step} 被拒")
        code, resp = smtp.data(msg.as_string())
        _say("DATA", code, resp)
        if code != 250:
            raise RuntimeError("DATA 被拒")
        try:
            _say("QUIT", *smtp.quit())
        except Exception:  # noqa: BLE001  信已经交出去了，道别不成不算失败
            pass
    except Exception as e:  # noqa: BLE001
        print(f"[失败] {type(e).__name__}: {e}")
        if smtp is not None:
            try:
                smtp.close()
            except Exception:  # noqa: BLE001
                pass
        return 1
    print("对方已收下。去收件箱（和垃圾邮件）里找标题「" + subject + "」的信")
    return 0


if __name__ == "__main__":
    sys.exit(main())
