# LockAuth 后端

Funk & Love 的账号与单点登录（SSO）服务：成员自己注册、登录、管理账号，管理员在后台管理成员；接入的服务（目前有 LockCloud、LockAI、LockPlan）通过它认证。FastAPI + SQLAlchemy + SQLite。

- 2.0 从 Flask 迁过来，接口路径、返回格式、旧版 JWT 都和 Flask 版一致。
- 2.2.0 起是标准的 **OAuth 2.1 / OpenID Connect** 提供方：授权码 + PKCE、RS256 签名、公开 JWKS、续期令牌轮换、换令牌（RFC 8693）。协议层用 [Authlib](https://authlib.org/)。旧版的 `?redirect_uri=` 回跳和 HS256 令牌在过渡期照常可用，现在只剩 LockGames 在用，它切到 OIDC 后下线。

## 本地运行

用 conda 环境 `lockauth`（Python 3.11，和线上同名同版本）：

```powershell
conda activate lockauth
cd backend
pip install -r requirements.txt   # 依赖有变化时再装
copy .env.example .env            # 第一次：填 JWT_SECRET_KEY
$env:MAIL_SUPPRESS_SEND="true"    # 本地不发真邮件，验证码打在终端里
python app.py                     # http://127.0.0.1:5000，/docs 是接口文档（生产环境关闭）
```

没有 `DATABASE_URL` 时用 `instance/auth.db`。启动时会自动建表、补列（见下文"数据库"）。

测试：在 `lockauth` 环境里跑 `pytest`（129 个用例，内存数据库，不发邮件，不连 OSS；签名密钥临时生成在 `.pytest_cache/` 下）。

## 目录

| 文件 | 作用 |
|---|---|
| `app.py` | 应用、错误处理、日志、健康检查 |
| `asgi.py` / `wsgi.py` | gunicorn 入口；`wsgi:application` 是给线上旧启动命令留的别名 |
| `config.py` | 读环境变量 |
| `database.py` | 引擎、会话、启动时迁移 |
| `models.py` | `User`、`VerificationCode`、`EmailWhitelist`、`EmailBlacklist`、`RedirectRule`、`AuthLog`、`UserBadge`，以及 `LoginSession`（设备会话）、`OAuthCode`、`RefreshToken`、`AssistantGrant`（AI 助手的同意记录）、`AssistantSwitch`（管理员关掉的内置助手）、`RegisteredClient`（动态注册的工具） |
| `security.py` | bcrypt、签发 / 校验令牌（新版 RS256、旧版 HS256） |
| `deps.py` | 取客户端 IP、当前用户、管理员；改账号和管理后台只收控制台自己的令牌 |
| `ratelimit.py` | 进程内限流（所以固定 1 个 worker） |
| `errors.py` | 统一错误格式 `{"error": {"code", "message", "details"}}` |
| `routers/auth.py` | 登录注册、SSO、头像查询 |
| `routers/account.py` | 个人中心：改名、改密码、登录记录 |
| `routers/admin.py` | 管理后台 |
| `routers/oauth.py` | OAuth / OIDC 的对外接口 |
| `services/oauth.py` | 授权服务器：把 Authlib 接到我们的表和规则上；换令牌是自己按 RFC 8693 写的 |
| `services/keys.py`、`scripts/keys.py` | 签名密钥的加载、生成、换钥 |
| `services/mailer.py`、`scripts/mail_test.py` | 验证码邮件；发信自检（`python -m scripts.mail_test --to 邮箱`，逐步打印对方服务器的回应，`--env-stdin` 先试新配置） |
| `services/sessions.py` | 设备会话（cookie）、作废会话和续期令牌 |
| `services/assistants.py` | 私人 AI 助手：MCP 地址对照、校验内置的元数据、开关、同意记录 |
| `services/assistant_clients.json` | 各 AI 助手公开的元数据副本（运行时不去厂商网站取） |
| `services/` 其余 | 接入方登记（`catalog.py`）、回跳地址校验、审计日志、验证码、邮件、头像存储 |

## 接口

标 ★ 的是 2.0 新增的。

**认证**（`/api/auth`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/sso/config` | SSO 配置 |
| POST | `/send-code` | 发验证码，`purpose` 为 `register` / `reset_password` |
| POST | `/check-whitelist` | 邮箱能否注册 |
| POST | `/register` | 注册（201） |
| POST | `/login` | 登录：设好这台设备的会话 cookie，返回控制台令牌；带 `redirect_uri`（旧版）时还返回 `redirect_url` |
| POST | `/session` ★ | 凭会话 cookie 换一张 1 小时的控制台令牌，没登录 401 |
| POST | `/logout` ★ | 退出这台设备：会话和挂在它下面的续期令牌一起作废 |
| POST | `/refresh` | 旧版：拿 HS256 令牌换新的 HS256 令牌，只收旧令牌；过渡期结束后下线 |
| GET | `/me` | 当前用户 |
| POST | `/verify-token` | 其他服务校验 Token（按 Origin 记一次"使用服务"） |
| POST | `/reset-password` | 用验证码重置密码 |
| POST | `/sso/authorize` ★ | 旧版：已登录时直接拿跳转地址，只收控制台令牌；新版走 `/api/oauth/authorize` |
| GET | `/whitelist-emails` | 白名单邮箱（**2.0 起需要管理员**） |
| GET | `/avatar/by-email`、`/avatar/{id}`、`/me/avatar`；POST `/avatars` | 查头像地址（公开地址，不签名） |
| GET | `/service/avatars` | 其他服务的后端批量查头像：全部用户的 `id`、`email`、`avatar_url`。带 `X-Service-Key`，不要用户 Token |
| GET | `/service/users` | 其他服务的后端拉成员名单：`id`、`name`、`email`、`is_active`、`is_admin`、`avatar_url`。带 `X-Service-Key`，每个密钥每分钟 30 次 |

**个人中心**（`/api/auth/me`，都是 ★）

| 方法 | 路径 | 说明 |
|---|---|---|
| PATCH | `` | 改名 |
| POST | `/password` | 改密码：其他设备退出、所有续期令牌作废，返回当前设备的新控制台令牌 |
| GET | `/sessions` | 已登录的设备，以及每台设备上授权过、仍有效的服务 |
| DELETE | `/sessions/{id}` | 退出某台设备（不能是当前设备） |
| POST | `/sessions/revoke-others` | 退出其他所有设备 |
| GET | `/assistants` | 已连接的 AI 助手：名字、来源域名、访问哪个服务、最近使用时间 |
| DELETE | `/assistants/{id}` | 断开：同意记录和它的续期令牌作废，下次连要重新同意 |
| GET | `/activity` | 自己的登录记录、各服务最近使用时间、统计 |
| POST | `/avatar/upload-url` | 头像直传用的签名 PUT 地址（JPG / PNG / WebP / GIF，5 MB 以内） |
| POST | `/avatar` | 传完后确认，换掉旧头像 |
| DELETE | `/avatar` | 移除头像 |

**管理**（`/api/admin`，需要管理员）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/overview` ★ | 概览：成员统计、12 个月注册、30 天每日活跃、服务使用、24 小时登录失败 |
| GET | `/users` | 成员列表，`search`、`status`（`active` / `disabled` / `admin` / `alumni` / `dormant` ★） |
| GET | `/users/{id}` ★ | 成员详情 + 最近 20 条记录 |
| PUT | `/users/{id}/status` | 停用 / 恢复（不能停用自己） |
| PUT | `/users/{id}/role` ★ | 设 / 撤管理员（不能改自己） |
| PATCH | `/users/{id}` | 改成员的名字，收 `name`（2.4） |
| POST | `/users/{id}/avatar/upload-url`、`/users/{id}/avatar`；DELETE `/users/{id}/avatar` | 替成员换头像、移除头像，流程和自己换一样：先拿签名地址直传，再确认（2.4） |
| GET POST | `/whitelist`；PUT DELETE `/whitelist/{id}` | 校友白名单 |
| GET POST | `/blacklist`；DELETE `/blacklist/{email}` | 黑名单 |
| GET POST | `/redirects`；PUT DELETE `/redirects/{id}` ★ | 回跳地址，一个列表、所有接入方共用（2.3.0 起不再按接入方分）：GET 返回 `builtin`（`.env` 里的，只读）和 `rules`（后台加的）；POST 收 `pattern`、`note`；PUT 改 `enabled` / `note`。OAuth 和旧版登录都按这个列表校验，OAuth 另外不收带 query、fragment 的地址 |
| GET PUT | `/assistants` | AI 助手：GET 返回 `assistants`（内置的）和 `registered`（动态注册的，只列用过的和 30 天内注册的），各带名字、域名、开没开、现在的连接数；PUT `{client_id, enabled}` 开关，两类都行 |
| GET | `/logs` ★ | 操作日志，`action`（`admin` 表示全部管理操作）、`result`（`success` / `failed`）、`search`、`user_id` |

**OAuth / OIDC**（★ 2.1）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/.well-known/openid-configuration` | 发现文档；`/api/.well-known/openid-configuration` 同样可用 |
| GET | `/.well-known/oauth-authorization-server` | 授权服务器元数据（RFC 8414），内容同上，MCP 客户端先找这个（2.3） |
| GET | `/.well-known/jwks.json` | 验签公钥 |
| GET | `/api/oauth/authorize` | 授权：已登录直接带 `code`、`state`、`iss` 跳回；没登录先去登录页，登录完回来；支持 `prompt=none / login / select_account`、`max_age`、`nonce` |
| POST | `/api/oauth/register` | 动态注册（RFC 7591），不用登录，收 JSON；同一 IP 每小时 30 次、全站每天 500 次（2.3） |
| POST | `/api/oauth/token` | `authorization_code`、`refresh_token`、`urn:ietf:params:oauth:grant-type:token-exchange`；接入方用服务密钥认证（Basic 或表单），AI 助手不带密钥（`none`，靠 PKCE） |
| POST | `/api/oauth/revoke` | 作废续期令牌（RFC 7009） |
| GET | `/api/oauth/consent` | 同意页读授权请求：哪个助手、来源域名、访问哪个服务、授权后回到哪里（2.3） |
| POST | `/api/oauth/consent` | 同意页提交 `{query, approve}`，返回要跳去的地址（带 `code` 或 `error=access_denied`）（2.3） |
| GET POST | `/api/oauth/userinfo` | 用户信息 |
| GET | `/api/oauth/logout` | 统一退出：`client_id`、`post_logout_redirect_uri`（要和这个接入方登记的回调地址同源）、`state`、`id_token_hint` |

协议层的错误按 RFC 6749 返回 `{"error", "error_description"}`（说明是英文），不是 LockAuth 自己的错误格式。

元数据、公钥、`/api/oauth/register`、`/token`、`/revoke`、`/userinfo` 允许任意网页跨域调用（不带 cookie），浏览器里跑的 MCP 客户端要用；其他接口照旧只放行 `CORS_ORIGINS`。

## 私人 AI 助手（2.3）

成员用 WorkBuddy、Qoder、Cursor、Codex 等助手直接访问 LockPlan、LockCloud 的 MCP。按 MCP 授权规范（2026-07-28），各服务的 MCP 是资源服务器，LockAuth 是授权服务器。

- **助手怎么注册**：两种，客户端自己选（我们在元数据里同时公布 `client_id_metadata_document_supported` 和 `registration_endpoint`；支持前者的客户端会优先用前者）。
- **动态注册**（RFC 7591）：WorkBuddy、Qoder、DeepSeek Harness 的插件、Cursor 只会这种。`POST /api/oauth/register` 收 `redirect_uris`（必填，最多 10 个：https 任意主机、http 只许本机回环、桌面应用的自定义协议）、`client_name`（自报，截到 50 字；没填叫「未命名应用」）、`token_endpoint_auth_method`（`none`，或云端工具用的 `client_secret_basic` / `client_secret_post`，这时发密钥，只出现一次，库里只存摘要）、`grant_types`（要有 `authorization_code`）。返回 `dcr-` 开头的 client id。同意页标「名字由应用自己填写，未经核实」，来源显示授权后回到的域名。注册后 30 天没人同意过就作废（记录留着）。PKCE 照样必须。
- **Client ID Metadata Document**：助手用一个 https 地址当 client id，地址上是它的名字和回调地址。**LockAuth 不去取**：服务器在大陆，厂商多半拒绝或跳走（2026-12-02 实测 claude.ai 302），所以只认随代码发布的副本 `services/assistant_clients.json`（来源 [oauth.net 的清单](https://oauth.net/2/client-id-metadata-document/)，25 个）。不在副本里的回 `invalid_client`。管理员可以在后台「AI 助手」里逐个关掉（两类都行）。
- **更新副本**：厂商改了回调地址、或要加新助手时，在能访问外网的机器上取回文档，放进 `assistant_clients.json`，跑 `pytest tests/test_assistants.py`（每一份都要过校验），再发版。校验规则：`client_id` 和地址一致，有 `client_name`、`redirect_uris`；`token_endpoint_auth_method` 是 `none`，或 `token_endpoint_auth_methods_supported` 里有 `none`（如 ChatGPT）。不要从本机或服务器访问 claude.ai，Claude 的两份照现有内容手改。
- **回调地址**：只认助手元数据或注册时登记的（不走「回跳地址」列表），逐字匹配；本机回环 `http://127.0.0.1`、`localhost`、`[::1]` 端口可以不同（RFC 8252 §7.3）。
- **resource**（RFC 8707）：授权时必须带，而且只能是登记过的 MCP 地址（`catalog.py` 的 `mcp_resources`，本机联调加 `MCP_RESOURCES`），否则带 `invalid_target` 跳回。主机大小写、末尾斜杠、默认端口不影响匹配。换令牌、续期时可以不带，带了必须一致。
- **同意页**：同一个人、同一个助手、同一个服务第一次要在 `/consent` 点同意；之后不再问，断开后重新问。`prompt=none` 时没同意过返回 `consent_required`。
- **令牌**：`aud` 是服务的 client id（`lockplan` / `lockcloud`），`client_id` 是助手的元数据地址或 `dcr-` 开头的注册 id，`client_name` 是助手名字（50 字以内），不带 `sid`、`act`。一张令牌只对一个服务有效。助手的令牌不能调 LockAuth 自己的接口（403）。
- **续期**：同意后就发续期令牌（不要求 `offline_access`），规则同上（每次换新、重放整串作废、30 天不用失效、一串最长 90 天）。挂在同意记录上，不挂在浏览器会话上：在 LockAuth 退出某台设备不影响助手；断开、改密码、停用、封禁时失效；管理员关掉这个助手期间不能续期。
- **日志**：`assistant_connect`、`assistant_deny`、`assistant_disconnect`，授权码签发记 `sso_authorize`，`service` 是被访问的服务，`detail` 带助手名字和 client id，动态注册的另带 `verified: false`。

## 令牌

**新版**（2.2.0 起）：RS256 签名，头里带 `kid` 和 `typ: "at+jwt"`（RFC 9068），1 小时。

- 载荷：`iss`、`sub`、`aud`（接入方的 client id；控制台自己是 `lockauth`）、`client_id`、`scope`、`iat`、`nbf`、`exp`、`jti`、`auth_time`、`sid`（设备会话），换出来的令牌还有 `act`。为了兼容，暂时保留 `type: "access"`、`user_id`、`email`、`name`。
- ID 令牌：同一把钥匙签，`typ: "JWT"`、`aud` 是接入方，带 `nonce`、`sid`、`at_hash`，按 scope 带 `name`、`picture`、`is_admin`、`email`、`email_verified`。
- 续期令牌：随机串，库里只存哈希。只有申请了 `offline_access` 才发；30 天不用就失效，一串最长 90 天；每次续期都换新，用过的再出现（10 秒内的并发除外）就整串作废，记一条 `token_reuse`。
- 设备会话：cookie 在生产环境叫 `__Host-lockauth_session`（Secure、httpOnly、SameSite=Lax），30 天不用失效，最长 90 天。退出某台设备，这台设备上授权给各服务的续期令牌一起作废；在 LockAuth 这边，带这个 `sid` 的访问令牌立即失效（各服务本地验签的，最多再活 1 小时）。
- 改账号、管理后台只收 `aud=lockauth` 的令牌（或过渡期的旧令牌）：发给其他服务的令牌泄露了，也改不了账号。
- 改密码、重置密码、停用、封禁：会话和续期令牌全部作废（改密码保留当前设备）。

**旧版**（过渡期）：和 flask-jwt-extended 签出来的一模一样，HS256，`sub` 是字符串形式的用户 ID，带 `type: "access"`、`fresh`、`jti`、`iat`、`nbf`、`exp`，外加 `user_id`、`email`、`name`，7 天。只在旧版 `?redirect_uri=` 回跳和 `/refresh` 里继续签发。`verify-token` 和所有接口新旧两种都认。

改密码 / 重置密码会记下 `users.password_changed_at`，签发时间早于它的令牌一律 401。

## 签名密钥

私钥在 `instance/keys/{kid}.pem`（`SIGNING_KEYS_DIR`），权限 600，不进仓库、不进部署包。第一次启动时自动生成。**这个目录要和数据库一起备份**；丢了的话后端会生成新钥，已发出去的令牌（最多 1 小时）验不过，各服务重新登录即可。

换钥（后端不用重启）：

```bash
python -m scripts.keys list             # 看哪把在签名
python -m scripts.keys rotate           # 生成新钥：立即公开，15 分钟后开始用它签名
python -m scripts.keys retire <旧 kid>  # 新钥签名满 1 小时后撤下旧钥（改名为 .retired，不删除）
```

## 数据库

启动时 `database.migrate()` 做这几件事，都可以重复执行：

- 缺表就建（`redirect_rules`、`sessions`、`oauth_codes`、`oauth_refresh_tokens`、`assistant_grants`、`assistant_switches`、`registered_clients` 是这样建出来的，上线不用手动迁移）；
- `users.password_changed_at`、`auth_logs.service`、`auth_logs.detail`、`redirect_rules.client_id`、`oauth_codes` 和 `oauth_refresh_tokens` 的 `resource`、`audience`、`grant_id` 没有就加（可空列，旧版代码不受影响）；
- 删 180 天前的 `auth_logs`（`AUDIT_RETENTION_DAYS`）、30 天前的验证码，以及过期一周以上的授权码、续期令牌和会话。

## 环境变量

见 `.env.example`。线上 `.env` 的键名和旧版一样，`FLASK_ENV` 仍然认（等同 `APP_ENV`）。

| 变量 | 说明 |
|---|---|
| `APP_ENV` | `production` 时关闭 `/docs` |
| `DATABASE_URL` | 默认 `sqlite:///auth.db`（相对路径放在 `instance/` 下） |
| `JWT_SECRET_KEY` | 旧版 HS256 令牌的密钥。过渡期结束、停用旧令牌之前**不能改**；新版令牌不用它 |
| `MAIL_*` | SMTP（现在是 163 邮箱，计划换阿里云邮件推送，见 `DEPLOY.md`）；`MAIL_SUPPRESS_SEND=true` 时不发信，把验证码写进日志 |
| `CORS_ORIGINS` | 逗号分隔 |
| `ALLOWED_REDIRECT_URIS` | 内置的回跳地址，始终生效，支持 `https://*.funk-and.love`（`*` 只匹配一级子域名）和端口范围 `http://localhost:3000-3010`。临时的地址（本机开发等）在管理后台加，随时开关，不用改这里 |
| `SSO_FRONTEND_URL` | 登录页地址；也是 OIDC 的 `issuer`（除非另设 `OIDC_ISSUER`） |
| `PUBLIC_API_URL` | 外部访问后端的地址，默认生产 `{issuer}/api`、本地 `http://localhost:5000/api` |
| `SERVICE_KEYS` | 接入方的密钥，`lockcloud:<密钥>,lockai:<密钥>,lockplan:<密钥>`。名字就是 OAuth 的 client id：调 `/service/*`、在 `/api/oauth/token` 证明身份都用它 |
| `SIGNING_KEYS_DIR` | 签名私钥目录，默认 `instance/keys` |
| `SESSION_COOKIE_SECURE` | 会话 cookie 是否只走 https，默认生产开、本地关 |
| `MCP_RESOURCES` | 额外的 MCP 地址（本机联调），`http://localhost:5005/api/mcp=lockplan`，逗号分隔；正式地址在 `catalog.py` |
| `OSS_*`、`PUBLIC_FILES_URL` | 头像存储：阿里云 OSS 的 `lock-publicfiles` 桶，`avatars/` 公开可读 |
| `AUDIT_RETENTION_DAYS` | 登录记录保留天数，默认 180 |

## 和旧版相比的行为变化

- **安全修复**
  - 跳转地址校验：旧版的通配符没锚定，`https://cloud.funk-and.love.evil.com` 也能通过；现在按协议、主机、端口逐项比较。
  - 限流：旧版在 nginx 后面拿到的 IP 全是 127.0.0.1，等于所有人共用一个额度；现在读 `X-Real-IP`。
  - 登录：每个 IP 每分钟 20 次；同一邮箱 15 分钟内错 8 次就暂停登录到这 15 分钟结束（登录成功或重置密码会清零）；邮箱不存在时也跑一遍 bcrypt，响应时间不泄露账号是否存在。
  - 验证码：用 `secrets` 生成；同一邮箱 60 秒只能发一次；错 8 次作废该邮箱所有验证码。
  - `whitelist-emails` 以前谁都能看，现在只有管理员。
  - gunicorn 从 `0.0.0.0:5002` 改成 `127.0.0.1:5002`。
- 注册时发验证码会先检查邮箱是否已注册 / 被封禁，不再白发一封信。
- bcrypt 升到 5.x，超过 72 字节的密码显式截断（和旧版实际效果一致）。
- 所有登录、注册、改密码和管理操作都写进 `auth_logs`，控制台和管理后台里能看到。
- 头像归 Auth 管，存在 `lock-publicfiles/avatars/{用户 id}/`。`verify-token` 返回 `avatar_key` 和 `avatar_url`；其他服务要显示别人的头像，后端用 `/service/avatars` 批量取。
