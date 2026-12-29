import { circlePolygonPoints } from './arcSampling';
import { clipPolygonToRect } from './clipPolygon';
import { extendClippedPolygon, getBoundaryClearance } from './clippedBoundary';
import { filletPolygonCorners } from './polygonFillet';
import {
  arcToClosedPolygon,
  findClosedLoopPolygon,
  rectToPolygonPoints,
  sampleArcPoints,
} from './sketchGeometry';
import type {
  FeatureItem,
  PartModel,
  SketchEntity,
  SketchPlaneContext,
  ToolItem,
} from '../types/cnc';

const round1 = (v: number) => Math.round(v * 10) / 10;
const round2 = (v: number) => Math.round(v * 100) / 100;

export interface SketchCutFeatureParams {
  ent: SketchEntity;
  idxSuffix: string;
  part: PartModel;
  lx: number;
  ly: number;
  sketches: SketchEntity[];
  sketchPlane?: SketchPlaneContext | null;
  extrudeDepth: number;
  extrudeThrough: boolean;
  extrudeCornerR: number;
  arcExtrudeMode: 'slot' | 'chord';
  arcSlotWidth: number;
}

export interface SketchBossFeatureParams {
  ent: SketchEntity;
  idxSuffix: string;
  lx: number;
  ly: number;
  sketches: SketchEntity[];
  extrudeBossHeight: number;
  arcExtrudeMode: 'slot' | 'chord';
  arcSlotWidth: number;
}

/** 闭合草图轮廓 → 顶点列表（圆/矩形/多边形；供放样等使用）。 */
export function closedEntityPoints(ent: SketchEntity): number[][] | null {
  if (ent.kind === 'polygon' && ent.points && ent.points.length >= 3) {
    return ent.points.map((q) => [q[0], q[1]]);
  }
  if (ent.kind === 'rect' && ent.cx != null && ent.cy != null && ent.width && ent.height) {
    return rectToPolygonPoints(ent.cx, ent.cy, ent.width, ent.height);
  }
  if (ent.kind === 'circle' && ent.cx != null && ent.cy != null && ent.diameter) {
    return circlePolygonPoints(ent.cx, ent.cy, ent.diameter / 2);
  }
  return null;
}

