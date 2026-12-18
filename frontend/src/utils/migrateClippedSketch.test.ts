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
    // 弦高 ≤0.01mm 自适应：半径 24 圆 109 点（旧固定 64 点）；裁到边界外扩一个刀半径后仍 >64 点、< 整圆
    const pts = f.polygon_points ?? [];
    expect(pts.length).toBeGreaterThan(64);
    expect(pts.length).toBeLessThan(109);
    expect(Math.max(...pts.map((p) => p[0]))).toBeGreaterThan(100);
    expect(Math.max(...pts.map((p) => p[0]))).toBeLessThanOrEqual(105.6);
    expect(f.x).toBeLessThan(89);
    expect(f.length).toBeGreaterThan(35);
    expect(f.length).toBeLessThan(48);
    // 弧段最大弦高 < 0.05mm（按圆几何量化；旧 64 点约 0.029mm）
    let maxSag = 0;
    for (let i = 0; i < pts.length; i++) {
      const a = pts[i];
      const b = pts[(i + 1) % pts.length];
      const mx = (a[0] + b[0]) / 2;
      const my = (a[1] + b[1]) / 2;
      if (mx > 105.4) continue; // 排除 x=105.5 的裁剪边界直边
      maxSag = Math.max(maxSag, 24 - Math.hypot(mx - 89, my - 50));
    }
    expect(maxSag).toBeLessThan(0.05);
  });
  it('leaves parts without clipped features untouched', () => {
    const part = { id: 'p', features: [], sketch_entities: [] } as unknown as PartModel;
    expect(migrateClippedSketchOutlines(part)).toBe(part);
  });
});
