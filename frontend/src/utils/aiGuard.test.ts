import { describe, expect, it } from 'vitest';
import type { FeaturePatch, OperationOverride, PartModel, PlanResponse } from '../types/cnc';
import { assessPatchRisk } from './aiGuard';

function part(): PartModel {
  return {
    id: 'p', name: 'p', source: 'preset', length_x: 100, width_y: 80, thickness_z: 20,
    stock_x: 104, stock_y: 84, stock_z: 21.5, stock_top_allowance: 1, origin_mode: 'top_center',
    material_id: 'a3_steel', dimensions_verified: true, features: [],
  };
}

function plan() {
  return {
    machine: { min_rpm: 100, max_rpm: 8000 },
    operations: [
      { feature_id: 'f1', tool_id: 't4', feed_xy: 300, feed_z: 100, step_down: 1.0, step_over: 0.4 } as Partial<OperationOverride> & { feature_id: string },
    ],
  } as unknown as PlanResponse;
}

function patch(over: Partial<FeaturePatch> = {}): FeaturePatch {
  return {
    target_scope: 'feature', feature_id: 'f1', feature_name: '型腔', field: 'depth', field_label: '深度',
    old_value: 5, new_value: 6, reason: '', ...over,
  };
}

describe('assessPatchRisk', () => {
  it('普通小幅修改为 low', () => {
    const r = assessPatchRisk([patch()], part(), plan());
    expect(r.level).toBe('low');
  });

  it('删除特征升级为 high', () => {
    const r = assessPatchRisk([patch({ target_scope: 'delete_feature' })], part(), plan());
    expect(r.level).toBe('high');
  });

  it('转速超出机床范围升级为 high', () => {
    const r = assessPatchRisk([patch({ target_scope: 'override', field: 'rpm', new_value: 99999 })], part(), plan());
    expect(r.level).toBe('high');
  });

  it('进给变化超过 1.8 倍升级为 high', () => {
    const r = assessPatchRisk([patch({ target_scope: 'override', field: 'feed_xy', new_value: 900 })], part(), plan());
    expect(r.level).toBe('high');
  });

  it('拐角减速超出 45~100 升级为 high', () => {
    const r = assessPatchRisk([patch({ target_scope: 'override', field: 'corner_decel_pct', new_value: 10 })], part(), plan());
    expect(r.level).toBe('high');
  });
});
