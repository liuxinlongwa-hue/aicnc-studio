import * as THREE from 'three';
import { Brush, Evaluator, SUBTRACTION, ADDITION } from 'three-bvh-csg';
import { clipPolygonToRect } from './clipPolygon';
import { circlePolygonPoints } from './arcSampling';
import type { FeatureItem, OriginMode, PartModel } from '../types/cnc';

/**
 * 3D 视口纯几何与布尔建模辅助函数（从 Viewport3D.tsx 抽离）。
 * 包含：侧面/顶面 CSG 体积构建、工件坐标原点偏置、圆角矩形/多边形路径与外轮廓 Shape。
 */

export function buildSideVolumeWorldGeo(
  sf: FeatureItem,
  lx: number,
  ly: number,
  lz: number,
  ox: number,
  oy: number,
): THREE.BufferGeometry | null {
  const planeId = sf.sketch_plane_id || '';
  const isLR = planeId === 'face_left' || planeId === 'face_right';
  const pw = isLR ? ly : lx;
  const ph = lz;
  let rawPts: Array<[number, number]> = [];
  if ((sf.type === 'hole' || sf.type === 'boss') && sf.diameter) {
    rawPts = circlePolygonPoints(sf.x, sf.y, sf.diameter / 2);
  } else if (sf.polygon_points && sf.polygon_points.length >= 3) {
    rawPts = sf.polygon_points.map(([a, b]) => [a, b] as [number, number]);
  } else if (sf.length && sf.width) {
    const r2 = sf.type === 'slot' ? Math.min(sf.length, sf.width) / 2 : (sf.corner_radius ?? 0);
    const shp = createRoundedRectShape(sf.length, sf.width, r2);
    rawPts = shp.getPoints(24).map((p2) => [p2.x + sf.x, p2.y + sf.y] as [number, number]);
  }
  if (rawPts.length < 3) return null;
  const clippedPts = clipPolygonToRect(rawPts, 0, 0, pw, ph);
  if (clippedPts.length < 3) return null;
  const ssh = new THREE.Shape();
  clippedPts.forEach((p2, i2) => (i2 === 0 ? ssh.moveTo(p2[0], p2[1]) : ssh.lineTo(p2[0], p2[1])));
  ssh.closePath();
  const isBoss = sf.type === 'boss';
  // 布尔刀体必须稍微穿出表面，否则共面布尔会保留原面，看起来像没切
  const OVER = 0.5;
  const sd = Math.max(0.1, Math.min(isBoss ? 200 : lz * 2, Math.abs(sf.depth || 1))) + OVER;
  const sgeo = new THREE.ExtrudeGeometry(ssh, { depth: sd, bevelEnabled: false, curveSegments: 20 });
  const sm = new THREE.Matrix4();
  const xFaceL = -ox;
  const xFaceR = lx - ox;
  const zFront = oy;
  const zBack = -(ly - oy);
  if (planeId === 'face_back') {
    sm.set(1, 0, 0, -ox, 0, 1, 0, -lz, 0, 0, isBoss ? -1 : 1, isBoss ? zBack + OVER : zBack - OVER, 0, 0, 0, 1);
  } else if (planeId === 'face_left') {
    sm.set(0, 0, isBoss ? -1 : 1, isBoss ? xFaceL + OVER : xFaceL - OVER, 0, 1, 0, -lz, -1, 0, 0, oy, 0, 0, 0, 1);
  } else if (planeId === 'face_right') {
    sm.set(0, 0, isBoss ? 1 : -1, isBoss ? xFaceR - OVER : xFaceR + OVER, 0, 1, 0, -lz, -1, 0, 0, oy, 0, 0, 0, 1);
  } else {
    sm.set(1, 0, 0, -ox, 0, 1, 0, -lz, 0, 0, isBoss ? 1 : -1, isBoss ? zFront - OVER : zFront + OVER, 0, 0, 0, 1);
  }
   sgeo.applyMatrix4(sm);
  // 负行列式（前面/右面）会把三角绕序翻转 → three-bvh-csg 会把刀体当空心/没切。
  if (sm.determinant() < 0) {
    const posA = sgeo.attributes.position;
    if (sgeo.index) {
      const ia = sgeo.index.array;
      for (let i = 0; i < ia.length; i += 3) {
        const t = ia[i + 1];
        ia[i + 1] = ia[i + 2];
        ia[i + 2] = t;
      }
      sgeo.index.needsUpdate = true;
    } else {
      const pa = posA.array as unknown as number[];
      for (let i = 0; i < posA.count; i += 3) {
        for (let k = 0; k < 3; k++) {
          const t = pa[(i + 1) * 3 + k];
          pa[(i + 1) * 3 + k] = pa[(i + 2) * 3 + k];
          pa[(i + 2) * 3 + k] = t;
        }
      }
      posA.needsUpdate = true;
    }
    sgeo.computeVertexNormals();
  }
  return sgeo;
}
export function buildTopClippedWorldGeo(
  sf: FeatureItem,
  lx: number,
  ly: number,
  ox: number,
  oy: number,
): THREE.BufferGeometry | null {
  if (!sf.polygon_points || sf.polygon_points.length < 3) return null;
  const sh = new THREE.Shape();
  sf.polygon_points.forEach(([x, y], idx) => {
    const px = x - lx / 2;
    const py = y - ly / 2;
    if (idx === 0) sh.moveTo(px, py);
    else sh.lineTo(px, py);
  });
  sh.closePath();
  const depth = Math.max(0.1, Math.abs(sf.depth || 1));
  const g = new THREE.ExtrudeGeometry(sh, { depth: depth + 0.5, bevelEnabled: false, curveSegments: 20 });
  g.rotateX(-Math.PI / 2);
  const bx = lx / 2 - ox;
  const bz = oy - ly / 2;
  g.translate(bx, -depth, bz);
  return g;
}

