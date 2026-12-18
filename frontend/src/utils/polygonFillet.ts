import { arcSegmentCount } from './arcSampling';

/** 给多边形的凸角加内圆角（凸角），返回新的顶点序列（保留外形尺寸，不向质心缩）。 */
export function filletPolygonCorners(points: Array<[number, number]>, radius: number): Array<[number, number]> {
  const n = points.length;
  if (n < 3 || radius <= 0.01) return points.map((p) => [p[0], p[1]]);
  let area = 0;
  for (let i = 0; i < n; i++) {
    const a = points[i];
    const b = points[(i + 1) % n];
    area += a[0] * b[1] - b[0] * a[1];
  }
  const p = area < 0 ? [...points].reverse() : points;
  const out: Array<[number, number]> = [];
  for (let i = 0; i < n; i++) {
    const v = p[i];
    const prev = p[(i - 1 + n) % n];
    const next = p[(i + 1) % n];
    const ux = prev[0] - v[0];
    const uy = prev[1] - v[1];
    const wx = next[0] - v[0];
    const wy = next[1] - v[1];
    const lu = Math.hypot(ux, uy);
    const lw = Math.hypot(wx, wy);
    if (lu < 1e-6 || lw < 1e-6) {
      out.push([v[0], v[1]]);
      continue;
    }
    // 从 v 指向 prev/next 的两个向量：CCW 凸角处叉积 < 0
    const cross = ux * wy - uy * wx;
    if (cross >= -1e-6) {
      out.push([v[0], v[1]]);
      continue;
    }
    const cosA = Math.max(-1, Math.min(1, (ux * wx + uy * wy) / (lu * lw)));
    const alpha = Math.acos(cosA); // 内角
    if (alpha < 0.15 || alpha > Math.PI - 0.15) {
      out.push([v[0], v[1]]);
      continue;
    }
    const maxT = Math.min(lu, lw) * 0.45;
    const t = Math.min(radius / Math.tan(alpha / 2), maxT);
    if (t < 0.05) {
      out.push([v[0], v[1]]);
      continue;
    }
    const rr = t * Math.tan(alpha / 2);
    const p1: [number, number] = [v[0] + (ux / lu) * t, v[1] + (uy / lu) * t];
    const p2: [number, number] = [v[0] + (wx / lw) * t, v[1] + (wy / lw) * t];
    let bx = ux / lu + wx / lw;
    let by = uy / lu + wy / lw;
    const bl = Math.hypot(bx, by);
    if (bl < 1e-6) {
      out.push([v[0], v[1]]);
      continue;
    }
    bx /= bl;
    by /= bl;
    const center = [v[0] + bx * (rr / Math.sin(alpha / 2)), v[1] + by * (rr / Math.sin(alpha / 2))];
    const a1 = Math.atan2(p1[1] - center[1], p1[0] - center[0]);
    const a2 = Math.atan2(p2[1] - center[1], p2[0] - center[0]);
    let delta = a2 - a1;
    while (delta < 0) delta += Math.PI * 2;
    while (delta > Math.PI * 2) delta -= Math.PI * 2;
    // 凸角从 p1 到 p2 逆时针扫过；大于 180° 说明方向判断异常，直接保留原角
    if (delta <= 1e-4 || delta > Math.PI) {
      out.push([v[0], v[1]]);
      continue;
    }
    // 弦高 ≤0.01mm 自适应（旧固定 12° 步长：大 R 圆角会用很少的折线段）
    const steps = Math.max(3, arcSegmentCount(rr, delta));
    for (let j = 0; j <= steps; j++) {
      const ang = a1 + (delta * j) / steps;
      out.push([
        Math.round((center[0] + rr * Math.cos(ang)) * 100) / 100,
        Math.round((center[1] + rr * Math.sin(ang)) * 100) / 100,
      ]);
    }
  }
  return out;
}
