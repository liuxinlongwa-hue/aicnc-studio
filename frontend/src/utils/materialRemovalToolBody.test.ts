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
  id: 't1', t_number: 1, name: 'Ø6 平底立铣刀', type: 'end_mill', diameter: 6, flutes: 3,
  flute_length: 20, stickout: 30, shank_diameter: 10, material: 'carbide', coating: 'AlTiN',
  suitable_for_steel: true, enabled: true, notes: '', spindle_direction: 'M03',
} as unknown as ToolItem;

describe('仿真 3D 刀体碰撞查询 maxTopAround', () => {
  it('初始毛坯：刀柄圆环内查到毛坯顶面 zInit', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    expect(sim.maxTopAround(20, 20, 3.05, 5.05)).toBeCloseTo(1, 3);
  });
  it('切过一条 Ø6 槽后：刀刃内已切空，刀柄圆环仍有毛坯顶面', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    const segs: ToolpathSegment[] = [
      { kind: 'cut', x1: 3, y1: 20, z1: -2, x2: 37, y2: 20, z2: -2, feed: 400, op_id: 'op1', tool_number: 1 },
    ];
    sim.syncToCursor(segs, 0, 1, new Map([[1, tool]]));
    expect(sim.maxTopAround(20, 20, 0.1, 2.9)).toBeLessThan(-1);
    expect(sim.maxTopAround(20, 20, 3.05, 5.05)).toBeCloseTo(1, 3);
  });
});
