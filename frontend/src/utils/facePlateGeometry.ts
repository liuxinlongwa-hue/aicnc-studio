import * as THREE from 'three';
import type { FeatureItem, PartModel } from '../types/cnc';
import { createPartOuterShape, createPolygonPathCW } from './viewportGeometry';

/**
 * 顶面/底面「拾取板」几何：把孔、槽、型腔从大板上挖掉（ShapeGeometry holes）。
 *
 * 为什么单独抽出来：
 * - 主体 ExtrudeGeometry 有 carvedFootprints / overlapsFootprint 的防重叠过滤，但拾取板之前没有；
 * - 一旦 part 里存在重叠 holes（历史存量数据 / AI 返回的坏几何 / 旧特征被补回新件），
 *   earcut 的洞消除算法会失效，吐出横跨整块板的大三角片（视口里一片花里胡哨的蓝/黄三角）。
 * - 这里在加洞前做几何冲突检测：与已接受洞重叠/交叉/包含的候选直接跳过（等价于保留并集），
 *   保证送进 ShapeGeometry 的 holes 两两不相交，earcut 永远拿到合法输入。
 */

export type Point2 = [number, number];

export interface FacePlateSkippedHole {
  featureId: string;
  featureName: string;
  /** 与哪个已接受洞冲突（feature id） */
  conflictWith: string;
}

export interface FacePlateShapeBuild {
  shape: THREE.Shape;
  /** 实际被挖掉的 feature id（用于单测断言） */
  usedFeatureIds: string[];
  /** 因与已接受洞重叠而被跳过的 feature（用于单测/排障） */
  skipped: FacePlateSkippedHole[];
}

const BOUNDARY_EPS = 0.01;
const GEOM_EPS = 1e-7;

/** 去掉相邻重复点 + 首尾重复点，返回干净的多边形环。 */
function dedupeRing(raw: Point2[]): Point2[] {
  const out: Point2[] = [];
  for (const p of raw) {
    const prev = out[out.length - 1];
    if (!prev || Math.hypot(p[0] - prev[0], p[1] - prev[1]) > 1e-6) out.push(p);
  }
  while (out.length > 1) {
    const a = out[0];
    const b = out[out.length - 1];
    if (Math.hypot(a[0] - b[0], a[1] - b[1]) <= 1e-6) out.pop();
    else break;
  }
  return out;
}

function boundsOf(pts: Point2[]): [number, number, number, number] {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const [x, y] of pts) {
    if (x < minX) minX = x;
    if (y < minY) minY = y;
    if (x > maxX) maxX = x;
    if (y > maxY) maxY = y;
  }
  return [minX, minY, maxX, maxY];
}

function cross(o: Point2, a: Point2, b: Point2): number {
  return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
}

function pointOnSegment(p: Point2, a: Point2, b: Point2): boolean {
  if (Math.abs(cross(a, b, p)) > GEOM_EPS) return false;
  return (
    p[0] >= Math.min(a[0], b[0]) - GEOM_EPS &&
    p[0] <= Math.max(a[0], b[0]) + GEOM_EPS &&
    p[1] >= Math.min(a[1], b[1]) - GEOM_EPS &&
    p[1] <= Math.max(a[1], b[1]) + GEOM_EPS
  );
}

/** 点是否在多边形内（边界也算命中）。 */
function pointInPolygon(p: Point2, poly: Point2[]): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const a = poly[i];
    const b = poly[j];
    if (pointOnSegment(p, a, b)) return true;
    if ((a[1] > p[1]) !== (b[1] > p[1]) && p[0] < ((b[0] - a[0]) * (p[1] - a[1])) / (b[1] - a[1]) + a[0]) {
      inside = !inside;
    }
  }
  return inside;
}

/** 两条线段是否相交（含端点接触 / 共线重叠）。 */
function segmentsIntersect(a: Point2, b: Point2, c: Point2, d: Point2): boolean {
  const d1 = cross(c, d, a);
  const d2 = cross(c, d, b);
  const d3 = cross(a, b, c);
  const d4 = cross(a, b, d);
  if (
    ((d1 > GEOM_EPS && d2 < -GEOM_EPS) || (d1 < -GEOM_EPS && d2 > GEOM_EPS)) &&
    ((d3 > GEOM_EPS && d4 < -GEOM_EPS) || (d3 < -GEOM_EPS && d4 > GEOM_EPS))
  ) {
    return true;
  }
  if (Math.abs(d1) <= GEOM_EPS && pointOnSegment(a, c, d)) return true;
  if (Math.abs(d2) <= GEOM_EPS && pointOnSegment(b, c, d)) return true;
  if (Math.abs(d3) <= GEOM_EPS && pointOnSegment(c, a, b)) return true;
  if (Math.abs(d4) <= GEOM_EPS && pointOnSegment(d, a, b)) return true;
  return false;
}