/** 将单个 2D 草图图元转换为拉伸切除 3D 特征（孔/型腔/槽/圆弧槽）。 */
export function buildCutFeatureForEntity({
  ent,
  idxSuffix,
  part,
  lx,
  ly,
  sketches,
  sketchPlane,
  extrudeDepth,
  extrudeThrough,
  extrudeCornerR,
  arcExtrudeMode,
  arcSlotWidth,
}: SketchCutFeatureParams): FeatureItem | null {
  if (ent.kind === 'centerline') return null;
  const fid = `f_sk_cut_${Date.now().toString().slice(-5)}_${idxSuffix}`;
  const planeDrop = sketchPlane && sketchPlane.zOffset < 0 ? Math.abs(sketchPlane.zOffset) : 0;
  const planeNote = sketchPlane ? `（基于${sketchPlane.label}向下掏空 ${round1(extrudeDepth)}mm）` : '';

  if (ent.kind === 'circle' && ent.diameter) {
    const dep = extrudeThrough
      ? part.thickness_z
      : Math.min(part.thickness_z, Math.max(0.5, planeDrop + extrudeDepth));
    const d = ent.diameter;
    return {
      id: fid,
      name: `草图${extrudeThrough ? '通孔' : '盲孔'} Ø${round1(d)}×${round1(dep)}`,
      type: 'hole',
      x: round2(ent.cx ?? lx / 2),
      y: round2(ent.cy ?? ly / 2),
      diameter: round2(d),
      depth: round2(dep),
      through: extrudeThrough || dep >= part.thickness_z - 0.2,
      corner_radius: 0,
      hole_strategy: d > 12 ? 'helical_bore' : 'auto',
      wall_finish_allowance: 0.15,
      floor_finish_allowance: 0.1,
      chamfer: 0,
      enabled: true,
      notes: `由 2D 草图拉伸切除生成${planeNote}`,
    };
  }
  if (ent.kind === 'rect' && ent.width && ent.height) {
    const dep = Math.min(part.thickness_z, Math.max(0.5, planeDrop + extrudeDepth));
    const rC = Math.max(0, ent.corner_radius || extrudeCornerR);
    return {
      id: fid,
      name: `草图型腔 ${round1(ent.width)}×${round1(ent.height)} 深${round1(dep)}`,
      type: 'pocket',
      x: round2(ent.cx ?? lx / 2),
      y: round2(ent.cy ?? ly / 2),
      length: round2(ent.width),
      width: round2(ent.height),
      depth: round2(dep),
      through: dep >= part.thickness_z - 0.2,
      corner_radius: round2(rC),
      hole_strategy: 'auto',
      anti_witness_mark: true,
      wall_finish_allowance: 0.15,
      floor_finish_allowance: 0.1,
      chamfer: 0,
      enabled: true,
      notes: `由 2D 矩形草图拉伸切除生成${planeNote}`,
    };
  }
  if (ent.kind === 'slot' && ent.width && ent.height) {
    const dep = Math.min(part.thickness_z, Math.max(0.5, planeDrop + extrudeDepth));
    const sl = Math.max(ent.width, ent.height);
    const sw = Math.min(ent.width, ent.height);
    return {
      id: fid,
      name: `草图直槽 ${round1(sl)}×${round1(sw)} 深${round1(dep)}`,
      type: 'slot',
      x: round2(ent.cx ?? lx / 2),
      y: round2(ent.cy ?? ly / 2),
      length: round2(sl),
      width: round2(sw),
      depth: round2(dep),
      through: dep >= part.thickness_z - 0.2,
      corner_radius: round2(sw / 2),
      hole_strategy: 'auto',
      slot_strategy: 'auto',
      anti_witness_mark: true,
      wall_finish_allowance: 0.15,
      floor_finish_allowance: 0.1,
      chamfer: 0,
      enabled: true,
      notes: `由 2D 槽口草图拉伸切除生成${planeNote}`,
    };
  }
  if (ent.kind === 'polygon' && ent.points && ent.points.length >= 3) {
    const xs = ent.points.map((p) => p[0]);
    const ys = ent.points.map((p) => p[1]);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    const dep = Math.min(part.thickness_z, Math.max(0.5, planeDrop + extrudeDepth));
    const polyR = Math.max(0, extrudeCornerR);
    const polyPts =
      polyR > 0.05
        ? filletPolygonCorners(
            ent.points.map((pt) => [pt[0], pt[1]] as [number, number]),
            polyR,
          )
        : ent.points;
    return {
      id: fid,
      name: `草图多边形型腔 深${round1(dep)}`,
      type: 'pocket',
      x: round2((minX + maxX) / 2),
      y: round2((minY + maxY) / 2),
      length: round2(Math.max(4, maxX - minX)),
      width: round2(Math.max(4, maxY - minY)),
      depth: round2(dep),
      through: dep >= part.thickness_z - 0.2,
      corner_radius: round2(polyR),
      hole_strategy: 'auto',
      anti_witness_mark: true,
      wall_finish_allowance: 0.15,
      floor_finish_allowance: 0.1,
      chamfer: 0,
      polygon_points: polyPts,
      enabled: true,
      notes: `由 2D 多边形草图拉伸切除生成${planeNote}`,
    };
  }
  if (ent.kind === 'arc' || ent.kind === 'line') {
    const loop = findClosedLoopPolygon([ent.id], sketches);
    const pts = loop?.points ?? (ent.kind === 'arc' ? arcToClosedPolygon(ent, arcExtrudeMode, arcSlotWidth) : null);
    if (pts && pts.length >= 3) {
      const dep = Math.min(part.thickness_z, Math.max(0.5, planeDrop + extrudeDepth));
      const xs = pts.map((p) => p[0]);
      const ys = pts.map((p) => p[1]);
      const minX = Math.min(...xs);
      const maxX = Math.max(...xs);
      const minY = Math.min(...ys);
      const maxY = Math.max(...ys);
      const isArcSlot = !loop && ent.kind === 'arc' && arcExtrudeMode === 'slot';
      const centerStroke = isArcSlot
        ? [sampleArcPoints(ent, 56).map(([px, py]) => [px, py, 0])]
        : [];
      const label = loop
        ? `线弧闭合槽 深${round1(dep)}`
        : isArcSlot
          ? `圆弧槽 宽${round1(arcSlotWidth)}×深${round1(dep)}`
          : `弓形槽 深${round1(dep)}`;
      return {
        id: fid,
        name: label,
        type: isArcSlot ? 'slot' : 'pocket',
        x: round2((minX + maxX) / 2),
        y: round2((minY + maxY) / 2),
        length: round2(Math.max(4, maxX - minX)),
        width: isArcSlot ? round2(arcSlotWidth) : round2(Math.max(4, maxY - minY)),
        depth: round2(dep),
        through: dep >= part.thickness_z - 0.2,
        corner_radius: isArcSlot ? round2(arcSlotWidth / 2) : 0,
        hole_strategy: 'auto',
        slot_strategy: isArcSlot ? 'auto' : undefined,
        anti_witness_mark: true,
        wall_finish_allowance: 0.15,
        floor_finish_allowance: 0.1,
        chamfer: 0,
        polygon_points: pts,
        engrave_strokes: centerStroke,
        enabled: true,
        notes: `由 2D 圆弧/线弧草图拉伸切除生成${planeNote}`,
      };
    }
  }
  return null;
}

