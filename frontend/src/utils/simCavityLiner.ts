/**
 * 仿真腔体（pocket / slot / sketch_clipped 多边形）解析光滑侧壁的几何辅助。
 *
 * 背景：
 * 1) sketch_clipped 特征的 polygon_points 为了「刀心能越界清角」被外扩过（超出工件边界 ext mm），
 *    但真实实体是按 clipPolygonToPartRect 裁到工件内的。仿真 liner 若直接用原始 polygon_points，
 *    会沿原始轮廓把侧壁画到工件外面（上一版半圆型腔右下角多出一圈悬空墙）。
 * 2) 正交 dexel 高度场在每个切削边界外都有 ±aaRim 的过渡带（按网格顶点离散 → 顶口边缘出现锯齿），
 *    圆孔 liner 用 RingGeometry rim 遮住了这一圈；型腔 liner 之前只有竖直墙，没有顶口 rim。
 *    这里按真实轮廓向外生成一圈 rim 条带（对齐圆孔 rim 的 0.82mm 做法），把锯齿带遮住。
 */
import { clipPolygonToRect } from './clipPolygon';

export type XZPoint = [number, number];

/** 顶口 rim 沿轮廓外扩的宽度（与圆孔 rim 的 r + 0.82 一致，> dexel aaRim 带宽度）。 */
export const CAVITY_RIM_WIDTH = 0.82;
/** rim 平面略高于顶面（与圆孔 rim 的 0.04 一致），避免与 dexel 顶面 z-fighting。 */
export const CAVITY_RIM_Y = 0.04;

/** 工件矩形在世界（三坐标 x/z）里的范围，给 rim 外扩点做裁剪，防止画出工件外。 */
export interface CavityRimClipBounds {
  minX: number;
  maxX: number;
  minZ: number;
  maxZ: number;
}

export interface CavityRimGeometryData {
  positions: number[];
  indices: number[];
}

export function dedupeConsecutive(points: XZPoint[], eps = 1e-6): XZPoint[] {
  const out: XZPoint[] = [];
  for (let i = 0; i < points.length; i++) {
    const p = points[i];
    const q = out.length > 0 ? out[out.length - 1] : null;
    if (!q || Math.hypot(p[0] - q[0], p[1] - q[1]) > eps) out.push(p);
  }
  if (out.length > 1) {
    const a = out[0];
    const b = out[out.length - 1];
    if (Math.hypot(a[0] - b[0], a[1] - b[1]) <= eps) out.pop();
  }
  return out;
}

/**
 * 取仿真腔体 liner 的轮廓（工件坐标 [x, y]）：
 * - sketch_clipped 的 polygon_points 带外扩清角段（超出工件），必须裁回 [0,lx]×[0,ly]，与实体 CSG 一致；
 * - 其余 polygon 型腔原样返回；点数不足 3 或裁完为空时返回 []。
 */
export function clipCavityLinerContour(
  polygonPoints: number[][],
  sketchClipped: boolean | null | undefined,
  partLengthX: number,
  partWidthY: number,
): XZPoint[] {
  if (!polygonPoints || polygonPoints.length < 3) return [];
  const pts: XZPoint[] = polygonPoints.map(([x, y]) => [x, y]);
  if (!sketchClipped) return dedupeConsecutive(pts);
  const clipped = clipPolygonToRect(pts, 0, 0, partLengthX, partWidthY);
  if (clipped.length < 3) return [];
  return dedupeConsecutive(clipped);
}

/** 工件的矩形边界在 world x/z 坐标系里的范围（三坐标：x = px - ox，z = -(py - oy)）。 */
export function cavityRimWorldBounds(
  partLengthX: number,
  partWidthY: number,
  originX: number,
  originY: number,
): CavityRimClipBounds {
  return {
    minX: -originX,
    maxX: partLengthX - originX,
    minZ: originY - partWidthY,
    maxZ: originY,
  };
}

/**
 * 沿闭合轮廓（world [x,z]，任意绕序）向外生成一圈 rim 条带：
 * - 每个轮廓顶点取两条邻边的外法线平均（斜接，避免圆角外沿出现楔形缺口），外扩 width；
 * - 传入 clipBounds 时把外扩点夹回工件矩形（sketch_clipped 沿工件边界的那条直边 → 退化为零面积，自动跳过）；
 * - y 为 rim 的平面高度（默认 0.04）；返回可直接拼 BufferGeometry 的 positions / indices。
 */
