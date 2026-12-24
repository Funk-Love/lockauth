/**
 * 后端接口。所有请求都走这里：自动带上访问令牌，错误统一成 ApiError。
 *
 * 登录状态是后端设的 httpOnly cookie（这台设备的会话），浏览器自动带；
 * 访问令牌（1 小时）只放在内存里，由 lib/auth.tsx 管理，过期前凭 cookie 换新。
 */

/** 2.2.0 以前的控制台把 7 天的令牌存在 localStorage 的这个键里；现在只用来清掉残留 */
export const LEGACY_TOKEN_KEY = 'auth_token';

export const API_BASE = (
  process.env.NEXT_PUBLIC_API_URL ||
  (process.env.NODE_ENV === 'development' ? 'http://localhost:5000/api' : '/api')
).replace(/\/$/, '');

// ---------------------------------------------------------------- 类型

export interface User {
  id: number;
  email: string;
  name: string;
  created_at: string;
  last_login: string | null;
  is_active: boolean;
  is_admin: boolean;
  avatar_url?: string | null;
}

export interface AuthLog {
  id: number;
  action: string;
  ip_address: string | null;
  user_agent: string | null;
  success: boolean;
  error_code: string | null;
  error_message: string | null;
  service: string | null;
  created_at: string;
  user_id?: number | null;
  email?: string | null;
  user_name?: string | null;
  detail?: Record<string, unknown> | null;
}

export interface Pagination {
  page: number;
  per_page: number;
  total: number;
  pages: number;
}

export interface Activity {
  logs: AuthLog[];
  services: Record<string, string>;
  stats: { logins_30d: number; member_days: number; is_alumni: boolean };
}

export interface Overview {
  users: {
    total: number;
    active: number;
    disabled: number;
    admins: number;
    alumni: number;
    never_logged_in: number;
    new_30d: number;
    active_7d: number;
    active_30d: number;
  };
  whitelist: { total: number; registered: number };
  blacklist: { total: number };
  registrations: { month: string; count: number }[];
  registrations_before: number;
  daily_active: { date: string; users: number }[];
  services: Record<string, number>;
  failed_logins_24h: number;
  tracking_since: string | null;
}

export interface Device {
  id: string;
  current: boolean;
  created_at: string;
  last_seen_at: string;
  ip_address: string | null;
  user_agent: string | null;
  /** 在这台设备上授权过、现在仍有效的服务 */
  services: string[];
}

/** 已连接的 AI 助手：一个助手访问一个服务一条 */
export interface ConnectedAssistant {
  id: number;
  name: string;
  /** 内置清单里的：元数据所在的域名；动态注册的：授权后回到的域名，本机是 localhost */
  host: string;
  /** 动态注册的名字是它自报的 */
  verified: boolean;
  /** 服务短名：plan / cloud */
  service: string;
  created_at: string;
  last_used_at: string;
}

/** 同意页要显示的授权请求 */
export interface ConsentInfo {
  assistant: { name: string; host: string; verified: boolean };
  service: { key: string; name: string };
  /** 授权后回到哪里：域名，本机是 localhost，自定义协议是 "xxx://" */
  redirect_host: string;
  user: { id: number; name: string; email: string };
  /** 没登录时，登录完回到这里 */
  authorize_url: string;
}

/** 内置的 AI 助手（清单随版本发布，管理员只能开关） */
export interface BuiltinAssistant {
  client_id: string;
  name: string;
  host: string;
  enabled: boolean;
  /** 现在连着多少人次 */
  connected: number;
}

/** 动态注册的 AI 工具（名字是它自报的） */
export interface RegisteredAssistant extends BuiltinAssistant {
  created_at: string;
  /** 有没有人同意过；没有的注册 30 天后作废 */
  used: boolean;
}

export interface WhitelistEntry {
  id: number;
  email: string;
  name: string | null;
  note: string | null;
  added_by: number;
  added_at: string;
  adder: { id: number; name: string; email: string } | null;
  registered: boolean;
}

export interface RedirectRule {
  id: number;
  pattern: string;
  note: string | null;
  enabled: boolean;
  added_by: number;
  added_at: string;
  updated_at: string;
  adder: { id: number; name: string; email: string } | null;
}

export interface BlacklistEntry {
  id: number;
  email: string;
  reason: string | null;
  blocked_by: number;
  blocked_at: string;
  blocker: { id: number; name: string; email: string } | null;
}

export interface MemberBadge {
  badge: string;
  name: string;
  title: string;
  description: string;
  earned_at: string | null;
  claimed_at: string;
  /** 第几位领到 */
  serial: number | null;
}

