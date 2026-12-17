import { describe, expect, it } from 'vitest';
import { StockSimulator } from './materialRemoval';
import type { PartModel, StockShape, ToolItem, ToolpathSegment } from '../types/cnc';

function makePart(stockShape: StockShape = 'rectangular'): PartModel {
  return {
    id: 'test-part',
    name: '测试件',
    source: 'preset',
    length_x: 40,
    width_y: 40,
    thickness_z: 10,
    has_body: true,
    has_stock: true,
    stock_shape: stockShape,
    stock_x: 44,
    stock_y: 44,
    stock_z: 11,
    stock_diameter: 44,
    stock_top_allowance: 1,
    origin_mode: 'top_front_left',
    material_id: 'a3_steel',
    dimensions_verified: true,
    features: [],
  } as PartModel;
}

function makeSegments(n: number): ToolpathSegment[] {
  const segs: ToolpathSegment[] = [];
  for (let i = 0; i < n; i++) {
    const x = 2 + ((i * 7) % 36);
    const y = 2 + ((i * 11) % 36);
    segs.push({
      kind: 'cut',
      x1: x,
      y1: y,
      z1: -1,
      x2: x + 1,
      y2: y,
      z2: -1,
      feed: 600,
      op_id: 'op1',
      tool_number: 1,
    });
  }
  return segs;
}

function stateHash(sim: StockSimulator): string {
  const a = sim as unknown as { zTop: Float32Array; state: Uint8Array };
  let h1 = 0;
  let h2 = 0;
  for (let i = 0; i < a.zTop.length; i++) h1 = (h1 * 31 + Math.round(a.zTop[i] * 1000)) | 0;
  for (let i = 0; i < a.state.length; i++) h2 = (h2 * 31 + a.state[i]) | 0;
  return `${h1}:${h2}`;
}

describe('StockSimulator checkpoint', () => {
  it('回退到快照恢复的切削状态与全新前向模拟完全一致', () => {
    const part = makePart();
    const segs = makeSegments(400);
    const tools = new Map<number, ToolItem>();

    const fresh = new StockSimulator(part, { ox: 0, oy: 0 });
    fresh.syncToCursor(segs, 399, 0.5, tools);

    const back = new StockSimulator(part, { ox: 0, oy: 0 });
    back.syncToCursor(segs, 399, 1, tools);
    const full = stateHash(back);
    back.syncToCursor(segs, 399, 0.5, tools);

    expect(stateHash(back)).toBe(stateHash(fresh));
    expect(stateHash(back)).not.toBe(full);
    expect((back as unknown as { checkpoints: Map<number, unknown> }).checkpoints.size).toBeGreaterThan(0);
  });
});

describe('StockSimulator 底部封板', () => {
  for (const shape of ['rectangular', 'cylindrical', 'l_shaped', 'irregular_cast'] as StockShape[]) {
    it(`${shape} 毛坯底部都有封板顶点`, () => {
      const sim = new StockSimulator(makePart(shape), { ox: 0, oy: 0 });
      const geo = sim.getGeometry();
      const pos = geo.attributes.position.array as Float32Array;
      let bottomVerts = 0;
      for (let i = 0; i < pos.length; i += 3) {
        if (Math.abs(pos[i + 1] - sim.zBottom) < 1e-3) bottomVerts++;
      }
      expect(bottomVerts).toBeGreaterThan(0);
      expect(geo.index?.count ?? 0).toBeGreaterThan(0);
    });
  }
});
