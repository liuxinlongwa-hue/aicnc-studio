import { describe, expect, it } from 'vitest';
import {
  ARC_CHORD_TOL_MM,
  arcSegmentCount,
  chordHeightForSegments,
  circlePolygonPoints,
  sampleArcByChord,
} from './arcSampling';

function maxChordHeight(pts: Array<[number, number]>, cx: number, cy: number, r: number): number {
  let worst = 0;
  for (let i = 0; i < pts.length; i++) {
    const a = pts[i];
    const b = pts[(i + 1) % pts.length];
    const mx = (a[0] + b[0]) / 2;
    const my = (a[1] + b[1]) / 2;
    worst = Math.max(worst, r - Math.hypot(mx - cx, my - cy));
  }
  return worst;
}

describe('arcSampling 弦高自适应', () => {
  it('半径 24 的圆多边形：最大弦高 < 0.05mm（旧 64 点约 0.029mm 达不到 0.01 目标）', () => {
    const r = 24;
    const pts = circlePolygonPoints(100, 80, r);
    expect(pts.length).toBeGreaterThan(100);
    const sag = maxChordHeight(pts, 100, 80, r);
    expect(sag).toBeLessThan(0.05);
    expect(sag).toBeLessThanOrEqual(ARC_CHORD_TOL_MM + 1e-9);
  });

  it('按 n=ceil(π/acos(1-tol/r)) 自适应：半径越大点越多，且弦高始终 ≤ 0.01mm', () => {
    for (const r of [1, 5, 24, 60, 120]) {
      const pts = circlePolygonPoints(0, 0, r);
      expect(pts.length).toBe(arcSegmentCount(r, Math.PI * 2));
      expect(chordHeightForSegments(r, pts.length)).toBeLessThanOrEqual(ARC_CHORD_TOL_MM + 1e-9);
      expect(maxChordHeight(pts, 0, 0, r)).toBeLessThanOrEqual(ARC_CHORD_TOL_MM + 1e-9);
      expect(r - Math.hypot(pts[0][0], pts[0][1])).toBeLessThan(1e-9);
    }
    expect(arcSegmentCount(120, Math.PI * 2)).toBeGreaterThan(arcSegmentCount(24, Math.PI * 2));
  });

  it('半圆弧（半径 24）采样后弦高 < 0.05mm，首尾点精确落位', () => {
    const pts = sampleArcByChord(10, 20, 24, 0, Math.PI);
    expect(pts.length).toBeGreaterThan(20);
    expect(pts[0][0]).toBeCloseTo(34, 9);
    expect(pts[0][1]).toBeCloseTo(20, 9);
    expect(pts[pts.length - 1][0]).toBeCloseTo(-14, 9);
    expect(pts[pts.length - 1][1]).toBeCloseTo(20, 9);
    let worst = 0;
    for (let i = 0; i + 1 < pts.length; i++) {
      const a = pts[i];
      const b = pts[i + 1];
      worst = Math.max(worst, 24 - Math.hypot((a[0] + b[0]) / 2 - 10, (a[1] + b[1]) / 2 - 20));
    }
    expect(worst).toBeLessThan(0.05);
  });

  it('极小半径不产生 NaN 且至少 3 个顶点', () => {
    const pts = circlePolygonPoints(0, 0, 0.01);
    expect(pts.length).toBeGreaterThanOrEqual(3);
    expect(pts.every(([x, y]) => Number.isFinite(x) && Number.isFinite(y))).toBe(true);
  });
});