export interface BadgeHolder {
  id: number;
  user: { id: number; name: string; email: string } | null;
  earned_at: string | null;
  claimed_at: string;
  revoked_at: string | null;
  revoker: { id: number; name: string; email: string } | null;
}

export interface AvatarResult {
  success: boolean;
  has_avatar: boolean;
  avatar_url: string | null;
}

// ---------------------------------------------------------------- 请求

export class ApiError extends Error {
  code: string;
  status: number;
  details?: Record<string, unknown>;

  constructor(code: string, message: string, status: number, details?: Record<string, unknown>) {
    super(message);
    this.code = code;
    this.status = status;
    this.details = details;
  }

  get field(): string | undefined {
    const f = this.details?.field;
    return typeof f === 'string' ? f : undefined;
  }

  get retryAfter(): number | undefined {
    const r = this.details?.retry_after;
    return typeof r === 'number' ? r : undefined;
  }
}

// ---------------------------------------------------------------- 内存里的访问令牌

let accessToken: string | null = null;
let refresher: (() => Promise<string | null>) | null = null;

export function setAccessToken(token: string | null) {
  accessToken = token;
}

/** 401 时调它换一张新令牌再重试一次（由 AuthProvider 注册） */
export function setTokenRefresher(fn: (() => Promise<string | null>) | null) {
  refresher = fn;
}

export function clearLegacyToken() {
  try {
    window.localStorage.removeItem(LEGACY_TOKEN_KEY);
  } catch {
    /* 隐私模式等情况下读写不了，忽略 */
  }
}

type Query = Record<string, string | number | boolean | null | undefined>;

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  query?: Query;
  /** 不传就用内存里的；传 null 表示不带 */
  token?: string | null;
  signal?: AbortSignal;
  /** 内部用：已经续过一次了 */
  retried?: boolean;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, query, signal } = options;
  const token = options.token === undefined ? accessToken : options.token;

  let url = `${API_BASE}${path}`;
  if (query) {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) {
      if (v !== undefined && v !== null && v !== '') params.set(k, String(v));
    }
    const qs = params.toString();
    if (qs) url += `?${qs}`;
  }

  const headers: Record<string, string> = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (token) headers.Authorization = `Bearer ${token}`;

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
      // 会话 cookie 靠它带上；生产环境前后端同源，本地是 localhost 的不同端口
      credentials: 'include',
    });
  } catch (err) {
    if ((err as Error)?.name === 'AbortError') throw err;
    throw new ApiError('NETWORK_ERROR', '无法连接网络', 0);
  }

  let data: unknown = null;
  const text = await response.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }

  // 令牌过期（比如电脑睡了一觉）：凭会话换一张新的，重试一次
  if (response.status === 401 && token && options.token === undefined && !options.retried && refresher) {
    const fresh = await refresher();
    if (fresh) return request<T>(path, { ...options, retried: true });
  }

  if (!response.ok) {
    const err = (data as { error?: { code?: string; message?: string; details?: Record<string, unknown> } })?.error;
    const apiError = new ApiError(
      err?.code || `HTTP_${response.status}`,
      err?.message || (response.status >= 500 ? '服务暂时不可用，请稍后再试' : '请求失败'),
      response.status,
      err?.details,
    );
    if (response.status === 401 && token && typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('lockauth:unauthorized', { detail: apiError }));
    }
    throw apiError;
  }
  return data as T;
}

// ---------------------------------------------------------------- 认证

export interface SessionResponse {
  success: boolean;
  message?: string;
  token: string;
  expires_in: number;
  user: User;
  redirect_url?: string;
}

