import { describe, expect, it } from 'vitest';
import type { PartModel } from '../types/cnc';
import { migrateClippedSketchOutlines } from './migrateClippedSketch';

describe('migrateClippedSketchOutlines', () => {
  it('restores the full circle from linked sketch for old clipped features', () => {
    const part = {
      id: 'p', length_x: 100, width_y: 80, features: [{
        id: 'f_clip', name: '超边圆', type: 'pocket', x: 82.5, y: 50, length: 35, width: 48,
        depth: 8, corner_radius: 0, sketch_clipped: true, enabled: true,
        polygon_points: [[65, 26], [100, 26], [100, 74], [65, 74]],
      }],
      sketch_entities: [{ id: 'sk1', kind: 'circle', cx: 89, cy: 50, diameter: 48,
        linked_feature_id: 'f_clip', sketch_plane_id: 'face_top' }],
    } as unknown as PartModel;
    const out = migrateClippedSketchOutlines(part);
    const f = out.features[0];
    // 只裁到边界外扩一个刀半径（默认 5.5mm），不是整个 64 点圆都保留（避免空刀）
    expect((f.polygon_points ?? []).length).toBeLessThan(64);
    expect((f.polygon_points ?? []).length).toBeGreaterThan(10);
    expect(Math.max(...(f.polygon_points ?? []).map((p) => p[0]))).toBeGreaterThan(100);
    expect(Math.max(...(f.polygon_points ?? []).map((p) => p[0]))).toBeLessThanOrEqual(105.6);
    expect(f.x).toBeLessThan(89);
    expect(f.length).toBeGreaterThan(35);
    expect(f.length).toBeLessThan(48);
  });
  it('leaves parts without clipped features untouched', () => {
    const part = { id: 'p', features: [], sketch_entities: [] } as unknown as PartModel;
    expect(migrateClippedSketchOutlines(part)).toBe(part);
  });
});
