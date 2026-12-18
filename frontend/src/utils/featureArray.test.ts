import { describe, expect, it } from 'vitest';
import type { FeatureItem, PartModel } from '../types/cnc';
import { buildArrayCopies, buildMirrorCopies, buildDuplicateCopies, buildCircularCopies } from './featureArray';

function makePart(): PartModel {
  return {
    id: 'p', name: 't', source: 'preset', length_x: 100, width_y: 80, thickness_z: 20,
    stock_x: 104, stock_y: 84, stock_z: 22, stock_top_allowance: 1,
    origin_mode: 'top_front_left', material_id: 'a3_steel', dimensions_verified: true,
    features: [],
  } as unknown as PartModel;
}

function hole(over: Partial<FeatureItem> = {}): FeatureItem {
  return {
    id: 'h1', name: '孔1', type: 'hole', x: 20, y: 30, diameter: 8, depth: 10, through: false,
    corner_radius: 0, hole_strategy: 'auto', wall_finish_allowance: 0, floor_finish_allowance: 0,
    chamfer: 0, enabled: true, notes: '', ...over,
  } as FeatureItem;
}

describe('featureArray 阵列/镜像/复制', () => {
  it('线性阵列 X：生成副本并平移 polygon_points', () => {
    const src = hole({ polygon_points: [[16, 26], [24, 26], [24, 34], [16, 34]] });
    const res = buildArrayCopies([src], makePart(), { axis: 'x', count: 3, spacing: 20 });
    expect(res.ok).toBe(true);
    expect(res.copies).toHaveLength(2);
    expect(res.copies.map((c) => c.x)).toEqual([40, 60]);
    expect(res.copies[0].polygon_points?.[0]).toEqual([36, 26]);
    expect(new Set([src.id, ...res.copies.map((c) => c.id)]).size).toBe(3);
  });

  it('线性阵列 Y：平移 y', () => {
    const res = buildArrayCopies([hole()], makePart(), { axis: 'y', count: 2, spacing: 10 });
    expect(res.ok).toBe(true);
    expect(res.copies[0].y).toBe(40);
  });

  it('阵列超出零件范围时拒绝', () => {
    const res = buildArrayCopies([hole()], makePart(), { axis: 'x', count: 5, spacing: 30 });
    expect(res.ok).toBe(false);
    expect(res.copies).toHaveLength(0);
  });

  it('镜像 X / Y：关于零件中心线翻转并镜像 polygon', () => {
    const src = hole({ polygon_points: [[16, 26], [24, 26], [24, 34], [16, 34]] });
    const rx = buildMirrorCopies([src], makePart(), 'x');
    expect(rx.ok).toBe(true);
    expect(rx.copies[0].x).toBe(80);
    expect(rx.copies[0].polygon_points?.[0]).toEqual([84, 26]);
    const ry = buildMirrorCopies([src], makePart(), 'y');
    expect(ry.copies[0].y).toBe(50);
  });

  it('复制一份：偏移 12mm，越界改向左', () => {
    const r = buildDuplicateCopies([hole()], makePart());
    expect(r.ok).toBe(true);
    expect(r.copies[0].x).toBe(32);
    const near = hole({ x: 96 });
    const r2 = buildDuplicateCopies([near], makePart());
    expect(r2.copies[0].x).toBe(84);
  });

  it('顶面飞面不可阵列/镜像', () => {
    const top = hole({ id: 'f_top', type: 'top_face' });
    expect(buildArrayCopies([top], makePart(), { axis: 'x', count: 2, spacing: 10 }).ok).toBe(false);
  });
});

describe('featureArray 圆形阵列（极坐标）', () => {
  it('360° 4 等分：绕零件中心 (50,40) 旋转 90° 步进', () => {
    const res = buildCircularCopies([hole({ x: 80, y: 40 })], makePart(), { count: 4 });
    expect(res.ok).toBe(true);
    expect(res.copies).toHaveLength(3);
    expect(res.copies.map((c) => [c.x, c.y])).toEqual([[50, 70], [20, 40], [50, 10]]);
  });

  it('180° 扇形 3 个：步进 90°，含首尾', () => {
    const res = buildCircularCopies([hole({ x: 80, y: 40 })], makePart(), { count: 3, totalAngle: 180 });
    expect(res.ok).toBe(true);
    expect(res.copies.map((c) => [c.x, c.y])).toEqual([[50, 70], [20, 40]]);
  });

  it('polygon_points 随圆心旋转', () => {
    const src = hole({ x: 80, y: 40, polygon_points: [[78, 36], [82, 36], [82, 44], [78, 44]] });
    const res = buildCircularCopies([src], makePart(), { count: 4 });
    expect(res.ok).toBe(true);
    expect(res.copies[0].polygon_points?.[0]).toEqual([54, 68]);
  });

  it('旋转后越界 → 拒绝', () => {
    const res = buildCircularCopies([hole({ x: 95, y: 40 })], makePart(), { count: 4 });
    expect(res.ok).toBe(false);
  });

  it('特征在旋转中心 → 拒绝（会重合）', () => {
    const res = buildCircularCopies([hole({ x: 50, y: 40 })], makePart(), { count: 4 });
    expect(res.ok).toBe(false);
  });

  it('自定义旋转中心', () => {
    const res = buildCircularCopies([hole({ x: 80, y: 40 })], makePart(), { count: 2, cx: 60, cy: 40, totalAngle: 180 });
    expect(res.ok).toBe(true);
    expect(res.copies[0].x).toBeCloseTo(40, 2);
    expect(res.copies[0].y).toBeCloseTo(40, 2);
  });
});
