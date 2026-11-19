'use client';

import { useCallback, useEffect, useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import { api, type RedirectRule } from '@/lib/api';
import { explain } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { cn } from '@/lib/cn';
import { PageHeader } from '@/components/console/ConsoleShell';
import { Button } from '@/components/ui/Button';
import { ConfirmDialog, Dialog } from '@/components/ui/Dialog';
import { TextField } from '@/components/ui/Field';
import { Badge, Empty } from '@/components/ui/bits';
import { toast } from '@/components/ui/Toast';

export default function RedirectsPage() {
  const [rules, setRules] = useState<RedirectRule[] | null>(null);
  const [builtin, setBuiltin] = useState<string[]>([]);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<RedirectRule | null>(null);
  const [pending, setPending] = useState<Set<number>>(new Set());

  const load = useCallback(async () => {
    try {
      const res = await api.admin.redirects();
      setRules(res.rules);
      setBuiltin(res.builtin);
    } catch (err) {
      toast.error(explain(err).message);
      setRules((x) => x ?? []);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const toggle = async (rule: RedirectRule) => {
    const enabled = !rule.enabled;
    const patch = (value: boolean) =>
      setRules((list) => list?.map((r) => (r.id === rule.id ? { ...r, enabled: value } : r)) ?? null);
    patch(enabled);
    setPending((s) => new Set(s).add(rule.id));
    try {
      await api.admin.updateRedirect(rule.id, { enabled });
    } catch (err) {
      patch(!enabled);
      toast.error(explain(err).message);
    } finally {
      setPending((s) => {
        const next = new Set(s);
        next.delete(rule.id);
        return next;
      });
    }
  };

  return (
    <div>
      <PageHeader
        title="回跳地址"
        description="登录后可以带着凭证跳回的地址。"
        actions={
          <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setAdding(true)}>
            添加地址
          </Button>
        }
      />

      <div className="card overflow-hidden animate-rise">
        {rules === null ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 3 }, (_, i) => (
              <div key={i} className="skeleton h-12" />
            ))}
          </div>
        ) : rules.length === 0 ? (
          <Empty title="还没有添加地址" />
        ) : (
          <ul className="divide-y divide-line-soft">
            {rules.map((r) => (
              <li key={r.id} className="flex items-center gap-4 px-4 py-3.5 sm:px-5">
                <div className="min-w-0 flex-1">
                  <p className={cn('truncate font-mono text-[13.5px] transition-colors', r.enabled ? 'text-fg' : 'text-fg-faint')}>
                    {r.pattern}
                  </p>
                  <p className="mt-1 truncate text-[12.5px] text-fg-ghost">
                    {r.note && <span className="text-fg-faint">{r.note} · </span>}
                    {r.adder ? `${r.adder.name} 添加于 ` : ''}
                    <span className="tabular">{formatDate(r.added_at)}</span>
                  </p>
                </div>
                <Switch
                  checked={r.enabled}
                  disabled={pending.has(r.id)}
                  onChange={() => toggle(r)}
                  label={`${r.enabled ? '关闭' : '开启'} ${r.pattern}`}
                />
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<Trash2 className="size-3.5" />}
                  onClick={() => setRemoving(r)}
                  className="-mr-2 hover:text-danger"
                  aria-label={`删除 ${r.pattern}`}
                />
              </li>
            ))}
          </ul>
        )}
      </div>

      {builtin.length > 0 && (
        <section className="mt-8 animate-rise [animation-delay:80ms]">
          <h2 className="mb-1 text-[13px] font-medium text-fg-soft">内置</h2>
          <p className="mb-3 text-[12.5px] text-fg-ghost">写在服务器配置中，始终生效。</p>
          <ul className="card divide-y divide-line-soft">
            {builtin.map((p) => (
              <li key={p} className="flex items-center justify-between gap-3 px-4 py-3 sm:px-5">
                <span className="truncate font-mono text-[13px] text-fg-soft">{p}</span>
                <Badge>内置</Badge>
              </li>
            ))}
          </ul>
        </section>
      )}

      <AddDialog open={adding} onClose={() => setAdding(false)} onSaved={load} />

      <ConfirmDialog
        open={!!removing}
        onClose={() => setRemoving(null)}
        danger
        title={`删除 ${removing?.pattern ?? ''}？`}
        description="删除后这个地址无法再收到登录凭证。"
        confirmText="删除"
        onConfirm={async () => {
          if (!removing) return;
          await api.admin.removeRedirect(removing.id);
          toast.success('已删除');
          await load();
        }}
      />
    </div>
  );
}

function Switch({ checked, disabled, onChange, label }: { checked: boolean; disabled?: boolean; onChange: () => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={onChange}
      className={cn(
        'relative inline-flex h-[22px] w-[38px] shrink-0 items-center rounded-full border transition-colors duration-200 disabled:opacity-60',
        checked ? 'border-accent-line bg-accent-soft' : 'border-line bg-surface-2',
      )}
    >
      <span
        className={cn(
          'absolute size-[14px] rounded-full transition-[transform,background-color] duration-200 ease-[var(--ease-out)]',
          checked ? 'translate-x-[19px] bg-accent' : 'translate-x-[3px] bg-fg-ghost',
        )}
      />
    </button>
  );
}

function AddDialog({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved: () => void }) {
  const [pattern, setPattern] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setPattern('');
    setNote('');
    setError(null);
  }, [open]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pattern.trim()) {
      setError('请填写地址');
      return;
    }
    setBusy(true);
    try {
      await api.admin.addRedirect({ pattern: pattern.trim(), note });
      toast.success('已添加');
      onSaved();
      onClose();
    } catch (err) {
      const x = explain(err);
      if (x.field === 'pattern') setError(x.message);
      else toast.error(x.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onClose={() => !busy && onClose()} title="添加回跳地址">
      <form onSubmit={submit} noValidate className="pb-3">
        <TextField
          label="地址"
          autoComplete="off"
          spellCheck={false}
          placeholder="http://localhost:3000-3010"
          value={pattern}
          onChange={(e) => {
            setPattern(e.target.value);
            setError(null);
          }}
          error={error}
          hint="端口可以写范围；通配只能写在最前面，如 https://*.example.com"
          className="font-mono"
        />
        <TextField label="备注" placeholder="可选" value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} />
        <div className="mt-2 flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            取消
          </Button>
          <Button type="submit" variant="primary" loading={busy}>
            添加
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
