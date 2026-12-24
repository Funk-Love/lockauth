"""
LockAuth 部署打包脚本
生成两个 zip：
  - lockauth-frontend.zip  (Next.js standalone + static + public)
  - lockauth-backend.zip   (FastAPI 后端代码，不含 .env / instance / logs)
两个包内部都不套额外目录，解压即用。

用法：
    cd auth-service && npm run build   # 先构建前端
    python deploy.py          # 打包，传到 link-ai 的 ~/setup/lockauth/，以 link-ai 用户跑 deploy/linkai/release.sh
    python deploy.py --pack   # 只打包（退回 Lock001 时按 DEPLOY.md 手动传）

2026-12 起服务跑在工位机 link-ai 上（Lock001 只留 nginx 做公网入口，经隧道转过去）。
link-ai 上第一次装（conda 环境、systemd、隧道、切换）不走这里，见 deploy/linkai/ 下的脚本和 DEPLOY.md。

线上已经有数据库和 .env，所以后端包永远不带 instance/ 和 .env，
解压覆盖时不会碰到线上数据和签名密钥。
"""

import argparse
import json
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT / "auth-service"
BACKEND_DIR = ROOT / "backend"
DIST_DIR = ROOT / "dist"
LINKAI_DIR = ROOT / "deploy" / "linkai"

LINKAI = "link-ai"
LINKAI_SETUP = "setup/lockauth"   # link-ai 用户家目录下；release.sh 从这里取包
# 每次发布一起传过去的脚本和配置（统一成 LF 换行）
LINKAI_FILES = ["env.sh", "release.sh", "setup.sh", "lock001-prep.sh", "cutover.sh",
                "auth.funk-and.love.conf", "constraints.txt", "mail-switch.sh", "mail.env.example"]

STANDALONE_DIR = FRONTEND_DIR / ".next" / "standalone"
STATIC_DIR = FRONTEND_DIR / ".next" / "static"
PUBLIC_DIR = FRONTEND_DIR / "public"

# 线上前端监听的地址。standalone 的 server.js 读 PORT / HOSTNAME；
# HOSTNAME 在 shell 里通常是机器名，必须显式覆盖，否则会绑到别的网卡上。
FRONTEND_PORT = 3002
FRONTEND_HOST = "127.0.0.1"

# 后端需要打包的顶层文件
BACKEND_FILES = [
    "app.py",
    "asgi.py",
    "wsgi.py",
    "config.py",
    "database.py",
    "deps.py",
    "errors.py",
    "models.py",
    "ratelimit.py",
    "schemas.py",
    "security.py",
    "validation.py",
    "gunicorn.conf.py",
    "requirements.txt",
    ".env.example",
]

# 后端需要打包的目录
BACKEND_DIRS = [
    "routers",
    "services",
    "scripts",
]

# 排除模式
EXCLUDE_PATTERNS = {
    "__pycache__",
    ".pytest_cache",
    ".pyc",
    ".bak",
    "-journal",
    "-wal",
    "-shm",
}


def should_exclude(path: Path) -> bool:
    return any(pattern in part for part in path.parts for pattern in EXCLUDE_PATTERNS)


def add_directory_to_zip(zf: zipfile.ZipFile, src: Path, arc_prefix: str = "", skip: set[str] | None = None):
    """递归添加目录到 zip，arc_prefix 为 zip 内的路径前缀；skip 是要跳过的相对路径"""
    for item in sorted(src.rglob("*")):
        if not item.is_file() or should_exclude(item):
            continue
        rel = item.relative_to(src).as_posix()
        if skip and rel in skip:
            continue
        arcname = f"{arc_prefix}/{rel}" if arc_prefix else rel
        zf.write(item, arcname)


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def standalone_package_json() -> str:
    """把 standalone 里的 package.json 的 start 改成 node server.js。

    线上 tmux 里一直用 `npm start` 启动前端；standalone 包里没有 next 命令行，
    原来的 `next start` 跑不起来，这里改掉，线上命令就不用变。
    """
    data = json.loads((STANDALONE_DIR / "package.json").read_text(encoding="utf-8"))
    data["scripts"] = {"start": f"PORT={FRONTEND_PORT} HOSTNAME={FRONTEND_HOST} node server.js"}
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def build_frontend_zip() -> Path:
    out = DIST_DIR / "lockauth-frontend.zip"

    if not (STANDALONE_DIR / "server.js").exists():
        print(f"[错误] standalone 产物不存在: {STANDALONE_DIR}")
        print("       请先运行: cd auth-service && npm run build")
        sys.exit(1)

    api_url = _built_api_url()
    if api_url and "localhost" in api_url:
        print(f"[错误] 前端构建里的 API 地址是 {api_url}，这是本地开发地址")
        print("       检查 auth-service/.env.local 后重新 npm run build")
        sys.exit(1)

    print("[前端] 开始打包...")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # 1) standalone 目录内容 → zip 根目录（server.js、node_modules/、.next/server/ ...）
        #    本地 .env* 不带上去：NEXT_PUBLIC_* 已经在构建时写进产物了
        skip = {"package.json"} | {p.name for p in STANDALONE_DIR.glob(".env*")}
        add_directory_to_zip(zf, STANDALONE_DIR, skip=skip)
        zf.writestr("package.json", standalone_package_json())

        # 2) static 文件 → .next/static/
        if STATIC_DIR.exists():
            add_directory_to_zip(zf, STATIC_DIR, ".next/static")
        else:
            print("  [警告] static 目录不存在，跳过")

        # 3) public 文件 → public/
        if PUBLIC_DIR.exists():
            add_directory_to_zip(zf, PUBLIC_DIR, "public")

        file_count = len(zf.namelist())

    print(f"[前端] 完成: {out.name} ({format_size(out.stat().st_size)}, {file_count} 文件)")
    if api_url:
        print(f"       API 地址: {api_url}")
    return out


