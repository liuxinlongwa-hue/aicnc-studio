/**
 * 圆弧/圆 → 折线 的统一离散精度契约（前后端一致：弦高 ≤ 0.01mm）。
 *
 * 背景：circle/arc 若用固定 64 点等低分辨率折线近似，弦高（弧中点到弦的距离）
 * 在半径 24 时约 0.029mm、半径 60 时约 0.07mm → 仿真里圆/弧型腔边界会呈锯齿。
 * 这里统一按弦高容差自适应细分：
 *   θ = 2·acos(1 - tol / r)   （一段弦对应的圆心角）
 *   n = ceil(sweep / θ)
 */
export const ARC_CHORD_TOL_MM = 0.01;
/** 极端半径下的安全上限，避免顶点数失控。 */
export const MAX_ARC_SEGMENTS = 4096;

/** 按弦高容差求一段圆弧（圆心角 sweepRad，弧度）至少需要多少段。 */
export function arcSegmentCount(
  radius: number,
  sweepRad: number = Math.PI * 2,
  chordTol: number = ARC_CHORD_TOL_MM,
): number {
  const r = Math.max(Math.abs(radius), 1e-6);
  const tol = Math.max(1e-4, Math.min(chordTol, r * 0.5));
  const step = 2 * Math.acos(Math.max(-1, Math.min(1, 1 - tol / r)));
  const sweep = Math.abs(sweepRad);
  if (sweep < 1e-12) return 1;
  return Math.max(1, Math.min(MAX_ARC_SEGMENTS, Math.ceil(sweep / Math.max(step, 1e-9))));
}

/** 圆按弦高容差自适应采样为闭合多边形顶点（不重复首点，角度从 0 开始逆时针）。 */
export function circlePolygonPoints(
  cx: number,
  cy: number,
  radius: number,
  chordTol: number = ARC_CHORD_TOL_MM,
): Array<[number, number]> {
  const r = Math.max(0.01, radius);
  const n = arcSegmentCount(r, Math.PI * 2, chordTol);
  const pts: Array<[number, number]> = [];
  for (let i = 0; i < n; i++) {
    const a = (Math.PI * 2 * i) / n;
    pts.push([cx + r * Math.cos(a), cy + r * Math.sin(a)]);
  }
  return pts;
}

/** 中心角为 sweepRad 的圆弧，按弦高容差逐点采样（含首尾端点）。 */
export function sampleArcByChord(
  cx: number,
  cy: number,
  radius: number,
  startAngle: number,
  sweepRad: number,
  chordTol: number = ARC_CHORD_TOL_MM,
  minSegments = 1,
): Array<[number, number]> {
  const r = Math.max(Math.abs(radius), 1e-6);
  const n = Math.max(minSegments, arcSegmentCount(r, sweepRad, chordTol));
  const pts: Array<[number, number]> = [];
  for (let i = 0; i <= n; i++) {
    const th = startAngle + (sweepRad * i) / n;
    pts.push([cx + r * Math.cos(th), cy + r * Math.sin(th)]);
  }
  return pts;
}

/** 旧 64 点圆（r=24）的最大弦高约 0.029mm；返回给定半径在 n 段均分下的弦高，便于测试断言。 */
export function chordHeightForSegments(radius: number, segments: number): number {
  const n = Math.max(1, segments);
  return Math.abs(radius) * (1 - Math.cos(Math.PI / n));
}
