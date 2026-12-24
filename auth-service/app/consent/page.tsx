import type { Metadata } from 'next';
import { Suspense } from 'react';
import { Wordmark } from '@/components/brand/LockMark';
import { ConsentCard } from './ConsentCard';

export const metadata: Metadata = { title: '授权 AI 助手' };

/**
 * AI 助手第一次访问某个服务时，授权接口把人送到这里点同意。
 * 页面只显示请求、收用户的决定；请求的校验和授权码都在后端（/api/oauth/consent）。
 */
export default function ConsentPage() {
  return (
    <main className="relative flex min-h-dvh flex-col items-center justify-center overflow-hidden px-6 py-16">
      <div
        aria-hidden
        className="pointer-events-none absolute inset-0"
        style={{ background: 'radial-gradient(50% 40% at 50% 40%, oklch(0.72 0.09 175 / 0.07), transparent 70%)' }}
      />
      <Suspense fallback={<div className="skeleton h-80 w-full max-w-[400px] rounded-[20px]" />}>
        <ConsentCard />
      </Suspense>
      <Wordmark subtle className="absolute bottom-8 text-[15px]" />
    </main>
  );
}