export function buildCavityRimGeometry(
  contour: XZPoint[],
  options: { width?: number; y?: number; clipBounds?: CavityRimClipBounds | null } = {},
): CavityRimGeometryData {
  const width = options.width ?? CAVITY_RIM_WIDTH;
  const y = options.y ?? CAVITY_RIM_Y;
  const bounds = options.clipBounds ?? null;
  const n = contour.length;
  const empty: CavityRimGeometryData = { positions: [], indices: [] };
  if (n < 3 || width <= 0) return empty;

  // 有向面积：判断绕序，决定「外侧」方向（x-z 平面标准二维坐标）
  let area2 = 0;
  for (let i = 0; i < n; i++) {
    const a = contour[i];
    const b = contour[(i + 1) % n];
    area2 += a[0] * b[1] - b[0] * a[1];
  }
  if (Math.abs(area2) < 1e-9) return empty;
  const ccw = area2 > 0;

  const edgeNormal = (i: number): XZPoint => {
    const a = contour[i];
    const b = contour[(i + 1) % n];
    const dx = b[0] - a[0];
    const dz = b[1] - a[1];
    const len = Math.hypot(dx, dz) || 1;
    // CCW 多边形：边 (dx,dz) 的外法线为 (dz, -dx)；CW 取反
    return ccw ? [dz / len, -dx / len] : [-dz / len, dx / len];
  };

  const outer: XZPoint[] = [];
  for (let i = 0; i < n; i++) {
    const nPrev = edgeNormal((i - 1 + n) % n);
    const nNext = edgeNormal(i);
    let mx = nPrev[0] + nNext[0];
    let mz = nPrev[1] + nNext[1];
    const mlen = Math.hypot(mx, mz);
    if (mlen < 1e-6) {
      // 180° 退化尖刺：直接用本边法线
      mx = nNext[0];
      mz = nNext[1];
    } else {
      mx /= mlen;
      mz /= mlen;
    }
    // 斜接补偿：让外扩点到两条邻边的垂距都 = width（尖角处不被压窄）
    const cosHalf = Math.max(0.25, mx * nNext[0] + mz * nNext[1]);
    let ox = contour[i][0] + (mx * width) / cosHalf;
    let oz = contour[i][1] + (mz * width) / cosHalf;
    if (bounds) {
      ox = Math.max(bounds.minX, Math.min(bounds.maxX, ox));
      oz = Math.max(bounds.minZ, Math.min(bounds.maxZ, oz));
    }
    outer.push([ox, oz]);
  }

  const positions: number[] = [];
  const indices: number[] = [];
  for (let i = 0; i < n; i++) {
    positions.push(contour[i][0], y, contour[i][1]);
    positions.push(outer[i][0], y, outer[i][1]);
  }
  for (let i = 0; i < n; i++) {
    const j = (i + 1) % n;
    const a = i * 2;
    const b = i * 2 + 1;
    const c = j * 2;
    const d = j * 2 + 1;
    // 零面积（边界直边外扩被夹回 → 内外点重合）跳过，省掉退化三角形
    // 四边形顺序：A=contour[i] → C=contour[j] → D=outer[j] → B=outer[i]
    const ax = contour[i][0], az = contour[i][1];
    const cx = contour[j][0], cz = contour[j][1];
    const dx = outer[j][0], dz = outer[j][1];
    const bx = outer[i][0], bz = outer[i][1];
    const area2q = Math.abs(ax * cz - cx * az + cx * dz - dx * cz + dx * bz - bx * dz + bx * az - ax * bz);
    if (area2q < 1e-8) continue;
    indices.push(a, c, d, a, d, b);
  }
  if (indices.length === 0) return empty;
  return { positions, indices };
}

/**
 * 会为「孔 / 型腔 / 槽」解析 liner 累加已切深度的工序类型。
 * 漏掉一个（例如 slot_trochoidal）→ 该特征的 featCutDepth 恒为 0 →
 * wall / rim / edgeRing 永远 visible=false → 顶口照旧露 dexel 阶梯锯齿。
 */
export const CAVITY_LINER_OP_TYPES: ReadonlySet<string> = new Set([
  'helical_bore',
  'peck_drill',
  'pocket_adaptive',
  'slot_mill',
  'slot_trochoidal',
]);

/** computeLinerCutDepths 只需要刀路段 / 工序里的这几个字段（方便单测传轻量对象）。 */
export interface LinerDepthSegment {
  op_id: string;
  kind: string;
  z1: number;
  z2: number;
}
export interface LinerDepthOp {
  feature_id?: string | null;
  op_type?: string | null;
}

/**
 * 统计每个「有解析 liner 的特征」截至当前刀路段（segIdx, frac）的已切深度（mm）。
 * Viewport3D 用 d > 0.25 决定 liner 是否显示/生长多深；这份深度只能来自真正切该特征的工序。
 */
export function computeLinerCutDepths(
  segments: ReadonlyArray<LinerDepthSegment>,
  opMap: { get(opId: string): LinerDepthOp | undefined },
  segIdx: number,
  frac: number,
): Map<string, number> {
  const featCutDepth = new Map<string, number>();
  const end = Math.min(segIdx, segments.length - 1);
  for (let i = 0; i <= end; i++) {
    const s = segments[i];
    if (s.kind === 'rapid') continue;
    const sop = opMap.get(s.op_id);
    if (!sop || !sop.feature_id || !sop.op_type) continue;
    if (!CAVITY_LINER_OP_TYPES.has(sop.op_type)) continue;
    const zEnd = i === segIdx ? s.z1 + (s.z2 - s.z1) * frac : s.z2;
    const curMinZ = Math.min(s.z1, zEnd);
    const dep = Math.max(0, -curMinZ);
    if (dep > (featCutDepth.get(sop.feature_id) ?? 0)) {
      featCutDepth.set(sop.feature_id, dep);
    }
  }
  return featCutDepth;
}

/**
 * 毛坯当前顶面高度（mm）。已做顶面飞面 → ≈0；只加槽/型腔、没做顶面飞面 →
 * 顶面还停在 stock_top_allowance（默认 1mm）。解析 liner 的墙顶 / rim / edgeRing
 * 必须贴住这个真实顶面：旧版固定 y=0 只对“已飞面”的件成立，没飞面时 rim 埋在
 * 1mm 残料下面 → 顶口依然露 dexel 阶梯锯齿。
 */
export function currentTopSurfaceY(
  zTop: ArrayLike<number>,
  present: ArrayLike<number>,
  eps = 0.01,
): number {
  let maxZ = 0;
  for (let i = 0; i < zTop.length; i++) {
    if (present[i] === 1 && zTop[i] > maxZ) maxZ = zTop[i];
  }
  return maxZ > eps ? maxZ : 0;
}
