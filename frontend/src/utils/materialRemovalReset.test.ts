import { describe, expect, it } from 'vitest';
import { StockSimulator } from './materialRemoval';
import type { PartModel, ToolItem, ToolpathSegment } from '../types/cnc';

const part = {
  id: 'p', name: 't', source: 'preset', length_x: 40, width_y: 40, thickness_z: 10,
  has_body: true, has_stock: true, stock_shape: 'rectangular', stock_x: 44, stock_y: 44, stock_z: 11,
  stock_top_allowance: 1, origin_mode: 'top_front_left', material_id: 'a3_steel',
  dimensions_verified: true, features: [],
} as unknown as PartModel;

const tool = {
  id: 't1', t_number: 1, name: 'Ø4 平底立铣刀', type: 'end_mill', diameter: 4, flutes: 4,
  flute_length: 20, stickout: 30, shank_diameter: 4, material: 'carbide', coating: 'AlTiN',
  suitable_for_steel: true, enabled: true, notes: '', spindle_direction: 'M03',
} as unknown as ToolItem;

function segs(): ToolpathSegment[] {
  return Array.from({ length: 260 }, (_, i) => ({
    kind: 'cut' as const, x1: 5 + (i % 30), y1: 10 + ((i * 7) % 20), z1: -1, x2: 5 + (i % 30) + 1,
    y2: 10 + ((i * 7) % 20), z2: -1, feed: 500, op_id: 'op1', tool_number: 1,
  }));
}

describe('reset() 清掉旧刀路 checkpoint', () => {
  it('重算刀路后 reset 不再复用上一版 zTop 快照', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    const s1 = segs();
    sim.syncToCursor(s1, s1.length - 1, 1, new Map([[1, tool]]));
    expect((sim as any).checkpoints.size).toBeGreaterThan(0);
    sim.reset();
    expect((sim as any).checkpoints.size).toBe(0);
    expect((sim as any).checkpointStride).toBe(0);
  });
});
