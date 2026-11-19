'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { claimFromHash, stashClaim } from '@/lib/badges';
import { PageSpinner } from '@/components/ui/Spinner';

/** 主站的领取链接落在这里：记下 # 里的领取码，转到控制台去领。 */
export default function BadgeClaimLanding() {
  const router = useRouter();
  useEffect(() => {
    const code = claimFromHash(window.location.hash);
    if (code) stashClaim(code);
    router.replace('/dashboard/badges');
  }, [router]);
  return (
    <div className="min-h-dvh bg-bg">
      <PageSpinner />
    </div>
  );
}
