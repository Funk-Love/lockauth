'use client';

import { useSearchParams } from 'next/navigation';
import { API_BASE } from '@/lib/api';

const SERVICE_BY_HOST: Record<string, string> = {
  'cloud.funk-and.love': 'LockCloud',
  'ai.funk-and.love': 'LockAI',
  'plan.funk-and.love': 'LockPlan',
  'games.funk-and.love': 'LockGames',
  'music.funk-and.love': 'LockMusic',
  'funk-and.love': 'Funk & Love 主页',
  'www.funk-and.love': 'Funk & Love 主页',
};

/** OAuth 接入方（和后端 services/catalog.py 一致） */
const SERVICE_BY_CLIENT: Record<string, string> = {
  lockcloud: 'LockCloud',
  lockai: 'LockAI',
  lockplan: 'LockPlan',
  lockgames: 'LockGames',
  lockmusic: 'LockMusic',
};

export function serviceFromUrl(url: string | null): string | null {
  if (!url) return null;
  try {
    const host = new URL(url).hostname;
    if (SERVICE_BY_HOST[host]) return SERVICE_BY_HOST[host];
    if (host === 'localhost' || host === '127.0.0.1') return '本地开发环境';
    return host;
  } catch {
    return null;
  }
}

/** 站内跳转只接受以 / 开头的相对路径，防止被拿来跳到外站 */
export function safeNext(next: string | null): string | null {
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) return null;
  return next;
}

/**
 * OAuth 授权接口让用户先来登录，登录完回到 continue 地址拿授权码。
 * 只接受指向我们自己授权接口的地址，防止被拿来跳到外站。
 */
export function safeContinue(raw: string | null): string | null {
  if (!raw || typeof window === 'undefined') return null;
  try {
    const target = new URL(raw, window.location.origin);
    const expected = new URL(`${API_BASE}/oauth/authorize`, window.location.origin);
    if (target.origin !== expected.origin || target.pathname !== expected.pathname) return null;
    return target.toString();
  } catch {
    return null;
  }
}

export type EntryMode = 'reauth' | 'choose' | null;

/** 入口页共用的参数：从哪个服务来、登录后回哪里 */
export function useEntryParams() {
  const params = useSearchParams();
  // 旧版：?redirect_uri=，登录后带着令牌跳回
  const redirectUri = params.get('redirect_uri');
  // 新版：?continue=（OAuth 授权接口），登录后回去拿授权码
  const continueUrl = safeContinue(params.get('continue'));
  const clientId = continueUrl ? params.get('client_id') : null;
  const rawMode = params.get('mode');
  const mode: EntryMode = continueUrl && (rawMode === 'reauth' || rawMode === 'choose') ? rawMode : null;
  const next = safeNext(params.get('next'));
  const email = params.get('email') ?? '';
  const service = (clientId && SERVICE_BY_CLIENT[clientId]) || serviceFromUrl(redirectUri);
  const signedOut = params.get('signed_out') === '1';

  /** 在入口页之间切换时带上同样的参数 */
  const link = (path: string, extra?: Record<string, string>) => {
    const q = new URLSearchParams();
    if (redirectUri) q.set('redirect_uri', redirectUri);
    if (continueUrl) q.set('continue', continueUrl);
    if (clientId) q.set('client_id', clientId);
    if (next) q.set('next', next);
    for (const [k, v] of Object.entries(extra ?? {})) if (v) q.set(k, v);
    const qs = q.toString();
    return qs ? `${path}?${qs}` : path;
  };

  return { redirectUri, continueUrl, clientId, mode, next, email, service, signedOut, link };
}
