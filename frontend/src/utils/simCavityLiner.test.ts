import { describe, expect, it } from 'vitest';
import {
  CAVITY_LINER_OP_TYPES,
  CAVITY_RIM_WIDTH,
  CAVITY_RIM_Y,
  buildCavityRimGeometry,
  cavityRimWorldBounds,
  clipCavityLinerContour,
  computeLinerCutDepths,
  currentTopSurfaceY,
  dedupeConsecutive,
  type XZPoint,
} from './simCavityLiner';
import { circlePolygonPoints } from './arcSampling';
import { clipPolygonToRect } from './clipPolygon';
import { StockSimulator } from './materialRemoval';
import type { PartModel } from '../types/cnc';

// ---- 小工具：仿射面积 / 点在三角形内 / rim 覆盖检查 ----
function area2(pts: XZPoint[]): number {
  let s = 0;
  for (let i = 0; i < pts.length; i++) {
    const a = pts[i];
    const b = pts[(i + 1) % pts.length];
    s += a[0] * b[1] - b[0] * a[1];
  }
  return s / 2;
}

function pointInTri(
  px: number,
  pz: number,
  ax: number,
  az: number,
  bx: number,
  bz: number,
  cx: number,
  cz: number,
): boolean {
  const d1 = (px - bx) * (az - bz) - (ax - bx) * (pz - bz);
  const d2 = (px - cx) * (bz - cz) - (bx - cx) * (pz - cz);
  const d3 = (px - ax) * (cz - az) - (cx - ax) * (pz - az);
  const neg = d1 < -1e-9 || d2 < -1e-9 || d3 < -1e-9;
  const pos = d1 > 1e-9 || d2 > 1e-9 || d3 > 1e-9;
  return !(neg && pos);
}

/** 当前 rim 条带在 (x,z) 的俯视投影里是否被某个三角形盖住。 */
function rimCovers(geo: { positions: number[]; indices: number[] }, x: number, z: number): boolean {
  const p = geo.positions;
  for (let i = 0; i < geo.indices.length; i += 3) {
    const a = geo.indices[i] * 3;
    const b = geo.indices[i + 1] * 3;
    const c = geo.indices[i + 2] * 3;
    if (pointInTri(x, z, p[a], p[a + 2], p[b], p[b + 2], p[c], p[c + 2])) return true;
  }
  return false;
}

/** 按「外扩 ext 的裁剪圆」构造 sketch_clipped 半圆特征输入（复刻 SketchCanvas2D.clipCutFeatureToFace）。 */
function clippedSemiCircleInput(): { extended: XZPoint[]; clipped: XZPoint[]; circle: XZPoint[] } {
  const circle = circlePolygonPoints(89, 50, 24) as XZPoint[];
  const ext = 5.5; // 最大端铣刀半径 5 + 0.5 → getBoundaryClearance
  const extended = clipPolygonToRect(circle, -ext, -ext, 100 + ext, 80 + ext);
  const clipped = clipPolygonToRect(circle, 0, 0, 100, 80);
  return { extended, clipped, circle };
}