export function applySideBooleansToBody(
  extrudeGeo: THREE.BufferGeometry,
  part: PartModel,
  lx: number,
  ly: number,
  lz: number,
  ox: number,
  oy: number,
): THREE.BufferGeometry {
  const sfs = part.features.filter(
    (f) =>
      f.enabled &&
      f.sketch_plane_is_side &&
      (f.type === 'hole' || f.type === 'pocket' || f.type === 'slot'), // 侧面凸台已停用
  );
  const topClipSfs = part.features.filter(
    (f) => f.enabled && f.sketch_clipped && !f.sketch_plane_is_side && (f.type === 'pocket' || f.type === 'slot'),
  );
  if (sfs.length === 0 && topClipSfs.length === 0) return extrudeGeo;
  try {
    const bx = lx / 2 - ox;
    const bz = oy - ly / 2;
    const worldBody = extrudeGeo.clone();
    worldBody.translate(bx, -lz, bz);
    let brush = new Brush(worldBody);
    brush.updateMatrixWorld();
    const evaluator = new Evaluator();
    for (const sf of sfs) {
      const cgeo = buildSideVolumeWorldGeo(sf, lx, ly, lz, ox, oy);
      if (!cgeo) continue;
      const cb = new Brush(cgeo);
      cb.updateMatrixWorld();
      brush = evaluator.evaluate(brush, cb, sf.type === 'boss' ? ADDITION : SUBTRACTION);
    }
    for (const sf of topClipSfs) {
      const cgeo = buildTopClippedWorldGeo(sf, lx, ly, ox, oy);
      if (!cgeo) continue;
      const cb = new Brush(cgeo);
      cb.updateMatrixWorld();
      brush = evaluator.evaluate(brush, cb, SUBTRACTION);
    }
    const out = brush.geometry.clone();
    out.computeVertexNormals();
    out.translate(-bx, lz, -bz);
    return out;
  } catch (err) {
    console.warn('侧面特征 CSG 失败，保留原实体 + 半透明体积提示', err);
    return extrudeGeo;
  }
}

export function getOriginOffset(part: PartModel): [number, number] {
  if (part.origin_mode === 'datum_hole_center') {
    const hole =
      (part.datum_hole_id && part.features.find((f) => f.id === part.datum_hole_id)) ||
      part.features
        .filter((f) => f.type === 'hole' && f.enabled)
        .sort((a, b) => (b.diameter ?? 0) - (a.diameter ?? 0))[0];
    if (hole) return [hole.x, hole.y];
    return [part.length_x / 2, part.width_y / 2];
  }
  switch (part.origin_mode) {
    case 'top_center':
      return [part.length_x / 2, part.width_y / 2];
    case 'top_back_left':
      return [0, part.width_y];
    case 'top_front_right':
      return [part.length_x, 0];
    case 'top_back_right':
      return [part.length_x, part.width_y];
    default:
      return [0, 0];
  }
}

