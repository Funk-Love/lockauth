# 各产品对 LockAuth 的需求

接入方在这里提需求，LockAuth 做完后在条目下写上"已上线"和实际接口。

---

## 8. 圣诞 2026 纪念徽章（主站圣诞版提，2026-12-25）· 已上线（2026-12-25，2.5.0）

主站圣诞版八盏灯全部点亮、插上插头后生成领取码，带着它登录 LockAuth 领「圣诞 2026 · The One」。

**领取链接**：`https://auth.funk-and.love/badges#c=XM26-XXXXX-XXXXX-XXXXX-XXXXX`，流程和万圣节那枚一样（第 2 条）。

- 接口路径和返回格式不变，`GET /api/admin/badges?badge=christmas-2026` 看圣诞的名单。格式同 `HW26`，前缀 `XM26`，时间从 2026-12-01 00:00（北京时间）算，钥匙是 `.env` 的 `XM26_BADGE_KEY`，由主站 `_source/badge_key.py` 算出。某一枚没配钥匙时，只关那一枚。
- 两枚可以同时持有，徽章页切换；已有徽章的人也能手动粘贴领取码。管理后台分开看名单、分开收回。

**接下来（在主站）**：LockAuth 上线后把 `lib/december/config.ts` 的 `BADGE_CLAIM_URL` 改成 `"https://auth.funk-and.love/badges"` 重新部署。不要提前：没更新时圣诞码会提示「这个领取码对不上」。

---

## 7. LockGames 已切到 OIDC（LockGames 告知，2026-12-16）· 旧协议可以排期删

**上线时间**：2026-12-16 23:07，和搬到 link-ai 一起上线（隧道 23004 / 25004）。按交接的约定，**2026-12-23 以后** LockAuth 可以删掉旧协议（`?redirect_uri=` 带回令牌、7 天 HS256、`verify-token`）。

**LockGames 现在怎么用 LockAuth**：授权码 + PKCE，client `lockgames`，`client_secret_basic`（密钥是 `SERVICE_KEYS` 里 `lockgames:` 那把），scope `openid profile email`，回调 `https://games.funk-and.love/api/auth/callback`（在内置的 `*.funk-and.love` 里，没有登记）。发现文档、换令牌走公网 `https://auth.funk-and.love`；头像同步照旧调 `127.0.0.1:5002/api/auth/service/avatars`（同机）。LockGames 代码里已经没有 `verify-token`、`redirect_uri=`、`/api/auth/sso`。

**验收**：切换后从公网测过登录入口跳到 `/api/oauth/authorize`、取消登录和乱填 code 都回到 LockGames 给出提示；真人在浏览器里完整登录一遍由用户做。

---

## 6. LockMusic 的 MCP 接入（LockMusic 提，2026-12-11）· LockAuth 部分已上线（2026-12-11，2.3.2）

**LockAuth 做的**：`catalog.py` 里 LockMusic 登记 MCP 地址 `https://music.funk-and.love/api/mcp`，AI 助手（内置的和动态注册的）带这个 resource 授权，拿到 `aud=lockmusic` 的令牌；LockAI 的 `exchange_to` 加 `lockmusic`，可以代用户换 LockMusic 的令牌（带 `act.sub=lockai`）。LockMusic 2.3.1 已登记为接入方，密钥已在 `SERVICE_KEYS`。本机联调 LockAuth 时用 `MCP_RESOURCES=http://localhost:3006/api/mcp=lockmusic`。

**接下来（不在 LockAuth）**：LockMusic 线上开 `MCP_OAUTH=1` 并换新的 nginx 配置；LockAI 在 `backend/connectors.json` 加 LockMusic 连接器，首页支持 `?q=` 预填输入框。细节见 LockMusic 给的 `MCP-HANDOFF.md`。

---

## 5. 私人 AI 助手接入各服务的 MCP（LockPlan 提，2026-12-02）· 已上线（2026-12-02，2.3.0），待验收

**场景**：成员想用自己的 AI 助手（WorkBuddy、Qoder、DeepSeek Harness、Cursor、Codex、Claude 等）直接查和改 LockPlan、LockCloud。两边都已经有 MCP 入口（`https://plan.funk-and.love/api/mcp`、`https://cloud.funk-and.love/api/mcp`），而且已经认 LockAuth 签给自己的访问令牌（RS256，`typ=at+jwt`，`aud=lockplan` / `lockcloud`，本地用 JWKS 验签）。缺的只是这些助手怎么拿到令牌。