describe('simCavityLiner：sketch_clipped 半圆型腔仿真 liner', () => {
  it('polygon_points 带外扩清角段（超出工件）→ liner 轮廓必须裁回工件矩形内', () => {
    const { extended, clipped, circle } = clippedSemiCircleInput();
    // 还原真实数据：clipCutFeatureToFace 会把轮廓放到「边界外扩 ext」的裁剪框内 → 有 x>100 的点
    expect(Math.max(...extended.map((p) => p[0]))).toBeGreaterThan(100);
    expect(extended.some((p) => p[0] > 105)).toBe(true);

    const contour = clipCavityLinerContour(extended, true, 100, 80);
    expect(contour.length).toBeGreaterThan(60);
    for (const [x, y] of contour) {
      expect(x).toBeGreaterThanOrEqual(-1e-6);
      expect(x).toBeLessThanOrEqual(100 + 1e-6);
      expect(y).toBeGreaterThanOrEqual(-1e-6);
      expect(y).toBeLessThanOrEqual(80 + 1e-6);
    }
    // 与实体 CSG 用的裁剪轮廓一致（面积 = 裁后圆缺 ≈ 1413.5mm²；旧行为是整圆 1810mm² 且越界到 105.5）
    const a = Math.abs(area2(contour));
    expect(a).toBeLessThan(1500);
    expect(a).toBeGreaterThan(1350);
    expect(Math.abs(a - Math.abs(area2(clipped)))).toBeLessThan(2.5);
    // 弧段仍保持弦高 0.01mm 自适应的密采样（没有退化回 64 点粗折线）
    const arc = contour.filter(([x]) => x < 99.9);
    for (const [x, y] of arc) {
      expect(Math.abs(Math.hypot(x - 89, y - 50) - 24)).toBeLessThan(0.05);
    }
    let maxArcChord = 0;
    // 注意：arc 是裁剪后剩余的连续弧段（不含边界直边），不能首尾回绕算弦长
    for (let i = 0; i + 1 < arc.length; i++) {
      const p = arc[i];
      const q = arc[i + 1];
      maxArcChord = Math.max(maxArcChord, Math.hypot(p[0] - q[0], p[1] - q[1]));
    }
    expect(maxArcChord).toBeLessThan(2);
    // 圆周上的点数仍 >= 64（旧 64 点整圆被裁后只剩 43 点）
    expect(arc.length).toBeGreaterThanOrEqual(60);
    // 非 sketch_clipped 不动
    expect(clipCavityLinerContour(circle, false, 100, 80).length).toBe(circle.length);
  });

  it('型腔 rim 条带：沿轮廓外扩 0.82mm，覆盖 dexel aaRim 锯齿带且不越出工件边界', () => {
    const { extended } = clippedSemiCircleInput();
    const contour = clipCavityLinerContour(extended, true, 100, 80);
    // 世界坐标（top_center origin → ox=50, oy=40；三坐标 x=px-ox, z=-(py-oy)）
    const world: XZPoint[] = contour.map(([px, py]) => [px - 50, -(py - 40)]);
    const bounds = cavityRimWorldBounds(100, 80, 50, 40);
    const geo = buildCavityRimGeometry(world, { clipBounds: bounds });
    expect(geo.indices.length).toBeGreaterThan(60);
    expect(geo.positions.length).toBe(world.length * 6);
    expect(geo.positions.length % 3).toBe(0);
    // 所有 rim 顶点都在工件矩形内（x∈[-50,50], z∈[-40,40]）——旧 liner 会伸出 x=105.5（世界 55.5）
    for (let i = 0; i < geo.positions.length; i += 3) {
      const x = geo.positions[i];
      const z = geo.positions[i + 2];
      expect(x).toBeGreaterThanOrEqual(bounds.minX - 1e-6);
      expect(x).toBeLessThanOrEqual(bounds.maxX + 1e-6);
      expect(z).toBeGreaterThanOrEqual(bounds.minZ - 1e-6);
      expect(z).toBeLessThanOrEqual(bounds.maxZ + 1e-6);
      expect(geo.positions[i + 1]).toBeCloseTo(CAVITY_RIM_Y, 6);
    }
    // 圆弧内侧（轮廓点往圆心方向 / 落在地面上）不该被 rim 盖住（rim 只在轮廓外侧）
    expect(rimCovers(geo, 39, 10)).toBe(false);
    // 轮廓外侧的 dexel 过渡带（aaRim ≤ 0.25mm + 1 格 0.22 ≈ 0.47mm）必须被 rim 完全盖住
    for (let k = 0; k < contour.length; k += 3) {
      const [px, py] = contour[k];
      const [wx, wz] = world[k];
      const rr = Math.hypot(px - 89, py - 50);
      if (rr > 23.99 && px < 99.0) {
        // 在圆弧上：取径向向外 0.15 / 0.35 / 0.6 mm 三个点
        const ux = (px - 89) / rr;
        const uz = -(py - 50) / rr;
        for (const d of [0.15, 0.35, 0.6]) {
          expect(rimCovers(geo, wx + ux * d, wz + uz * d)).toBe(true);
        }
      }
    }
  });

  it('rim 宽度严格大于 dexel aaRim 过渡带（含 1 个网格余量）', () => {
    const part = {
      id: 'p', name: 't', source: 'preset', length_x: 100, width_y: 80, thickness_z: 20,
      has_body: true, has_stock: true, stock_shape: 'rectangular', stock_x: 104, stock_y: 84, stock_z: 21.5,
      stock_top_allowance: 1, origin_mode: 'top_center', material_id: 'a3_steel',
      dimensions_verified: true, features: [],
    } as unknown as PartModel;
    const sim = new StockSimulator(part, { ox: 50, oy: 40 });
    const grid = Math.max(sim.dx, sim.dy);
    const aaRim = Math.min(5 * 0.35, grid * 1.15); // 与 materialRemoval.carveChord 的 aaRim 一致（Ø10 刀）
    expect(CAVITY_RIM_WIDTH).toBeGreaterThan(aaRim + grid);
  });

  it('矩形型腔 rim：四角按斜接外扩，面积 = 周长×宽 + 四角补偿', () => {
    const square: XZPoint[] = [[10, 10], [50, 10], [50, 50], [10, 50]];
    const geo = buildCavityRimGeometry(square);
    expect(geo.indices.length).toBe(24); // 4 个四边形 = 8 个三角形
    // 顶点 1 = 第一个轮廓点的外扩点 → 角点沿 45° 斜接：宽 0.82 → 每轴 -0.82
    expect(geo.positions[3]).toBeCloseTo(10 - CAVITY_RIM_WIDTH, 6);
    expect(geo.positions[5]).toBeCloseTo(10 - CAVITY_RIM_WIDTH, 6);
    let triArea = 0;
    for (let i = 0; i < geo.indices.length; i += 3) {
      const a = geo.indices[i] * 3, b = geo.indices[i + 1] * 3, c = geo.indices[i + 2] * 3;
      const ax = geo.positions[a], az = geo.positions[a + 2];
      const bx = geo.positions[b], bz = geo.positions[b + 2];
      const cx = geo.positions[c], cz = geo.positions[c + 2];
      triArea += Math.abs((bx - ax) * (cz - az) - (cx - ax) * (bz - az)) / 2;
    }
    const expected = 4 * 40 * CAVITY_RIM_WIDTH + 4 * CAVITY_RIM_WIDTH * CAVITY_RIM_WIDTH;
    expect(triArea).toBeCloseTo(expected, 3);
    expect(rimCovers(geo, 30, 10 - 0.3)).toBe(true);
    expect(rimCovers(geo, 30, 10 + 0.3)).toBe(false);
  });
});

