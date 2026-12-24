"""接入 LockAuth 认证的服务。

- key：登录记录里"经由哪个服务"的短名；
- client_id：OAuth 接入方 id，也是 SERVICE_KEYS 里那把密钥的名字（换授权码、换令牌时用它证明身份）；
- exchange_to：允许它代用户换给哪些服务的令牌（RFC 8693）；
- mcp_resources：它的 MCP 入口地址（RFC 8707 的 resource）。私人 AI 助手带着这个地址来授权，
  拿到的令牌 aud 是这个服务的 client_id（见 services/assistants.py）。

接入方的回跳地址在管理后台「回跳地址」里登记，不写在这里。
"""

from __future__ import annotations

from urllib.parse import urlparse

SERVICES: list[dict] = [
    {
        "key": "cloud",
        "client_id": "lockcloud",
        "name": "LockCloud",
        "hosts": ["cloud.funk-and.love"],
        "exchange_to": [],
        "mcp_resources": ["https://cloud.funk-and.love/api/mcp"],
    },
    {
        "key": "ai",
        "client_id": "lockai",
        "name": "LockAI",
        "hosts": ["ai.funk-and.love"],
        "exchange_to": ["lockcloud", "lockplan", "lockmusic"],
    },
    {
        "key": "plan",
        "client_id": "lockplan",
        "name": "LockPlan",
        "hosts": ["plan.funk-and.love"],
        "exchange_to": [],
        "mcp_resources": ["https://plan.funk-and.love/api/mcp"],
    },
    {
        "key": "games",
        "client_id": "lockgames",
        "name": "LockGames",
        "hosts": ["games.funk-and.love"],
        "exchange_to": [],
    },
    {
        "key": "music",
        "client_id": "lockmusic",
        "name": "LockMusic",
        "hosts": ["music.funk-and.love"],
        "exchange_to": [],
        "mcp_resources": ["https://music.funk-and.love/api/mcp"],
    },
    {
        "key": "main",
        "name": "Funk & Love",
        "hosts": ["funk-and.love", "www.funk-and.love"],
    },
]

# LockAuth 控制台自己的访问令牌的 aud
CONSOLE_AUDIENCE = "lockauth"

_BY_HOST = {host: s["key"] for s in SERVICES for host in s["hosts"]}
_BY_HOST["auth.funk-and.love"] = "auth"
CLIENTS: dict[str, dict] = {s["client_id"]: s for s in SERVICES if s.get("client_id")}


def service_for_url(url: str | None) -> str | None:
    if not url:
        return None
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return None
    if host in _BY_HOST:
        return _BY_HOST[host]
    if host in ("localhost", "127.0.0.1"):
        return "local"
    return None


def service_for_client(client_id: str | None) -> str | None:
    entry = CLIENTS.get(client_id or "")
    return entry["key"] if entry else None