LockPlan 那边已做完、用 `MCP_OAUTH` 开关关着；LockCloud 的交接在 `lockcloud/MCP_AUTH_HANDOFF.md`。

**定下的方向**：工具留在各服务，授权统一在 LockAuth，按 MCP 官方的授权规范（MCP 服务是资源服务器，LockAuth 是授权服务器）。用户在助手里填上 MCP 地址，助手自己弹出 LockAuth 登录和授权页，点同意就连上，不用复制任何令牌。不经过 LockAI 转发。只考虑上面这些主流客户端，不做设备码、个人令牌。

**需要 LockAuth 补的**

1. **授权服务器元数据**（RFC 8414）：`/.well-known/oauth-authorization-server`，内容和现在的 OIDC 发现文档一致，另加 `registration_endpoint`，`token_endpoint_auth_methods_supported` 里加 `none`。MCP 客户端先找这个地址，找不到才试 `openid-configuration`。
2. **动态客户端注册**（RFC 7591）：助手第一次连接时自己注册，拿到一个 client id。
   - 只收公开客户端（`token_endpoint_auth_method=none`），靠 PKCE（S256）保证安全，不发密钥；
   - 回调地址：本机回环 `http://127.0.0.1:<任意端口>/…`、`http://localhost:<任意端口>/…`（RFC 8252，Claude Code、Codex、Cursor 用这种），以及 https 地址（如 claude.ai 的 `https://claude.ai/api/mcp/auth_callback`）。注册时登记，授权时逐字匹配（回环地址的端口除外）；
   - 注册接口要限流，长期没人授权过的客户端定期清掉。
3. **按资源签令牌**（RFC 8707）：授权和换令牌时带 `resource=https://plan.funk-and.love/api/mcp`，LockAuth 把它对应到服务，签出 `aud=lockplan` 的令牌。不认识的 `resource` 拒绝。一个令牌只对一个服务有效。
4. **授权同意页**：写清「〈客户端自报的名字〉（未验证）想以你的身份访问 LockPlan」，用户点同意才发 code。同一个客户端加同一个服务同意过一次，之后不再问。
5. **令牌**：访问令牌 1 小时，带 `client_id`（RFC 9068，动态注册的那个 id），最好再带 `client_name`，各服务在动态里写「改期 …（Claude Code）」要用。续期令牌沿用现在的规则（每次换新，重放整串作废）。
6. **账号中心「已连接的 AI 助手」**：列出哪个助手连了哪个服务、最近使用时间，可以断开（作废它的续期令牌）。

**各服务要配合的**（LockPlan 已做完待打开；LockCloud 待做。LockAuth 上线后再打开，提前打开会让助手去走一个还走不通的授权流程）

- 受保护资源元数据（RFC 9728）：`/.well-known/oauth-protected-resource/api/mcp`，写明 `resource` 和 `authorization_servers: ["https://auth.funk-and.love"]`。`resource` 要和 LockAuth `catalog.py` 里登记的 MCP 地址逐字一致；`scopes_supported` 里不写 `offline_access`（规范要求）。nginx 要把这个路径转给后端（现在 `/` 走前端）。
- `/api/mcp` 回 401 时，`WWW-Authenticate` 带上 `resource_metadata="…"`，助手据此找到 LockAuth。
- 验令牌照旧（`aud` 是自己）。区分调用方：有 `act` 的是 LockAI 代用户调用；有 `client_name` 的是用户自己的助手，按它显示来源；都没有的是自己网页登录拿到的令牌。助手的令牌不带 `sid`。

**LockAuth 这边（2026-12-02）**：2.3.0 已上线 Lock001。接口细节见 [`backend/README.md`](backend/README.md)「私人 AI 助手」。

照交接做的：动态注册（见下）；授权服务器元数据 `/.well-known/oauth-authorization-server`；公开客户端（`none`，PKCE 只收 S256）；`resource` 对照表签 `aud=lockplan` / `lockcloud`，不认识的回 `invalid_target`；同意页（同一人、同一助手、同一服务同意一次，断开后重问；`prompt=none` 没同意过回 `consent_required`）；令牌带 `client_id`、`client_name`，不带 `act`；账号中心「已连接的 AI 助手」可断开；日志 `assistant_connect` / `assistant_deny` / `assistant_disconnect`，`service` 记被访问的服务，`detail` 带助手名字和 client id。