describe('simCavityLiner：roundedRect 轮廓去重（槽端尖刺）', () => {
  it('THREE.Shape.getPoints 在弧段起止点会给出重复点 → 必须去掉（否则退化三角形法线朝上，槽端冒亮色尖刺）', () => {
    // 实测 60×12 R3.5 的 roundedRect getPoints(36) 294 个点里有 2 对相邻重复点
    expect(dedupeConsecutive([[0, 0], [1, 0], [1, 0], [1, 1], [0, 1], [0, 1]])).toEqual([
      [0, 0], [1, 0], [1, 1], [0, 1],
    ]);
    // 闭合点 = 起点也要去掉（否则尾边零长度）
    expect(dedupeConsecutive([[0, 0], [1, 0], [1, 1], [0, 0]])).toEqual([[0, 0], [1, 0], [1, 1]]);
    // 正常轮廓原样返回
    expect(dedupeConsecutive([[0, 0], [2, 0], [2, 2], [0, 2]])).toHaveLength(4);
  });
});

describe('simCavityLiner：槽 liner 可见性的切深统计（slot_trochoidal 白名单回归）', () => {
  // 回归：v0.9.110 的 featCutDepth 白名单只有 helical_bore / peck_drill / pocket_adaptive / slot_mill，
  // 漏了 slot_trochoidal → 槽的已切深度恒 0 → d>0.25 永不成立 → wall / rim / edgeRing 永远不显示，
  // 顶口照旧露出 dexel aaRim 过渡带的阶梯锯齿。
  it('slot_trochoidal 刀路必须计入该槽的已切深度（含摆线粗切与圆角精修）', () => {
    expect(CAVITY_LINER_OP_TYPES.has('slot_trochoidal')).toBe(true);
    const segs = [
      { op_id: 'op_face', kind: 'cut', z1: 0, z2: 0 },
      { op_id: 'op_slot', kind: 'plunge', z1: 2, z2: -1 },
      { op_id: 'op_slot', kind: 'arc_ccw', z1: -1, z2: -1 },
      { op_id: 'op_slot', kind: 'arc_ccw', z1: -4, z2: -4 },
    ];
    const opMap = new Map([
      ['op_face', { feature_id: 'f_top', op_type: 'face_mill' }],
      ['op_slot', { feature_id: 'f_slot', op_type: 'slot_trochoidal' }],
    ]);
    const d = computeLinerCutDepths(segs, opMap, segs.length - 1, 1);
    expect(d.get('f_slot')).toBe(4);
    expect(d.has('f_top')).toBe(false); // 飞面不参与槽 liner 的深度
  });

  it('只统计 liner 特征对应工序；rapid 跳过、未到段不统计、段内按 frac 插值', () => {
    const segs = [
      { op_id: 'op_mill', kind: 'cut', z1: 0, z2: -4 },
      { op_id: 'op_mill', kind: 'rapid', z1: -4, z2: 2 },
      { op_id: 'op_mill', kind: 'cut', z1: -4, z2: -4 },
    ];
    const opMap = new Map([['op_mill', { feature_id: 'f_slot', op_type: 'slot_mill' }]]);
    expect(computeLinerCutDepths(segs, opMap, 0, 0.5).get('f_slot')).toBe(2);
    expect(computeLinerCutDepths(segs, opMap, 0, 1).get('f_slot')).toBe(4);
    // 跨过 op_mill 的 rapid 段不改变深度；没走到后续段时也只算到当前段
    expect(computeLinerCutDepths(segs, opMap, 1, 1).get('f_slot')).toBe(4);
    expect(computeLinerCutDepths(segs, opMap, 2, 1).get('f_slot')).toBe(4);
  });

  it('pocket_adaptive / slot_mill / 孔工序仍照旧计入（不能修一个漏三个）', () => {
    for (const [opType, featureId] of [
      ['pocket_adaptive', 'f_pocket'],
      ['slot_mill', 'f_slot'],
      ['helical_bore', 'f_hole'],
      ['peck_drill', 'f_hole'],
    ] as const) {
      const d = computeLinerCutDepths(
        [{ op_id: 'o', kind: 'cut', z1: -2, z2: -2 }],
        new Map([['o', { feature_id: featureId, op_type: opType }]]),
        0,
        1,
      );
      expect(d.get(featureId)).toBe(2);
    }
  });
});

describe('simCavityLiner：liner 必须贴住「真实顶面」（没飞面时顶面 = stock_top_allowance）', () => {
  it('currentTopSurfaceY：已飞面 → 0；没飞面 → 1（默认 stock_top_allowance）', () => {
    // 飞面完：顶面顶点 ≈ 0（浮点残差 5.7e-5 要归零）
    expect(currentTopSurfaceY([5.7e-5, -4, -20], [1, 1, 1])).toBe(0);
    // 没飞面：顶面还停在 1mm 余量上（旧版 rim 固定 y=0.04 埋在这里 → 顶口仍锯齿）
    expect(currentTopSurfaceY([1, -4, -20], [1, 1, 1])).toBe(1);
    // 不存在顶点（present=0）不参与
    expect(currentTopSurfaceY([1, 0, 0], [0, 1, 1])).toBe(0);
    expect(currentTopSurfaceY([], [])).toBe(0);
  });
});