'use client';

import { useCallback, useEffect, useState } from 'react';
import { Monitor, Smartphone, TabletSmartphone } from 'lucide-react';
import { api, type Device } from '@/lib/api';
import { explain } from '@/lib/errors';
import { maskIp, parseUserAgent, relativeTime, SERVICE_META } from '@/lib/format';
import { useNow } from '@/lib/hooks';
import { Button } from '@/components/ui/Button';
import { ConfirmDialog } from '@/components/ui/Dialog';
import { Badge } from '@/components/ui/bits';
import { toast } from '@/components/ui/Toast';

const TONE: Record<string, 'warn' | 'brass' | 'lilac'> = { ai: 'warn', cloud: 'brass', plan: 'lilac' };

function KindIcon({ kind }: { kind: string }) {
  const cls = 'size-[18px]';
  if (kind === 'mobile') return <Smartphone className={cls} />;
  if (kind === 'tablet') return <TabletSmartphone className={cls} />;
  return <Monitor className={cls} />;
}

/** 已登录的设备：每台设备一个会话，退出后在这台设备上授权的服务也一起失效 */
export function DeviceList({ onChange }: { onChange?: () => void }) {
  const now = useNow();
  const [devices, setDevices] = useState<Device[] | null>(null);
  const [removing, setRemoving] = useState<Device | 'others' | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await api.devices();
      setDevices(res.sessions);
    } catch (err) {
      toast.error(explain(err).message);
      setDevices((x) => x ?? []);
    }
  }, []);

  useEffect(() => {
    let alive = true;
    api
      .devices()
      .then((res) => alive && setDevices(res.sessions))
      .catch((err) => {
        if (!alive) return;
        toast.error(explain(err).message);
        setDevices([]);
      });
    return () => {
      alive = false;
    };
  }, []);

  if (devices === null) return <div className="skeleton h-28" />;
  const others = devices.filter((d) => !d.current).length;

  return (
    <>
      <ul className="card divide-y divide-line-soft">
        {devices.map((d) => {
          const device = parseUserAgent(d.user_agent);
          return (
            <li key={d.id} className="flex items-center gap-3.5 px-4 py-3.5 sm:px-5">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-full border border-line bg-surface text-fg-soft">
                <KindIcon kind={device.kind} />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="text-[14px] text-fg">{device.label}</span>
                  {d.current && <Badge tone="accent">当前设备</Badge>}
                  {d.services.map((s) => (
                    <Badge key={s} tone={TONE[s] ?? 'neutral'}>
                      {SERVICE_META[s]?.name ?? s}
                    </Badge>
                  ))}
                </div>
                <p className="mt-1 text-[12.5px] text-fg-ghost">
                  <span className="font-mono tabular">{maskIp(d.ip_address)}</span>
                  {' · '}
                  <span data-now={now}>{d.current ? '正在使用' : `活跃于${relativeTime(d.last_seen_at, now)}`}</span>
                </p>
              </div>
              {!d.current && (
                <Button size="sm" variant="ghost" className="-mr-2 hover:text-danger" onClick={() => setRemoving(d)}>
                  退出
                </Button>
              )}
            </li>
          );
        })}
      </ul>
      {others > 1 && (
        <div className="mt-3 flex justify-end">
          <Button size="sm" variant="ghost" className="hover:text-danger" onClick={() => setRemoving('others')}>
            退出其他所有设备
          </Button>
        </div>
      )}

      <ConfirmDialog
        open={!!removing}
        onClose={() => setRemoving(null)}
        danger
        title={removing === 'others' ? '退出其他所有设备？' : `退出 ${removing ? parseUserAgent(removing.user_agent).label : ''}？`}
        description="这些设备上的 Funk & Love 服务也会退出登录。"
        confirmText="退出"
        onConfirm={async () => {
          if (!removing) return;
          if (removing === 'others') await api.revokeOtherDevices();
          else await api.revokeDevice(removing.id);
          toast.success('已退出');
          await load();
          onChange?.();
        }}
      />
    </>
  );
}
