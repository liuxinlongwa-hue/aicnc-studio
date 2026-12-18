import { describe, expect, it } from 'vitest';
import { analyzeUndercut } from './undercutCheck';
import type { SolidKernelMesh } from '../types/cnc';

function box(x0: number, x1: number, y0: number, y1: number, z0: number, z1: number) {
  const positions = [
    x0, y0, z0, x1, y0, z0, x1, y1, z0, x0, y1, z0,
    x0, y0, z1, x1, y0, z1, x1, y1, z1, x0, y1, z1,
  ];
  const indices = [
    0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7,
    0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5,
    2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7,
  ];
  return { positions, indices };
}

function merge(...boxes: Array<{ positions: number[]; indices: number[] }>): SolidKernelMesh {
  const positions: number[] = [];
  const indices: number[] = [];
  for (const b of boxes) {
    const offset = positions.length / 3;
    positions.push(...b.positions);
    for (const i of b.indices) indices.push(i + offset);
  }
  return { available: true, positions, indices };
}

describe('多层 dexel 倒扣体检', () => {
  it('普通方块：单值高度场，无倒扣', () => {
    const r = analyzeUndercut(merge(box(0, 20, 0, 20, -5, 0)), { length_x: 20, width_y: 20, thickness_z: 5 });
    expect(r.ok).toBe(true);
    expect(r.undercutColumns).toBe(0);
    expect(r.maxLayers).toBe(1);
  });

  it('T 形悬空：顶板下外侧悬空 → 报倒扣', () => {
    const m = merge(box(0, 40, 0, 40, -5, 0), box(10, 30, 10, 30, -10, -5));
    const r = analyzeUndercut(m, { length_x: 40, width_y: 40, thickness_z: 10 });
    expect(r.ok).toBe(false);
    expect(r.floatingColumns).toBeGreaterThan(0);
  });

  it('同列两层实体（中间挖空）→ multiLayer 计数', () => {
    const m = merge(box(0, 40, 0, 40, -10, -8), box(0, 40, 0, 40, -2, 0));
    const r = analyzeUndercut(m, { length_x: 40, width_y: 40, thickness_z: 10 });
    expect(r.ok).toBe(false);
    expect(r.multiLayerColumns).toBeGreaterThan(0);
    expect(r.maxLayers).toBeGreaterThanOrEqual(2);
  });
});
