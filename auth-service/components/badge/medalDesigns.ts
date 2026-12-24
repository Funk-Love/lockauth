/**
 * 每枚纪念章正面的设计：环字、釉色、火光颜色和图案的形状。
 *
 * 3D 金章的贴图（medalTextures.ts）和画出来的替身（MedalStage.tsx 的 MedalArt）都从这里取，两边长得一样。
 * 不依赖 three.js：首页只画小图，不该把它带进来。图案都画在 300 × 420 的框里。
 */

export type MedalId = 'halloween-2026' | 'christmas-2026';

export interface MedalDesign {
  id: MedalId;
  /** 环上的字，绕一圈写两遍 */
  ring: string;
  /** 按字的实际宽度匀开字距，两遍首尾相接 */
  ringFill?: boolean;
  /** 釉面：中心、中段、边缘 */
  enamel: [string, string, string];
  /** 自发光的颜色 */
  glow: string;
}

const DESIGNS: Record<MedalId, MedalDesign> = {
  'halloween-2026': {
    id: 'halloween-2026',
    ring: 'HALLOWEEN  ·  MMXXVI  ·  FUNK & LOVE  ·  ',
    enamel: ['#2a2033', '#150f1b', '#0b080e'],
    glow: '#ff8a2a',
  },
  'christmas-2026': {
    id: 'christmas-2026',
    ring: 'DECEMBER  ·  MMXXVI  ·  FUNK & LOVE  ·  ',
    ringFill: true,
    enamel: ['#1c382c', '#13271f', '#0b1814'], // 主站圣诞版的舞台松绿
    glow: '#ffd04a',
  },
};

export const medalDesign = (badge: string): MedalDesign => DESIGNS[badge as MedalId] ?? DESIGNS['halloween-2026'];

// ------------------------------------------------------------------ 幽灵

/** 主站找糖面板里的幽灵，底边是波浪下摆 */
export const GHOST = 'M150 0C62 0 0 72 0 172V398Q25 368 50 398T100 398T150 398T200 398T250 398T300 398V172C300 72 238 0 150 0Z';

// ------------------------------------------------------------------ 圣诞树

type Point = readonly [number, number];

const n = (v: number) => Math.round(v * 10) / 10;
const quad = (a: Point, c: Point, b: Point, t: number): Point => [0, 1].map(
  (i) => (1 - t) ** 2 * a[i] + 2 * t * (1 - t) * c[i] + t * t * b[i],
) as unknown as Point;

/** 一层树枝：两侧微微内收，底边是一排垂下来的枝尖。灯线从左上斜到右下，四层连起来像绕着树走 */
function tier(top: number, bottom: number, half: number, lobes: number, lamps: number[]) {
  const height = bottom - top;
  const apex: Point = [150, top];
  const bend = (side: number): Point => [150 + side * half * 0.35, top + height * 0.62];
  const tip = (side: number): Point => [150 + side * half, bottom];
  const hem = (x: number) => bottom + half * 0.17 * (1 - (x / half) ** 2);

  let path = `M150 ${top}Q${n(bend(1)[0])} ${n(bend(1)[1])} ${150 + half} ${bottom}`;
  const tips: Point[] = [tip(1)];
  for (let i = 1; i <= lobes; i++) {
    const x = half - (2 * half * i) / lobes;
    const mid = x + half / lobes;
    path += `Q${n(150 + mid)} ${n(hem(mid) - (half / lobes) * 1.25)} ${n(150 + x)} ${n(hem(x))}`;
    tips.push([150 + x, hem(x)]);
  }
  path += `Q${n(bend(-1)[0])} ${n(bend(-1)[1])} 150 ${top}Z`;

  const from = quad(apex, bend(-1), tip(-1), 0.56);
  const to = quad(apex, bend(1), tip(1), 0.8);
  const sag: Point = [(from[0] + to[0]) / 2 - half * 0.08, (from[1] + to[1]) / 2 + half * 0.2];
  return {
    top, bottom: hem(0), path, tips,
    wire: `M${n(from[0])} ${n(from[1])}Q${n(sag[0])} ${n(sag[1])} ${n(to[0])} ${n(to[1])}`,
    bulbs: lamps.map((t) => quad(from, sag, to, t)),
  };
}

/** 从上到下四层，灯 1 + 2 + 2 + 3 = 八盏 */
const tiers = [
  tier(50, 146, 52, 4, [0.52]),
  tier(98, 220, 82, 6, [0.2, 0.8]),
  tier(164, 296, 111, 8, [0.24, 0.8]),
  tier(238, 370, 140, 10, [0.1, 0.5, 0.9]),
];

const star = (() => {
  const points = Array.from({ length: 10 }, (_, i) => {
    const a = -Math.PI / 2 + (i * Math.PI) / 5;
    const r = i % 2 ? 0.44 : 1;
    return `${n(Math.cos(a) * r * 38)} ${n(Math.sin(a) * r * 38)}`;
  });
  return `M${points.join('L')}Z`;
})();

export const TREE = {
  tiers,
  trunk: 'M137 366H163L168 414H132Z',
  /** 以 (0, 0) 为中心，画在 starAt */
  star,
  starAt: [150, 34] as Point,
  /** 灯泡以 (0, 0) 为中心，尖头朝下；形状同主站灯串 */
  bulb: 'M0 12.5C8.5 6 7 -4.5 2.8 -6.5H-2.8C-7 -4.5 -8.5 6 0 12.5Z',
  cap: 'M-3 -10.5H3V-5.5H-3Z',
  bulbs: tiers.flatMap((t) => t.bulbs.map(([x, y]) => [n(x), n(y + 10)] as Point)),
  /** 釉面上的几点雪：以章心为原点、章半径为 1，第三个数是大小 */
  snow: [
    [-0.36, -0.5, 1], [-0.56, -0.24, 0.7], [-0.29, -0.2, 0.6], [-0.62, 0.1, 1], [-0.43, 0.02, 0.6], [-0.22, -0.65, 0.6],
    [0.3, -0.58, 0.7], [0.48, -0.4, 1], [0.27, -0.27, 0.6], [0.63, -0.08, 0.7], [0.42, -0.04, 0.9], [0.6, 0.24, 0.6],
    [-0.6, 0.36, 0.6], [-0.24, 0.64, 0.7], [0.3, 0.62, 0.9],
  ] as readonly (readonly [number, number, number])[],
} as const;

/** 树在章面上的比例：章半径 1 对应多少个图案单位，以及树心相对章心的高低 */
export const TREE_SPAN = 1.24;
export const TREE_DROP = -0.015;
