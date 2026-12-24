'use client';

import { useCallback } from 'react';
import { useRouter } from 'next/navigation';
import type { SessionResponse } from '@/lib/api';
import { useAuth } from '@/lib/auth';
import { useReducedMotion } from '@/lib/hooks';
import { useStage } from './EntranceShell';

/** 登录 / 注册 / 重置成功后的收尾：存会话、锁芯转过去定住、再离开 */
export function useFinish() {
  const router = useRouter();
  const { setSession } = useAuth();
  const stage = useStage();
  const reduced = useReducedMotion();

  return useCallback(
    (session: SessionResponse, target: { continueUrl?: string | null; next?: string | null }) => {
      setSession(session.token, session.user, session.expires_in);
      stage.succeed();
      const go = () => {
        // 新版：回到授权接口拿授权码；旧版：带着令牌跳回
        const away = target.continueUrl || session.redirect_url;
        if (away) window.location.assign(away);
        else router.replace(target.next || '/dashboard');
      };
      // 留一拍给那个"定住"的瞬间
      setTimeout(go, reduced ? 150 : 950);
    },
    [router, setSession, stage, reduced],
  );
}