和交接不同的地方：

- **客户端注册两种都做**（MCP 授权规范 2026-07-28 推荐 Client ID Metadata Document，动态注册标为弃用但保留兼容；两种都支持是规范对这种情况的推荐做法）：
  - **动态注册**（`POST /api/oauth/register`）：国内主流的 WorkBuddy、Qoder、DeepSeek Harness 的插件，还有 Cursor，都只会这一种。client id 是 `dcr-` 开头的随机串；名字是自报的，同意页标「名字由应用自己填写，未经核实」。公开客户端不发密钥；云端的工具（如 WorkBuddy 由腾讯云替用户授权）可以申请 `client_secret_basic` / `client_secret_post`，密钥只在注册响应里出现一次。回调地址：https 任意主机、http 只许本机回环、桌面应用的自定义协议。同一 IP 每小时 30 次、全站每天 500 次；注册后 30 天没人同意过就作废（记录不删）。
  - **内置的 Client ID Metadata Document**：Codex、Claude Code、VS Code 等会优先用这种，client id 是厂商网站上的地址（如 `https://chatgpt.com/oauth/codex/client.json`），名字可信，同意页写明来源域名。**LockAuth 不去厂商网站取元数据**：服务器在大陆，2026-12-02 在 Lock001 上实测取 claude.ai 被 302 跳走。所以随代码发布一份副本（`backend/services/assistant_clients.json`，oauth.net 清单上的 25 个），只认副本里的。厂商改了回调地址时更新副本、重新发版。
  - 管理员在后台「AI 助手」里两类都能逐个关掉。
  - 各服务不用区分：令牌格式一样，`client_id` 是上面两种 id 之一，`client_name` 都有。
- **续期令牌**：用户同意后就发，不要求申请 `offline_access`。续期令牌挂在同意记录上，不挂在浏览器会话上：在 LockAuth 退出某台设备不影响助手；断开、改密码、停用、封禁时失效；管理员关掉某个助手期间不能续期，重新打开后恢复。
- **另外加的**：元数据、令牌、作废、用户信息接口允许任意网页跨域调用（不带 cookie）；LockAuth 所有页面禁止被别的网站嵌入（防止骗点同意按钮）；助手的令牌不能调 LockAuth 自己的接口。

**验收**（LockAuth 上线后，先打开 LockPlan 的 `MCP_OAUTH`）：

1. Codex：`codex mcp add lockplan --url https://plan.funk-and.love/api/mcp`，再 `codex mcp login lockplan`，浏览器弹出 LockAuth，同意后能调 `plan_overview`；
2. Qoder 或 WorkBuddy：在 MCP 配置里只填 `https://plan.funk-and.love/api/mcp`，走动态注册，同意页上标「未经核实」，同意后能调 `plan_overview`；后台「AI 助手」的「自行注册的工具」里出现这一条；
3. 验收只用 Codex 和国内工具，不用 Claude 系列（用户要求，不从自己的机器访问 claude.ai）；
4. 反例：不带 `resource` 或 `resource` 是别的地址被拒；拿 `aud=lockplan` 的令牌调 LockCloud 回 401；在账号中心断开后续期失败；
5. 最后打开 LockCloud，同样走一遍。

**上线后**：LockPlan 打开 `MCP_OAUTH`；LockCloud 照上面「各服务要配合的」三条补上。

---

## 4. 令牌升级：OAuth 2.1 / OpenID Connect（LockCloud、LockAI 提，2026-11-24）· 已上线（2026-11-24，2.2.0）

**需求**：LockCloud 的交接文档（做完后已删）。起因是 LockAI 把用户令牌原样转给 LockCloud 的 MCP 被拒（两边的 `JWT_SECRET_KEY` 不同，已核对哈希）。

**做法**：LockAuth 2.2.0 起成为标准的 OIDC 提供方，协议层用 Authlib。接入说明已交给各服务，接口细节见 [`backend/README.md`](backend/README.md)。

