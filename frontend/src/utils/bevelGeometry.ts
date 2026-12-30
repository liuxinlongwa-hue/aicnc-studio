import * as THREE from 'three';
import type { PartModel } from '../types/cnc';

export type TopEdgeBevelKind = 'none' | 'chamfer' | 'fillet';

export interface EdgeBevelSpec {
  kind: TopEdgeBevelKind;
  size: number;
}

export interface PartTopEdgeTreatments {
  front: EdgeBevelSpec;
  back: EdgeBevelSpec;
  left: EdgeBevelSpec;
  right: EdgeBevelSpec;
  anyActive: boolean;
  isUniform: boolean;
  uniformSpec: EdgeBevelSpec;
}

function clampBevel(raw: number, maxAllowed: number): number {
  if (!Number.isFinite(raw) || raw <= 0.15) return 0;
  return Math.max(0.2, Math.min(raw, maxAllowed));
}

/**
 * 按折痕角阈值对非索引 BufferGeometry（如 THREE.ExtrudeGeometry）重算平滑法线：
 * - 相邻面夹角 <= creaseDeg（默认 42°）的曲面（如竖直 R 圆角、圆柱孔壁）共享平滑法线，彻底消除竖向棱条感；
 * - 夹角 > creaseDeg 的锐利棱边（如 90° 顶面/侧面交界）保持绝对硬朗不发糊。
 */
export function smoothCreaseNormals(
  geo: THREE.BufferGeometry,
  creaseDeg = 42,
): THREE.BufferGeometry {
  const posAttr = geo.getAttribute('position') as THREE.BufferAttribute | undefined;
  if (!posAttr || posAttr.count < 3) return geo;
  if (geo.index) {
    // 非索引化以便每个折痕侧独立存储平滑法线
    const nonIdx = geo.toNonIndexed();
    geo.dispose();
    return smoothCreaseNormals(nonIdx, creaseDeg);
  }

  const vCount = posAttr.count;
  const triCount = Math.floor(vCount / 3);
  const cosThresh = Math.cos((creaseDeg * Math.PI) / 180);

  const faceNormals = new Float32Array(triCount * 3);
  const bucketMap = new Map<string, number[]>();

  const ax = new THREE.Vector3();
  const bx = new THREE.Vector3();
  const cx = new THREE.Vector3();
  const ab = new THREE.Vector3();
  const ac = new THREE.Vector3();
  const fn = new THREE.Vector3();

  for (let t = 0; t < triCount; t++) {
    const i0 = t * 3;
    ax.fromBufferAttribute(posAttr, i0);
    bx.fromBufferAttribute(posAttr, i0 + 1);
    cx.fromBufferAttribute(posAttr, i0 + 2);
    ab.subVectors(bx, ax);
    ac.subVectors(cx, ax);
    fn.crossVectors(ab, ac);
    const len = fn.length();
    if (len > 1e-9) {
      fn.divideScalar(len);
    } else {
      fn.set(0, 1, 0);
    }
    // 水平顶/底平面法线严格锁正至 (0, ±1, 0)，避免密集圆弧/孔洞 Earcut 狭长三角在顶面产生斜向高光条纹闪烁
    if (Math.abs(fn.y) > 0.992) {
      fn.set(0, fn.y > 0 ? 1 : -1, 0);
    }
    faceNormals[t * 3] = fn.x;
    faceNormals[t * 3 + 1] = fn.y;
    faceNormals[t * 3 + 2] = fn.z;

    for (let k = 0; k < 3; k++) {
      const vi = i0 + k;
      const key = `${Math.round(posAttr.getX(vi) * 500)},${Math.round(posAttr.getY(vi) * 500)},${Math.round(posAttr.getZ(vi) * 500)}`;
      let list = bucketMap.get(key);
      if (!list) {
        list = [];
        bucketMap.set(key, list);
      }
      list.push(t);
    }
  }

  const outNormals = new Float32Array(vCount * 3);
  for (let t = 0; t < triCount; t++) {
    const fx = faceNormals[t * 3];
    const fy = faceNormals[t * 3 + 1];
    const fz = faceNormals[t * 3 + 2];
    const i0 = t * 3;

    for (let k = 0; k < 3; k++) {
      const vi = i0 + k;
      const key = `${Math.round(posAttr.getX(vi) * 500)},${Math.round(posAttr.getY(vi) * 500)},${Math.round(posAttr.getZ(vi) * 500)}`;
      const list = bucketMap.get(key);
      let sx = fx;
      let sy = fy;
      let sz = fz;
      if (list && list.length > 1) {
        sx = 0;
        sy = 0;
        sz = 0;
        for (let m = 0; m < list.length; m++) {
          const ot = list[m];
          const ox = faceNormals[ot * 3];
          const oy = faceNormals[ot * 3 + 1];
          const oz = faceNormals[ot * 3 + 2];
          if (fx * ox + fy * oy + fz * oz >= cosThresh) {
            sx += ox;
            sy += oy;
            sz += oz;
          }
        }
      }
      const slen = Math.hypot(sx, sy, sz);
      if (slen > 1e-9) {
        outNormals[vi * 3] = sx / slen;
        outNormals[vi * 3 + 1] = sy / slen;
        outNormals[vi * 3 + 2] = sz / slen;
      } else {
        outNormals[vi * 3] = fx;
        outNormals[vi * 3 + 1] = fy;
        outNormals[vi * 3 + 2] = fz;
      }
    }
  }

  geo.setAttribute('normal', new THREE.BufferAttribute(outNormals, 3));
  return geo;
}