/** 两个多边形是否重叠/交叉/包含（任意接触都算冲突）。 */
export function holesConflict(a: Point2[], b: Point2[]): boolean {
  if (a.length < 3 || b.length < 3) return false;
  const ba = boundsOf(a);
  const bb = boundsOf(b);
  if (ba[2] < bb[0] - GEOM_EPS || bb[2] < ba[0] - GEOM_EPS || ba[3] < bb[1] - GEOM_EPS || bb[3] < ba[1] - GEOM_EPS) {
    return false;
  }
  for (const p of a) if (pointInPolygon(p, b)) return true;
  for (const p of b) if (pointInPolygon(p, a)) return true;
  for (let i = 0; i < a.length; i++) {
    const a2 = a[(i + 1) % a.length];
    for (let j = 0; j < b.length; j++) {
      if (segmentsIntersect(a[i], a2, b[j], b[(j + 1) % b.length])) return true;
    }
  }
  return false;
}

/** 把路径/多边形裁剪到 [-hw, hw] × [-hh, hh]（Sutherland-Hodgman）。 */
function clipToPlate(points: Point2[], hw: number, hh: number): Point2[] {
  let poly: Point2[] = points.map(([x, y]) => [x, y]);
  const planes: Array<[number, number, number]> = [[1, 0, hw], [-1, 0, hw], [0, 1, hh], [0, -1, hh]];
  for (const [nx, ny, c] of planes) {
    const inp = poly;
    poly = [];
    for (let i = 0; i < inp.length; i++) {
      const a = inp[i];
      const b = inp[(i + 1) % inp.length];
      const da = nx * a[0] + ny * a[1] - c;
      const db = nx * b[0] + ny * b[1] - c;
      if (da <= 0) poly.push(a);
      if ((da < 0 && db > 0) || (da > 0 && db < 0)) {
        const t = da / (da - db);
        poly.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
      }
    }
  }
  return dedupeRing(poly);
}

/** 按原 Viewport3D 规则为单个特征构造拾取板 hole；不满足条件（类型/字段）返回 null。 */
function buildHoleCandidate(f: FeatureItem, lx: number, ly: number): THREE.Path | null {
  const fx = f.x - lx / 2;
  const fy = f.y - ly / 2;
  let path: THREE.Path | null = null;
  if (f.type === 'hole' && f.diameter) {
    path = new THREE.Path();
    path.absarc(fx, fy, f.diameter / 2, 0, Math.PI * 2, true);
  } else if ((f.type === 'pocket' || f.type === 'slot') && f.length && f.width) {
    if (f.polygon_points && f.polygon_points.length >= 3) {
      path = createPolygonPathCW(f.polygon_points, lx / 2, ly / 2);
    } else {
      const hw = f.length / 2;
      const hh = f.width / 2;
      const rc = Math.min(f.corner_radius ?? 0, hw * 0.99, hh * 0.99);
      path = new THREE.Path();
      if (rc > 0.15) {
        // 统一生成顺时针（CW）圆角洞路径：配合外轮廓 CCW 才能稳定掏空
        path.moveTo(fx - hw + rc, fy - hh);
        path.absarc(fx - hw + rc, fy - hh + rc, rc, -Math.PI / 2, -Math.PI, true);
        path.lineTo(fx - hw, fy + hh - rc);
        path.absarc(fx - hw + rc, fy + hh - rc, rc, Math.PI, Math.PI / 2, true);
        path.lineTo(fx + hw - rc, fy + hh);
        path.absarc(fx + hw - rc, fy + hh - rc, rc, Math.PI / 2, 0, true);
        path.lineTo(fx + hw, fy - hh + rc);
        path.absarc(fx + hw - rc, fy - hh + rc, rc, 0, -Math.PI / 2, true);
      } else {
        path.moveTo(fx - hw, fy - hh);
        path.lineTo(fx - hw, fy + hh);
        path.lineTo(fx + hw, fy + hh);
        path.lineTo(fx + hw, fy - hh);
      }
      path.closePath();
    }
  }
  return path;
}

/**
 * 构造顶面拾取板的 Shape（含经过冲突防御的 holes）。
 * - 完全在板内的洞：保留原路径（曲线仍以 ShapeGeometry 的 24 段采样）。
 * - 跨边界的洞：Sutherland-Hodgman 裁到矩形内（沿用旧逻辑，防止越界 earcut 花乱）。
 * - 与已接受洞重叠的洞：跳过（形状并集里已覆盖；宁少挖一个也别让 earcut 炸）。
 */
