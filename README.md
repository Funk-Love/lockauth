# LockAuth

Funk & Love 的账号与单点登录（SSO）服务，线上地址 [auth.funk-and.love](https://auth.funk-and.love)。

- 成员自己注册、登录、找回密码，在个人控制台里改名字、换头像、改密码、看登录记录。
- 管理员在后台管理成员：停用、设管理员、校友白名单、黑名单、回跳地址、操作日志。
- 其他服务通过它认证：标准的 OAuth 2.1 / OpenID Connect（授权码 + PKCE、RS256、JWKS、续期令牌、换令牌）。
- 成员自己的 AI 助手（Claude、Codex、Cursor 等）经它授权访问各服务的 MCP：成员在同意页点同意，在控制台里随时断开。

LockAuth 只负责账号和认证，不是门户。各个服务的入口在官网。

## 组成

| 目录 | 内容 |
|---|---|
| [`backend/`](backend/README.md) | FastAPI + SQLAlchemy + SQLite，Python 3.11 |
| [`auth-service/`](auth-service/README.md) | Next.js 16 + React 19 + Tailwind CSS v4，入口页的 3D 锁芯用 three.js |
| `deploy.py` | 打包前后端，产物在 `dist/`；上线步骤不在仓库里 |

头像存在阿里云 OSS 的 `lock-publicfiles` 桶，数据库里只记对象 key。

## 本地运行

后端（conda 环境 `lockauth`）：

```powershell
conda activate lockauth
cd backend
pip install -r requirements.txt
copy .env.example .env          # 第一次：填 JWT_SECRET_KEY
$env:MAIL_SUPPRESS_SEND="true"  # 不发真邮件，验证码打印在终端
python app.py                   # http://127.0.0.1:5000
```

前端：

```powershell
cd auth-service
npm install
npm run dev                     # http://localhost:3000
```

检查：后端 `pytest`；前端 `npx tsc --noEmit`、`npm run lint`、`npm run build`。

## 接入一个新服务

1. 在 `backend/services/catalog.py` 登记接入方（`client_id`、名字、域名、能换令牌给谁），`auth-service/lib/entry.ts` 加上显示名。
2. 服务器 `backend/.env` 的 `SERVICE_KEYS` 加一把 `<client_id>:<随机串>`，作为它的 client secret，私下给对方。
3. `*.funk-and.love` 下的 https 地址已经内置放行。其他地址在管理后台「回跳地址」里加，所有服务共用一个列表（本机开发可以加 `http://localhost:3000-3010`，用完关掉）。
4. 对方用现成的 OIDC 客户端库接入，发现文档在 `https://auth.funk-and.love/.well-known/openid-configuration`。

旧的 `?redirect_uri=` + `verify-token` 方式在过渡期还能用（现在只剩 LockGames），新服务不要再用。接口细节见 [`backend/README.md`](backend/README.md)。

## 作者

[Hofmann8](https://github.com/Hofmann8) · link-ai@zju.edu.cn
