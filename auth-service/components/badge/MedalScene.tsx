'use client';

/**
 * 纪念章的 3D 场景。
 *
 * 一枚金章：正面是浮雕贴图（见 medalTextures.ts），外面一圈车出来的金边，侧面滚花，背面刻字。
 * 光照用入口页同一套摄影棚环境，再加一盏跟着指针走的点光，倾斜时高光在金面上流过去。
 *
 * 交互：静止时缓缓浮动、左右轻摆；指针移到上面跟着倾斜；点一下翻面。
 * reveal 每加一，重播一次登场：从远处旋转着飞来，越转越慢，稳稳停住。
 * 换一枚看：新的贴图画好之前先留着旧的，换上时顺势转一圈。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import * as THREE from 'three';
import { studioEnvironment } from '@/components/stage/materials';
import { stepSpring, type Spring } from '@/components/stage/motion';
import { medalDesign } from './medalDesigns';
import { buildMedalTextures, type MedalInscription, type MedalTextures } from './medalTextures';

export interface MedalSceneProps {
  inscription: MedalInscription;
  flipped: boolean;
  onFlip: () => void;
  reveal: number;
  lite?: boolean;
  reducedMotion?: boolean;
  onReady?: () => void;
}

// ------------------------------------------------------------------ 尺寸（半径 1）

const FACE_R = 0.86;
const FACE_Z = 0.05;
const BACK_R = 0.955;
const BACK_Z = -0.1;
const REVEAL_S = 2.4;

/** 车床轮廓（半径, 高度）转一圈，再把高度方向转到 z 上 */
function lathe(points: [number, number][], segments: number) {
  const geo = new THREE.LatheGeometry(points.map(([r, h]) => new THREE.Vector2(r, h)), segments);
  geo.rotateX(Math.PI / 2);
  return geo;
}

function useGeometry(lite: boolean) {
  return useMemo(() => {
    const seg = lite ? 96 : 160;
    const face = new THREE.CircleGeometry(FACE_R, seg);
    face.translate(0, 0, FACE_Z);
    const back = new THREE.CircleGeometry(BACK_R, seg);
    back.rotateY(Math.PI);
    back.translate(0, 0, BACK_Z);
    // 正面金边：内壁 → 平顶 → 圆角 → 侧面上沿
    const rim = lathe([
      [FACE_R, FACE_Z], [0.866, 0.078], [0.874, 0.094], [0.886, 0.1], [0.948, 0.1],
      [0.972, 0.095], [0.989, 0.083], [0.998, 0.068], [1, 0.058],
    ], seg);
    const side = lathe([[1, 0.058], [1, -0.058]], seg * 2);
    const rimBack = lathe([[1, -0.058], [0.997, -0.074], [0.988, -0.088], [0.972, -0.097], [BACK_R, -0.1]], seg);
    const all = [face, back, rim, side, rimBack];
    return { face, back, rim, side, rimBack, dispose: () => all.forEach((g) => g.dispose()) };
  }, [lite]);
}

const easeOutCubic = (t: number) => 1 - (1 - t) ** 3;
const easeOutBack = (t: number) => 1 + 2.2 * (t - 1) ** 3 + 1.2 * (t - 1) ** 2;

interface Loaded {
  key: string;
  badge: string;
  textures: MedalTextures;
}