/**
 * 解析零件顶面外边缘当前生效的倒圆角 (R) 与 45° 倒斜角 (C)：
 * 圆润倒圆角 (top_fillet / top_edge_fillets) 与 45° 倒斜角 (edge_chamfer / edge_chamfers) 按边独立互斥解析。
 */
export function resolvePartTopEdgeTreatments(part: PartModel): PartTopEdgeTreatments {
  const lx = Math.max(5, part.length_x);
  const ly = Math.max(5, part.width_y);
  const lz = Math.max(2, part.thickness_z);
  const maxBevel = Math.max(0.4, Math.min(lx * 0.38, ly * 0.38, lz * 0.44, 6.0));

  const tef = part.top_edge_fillets ?? {};
  const hasPerF = Object.values(tef).some((v) => v > 0.15);
  const gF = clampBevel(part.top_fillet ?? 0, maxBevel);

  const ec = part.edge_chamfers ?? {};
  const hasPerC = Object.values(ec).some((v) => v > 0.15);
  const gC = clampBevel(part.edge_chamfer ?? 0, Math.min(maxBevel, 3.8));

  const pickEdge = (key: 'top_front' | 'top_back' | 'top_left' | 'top_right'): EdgeBevelSpec => {
    const fVal = hasPerF ? clampBevel(tef[key] ?? 0, maxBevel) : gF;
    if (fVal > 0.15) return { kind: 'fillet', size: fVal };
    const cVal = hasPerC ? clampBevel(ec[key] ?? 0, Math.min(maxBevel, 3.8)) : gC;
    if (cVal > 0.15) return { kind: 'chamfer', size: cVal };
    return { kind: 'none', size: 0 };
  };

  if (part.part_shape === 'circular') {
    const spec: EdgeBevelSpec =
      gF > 0.15
        ? { kind: 'fillet', size: gF }
        : gC > 0.15
          ? { kind: 'chamfer', size: gC }
          : { kind: 'none', size: 0 };
    return {
      front: spec,
      back: spec,
      left: spec,
      right: spec,
      anyActive: spec.kind !== 'none',
      isUniform: spec.kind !== 'none',
      uniformSpec: spec,
    };
  }

  const front = pickEdge('top_front');
  const back = pickEdge('top_back');
  const left = pickEdge('top_left');
  const right = pickEdge('top_right');

  const anyActive =
    front.kind !== 'none' || back.kind !== 'none' || left.kind !== 'none' || right.kind !== 'none';
  const isUniform =
    anyActive &&
    front.kind === back.kind &&
    front.kind === left.kind &&
    front.kind === right.kind &&
    Math.abs(front.size - back.size) < 0.02 &&
    Math.abs(front.size - left.size) < 0.02 &&
    Math.abs(front.size - right.size) < 0.02;

  return {
    front,
    back,
    left,
    right,
    anyActive,
    isUniform,
    uniformSpec: isUniform ? front : { kind: 'none', size: 0 },
  };
}

