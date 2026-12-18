import { describe, expect, it } from 'vitest';
import { reconcileThroughFeatures } from './simReconcile';
import type { PartModel } from '../types/cnc';

function makePart(): PartModel {
  return {
    length_x: 40, width_y: 40, thickness_z: 5,
    features: [{ id: 'h1', name: '中心孔 Ø10', type: 'hole', x: 20, y: 20, diameter: 10, depth: 5, through: true, enabled: true }],
  } as unknown as PartModel;
}

function makeView(z: number, modified?: (zTop: Float32Array) => void) {
  const cols = 101, rows = 101;
  const zTop = new Float32Array(cols * rows).fill(z);
  modified?.(zTop);
  return { zTop, cols, rows, xMin: 0, yMin: 0, dx: 0.4, dy: 0.4, zPunch: -4.88 };
}

describe('仿真 100% 对账（所见即所得）', () => {
  it('通孔真的打穿 → ok，message 带通过数', () => {
    const r = reconcileThroughFeatures(makePart(), makeView(-5.25), 0, 0);
    expect(r.ok).toBe(true);
    expect(r.checked).toBe(1);
    expect(r.message).toContain('通过');
  });

  it('孔中心还有料 z=0 → 报「没打穿」并指名特征', () => {
    const v = makeView(-5.25, (zt) => { zt[50 * 101 + 50] = 0; });
    const r = reconcileThroughFeatures(makePart(), v, 0, 0);
    expect(r.ok).toBe(false);
    expect(r.issues[0]).toContain('中心孔 Ø10');
    expect(r.issues[0]).toContain('没打穿');
  });
});
