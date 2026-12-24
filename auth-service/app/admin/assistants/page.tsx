'use client';

import { useCallback, useState } from 'react';
import { api, type BuiltinAssistant, type RegisteredAssistant } from '@/lib/api';
import { explain } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { useLoader } from '@/lib/hooks';
import { cn } from '@/lib/cn';
import { PageHeader } from '@/components/console/ConsoleShell';
import { Empty } from '@/components/ui/bits';
import { Switch } from '@/components/ui/Switch';
import { toast } from '@/components/ui/Toast';

/**
 * 认哪些 AI 助手：
 * - 内置清单随版本发布（services/assistant_clients.json），名字可信；
 * - 不在清单里的工具自己动态注册，名字是自报的。
 * 这里都只能开关。
 */
export default function AssistantsPage() {
  const [builtin, setBuiltin] = useState<BuiltinAssistant[] | null>(null);
  const [registered, setRegistered] = useState<RegisteredAssistant[]>([]);
  const [pending, setPending] = useState<Set<string>>(new Set());

  const fetchAll = useCallback(
    () =>
      api.admin.assistants().then(
        (res) => {
          setBuiltin(res.assistants);
          setRegistered(res.registered);
        },
        (err) => {
          toast.error(explain(err).message);
          setBuiltin((x) => x ?? []);
        },
      ),
    [],
  );
  useLoader('all', fetchAll);

  const toggle = async (item: BuiltinAssistant) => {
    const enabled = !item.enabled;
    const patch = (value: boolean) => {
      const flip = <T extends BuiltinAssistant>(list: T[]) =>
        list.map((a) => (a.client_id === item.client_id ? { ...a, enabled: value } : a));
      setBuiltin((list) => (list ? flip(list) : list));
      setRegistered((list) => flip(list));
    };
    patch(enabled);
    setPending((s) => new Set(s).add(item.client_id));
    try {
      await api.admin.switchAssistant(item.client_id, enabled);
    } catch (err) {
      patch(!enabled);
      toast.error(explain(err).message);
    } finally {
      setPending((s) => {
        const next = new Set(s);
        next.delete(item.client_id);
        return next;
      });
    }
  };

  const row = (a: BuiltinAssistant, sub: React.ReactNode) => (
    <li key={a.client_id} className="flex items-center gap-4 px-4 py-3.5 sm:px-5">
      <div className="min-w-0 flex-1">
        <p className={cn('truncate text-[14px] transition-colors', a.enabled ? 'text-fg' : 'text-fg-faint')}>{a.name}</p>
        <p className="mt-1 truncate text-[12.5px] text-fg-ghost">{sub}</p>
      </div>
      <Switch
        checked={a.enabled}
        disabled={pending.has(a.client_id)}
        onChange={() => toggle(a)}
        label={`${a.enabled ? '关闭' : '开启'} ${a.name}`}
      />
    </li>
  );
  const connected = (a: BuiltinAssistant) => (a.connected > 0 ? <span className="text-fg-faint"> · {a.connected} 个连接</span> : null);

  return (
    <div>
      <PageHeader title="AI 助手" description="开着的助手可以申请访问各服务，成员本人同意后才能连上。" />

      {builtin === null ? (
        <div className="space-y-2">
          {Array.from({ length: 5 }, (_, i) => (
            <div key={i} className="skeleton h-14" />
          ))}
        </div>
      ) : (
        <div className="space-y-8 animate-rise">
          <section>
            <h2 className="mb-1 text-[15px] font-medium text-fg">自行注册的工具</h2>
            <p className="mb-3 text-[13px] text-fg-faint">名字由工具自己填写，未经核实。</p>
            {registered.length === 0 ? (
              <div className="card">
                <Empty title="还没有" className="py-8" />
              </div>
            ) : (
              <div className="card overflow-hidden">
                <ul className="divide-y divide-line-soft">
                  {registered.map((a) =>
                    row(
                      a,
                      <>
                        <span className="font-mono">{a.host}</span>
                        {connected(a)}
                        <span>
                          {' · '}注册于 <span className="tabular">{formatDate(a.created_at)}</span>
                          {!a.used && '，还没人用过'}
                        </span>
                      </>,
                    ),
                  )}
                </ul>
              </div>
            )}
          </section>

          <section>
            <h2 className="mb-1 text-[15px] font-medium text-fg">内置</h2>
            <p className="mb-3 text-[13px] text-fg-faint">名字来自厂商公开的信息。</p>
            <div className="card overflow-hidden">
              <ul className="divide-y divide-line-soft">
                {builtin.map((a) =>
                  row(
                    a,
                    <>
                      <span className="font-mono">{a.host}</span>
                      {connected(a)}
                    </>,
                  ),
                )}
              </ul>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
