/**
 * 万圣夜纪念章的贴图，全部在运行时用 2D 画布画出来，不依赖图片。
 *
 * 正面：外圈拉丝金环，环上阴刻一圈字；圈内是近黑的釉面，一只高浮雕的金色布幽灵，
 * 头顶七颗金珠（七只鬼），眼窝里一点烛火。
 * 背面：旋纹金面，阴刻徽章名、领取人、第几位和完成时间。
 *
 * 每一面先画一张高度图，再由它算出法线；颜色、粗糙度 / 金属度、自发光各画一张。
 * 粗糙度和金属度合在一张里（G = 粗糙度，B = 金属度），和 three.js 的取值通道一致。
 */

import * as THREE from 'three';

export interface MedalInscription {
  title: string;
  name: string;
  holder: string;
  serial: number | null;
  time: string;
}

export interface MedalSide {
  map: THREE.Texture;
  normalMap: THREE.Texture;
  ormMap: THREE.Texture;
  emissiveMap?: THREE.Texture;
}

export interface MedalTextures {
  front: MedalSide;
  back: MedalSide;
  reeding: THREE.Texture;
  dispose: () => void;
}

// 主站找糖面板里的幽灵（300 × 420），底边是波浪下摆
const GHOST = 'M150 0C62 0 0 72 0 172V398Q25 368 50 398T100 398T150 398T200 398T250 398T300 398V172C300 72 238 0 150 0Z';
const GOLD = '#d2ab66';
const GOLD_LIGHT = '#e8cb8f';
const GOLD_DEEP = '#7d5c2c';

function canvas(size: number) {
  const c = document.createElement('canvas');
  c.width = c.height = size;
  const ctx = c.getContext('2d', { willReadFrequently: true })!;
  return { c, ctx };
}

const gray = (v: number) => {
  const n = Math.round(Math.max(0, Math.min(1, v)) * 255);
  return `rgb(${n},${n},${n})`;
};

/** CSS 变量里 next/font 生成的字体族名 */
function family(variable: string, fallback: string) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(variable).trim();
  return value ? `${value}, ${fallback}` : fallback;
}

/** 高度图 → 切线空间法线（OpenGL 约定，绿色朝上） */
function normalFrom(height: HTMLCanvasElement, strength: number) {
  const size = height.width;
  const src = height.getContext('2d', { willReadFrequently: true })!.getImageData(0, 0, size, size).data;
  const { c, ctx } = canvas(size);
  const out = ctx.createImageData(size, size);
  const h = (x: number, y: number) => src[((Math.min(size - 1, Math.max(0, y)) * size) + Math.min(size - 1, Math.max(0, x))) * 4] / 255;
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const dx = (h(x + 1, y) - h(x - 1, y)) * strength;
      const dy = (h(x, y + 1) - h(x, y - 1)) * strength;
      const len = Math.hypot(dx, dy, 1);
      const i = (y * size + x) * 4;
      out.data[i] = ((-dx / len) * 0.5 + 0.5) * 255;
      out.data[i + 1] = ((dy / len) * 0.5 + 0.5) * 255;
      out.data[i + 2] = ((1 / len) * 0.5 + 0.5) * 255;
      out.data[i + 3] = 255;
    }
  }
  ctx.putImageData(out, 0, 0);
  return c;
}

function texture(c: HTMLCanvasElement, color: boolean, anisotropy: number) {
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = color ? THREE.SRGBColorSpace : THREE.NoColorSpace;
  tex.anisotropy = anisotropy;
  tex.needsUpdate = true;
  return tex;
}

/** 沿圆周排一圈字，字头朝外 */
function ringText(ctx: CanvasRenderingContext2D, text: string, cx: number, cy: number, r: number, font: string, spacing: number) {
  ctx.save();
  ctx.font = font;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  const widths = [...text].map((ch) => ctx.measureText(ch).width + spacing);
  const total = widths.reduce((a, b) => a + b, 0);
  let angle = -Math.PI / 2 - total / r / 2;
  [...text].forEach((ch, i) => {
    const step = widths[i] / r;
    angle += step / 2;
    ctx.save();
    ctx.translate(cx + Math.cos(angle) * r, cy + Math.sin(angle) * r);
    ctx.rotate(angle + Math.PI / 2);
    ctx.fillText(ch, 0, 0);
    ctx.restore();
    angle += step / 2;
  });
  ctx.restore();
}

