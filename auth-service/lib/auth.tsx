'use client';

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import {
  api,
  ApiError,
  clearLegacyToken,
  setAccessToken,
  setTokenRefresher,
  type SessionResponse,
  type User,
} from '@/lib/api';

type Status = 'loading' | 'authenticated' | 'anonymous';

interface AuthContextValue {
  status: Status;
  user: User | null;
  /** 登录成功后调用：记住令牌和用户（会话 cookie 已经由后端设好） */
  setSession: (token: string, user: User, expiresIn?: number) => void;
  /** 只更新用户信息（改名等），可顺带换新令牌 */
  updateUser: (user: User, token?: string, expiresIn?: number) => void;
  /** 退出这台设备 */
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/** 别的标签页登录、退出时同步 */
const CHANNEL = 'lockauth';

function openChannel(): BroadcastChannel | null {
  return typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel(CHANNEL);
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<Status>('loading');
  const [user, setUser] = useState<User | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pending = useRef<Promise<string | null> | null>(null);
  const channel = useRef<BroadcastChannel | null>(null);
  const renewRef = useRef<() => Promise<string | null>>(async () => null);

  const clear = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    setAccessToken(null);
    setUser(null);
    setStatus('anonymous');
  }, []);

  const apply = useCallback((res: Pick<SessionResponse, 'token' | 'user' | 'expires_in'>) => {
    setAccessToken(res.token);
    setUser(res.user);
    setStatus('authenticated');
    if (timer.current) clearTimeout(timer.current);
    // 过期前 5 分钟换新；最少等 30 秒
    const wait = Math.max(30_000, ((res.expires_in || 3600) - 300) * 1000);
    timer.current = setTimeout(() => {
      void renewRef.current();
    }, wait);
  }, []);

  /** 凭会话 cookie 换一张新令牌；同一时刻只发一次 */
  const renew = useCallback((): Promise<string | null> => {
    if (pending.current) return pending.current;
    pending.current = api
      .session()
      .then((res) => {
        apply(res);
        return res.token;
      })
      .catch((err) => {
        if (err instanceof ApiError && (err.status === 401 || err.status === 403)) clear();
        return null;
      })
      .finally(() => {
        pending.current = null;
      });
    return pending.current;
  }, [apply, clear]);

  useEffect(() => {
    renewRef.current = renew;
  }, [renew]);

  const setSession = useCallback(
    (token: string, nextUser: User, expiresIn = 3600) => {
      apply({ token, user: nextUser, expires_in: expiresIn });
      channel.current?.postMessage('login');
    },
    [apply],
  );

  const updateUser = useCallback(
    (nextUser: User, token?: string, expiresIn = 3600) => {
      if (token) apply({ token, user: nextUser, expires_in: expiresIn });
      else setUser(nextUser);
    },
    [apply],
  );

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      /* 网络不通也先在本地退出 */
    }
    clear();
    channel.current?.postMessage('logout');
  }, [clear]);

  // 启动：看这台设备有没有会话
  useEffect(() => {
    let cancelled = false;
    setTokenRefresher(renew);
    // 2.2.0 以前的控制台把令牌存在浏览器里；那些令牌早已过期，顺手清掉
    clearLegacyToken();
    (async () => {
      try {
        const res = await api.session();
        if (!cancelled) apply(res);
        return;
      } catch (err) {
        if (!(err instanceof ApiError && err.status === 401)) {
          // 网络问题：先按未登录显示，下次打开再试
          if (!cancelled) setStatus('anonymous');
          return;
        }
      }
      if (!cancelled) clear();
    })();
    return () => {
      cancelled = true;
      setTokenRefresher(null);
    };
  }, [apply, clear, renew]);

  useEffect(() => {
    channel.current = openChannel();
    const onMessage = (e: MessageEvent) => {
      if (e.data === 'logout') clear();
      else if (e.data === 'login') void renew();
    };
    const onUnauthorized = () => clear();
    channel.current?.addEventListener('message', onMessage);
    window.addEventListener('lockauth:unauthorized', onUnauthorized);
    return () => {
      channel.current?.removeEventListener('message', onMessage);
      channel.current?.close();
      channel.current = null;
      window.removeEventListener('lockauth:unauthorized', onUnauthorized);
    };
  }, [clear, renew]);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  const value = useMemo<AuthContextValue>(
    () => ({ status, user, setSession, updateUser, logout }),
    [status, user, setSession, updateUser, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth 需要放在 AuthProvider 里');
  return ctx;
}