/**
 * 在圆形孔口生成真实 3D 金属圆弧倒圆角或 45° 倒斜角领圈（无悬浮线，带平滑法线）。
 * 支持仅顶面、仅底面（通孔反面）或正反面同时倒角/倒圆角！
 * - center = (0, 0, 0)（Three.js 坐标系：Y=0 为工件顶面，Y=-thicknessZ 为工件底面）
 * - holePath 在主板上需扩大为 `r + Math.max(topSize, bottomSize)` 挖除，由此领圈无缝补足孔壁与孔口斜面/圆弧
 */
export function buildHoleTopEdgeCollarGeometry(params: {
  radius: number;
  depth: number;
  thicknessZ: number;
  through: boolean;
  kind?: 'chamfer' | 'fillet' | 'none';
  size?: number;
  bottomKind?: 'chamfer' | 'fillet' | 'none';
  bottomSize?: number;
}): THREE.BufferGeometry {
  const {
    radius: r,
    depth,
    thicknessZ: lz,
    through,
    kind = 'none',
    size: rawSize = 0,
    bottomKind = 'none',
    bottomSize: rawBottomSize = 0,
  } = params;
  const dep = Math.min(lz, Math.max(0.3, depth));
  const isThrough = through || dep >= lz - 0.15;
  const skirtH = isThrough ? lz : dep;

  const clampOne = (val: number) =>
    val > 0.15 ? Math.max(0.2, Math.min(val, r * 0.65, dep * 0.72, lz * 0.45, 5.0)) : 0;

  let sT = kind !== 'none' ? clampOne(rawSize) : 0;
  let sB = isThrough && bottomKind !== 'none' ? clampOne(rawBottomSize) : 0;

  // 正反面同时倒角时，保证两斜面不互相穿透（留至少 15% 直孔壁）
  if (sT > 0 && sB > 0 && sT + sB > skirtH * 0.85) {
    const scale = (skirtH * 0.85) / (sT + sB);
    sT *= scale;
    sB *= scale;
  }

  const sMax = Math.max(sT, sB, 0.2);

  // LatheGeometry 绕 Y 轴旋转：轮廓按顺向保证顶面 +Y 朝上、孔壁 -r 朝孔内、底面 -Y 朝下
  const pts: THREE.Vector2[] = [];
  pts.push(new THREE.Vector2(r + sMax, 0));

  // 1) 顶面孔口过渡
  if (sT > 0) {
    if (sMax > sT + 1e-4) {
      pts.push(new THREE.Vector2(r + sT, 0));
      pts.push(new THREE.Vector2(r + sT, 0)); // 保持顶面平面与倒角折边清晰
    }
    if (kind === 'fillet') {
      const steps = 10;
      for (let i = 0; i <= steps; i++) {
        const th = (i / steps) * (Math.PI / 2);
        pts.push(new THREE.Vector2(r + sT - sT * Math.sin(th), -sT + sT * Math.cos(th)));
      }
      pts.push(new THREE.Vector2(r, -sT));
    } else {
      pts.push(new THREE.Vector2(r, -sT));
      pts.push(new THREE.Vector2(r, -sT)); // 保持 45° 倒角面平坦不糊边
    }
  } else {
    pts.push(new THREE.Vector2(r, 0));
    pts.push(new THREE.Vector2(r, 0));
  }

  // 2) 竖直孔壁至底面过渡起点
  pts.push(new THREE.Vector2(r, -skirtH + sB));
  pts.push(new THREE.Vector2(r, -skirtH + sB));

  // 3) 底面（反面）孔口过渡
  if (sB > 0) {
    if (bottomKind === 'fillet') {
      const steps = 10;
      for (let i = 1; i <= steps; i++) {
        const th = (i / steps) * (Math.PI / 2);
        pts.push(new THREE.Vector2(r + sB - sB * Math.cos(th), -skirtH + sB - sB * Math.sin(th)));
      }
      pts.push(new THREE.Vector2(r + sB, -skirtH));
    } else {
      pts.push(new THREE.Vector2(r + sB, -skirtH));
      pts.push(new THREE.Vector2(r + sB, -skirtH));
    }
  }

  // 4) 底面外缘与外侧闭合壁
  if (sMax > sB + 1e-4 || sB === 0) {
    pts.push(new THREE.Vector2(r + sMax, -skirtH));
    pts.push(new THREE.Vector2(r + sMax, -skirtH));
  }
  pts.push(new THREE.Vector2(r + sMax, 0));

  const geo = new THREE.LatheGeometry(pts, 44);
  geo.computeVertexNormals();
  return geo;
}

