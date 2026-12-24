/**
 * 纪念徽章的领取码中转。
 *
 * 主站的领取链接是 /badges#c=领取码：码放在 # 后面，不进服务器日志。
 * 没登录时控制台会把人送去登录、只记得路径不记得 #，所以先把码存进当前标签页，
 * 登录回来后 /dashboard/badges 再取出来领取。
 */

/** 发过的徽章，新的在前；env 是后端核对领取码的钥匙 */
export const BADGES = [
  { value: 'christmas-2026', label: '圣诞 2026', env: 'XM26_BADGE_KEY' },
  { value: 'halloween-2026', label: '万圣夜 2026', env: 'HW26_BADGE_KEY' },
] as const;
export type BadgeId = (typeof BADGES)[number]['value'];

/** 徽章页里某一枚的地址 */
export const badgeHref = (badge: string) => `/dashboard/badges?badge=${encodeURIComponent(badge)}`;

const PENDING_KEY = 'lockauth:badge-claim';

export function stashClaim(code: string) {
  try {
    window.sessionStorage.setItem(PENDING_KEY, code);
  } catch {
    /* 存不了就只能手动粘贴 */
  }
}

/** 有没有待领取的码（只看不取） */
export function hasPendingClaim(): boolean {
  try {
    return !!window.sessionStorage.getItem(PENDING_KEY);
  } catch {
    return false;
  }
}

/** 取出待领取的码；取一次就清掉 */
export function takeClaim(): string | null {
  try {
    const code = window.sessionStorage.getItem(PENDING_KEY);
    window.sessionStorage.removeItem(PENDING_KEY);
    return code;
  } catch {
    return null;
  }
}

/** 从 #c=… 里读领取码 */
export function claimFromHash(hash: string): string | null {
  const code = new URLSearchParams(hash.replace(/^#/, '')).get('c');
  return code?.trim() || null;
}

/** 徽章上刻的时间：2026.10.29 15:14（北京时间） */
export function engraveTime(iso: string | null): string {
  if (!iso) return '';
  const date = new Date(`${iso}Z`);
  const bj = new Date(date.getTime() + 8 * 3600_000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${bj.getUTCFullYear()}.${pad(bj.getUTCMonth() + 1)}.${pad(bj.getUTCDate())} ${pad(bj.getUTCHours())}:${pad(bj.getUTCMinutes())}`;
}