function Medal({ loaded, waiting, flipped, onFlip, reveal, lite, reducedMotion }: {
  loaded: Loaded;
  /** 台上还是上一枚，新的贴图没画好 */
  waiting: boolean;
  flipped: boolean;
  onFlip: () => void;
  reveal: number;
  lite: boolean;
  reducedMotion: boolean;
}) {
  const { badge, textures } = loaded;
  const geo = useGeometry(lite);
  const group = useRef<THREE.Group>(null);
  const light = useRef<THREE.PointLight>(null);
  const hovered = useRef(false);
  const yaw = useRef<Spring>({ x: 0, v: 0 });
  const pitch = useRef<Spring>({ x: 0, v: 0 });
  const revealAt = useRef<number | null>(null);
  const lastReveal = useRef(0);
  const shown = useRef(badge);

  const materials = useMemo(() => {
    const gold = new THREE.Color('#d9b26c');
    const face = new THREE.MeshPhysicalMaterial({
      map: textures.front.map,
      normalMap: textures.front.normalMap,
      normalScale: new THREE.Vector2(1, 1),
      roughnessMap: textures.front.ormMap,
      metalnessMap: textures.front.ormMap,
      roughness: 1,
      metalness: 1,
      emissive: new THREE.Color(medalDesign(badge).glow),
      emissiveMap: textures.front.emissiveMap,
      emissiveIntensity: 2.4,
      // 釉面要黑得透：压低非金属的反射率（只影响釉面和眼窝，金的反射来自金属度），清漆只给一层薄光
      specularIntensity: 0.35,
      clearcoat: 0.3,
      clearcoatRoughness: 0.08,
    });
    const back = new THREE.MeshPhysicalMaterial({
      map: textures.back.map,
      normalMap: textures.back.normalMap,
      roughnessMap: textures.back.ormMap,
      metalnessMap: textures.back.ormMap,
      roughness: 1,
      metalness: 1,
      clearcoat: 0.25,
      clearcoatRoughness: 0.2,
    });
    const rim = new THREE.MeshPhysicalMaterial({ color: gold, metalness: 1, roughness: 0.2, side: THREE.DoubleSide, clearcoat: 0.3 });
    const side = new THREE.MeshPhysicalMaterial({
      color: gold, metalness: 1, roughness: 0.32, side: THREE.DoubleSide,
      normalMap: textures.reeding, normalScale: new THREE.Vector2(1.2, 1.2),
    });
    const all = [face, back, rim, side];
    return { face, back, rim, side, dispose: () => all.forEach((m) => m.dispose()) };
  }, [badge, textures]);

  useEffect(() => () => { geo.dispose(); }, [geo]);
  useEffect(() => () => { materials.dispose(); }, [materials]);

  useFrame((state, dt) => {
    const g = group.current;
    if (!g) return;
    const t = state.clock.elapsedTime;
    if (reveal !== lastReveal.current && !waiting) {
      lastReveal.current = reveal;
      revealAt.current = reducedMotion ? null : t;
      shown.current = badge;
    } else if (shown.current !== badge) {
      shown.current = badge;
      if (!reducedMotion) yaw.current.x -= Math.PI * 2;
    }

    // 登场：转着飞来，越转越慢
    let spin = 0;
    let scale = 1;
    let z = 0;
    if (revealAt.current !== null) {
      const p = Math.min(1, (t - revealAt.current) / REVEAL_S);
      spin = (1 - easeOutCubic(p)) * Math.PI * 6;
      scale = 0.25 + 0.75 * easeOutBack(Math.min(1, p * 1.4));
      z = -5 * (1 - easeOutCubic(Math.min(1, p * 1.2)));
      if (p >= 1) revealAt.current = null;
    }

    const pointer = state.pointer;
    const still = reducedMotion;
    const sway = still || hovered.current ? 0 : Math.sin(t * 0.38) * 0.22;
    const tiltX = hovered.current ? -pointer.y * 0.32 : 0;
    const tiltY = hovered.current ? pointer.x * 0.42 : 0;
    stepSpring(yaw.current, (flipped ? Math.PI : 0) + sway + tiltY, dt, 90, 13);
    stepSpring(pitch.current, tiltX + (still ? 0 : Math.sin(t * 0.5) * 0.04), dt, 90, 13);

    g.rotation.set(pitch.current.x, yaw.current.x + spin, 0);
    g.position.set(0, still ? 0 : Math.sin(t * 0.9) * 0.035, z);
    g.scale.setScalar(scale);

    // 点光跟着指针走，高光从金面上流过
    const l = light.current;
    if (l) {
      const tx = hovered.current ? pointer.x * 2.2 : Math.sin(t * 0.3) * 1.6;
      const ty = hovered.current ? pointer.y * 1.8 : 1 + Math.cos(t * 0.24) * 0.6;
      l.position.x += (tx - l.position.x) * Math.min(1, dt * 4);
      l.position.y += (ty - l.position.y) * Math.min(1, dt * 4);
    }
  });

  return (
    <>
      <pointLight ref={light} position={[0, 1, 2.6]} intensity={4} distance={9} decay={1.6} color="#fff1dc" />
      <group
        ref={group}
        onPointerOver={() => { hovered.current = true; document.body.style.cursor = 'pointer'; }}
        onPointerOut={() => { hovered.current = false; document.body.style.cursor = ''; }}
        onClick={(e) => { e.stopPropagation(); onFlip(); }}
      >
        <mesh geometry={geo.face} material={materials.face} />
        <mesh geometry={geo.back} material={materials.back} />
        <mesh geometry={geo.rim} material={materials.rim} />
        <mesh geometry={geo.side} material={materials.side} />
        <mesh geometry={geo.rimBack} material={materials.rim} />
      </group>
    </>
  );
}