/**
 * 为圆形零件顶边生成真实 3D 圆弧倒圆角 / 45° 斜面金属领圈（无缝对接 R_out - s 内芯与下裙）。
 */
export function buildCircularTopShoulderGeometry(
  outerRadius: number,
  kind: 'chamfer' | 'fillet',
  size: number,
): THREE.BufferGeometry {
  const s = Math.max(0.2, Math.min(size, outerRadius * 0.42));
  const rIn = outerRadius - s;

  // LatheGeometry 轮廓从外下缘 (outerRadius, -s) 沿外表面上行至 (rIn, 0)，确保法线朝外朝上！
  const pts: THREE.Vector2[] = [];
  if (kind === 'fillet') {
    const steps = 10;
    for (let i = 0; i <= steps; i++) {
      const th = (1 - i / steps) * (Math.PI / 2);
      pts.push(new THREE.Vector2(rIn + s * Math.sin(th), -s * (1 - Math.cos(th))));
    }
  } else {
    pts.push(new THREE.Vector2(outerRadius, -s));
    pts.push(new THREE.Vector2(rIn, 0));
  }

  const geo = new THREE.LatheGeometry(pts, 56);
  geo.computeVertexNormals();
  return geo;
}

/**
 * 采样矩形（带或不带竖直四角圆弧 rFL/rFR/rBR/rBL）在某偏移层的闭合点列，
 * 返回 CNC 本地居中坐标 [u, v][] 及该点的单位外法线 [nu, nv][]。
 */
function sampleOffsetRectContour(
  hx: number,
  hy: number,
  radii: [number, number, number, number],
  inset: number,
  cornerSamples: number,
): { pts: Array<[number, number]>; norms: Array<[number, number]> } {
  const pts: Array<[number, number]> = [];
  const norms: Array<[number, number]> = [];

  const effHx = Math.max(0.8, hx - inset);
  const effHy = Math.max(0.8, hy - inset);
  const maxR = Math.min(effHx - 0.1, effHy - 0.1);
  const r0 = Math.max(0, Math.min(maxR, radii[0] - inset)); // FL (-hx, -hy)
  const r1 = Math.max(0, Math.min(maxR, radii[1] - inset)); // FR (+hx, -hy)
  const r2 = Math.max(0, Math.min(maxR, radii[2] - inset)); // BR (+hx, +hy)
  const r3 = Math.max(0, Math.min(maxR, radii[3] - inset)); // BL (-hx, +hy)

  // 4 个角圆心与起止角（按 CCW：FR -> BR -> BL -> FL）
  const corners: Array<{ cx: number; cy: number; r: number; aStart: number; aEnd: number }> = [
    { cx: effHx - r1, cy: -effHy + r1, r: r1, aStart: -Math.PI / 2, aEnd: 0 },
    { cx: effHx - r2, cy: effHy - r2, r: r2, aStart: 0, aEnd: Math.PI / 2 },
    { cx: -effHx + r3, cy: effHy - r3, r: r3, aStart: Math.PI / 2, aEnd: Math.PI },
    { cx: -effHx + r0, cy: -effHy + r0, r: r0, aStart: Math.PI, aEnd: (Math.PI * 3) / 2 },
  ];

  for (const c of corners) {
    for (let i = 0; i <= cornerSamples; i++) {
      const th = c.aStart + (c.aEnd - c.aStart) * (i / cornerSamples);
      const nx = Math.cos(th);
      const ny = Math.sin(th);
      pts.push([c.cx + c.r * nx, c.cy + c.r * ny]);
      norms.push([nx, ny]);
    }
  }
  return { pts, norms };
}

/**
 * 为矩形零件四边统一倒圆角 (fillet) 或 45° 倒斜角 (chamfer) 生成无缝 3D 金属过渡环几何体。
 * Three.js 坐标：X = u, Y = zCnc, Z = -v（与 Viewport3D `extrudeGeo.rotateX(-PI/2)` 完全一致）。
 */
