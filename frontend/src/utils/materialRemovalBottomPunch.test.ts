import { describe, expect, it } from 'vitest';
import * as THREE from 'three';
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

function rayFromBelow(sim: StockSimulator, x: number, y: number): number {
  const g = sim.getGeometry();
  const mesh = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ side: THREE.DoubleSide }));
  const rc = new THREE.Raycaster(new THREE.Vector3(x, -30, -y), new THREE.Vector3(0, 1, 0));
  return rc.intersectObject(mesh, false).length;
}

describe('仿真底面：通孔打穿后底面也必须开口', () => {
  it('没打穿前底面有料（射线命中）', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    expect(rayFromBelow(sim, 20, 20)).toBeGreaterThan(0);
  });

  it('钻穿后射线从底部直穿过去（底面网格同步 punched）', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    const segs: ToolpathSegment[] = [
      { kind: 'plunge', x1: 20, y1: 20, z1: 1, x2: 20, y2: 20, z2: -12, feed: 100, op_id: 'op', tool_number: 1 },
    ];
    sim.syncToCursor(segs, 0, 1, new Map([[1, drill]]));
    expect(rayFromBelow(sim, 20, 20)).toBe(0);
    // 孔外的底料还在
    expect(rayFromBelow(sim, 10, 20)).toBeGreaterThan(0);
  });
});
