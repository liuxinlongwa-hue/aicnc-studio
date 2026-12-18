import { describe, expect, it } from 'vitest';
import { VIEWPORT_GRID_GAP, viewportGridPlacement } from './viewportGrid';

/** 清空后（handleClearAll / 后端确定性清空）的 part：has_body=false、has_stock=false，但尺寸/毛坯字段仍保留旧值 */
const clearedPart = {
  has_body: false,
  thickness_z: 20,
  stock_z: 21.5,
  stock_top_allowance: 1,
};

describe('viewportGridPlacement：工作台网格贴住参照底面', () => {
  it('有实体：网格贴零件/毛坯底面（v0.9.74 公式 min(-thickness, allowance - stock_z)）', () => {
    const g = viewportGridPlacement({ has_body: true, thickness_z: 20, stock_z: 21.5, stock_top_allowance: 1 }, 100);
    expect(g.bottomY).toBe(-20.5);
    expect(g.y).toBe(-20.5 - VIEWPORT_GRID_GAP);
    expect(g.visible).toBe(true);
  });

  it('薄板：网格贴毛坯底面，不再悬空 20+mm', () => {
    const g = viewportGridPlacement({ has_body: true, thickness_z: 5, stock_z: 6.5, stock_top_allowance: 1 }, 100);
    expect(g.bottomY).toBe(-5.5);
    expect(g.y).toBeCloseTo(-5.55, 10);
  });

  it('精料无毛坯（allowance=0, stock_z=thickness_z）：网格贴零件底面', () => {
    const g = viewportGridPlacement({ has_body: true, thickness_z: 18, stock_z: 18, stock_top_allowance: 0 }, 100);
    expect(g.bottomY).toBe(-18);
  });

  it('旧存档缺 has_body 字段：按有实体处理（保持原逻辑）', () => {
    const g = viewportGridPlacement({ thickness_z: 20, stock_z: 21.5, stock_top_allowance: 1 }, 100);
    expect(g.bottomY).toBe(-20.5);
  });

  it('清空后的空文档：不再用旧 thickness_z/stock_z，网格贴 XY 基准面 y=0（坐标系底面）', () => {
    const g = viewportGridPlacement(clearedPart, 100);
    expect(g.bottomY).toBe(0);
    expect(g.y).toBe(-VIEWPORT_GRID_GAP);
    // 回归：旧逻辑会算出 -20.55，比 XY 基准面低 20mm，正是「坐标系没粘着网格」
    expect(g.y).not.toBe(Math.min(-20, 1 - 21.5) - VIEWPORT_GRID_GAP);
  });

  it('清空后旋转到基准面下方：相机低于底面 1mm 以上时隐藏网格', () => {
    expect(viewportGridPlacement(clearedPart, 0).visible).toBe(true);
    expect(viewportGridPlacement(clearedPart, -0.99).visible).toBe(true);
    expect(viewportGridPlacement(clearedPart, -1).visible).toBe(false);
    expect(viewportGridPlacement(clearedPart, -30).visible).toBe(false);
  });

  it('有实体时：相机低于零件/毛坯底面 1mm 以上仍隐藏网格（原行为不变）', () => {
    const solid = { has_body: true, thickness_z: 20, stock_z: 21.5, stock_top_allowance: 1 };
    expect(viewportGridPlacement(solid, -20).visible).toBe(true);
    expect(viewportGridPlacement(solid, -21.5).visible).toBe(false);
  });
});
