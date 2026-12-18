import { describe, expect, it } from 'vitest';
import { StockSimulator } from './materialRemoval';
import type { PartModel, ToolItem, ToolpathSegment } from '../types/cnc';

const part = {
  id: 'p', name: 't', source: 'preset', length_x: 40, width_y: 40, thickness_z: 10,
  has_body: true, has_stock: true, stock_shape: 'rectangular', stock_x: 44, stock_y: 44, stock_z: 11,
  stock_top_allowance: 1, origin_mode: 'top_front_left', material_id: 'a3_steel',
  dimensions_verified: true, features: [],
} as unknown as PartModel;

const drill = {
  id: 'd1', t_number: 1, name: 'Ø3.4 钻头', type: 'drill', diameter: 3.4, flutes: 2,
  flute_length: 20, stickout: 30, shank_diameter: 3.4, material: 'carbide', coating: 'AlTiN',
  suitable_for_steel: true, enabled: true, notes: '', spindle_direction: 'M03',
} as unknown as ToolItem;

describe('仿真：垂直 plunge 必须切到段尾深度 z2', () => {
  it('垂直下刀 len2=0 时旧代码 t=0 → zt=z1，永远切不到 z2（通孔没铣透的根因）', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    const segs: ToolpathSegment[] = [
      { kind: 'plunge', x1: 20, y1: 20, z1: 1, x2: 20, y2: 20, z2: -10.5, feed: 100, op_id: 'op', tool_number: 1 },
    ];
    sim.syncToCursor(segs, 0, 1, new Map([[1, drill]]));
    const zTop = (sim as any).zTop as Float32Array;
    const ix = Math.round((20 - sim.xMin) / sim.dx);
    const iy = Math.round((20 - sim.yMin) / sim.dy);
    expect(zTop[iy * sim.cols + ix]).toBeLessThan(-5);
  });

  it('等深 plunge 分段（peck 多次下钻）最后一段能钻透 zPunch', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    const mk = (z1: number, z2: number): ToolpathSegment => ({
      kind: 'plunge', x1: 20, y1: 20, z1, x2: 20, y2: 20, z2, feed: 100, op_id: 'op', tool_number: 1,
    });
    const segs = [mk(1, -3), mk(-3, -6), mk(-6, -9), mk(-9, -10.5)];
    sim.syncToCursor(segs, segs.length - 1, 1, new Map([[1, drill]]));
    const zTop = (sim as any).zTop as Float32Array;
    const ix = Math.round((20 - sim.xMin) / sim.dx);
    const iy = Math.round((20 - sim.yMin) / sim.dy);
    expect(zTop[iy * sim.cols + ix]).toBeLessThanOrEqual(sim.zPunch);
  });
});