export function createPolygonPathCW(points: number[][], offsetX: number, offsetY: number): THREE.Path {
  // 计算有向面积，确保输出顺时针绕序 (CW) 以在 ExtrudeGeometry 外轮廓(CCW)内正确掏空
  let area2 = 0;
  for (let i = 0; i < points.length; i++) {
    const a = points[i];
    const b = points[(i + 1) % points.length];
    area2 += a[0] * b[1] - b[0] * a[1];
  }
  const ordered = area2 > 0 ? [...points].reverse() : points;
  const path = new THREE.Path();
  path.moveTo(ordered[0][0] - offsetX, ordered[0][1] - offsetY);
  for (let i = 1; i < ordered.length; i++) {
    path.lineTo(ordered[i][0] - offsetX, ordered[i][1] - offsetY);
  }
  path.closePath();
  return path;
}

export function clipPolygonToPartRect(points: number[][], lx: number, ly: number): number[][] {
  let poly: number[][] = points.map(([x, y]) => [x, y]);
  const planes: Array<[number, number, number]> = [[1, 0, lx], [-1, 0, 0], [0, 1, ly], [0, -1, 0]];
  for (const [nx, ny, c] of planes) {
    const inp = poly; poly = [];
    for (let i = 0; i < inp.length; i++) {
      const a = inp[i], b = inp[(i + 1) % inp.length];
      const da = nx * a[0] + ny * a[1] - c, db = nx * b[0] + ny * b[1] - c;
      if (da <= 0) poly.push(a);
      if ((da < 0 && db > 0) || (da > 0 && db < 0)) { const t = da / (da - db); poly.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]); }
    }
  }
  return poly;
}

export function createPolygonShapeCCW(points: number[][], centerX: number, centerY: number): THREE.Shape {
  let area2 = 0;
  for (let i = 0; i < points.length; i++) {
    const a = points[i];
    const b = points[(i + 1) % points.length];
    area2 += a[0] * b[1] - b[0] * a[1];
  }
  const ordered = area2 < 0 ? [...points].reverse() : points;
  const shape = new THREE.Shape();
  shape.moveTo(ordered[0][0] - centerX, ordered[0][1] - centerY);
  for (let i = 1; i < ordered.length; i++) {
    shape.lineTo(ordered[i][0] - centerX, ordered[i][1] - centerY);
  }
  shape.closePath();
  return shape;
}

export function createRoundedRectPathCW(cx: number, cy: number, w: number, h: number, r: number): THREE.Path {
  const path = new THREE.Path();
  const rr = Math.min(r, w / 2 - 0.1, h / 2 - 0.1);
  const hw = w / 2;
  const hh = h / 2;
  if (rr <= 0.05) {
    // 顺时针绕序（与外轮廓逆时针相反，确保 ExtrudeGeometry 正确掏空）
    path.moveTo(cx - hw, cy - hh);
    path.lineTo(cx - hw, cy + hh);
    path.lineTo(cx + hw, cy + hh);
    path.lineTo(cx + hw, cy - hh);
    path.closePath();
    return path;
  }
  path.moveTo(cx - hw + rr, cy - hh);
  path.quadraticCurveTo(cx - hw, cy - hh, cx - hw, cy - hh + rr);
  path.lineTo(cx - hw, cy + hh - rr);
  path.quadraticCurveTo(cx - hw, cy + hh, cx - hw + rr, cy + hh);
  path.lineTo(cx + hw - rr, cy + hh);
  path.quadraticCurveTo(cx + hw, cy + hh, cx + hw, cy + hh - rr);
  path.lineTo(cx + hw, cy - hh + rr);
  path.quadraticCurveTo(cx + hw, cy - hh, cx + hw - rr, cy - hh);
  path.closePath();
  return path;
}