/** 草图轮廓超出本面边界 → 用矩形裁剪保留边界内部分（边界外仅延伸一个刀半径清角）。 */
export function clipCutFeatureToFace(
  f: FeatureItem,
  lx: number,
  ly: number,
  isSidePlane: boolean,
  tools: ToolItem[],
): FeatureItem {
  if (isSidePlane) return f;
  let pts: Array<[number, number]> | null = null;
  if (f.polygon_points && f.polygon_points.length >= 3) {
    pts = f.polygon_points.map((p) => [p[0], p[1]] as [number, number]);
  } else if (f.type === 'hole' && f.diameter) {
    pts = circlePolygonPoints(f.x, f.y, f.diameter / 2);
  } else if (f.length && f.width) {
    pts = rectToPolygonPoints(f.x, f.y, f.length, f.width).map((p) => [p[0], p[1]] as [number, number]);
  }
  if (!pts || pts.length < 3) return f;
  const EPS = 0.01;
  const outside = pts.some(([x, y]) => x < -EPS || x > lx + EPS || y < -EPS || y > ly + EPS);
  if (!outside) return f;
  const clipped = clipPolygonToRect(pts, 0, 0, lx, ly);
  if (clipped.length < 3) return f;
  let area2 = 0;
  for (let i = 0; i < clipped.length; i++) {
    const a = clipped[i];
    const b = clipped[(i + 1) % clipped.length];
    area2 += a[0] * b[1] - b[0] * a[1];
  }
  if (Math.abs(area2) / 2 < 0.05) return f;
  const ext = getBoundaryClearance(tools);
  const padPts = extendClippedPolygon(pts, lx, ly, ext);
  const outPts = padPts.length >= 3 ? padPts : pts;
  const xs = outPts.map((p) => p[0]);
  const ys = outPts.map((p) => p[1]);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const minY = Math.min(...ys);
  const maxY = Math.max(...ys);
  return {
    ...f,
    name: `${f.name}（超边裁剪）`,
    type: 'pocket',
    x: round2((minX + maxX) / 2),
    y: round2((minY + maxY) / 2),
    length: round2(Math.max(0.5, maxX - minX)),
    width: round2(Math.max(0.5, maxY - minY)),
    corner_radius: 0,
    polygon_points: outPts.map(([px, py]) => [round2(px), round2(py)]),
    sketch_clipped: true,
    notes: `${f.notes || ''}（轮廓超出本面边界：边界外仅延伸 ${ext.toFixed(1)}mm 用于清角，3D 由 CSG 裁剪）`,
  };
}

