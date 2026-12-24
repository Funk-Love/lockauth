'use client';

import { useCallback, useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import { api, type RedirectRule } from '@/lib/api';
import { explain } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { useLoader } from '@/lib/hooks';
import { cn } from '@/lib/cn';
import { PageHeader } from '@/components/console/ConsoleShell';
import { Button } from '@/components/ui/Button';
import { ConfirmDialog, Dialog } from '@/components/ui/Dialog';
import { TextField } from '@/components/ui/Field';
import { Badge, Empty } from '@/components/ui/bits';
import { Switch } from '@/components/ui/Switch';
import { toast } from '@/components/ui/Toast';

/** 回跳地址：一个列表，所有服务共用 */
export default function RedirectsPage() {
  const [rules, setRules] = useState<RedirectRule[] | null>(null);
  const [builtin, setBuiltin] = useState<string[]>([]);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<RedirectRule | null>(null);
  const [pending, setPending] = useState<Set<number>>(new Set());

  const fetchAll = useCallback(
    () =>
      api.admin.redirects().then(
        (res) => {
          setRules(res.rules);
          setBuiltin(res.builtin);
        },
        (err) => {
          toast.error(explain(err).message);
          setRules((x) => x ?? []);
        },
      ),
    [],
  );
  const { reload: load } = useLoader('all', fetchAll);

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
        description="登录后可以跳回的地址，所有服务共用。"
        actions={
          <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setAdding(true)}>
            添加地址
          </Button>
        }
      />

      {rules === null ? (
        <div className="space-y-2">
          {Array.from({ length: 3 }, (_, i) => (
            <div key={i} className="skeleton h-14" />
          ))}
        </div>
      ) : rules.length === 0 && builtin.length === 0 ? (
        <div className="card">
          <Empty title="还没有地址" className="py-8" />
        </div>
      ) : (
        <div className="card overflow-hidden animate-rise">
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
            {builtin.map((p) => (
              <li key={p} className="flex items-center justify-between gap-3 px-4 py-3 sm:px-5">
                <span className="truncate font-mono text-[13px] text-fg-soft">{p}</span>
                <Badge>内置</Badge>
              </li>
            ))}
          </ul>
        </div>
      )}

      <AddDialog open={adding} onClose={() => setAdding(false)} onSaved={load} />

      <ConfirmDialog
        open={!!removing}
        onClose={() => setRemoving(null)}
        danger
        title={`删除 ${removing?.pattern ?? ''}？`}
        description="删除后，跳回这个地址的登录会被拒绝。"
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

function AddDialog({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved: () => void }) {
  const [pattern, setPattern] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // 每次打开时清空表单（渲染期按 open 的变化调整 state，不走 effect）
  const [wasOpen, setWasOpen] = useState(open);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      setPattern('');
      setNote('');
      setError(null);
    }
  }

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
          hint="端口可以写范围；不写路径时这个地址下的所有路径都可以；通配只能写在最前面，如 https://*.example.com"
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