export function createRoundedRectShape(
  w: number,
  h: number,
  r: number | [number, number, number, number],
): THREE.Shape {
  const shape = new THREE.Shape();
  const maxR = Math.min(w / 2 - 0.1, h / 2 - 0.1);
  const clampR = (val: number) => Math.max(0, Math.min(val, maxR));
  // 顺序：[左下 FL(-hw,-hh), 右下 FR(+hw,-hh), 右上 BR(+hw,+hh), 左上 BL(-hw,+hh)]
  const [rFL, rFR, rBR, rBL] = Array.isArray(r)
    ? [clampR(r[0]), clampR(r[1]), clampR(r[2]), clampR(r[3])]
    : [clampR(r), clampR(r), clampR(r), clampR(r)];
  const hw = w / 2;
  const hh = h / 2;
  if (rFL <= 0.05 && rFR <= 0.05 && rBR <= 0.05 && rBL <= 0.05) {
    shape.moveTo(-hw, -hh);
    shape.lineTo(hw, -hh);
    shape.lineTo(hw, hh);
    shape.lineTo(-hw, hh);
    shape.closePath();
    return shape;
  }
  shape.moveTo(-hw + rFL, -hh);
  shape.lineTo(hw - rFR, -hh);
  if (rFR > 0.05) shape.absarc(hw - rFR, -hh + rFR, rFR, -Math.PI / 2, 0, false);
  shape.lineTo(hw, hh - rBR);
  if (rBR > 0.05) shape.absarc(hw - rBR, hh - rBR, rBR, 0, Math.PI / 2, false);
  shape.lineTo(-hw + rBL, hh);
  if (rBL > 0.05) shape.absarc(-hw + rBL, hh - rBL, rBL, Math.PI / 2, Math.PI, false);
  shape.lineTo(-hw, -hh + rFL);
  if (rFL > 0.05) shape.absarc(-hw + rFL, -hh + rFL, rFL, Math.PI, (Math.PI * 3) / 2, false);
  shape.closePath();
  return shape;
}

export function getEffectiveCornerFillets(part: PartModel, fallbackOuterR: number): [number, number, number, number] {
  const cf = part.corner_fillets;
  if (cf && Object.keys(cf).length > 0) {
    return [
      Math.max(0, cf.fl ?? fallbackOuterR),
      Math.max(0, cf.fr ?? fallbackOuterR),
      Math.max(0, cf.br ?? fallbackOuterR),
      Math.max(0, cf.bl ?? fallbackOuterR),
    ];
  }
  return [fallbackOuterR, fallbackOuterR, fallbackOuterR, fallbackOuterR];
}

export function createPartOuterShape(
  part: PartModel,
  outerR: number,
  extraOffset = 0,
): THREE.Shape {
  const lx = part.length_x + extraOffset * 2;
  const ly = part.width_y + extraOffset * 2;
  const shapeKind = part.part_shape ?? 'rectangular';

  if (shapeKind === 'freeform' && part.outline_points && part.outline_points.length >= 3) {
    const s = new THREE.Shape();
    const cx = part.length_x / 2;
    const cy = part.width_y / 2;
    const pts = part.outline_points;
    s.moveTo(pts[0][0] - cx, pts[0][1] - cy);
    for (let i = 1; i < pts.length; i++) {
      s.lineTo(pts[i][0] - cx, pts[i][1] - cy);
    }
    s.closePath();
    return s;
  }

  if (shapeKind === 'circular') {
    const s = new THREE.Shape();
    const rad = Math.min(lx, ly) / 2;
    s.absarc(0, 0, rad, 0, Math.PI * 2, false);
    return s;
  }

  if (shapeKind === 'l_shaped') {
    const hw = lx / 2;
    const hh = ly / 2;
    const cutX = lx * 0.45;
    const cutY = ly * 0.45;
    const s = new THREE.Shape();
    s.moveTo(-hw, -hh);
    s.lineTo(hw, -hh);
    s.lineTo(hw, hh - cutY);
    s.lineTo(hw - cutX, hh - cutY);
    s.lineTo(hw - cutX, hh);
    s.lineTo(-hw, hh);
    s.closePath();
    return s;
  }

  if (shapeKind === 'clamp_profile') {
    const hw = lx / 2;
    const hh = ly / 2;
    const rLeft = hh;
    const leftCx = -hw + rLeft;
    const earHalfH = Math.max(10, hh - 4);
    const s = new THREE.Shape();
    s.moveTo(hw, -earHalfH);
    s.lineTo(hw, earHalfH);
    s.lineTo(leftCx, earHalfH);
    s.lineTo(leftCx, hh);
    s.absarc(leftCx, 0, rLeft, Math.PI / 2, (Math.PI * 3) / 2, false);
    s.lineTo(leftCx, -earHalfH);
    s.closePath();
    return s;
  }

  const rawCorners = getEffectiveCornerFillets(part, outerR);
  return createRoundedRectShape(
    lx,
    ly,
    extraOffset < 0
      ? [
          Math.max(0, rawCorners[0] + extraOffset),
          Math.max(0, rawCorners[1] + extraOffset),
          Math.max(0, rawCorners[2] + extraOffset),
          Math.max(0, rawCorners[3] + extraOffset),
        ]
      : rawCorners,
  );
}