export function buildFacePlateShape(
  part: PartModel,
  sw: number,
  sh: number,
  throughOnly = false,
): FacePlateShapeBuild {
  const shapeKind = part.part_shape ?? 'rectangular';
  let shape: THREE.Shape;
  if (shapeKind === 'circular') {
    shape = new THREE.Shape();
    const rad = Math.min(sw, sh) / 2;
    shape.absarc(0, 0, rad, 0, Math.PI * 2, false);
  } else if (shapeKind === 'l_shaped' || shapeKind === 'clamp_profile' || shapeKind === 'freeform') {
    const extraOff = Math.min(0, (sw - part.length_x) / 2);
    shape = createPartOuterShape(part, 0, extraOff);
  } else {
    shape = new THREE.Shape();
    shape.moveTo(-sw / 2, -sh / 2);
    shape.lineTo(sw / 2, -sh / 2);
    shape.lineTo(sw / 2, sh / 2);
    shape.lineTo(-sw / 2, sh / 2);
    shape.closePath();
  }

  const lx = part.length_x;
  const ly = part.width_y;
  const lz = part.thickness_z;
  const hw = sw / 2;
  const hh = sh / 2;
  const accepted: Array<{ featureId: string; rings: Point2[] }> = [];
  const usedFeatureIds: string[] = [];
  const skipped: FacePlateSkippedHole[] = [];

  for (const f of part.features) {
    if (!f.enabled || f.sketch_plane_is_side) continue;
    if (throughOnly && !(f.through || (f.depth ?? 0) >= lz - 0.2)) continue;
    const holePath = buildHoleCandidate(f, lx, ly);
    if (!holePath) continue;

    // 用和 ShapeGeometry(shape, 24) 相同的 24 段采样做边界判断 / 冲突判断。
    const sampled = dedupeRing(holePath.getPoints(24).map((q): Point2 => [q.x, q.y]));
    if (sampled.length < 3) continue;
    let rings: Point2[] = sampled;
    let effectivePath: THREE.Path = holePath;
    const fullyInside = sampled.every(([x, y]) => Math.abs(x) < hw - BOUNDARY_EPS && Math.abs(y) < hh - BOUNDARY_EPS);
    if (!fullyInside) {
      rings = clipToPlate(sampled, hw, hh);
      if (rings.length < 3) continue;
      effectivePath = new THREE.Path();
      effectivePath.setFromPoints(rings.map(([x, y]) => new THREE.Vector2(x, y)));
      effectivePath.closePath();
    }

    let conflict: { featureId: string } | null = null;
    for (const a of accepted) {
      if (holesConflict(rings, a.rings)) {
        conflict = a;
        break;
      }
    }
    if (conflict) {
      skipped.push({ featureId: f.id, featureName: f.name, conflictWith: conflict.featureId });
      continue;
    }
    shape.holes.push(effectivePath);
    accepted.push({ featureId: f.id, rings });
    usedFeatureIds.push(f.id);
  }

  return { shape, usedFeatureIds, skipped };
}

/** 顶面/底面拾取板几何：冲突 holes 自动跳过，earcut 输入合法 → 不再出现花乱大三角。 */
export function makeFacePlateGeometry(
  part: PartModel,
  sw: number,
  sh: number,
  throughOnly = false,
): THREE.BufferGeometry {
  const { shape } = buildFacePlateShape(part, sw, sh, throughOnly);
  return new THREE.ShapeGeometry(shape, part.part_shape === 'circular' || part.part_shape === 'clamp_profile' ? 48 : 24);
}

/**
 * 型腔/槽底面拾取板几何：把落在腔底内且切穿腔底的孔挖掉（复用 holesConflict 防重叠）。
 * 防止底面整块蓝板盖住内部大轴承孔/定位孔，同时避免型腔内重叠孔引起 earcut 三角翼。
 */
