import { describe, expect, it } from 'vitest';
import type { PartModel } from '../types/cnc';
import { clampDatumOffset, datumOffsetExists, datumPlaneName, datumPlaneSketchContext } from './datumPlane';

const part = { length_x: 100, width_y: 60, thickness_z: 20, datum_planes: [] } as unknown as PartModel;

describe('基准面工具', () => {
  it('生成 SketchPlaneContext: id 带 datum: 前缀，zOffset=offset', () => {
    const ctx = datumPlaneSketchContext(part, { id: 'dp1', name: '中间层', offset: -5 });
    expect(ctx.id).toBe('datum:dp1');
    expect(ctx.zOffset).toBe(-5);
    expect(ctx.planeWidth).toBe(100);
    expect(ctx.planeHeight).toBe(60);
    expect(ctx.planeAxes).toBe('X–Y');
    expect(ctx.label).toContain('中间层');
  });
  it('默认名 Z=offset', () => { expect(datumPlaneName({ id: 'a', offset: -3 })).toBe('基准面 Z=-3'); });
  it('clampDatumOffset 限制在 [-thickness+0.2, -0.2]', () => {
    expect(clampDatumOffset(part, -100)).toBe(-19.8);
    expect(clampDatumOffset(part, 5)).toBe(-0.2);
    expect(clampDatumOffset(part, -5)).toBe(-5);
  });
  it('datumOffsetExists 判断重复', () => {
    expect(datumOffsetExists(part, -5)).toBe(false);
    const withDp = { ...part, datum_planes: [{ id: 'a', offset: -5 }] } as unknown as PartModel;
    expect(datumOffsetExists(withDp, -5.02)).toBe(true);
  });
});
