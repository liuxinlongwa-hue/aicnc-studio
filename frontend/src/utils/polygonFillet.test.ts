import { describe, expect, it } from 'vitest';
import { filletPolygonCorners } from './polygonFillet';

describe('filletPolygonCorners', () => {
  it('rounds convex corners without shrinking to the centroid', () => {
    const pts: Array<[number, number]> = [[0, 0], [60, 0], [60, 40], [0, 40]];
    const out = filletPolygonCorners(pts, 8);
    expect(out.length).toBeGreaterThan(4);
    expect(Math.min(...out.map((p) => p[0]))).toBeCloseTo(0, 1);
    expect(Math.max(...out.map((p) => p[0]))).toBeCloseTo(60, 1);
    expect(Math.min(...out.map((p) => p[1]))).toBeCloseTo(0, 1);
    expect(Math.max(...out.map((p) => p[1]))).toBeCloseTo(40, 1);
    // area is smaller than sharp rectangle but stays close (max corner error 8mm)
    let area = 0;
    for (let i = 0; i < out.length; i++) {
      const a = out[i];
      const b = out[(i + 1) % out.length];
      area += a[0] * b[1] - b[0] * a[1];
    }
    // 60×40 四角 R8 的精确面积约 2345（2400 − 4×64 + π×64）
    expect(Math.abs(area) / 2).toBeGreaterThan(2300);
    expect(Math.abs(area) / 2).toBeLessThan(2400);
  });

  it('keeps sharp points when radius is 0', () => {
    const pts: Array<[number, number]> = [[0, 0], [10, 0], [0, 10]];
    expect(filletPolygonCorners(pts, 0)).toEqual(pts);
  });
});