function Studio({ lite, onReady }: { lite: boolean; onReady: () => void }) {
  const { gl, scene } = useThree();
  useEffect(() => {
    let alive = true;
    let target: THREE.WebGLRenderTarget | null = null;
    studioEnvironment(gl, lite).then((env) => {
      if (!alive) { env.dispose(); return; }
      target = env;
      scene.environment = env.texture;
      scene.environmentIntensity = 1.05;
      // 摄影棚是给锁布的光，正前方有柔光箱；章正对镜头时会把它整片映在黑釉上。
      // 把环境转开一些，柔光箱的倒影只在章摆动时从釉面上扫过
      scene.environmentRotation.set(0.28, 0.75, 0);
      onReady();
    });
    return () => {
      alive = false;
      scene.environment = null;
      scene.environmentRotation.set(0, 0, 0);
      target?.dispose();
    };
  }, [gl, scene, lite, onReady]);
  return null;
}

export default function MedalScene({ inscription, flipped, onFlip, reveal, lite = false, reducedMotion = false, onReady }: MedalSceneProps) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [envReady, setEnvReady] = useState(false);
  const maxAniso = useRef(4);
  const key = `${inscription.badge}|${inscription.title}|${inscription.name}|${inscription.holder}|${inscription.serial}|${inscription.time}|${lite}`;

  useEffect(() => {
    let alive = true;
    buildMedalTextures(inscription, lite, maxAniso.current).then((textures) => {
      if (alive) setLoaded({ key, badge: inscription.badge, textures });
      else textures.dispose();
    });
    return () => { alive = false; };
    // key 已经涵盖 inscription 的所有字段
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  // 换上新的之后，旧的那套才释放
  useEffect(() => () => { loaded?.textures.dispose(); }, [loaded]);

  const onEnvReady = useCallback(() => setEnvReady(true), []);
  const ready = !!loaded && envReady;
  useEffect(() => { if (ready) onReady?.(); }, [ready, onReady]);

  return (
    <Canvas
      dpr={lite ? [1, 1.5] : [1, 2]}
      frameloop={ready ? 'always' : 'demand'}
      gl={{ antialias: true, alpha: true, powerPreference: 'high-performance' }}
      camera={{ fov: 26, near: 0.1, far: 40, position: [0, 0, 5.2] }}
      onCreated={({ gl }) => {
        gl.toneMapping = THREE.AgXToneMapping;
        gl.toneMappingExposure = 1.1;
        gl.setClearColor(0x000000, 0);
        maxAniso.current = gl.capabilities.getMaxAnisotropy();
      }}
    >
      <Studio lite={lite} onReady={onEnvReady} />
      <hemisphereLight args={['#f3e7d4', '#120e0b', 0.25]} />
      <directionalLight position={[-3, 4, 5]} intensity={1.2} color="#ffe6c8" />
      {loaded && (
        <Medal loaded={loaded} waiting={loaded.key !== key} flipped={flipped} onFlip={onFlip} reveal={reveal} lite={lite} reducedMotion={reducedMotion} />
      )}
    </Canvas>
  );
}