export function makePocketBottomPlateGeometry(
  outerShape: THREE.Shape,
  feat: FeatureItem,
  dep: number,
  part: PartModel,
  pw: number,
  ph: number,
): THREE.BufferGeometry {
  const accepted: Point2[][] = [];
  for (const hf of part.features) {
    if (!hf.enabled || hf.id === feat.id || hf.sketch_plane_is_side) continue;
    if (hf.type !== 'hole' || !hf.diameter) continue;
    if (!(hf.through || (hf.depth ?? 0) > dep + 0.05)) continue;
    const dxH = hf.x - feat.x;
    const dyH = hf.y - feat.y;
    const hr = hf.diameter / 2;
    if (Math.abs(dxH) + hr >= pw / 2 - 0.1 || Math.abs(dyH) + hr >= ph / 2 - 0.1) continue;
    const hPath = new THREE.Path();
    hPath.absarc(dxH, dyH, hr, 0, Math.PI * 2, true);
    const sampled = dedupeRing(hPath.getPoints(24).map((q): Point2 => [q.x, q.y]));
    if (sampled.length < 3) continue;
    if (accepted.some((a) => holesConflict(sampled, a))) continue;
    accepted.push(sampled);
    outerShape.holes.push(hPath);
  }
  const geo = new THREE.ShapeGeometry(outerShape, 24);
  geo.rotateX(-Math.PI / 2);
  return geo;
}

/**
 * 所有「与实体面共面」的半透明高亮片（顶/底拾取板、top_face overlay、型腔底面、
 * 盲孔底面、凸台顶面、特征型腔底面……）共用的材质配置。
 *
 * 0.14mm 的抬升在相机距零件较远时不够深：depth 精度不足会让半透明拾取板和实体顶面
 * z-fight，表现为沿 earcut 三角网边的一条条白线（实测 600×200×20 选中顶面 608 个亮像素）。
 * 负 polygonOffset 把高亮板在深度上向相机偏一点（-1 就剩 1 个亮像素，-4 就 0 个），
 * 与 MSAA / 透明度无关，hover/selected 两种状态都适用。
 *
 * v0.9.116 只给了顶/底拾取板与 top_face overlay 加 polygonOffset；500×500 壳体
 * 选中「型腔底面」时仍满屏白斑 —— 型腔底面板（y=-dep+0.14，无 polygonOffset）
 * 和真实腔底（y=-dep）在 near=0.5 / far=3000、视距≈1100 时深度分辨率≈0.144mm，
 * 正好大于 0.14mm 的抬升 → z-fight 闪动。所以现在所有共面高亮统一走这个材质工厂。
 */
export const FACE_PLATE_POLYGON_OFFSET = {
  polygonOffset: true,
  polygonOffsetFactor: -4,
  polygonOffsetUnits: -4,
} as const;

/** 共面高亮默认抬升（mm）：高亮片贴在对应实体面之上这么多，再叠 polygonOffset。 */
export const FACE_PLATE_LIFT_MM = 0.14;

/** 视口透视相机固定 near/far：Viewport3D 建相机处与深度精度数字断言共用同一常量。 */
export const VIEWPORT_CAMERA_NEAR = 0.5;
export const VIEWPORT_CAMERA_FAR = 3000;

/**
 * 24-bit 深度缓冲在给定视距下的窗口深度分辨率（mm）。
 * 透视投影深度非线性：Δz ≈ (far-near)·z² / (far·near·2^bits)。
 * 两个共面高亮层的高低差若小于该值，深度测试结果会随深度量化来回翻转 → 白斑闪动。
 * 例：near .5 / far 3000 时 z=1100mm 的分辨率 ≈0.144mm > 0.14mm 的抬升。
 */
export function depthPrecisionMm(
  distance: number,
  near = VIEWPORT_CAMERA_NEAR,
  far = VIEWPORT_CAMERA_FAR,
  depthBits = 24,
): number {
  const z = Math.max(near, distance);
  return ((far - near) * z * z) / (far * near * Math.pow(2, depthBits));
}

/**
 * 共面高亮板带上 polygonOffset 后的等效深度前移量（mm）。
 * 保守按「1 个 polygonOffset 单位 ≈ 1 个 24-bit 深度 LSB」估算（再叠加抬升 lift）。
 */
export function facePlateDepthLeadMm(
  distance: number,
  lift = FACE_PLATE_LIFT_MM,
  near = VIEWPORT_CAMERA_NEAR,
  far = VIEWPORT_CAMERA_FAR,
): number {
  const eps = depthPrecisionMm(distance, near, far);
  return lift + Math.abs(FACE_PLATE_POLYGON_OFFSET.polygonOffsetUnits) * eps;
}

/** 共面高亮材质：半透明、不写深度、DoubleSide、带负 polygonOffset 防 z-fight 白线。 */
export function makeFacePlateHighlightMaterial(opts: { color: string; opacity: number }): THREE.MeshBasicMaterial {
  return new THREE.MeshBasicMaterial({
    color: opts.color,
    transparent: true,
    opacity: opts.opacity,
    side: THREE.DoubleSide,
    depthWrite: false,
    ...FACE_PLATE_POLYGON_OFFSET,
  });
}