/** 将单个 2D 草图图元转换为向上拉伸凸台 3D 特征。 */
export function buildBossFeatureForEntity({
  ent,
  idxSuffix,
  lx,
  ly,
  sketches,
  extrudeBossHeight,
  arcExtrudeMode,
  arcSlotWidth,
}: SketchBossFeatureParams): FeatureItem | null {
  if (ent.kind === 'centerline') return null;
  const fid = `f_sk_boss_${Date.now().toString().slice(-5)}_${idxSuffix}`;
  const h = Math.max(0.5, extrudeBossHeight);
  if (ent.kind === 'circle' && ent.diameter) {
    return {
      id: fid,
      name: `圆柱凸台 Ø${round1(ent.diameter)}×高${round1(h)}`,
      type: 'boss',
      boss_shape: 'circle',
      x: round2(ent.cx ?? lx / 2),
      y: round2(ent.cy ?? ly / 2),
      diameter: round2(ent.diameter),
      depth: round2(h),
      through: false,
      corner_radius: 0,
      hole_strategy: 'auto',
      wall_finish_allowance: 0.15,
      floor_finish_allowance: 0.1,
      chamfer: 0,
      enabled: true,
      notes: '由 2D 圆草图向上拉伸凸台',
    };
  }
  if ((ent.kind === 'rect' || ent.kind === 'slot') && ent.width && ent.height) {
    return {
      id: fid,
      name: `矩形凸台 ${round1(ent.width)}×${round1(ent.height)}×高${round1(h)}`,
      type: 'boss',
      boss_shape: 'rect',
      x: round2(ent.cx ?? lx / 2),
      y: round2(ent.cy ?? ly / 2),
      length: round2(ent.width),
      width: round2(ent.height),
      depth: round2(h),
      through: false,
      corner_radius: round2(ent.corner_radius ?? 0),
      hole_strategy: 'auto',
      wall_finish_allowance: 0.15,
      floor_finish_allowance: 0.1,
      chamfer: 0,
      enabled: true,
      notes: '由 2D 矩形草图向上拉伸凸台',
    };
  }
  if (ent.kind === 'polygon' && ent.points && ent.points.length >= 3) {
    const xs = ent.points.map((p) => p[0]);
    const ys = ent.points.map((p) => p[1]);
    return {
      id: fid,
      name: `异形凸台 高${round1(h)}`,
      type: 'boss',
      boss_shape: 'polygon',
      x: round2((Math.min(...xs) + Math.max(...xs)) / 2),
      y: round2((Math.min(...ys) + Math.max(...ys)) / 2),
      length: round2(Math.max(4, Math.max(...xs) - Math.min(...xs))),
      width: round2(Math.max(4, Math.max(...ys) - Math.min(...ys))),
      depth: round2(h),
      through: false,
      corner_radius: 0,
      hole_strategy: 'auto',
      wall_finish_allowance: 0.15,
      floor_finish_allowance: 0.1,
      chamfer: 0,
      polygon_points: ent.points,
      enabled: true,
      notes: '由 2D 多边形草图向上拉伸凸台',
    };
  }
  if (ent.kind === 'arc' || ent.kind === 'line') {
    const loop = findClosedLoopPolygon([ent.id], sketches);
    const pts = loop?.points ?? (ent.kind === 'arc' ? arcToClosedPolygon(ent, arcExtrudeMode, arcSlotWidth) : null);
    if (pts && pts.length >= 3) {
      const xs = pts.map((p) => p[0]);
      const ys = pts.map((p) => p[1]);
      const label = loop
        ? `线弧闭合凸台 高${round1(h)}`
        : arcExtrudeMode === 'slot'
          ? `圆弧凸筋 宽${round1(arcSlotWidth)}×高${round1(h)}`
          : `弓形凸台 高${round1(h)}`;
      return {
        id: fid,
        name: label,
        type: 'boss',
        boss_shape: 'polygon',
        x: round2((Math.min(...xs) + Math.max(...xs)) / 2),
        y: round2((Math.min(...ys) + Math.max(...ys)) / 2),
        length: round2(Math.max(4, Math.max(...xs) - Math.min(...xs))),
        width: round2(Math.max(4, Math.max(...ys) - Math.min(...ys))),
        depth: round2(h),
        through: false,
        corner_radius: 0,
        hole_strategy: 'auto',
        wall_finish_allowance: 0.15,
        floor_finish_allowance: 0.1,
        chamfer: 0,
        polygon_points: pts,
        enabled: true,
        notes: '由 2D 圆弧/线弧草图向上拉伸凸台',
      };
    }
  }
  return null;
}
