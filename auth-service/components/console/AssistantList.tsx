'use client';

import { useCallback, useEffect, useState } from 'react';
import { Bot } from 'lucide-react';
import { api, type ConnectedAssistant } from '@/lib/api';
import { explain } from '@/lib/errors';
import { relativeTime, SERVICE_META } from '@/lib/format';
import { useNow } from '@/lib/hooks';
import { Button } from '@/components/ui/Button';
import { ConfirmDialog } from '@/components/ui/Dialog';
import { Badge } from '@/components/ui/bits';
import { toast } from '@/components/ui/Toast';

const TONE: Record<string, 'brass' | 'lilac'> = { cloud: 'brass', plan: 'lilac' };

/** 已连接的 AI 助手：一个助手访问一个服务一条，可以单独断开 */
export function AssistantList({ onChange }: { onChange?: () => void }) {
  const now = useNow();
  const [items, setItems] = useState<ConnectedAssistant[] | null>(null);
  const [removing, setRemoving] = useState<ConnectedAssistant | null>(null);

  const load = useCallback(
    () =>
      api.assistants().then(
        (res) => setItems(res.assistants),
        (err) => {
          toast.error(explain(err).message);
          setItems((x) => x ?? []);
        },
      ),
    [],
  );

  useEffect(() => {
    load();
  }, [load]);

  if (items === null) return <div className="skeleton h-20" />;
  if (items.length === 0) {
    return (
      <p className="card px-4 py-4 text-[13.5px] text-fg-faint sm:px-5">还没有连接 AI 助手。</p>
    );
  }

  const serviceName = (key: string) => SERVICE_META[key]?.name ?? key;

  return (
    <>
      <ul className="card divide-y divide-line-soft">
        {items.map((a) => (
          <li key={a.id} className="flex items-center gap-3.5 px-4 py-3.5 sm:px-5">
            <span className="flex size-9 shrink-0 items-center justify-center rounded-full border border-line bg-surface text-fg-soft">
              <Bot className="size-[18px]" />
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="text-[14px] text-fg">{a.name}</span>
                <Badge tone={TONE[a.service] ?? 'neutral'}>{serviceName(a.service)}</Badge>
              </div>
              <p className="mt-1 text-[12.5px] text-fg-ghost">
                <span className="font-mono">{a.host}</span>
                {!a.verified && ' · 名字未经核实'}
                {' · '}
                <span data-now={now}>最近使用 {relativeTime(a.last_used_at, now)}</span>
              </p>
            </div>
            <Button size="sm" variant="ghost" className="-mr-2 hover:text-danger" onClick={() => setRemoving(a)}>
              断开
            </Button>
          </li>
        ))}
      </ul>

      <ConfirmDialog
        open={!!removing}
        onClose={() => setRemoving(null)}
        danger
        title={removing ? `断开 ${removing.name}？` : ''}
        description={removing ? `它将不能再访问你的 ${serviceName(removing.service)}。已经拿到的凭证最多还能用 1 小时。` : ''}
        confirmText="断开"
        onConfirm={async () => {
          if (!removing) return;
          await api.disconnectAssistant(removing.id);
          toast.success('已断开');
          await load();
          onChange?.();
        }}
      />
    </>
  );
}