- 发现文档 `/.well-known/openid-configuration`，公钥 `/.well-known/jwks.json`，RS256，头里带 `kid`；
- 授权码 + PKCE（只收 S256），回跳地址里只有 `code`、`state`、`iss`；
- 访问令牌 1 小时，带 `aud`（client id）、`iss`、`scope`、`sid`；ID 令牌带 `nonce`；
- 续期令牌：申请 `offline_access` 才发，每次续期换新，重放就整串作废；改密码、停用、封禁、退出设备都会作废；
- 换令牌（RFC 8693）：LockAI 换给 LockCloud、LockPlan，带 `act`；
- `verify-token`、旧版 `?redirect_uri=` 回跳和 `/refresh` 在过渡期照常可用；
- LockAuth 控制台自己改成设备会话（httpOnly cookie），新增「已登录的设备」。浏览器里存的旧令牌在第一次打开时自动换成会话，用户不会被登出。

**和需求文档不同的地方**：签名用 RS256 而不是 ES256（OIDC 要求必须支持 RS256）；三个接入方都按机密客户端处理，在后端换令牌（三个服务都有后端，令牌不进浏览器）；续期令牌按 `offline_access` 发（OIDC 的标准做法）；续期令牌挂在设备会话上（在 LockAuth 退出某台设备，这台设备上的各服务一起退出）。

**各服务要做的**：按接入说明切换，把回调地址报给 LockAuth 管理员登记。LockAI 需要一把服务密钥（`SERVICE_KEYS` 里加 `lockai:...`）。LockCloud 的 MCP 改成本地用公钥验签，只收 `aud=lockcloud`。

---

## 3. 服务端拉成员名单（LockPlan 提，2026-11-19）· 已上线（2026-11-24，2.2.0）

**背景**：LockPlan 要列全队成员（建计划选人、点名、投票参与人），并区分在校成员和校友、排除已停用的账号。
LockPlan 登录后用的是 LockAuth 签的同一张 token，但后台列名单时没有用户上下文，所以和头像一样走服务之间调用。

**接口**（代码已写好，随下次部署上线）

```
GET https://auth.funk-and.love/api/auth/service/users?style=avatarmd
X-Service-Key: <LOCKAUTH_SERVICE_KEY>
```

```json
{
  "success": true,
  "users": [
    {"id": 12, "name": "林可", "email": "someone@zju.edu.cn", "is_active": true, "is_admin": false,
     "avatar_url": "https://.../avatars/12/xxx.webp?x-oss-process=..."}
  ]
}
```

- 返回全部用户（含已停用的，`is_active: false`），按 `id` 升序，`email` 小写，没头像是 `null`。
- `style` 同 `/service/avatars`，默认 `avatarmd`。每个密钥每分钟 30 次，超了 429；密钥缺少或不对 401。
- LockPlan 那把密钥要加进 LockAuth `.env` 的 `SERVICE_KEYS`（如 `lockplan:<随机串>`），同时配到 LockPlan 的 `LOCKAUTH_SERVICE_KEY`。

**LockPlan 这边的做法**：名单缓存 10 分钟；接口调不通时用本地已有的成员表，不影响使用。

**LockAuth 这边（2026-11-20）**：接口已审，随这次一起部署。LockPlan 已登记（登录页显示「LockPlan」，登录记录标丁香色）。
回跳地址改成管理后台可开关：`https://plan.funk-and.love/auth/callback` 由内置的 `https://*.funk-and.love` 放行；
本机联调要真登录时，管理员在「回跳地址」里加 `http://localhost:3005`（或 `3000-3010`），用完关掉。

---

## 2. 纪念徽章（主站万圣节版提，2026-10-29）· 待上线

主站是静态站，彩蛋全在浏览器里。集齐五颗糖并抓满七只鬼后，浏览器生成领取码，
用户带着它登录 LockAuth 领一枚"万圣夜 2026 · Point 哪 Punch 哪"徽章。

**领取链接**：`https://auth.funk-and.love/badges#c=HW26-XXXXX-XXXXX-XXXXX-XXXXX`。
落地页把码存进当前标签页、转到 `/dashboard/badges`；没登录先登录，回来后自动领取。

**接口**

