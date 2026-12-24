"""签名密钥管理。在 backend/ 目录下运行（和后端同一个 conda 环境）：

    python -m scripts.keys list            # 列出密钥：哪把在签名、哪把只是公开着
    python -m scripts.keys rotate          # 换钥第一步：生成新钥。立即公开，15 分钟后开始用它签名
    python -m scripts.keys retire <kid>    # 换钥第二步：新钥开始签名满 1 小时后，撤下旧钥（改名为 .retired，不删除）

后端会自动发现目录里的变化，不用重启。私钥文件权限是 600，不要拷到别处。
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from config import settings
from services import keys


def _list() -> None:
    current = keys.signing_key().kid if keys.load() else None
    ready = datetime.now(timezone.utc) - keys.PUBLISH_DELAY
    print(f"目录：{settings.signing_keys_dir}")
    for key in keys.load():
        if key.kid == current:
            state = "签名中"
        elif keys.created_at(key.kid) > ready:
            state = "已公开，等待启用"
        else:
            state = "只用于验签（可以撤下）" if keys.created_at(key.kid) < keys.created_at(current or key.kid) else "已公开"
        print(f"  {key.kid}  {state}")
    retired = sorted(settings.signing_keys_dir.glob("*.retired")) if settings.signing_keys_dir.exists() else []
    for path in retired:
        print(f"  {path.name}  已撤下")


def _rotate() -> None:
    key = keys.generate()
    print(f"已生成 {key.kid}。{int(keys.PUBLISH_DELAY.total_seconds() // 60)} 分钟后开始用它签名；")
    print("再过 1 小时（旧钥签的令牌都过期后），运行 retire 撤下旧钥。")


def _retire(kid: str) -> None:
    if kid == keys.signing_key().kid:
        sys.exit(f"{kid} 正在签名，不能撤下。先 rotate，等新钥启用满 1 小时再撤。")
    path = settings.signing_keys_dir / f"{kid}.pem"
    if not path.exists():
        sys.exit(f"没有找到 {path}")
    path.rename(path.with_suffix(".pem.retired"))
    print(f"已撤下 {kid}（文件改名为 {path.name}.retired，没有删除）")


def main(argv: list[str]) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    command = argv[0] if argv else "list"
    if command == "list":
        _list()
    elif command == "rotate":
        _rotate()
    elif command == "retire" and len(argv) == 2:
        _retire(argv[1])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
