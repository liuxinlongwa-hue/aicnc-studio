import { describe, expect, it } from 'vitest';
import type { SketchEntity } from '../types/cnc';
import { arcToClosedPolygon, sampleArcPoints } from './sketchGeometry';
import { filletPolygonCorners } from './polygonFillet';

/** 局部弦高：每个顶点到其前后相邻点连线的距离（旧低分辨率弧会明显 > 0.05mm）。 */
function maxVertexChordHeight(pts: number[][], closed = true): number {
  let worst = 0;
  const n = pts.length;
  const lo = closed ? 0 : 1;
  const hi = closed ? n : n - 1;
  for (let i = lo; i < hi; i++) {
    const a = pts[(i - 1 + n) % n];
    const b = pts[i];
    const c = pts[(i + 1) % n];
    const ac = Math.hypot(c[0] - a[0], c[1] - a[1]);
    if (ac < 1e-9) continue;
    const area2 = Math.abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]));
    worst = Math.max(worst, area2 / ac);
  }
  return worst;
}

function arcEntity(cx: number, cy: number, r: number, startDeg: number, endDeg: number): SketchEntity {
  const p = (deg: number) => [cx + r * Math.cos((deg * Math.PI) / 180), cy + r * Math.sin((deg * Math.PI) / 180)];
  const [x1, y1] = p(startDeg);
  const [x2, y2] = p(endDeg);
  const [mx, my] = p((startDeg + endDeg) / 2);
  return { id: 'a1', kind: 'arc', x1, y1, x2, y2, mid_x: mx, mid_y: my };
}

describe('sketch 弧采样：弦高 ≤0.01mm 自适应（取代固定 48/56/120 段）', () => {
  it('大半径长弧 sampleArcPoints(…,18) 不再用 120 段封顶 → 弦高 < 0.05mm', () => {
    // 旧版 n = max(18, min(120, ceil(arcLen))) → r200/359° 只有 120 段，弦高 0.068mm
    const ent = arcEntity(250, 200, 200, 0, 359);
    const pts = sampleArcPoints(ent, 18);
    expect(pts.length).toBeGreaterThan(250);
    expect(maxVertexChordHeight(pts, false)).toBeLessThan(0.05);
  });

  it('半径 24 半圆弧 sampleArcPoints 弦高 < 0.05mm', () => {
    const pts = sampleArcPoints(arcEntity(100, 80, 24, 0, 180));
    expect(pts.length).toBeGreaterThan(48);
    expect(maxVertexChordHeight(pts, false)).toBeLessThan(0.05);
    expect(Math.hypot(pts[0][0] - 124, pts[0][1] - 80)).toBeLessThan(0.02);
  });

  it('圆弧槽 arcToClosedPolygon（宽20、R24）端帽不再固定 14 段 → 弦高 < 0.05mm', () => {
    // 旧 capSteps=14 的半圆端帽（halfW=10）弦高 = 10*(1-cos 12.86°) = 0.25mm（2 点跨弦）
    const poly = arcToClosedPolygon(arcEntity(60, 60, 24, 20, 160), 'slot', 20);
    expect(poly).not.toBeNull();
    expect((poly ?? []).length).toBeGreaterThan(100);
    expect(maxVertexChordHeight(poly ?? [])).toBeLessThan(0.05);
  });

  it('多边形圆角 filletPolygonCorners(R8) 不再固定 15°步长 → 弦高 < 0.05mm', () => {
    // 旧 steps=max(3,min(24,ceil(delta/(π/12)))) → 90°/6步=15°，弦高 8*(1-cos15°)=0.27mm
    const out = filletPolygonCorners([[0, 0], [60, 0], [60, 40], [0, 40]], 8);
    expect(out.length).toBeGreaterThan(40);
    expect(maxVertexChordHeight(out)).toBeLessThan(0.05);
  });
});
