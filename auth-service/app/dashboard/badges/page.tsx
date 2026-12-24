'use client';

import { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { Rotate3d, TicketCheck } from 'lucide-react';
import { api, type MemberBadge } from '@/lib/api';
import { useAuth } from '@/lib/auth';
import { badgeHref, engraveTime, hasPendingClaim, takeClaim } from '@/lib/badges';
import { explain } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { cn } from '@/lib/cn';
import { PageHeader } from '@/components/console/ConsoleShell';
import { MedalArt, MedalStage } from '@/components/badge/MedalStage';
import { Button } from '@/components/ui/Button';
import { Spinner } from '@/components/ui/Spinner';
import { inputClass } from '@/components/ui/Field';
import { Empty } from '@/components/ui/bits';
import { toast } from '@/components/ui/Toast';

type Claiming = { state: 'idle' } | { state: 'working' } | { state: 'error'; message: string };

/** 看哪一枚记在地址里（?badge=），首页点进来、刷新都停在那一枚 */
const show = (badge: string) => window.history.replaceState(null, '', badgeHref(badge));

function Badges() {
  const { user } = useAuth();
  const wanted = useSearchParams().get('badge');
  const [badges, setBadges] = useState<MemberBadge[] | null>(null);
  // 带着领取码进来时一开始就是"领取中"
  const [claiming, setClaiming] = useState<Claiming>(() => (hasPendingClaim() ? { state: 'working' } : { state: 'idle' }));
  const [reveal, setReveal] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const [code, setCode] = useState('');
  const [entering, setEntering] = useState(false);
  const started = useRef(false);

  const load = useCallback(() => api.badges().then(
    (res) => setBadges(res.badges),
    (err) => {
      toast.error(explain(err).message);
      setBadges((x) => x ?? []);
    },
  ), []);

  const send = useCallback((value: string) => api.claimBadge(value).then(
    (res) => {
      setBadges((list) => [res.badge, ...(list ?? []).filter((b) => b.badge !== res.badge.badge)]);
      show(res.badge.badge);
      load(); // 从主站直接来领的，名单还没取过，已有的也要补上
      setClaiming({ state: 'idle' });
      setCode('');
      setEntering(false);
      setFlipped(false);
      if (res.new) {
        setReveal((n) => n + 1);
        // 等金章转着飞到位再道喜
        setTimeout(() => toast.success('恭喜，纪念徽章已收入你的账号。'), 2200);
      } else {
        toast.success(res.message);
      }
    },
    (err) => {
      setCode(value);
      setClaiming({ state: 'error', message: explain(err).message });
      load();
    },
  ), [load]);

  const claim = (value: string) => {
    setClaiming({ state: 'working' });
    send(value);
  };

  // 从主站带着领取码过来的：先领，再看
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const pending = takeClaim();
    if (pending) send(pending);
    else load();
  }, [send, load]);

  const badge = badges?.find((b) => b.badge === wanted) ?? badges?.[0];
  const formOpen = entering || claiming.state === 'error';
  const form = (
    <form
      className="space-y-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (code.trim()) claim(code.trim());
      }}
    >
      <label htmlFor="badge-code" className="text-[12.5px] text-fg-faint">领取码</label>
      <div className="flex gap-2">
        <input
          id="badge-code"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          placeholder="XXXX-XXXXX-XXXXX-XXXXX-XXXXX"
          autoFocus={entering}
          autoComplete="off"
          spellCheck={false}
          className={cn(inputClass(claiming.state === 'error'), 'font-mono tracking-wide uppercase placeholder:normal-case')}
        />
        <Button type="submit" variant="secondary" loading={claiming.state === 'working'} disabled={!code.trim()}>
          领取
        </Button>
      </div>
      {claiming.state === 'error' && <p className="text-[12.5px] text-danger">{claiming.message}</p>}
    </form>
  );

  if (badges === null || (claiming.state === 'working' && !badge)) {
    return (
      <div>
        <PageHeader eyebrow="纪念徽章" title="徽章" />
        <div className="mx-auto flex aspect-square w-full max-w-[460px] items-center justify-center text-fg-faint">
          <Spinner className="h-5" />
        </div>
      </div>
    );
  }

  if (!badge) {
    return (
      <div>
        <PageHeader eyebrow="纪念徽章" title="徽章" />
        <div className="card mx-auto max-w-md p-6 animate-rise">
          <Empty title="还没有徽章" className="py-8" />
          {form}
        </div>
      </div>
    );
  }

  const inscription = {
    badge: badge.badge,
    title: badge.title,
    name: badge.name,
    holder: user?.name ?? '',
    serial: badge.serial,
    time: engraveTime(badge.earned_at),
  };

  return (
    <div>
      <PageHeader eyebrow="纪念徽章" title={badge.name} />
      <section className="grid items-center gap-10 lg:grid-cols-[minmax(0,1fr)_340px] lg:gap-14">
        <div className="mx-auto w-full max-w-[520px] animate-fade">
          <MedalStage inscription={inscription} flipped={flipped} onFlip={() => setFlipped((f) => !f)} reveal={reveal} />
          {badges.length > 1 && (
            <div className="flex justify-center gap-3" role="group" aria-label="切换徽章">
              {badges.map((b) => (
                <button
                  key={b.badge}
                  type="button"
                  aria-label={b.name}
                  aria-pressed={b === badge}
                  onClick={() => {
                    if (b === badge) return;
                    setFlipped(false);
                    show(b.badge);
                  }}
                  className="group flex flex-col items-center gap-2.5 rounded-[14px] p-2"
                >
                  <MedalArt
                    badge={b.badge}
                    className={cn(
                      'w-14 transition duration-500 ease-[var(--ease-out)] group-hover:rotate-[-8deg]',
                      b === badge ? 'scale-105' : 'opacity-45 group-hover:opacity-80',
                    )}
                  />
                  {/* 当前这枚下面：两道并行短线 */}
                  <span aria-hidden className={cn('flex flex-col gap-[3px] transition-opacity', b === badge ? 'opacity-100' : 'opacity-0')}>
                    <span className="h-px w-5 bg-fg-soft" />
                    <span className="h-px w-5 bg-accent" />
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="space-y-7 animate-rise [animation-delay:150ms]">
          <div className="space-y-3">
            <p className="text-[12px] tracking-[0.2em] text-fg-faint">{badge.name}</p>
            <h2 className="font-serif-sc text-[30px] leading-tight font-semibold text-fg">{badge.title}</h2>
            <p className="text-[14px] leading-relaxed text-fg-soft">{badge.description}</p>
          </div>
          <dl className="grid grid-cols-2 gap-4 border-t border-line-soft pt-5 text-[13px]">
            {badge.serial && (
              <div>
                <dt className="text-fg-faint">序号</dt>
                <dd className="mt-1 font-mono text-[18px] text-fg tabular">No.{String(badge.serial).padStart(2, '0')}</dd>
              </div>
            )}
            {badge.earned_at && (
              <div>
                <dt className="text-fg-faint">完成于</dt>
                <dd className="mt-1 text-fg tabular">{engraveTime(badge.earned_at)}</dd>
              </div>
            )}
            <div>
              <dt className="text-fg-faint">领取于</dt>
              <dd className="mt-1 text-fg tabular">{formatDate(badge.claimed_at)}</dd>
            </div>
          </dl>
          <div className="flex flex-wrap items-center gap-1">
            <Button variant="ghost" icon={<Rotate3d className="size-4" />} onClick={() => setFlipped((f) => !f)} className="-ml-3">
              {flipped ? '看正面' : '看背面'}
            </Button>
            {!formOpen && (
              <Button variant="ghost" icon={<TicketCheck className="size-4" />} onClick={() => setEntering(true)}>
                输入领取码
              </Button>
            )}
          </div>
          {formOpen && form}
        </div>
      </section>
    </div>
  );
}

export default function BadgesPage() {
  return (
    <Suspense>
      <Badges />
    </Suspense>
  );
}