export function buildRectUniformTopShoulderGeometry(
  lx: number,
  ly: number,
  cornerRadii: [number, number, number, number],
  kind: 'chamfer' | 'fillet',
  size: number,
): THREE.BufferGeometry {
  const hx = lx / 2;
  const hy = ly / 2;
  const s = Math.max(0.2, Math.min(size, hx * 0.42, hy * 0.42));
  const cornerSamples = 16;
  const slices = kind === 'fillet' ? 14 : 1;

  const positions: number[] = [];
  const normals: number[] = [];
  const indices: number[] = [];

  const ringCount = (cornerSamples + 1) * 4;

  for (let si = 0; si <= slices; si++) {
    const t = si / slices; // 0 = 顶面内缘 (Z=0, inset=s), 1 = 外侧面顶缘 (Z=-s, inset=0)
    const phi = t * (Math.PI / 2);
    const inset = kind === 'fillet' ? s * (1 - Math.sin(phi)) : s * (1 - t);
    const yThree = kind === 'fillet' ? -s * (1 - Math.cos(phi)) : -s * t;
    const { pts, norms } = sampleOffsetRectContour(hx, hy, cornerRadii, inset, cornerSamples);

    const wHoriz = kind === 'fillet' ? Math.sin(phi) : Math.SQRT1_2;
    const wUp = kind === 'fillet' ? Math.cos(phi) : Math.SQRT1_2;

    for (let k = 0; k < ringCount; k++) {
      const [u, v] = pts[k];
      const [nu, nv] = norms[k];
      positions.push(u, yThree, -v);
      normals.push(nu * wHoriz, wUp, -nv * wHoriz);
    }
  }

  for (let si = 0; si < slices; si++) {
    for (let k = 0; k < ringCount; k++) {
      const kNext = (k + 1) % ringCount;
      const a = si * ringCount + k;
      const aNext = si * ringCount + kNext;
      const b = (si + 1) * ringCount + k;
      const bNext = (si + 1) * ringCount + kNext;
      // 外向逆时针绕序：法线指向 +Y（上）与外法向（+r）
      indices.push(aNext, a, b);
      indices.push(aNext, b, bNext);
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute('normal', new THREE.Float32BufferAttribute(normals, 3));
  geo.setIndex(indices);

  if (kind === 'chamfer') {
    const flatGeo = geo.toNonIndexed();
    flatGeo.computeVertexNormals();
    geo.dispose();
    return flatGeo;
  }
  return geo;
}

/**
 * 为矩形/圆角型腔或直槽的顶口生成真实 3D 45° 斜角 (chamfer) 或圆弧倒圆角 (fillet) 金属领圈。
 * - center = (0, 0, 0)，Y=0 为工件顶面，Y=-skirtH 为槽/腔底部
 * - 主板挖孔需按 `(length + 2*size) × (width + 2*size)`、圆角 `r + size` 扩大，由此领圈无缝补足孔口斜面与内壁
 */
export function buildPocketTopBevelCollarGeometry(params: {
  length: number;
  width: number;
  cornerRadius: number;
  depth: number;
  thicknessZ: number;
  through: boolean;
  kind: 'chamfer' | 'fillet';
  size: number;
}): THREE.BufferGeometry {
  const { length, width, cornerRadius, depth, thicknessZ: lz, through, kind, size: rawSize } = params;
  const dep = Math.min(lz, Math.max(0.3, depth));
  const skirtH = through || dep >= lz - 0.15 ? lz : dep;
  const hx = length / 2;
  const hy = width / 2;
  const s = Math.max(0.2, Math.min(rawSize, hx * 0.42, hy * 0.42, dep * 0.65, 3.5));
  const cr = Math.max(0, Math.min(cornerRadius, hx - 0.1, hy - 0.1));
  // 外扩后的外轮廓尺寸：与主板挖孔精确对接
  const outHx = hx + s;
  const outHy = hy + s;
  const outCr = cr > 0.05 ? cr + s : 0;
  const outRadii: [number, number, number, number] = [outCr, outCr, outCr, outCr];

  const cornerSamples = 12;
  const ringCount = (cornerSamples + 1) * 4;
  const bevelSlices = kind === 'fillet' ? 10 : 1;

  // 采样各层轮廓（从顶口外缘 inset=0, y=0 → 斜面/圆弧至内壁 inset=s, y=-s → 内壁底 inset=s, y=-skirtH → 外缘底 inset=0, y=-skirtH）
  const rings: Array<{ pts: Array<[number, number]>; y: number }> = [];
  for (let si = 0; si <= bevelSlices; si++) {
    const t = si / bevelSlices;
    const phi = t * (Math.PI / 2);
    const inset = kind === 'fillet' ? s * Math.sin(phi) : s * t;
    const yThree = kind === 'fillet' ? -s * (1 - Math.cos(phi)) : -s * t;
    const { pts } = sampleOffsetRectContour(outHx, outHy, outRadii, inset, cornerSamples);
    rings.push({ pts, y: yThree });
  }
  const innerRingPts = rings[rings.length - 1].pts;
  const outerRingPts = rings[0].pts;
  rings.push({ pts: innerRingPts, y: -skirtH });
  rings.push({ pts: outerRingPts, y: -skirtH });

  const positions: number[] = [];
  const indices: number[] = [];

  for (let ri = 0; ri < rings.length; ri++) {
    const { pts, y } = rings[ri];
    for (let k = 0; k < ringCount; k++) {
      const [u, v] = pts[k];
      positions.push(u, y, -v);
    }
  }

  for (let ri = 0; ri < rings.length - 1; ri++) {
    for (let k = 0; k < ringCount; k++) {
      const kNext = (k + 1) % ringCount;
      const a = ri * ringCount + k;
      const aNext = ri * ringCount + kNext;
      const b = (ri + 1) * ringCount + k;
      const bNext = (ri + 1) * ringCount + kNext;
      // 绕序使法线指向型腔内侧与上方（底边向下）
      indices.push(a, aNext, b);
      indices.push(aNext, bNext, b);
    }
  }

  const indexed = new THREE.BufferGeometry();
  indexed.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  indexed.setIndex(indices);
  const flatGeo = indexed.toNonIndexed();
  indexed.dispose();
  smoothCreaseNormals(flatGeo, kind === 'fillet' ? 42 : 28);
  return flatGeo;
}

/**
 * 将「仅选 1~3 条顶面外边（或各边尺寸/类型不同）」的倒圆角/倒斜角，
 * 与 4 条竖直外棱角圆角 `cornerRadii = [rFL, rFR, rBR, rBL]` 统一放样为无缝闭合金属外裙与顶肩过渡环。
 * 彻底消除旧版方块角块 (BoxGeometry) 遮挡竖直圆角及角部接缝问题。
 */
export function appendSelectiveEdgeBevelMeshes(params: {
  group: THREE.Group;
  lx: number;
  ly: number;
  lz: number;
  bx: number;
  bz: number;
  cornerRadii?: [number, number, number, number];
  treatments: PartTopEdgeTreatments;
  bodyMat: THREE.Material;
  shadingMode: 'solid' | 'xray' | 'wireframe';
}): void {
  const {
    group,
    lx,
    ly,
    lz,
    bx,
    bz,
    cornerRadii = [0, 0, 0, 0],
    treatments,
    bodyMat,
    shadingMode,
  } = params;

  const hx = lx / 2;
  const hy = ly / 2;
  const sF = treatments.front.kind !== 'none' ? treatments.front.size : 0;
  const sB = treatments.back.kind !== 'none' ? treatments.back.size : 0;
  const sL = treatments.left.kind !== 'none' ? treatments.left.size : 0;
  const sR = treatments.right.kind !== 'none' ? treatments.right.size : 0;

  const cornerSamples = 16;
  const slices = 14;
  const ringCount = (cornerSamples + 1) * 4;

  // 采样不对称偏移矩形闭合轮廓（CNC 居中坐标 [u, v] 及外法线 [nu, nv]）
  // 顺时针 / 逆时针与 buildRectUniformTopShoulderGeometry 完全一致：FR -> BR -> BL -> FL
  const sampleAsymContour = (
    inL: number,
    inR: number,
    inF: number,
    inB: number,
  ): { pts: Array<[number, number]>; norms: Array<[number, number]> } => {
    const xMin = -hx + inL;
    const xMax = hx - inR;
    const yMin = -hy + inF;
    const yMax = hy - inB;
    const maxR = Math.max(0, Math.min((xMax - xMin) / 2 - 0.1, (yMax - yMin) / 2 - 0.1));

    const rFL = Math.max(0, Math.min(maxR, cornerRadii[0] - Math.max(inL, inF)));
    const rFR = Math.max(0, Math.min(maxR, cornerRadii[1] - Math.max(inR, inF)));
    const rBR = Math.max(0, Math.min(maxR, cornerRadii[2] - Math.max(inR, inB)));
    const rBL = Math.max(0, Math.min(maxR, cornerRadii[3] - Math.max(inL, inB)));

    const corners: Array<{ cx: number; cy: number; r: number; aStart: number; aEnd: number }> = [
      { cx: xMax - rFR, cy: yMin + rFR, r: rFR, aStart: -Math.PI / 2, aEnd: 0 },
      { cx: xMax - rBR, cy: yMax - rBR, r: rBR, aStart: 0, aEnd: Math.PI / 2 },
      { cx: xMin + rBL, cy: yMax - rBL, r: rBL, aStart: Math.PI / 2, aEnd: Math.PI },
      { cx: xMin + rFL, cy: yMin + rFL, r: rFL, aStart: Math.PI, aEnd: (Math.PI * 3) / 2 },
    ];

    const pts: Array<[number, number]> = [];
    const norms: Array<[number, number]> = [];
    for (const c of corners) {
      for (let i = 0; i <= cornerSamples; i++) {
        const th = c.aStart + (c.aEnd - c.aStart) * (i / cornerSamples);
        const nx = Math.cos(th);
        const ny = Math.sin(th);
        pts.push([c.cx + c.r * nx, c.cy + c.r * ny]);
        norms.push([nx, ny]);
      }
    }
    return { pts, norms };
  };

  // 为环上每个点 k 计算该位置对应的垂直下沉高度 sAt(k) 与是否圆弧 (isFilletAt)
  // 4 个角区间：0=FR(front->right), 1=BR(right->back), 2=BL(back->left), 3=FL(left->front)
  const cornerPairSpecs: Array<[EdgeBevelSpec, EdgeBevelSpec]> = [
    [treatments.front, treatments.right],
    [treatments.right, treatments.back],
    [treatments.back, treatments.left],
    [treatments.left, treatments.front],
  ];

  const kDrop: number[] = new Array(ringCount);
  const kFilletWeight: number[] = new Array(ringCount);
  for (let ci = 0; ci < 4; ci++) {
    const [spA, spB] = cornerPairSpecs[ci];
    const sA = spA.kind !== 'none' ? spA.size : 0;
    const sB = spB.kind !== 'none' ? spB.size : 0;
    const fA = spA.kind === 'fillet' ? 1 : 0;
    const fB = spB.kind === 'fillet' ? 1 : 0;
    for (let i = 0; i <= cornerSamples; i++) {
      const u = i / cornerSamples;
      const k = ci * (cornerSamples + 1) + i;
      kDrop[k] = sA * (1 - u) + sB * u;
      kFilletWeight[k] = fA * (1 - u) + fB * u;
    }
  }

  // 1) 构建顶肩过渡环（si = 0 顶面内缘 -> si = slices 外侧壁上缘）
  const shPos: number[] = [];
  const shIdx: number[] = [];
  const edgeFactor = (spec: EdgeBevelSpec, t: number): number => {
    if (spec.kind === 'none') return 0;
    if (spec.kind === 'fillet') {
      const phi = t * (Math.PI / 2);
      return 1 - Math.sin(phi);
    }
    return 1 - t;
  };
  const dropFactor = (filletW: number, t: number): number => {
    const phi = t * (Math.PI / 2);
    const filletDrop = 1 - Math.cos(phi);
    const chamferDrop = t;
    return filletDrop * filletW + chamferDrop * (1 - filletW);
  };

  for (let si = 0; si <= slices; si++) {
    const t = si / slices;
    const inL = sL * edgeFactor(treatments.left, t);
    const inR = sR * edgeFactor(treatments.right, t);
    const inF = sF * edgeFactor(treatments.front, t);
    const inB = sB * edgeFactor(treatments.back, t);
    const { pts } = sampleAsymContour(inL, inR, inF, inB);
    for (let k = 0; k < ringCount; k++) {
      const [u, v] = pts[k];
      const yThree = -kDrop[k] * dropFactor(kFilletWeight[k], t);
      shPos.push(u, yThree, -v);
    }
  }
  for (let si = 0; si < slices; si++) {
    for (let k = 0; k < ringCount; k++) {
      const kNext = (k + 1) % ringCount;
      const a = si * ringCount + k;
      const aNext = si * ringCount + kNext;
      const b = (si + 1) * ringCount + k;
      const bNext = (si + 1) * ringCount + kNext;
      shIdx.push(aNext, a, b);
      shIdx.push(aNext, b, bNext);
    }
  }

  // 2) 构建竖直外侧壁（从 y = -kDrop[k] 到 y = -lz）+ 底面封底环（从外缘到内缘）
  const outer = sampleAsymContour(0, 0, 0, 0);
  const inner = sampleAsymContour(sL, sR, sF, sB);

  const wallPos: number[] = [];
  const wallIdx: number[] = [];
  // 环 0: 外侧壁上缘 (y = -kDrop[k])，环 1: 外侧壁下缘 (y = -lz)，环 2: 底面内缘 (y = -lz)
  for (let k = 0; k < ringCount; k++) {
    const [u, v] = outer.pts[k];
    wallPos.push(u, -kDrop[k], -v);
  }
  for (let k = 0; k < ringCount; k++) {
    const [u, v] = outer.pts[k];
    wallPos.push(u, -lz, -v);
  }
  for (let k = 0; k < ringCount; k++) {
    const [u, v] = inner.pts[k];
    wallPos.push(u, -lz, -v);
  }
  for (let k = 0; k < ringCount; k++) {
    const kNext = (k + 1) % ringCount;
    // 外侧壁（绕序与肩部一致，法线朝外）
    const a = k;
    const aNext = kNext;
    const b = ringCount + k;
    const bNext = ringCount + kNext;
    wallIdx.push(aNext, a, b);
    wallIdx.push(aNext, b, bNext);
    // 底面封底环（法线朝 -Y 下方）
    const c = ringCount * 2 + k;
    const cNext = ringCount * 2 + kNext;
    wallIdx.push(bNext, b, c);
    wallIdx.push(bNext, c, cNext);
  }

  const shGeoRaw = new THREE.BufferGeometry();
  shGeoRaw.setAttribute('position', new THREE.Float32BufferAttribute(shPos, 3));
  shGeoRaw.setIndex(shIdx);
  const shGeo = smoothCreaseNormals(shGeoRaw, 42);

  const wallGeoRaw = new THREE.BufferGeometry();
  wallGeoRaw.setAttribute('position', new THREE.Float32BufferAttribute(wallPos, 3));
  wallGeoRaw.setIndex(wallIdx);
  const wallGeo = smoothCreaseNormals(wallGeoRaw, 42);

  const combined = mergeSimpleGeos([shGeo, wallGeo]);
  const mesh = new THREE.Mesh(combined, bodyMat);
  mesh.position.set(bx, 0, bz);
  mesh.castShadow = shadingMode === 'solid';
  mesh.receiveShadow = true;
  group.add(mesh);

  const eLine = new THREE.LineSegments(
    new THREE.EdgesGeometry(combined, 42),
    new THREE.LineBasicMaterial({ color: '#1e293b', transparent: true, opacity: 0.42 }),
  );
  eLine.position.copy(mesh.position);
  group.add(eLine);
}

function mergeSimpleGeos(geos: THREE.BufferGeometry[]): THREE.BufferGeometry {
  let totalVerts = 0;
  for (const g of geos) {
    totalVerts += g.getAttribute('position').count;
  }
  const pos = new Float32Array(totalVerts * 3);
  const norm = new Float32Array(totalVerts * 3);
  let offset = 0;
  for (const g of geos) {
    const p = g.getAttribute('position') as THREE.BufferAttribute;
    const n = g.getAttribute('normal') as THREE.BufferAttribute;
    pos.set(p.array as Float32Array, offset * 3);
    if (n) norm.set(n.array as Float32Array, offset * 3);
    offset += p.count;
    g.dispose();
  }
  const out = new THREE.BufferGeometry();
  out.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  out.setAttribute('normal', new THREE.BufferAttribute(norm, 3));
  return out;
}
