/// <reference types="vite/client" />
import { describe, expect, it } from 'vitest';
import viewportSrc from '../components/Viewport3D.tsx?raw';
import * as THREE from 'three';
import type { FeatureItem, PartModel } from '../types/cnc';
import {
  FACE_PLATE_LIFT_MM,
  FACE_PLATE_POLYGON_OFFSET,
  VIEWPORT_CAMERA_FAR,
  VIEWPORT_CAMERA_NEAR,
  buildFacePlateShape,
  depthPrecisionMm,
  facePlateDepthLeadMm,
  holesConflict,
  makeFacePlateGeometry,
  makeFacePlateHighlightMaterial,
  type Point2,
} from './facePlateGeometry';
import { MESSY20_PART } from './facePlateGeometry.fixture';

function feature(partial: Partial<FeatureItem> & Pick<FeatureItem, 'id' | 'type' | 'x' | 'y'>): FeatureItem {
  return {
    name: partial.id,
    depth: 10,
    through: true,
    corner_radius: 0,
    hole_strategy: 'auto',
    wall_finish_allowance: 0,
    floor_finish_allowance: 0,
    chamfer: 0,
    enabled: true,
    notes: '',
    ...partial,
  } as FeatureItem;
}

function partOf(features: FeatureItem[], lx = 60, ly = 40, lz = 10): PartModel {
  return {
    id: 'p_test',
    name: 'test',
    length_x: lx,
    width_y: ly,
    thickness_z: lz,
    has_body: true,
    features,
  } as unknown as PartModel;
}

function polygonArea(pts: Point2[]): number {
  let area = 0;
  for (let i = 0; i < pts.length; i++) {
    const a = pts[i];
    const b = pts[(i + 1) % pts.length];
    area += a[0] * b[1] - b[0] * a[1];
  }
  return Math.abs(area) / 2;
}

function triangleAreaSum(geo: THREE.BufferGeometry): number {
  const pos = geo.getAttribute('position');
  const idx = geo.getIndex();
  const triCount = idx ? idx.count / 3 : pos.count / 3;
  let total = 0;
  for (let t = 0; t < triCount; t++) {
    const ia = idx ? idx.getX(3 * t) : 3 * t;
    const ib = idx ? idx.getX(3 * t + 1) : 3 * t + 1;
    const ic = idx ? idx.getX(3 * t + 2) : 3 * t + 2;
    const ax = pos.getX(ia), ay = pos.getY(ia);
    const bx = pos.getX(ib), by = pos.getY(ib);
    const cx = pos.getX(ic), cy = pos.getY(ic);
    total += Math.abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2;
  }
  return total;
}

function pointInPoly(p: Point2, poly: Point2[]): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const a = poly[i], b = poly[j];
    if ((a[1] > p[1]) !== (b[1] > p[1]) && p[0] < ((b[0] - a[0]) * (p[1] - a[1])) / (b[1] - a[1]) + a[0]) inside = !inside;
  }
  return inside;
}

describe('holesConflict 几何冲突检测', () => {
  const circle = (cx: number, cy: number, r: number): Point2[] => {
    const out: Point2[] = [];
    for (let i = 0; i < 24; i++) out.push([cx + Math.cos((i / 24) * Math.PI * 2) * r, cy + Math.sin((i / 24) * Math.PI * 2) * r]);
    return out;
  };

  it('分离 / 相交 / 包含 / 贴边 的判定', () => {
    expect(holesConflict(circle(0, 0, 5), circle(20, 0, 5))).toBe(false);
    expect(holesConflict(circle(0, 0, 5), circle(8, 0, 5))).toBe(true);
    expect(holesConflict(circle(0, 0, 10), circle(0, 0, 3))).toBe(true);
    expect(holesConflict(circle(0, 0, 5), circle(10, 0, 5))).toBe(true); // 边界相切也算冲突
    expect(holesConflict([[0, 0], [10, 0], [10, 10], [0, 10]], [[4, 4], [14, 4], [14, 6], [4, 6]])).toBe(true);
  });
});

