'use client';

import { useCallback, useRef, useState } from 'react';
import { Award, Undo2 } from 'lucide-react';
import { api, type BadgeHolder } from '@/lib/api';
import { BADGES, engraveTime, type BadgeId } from '@/lib/badges';
import { explain } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { useLoader } from '@/lib/hooks';
import { cn } from '@/lib/cn';
import { PageHeader } from '@/components/console/ConsoleShell';
import { Button } from '@/components/ui/Button';
import { ConfirmDialog } from '@/components/ui/Dialog';
import { Avatar, Badge, Empty, Segmented } from '@/components/ui/bits';
import { toast } from '@/components/ui/Toast';

export default function AdminBadgesPage() {
  const [badge, setBadge] = useState<BadgeId>(BADGES[0].value);
  const current = useRef<BadgeId>(badge);
  const [holders, setHolders] = useState<BadgeHolder[] | null>(null);
  const [available, setAvailable] = useState(true);
  const [title, setTitle] = useState('');
  const [revoking, setRevoking] = useState<BadgeHolder | null>(null);

  const fetchAll = useCallback(
    () =>
      api.admin.badges(badge).then(
        (res) => {
          if (badge !== current.current) return; // 切得快时，晚到的那份名单不要
          setHolders(res.holders);
          setAvailable(res.available);
          setTitle(`${res.badge.name} · ${res.badge.title}`);
        },
        (err) => {
          if (badge !== current.current) return;
          toast.error(explain(err).message);
          setHolders((x) => x ?? []);
        },
      ),
    [badge],
  );
  const { loading, reload: load } = useLoader(badge, fetchAll);

  const pick = (value: BadgeId) => {
    if (value === badge) return;
    current.current = value;
    setBadge(value);
    setHolders(null);
    setAvailable(true);
  };

  const toggle = async (holder: BadgeHolder, revoked: boolean) => {
    try {
      const res = await api.admin.setBadgeRevoked(holder.id, revoked);
      toast.success(res.message);
      load();
    } catch (err) {
      toast.error(explain(err).message);
    }
  };

  const kept = holders?.filter((h) => !h.revoked_at).length ?? 0;

  return (
    <div>
      <PageHeader
        eyebrow={title || '纪念徽章'}
        title="纪念徽章"
        description={holders ? `${kept} 人持有。` : undefined}
        actions={!available ? <Badge tone="warn">未配置 {BADGES.find((b) => b.value === badge)?.env}，暂停领取</Badge> : undefined}
      />

      <Segmented value={badge} onChange={pick} options={[...BADGES]} className="mb-4 animate-rise" />

      <div className={cn('card overflow-hidden transition-opacity animate-rise', loading && holders && 'opacity-60')}>
        {holders === null ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 3 }, (_, i) => (
              <div key={i} className="skeleton h-12" />
            ))}
          </div>
        ) : holders.length === 0 ? (
          <Empty title="还没有人领取" />
        ) : (
          <ol className="divide-y divide-line-soft">
            {holders.map((h, i) => (
              <li key={h.id} className={cn('flex flex-col gap-2 px-4 py-3.5 sm:flex-row sm:items-center sm:gap-4 sm:px-5', h.revoked_at && 'opacity-55')}>
                <span className="w-8 shrink-0 font-mono text-[12px] text-fg-ghost tabular">{String(i + 1).padStart(2, '0')}</span>
                <div className="flex min-w-0 flex-1 items-center gap-3">
                  <Avatar name={h.user?.name ?? '?'} size={30} />
                  <div className="min-w-0">
                    <p className="truncate text-[14px] text-fg">{h.user?.name ?? '已删除的用户'}</p>
                    <p className="truncate text-[12px] text-fg-faint">{h.user?.email}</p>
                  </div>
                </div>
                <p className="shrink-0 text-[12px] text-fg-ghost">
                  完成 <span className="tabular">{engraveTime(h.earned_at)}</span>
                  <span className="mx-1.5">·</span>
                  领取 <span className="tabular">{formatDate(h.claimed_at, true)}</span>
                </p>
                {h.revoked_at ? (
                  <Button size="sm" variant="ghost" icon={<Award className="size-3.5" />} onClick={() => toggle(h, false)} className="shrink-0 sm:-mr-2">
                    恢复
                  </Button>
                ) : (
                  <Button size="sm" variant="ghost" icon={<Undo2 className="size-3.5" />} onClick={() => setRevoking(h)} className="shrink-0 sm:-mr-2">
                    收回
                  </Button>
                )}
              </li>
            ))}
          </ol>
        )}
      </div>

      <ConfirmDialog
        open={!!revoking}
        onClose={() => setRevoking(null)}
        onConfirm={async () => {
          if (revoking) await toggle(revoking, true);
          setRevoking(null);
        }}
        title="收回这枚徽章？"
        description={revoking?.user ? `${revoking.user.name} 将看不到它，也不能再领。可以随时恢复。` : undefined}
        confirmText="收回"
        danger
      />
    </div>
  );
}
