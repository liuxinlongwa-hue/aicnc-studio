import { describe, expect, it } from 'vitest';
import type { FeatureItem, PartModel } from '../types/cnc';
import { applyPatchesToPart, formatPatchCompact } from './applyPatches';

function makeHole(id: string, over: Partial<FeatureItem> = {}): FeatureItem {
  return {
    id,
    name: '孔 ' + id,
    type: 'hole',
    x: 20,
    y: 20,
    diameter: 8,
    depth: 10,
    through: false,
    corner_radius: 0,
    hole_strategy: 'auto',
    wall_finish_allowance: 0.15,
    floor_finish_allowance: 0.1,
    chamfer: 0,
    enabled: true,
    notes: '',
    ...over,
  };
}

function makePart(): PartModel {
  return {
    id: 'p_test',
    name: '测试板',
    source: 'preset',
    length_x: 100,
    width_y: 80,
    thickness_z: 20,
    stock_x: 104,
    stock_y: 84,
    stock_z: 21.5,
    stock_top_allowance: 1,
    origin_mode: 'top_center',
    material_id: 'a3_steel',
    dimensions_verified: true,
    features: [
      makeHole('f_top', { name: '顶面飞面', type: 'top_face', x: 50, y: 40, length: 100, width: 80, depth: 1 }),
      makeHole('h1'),
      makeHole('h2', { x: 70, y: 60, diameter: 12 }),
    ],
  };
}

describe('applyPatchesToPart', () => {
  it('忽略 override scope，不改动几何', () => {
    const part = makePart();
    const out = applyPatchesToPart(part, [
      { target_scope: 'override', feature_id: 'h1', field: 'rpm', field_label: '转速', old_value: 1000, new_value: 1500, reason: 'x', feature_name: '孔 h1' },
    ]);
    expect(out.features.map((f) => f.id)).toEqual(part.features.map((f) => f.id));
  });

  it('按 feature_id 局部修改孔径', () => {
    const out = applyPatchesToPart(makePart(), [
      { target_scope: 'feature', feature_id: 'h1', field: 'diameter', field_label: '孔径', old_value: 8, new_value: 10, reason: 'x', feature_name: '孔 h1' },
    ]);
    expect(out.features.find((f) => f.id === 'h1')?.diameter).toBe(10);
    expect(out.features.find((f) => f.id === 'h2')?.diameter).toBe(12);
  });

  it('新增特征不重复插入', () => {
    const base = makePart();
    const nf = makeHole('h_new', { name: '新孔', diameter: 6 });
    const out = applyPatchesToPart(base, [
      { target_scope: 'add_feature', feature_id: 'h_new', field: 'feature', field_label: '新增', old_value: null, new_value: nf, reason: 'x', feature_name: '新孔' },
      { target_scope: 'add_feature', feature_id: 'h_new', field: 'feature', field_label: '新增', old_value: null, new_value: nf, reason: 'x', feature_name: '新孔' },
    ]);
    expect(out.features.filter((f) => f.id === 'h_new')).toHaveLength(1);
  });

  it('删除特征不会删除 top_face', () => {
    const out = applyPatchesToPart(makePart(), [
      { target_scope: 'delete_feature', feature_id: 'h1', field: 'delete', field_label: '删除', old_value: '孔 h1', new_value: '已移除', reason: 'x', feature_name: '孔 h1' },
      { target_scope: 'delete_feature', feature_id: 'f_top', field: 'delete', field_label: '删除', old_value: '顶面飞面', new_value: '已移除', reason: 'x', feature_name: '顶面飞面' },
    ]);
    expect(out.features.some((f) => f.id === 'h1')).toBe(false);
    expect(out.features.some((f) => f.id === 'f_top')).toBe(true);
  });

  it('改长度会同步抬升毛坯长度（有毛坯时）', () => {
    const out = applyPatchesToPart(makePart(), [
      { target_scope: 'part', feature_id: '__part__', field: 'length_x', field_label: '长度', old_value: 100, new_value: 120, reason: 'x', feature_name: '零件' },
    ]);
    expect(out.length_x).toBe(120);
    expect(out.stock_x).toBe(124);
  });
});

describe('formatPatchCompact', () => {
  it('删除/新增走专门文案', () => {
    expect(formatPatchCompact({ target_scope: 'delete_feature', feature_id: 'h1', field: 'delete', field_label: '删除', old_value: 'x', new_value: 'y', reason: '', feature_name: '孔 A' })).toContain('删除');
    expect(formatPatchCompact({ target_scope: 'add_feature', feature_id: 'h1', field: 'feature', field_label: '新增', old_value: 'x', new_value: 'y', reason: '', feature_name: '孔 A' })).toContain('新增');
  });
});