/** 幽灵的路径，按 scale 缩放、中心放在 (x, y) */
function ghostPath(x: number, y: number, scale: number) {
  const path = new Path2D();
  const m = new DOMMatrix().translate(x - 150 * scale, y - 210 * scale).scale(scale);
  path.addPath(new Path2D(GHOST), m);
  return path;
}

function ghostFeatures(x: number, y: number, scale: number) {
  const at = (gx: number, gy: number) => [x + (gx - 150) * scale, y + (gy - 210) * scale] as const;
  return {
    eyes: [{ c: at(104, 168), rx: 25 * scale, ry: 33 * scale, rot: -0.12 }, { c: at(194, 162), rx: 23 * scale, ry: 31 * scale, rot: 0.1 }],
    mouth: { c: at(150, 262), rx: 11 * scale, ry: 15 * scale },
  };
}

function ellipse(ctx: CanvasRenderingContext2D, e: { c: readonly [number, number]; rx: number; ry: number; rot?: number }, grow = 0) {
  ctx.beginPath();
  ctx.ellipse(e.c[0], e.c[1], e.rx + grow, e.ry + grow, e.rot ?? 0, 0, Math.PI * 2);
}

// ------------------------------------------------------------------ 正面

function drawFront(size: number) {
  const S = size;
  const c = S / 2;
  const R = S / 2;
  const scale = (R * 0.9) / 420;
  const gx = c;
  const gy = c + R * 0.07;
  const ghost = ghostPath(gx, gy, scale);
  const face = ghostFeatures(gx, gy, scale);
  const dots = Array.from({ length: 7 }, (_, i) => {
    const a = -Math.PI / 2 + ((i - 3) * 19 * Math.PI) / 180;
    return [c + Math.cos(a) * R * 0.655, c + Math.sin(a) * R * 0.655] as const;
  });
  const dotR = S * 0.017;
  const display = family('--font-fraunces', 'Georgia, serif');
  const ring = `600 ${Math.round(S * 0.052)}px ${display}`;
  const ringWords = 'HALLOWEEN  ·  MMXXVI  ·  FUNK & LOVE  ·  ';

  // 高度
  const H = canvas(S);
  {
    const ctx = H.ctx;
    ctx.fillStyle = gray(0);
    ctx.fillRect(0, 0, S, S);
    // 外环
    ctx.fillStyle = gray(0.5);
    ctx.beginPath();
    ctx.arc(c, c, R, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = gray(0.38);
    ringText(ctx, ringWords + ringWords.trimEnd(), c, c, R * 0.9, ring, S * 0.006);
    // 釉面略低于金环
    ctx.fillStyle = gray(0.16);
    ctx.beginPath();
    ctx.arc(c, c, R * 0.8, 0, Math.PI * 2);
    ctx.fill();
    // 一圈细珠线
    ctx.strokeStyle = gray(0.7);
    ctx.lineWidth = S * 0.007;
    ctx.beginPath();
    ctx.arc(c, c, R * 0.8, 0, Math.PI * 2);
    ctx.stroke();

    // 幽灵：边缘低、中间鼓起
    const T = canvas(S);
    T.ctx.fillStyle = '#fff';
    T.ctx.fill(ghost);
    ctx.save();
    ctx.clip(ghost);
    ctx.fillStyle = gray(0.42);
    ctx.fillRect(0, 0, S, S);
    ctx.globalCompositeOperation = 'lighter';
    ctx.globalAlpha = 0.5;
    ctx.filter = `blur(${S * 0.03}px)`;
    ctx.drawImage(T.c, 0, 0);
    ctx.filter = 'none';
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = 'source-over';
    // 眼窝与嘴凹进去
    ctx.filter = `blur(${S * 0.004}px)`;
    ctx.fillStyle = gray(0.2);
    face.eyes.forEach((e) => { ellipse(ctx, e); ctx.fill(); });
    ctx.fillStyle = gray(0.34);
    ellipse(ctx, face.mouth);
    ctx.fill();
    ctx.filter = 'none';
    ctx.restore();

    // 七颗金珠
    dots.forEach(([x, y]) => {
      const g = ctx.createRadialGradient(x - dotR * 0.3, y - dotR * 0.3, 0, x, y, dotR);
      g.addColorStop(0, gray(0.95));
      g.addColorStop(1, gray(0.5));
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(x, y, dotR, 0, Math.PI * 2);
      ctx.fill();
    });
  }
  // 整体轻微柔化，法线才不会有锯齿
  const Hs = canvas(S);
  Hs.ctx.filter = `blur(${Math.max(1, S / 700)}px)`;
  Hs.ctx.drawImage(H.c, 0, 0);

  // 颜色
  const C = canvas(S);
  {
    const ctx = C.ctx;
    const ringGrad = ctx.createLinearGradient(0, 0, S, S);
    ringGrad.addColorStop(0, GOLD_LIGHT);
    ringGrad.addColorStop(0.5, GOLD);
    ringGrad.addColorStop(1, '#b88d4a');
    ctx.fillStyle = ringGrad;
    ctx.fillRect(0, 0, S, S);
    ctx.fillStyle = GOLD_DEEP;
    ringText(ctx, ringWords + ringWords.trimEnd(), c, c, R * 0.9, ring, S * 0.006);
    // 釉面：近黑的紫，中间透一点
    const enamel = ctx.createRadialGradient(c, c - R * 0.1, 0, c, c, R * 0.8);
    enamel.addColorStop(0, '#2a2033');
    enamel.addColorStop(0.7, '#150f1b');
    enamel.addColorStop(1, '#0b080e');
    ctx.fillStyle = enamel;
    ctx.beginPath();
    ctx.arc(c, c, R * 0.8, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = GOLD_LIGHT;
    ctx.lineWidth = S * 0.007;
    ctx.stroke();
    // 幽灵在釉面上的投影
    ctx.save();
    ctx.filter = `blur(${S * 0.018}px)`;
    ctx.globalAlpha = 0.85;
    ctx.translate(S * 0.012, S * 0.02);
    ctx.fillStyle = '#000';
    ctx.fill(ghost);
    ctx.restore();
    // 幽灵：上亮下暗的金
    const body = ctx.createLinearGradient(0, gy - R * 0.45, 0, gy + R * 0.45);
    body.addColorStop(0, '#f2dcaa');
    body.addColorStop(0.55, GOLD_LIGHT);
    body.addColorStop(1, '#b78c47');
    ctx.fillStyle = body;
    ctx.fill(ghost);
    ctx.fillStyle = '#1b0f07';
    face.eyes.forEach((e) => { ellipse(ctx, e); ctx.fill(); });
    ctx.fillStyle = '#5a3d1a';
    ellipse(ctx, face.mouth);
    ctx.fill();
    dots.forEach(([x, y]) => {
      ctx.fillStyle = '#000';
      ctx.globalAlpha = 0.5;
      ctx.beginPath();
      ctx.arc(x + dotR * 0.2, y + dotR * 0.35, dotR * 1.15, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.fillStyle = GOLD_LIGHT;
      ctx.beginPath();
      ctx.arc(x, y, dotR, 0, Math.PI * 2);
      ctx.fill();
    });
  }

  // 粗糙度 / 金属度
  const O = canvas(S);
  {
    const ctx = O.ctx;
    ctx.fillStyle = 'rgb(255, 92, 255)'; // 金环：拉丝，略粗
    ctx.fillRect(0, 0, S, S);
    ctx.fillStyle = 'rgb(255, 140, 255)';
    ringText(ctx, ringWords + ringWords.trimEnd(), c, c, R * 0.9, ring, S * 0.006);
    ctx.fillStyle = 'rgb(255, 56, 0)'; // 釉面：光滑、非金属
    ctx.beginPath();
    ctx.arc(c, c, R * 0.8, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = 'rgb(255, 50, 255)';
    ctx.lineWidth = S * 0.007;
    ctx.stroke();
    ctx.fillStyle = 'rgb(255, 46, 255)'; // 幽灵：抛光
    ctx.fill(ghost);
    ctx.fillStyle = 'rgb(255, 170, 0)';
    face.eyes.forEach((e) => { ellipse(ctx, e); ctx.fill(); });
    ctx.fillStyle = 'rgb(255, 40, 255)';
    dots.forEach(([x, y]) => { ctx.beginPath(); ctx.arc(x, y, dotR, 0, Math.PI * 2); ctx.fill(); });
  }

  // 自发光：眼窝里的烛火
  const E = canvas(S);
  {
    const ctx = E.ctx;
    ctx.fillStyle = '#000';
    ctx.fillRect(0, 0, S, S);
    face.eyes.forEach((e) => {
      const g = ctx.createRadialGradient(e.c[0], e.c[1] + e.ry * 0.15, 0, e.c[0], e.c[1], e.ry);
      g.addColorStop(0, '#fff2d0');
      g.addColorStop(0.25, '#ffb04a');
      g.addColorStop(0.8, 'rgba(120, 40, 0, 0.25)');
      g.addColorStop(1, 'rgba(0, 0, 0, 0)');
      ctx.fillStyle = g;
      ellipse(ctx, e);
      ctx.fill();
    });
  }

  return { color: C.c, height: Hs.c, orm: O.c, emissive: E.c };
}

// ------------------------------------------------------------------ 背面

function drawBack(size: number, text: MedalInscription) {
  const S = size;
  const c = S / 2;
  const R = S / 2;
  const serif = family('--font-noto-serif-sc', '"Songti SC", "STSong", serif');
  const display = family('--font-fraunces', 'Georgia, serif');
  const mono = family('--font-geist-mono', 'ui-monospace, monospace');

  const lines: { text: string; font: string; y: number; spacing?: number }[] = [
    { text: 'FUNK & LOVE', font: `600 ${Math.round(S * 0.036)}px ${display}`, y: c - R * 0.5, spacing: S * 0.012 },
    { text: text.title, font: `600 ${Math.round(S * 0.088)}px ${serif}`, y: c - R * 0.17 },
    { text: text.name, font: `500 ${Math.round(S * 0.042)}px ${serif}`, y: c + R * 0.03, spacing: S * 0.01 },
    { text: text.holder, font: `600 ${Math.round(S * 0.064)}px ${serif}`, y: c + R * 0.3 },
    {
      text: [text.serial ? `No.${String(text.serial).padStart(2, '0')}` : '', text.time].filter(Boolean).join('   '),
      font: `500 ${Math.round(S * 0.032)}px ${mono}`, y: c + R * 0.52, spacing: S * 0.004,
    },
  ];
  const write = (ctx: CanvasRenderingContext2D) => {
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    for (const line of lines) {
      ctx.font = line.font;
      ctx.letterSpacing = `${line.spacing ?? 0}px`;
      // 太长就压窄，不换行
      const max = R * 1.36;
      const width = ctx.measureText(line.text).width;
      ctx.save();
      ctx.translate(c, line.y);
      if (width > max) ctx.scale(max / width, 1);
      ctx.fillText(line.text, 0, 0);
      ctx.restore();
    }
    ctx.letterSpacing = '0px';
  };
  // 两道并行短线：LockAuth 的双竖线母题，横过来做分隔
  const rule = (ctx: CanvasRenderingContext2D) => {
    const y = c + R * 0.14;
    ctx.fillRect(c - R * 0.12, y - S * 0.004, R * 0.24, S * 0.0025);
    ctx.fillRect(c - R * 0.12, y + S * 0.002, R * 0.24, S * 0.0025);
  };

  const H = canvas(S);
  {
    const ctx = H.ctx;
    ctx.fillStyle = gray(0.55);
    ctx.fillRect(0, 0, S, S);
    // 外缘一圈细刻线
    ctx.strokeStyle = gray(0.3);
    ctx.lineWidth = S * 0.004;
    ctx.beginPath();
    ctx.arc(c, c, R * 0.9, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = gray(0.22);
    write(ctx);
    rule(ctx);
  }
  const Hs = canvas(S);
  Hs.ctx.filter = `blur(${Math.max(1, S / 800)}px)`;
  Hs.ctx.drawImage(H.c, 0, 0);

  // 旋纹：一圈圈明暗略有起伏的同心圆，像车床上旋出来的
  const swirl = (ctx: CanvasRenderingContext2D, light: string, dark: string) => {
    let seed = 7;
    const random = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    for (let r = R; r > 2; r -= S * 0.0016) {
      ctx.strokeStyle = random() > 0.5 ? light : dark;
      ctx.globalAlpha = 0.05 + random() * 0.08;
      ctx.lineWidth = S * 0.0016;
      ctx.beginPath();
      ctx.arc(c, c, r, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
  };

  const C = canvas(S);
  {
    const ctx = C.ctx;
    const g = ctx.createRadialGradient(c - R * 0.3, c - R * 0.4, 0, c, c, R);
    g.addColorStop(0, GOLD_LIGHT);
    g.addColorStop(0.6, GOLD);
    g.addColorStop(1, '#a98142');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, S, S);
    swirl(ctx, '#fff3d6', '#6b4b1f');
    ctx.strokeStyle = GOLD_DEEP;
    ctx.lineWidth = S * 0.004;
    ctx.beginPath();
    ctx.arc(c, c, R * 0.9, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = '#5e4320';
    write(ctx);
    rule(ctx);
  }

  const O = canvas(S);
  {
    const ctx = O.ctx;
    ctx.fillStyle = 'rgb(255, 78, 255)';
    ctx.fillRect(0, 0, S, S);
    swirl(ctx, 'rgb(255, 50, 255)', 'rgb(255, 120, 255)');
    ctx.fillStyle = 'rgb(255, 150, 255)';
    write(ctx);
    rule(ctx);
  }

  return { color: C.c, height: Hs.c, orm: O.c };
}

/** 侧边的滚花：一道道竖棱 */
function drawReeding() {
  const W = 32;
  const c = document.createElement('canvas');
  c.width = W;
  c.height = 4;
  const ctx = c.getContext('2d')!;
  const img = ctx.createImageData(W, 4);
  for (let x = 0; x < W; x++) {
    const nx = Math.sin((x / W) * Math.PI * 2) * 0.7;
    const len = Math.hypot(nx, 1);
    for (let y = 0; y < 4; y++) {
      const i = (y * W + x) * 4;
      img.data[i] = ((nx / len) * 0.5 + 0.5) * 255;
      img.data[i + 1] = 128;
      img.data[i + 2] = ((1 / len) * 0.5 + 0.5) * 255;
      img.data[i + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
  return c;
}

async function loadFonts(text: MedalInscription) {
  if (!('fonts' in document)) return;
  const serif = family('--font-noto-serif-sc', 'serif');
  const display = family('--font-fraunces', 'serif');
  const mono = family('--font-geist-mono', 'monospace');
  const chars = `${text.title}${text.name}${text.holder}`;
  await Promise.all([
    document.fonts.load(`600 64px ${serif}`, chars),
    document.fonts.load(`500 64px ${serif}`, chars),
    document.fonts.load(`600 64px ${display}`, 'HALLOWEEN MMXXVI FUNK & LOVE'),
    document.fonts.load(`500 32px ${mono}`, 'No.0123456789 :'),
  ]).catch(() => undefined);
}

export async function buildMedalTextures(text: MedalInscription, lite: boolean, maxAnisotropy: number): Promise<MedalTextures> {
  await loadFonts(text);
  const size = lite ? 768 : 1024;
  const aniso = Math.min(maxAnisotropy, lite ? 4 : 8);
  const f = drawFront(size);
  const b = drawBack(size, text);
  const front: MedalSide = {
    map: texture(f.color, true, aniso),
    normalMap: texture(normalFrom(f.height, size / 90), false, aniso),
    ormMap: texture(f.orm, false, aniso),
    emissiveMap: texture(f.emissive, true, aniso),
  };
  const back: MedalSide = {
    map: texture(b.color, true, aniso),
    normalMap: texture(normalFrom(b.height, size / 110), false, aniso),
    ormMap: texture(b.orm, false, aniso),
  };
  const reeding = texture(drawReeding(), false, aniso);
  reeding.wrapS = reeding.wrapT = THREE.RepeatWrapping;
  reeding.repeat.set(220, 1);
  const all = [front.map, front.normalMap, front.ormMap, front.emissiveMap!, back.map, back.normalMap, back.ormMap, reeding];
  return { front, back, reeding, dispose: () => all.forEach((t) => t.dispose()) };
}
