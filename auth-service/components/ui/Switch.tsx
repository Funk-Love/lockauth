'use client';

import { cn } from '@/lib/cn';

/** 开关：列表里随手开关一条规则 */
export function Switch({ checked, disabled, onChange, label }: { checked: boolean; disabled?: boolean; onChange: () => void; label: string }) {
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
