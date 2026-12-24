'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { ArrowLeftRight, Bot, CornerDownLeft, Unplug } from 'lucide-react';
import { API_BASE, ApiError, api, type ConsentInfo } from '@/lib/api';
import { explain } from '@/lib/errors';
import { LockMark } from '@/components/brand/LockMark';
import { Button } from '@/components/ui/Button';
import { Avatar } from '@/components/ui/bits';

type State = { kind: 'loading' } | { kind: 'ready'; info: ConsentInfo } | { kind: 'error'; message: string };

/** 授权后回到哪里，说成人话 */
function destination(info: ConsentInfo): string {
  const host = info.redirect_host;
  if (host === 'localhost') return `授权后回到这台电脑上的 ${info.assistant.name}。`;
  if (host.endsWith('://')) return `授权后回到 ${info.assistant.name} 应用。`;
  return `授权后回到 ${host}。`;
}

export function ConsentCard() {
  const query = useSearchParams().toString();
  const [state, setState] = useState<State>({ kind: 'loading' });
  const [avatar, setAvatar] = useState<string | null>(null);
  const [busy, setBusy] = useState<'allow' | 'deny' | null>(null);

  useEffect(() => {
    let alive = true;
    api.consentInfo(query).then(
      (info) => {
        if (!alive) return;
        setState({ kind: 'ready', info });
        api.myAvatar('avatarsm').then((r) => alive && setAvatar(r.avatar_url), () => undefined);
      },
      (err) => {
        if (!alive) return;
        if (err instanceof ApiError && err.status === 401) {
          // 会话过期了：回授权接口，它会先送去登录，登录完再回到这里
          window.location.replace(`${API_BASE}/oauth/authorize?${query}`);
          return;
        }
        setState({ kind: 'error', message: explain(err).message });
      },
    );
    return () => {
      alive = false;
    };
  }, [query]);

  const decide = async (approve: boolean) => {
    setBusy(approve ? 'allow' : 'deny');
    try {
      const res = await api.consentDecide(query, approve);
      window.location.assign(res.redirect);
    } catch (err) {
      setBusy(null);
      setState({ kind: 'error', message: explain(err).message });
    }
  };

  if (state.kind === 'loading') {
    return <div className="skeleton relative h-80 w-full max-w-[400px] rounded-[20px]" />;
  }

  if (state.kind === 'error') {
    return (
      <div className="relative w-full max-w-[400px] animate-rise text-center">
        <LockMark size={56} idle className="mx-auto text-fg-soft" />
        <h1 className="mt-8 font-serif-sc text-[24px] font-semibold text-fg">无法完成授权</h1>
        <p className="mx-auto mt-3 max-w-sm text-[14px] leading-relaxed text-fg-soft">{state.message}</p>
        <p className="mt-2 text-[13px] text-fg-faint">请回到 AI 助手里重新连接。</p>
        <Link
          href="/dashboard"
          className="mt-8 inline-flex h-10 items-center rounded-[11px] border border-line bg-surface-2 px-5 text-[14px] text-fg transition-colors hover:border-line-strong hover:bg-surface-3"
        >
          返回控制台
        </Link>
      </div>
    );
  }

  const { info } = state;
  return (
    <div className="relative w-full max-w-[400px] animate-rise">
      <div className="flex items-center justify-center gap-3 text-fg-soft">
        <span className="flex size-12 items-center justify-center rounded-full border border-line bg-surface-2">
          <Bot className="size-[22px]" />
        </span>
        <ArrowLeftRight className="size-4 text-fg-ghost" aria-hidden />
        <LockMark size={48} idle />
      </div>

      <h1 className="mt-8 text-center font-serif-sc text-[24px] leading-snug font-semibold text-balance text-fg">
        {info.assistant.name} 想访问你的 {info.service.name}
      </h1>
      <p className="mt-2 text-center text-[13px] text-fg-faint">
        {info.assistant.verified ? (
          <>
            来自 <span className="font-mono text-fg-soft">{info.assistant.host}</span>
          </>
        ) : (
          '名字由应用自己填写，未经核实'
        )}
      </p>

      <div className="card mt-7 p-1.5">
        <div className="flex items-center gap-3 rounded-[14px] px-3.5 py-3">
          <Avatar name={info.user.name} src={avatar} size={36} />
          <div className="min-w-0 flex-1">
            <p className="truncate text-[14px] text-fg">{info.user.name}</p>
            <p className="truncate text-[12.5px] text-fg-faint">{info.user.email}</p>
          </div>
        </div>
        <ul className="space-y-3 border-t border-line-soft px-3.5 py-3.5 text-[13.5px] leading-relaxed text-fg-soft">
          <li className="flex gap-3">
            <Bot className="mt-0.5 size-4 shrink-0 text-fg-faint" />
            <span>以你的身份查看和修改 {info.service.name} 里的内容。</span>
          </li>
          <li className="flex gap-3">
            <CornerDownLeft className="mt-0.5 size-4 shrink-0 text-fg-faint" />
            <span>{destination(info)}</span>
          </li>
          <li className="flex gap-3">
            <Unplug className="mt-0.5 size-4 shrink-0 text-fg-faint" />
            <span>
              随时可以在
              <Link href="/dashboard/security" className="mx-1 text-fg underline-offset-4 hover:underline">
                登录与安全
              </Link>
              里断开。
            </span>
          </li>
        </ul>
      </div>

      <div className="mt-6 grid grid-cols-2 gap-3">
        <Button size="lg" loading={busy === 'deny'} disabled={!!busy} onClick={() => decide(false)}>
          拒绝
        </Button>
        <Button variant="primary" size="lg" loading={busy === 'allow'} disabled={!!busy} onClick={() => decide(true)}>
          允许
        </Button>
      </div>
      <p className="mt-4 text-center text-[12px] text-fg-ghost">
        {info.assistant.verified ? '不认识这个请求就点拒绝。' : '确认是你刚刚在用的工具，再点允许。'}
      </p>
    </div>
  );
}
