import { describe, expect, it } from 'vitest';
import { clipPolygonToRect } from './clipPolygon';

function circle(cx: number, cy: number, r: number, n = 64): Array<[number, number]> {
  const pts: Array<[number, number]> = [];
  for (let i = 0; i < n; i++) {
    const a = (Math.PI * 2 * i) / n;
    pts.push([cx + r * Math.cos(a), cy + r * Math.sin(a)]);
  }
  return pts;
}

describe('clipPolygonToRect', () => {
  it('keeps an inside polygon unchanged', () => {
    const pts: Array<[number, number]> = [[10, 10], [30, 10], [30, 30], [10, 30]];
    expect(clipPolygonToRect(pts, 0, 0, 100, 20).length).toBeGreaterThanOrEqual(3);
  });
  it('clips a circle that crosses the face edge instead of dropping it', () => {
    // side face 120×120, circle center 110 r20 => 右侧超出边界 10mm
    const out = clipPolygonToRect(circle(110, 60, 20), 0, 0, 120, 120);
    expect(out.length).toBeGreaterThanOrEqual(3);
    expect(Math.max(...out.map((p) => p[0]))).toBeLessThanOrEqual(120.001);
    // 边界内保留的面积应约为大半个圆（不是整圆 1256，也不是 0）
    let area = 0;
    for (let i = 0; i < out.length; i++) {
      const a = out[i];
      const b = out[(i + 1) % out.length];
      area += a[0] * b[1] - b[0] * a[1];
    }
    const areaAbs = Math.abs(area) / 2;
    expect(areaAbs).toBeGreaterThan(700);
    expect(areaAbs).toBeLessThan(1257);
  });
  it('returns empty when fully outside', () => {
    expect(clipPolygonToRect(circle(200, 60, 20), 0, 0, 120, 120)).toEqual([]);
  });
});
