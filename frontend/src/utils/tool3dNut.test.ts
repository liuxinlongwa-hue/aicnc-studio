import { describe, expect, it } from 'vitest';
import type * as THREE from 'three';
import { buildRealisticToolAssembly } from './tool3d';
import type { ToolItem } from '../types/cnc';

const tool: ToolItem = {
  id: 't1',
  t_number: 1,
  name: 'Ø6 立铣刀',
  type: 'end_mill',
  diameter: 6,
  flutes: 4,
  flute_length: 16,
  stickout: 26,
  material: '硬质合金',
  coating: 'AlTiN',
  suitable_for_steel: true,
  notes: '',
};

/** 纯圆螺母：同一高度的顶点角度分布间隔应均匀且很小（六角=60° 会很粗） */
function maxAngularGapOfNut(mesh: THREE.Mesh): number {
  const pos = mesh.geometry.attributes.position;
  const angs = new Set<number>();
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i);
    const z = pos.getZ(i);
    if (Math.hypot(x, z) < 1e-3) continue;
    angs.add(Math.round(Math.atan2(z, x) * 1000) / 1000);
  }
  const sorted = [...angs].sort((a, b) => a - b);
  let gap = 0;
  for (let i = 1; i < sorted.length; i++) gap = Math.max(gap, sorted[i] - sorted[i - 1]);
  gap = Math.max(gap, sorted[0] + Math.PI * 2 - sorted[sorted.length - 1]);
  return gap;
}

describe('仿真刀具 ER 锁紧螺母为纯圆形', () => {
  for (const cat of ['desktop', 'industrial'] as const) {
    it(`${cat}: 黑色 ER 螺母不是多边形棱角`, () => {
      const { spinGroup } = buildRealisticToolAssembly(tool, cat);
      const dark = spinGroup.children.filter((o) => {
        const m = o as THREE.Mesh;
        if (!m.isMesh || !m.material) return false;
        const mat = m.material as THREE.MeshStandardMaterial;
        return mat.color && mat.color.getHexString() === '11161f';
      }) as THREE.Mesh[];
      // 工业档还有 V 槽是同一黑氧化色；只要找到 ER 螺母即可
      expect(dark.length).toBeGreaterThan(0);
      const gaps = dark.map((m) => maxAngularGapOfNut(m));
      expect(Math.min(...gaps)).toBeLessThan(0.2); // 64 段 ≈ 0.098 rad；六角是 1.047 rad
      for (const g of gaps) expect(g).toBeLessThan(0.2);
    });
  }
});
