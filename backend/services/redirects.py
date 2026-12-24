"""登录后跳回业务服务：地址白名单校验与带 Token 的跳转链接。

规则写法：`协议://主机[:端口|:起-止][/路径]`，例如
`https://*.funk-and.love`、`http://localhost:3000-3010`、`https://x.example/app`。

只有一个列表：.env 的 ALLOWED_REDIRECT_URIS（内置）+ 后台开着的全部规则，所有接入方共用，
OAuth 授权码流程和旧版 ?redirect_uri= 登录都按它校验（本机调试开一个端口，各服务都能用）。
不按接入方分开：授权码拿到手还要接入方的密钥和 PKCE 才换得到令牌，跳错了地方也换不出来。
AI 助手（公开客户端）不走这个列表，只认它元数据里登记的回调地址（services/assistants.py）。
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from config import settings

_LABEL = re.compile(r"[a-z0-9-]+")
_RULE = re.compile(r"(https?)://([a-z0-9.*-]+)(?::(\d{1,5})(?:-(\d{1,5}))?)?(/[^?#\s]*)?")


@dataclass(frozen=True)
class Rule:
    scheme: str
    host: str
    # 端口范围；都是 None 表示不写端口（只匹配不写端口的地址）
    port_lo: int | None
    port_hi: int | None
    path: str

    def __str__(self) -> str:
        port = ""
        if self.port_lo is not None:
            port = f":{self.port_lo}" if self.port_lo == self.port_hi else f":{self.port_lo}-{self.port_hi}"
        return f"{self.scheme}://{self.host}{port}{self.path}"


def parse_rule(raw: str | None) -> Rule | None:
    text = (raw or "").strip().lower()
    m = _RULE.fullmatch(text)
    if not m:
        return None
    scheme, host, lo, hi, path = m.groups()
    port_lo = int(lo) if lo else None
    port_hi = int(hi) if hi else port_lo
    if port_lo is not None and not (1 <= port_lo <= port_hi <= 65535):
        return None
    return Rule(scheme, host, port_lo, port_hi, (path or "").rstrip("/"))


def _is_local(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def clean_rule(raw: str | None) -> tuple[Rule | None, str | None]:
    """管理员添加的规则：比 .env 更严。返回 (规则, 错误信息)。"""
    rule = parse_rule(raw)
    if rule is None:
        return None, "格式应为 https://域名 或 http://localhost:3000-3010"
    if "*" in rule.host:
        rest = rule.host[2:]
        if not rule.host.startswith("*.") or "*" in rest or "." not in rest:
            return None, "通配只能写在最前面，比如 https://*.funk-and.love"
    labels = rule.host.removeprefix("*.").split(".")
    if not all(_LABEL.fullmatch(x) for x in labels):
        return None, "域名不正确"
    if rule.scheme == "http" and not _is_local(rule.host):
        return None, "公网地址只能用 https"
    return rule, None


def _matches(rule: Rule, scheme: str, host: str, port: int | None, path: str) -> bool:
    if rule.scheme != scheme:
        return False
    if rule.port_lo is None:
        if port is not None:
            return False
    elif port is None or not (rule.port_lo <= port <= rule.port_hi):
        return False
    if "*" in rule.host:
        # *.funk-and.love：恰好一级子域，不含点
        prefix, _, suffix = rule.host.partition("*")
        if not (host.startswith(prefix) and host.endswith(suffix)):
            return False
        if not _LABEL.fullmatch(host[len(prefix):len(host) - len(suffix)]):
            return False
    elif rule.host != host:
        return False
    return not rule.path or path == rule.path or path.startswith(rule.path + "/")


def is_allowed_redirect_uri(redirect_uri: str | None, allowed: list[str] | None = None) -> bool:
    """按协议、主机、端口、路径前缀比较；通配只允许一级子域。

    旧版的通配正则没锚定结尾，https://x.funk-and.love.evil.com 也能通过，这里改为比对解析后的主机名。
    """
    if not redirect_uri or not isinstance(redirect_uri, str):
        return False
    try:
        target = urlparse(redirect_uri.strip())
    except ValueError:
        return False
    if target.scheme not in ("http", "https") or not target.netloc or target.username or target.password:
        return False
    try:
        port = target.port
    except ValueError:
        return False
    host = (target.hostname or "").lower()
    for raw in allowed if allowed is not None else settings.allowed_redirect_uris:
        rule = parse_rule(raw)
        if rule and _matches(rule, target.scheme, host, port, target.path):
            return True
    return False


def is_oauth_redirect(redirect_uri: str | None, rules: list[str]) -> bool:
    """OAuth 的回调地址：在列表里，而且不带 query、fragment，前后没有空白。"""
    if not redirect_uri or not isinstance(redirect_uri, str) or redirect_uri != redirect_uri.strip():
        return False
    try:
        target = urlparse(redirect_uri)
    except ValueError:
        return False
    if target.query or target.fragment:
        return False
    return is_allowed_redirect_uri(redirect_uri, rules)


def allowed_rules(db) -> list[str]:
    """当前生效的全部规则：内置 + 后台开着的。"""
    from models import RedirectRule

    enabled = [r.pattern for r in db.query(RedirectRule.pattern).filter(RedirectRule.enabled.is_(True))]
    return [*settings.allowed_redirect_uris, *enabled]


def build_redirect_url(base_url: str, token: str, user) -> str:
    """在原地址的查询参数上追加 token / user_id / email / name（与旧版一致）。"""
    parsed = urlparse(base_url.strip())
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    params.update({"token": token, "user_id": str(user.id), "email": user.email, "name": user.name})
    return urlunparse(parsed._replace(query=urlencode(params)))