export const api = {
  login: (email: string, password: string, redirect_uri?: string | null) =>
    request<SessionResponse>('/auth/login', {
      method: 'POST',
      body: { email, password, redirect_uri: redirect_uri || undefined },
      token: null,
    }),

  sendCode: (email: string, purpose: 'register' | 'reset_password') =>
    request<{ success: boolean; expires_in: number; resend_after?: number; is_whitelisted?: boolean }>(
      '/auth/send-code',
      { method: 'POST', body: { email, purpose }, token: null },
    ),

  checkWhitelist: (email: string) =>
    request<{
      success: boolean;
      is_whitelisted: boolean;
      is_zju_email?: boolean;
      whitelist_info?: { name: string | null; note: string | null };
    }>('/auth/check-whitelist', { method: 'POST', body: { email }, token: null }),

  register: (data: { email: string; password: string; name: string; code: string; redirect_uri?: string | null }) =>
    request<{ success: boolean; message: string; user: User; redirect_url?: string }>('/auth/register', {
      method: 'POST',
      body: { ...data, redirect_uri: data.redirect_uri || undefined },
      token: null,
    }),

  resetPassword: (data: { email: string; password: string; code: string }) =>
    request<{ success: boolean; message: string }>('/auth/reset-password', { method: 'POST', body: data, token: null }),

  me: (token?: string | null) => request<{ success: boolean; user: User }>('/auth/me', { token }),

  /** 凭这台设备的会话 cookie 换一张控制台令牌；没登录是 401 */
  session: () => request<SessionResponse>('/auth/session', { method: 'POST', token: null }),

  logout: () => request<{ success: boolean }>('/auth/logout', { method: 'POST', token: null }),

  devices: () => request<{ success: boolean; sessions: Device[] }>('/auth/me/sessions'),

  revokeDevice: (id: string) => request<{ success: boolean }>(`/auth/me/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  revokeOtherDevices: () => request<{ success: boolean }>('/auth/me/sessions/revoke-others', { method: 'POST' }),

  assistants: () => request<{ success: boolean; assistants: ConnectedAssistant[] }>('/auth/me/assistants'),

  disconnectAssistant: (id: number) => request<{ success: boolean }>(`/auth/me/assistants/${id}`, { method: 'DELETE' }),

  /** 同意页：query 是授权请求原样的参数，凭会话 cookie 认人 */
  consentInfo: (query: string) =>
    request<{ success: boolean } & ConsentInfo>(`/oauth/consent?${query}`, { token: null }),

  consentDecide: (query: string, approve: boolean) =>
    request<{ success: boolean; redirect: string }>('/oauth/consent', {
      method: 'POST',
      body: { query, approve },
      token: null,
    }),

  authorize: (redirect_uri: string) =>
    request<{ success: boolean; redirect_url: string; service: string | null; token: string }>('/auth/sso/authorize', {
      method: 'POST',
      body: { redirect_uri },
    }),

  myAvatar: (style: 'avatarsm' | 'avatarmd' | 'avatarlg' = 'avatarmd') =>
    request<AvatarResult>('/auth/me/avatar', { query: { style } }),

  avatars: (user_ids: number[], style: 'avatarsm' | 'avatarmd' = 'avatarsm') =>
    request<{ success: boolean; avatars: Record<string, AvatarResult> }>('/auth/avatars', {
      method: 'POST',
      body: { user_ids, style },
    }),

  avatarUploadUrl: (content_type: string, size: number) =>
    request<{ success: boolean; upload_url: string; key: string; headers: Record<string, string> }>(
      '/auth/me/avatar/upload-url',
      { method: 'POST', body: { content_type, size } },
    ),

  confirmAvatar: (key: string) =>
    request<{ success: boolean; user: User }>('/auth/me/avatar', { method: 'POST', body: { key } }),

  removeAvatar: () => request<{ success: boolean; user: User }>('/auth/me/avatar', { method: 'DELETE' }),

  updateProfile: (name: string) =>
    request<{ success: boolean; user: User }>('/auth/me', { method: 'PATCH', body: { name } }),

  changePassword: (current_password: string, new_password: string) =>
    request<{ success: boolean; message: string; token?: string; user: User }>('/auth/me/password', {
      method: 'POST',
      body: { current_password, new_password },
    }),

  activity: (limit = 30) => request<{ success: boolean } & Activity>('/auth/me/activity', { query: { limit } }),

  badges: () => request<{ success: boolean; badges: MemberBadge[] }>('/auth/me/badges'),

  claimBadge: (code: string) =>
    request<{ success: boolean; new: boolean; message: string; badge: MemberBadge }>('/auth/me/badges/claim', {
      method: 'POST',
      body: { code },
    }),

  // -------------------------------------------------------------- 管理
  admin: {
    overview: () => request<{ success: boolean } & Overview>('/admin/overview'),

    users: (q: { page?: number; per_page?: number; search?: string; status?: string }) =>
      request<{ success: boolean; users: User[]; pagination: Pagination }>('/admin/users', { query: q }),

    user: (id: number) =>
      request<{ success: boolean; user: User & { is_blacklisted: boolean }; recent: AuthLog[] }>(`/admin/users/${id}`),

    setStatus: (id: number, is_active: boolean) =>
      request<{ success: boolean; user: User }>(`/admin/users/${id}/status`, { method: 'PUT', body: { is_active } }),

    setRole: (id: number, is_admin: boolean) =>
      request<{ success: boolean; user: User }>(`/admin/users/${id}/role`, { method: 'PUT', body: { is_admin } }),

    /** 管理员代改成员的名字和头像（头像同样是直传：要地址、PUT、确认） */
    rename: (id: number, name: string) =>
      request<{ success: boolean; user: User }>(`/admin/users/${id}`, { method: 'PATCH', body: { name } }),

    avatarUploadUrl: (id: number, content_type: string, size: number) =>
      request<{ success: boolean; upload_url: string; key: string; headers: Record<string, string> }>(
        `/admin/users/${id}/avatar/upload-url`,
        { method: 'POST', body: { content_type, size } },
      ),

    confirmAvatar: (id: number, key: string) =>
      request<{ success: boolean; user: User }>(`/admin/users/${id}/avatar`, { method: 'POST', body: { key } }),

    removeAvatar: (id: number) => request<{ success: boolean; user: User }>(`/admin/users/${id}/avatar`, { method: 'DELETE' }),

    whitelist: (q: { page?: number; per_page?: number; search?: string }) =>
      request<{ success: boolean; whitelist: WhitelistEntry[]; pagination: Pagination }>('/admin/whitelist', { query: q }),

    addWhitelist: (data: { email: string; name?: string; note?: string }) =>
      request<{ success: boolean; whitelist: WhitelistEntry }>('/admin/whitelist', { method: 'POST', body: data }),

    updateWhitelist: (id: number, data: { name?: string; note?: string }) =>
      request<{ success: boolean; whitelist: WhitelistEntry }>(`/admin/whitelist/${id}`, { method: 'PUT', body: data }),

    removeWhitelist: (id: number) =>
      request<{ success: boolean }>(`/admin/whitelist/${id}`, { method: 'DELETE' }),

    blacklist: (q: { page?: number; per_page?: number }) =>
      request<{ success: boolean; blacklist: BlacklistEntry[]; pagination: Pagination }>('/admin/blacklist', { query: q }),

    addBlacklist: (data: { email: string; reason?: string }) =>
      request<{ success: boolean; blacklist: BlacklistEntry }>('/admin/blacklist', { method: 'POST', body: data }),

    removeBlacklist: (email: string) =>
      request<{ success: boolean }>(`/admin/blacklist/${encodeURIComponent(email)}`, { method: 'DELETE' }),

    redirects: () =>
      request<{ success: boolean; builtin: string[]; rules: RedirectRule[] }>('/admin/redirects'),

    addRedirect: (data: { pattern: string; note?: string }) =>
      request<{ success: boolean; rule: RedirectRule }>('/admin/redirects', { method: 'POST', body: data }),

    updateRedirect: (id: number, data: { note?: string; enabled?: boolean }) =>
      request<{ success: boolean; rule: RedirectRule }>(`/admin/redirects/${id}`, { method: 'PUT', body: data }),

    removeRedirect: (id: number) => request<{ success: boolean }>(`/admin/redirects/${id}`, { method: 'DELETE' }),

    assistants: () =>
      request<{ success: boolean; assistants: BuiltinAssistant[]; registered: RegisteredAssistant[] }>('/admin/assistants'),

    switchAssistant: (clientId: string, enabled: boolean) =>
      request<{ success: boolean }>('/admin/assistants', { method: 'PUT', body: { client_id: clientId, enabled } }),

    badges: (badge: string) =>
      request<{ success: boolean; badge: Omit<MemberBadge, 'earned_at' | 'claimed_at' | 'serial'>; holders: BadgeHolder[]; available: boolean }>(
        '/admin/badges',
        { query: { badge } },
      ),

    setBadgeRevoked: (id: number, revoked: boolean) =>
      request<{ success: boolean; message: string }>(`/admin/badges/${id}/revoked`, { method: 'PUT', query: { revoked } }),

    logs: (q: { page?: number; per_page?: number; action?: string; search?: string; result?: string; user_id?: number }) =>
      request<{ success: boolean; logs: AuthLog[]; pagination: Pagination }>('/admin/logs', { query: q }),
  },
};

/** 读 JWT 的过期时间（毫秒），读不出返回 null */
export function tokenExpiry(token: string): number | null {
  try {
    const part = token.split('.')[1];
    const json = atob(part.replace(/-/g, '+').replace(/_/g, '/'));
    const payload = JSON.parse(json) as { exp?: number };
    return payload.exp ? payload.exp * 1000 : null;
  } catch {
    return null;
  }
}