describe('共面高亮统一材质（v0.9.117：500×500 型腔底面 白斑/闪动）', () => {
  it('数值：视距 1100mm 的 24-bit 深度分辨率 ≈0.144mm > 0.14mm 抬升 → 只靠抬升必 z-fight', () => {
    const eps = depthPrecisionMm(1100, VIEWPORT_CAMERA_NEAR, VIEWPORT_CAMERA_FAR);
    expect(eps).toBeCloseTo(0.1442, 4);
    // 用户截图实测场景：视距≈1100mm、型腔底面高亮板只抬 0.14mm 且没有 polygonOffset
    // → 高亮板深度与真实腔底落在同一个深度量化桶里，白条随深度舍入闪动。
    expect(eps).toBeGreaterThan(FACE_PLATE_LIFT_MM);
    expect(FACE_PLATE_LIFT_MM / eps).toBeLessThan(1);
  });

  it('数值：统一材质 polygonOffset -4/-4 在 25~1200mm 全缩放范围都有 ≥2 个深度单位余量', () => {
    for (let d = 25; d <= 1200; d += 25) {
      const eps = depthPrecisionMm(d);
      // 0.14 抬升（顶/底面、型腔底面板、凸台顶面）与最低的 0.08（特征型腔底面 overlay）都安全
      expect(facePlateDepthLeadMm(d, FACE_PLATE_LIFT_MM)).toBeGreaterThan(eps * 2);
      expect(facePlateDepthLeadMm(d, 0.08)).toBeGreaterThan(eps * 2);
    }
  });

  it('Viewport3D：相机 near/far 引用同一常量，所有共面高亮层都走带 polygonOffset 的统一材质', () => {
    const src = viewportSrc;
    expect(src).toContain('VIEWPORT_CAMERA_NEAR');
    expect(src).toContain('VIEWPORT_CAMERA_FAR');
    expect(src).not.toMatch(/new THREE\.PerspectiveCamera\([^;]*\b0\.5\s*,\s*3000\b/s);
    // 顶/底拾取板 + top_face + 型腔/槽底面 + 盲孔底面 + 凸台顶面 + 特征型腔底面
    expect((src.match(/makeFacePlateHighlightMaterial\(/g) ?? []).length).toBeGreaterThanOrEqual(6);
    // 曾经 z-fight 的型腔底面 / 盲孔底面拾取板不再裸建无 polygonOffset 的 MeshBasicMaterial
    expect(src).not.toMatch(/const floorMat = new THREE\.MeshBasicMaterial\(/);
    expect(src).not.toMatch(/hbGeo,\s*new THREE\.MeshBasicMaterial\(/);
    expect(src).not.toMatch(/pGeo,\s*new THREE\.MeshBasicMaterial\(/);
  });
});

describe('buildFacePlateShape 对重叠 holes 的防御（v0.9.115 花乱三角回归）', () => {
  it('相互重叠的孔：保留首个，冲突孔跳过，剖分面积=板面积-已接受孔面积', () => {
    const part = partOf([
      feature({ id: 'h1', name: '孔1', type: 'hole', x: 20, y: 20, diameter: 16 }),
      feature({ id: 'h2', name: '孔2（重叠）', type: 'hole', x: 24, y: 20, diameter: 16 }),
      feature({ id: 'h3', name: '孔3', type: 'hole', x: 45, y: 20, diameter: 6 }),
    ]);
    const sw = 59, sh = 39;
    const built = buildFacePlateShape(part, sw, sh);
    expect(built.usedFeatureIds).toEqual(['h1', 'h3']);
    expect(built.skipped.map((s) => s.featureId)).toEqual(['h2']);
    expect(built.skipped[0].conflictWith).toBe('h1');

    // 冲突防御后应有合法面积：板面积 - 接受孔洞面积（误差 < 1%，来自 24 段圆弧采样）
    const acceptedArea = built.shape.holes.reduce((sum, hp) => {
      const pts = hp.getPoints(24).map((q): Point2 => [q.x, q.y]);
      return sum + polygonArea(pts);
    }, 0);
    const geo = makeFacePlateGeometry(part, sw, sh);
    const triArea = triangleAreaSum(geo);
    expect(triArea).toBeLessThanOrEqual(sw * sh);
    expect(Math.abs(triArea - (sw * sh - acceptedArea))).toBeLessThan(3);
  });

  it('孔嵌在型腔里（阶梯腔）→ 只挖型腔，内孔跳过（不会两个 holes 相互吞）', () => {
    const part = partOf([
      feature({ id: 'pk', name: '型腔', type: 'pocket', x: 30, y: 20, length: 24, width: 20, depth: 3, through: false }),
      feature({ id: 'hh', name: '腔底通孔', type: 'hole', x: 30, y: 20, diameter: 10, depth: 10 }),
    ], 60, 40, 10);
    const built = buildFacePlateShape(part, 59, 39);
    expect(built.usedFeatureIds).toEqual(['pk']);
    expect(built.skipped).toHaveLength(1);
    expect(built.skipped[0].featureId).toBe('hh');
    expect(built.skipped[0].conflictWith).toBe('pk');
    const geo = makeFacePlateGeometry(part, 59, 39);
    const tri = triangleAreaSum(geo);
    expect(Math.abs(tri - (59 * 39 - 24 * 20))).toBeLessThan(1);
  });

  it('长槽交叉 + 穿边槽：后冲突者跳过，穿边槽仍裁剪到板内', () => {
    const part = partOf([
      feature({ id: 'sx', name: 'X向贯通槽', type: 'slot', x: 30, y: 12, length: 60, width: 8, depth: 4, span_axis: 'x',
        polygon_points: [[60, 8], [60, 16], [0, 16], [0, 8]] }),
      feature({ id: 'sy', name: 'Y向槽（与X槽交叉）', type: 'slot', x: 20, y: 20, length: 8, width: 30, depth: 4 }),
      feature({ id: 'cy', name: '穿边圆孔', type: 'hole', x: 1, y: 30, diameter: 10 }),
    ]);
    const built = buildFacePlateShape(part, 59, 39);
    expect(built.usedFeatureIds).toContain('sx');
    expect(built.skipped.map((s) => s.featureId)).toContain('sy');
    expect(built.usedFeatureIds).toContain('cy');
    // 裁剪后的孔必须完全落在板内
    for (const hp of built.shape.holes) {
      for (const q of hp.getPoints(24)) {
        expect(Math.abs(q.x)).toBeLessThanOrEqual(29.5 + 1e-6);
        expect(Math.abs(q.y)).toBeLessThanOrEqual(19.5 + 1e-6);
      }
    }
  });

  it('没有冲突时全部正常挖洞（不能误杀合法几何）', () => {
    const part = partOf([
      feature({ id: 'h1', type: 'hole', x: 15, y: 20, diameter: 8 }),
      feature({ id: 'h2', type: 'hole', x: 45, y: 20, diameter: 8 }),
    ]);
    const built = buildFacePlateShape(part, 59, 39);
    expect(built.skipped).toHaveLength(0);
    expect(built.usedFeatureIds).toEqual(['h1', 'h2']);
  });

  it('throughOnly=true 只挖通孔/到厚度的孔', () => {
    const part = partOf([
      feature({ id: 'th', type: 'hole', x: 15, y: 20, diameter: 8, depth: 10, through: true }),
      feature({ id: 'bl', type: 'hole', x: 45, y: 20, diameter: 8, depth: 3, through: false }),
    ], 60, 40, 10);
    expect(buildFacePlateShape(part, 59, 39, true).usedFeatureIds).toEqual(['th']);
    expect(buildFacePlateShape(part, 59, 39, false).usedFeatureIds).toEqual(['th', 'bl']);
  });
});
describe('真实 600×200×20 花乱状态回归（42 特征：22 新 + 20 旧重叠）', () => {
  it('冲突 holes 防御后：33 个洞被接受、8 个跳过，三角剖分面积闭合且无三角穿洞', () => {
    const sw = 599, sh = 199;
    const built = buildFacePlateShape(MESSY20_PART, sw, sh);
    expect(built.usedFeatureIds).toHaveLength(33);
    expect(built.skipped).toHaveLength(8);
    expect(built.skipped.map((s) => s.featureId).sort()).toEqual([
      'f_op10_1', 'f_op12_4', 'f_op12_6', 'f_op13_1', 'f_op16_aslot_1', 'f_op17_aslot_1', 'f_op7_1', 'f_op9_1',
    ]);

    const acceptedArea = built.shape.holes.reduce((sum, hp) => {
      return sum + polygonArea(hp.getPoints(24).map((q): Point2 => [q.x, q.y]));
    }, 0);
    const geo = makeFacePlateGeometry(MESSY20_PART, sw, sh);
    const triArea = triangleAreaSum(geo);
    expect(triArea).toBeLessThanOrEqual(sw * sh);
    expect(Math.abs(triArea - (sw * sh - acceptedArea))).toBeLessThan(1);

    // 三角片质心不能落在已接受 hole 里（earcut 在重叠 holes 时会产生这种跨洞大三角）
    const pos = geo.getAttribute('position');
    const idx = geo.getIndex();
    const holes = built.shape.holes.map((hp) => hp.getPoints(24).map((q): Point2 => [q.x, q.y]));
    const triCount = idx ? idx.count / 3 : pos.count / 3;
    let bad = 0;
    let maxTri = 0;
    for (let t = 0; t < triCount; t++) {
      const ia = idx ? idx.getX(3 * t) : 3 * t;
      const ib = idx ? idx.getX(3 * t + 1) : 3 * t + 1;
      const ic = idx ? idx.getX(3 * t + 2) : 3 * t + 2;
      const ax = pos.getX(ia), ay = pos.getY(ia);
      const bx = pos.getX(ib), by = pos.getY(ib);
      const cx = pos.getX(ic), cy = pos.getY(ic);
      const area = Math.abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2;
      maxTri = Math.max(maxTri, area);
      const gx = (ax + bx + cx) / 3, gy = (ay + by + cy) / 3;
      // 忽略 earcut 在圆弧边界附近吐出的零面积退化三角形（无面积、无害）
      if (area > 0.01 && holes.some((h) => pointInPoly([gx, gy], h))) bad += 1;
    }
    expect(bad).toBe(0);
    expect(maxTri).toBeLessThan(10000); // 修复前最大三角 38384（1/3 块板）
  });
});
describe('顶面高亮 z-fight 白线回归（polygonOffset）', () => {
  it('高亮材质带负 polygonOffset、不写深度、双面', () => {
    const mat = makeFacePlateHighlightMaterial({ color: '#2563eb', opacity: 0.32 });
    expect(mat.transparent).toBe(true);
    expect(mat.depthWrite).toBe(false);
    expect(mat.side).toBe(THREE.DoubleSide);
    expect(mat.polygonOffset).toBe(true);
    expect(mat.polygonOffsetFactor).toBeLessThan(0);
    expect(mat.polygonOffsetUnits).toBeLessThan(0);
    expect(FACE_PLATE_POLYGON_OFFSET.polygonOffset).toBe(true);
    mat.dispose();
  });

  it('圆形工件的顶/底面拾取板生成圆形外轮廓（不出现矩形四角）', () => {
    const disc = {
      ...MESSY20_PART,
      part_shape: 'circular' as const,
      length_x: 100,
      width_y: 100,
      thickness_z: 20,
      features: [],
    };
    const geo = makeFacePlateGeometry(disc, 100, 100);
    const pos = geo.getAttribute('position');
    let maxR = 0;
    for (let i = 0; i < pos.count; i++) {
      maxR = Math.max(maxR, Math.hypot(pos.getX(i), pos.getY(i)));
    }
    // 半径严格 <= 50（若误用矩形则四角半径约为 70.71）
    expect(maxR).toBeLessThanOrEqual(50.01);
    expect(maxR).toBeGreaterThan(49.5);
  });

  it('L 形工件的顶/底面拾取板贴合 L 轮廓（右上缺口处无三角面）', () => {
    const lpart = {
      ...MESSY20_PART,
      part_shape: 'l_shaped' as const,
      length_x: 100,
      width_y: 100,
      thickness_z: 20,
      features: [],
    };
    const geo = makeFacePlateGeometry(lpart, 100, 100);
    const area = triangleAreaSum(geo);
    // 100×100 去掉右上 45×45 缺口，真实面积 = 10000 - 2025 = 7975
    expect(Math.abs(area - 7975)).toBeLessThan(10);
  });

  it('hover/selected 切换颜色与透明度后 polygonOffset 仍在（白线不会回来）', () => {
    const mat = makeFacePlateHighlightMaterial({ color: '#93c5fd', opacity: 0.01 });
    mat.color.set('#f59e0b'); // 悬停染琥珀色
    mat.opacity = 0.22; // 悬停提亮
    expect(mat.polygonOffset).toBe(true);
    expect(mat.polygonOffsetFactor).toBeLessThan(0);
    mat.color.set('#2563eb'); // 选中蓝色
    mat.opacity = 0.32;
    expect(mat.polygonOffset).toBe(true);
    expect(mat.polygonOffsetUnits).toBeLessThan(0);
    mat.dispose();
  });
});
