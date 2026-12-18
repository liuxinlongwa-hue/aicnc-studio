import { describe, expect, it } from 'vitest';
import { StockSimulator } from './materialRemoval';
import type { PartModel, ToolItem, ToolpathSegment } from '../types/cnc';

/**
 * 仿真表面着色（state）回归：
 * 槽底出现「锯齿状绿色斑块」的根因是 state 只在「这一刀把高度压低 >0.002」的瞬间才写：
 * - 粗切后的槽底已经到层深 -4，精修环 z 同为 -4 不再压低 → 不会把粗切绿(1)/毛坯灰(0) 刷成精修亮绿(4)；
 * - 精修环之后紧跟的 lead_in 切入段 cutState=1，又可能把已经精修过的面涂回粗切绿；
 * - slot_mill 的圆角弧段 pass_role='corner' 也被映射成粗切绿。
 */
const part = {
  id: 'p', name: 't', source: 'preset', length_x: 40, width_y: 30, thickness_z: 10,
  has_body: true, has_stock: true, stock_shape: 'rectangular', stock_x: 44, stock_y: 34, stock_z: 11,
  stock_top_allowance: 1, origin_mode: 'top_front_left', material_id: 'a3_steel',
  dimensions_verified: true, features: [],
} as unknown as PartModel;

const mill = {
  id: 'm', t_number: 1, name: 'Ø6 立铣刀', type: 'end_mill', diameter: 6, flutes: 4,
  flute_length: 20, stickout: 30, enabled: true, spindle_direction: 'M03',
} as unknown as ToolItem;
const tools = new Map<number, ToolItem>([[1, mill]]);

function seg(
  x1: number, y1: number, z: number, x2: number, y2: number, role: ToolpathSegment['pass_role'],
): ToolpathSegment {
  return { kind: 'cut', x1, y1, z1: z, x2, y2, z2: z, pass_role: role, op_id: 'op', tool_number: 1 } as ToolpathSegment;
}

function stateAt(sim: StockSimulator, x: number, y: number): number {
  const ix = Math.round((x - sim.xMin) / sim.dx);
  const iy = Math.round((y - sim.yMin) / sim.dy);
  return (sim as any).state[iy * sim.cols + ix] as number;
}

describe('仿真 state 着色：精修面不能被粗切色/毛坯色污染', () => {
  it('精修刀路贴到已达层深的槽底时也要刷新 state=4（旧代码 : 只压低才写 state）', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    const rough = [seg(10, 15, -4, 30, 15, 'rough')];
    sim.syncToCursor(rough, rough.length - 1, 1, tools);
    expect(stateAt(sim, 20, 15)).toBe(1);

    const fin = [...rough, seg(10, 15, -4, 30, 15, 'finish')];
    sim.syncToCursor(fin, fin.length - 1, 1, tools);
    // 精修环没有压低高度（槽底已 -4），也要把整条带刷成精修亮绿 4；旧代码这里还是 1。
    for (let y = 13; y <= 17; y += 0.5) expect(stateAt(sim, 20, y)).toBe(4);
  });

  it('精修后的 lead_in 切入段（cutState=1）不能把精修面涂回粗切绿', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    const segs = [
      seg(10, 15, -4, 30, 15, 'rough'),
      seg(10, 15, -4, 30, 15, 'finish'),
      seg(20, 15, -4, 20, 18, 'lead_in'),
    ];
    sim.syncToCursor(segs, segs.length - 1, 1, tools);
    expect(stateAt(sim, 20, 15)).toBe(4);
    expect(stateAt(sim, 20, 17)).toBe(4);
  });

  it('slot_mill 的圆角弧段（pass_role=corner）算精修亮绿 state=4，不是粗切绿', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    const segs = [seg(10, 20, -4, 30, 20, 'corner')];
    sim.syncToCursor(segs, 0, 1, tools);
    expect(stateAt(sim, 20, 20)).toBe(4);
  });

  it('陡坡保边平滑只许压低、不许抬高（旧代码 : 槽端圆角过渡点被平均到 -2.2，冒出 1mm 高尖刺）', () => {
    const sim = new StockSimulator(part, { ox: 0, oy: 0 });
    const s: any = sim;
    const ix = Math.round((20 - sim.xMin) / sim.dx);
    const iy = Math.round((15 - sim.yMin) / sim.dy);
    const idx = iy * sim.cols + ix;
    // 实测槽端圆角过渡点：h=-3.627 + 邻域 L=1 R≈-4 D=1 U≈-4 → 旧平均 (2h+L+R+D+U)/6 = -2.21（抬高 1.42mm）
    s.zTop[idx] = -3.6273;
    s.zTop[idx - 1] = 1;
    s.zTop[idx + 1] = -3.9999;
    s.zTop[idx - sim.cols] = 1;
    s.zTop[idx + sim.cols] = -3.9986;
    s.dirtyX0 = ix; s.dirtyX1 = ix; s.dirtyY0 = iy; s.dirtyY1 = iy;
    s.flushDirtyRegion();
    expect(s.posArr[idx * 3 + 1]).toBeLessThanOrEqual(-3.6273 + 1e-6);
  });
});