```
GET  /api/auth/me/badges                 → {"success", "badges": [{badge, name, title, description, earned_at, claimed_at, serial}]}
POST /api/auth/me/badges/claim {code}    → {"success", "new": bool, "message", "badge": {...}}
GET  /api/admin/badges?badge=halloween-2026         → {"success", "badge", "holders": [...], "available"}
PUT  /api/admin/badges/{id}/revoked?revoked=true|false
```

- 领取码格式与算法见 `backend/services/badges.py`，和主站 `lib/halloween/eggs.ts` 的 `badgeCode` 逐字对应；钥匙是 `.env` 的 `HW26_BADGE_KEY`。
- 一个码只能领一次（400 "这个领取码已经被领过了"），每人一枚（再领返回 `new: false`），码不对 400，被收回的 403。每人 10 分钟 10 次。
- 领取记入登录记录（`claim_badge`），本人在"最近活动"里能看到；收回 / 恢复记 `admin.badge_revoke` / `admin.badge_restore`。

---

## 1. 服务端批量查头像（LockCloud 提，2026-09-29）· 已上线

**实际接口**（和下面要的一致）

```
GET https://auth.funk-and.love/api/auth/service/avatars?style=avatarmd
X-Service-Key: <LOCKAUTH_SERVICE_KEY>
```

- 返回 `{"success": true, "users": [{"id", "email", "avatar_url"}]}`，按 `id` 升序，`email` 小写，没头像是 `null`。
- 密钥缺少或不对：401，`{"error": {"code": "AUTH_004", "message": "服务密钥无效"}}`。用户的 Bearer Token 不能代替服务密钥。
- `style` 不认识时按 `avatarmd` 处理（同现有接口）。每个密钥每分钟 30 次，超了 429。
- 密钥在 LockAuth 服务器 `backend/.env` 的 `SERVICE_KEYS` 里，LockCloud 那把由维护者直接给，不进仓库。


**背景**：头像归 LockAuth 管。LockCloud 要在很多地方显示别人的头像（上传者、评论、成员列表），
以前是 LockCloud 自己存一份 `avatar_key`，只在本人登录 LockCloud 时从 `verify-token` 同步，
别人换了头像要等他下次登录才更新。LockCloud 重构后不再存任何头像信息，改成问 LockAuth。

现有的 `/avatar/{id}`、`/avatar/by-email`、`POST /avatars` 要用户的 LockAuth token，
而 LockCloud 登录后拿的是自己的 token（SSO 时换掉了），后端没有 LockAuth token 可用，所以需要一个服务之间调用的入口。

**要的接口**

```
GET /api/auth/service/avatars?style=avatarmd
X-Service-Key: <给 LockCloud 的密钥>
```

```json
{
  "success": true,
  "users": [
    {"id": 12, "email": "someone@zju.edu.cn", "avatar_url": "https://.../avatars/12/xxx.webp?x-oss-process=..."},
    {"id": 13, "email": "other@zju.edu.cn", "avatar_url": null}
  ]
}
```

- 返回全部用户（队里几十到几百人，一次拿全，LockCloud 缓存 5 分钟）。只要 `id`、`email`、`avatar_url` 三个字段，不要别的个人信息。
- `email` 小写。`avatar_url` 就是现在 `avatar.url(key, style)` 的结果，没头像是 `null`；`style` 同现有接口（`avatarsm` / `avatarmd` / `avatarlg`，默认 `avatarmd`）。
- 鉴权：每个接入服务一个密钥，比如环境变量 `SERVICE_KEYS="lockcloud:<随机串>,lockai:<随机串>"`，
  比对用常数时间比较；缺少或不对返回 401（错误格式同 LockAuth 现有的）。只允许服务端调用，不需要 CORS。
- 调用频率很低（每个服务每几分钟一次），不用单独限流；想加的话每个密钥每分钟 30 次足够。

**LockCloud 这边的做法**（供参考，不需要 LockAuth 配合）：后端配 `LOCKAUTH_SERVICE_KEY`，
按邮箱对上自己的用户；接口没上线或调不通时头像显示名字首字，不影响其他功能。

**顺带**：LockAuth 2.0 已经不调 LockCloud 的 `/api/auth/sso-internal/avatar*` 了，LockCloud 这次会把这组接口删掉；
LockCloud 的迁移脚本里读写 LockAuth 库的 `avatars` 子命令也一起删掉，以后不会再碰 LockAuth 的库和头像桶。
