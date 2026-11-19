'use client';

import dynamic from 'next/dynamic';
import { Component, useCallback, useState, useSyncExternalStore, type ReactNode } from 'react';
import { useMediaQuery, useReducedMotion } from '@/lib/hooks';
import { cn } from '@/lib/cn';
import { Spinner } from '@/components/ui/Spinner';
import type { MedalInscription } from './medalTextures';

const MedalScene = dynamic(() => import('./MedalScene'), { ssr: false, loading: () => null });

let webglCache: boolean | null = null;
function detectWebGL(): boolean {
  if (webglCache !== null) return webglCache;
  try {
    const canvas = document.createElement('canvas');
    const context = canvas.getContext('webgl2');
    webglCache = !!context;
    context?.getExtension('WEBGL_lose_context')?.loseContext();
  } catch {
    webglCache = false;
  }
  return webglCache;
}
const noop = () => () => undefined;

class Boundary extends Component<{ children: ReactNode; fallback: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? this.props.fallback : this.props.children; }
}

/**
 * 纪念章的展台：可以倾斜、翻面的 3D 金章。准备好之前只显示加载中，好了再淡入。
 * 浏览器不支持 WebGL 或 3D 出错时，才退回画出来的那枚。
 */
export function MedalStage({ inscription, flipped, onFlip, reveal, className }: {
  inscription: MedalInscription;
  flipped: boolean;
  onFlip: () => void;
  reveal: number;
  className?: string;
}) {
  const hasWebGL = useSyncExternalStore(noop, detectWebGL, () => true);
  const reducedMotion = useReducedMotion();
  const small = useMediaQuery('(max-width: 767px)');
  const coarse = useMediaQuery('(pointer: coarse)');
  const lite = small || coarse;
  const [ready, setReady] = useState(false);
  const onReady = useCallback(() => setReady(true), []);
  const still = <MedalArt className="absolute inset-[14%]" flipped={flipped} inscription={inscription} />;

  return (
    <div className={cn('relative aspect-square', className)}>
      {/* 章背后一团很淡的烛光 */}
      <div aria-hidden className="absolute inset-[8%] rounded-full bg-[radial-gradient(closest-side,oklch(0.8_0.12_75/0.16),transparent)]" />
      {hasWebGL ? (
        <Boundary fallback={still}>
          <div className={cn('absolute inset-0 flex items-center justify-center text-fg-faint transition-opacity duration-500', ready && 'pointer-events-none opacity-0')}>
            <Spinner className="h-5" />
          </div>
          <div className={cn('absolute inset-0 transition-opacity duration-700', !ready && 'opacity-0')}>
            <MedalScene inscription={inscription} flipped={flipped} onFlip={onFlip} reveal={reveal} lite={lite}
              reducedMotion={reducedMotion} onReady={onReady} />
          </div>
        </Boundary>
      ) : (
        <div className="absolute inset-0" onClick={onFlip}>{still}</div>
      )}
    </div>
  );
}

const GHOST = 'M150 0C62 0 0 72 0 172V398Q25 368 50 398T100 398T150 398T200 398T250 398T300 398V172C300 72 238 0 150 0Z';

/** 画出来的纪念章：WebGL 不可用时的替身，也是首页上的小图。 */
export function MedalArt({ className, flipped = false, inscription }: { className?: string; flipped?: boolean; inscription?: MedalInscription }) {
  return (
    <div className={cn('relative aspect-square rounded-full [container-type:inline-size]', className)} aria-hidden>
      <div
        className="absolute inset-0 rounded-full shadow-[0_18px_40px_-14px_oklch(0_0_0/0.7),inset_0_1px_0_oklch(1_0_0/0.45),inset_0_-2px_3px_oklch(0.3_0.05_60/0.6)]"
        style={{ background: 'conic-gradient(from 210deg, #f3dca8, #b88b45 18%, #e9cb8d 35%, #9c763a 55%, #f0d59c 72%, #b48843 88%, #f3dca8)' }}
      />
      {flipped && inscription ? (
        <div
          className="absolute inset-[5%] flex flex-col items-center justify-center rounded-full px-[14%] text-center text-[#5e4320]"
          style={{ background: 'repeating-radial-gradient(circle, #d8b673 0 1px, #cfa964 1px 3px)' }}
        >
          <span className="text-[clamp(7px,2.4cqi,11px)] tracking-[0.3em]">FUNK &amp; LOVE</span>
          <span className="mt-[6%] font-serif-sc text-[clamp(10px,7cqi,26px)] leading-tight font-semibold">{inscription.title}</span>
          <span className="mt-[8%] font-serif-sc text-[clamp(9px,5cqi,20px)] font-semibold">{inscription.holder}</span>
          <span className="mt-[4%] font-mono text-[clamp(6px,2.4cqi,11px)] tabular">{inscription.time}</span>
        </div>
      ) : (
        <div
          className="absolute inset-[9%] rounded-full shadow-[inset_0_3px_8px_oklch(0_0_0/0.8)]"
          style={{ background: 'radial-gradient(circle at 50% 40%, #2a2033, #150f1b 70%, #0b080e)', boxShadow: 'inset 0 0 0 1.5px #e8cb8f, inset 0 3px 8px #000' }}
        >
          <svg viewBox="0 0 300 420" className="absolute left-1/2 top-[57%] h-[60%] -translate-x-1/2 -translate-y-1/2 drop-shadow-[2px_4px_4px_oklch(0_0_0/0.7)]">
            <defs>
              <linearGradient id="medal-art-gold" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" stopColor="#f2dcaa" />
                <stop offset=".55" stopColor="#e8cb8f" />
                <stop offset="1" stopColor="#b78c47" />
              </linearGradient>
              <radialGradient id="medal-art-ember">
                <stop offset="0" stopColor="#fff2d0" />
                <stop offset=".35" stopColor="#ffb04a" />
                <stop offset="1" stopColor="#5a2306" />
              </radialGradient>
            </defs>
            <path d={GHOST} fill="url(#medal-art-gold)" />
            <ellipse cx="104" cy="168" rx="25" ry="33" fill="url(#medal-art-ember)" />
            <ellipse cx="194" cy="162" rx="23" ry="31" fill="url(#medal-art-ember)" />
            <ellipse cx="150" cy="262" rx="11" ry="15" fill="#5a3d1a" />
          </svg>
          {Array.from({ length: 7 }, (_, i) => {
            const a = -Math.PI / 2 + ((i - 3) * 19 * Math.PI) / 180;
            const r = 0.655 / 0.82 / 2;
            return (
              <span
                key={i}
                className="absolute size-[4.2%] -translate-x-1/2 -translate-y-1/2 rounded-full bg-[#e8cb8f] shadow-[1px_2px_2px_oklch(0_0_0/0.6)]"
                style={{ left: `${50 + Math.cos(a) * r * 100}%`, top: `${50 + Math.sin(a) * r * 100}%` }}
              />
            );
          })}
        </div>
      )}
    </div>
  );
}
