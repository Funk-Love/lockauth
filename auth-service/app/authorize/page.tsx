import type { Metadata } from 'next';
import Link from 'next/link';
import { LockMark, Wordmark } from '@/components/brand/LockMark';

export const metadata: Metadata = { title: '无法继续' };

/**
 * 授权请求有问题（接入方不存在、回跳地址没登记）时停在这里，不跳回发起方：
 * 这种请求可能是伪造的，跳回去等于替它把用户送走。错误码给开发者排查用。
 */
export default async function AuthorizeErrorPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams;
  const error = typeof params.error === 'string' ? params.error : 'invalid_request';
  const detail = typeof params.error_description === 'string' ? params.error_description : '';
  return (
    <main className="relative flex min-h-dvh flex-col items-center justify-center overflow-hidden px-6 text-center">
      <div
        aria-hidden
        className="pointer-events-none absolute inset-0"
        style={{ background: 'radial-gradient(50% 40% at 50% 42%, oklch(0.71 0.14 27 / 0.06), transparent 70%)' }}
      />
      <div className="relative animate-rise">
        <LockMark size={64} idle className="mx-auto text-fg-soft" />
        <h1 className="mt-10 font-serif-sc text-[28px] font-semibold text-fg">无法继续登录</h1>
        <p className="mx-auto mt-3 max-w-sm text-[14px] leading-relaxed text-fg-soft">发起登录的服务没有登记，或者链接有误。</p>
        <p className="mx-auto mt-4 max-w-md font-mono text-[12px] break-all text-fg-ghost">
          {error}
          {detail ? ` · ${detail}` : ''}
        </p>
        <Link
          href="/"
          className="mt-8 inline-flex h-10 items-center rounded-[11px] border border-line bg-surface-2 px-5 text-[14px] text-fg transition-colors hover:border-line-strong hover:bg-surface-3"
        >
          返回首页
        </Link>
      </div>
      <Wordmark subtle className="absolute bottom-8 text-[15px]" />
    </main>
  );
}