def _built_api_url() -> str | None:
    """从构建产物里找出写死的 API 地址，防止把本地地址发到线上"""
    chunks = STATIC_DIR / "chunks"
    if not chunks.exists():
        return None
    for js in chunks.rglob("*.js"):
        text = js.read_text(encoding="utf-8", errors="ignore")
        for marker in ("https://auth.funk-and.love/api", "http://localhost:5000/api"):
            if marker in text:
                return marker
    return None


def build_backend_zip() -> Path:
    out = DIST_DIR / "lockauth-backend.zip"

    print("[后端] 开始打包...")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for fname in BACKEND_FILES:
            fpath = BACKEND_DIR / fname
            if fpath.exists():
                zf.write(fpath, fname)
            else:
                print(f"  [跳过] {fname} 不存在")

        for dirname in BACKEND_DIRS:
            dirpath = BACKEND_DIR / dirname
            if dirpath.exists():
                add_directory_to_zip(zf, dirpath, dirname)
            else:
                print(f"  [跳过] {dirname}/ 不存在")

        file_count = len(zf.namelist())

    print(f"[后端] 完成: {out.name} ({format_size(out.stat().st_size)}, {file_count} 文件)")
    print("       不含 .env、instance/、logs/，线上数据不会被覆盖")
    return out


def linkai_files() -> list[Path]:
    """deploy/linkai/ 下的脚本和配置，统一成 LF 换行再传（Windows 上编辑过会变成 CRLF，bash 会出错）。"""
    out = DIST_DIR / "linkai"
    out.mkdir(parents=True, exist_ok=True)
    copies = []
    for name in LINKAI_FILES:
        q = out / name
        q.write_bytes((LINKAI_DIR / name).read_bytes().replace(b"\r\n", b"\n"))
        copies.append(q)
    return copies


def run(cmd: list[str]) -> None:
    print("  $ " + " ".join(cmd))
    subprocess.run(cmd, check=True)


def push_linkai(zips: list[Path]) -> None:
    """传到 link-ai 的 ~/setup/lockauth/，以 link-ai 用户跑 release.sh（不用 sudo；它写 .deployed，systemd 重启服务）。"""
    run(["ssh", LINKAI, f"mkdir -p {LINKAI_SETUP}"])
    print(f"[上传] -> {LINKAI}:~/{LINKAI_SETUP}/")
    run(["scp", "-q", *map(str, zips), *map(str, linkai_files()), f"{LINKAI}:{LINKAI_SETUP}/"])
    run(["ssh", LINKAI, f"bash -n {LINKAI_SETUP}/release.sh && bash {LINKAI_SETUP}/release.sh"])
    for z in zips:
        z.unlink()


def main():
    ap = argparse.ArgumentParser(description="LockAuth 打包发布")
    ap.add_argument("--pack", action="store_true", help="只打包，不上传（退回 Lock001 时用，按 DEPLOY.md 手动传）")
    args = ap.parse_args()

    print(f"LockAuth 部署打包 - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"项目根目录: {ROOT}")
    print()

    DIST_DIR.mkdir(exist_ok=True)
    fe = build_frontend_zip()
    print()
    be = build_backend_zip()

    print()
    print("=" * 50)
    print("打包完成，产物位于 dist/ 目录:")
    print(f"  前端: {fe.name} ({format_size(fe.stat().st_size)})")
    print(f"  后端: {be.name} ({format_size(be.stat().st_size)})")
    if args.pack:
        print("只打包：上线步骤见 DEPLOY.md；发布完删掉 dist/ 里的压缩包。")
        return
    print()
    push_linkai([fe, be])
    print("完成：https://auth.funk-and.love")


if __name__ == "__main__":
    main()
