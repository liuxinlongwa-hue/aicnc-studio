import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { LineSegments2 } from 'three/examples/jsm/lines/LineSegments2.js';
import { LineSegmentsGeometry } from 'three/examples/jsm/lines/LineSegmentsGeometry.js';
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js';

// 刀路粗线材质登记表：窗口 resize 时要更新它们的 resolution（否则线宽会错）
const TP_FAT_LINE_MATS = new Set<LineMaterial>();
// 按工序分色的调色板
const TOOLPATH_OP_PALETTE = ['#2563eb', '#0891b2', '#16a34a', '#d97706', '#9333ea', '#dc2626', '#0284c7', '#4d7c0f', '#c026d3', '#0f766e'];
import { clipPolygonToRect } from '../utils/clipPolygon';
import { circlePolygonPoints } from '../utils/arcSampling';
import { viewportGridPlacement } from '../utils/viewportGrid';
import { buildCavityRimGeometry, cavityRimWorldBounds, clipCavityLinerContour, computeLinerCutDepths, currentTopSurfaceY, dedupeConsecutive } from '../utils/simCavityLiner';
import { Brush, Evaluator, SUBTRACTION, ADDITION } from 'three-bvh-csg';
import {
  Box,
  CheckSquare,
  Compass,
  Eye,
  Home,
  Maximize2,
  MousePointerClick,
  Pause,
  PencilRuler,
  Play,
  Plus,
  RotateCcw,
  Sparkles,
  Trash2,
} from 'lucide-react';
import type {
  FeatureItem,
  OriginMode,
  PartModel,
  PlanResponse,
  SelectedGeomRef,
  SketchPlaneContext,
  SolidKernelMesh,
  ToolItem,
  ToolpathSegment,
} from '../types/cnc';
import { RichTooltip } from './RichTooltip';
import { ContextMenu, type ContextMenuState } from './ContextMenu';
import { buildRealisticToolAssembly, disposeObject3D } from '../utils/tool3d';
import { StockSimulator, type DeviationAuditResult } from '../utils/materialRemoval';
import { reconcileThroughFeatures, type SimReconcileResult } from '../utils/simReconcile';
import { useSimProgress } from '../utils/simClock';
import { SimSpeedSelect } from './SimSpeedSelect';
import {
  appendSelectiveEdgeBevelMeshes,
  buildCircularTopShoulderGeometry,
  buildHoleTopEdgeCollarGeometry,
  buildRectUniformTopShoulderGeometry,
  resolvePartTopEdgeTreatments,
  smoothCreaseNormals,
} from '../utils/bevelGeometry';

function buildSideVolumeWorldGeo(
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
function buildTopClippedWorldGeo(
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

function applySideBooleansToBody(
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

export type ViewportMode = 'model' | 'toolpath' | 'simulate';
type PickFilterMode = 'auto' | 'face' | 'edge' | 'corner';

interface Viewport3DProps {
  part: PartModel;
  plan?: PlanResponse | null;
  tools?: ToolItem[];
  viewMode: ViewportMode;
  currentStep: number;
  selectedFeatureIds: string[];
  selectedGeomRefs?: SelectedGeomRef[];
  onToggleFeature: (featureId: string, multi: boolean) => void;
  onToggleGeomRef?: (ref: SelectedGeomRef, multi: boolean) => void;
  onClearSelection: () => void;
  onChangeOrigin: (mode: OriginMode) => void;
  onReplan?: () => void;
  toolpathSegments: ToolpathSegment[];
  simPlaying?: boolean;
  simSpeed?: number;
  onTogglePlay?: () => void;
  onResetSim?: () => void;
  onSeekSim?: (progress: number) => void;
  onChangeSimSpeed?: (speed: number) => void;
  highlightedOpFeatureId?: string | null;
  onOpenSketch?: () => void;
  onOpenSketchOnPlane?: (plane: SketchPlaneContext) => void;
  onOpenSketchOnFace?: (ref: SelectedGeomRef) => void;
  onStartBlankSketch?: () => void;
  onDeleteFeature?: (featureId: string) => void;
  onToggleEnableFeature?: (featureId: string) => void;
  onMoveFeature?: (featureId: string, x: number, y: number) => void;
  onDeleteStock?: () => void;
  onDeleteBody?: () => void;
  onRestoreStock?: () => void;
  onJumpToStock?: () => void;
  // 统一建模内核（OpenCASCADE B-Rep 三角化）—— 叠加显示用于核对
  kernelMesh?: SolidKernelMesh | null;
  // AI 操作特效：token 变化 → 「盖房子」生长动画 + AI 光标浮层
  aiFx?: { token: number; kind: 'build' | 'op' | 'clear' } | null;
}

type ViewDirection = 'iso' | 'top' | 'bottom' | 'front' | 'back' | 'left' | 'right';
type NavMode = 'fusion' | 'standard';
type ShadingMode = 'solid' | 'xray' | 'wireframe';

function getOriginOffset(part: PartModel): [number, number] {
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

function createPolygonPathCW(points: number[][], offsetX: number, offsetY: number): THREE.Path {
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

function clipPolygonToPartRect(points: number[][], lx: number, ly: number): number[][] {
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

function createPolygonShapeCCW(points: number[][], centerX: number, centerY: number): THREE.Shape {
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

function createRoundedRectPathCW(cx: number, cy: number, w: number, h: number, r: number): THREE.Path {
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

function createRoundedRectShape(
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

function getEffectiveCornerFillets(part: PartModel, fallbackOuterR: number): [number, number, number, number] {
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

function createPartOuterShape(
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

const SEG_KIND_LABELS: Record<string, string> = {
  rapid: 'G00 快速定位',
  plunge: 'G01 垂直下刀',
  cut: 'G01 切削进给',
  helix: 'G02/G03 螺旋切入',
  arc_cw: 'G02 顺时针圆弧',
  arc_ccw: 'G03 逆时针圆弧',
  engrave: 'G01 精密雕刻',
};

export const Viewport3D: React.FC<Viewport3DProps> = ({
  part,
  plan,
  tools = [],
  viewMode,
  currentStep,
  selectedFeatureIds,
  selectedGeomRefs = [],
  onToggleFeature,
  onToggleGeomRef,
  onClearSelection,
  onChangeOrigin,
  onReplan,
  toolpathSegments,
  simPlaying = false,
  simSpeed = 5,
  onTogglePlay,
  onResetSim,
  onSeekSim,
  onChangeSimSpeed,
  highlightedOpFeatureId,
  onOpenSketch,
  onOpenSketchOnPlane,
  onOpenSketchOnFace,
  onStartBlankSketch,
  onDeleteFeature,
  onToggleEnableFeature,
  onMoveFeature,
  onDeleteStock,
  onDeleteBody,
  onRestoreStock,
  onJumpToStock,
  kernelMesh = null,
  aiFx = null,
}) => {
  // 仿真进度走外部 store：只有本组件/Step4 订阅，播放时不再让整个 App 每帧重渲染
  const simProgress = useSimProgress();

  const mountRef = useRef<HTMLDivElement | null>(null);
  const sceneRef = useRef<THREE.Scene | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const partGroupRef = useRef<THREE.Group | null>(null);
  const simStockGroupRef = useRef<THREE.Group | null>(null);
  const stockSimRef = useRef<StockSimulator | null>(null);
  const stockMeshRef = useRef<THREE.Mesh | null>(null);
  const simHoleLinersRef = useRef<
    Array<{
      featureId: string;
      r: number;
      maxDepth: number;
      through: boolean;
      wallMesh: THREE.Mesh;
      rimMesh: THREE.Mesh;
      floorMesh: THREE.Mesh;
      edgeRing: THREE.LineLoop;
    }>
  >([]);
  const simCavityLinersRef = useRef<
    Array<{
      featureId: string;
      maxDepth: number;
      through: boolean;
      wallMesh: THREE.Mesh;
      edgeRing: THREE.LineLoop;
      rimMesh: THREE.Mesh;
    }>
  >([]);
  const toolpathGroupRef = useRef<THREE.Group | null>(null);
  const activeSegGroupRef = useRef<THREE.Group | null>(null);
  const warningGroupRef = useRef<THREE.Group | null>(null);
  const dragGuidesGroupRef = useRef<THREE.Group | null>(null);
  const toolMeshRef = useRef<THREE.Group | null>(null);
  // 仿真视图中是否存在有效 simCursor（看门狗用：只要 sim 在跑，tool 必须可见）
  const simCursorAliveRef = useRef(false);
  const toolSpinRef = useRef<THREE.Group | null>(null);
  const toolSpinDirRef = useRef<number>(-1); // -1 = M03 正转(俯视顺时针), +1 = M04 反转(俯视逆时针)
  const lastToolKeyRef = useRef<string>('');
  const lastFaceClickRef = useRef<{ id: string; t: number; x: number; y: number } | null>(null);
  const lastTpLimitRef = useRef<number>(-1);
  const lastSimPathModeRef = useRef<string>('');
  const needsRenderRef = useRef<boolean>(true);
  const gridRef = useRef<THREE.GridHelper | null>(null);
  const pickablesRef = useRef<THREE.Object3D[]>([]);
  const hoveredPickRef = useRef<THREE.Object3D | null>(null);
  const pickablesBaseRef = useRef<THREE.Object3D[]>([]);
  const pickablesOverlayRef = useRef<THREE.Object3D[]>([]);
  const overlayGroupRef = useRef<THREE.Group | null>(null);
  const draggableGroupsRef = useRef<Map<string, THREE.Group>>(new Map());
  const lastCenteredPartKeyRef = useRef<string>('');

  const cubeRef = useRef<HTMLDivElement | null>(null);
  const axisXRef = useRef<SVGLineElement | null>(null);
  const axisYRef = useRef<SVGLineElement | null>(null);
  const axisZRef = useRef<SVGLineElement | null>(null);
  const labelXRef = useRef<SVGTextElement | null>(null);
  const labelYRef = useRef<SVGTextElement | null>(null);
  const labelZRef = useRef<SVGTextElement | null>(null);

  const animRef = useRef<{
    active: boolean;
    startPos: THREE.Vector3;
    endPos: THREE.Vector3;
    startTarget: THREE.Vector3;
    endTarget: THREE.Vector3;
    t: number;
  } | null>(null);

  const [showStock, setShowStock] = useState(true);
  const [showConsumedSketches, setShowConsumedSketches] = useState(false);
  const [shadingMode, setShadingMode] = useState<ShadingMode>('solid');
  const [simPathMode, setSimPathMode] = useState<'tail' | 'remaining' | 'all' | 'hidden'>('tail');
  const [showRapidPaths, setShowRapidPaths] = useState(true);
  const [colorByOp, setColorByOp] = useState(false);
  const [hoverOpId, setHoverOpId] = useState<string | null>(null);
  const [simAuditMode, setSimAuditMode] = useState(false);
  const [simAuditResult, setSimAuditResult] = useState<DeviationAuditResult | null>(null);
  const [simReconcile, setSimReconcile] = useState<SimReconcileResult | null>(null);
  const [replanBusy, setReplanBusy] = useState(false);
  const [replanTimeout, setReplanTimeout] = useState(false);
  const [showKernelMesh, setShowKernelMesh] = useState(false);
  const [aiFxLabel, setAiFxLabel] = useState<string | null>(null);
  const aiFxTimerRef = useRef<number | null>(null);
  const buildAnimRef = useRef<{ t: number; kind: string } | null>(null);
  const [simToolCollision, setSimToolCollision] = useState<string | null>(null);
  const simToolCollisionRef = useRef<string | null>(null);
  const [multiSelectMode, setMultiSelectMode] = useState(false);
  const [pickFilter, setPickFilter] = useState<PickFilterMode>('auto');
  const [navMode, setNavMode] = useState<NavMode>('fusion');
  const [hoverInfo, setHoverInfo] = useState<{
    x: number;
    y: number;
    title: string;
    subtitle: string;
  } | null>(null);
  const [dragHud, setDragHud] = useState<{
    label: string;
    x: number;
    y: number;
    dLeft: number;
    dRight: number;
    dBottom: number;
    dTop: number;
    nearestText?: string;
    labels: Array<{ id: string; x: number; y: number; text: string; tone: 'edge' | 'peer' }>;
  } | null>(null);
  const [ctxMenu, setCtxMenu] = useState<ContextMenuState | null>(null);

  // 严格区分三种视图职责：建模就是建模（零刀具/零仿真），工艺看刀路总览，仿真专心看动态切削
  const isSimMode = viewMode === 'simulate';
  const showToolpaths = viewMode === 'toolpath' || isSimMode;
  const useDexelStock = isSimMode && toolpathSegments.length > 0 && part.has_body !== false;

  // 建立刀号 -> 完整实体刀具参数查找表
  const toolByNumber = useMemo(() => {
    const map = new Map<number, ToolItem>();
    for (const t of tools) {
      map.set(t.t_number, t);
    }
    if (plan) {
      for (const op of plan.operations) {
        if (op.tool_number > 0 && !map.has(op.tool_number)) {
          map.set(op.tool_number, {
            id: op.tool_id || `op_t_${op.tool_number}`,
            t_number: op.tool_number,
            name: op.tool_name,
            type:
              op.op_type === 'face_mill'
                ? 'face_mill'
                : op.op_type === 'peck_drill'
                  ? 'drill'
                  : op.op_type === 'engrave_text'
                    ? 'v_bit'
                    : op.op_type === 'engrave_image'
                      ? 'ball_mill'
                      : 'end_mill',
            diameter: op.tool_diameter || 6,
            flutes: 4,
            flute_length: 20,
            stickout: 30,
            material: '硬质合金',
            coating: 'AlTiN',
            suitable_for_steel: true,
            notes: '',
          });
        }
      }
    }
    return map;
  }, [tools, plan]);

  const stateRef = useRef({
    multiSelectMode,
    pickFilter,
    navMode,
    viewMode,
    simPlaying,
    part,
    onToggleFeature,
    onToggleGeomRef,
    onClearSelection,
    onChangeOrigin,
    onOpenSketch,
    onOpenSketchOnPlane,
    onOpenSketchOnFace,
    onStartBlankSketch,
    onDeleteFeature,
    onToggleEnableFeature,
    onMoveFeature,
    onDeleteStock,
    onDeleteBody,
    onRestoreStock,
    onJumpToStock,
  });
  stateRef.current = {
    multiSelectMode,
    pickFilter,
    navMode,
    viewMode,
    simPlaying,
    part,
    onToggleFeature,
    onToggleGeomRef,
    onClearSelection,
    onChangeOrigin,
    onOpenSketch,
    onOpenSketchOnPlane,
    onOpenSketchOnFace,
    onStartBlankSketch,
    onDeleteFeature,
    onToggleEnableFeature,
    onMoveFeature,
    onDeleteStock,
    onDeleteBody,
    onRestoreStock,
    onJumpToStock,
  };

  // 计算每条刀路段的真实物理耗时（基于三维行程长度 / 实际进给 F，彻底消除“快慢不均、一闪而过”）
  const segTimeline = useMemo(() => {
    const n = toolpathSegments.length;
    const cumTime = new Float64Array(n + 1);
    const opMap = new Map((plan?.operations ?? []).map((o) => [o.id, o]));
    let acc = 0;
    for (let i = 0; i < n; i++) {
      const s = toolpathSegments[i];
      const op = opMap.get(s.op_id);
      let dist = Math.hypot(s.x2 - s.x1, s.y2 - s.y1, s.z2 - s.z1);
      if ((s.kind === 'arc_cw' || s.kind === 'arc_ccw') && s.i != null && s.j != null) {
        const cx = s.x1 + s.i;
        const cy = s.y1 + s.j;
        const rad = Math.hypot(s.i, s.j);
        const a1 = Math.atan2(s.y1 - cy, s.x1 - cx);
        const a2 = Math.atan2(s.y2 - cy, s.x2 - cx);
        let sweep = a2 - a1;
        if (s.kind === 'arc_ccw') {
          if (sweep <= 0.0001) sweep += Math.PI * 2;
        } else {
          if (sweep >= -0.0001) sweep -= Math.PI * 2;
        }
        dist = Math.hypot(rad * Math.abs(sweep), s.z2 - s.z1);
      }
      const feedMmMin =
        s.kind === 'rapid'
          ? 2800
          : s.kind === 'plunge'
            ? Math.max(30, s.feed ?? op?.feed_z ?? 110)
            : Math.max(40, s.feed ?? op?.feed_xy ?? 240);
      const dtSec = Math.max(0.012, (dist / feedMmMin) * 60);
      acc += dtSec;
      cumTime[i + 1] = acc;
    }
    return { cumTime, totalSec: Math.max(0.1, acc), opMap };
  }, [toolpathSegments, plan]);

  // 根据连续进度 simProgress (0..1) 二分查找当前所在刀路段与段内精确插值点 (x, y, z)
  const simCursor = useMemo(() => {
    const n = toolpathSegments.length;
    if (n === 0) return null;
    const tTarget = Math.max(0, Math.min(1, simProgress)) * segTimeline.totalSec;
    const cum = segTimeline.cumTime;
    let lo = 0;
    let hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (cum[mid + 1] < tTarget) lo = mid + 1;
      else hi = mid;
    }
    const segIdx = lo;
    const seg = toolpathSegments[segIdx];
    const t0 = cum[segIdx];
    const t1 = cum[segIdx + 1];
    const frac = t1 > t0 ? Math.max(0, Math.min(1, (tTarget - t0) / (t1 - t0))) : 1;

    let x = seg.x1 + (seg.x2 - seg.x1) * frac;
    let y = seg.y1 + (seg.y2 - seg.y1) * frac;
    let z = seg.z1 + (seg.z2 - seg.z1) * frac;

    if ((seg.kind === 'arc_cw' || seg.kind === 'arc_ccw') && seg.i != null && seg.j != null) {
      const cx = seg.x1 + seg.i;
      const cy = seg.y1 + seg.j;
      const rad = Math.hypot(seg.i, seg.j);
      const a1 = Math.atan2(seg.y1 - cy, seg.x1 - cx);
      const a2 = Math.atan2(seg.y2 - cy, seg.x2 - cx);
      let sweep = a2 - a1;
      if (seg.kind === 'arc_ccw') {
        if (sweep <= 0.0001) sweep += Math.PI * 2;
      } else {
        if (sweep >= -0.0001) sweep -= Math.PI * 2;
      }
      const a = a1 + sweep * frac;
      x = cx + rad * Math.cos(a);
      y = cy + rad * Math.sin(a);
    }

    return { segIdx, frac, seg, x, y, z };
  }, [toolpathSegments, simProgress, segTimeline]);

  // 计算实时 CNC DRO 读数（仅在「仿真与体检」视图激活，建模/工艺视图绝不显示 DRO）
  const droState = useMemo(() => {
    if (!isSimMode || !simCursor) return null;
    const { seg, x, y, z } = simCursor;
    const op = segTimeline.opMap.get(seg.op_id);
    const activeTool =
      (op?.tool_id ? tools.find((t) => t.id === op.tool_id) : undefined) ??
      toolByNumber.get(seg.tool_number) ??
      null;
    const shortSpec = activeTool
      ? activeTool.type === 'v_bit'
        ? `${activeTool.v_angle_deg ?? 60}° V尖刀`
        : activeTool.type === 'ball_mill'
          ? `R${(activeTool.diameter / 2).toFixed(1)} 球刀`
          : activeTool.type === 'face_mill'
            ? `Ø${activeTool.diameter} 面铣盘`
            : activeTool.type === 'drill'
              ? `Ø${activeTool.diameter} 麻花钻`
              : `Ø${activeTool.diameter} 立铣刀`
      : op?.tool_diameter
        ? `Ø${op.tool_diameter}`
        : '';

    const roleSuffix =
      seg.pass_role === 'corner'
        ? ' · 拐角减速'
        : seg.pass_role === 'finish'
          ? ' · 全刃精修'
          : seg.pass_role === 'spring'
            ? ' · 弹簧光刀'
            : seg.pass_role === 'ramp'
              ? ' · 斜坡降速'
              : seg.pass_role === 'lead_in'
                ? ' · 圆弧切入'
                : '';

    return {
      x,
      y,
      z,
      kindLabel: `${SEG_KIND_LABELS[seg.kind] ?? 'G01 切削'}${roleSuffix}`,
      kind: seg.kind,
      tNum: op ? `T${String(op.tool_number).padStart(2, '0')}` : `T${String(seg.tool_number || 1).padStart(2, '0')}`,
      toolName: op?.tool_name ?? activeTool?.name ?? '',
      shortSpec,
      rpm: op?.rpm ?? 0,
      feed: seg.kind === 'rapid' ? 0 : (seg.feed ?? (seg.kind === 'plunge' ? (op?.feed_z ?? 0) : (op?.feed_xy ?? 0))),
      opName: op?.feature_name ?? '',
    };
  }, [isSimMode, simCursor, segTimeline, tools, toolByNumber]);

  const hasEngravePaths = useMemo(
    () => toolpathSegments.some((s) => s.kind === 'engrave'),
    [toolpathSegments],
  );

  const hasThreadHole = useMemo(
    () => (part.features ?? []).some((f) => f.enabled !== false && !!f.thread_spec),
    [part],
  );

  const animateToView = useCallback((dir: ViewDirection) => {
    const cam = cameraRef.current;
    const ctrl = controlsRef.current;
    if (!cam || !ctrl) return;

    const p = stateRef.current.part;
    const [ox, oy] = getOriginOffset(p);
    const bx = p.length_x / 2 - ox;
    const by = -p.thickness_z / 2;
    const bz = -(p.width_y / 2 - oy);
    const span = Math.max(p.length_x, p.width_y, 95);
    const dist = span * 1.95;

    const target = new THREE.Vector3(bx, by, bz);
    const endPos = new THREE.Vector3();

    switch (dir) {
      case 'top':
        endPos.set(bx, by + dist, bz + 0.05);
        break;
      case 'bottom':
        endPos.set(bx, by - dist, bz + 0.05);
        break;
      case 'front':
        endPos.set(bx, by + 0.05, bz + dist);
        break;
      case 'back':
        endPos.set(bx, by + 0.05, bz - dist);
        break;
      case 'right':
        endPos.set(bx + dist, by + 0.05, bz);
        break;
      case 'left':
        endPos.set(bx - dist, by + 0.05, bz);
        break;
      default:
        endPos.set(bx + span * 1.15, by + span * 1.1, bz + span * 1.3);
        break;
    }

    animRef.current = {
      active: true,
      startPos: cam.position.clone(),
      endPos,
      startTarget: ctrl.target.clone(),
      endTarget: target,
      t: 0,
    };
    needsRenderRef.current = true;
  }, []);

  // 初始化 Three.js 精密金属工作室渲染管线 + Fusion 360 手势
  useEffect(() => {
    const container = mountRef.current;
    if (!container) return;

    const scene = new THREE.Scene();
    sceneRef.current = scene;

    const camera = new THREE.PerspectiveCamera(
      34,
      container.clientWidth / Math.max(1, container.clientHeight),
      0.5,
      3000,
    );
    camera.position.set(145, 135, 165);
    cameraRef.current = camera;

    const renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      powerPreference: 'high-performance',
    });
    // 限制 DPR 上限 1.75：Retina/4K 屏清晰度几乎无损但 GPU 像素填充率省近 35%
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.75));
    renderer.setSize(container.clientWidth, container.clientHeight);
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.06;
    container.appendChild(renderer.domElement);

    // 真实物理环境反射贴图（PMREM + RoomEnvironment）：让 A3 钢 / 6061 铝呈现真实机加工金属光泽
    const pmrem = new THREE.PMREMGenerator(renderer);
    const envTex = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environment = envTex;

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.09;
    controls.screenSpacePanning = true;
    controls.rotateSpeed = 0.85;
    controls.panSpeed = 0.9;
    controls.zoomSpeed = 1.0;
    controls.enableZoom = false;
    controls.target.set(0, 0, 0);
    controls.addEventListener('change', () => {
      needsRenderRef.current = true;
    });
    controlsRef.current = controls;

    // 工业三点工作室照明
    const hemi = new THREE.HemisphereLight('#ffffff', '#94a3b8', 0.65);
    scene.add(hemi);

    const keyLight = new THREE.DirectionalLight('#ffffff', 1.25);
    keyLight.position.set(160, 250, 140);
    keyLight.castShadow = true;
    keyLight.shadow.mapSize.set(2048, 2048);
    keyLight.shadow.bias = -0.0005;
    keyLight.shadow.normalBias = 0.28;
    keyLight.shadow.camera.near = 20;
    keyLight.shadow.camera.far = 650;
    keyLight.shadow.camera.left = -180;
    keyLight.shadow.camera.right = 180;
    keyLight.shadow.camera.top = 180;
    keyLight.shadow.camera.bottom = -180;
    keyLight.shadow.camera.updateProjectionMatrix();
    scene.add(keyLight);

    const rimLight = new THREE.DirectionalLight('#cbd5e1', 0.5);
    rimLight.position.set(-150, 110, -130);
    scene.add(rimLight);

    // 精密工业工作台网格（主次线层次清晰）
    const grid = new THREE.GridHelper(320, 32, '#94a3b8', '#cbd5e1');
    grid.position.y = -28; // 占位；animate 每帧用 viewportGridPlacement() 贴到参照底面（空文档 = XY 基准面 y=0）
    const gridMats = Array.isArray(grid.material) ? grid.material : [grid.material];
    gridMats.forEach((m) => {
      m.transparent = true;
      m.opacity = 0.42;
    });
    scene.add(grid);
    gridRef.current = grid;

    const partGroup = new THREE.Group();
    scene.add(partGroup);
    partGroupRef.current = partGroup;

    // 选择高亮 / 拾取层独立分组（与主实体分开，只随选中状态重建）
    const overlayGroup = new THREE.Group();
    scene.add(overlayGroup);
    overlayGroupRef.current = overlayGroup;

    // 实时材料去除仿真实体容器（VERICUT 风格 Dexel 金属切削毛坯）
    const simStockGroup = new THREE.Group();
    scene.add(simStockGroup);
    simStockGroupRef.current = simStockGroup;

    const tpGroup = new THREE.Group();
    scene.add(tpGroup);
    toolpathGroupRef.current = tpGroup;

    // 当前正在走刀的段内实时双色动态线（刀尖走过一毫米，绿线跟长一毫米）
    const activeSegGroup = new THREE.Group();
    scene.add(activeSegGroup);
    activeSegGroupRef.current = activeSegGroup;

    const warningGroup = new THREE.Group();
    scene.add(warningGroup);
    warningGroupRef.current = warningGroup;

    // 拖动组件时的实时 3D 距离标尺与虚影容器
    const dragGuidesGroup = new THREE.Group();
    scene.add(dragGuidesGroup);
    dragGuidesGroupRef.current = dragGuidesGroup;

    // 1:1 参数化动态仿真刀具容器（按当前工序刀库真实参数实时重建外形）
    const toolGroup = new THREE.Group();
    toolGroup.visible = false;
    scene.add(toolGroup);
    toolMeshRef.current = toolGroup;

    const dom = renderer.domElement;

    const panCamera = (dxPx: number, dyPx: number) => {
      const offset = new THREE.Vector3().subVectors(camera.position, controls.target);
      const targetDist = offset.length() * Math.tan((camera.fov * Math.PI) / 360);
      const scale = (2 * targetDist) / Math.max(1, dom.clientHeight);
      const vX = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 0).multiplyScalar(-dxPx * scale);
      const vY = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 1).multiplyScalar(dyPx * scale);
      const panDelta = vX.add(vY);
      camera.position.add(panDelta);
      controls.target.add(panDelta);
    };

    const orbitCamera = (dxPx: number, dyPx: number) => {
      const offset = new THREE.Vector3().subVectors(camera.position, controls.target);
      const spherical = new THREE.Spherical().setFromVector3(offset);
      const rotSpeed = 0.0068;
      spherical.theta += dxPx * rotSpeed;
      spherical.phi += dyPx * rotSpeed;
      spherical.phi = Math.max(0.06, Math.min(Math.PI - 0.06, spherical.phi));
      offset.setFromSpherical(spherical);
      camera.position.copy(controls.target).add(offset);
      camera.lookAt(controls.target);
    };

    const zoomCamera = (factor: number) => {
      const offset = new THREE.Vector3().subVectors(camera.position, controls.target);
      const len = offset.length();
      const nextLen = Math.max(25, Math.min(1200, len * factor));
      offset.setLength(nextLen);
      camera.position.copy(controls.target).add(offset);
    };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      animRef.current = null;
      needsRenderRef.current = true;
      if (e.ctrlKey) {
        zoomCamera(Math.exp(e.deltaY * 0.01));
        return;
      }
      if (stateRef.current.navMode === 'fusion') {
        if (e.shiftKey) {
          orbitCamera(e.deltaX * 1.15, e.deltaY * 1.15);
          return;
        }
        const isLikelyMouseWheel =
          e.deltaMode === 1 || (Math.abs(e.deltaX) === 0 && Math.abs(e.deltaY) >= 80 && Number.isInteger(e.deltaY));
        if (isLikelyMouseWheel) {
          zoomCamera(e.deltaY > 0 ? 1.12 : 0.89);
        } else {
          panCamera(-e.deltaX * 0.9, -e.deltaY * 0.9);
        }
      } else {
        zoomCamera(Math.exp(e.deltaY * 0.0022));
      }
    };

    dom.addEventListener('wheel', onWheel, { passive: false });

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    const topFacePlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
    const planeHitPt = new THREE.Vector3();
    let downPos = { x: 0, y: 0 };
    let downBtn = 0;

    let activeDrag: {
      featureId: string;
      label: string;
      group: THREE.Group | null;
      origX: number;
      origY: number;
      curX: number;
      curY: number;
      startWorldX: number;
      startWorldZ: number;
      startClientX: number;
      startClientY: number;
      moved: boolean;
    } | null = null;

    const getFeatureHalfExtents = (f: FeatureItem): [number, number] => {
      if (f.type === 'hole') {
        const r = (f.diameter ?? 10) / 2;
        return [r, r];
      }
      if (f.type === 'boss') {
        const hw = (f.diameter ?? f.length ?? 20) / 2;
        const hh = (f.diameter ?? f.width ?? 20) / 2;
        return [hw, hh];
      }
      if (f.type === 'engrave_text') {
        const hw = (f.length ?? Math.max(12, (f.engrave_text?.length ?? 2) * (f.engrave_font_size ?? 10) * 0.9)) / 2;
        const hh = (f.width ?? f.engrave_font_size ?? 10) / 2;
        return [hw, hh];
      }
      return [(f.length ?? 20) / 2, (f.width ?? 12) / 2];
    };

    const clearDragGuides = () => {
      const g = dragGuidesGroupRef.current;
      if (!g) return;
      while (g.children.length > 0) {
        const old = g.children[0];
        disposeObject3D(old);
        g.remove(old);
      }
      needsRenderRef.current = true;
    };

    const projectWorldToContainer = (wx: number, wy: number, wz: number): [number, number] => {
      const v = new THREE.Vector3(wx, wy, wz).project(camera);
      const sx = ((v.x + 1) / 2) * container.clientWidth;
      const sy = ((-v.y + 1) / 2) * container.clientHeight;
      return [sx, sy];
    };

    const updateDragGuidesAndHud = (drag: NonNullable<typeof activeDrag>) => {
      const g = dragGuidesGroupRef.current;
      const p = stateRef.current.part;
      const feat = p.features.find((f) => f.id === drag.featureId);
      if (!g || !feat) return;
      clearDragGuides();

      const [ox, oy] = getOriginOffset(p);
      const toW = (cx: number, cy: number, cz = 0.45): [number, number, number] => [cx - ox, cz, -(cy - oy)];
      const [hw, hh] = getFeatureHalfExtents(feat);
      const nx = drag.curX;
      const ny = drag.curY;
      const xMin = nx - hw;
      const xMax = nx + hw;
      const yMin = ny - hh;
      const yMax = ny + hh;

      const dLeft = xMin;
      const dRight = p.length_x - xMax;
      const dBottom = yMin;
      const dTop = p.width_y - yMax;

      const edgeCoords: number[] = [];
      const peerCoords: number[] = [];
      const labels: Array<{ id: string; x: number; y: number; text: string; tone: 'edge' | 'peer' }> = [];

      const pushEdgeLine = (
        id: string,
        ax: number,
        ay: number,
        bx: number,
        by: number,
        prefix: string,
        val: number,
      ) => {
        const [wx1, wy1, wz1] = toW(ax, ay);
        const [wx2, wy2, wz2] = toW(bx, by);
        edgeCoords.push(wx1, wy1, wz1, wx2, wy2, wz2);
        // 端点短刻度线
        const isHoriz = Math.abs(ay - by) < 0.01;
        const tick = 1.6;
        if (isHoriz) {
          edgeCoords.push(wx1, wy1, wz1 - tick, wx1, wy1, wz1 + tick);
          edgeCoords.push(wx2, wy2, wz2 - tick, wx2, wy2, wz2 + tick);
        } else {
          edgeCoords.push(wx1 - tick, wy1, wz1, wx1 + tick, wy1, wz1);
          edgeCoords.push(wx2 - tick, wy2, wz2, wx2 + tick, wy2, wz2);
        }
        const [mx, my, mz] = toW((ax + bx) / 2, (ay + by) / 2, 0.7);
        const [sx, sy] = projectWorldToContainer(mx, my, mz);
        labels.push({ id, x: sx, y: sy, text: `${prefix} ${val.toFixed(1)}`, tone: 'edge' });
      };

      pushEdgeLine('left', 0, ny, Math.max(0, xMin), ny, '左', dLeft);
      pushEdgeLine('right', Math.min(p.length_x, xMax), ny, p.length_x, ny, '右', dRight);
      pushEdgeLine('bottom', nx, 0, nx, Math.max(0, yMin), '底', dBottom);
      pushEdgeLine('top', nx, Math.min(p.width_y, yMax), nx, p.width_y, '顶', dTop);

      // 计算距离最近的 1~2 个其他实体组件（孔 / 槽 / 型腔 / 雕刻 / 凸台，过滤全局飞面/轮廓/倒角）
      const peers = p.features
        .filter(
          (f) =>
            f.enabled &&
            f.id !== feat.id &&
            (f.type === 'hole' ||
              f.type === 'pocket' ||
              f.type === 'slot' ||
              f.type === 'boss' ||
              f.type === 'engrave_text' ||
              f.type === 'engrave_image'),
        )
        .map((other) => {
          const [ohw, ohh] = getFeatureHalfExtents(other);
          const centerDist = Math.hypot(nx - other.x, ny - other.y);
          let edgeGap: number;
          if (feat.type === 'hole' && other.type === 'hole') {
            edgeGap = centerDist - hw - ohw;
          } else {
            const gx = Math.max(0, Math.abs(nx - other.x) - (hw + ohw));
            const gy = Math.max(0, Math.abs(ny - other.y) - (hh + ohh));
            edgeGap = Math.hypot(gx, gy);
          }
          return { other, centerDist, edgeGap };
        })
        .sort((a, b) => a.edgeGap - b.edgeGap || a.centerDist - b.centerDist)
        .slice(0, 2);

      let nearestText: string | undefined;
      peers.forEach((peer, idx) => {
        const [wx1, wy1, wz1] = toW(nx, ny, 0.52);
        const [wx2, wy2, wz2] = toW(peer.other.x, peer.other.y, 0.52);
        peerCoords.push(wx1, wy1, wz1, wx2, wy2, wz2);
        const [mx, my, mz] = toW((nx + peer.other.x) / 2, (ny + peer.other.y) / 2, 0.8);
        const [sx, sy] = projectWorldToContainer(mx, my, mz);
        const shortName = peer.other.name.length > 8 ? `${peer.other.name.slice(0, 8)}…` : peer.other.name;
        const txt = `距${shortName} 净${peer.edgeGap.toFixed(1)} (中${peer.centerDist.toFixed(1)})`;
        if (idx === 0) nearestText = txt;
        labels.push({ id: `peer_${peer.other.id}`, x: sx, y: sy, text: txt, tone: 'peer' });
      });

      if (edgeCoords.length > 0) {
        const eg = new THREE.BufferGeometry();
        eg.setAttribute('position', new THREE.Float32BufferAttribute(edgeCoords, 3));
        g.add(new THREE.LineSegments(eg, new THREE.LineBasicMaterial({ color: '#f97316' })));
      }
      if (peerCoords.length > 0) {
        const pg = new THREE.BufferGeometry();
        pg.setAttribute('position', new THREE.Float32BufferAttribute(peerCoords, 3));
        g.add(new THREE.LineSegments(pg, new THREE.LineBasicMaterial({ color: '#06b6d4' })));
      }

      // 若拖动的是圆孔/型腔/槽（无独立分组），绘制实时亮蓝虚影轮廓跟随鼠标
      if (!drag.group) {
        const [gx, , gz] = toW(nx, ny, 0.42);
        if (feat.type === 'hole') {
          const pts: THREE.Vector3[] = [];
          for (let k = 0; k < 48; k++) {
            const a = (k / 48) * Math.PI * 2;
            pts.push(new THREE.Vector3(gx + Math.cos(a) * hw, 0.48, gz + Math.sin(a) * hw));
          }
          g.add(new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: '#2563eb' })));
          const disc = new THREE.Mesh(
            new THREE.CircleGeometry(hw, 48).rotateX(-Math.PI / 2),
            new THREE.MeshBasicMaterial({ color: '#3b82f6', transparent: true, opacity: 0.22, depthWrite: false }),
          );
          disc.position.set(gx, 0.42, gz);
          g.add(disc);
        } else {
          const pts = [
            new THREE.Vector3(gx - hw, 0.48, gz - hh),
            new THREE.Vector3(gx + hw, 0.48, gz - hh),
            new THREE.Vector3(gx + hw, 0.48, gz + hh),
            new THREE.Vector3(gx - hw, 0.48, gz + hh),
          ];
          g.add(new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: '#2563eb' })));
          const box = new THREE.Mesh(
            new THREE.PlaneGeometry(hw * 2, hh * 2).rotateX(-Math.PI / 2),
            new THREE.MeshBasicMaterial({ color: '#3b82f6', transparent: true, opacity: 0.2, depthWrite: false }),
          );
          box.position.set(gx, 0.42, gz);
          g.add(box);
        }
      }

      needsRenderRef.current = true;
      setDragHud({
        label: drag.label,
        x: nx,
        y: ny,
        dLeft,
        dRight,
        dBottom,
        dTop,
        nearestText,
        labels,
      });
    };

    const raycastTopPlane = (e: MouseEvent | PointerEvent): THREE.Vector3 | null => {
      const rect = dom.getBoundingClientRect();
      pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const hit = raycaster.ray.intersectPlane(topFacePlane, planeHitPt);
      return hit ? hit.clone() : null;
    };

    const getHit = (e: MouseEvent | PointerEvent) => {
      const rect = dom.getBoundingClientRect();
      pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const pf = stateRef.current.pickFilter;
      const candidates =
        pf === 'auto'
          ? pickablesRef.current
          : pickablesRef.current.filter((obj) => {
              const ud = obj.userData;
              if (ud?.originMode) return true;
              const gr = ud?.geomRef as SelectedGeomRef | undefined;
              // 选「边」过滤器时，同时放行 4 条竖直外棱边（corner_fl/fr/br/bl），方便直接选竖边倒 R 圆角
              if (pf === 'edge' && gr?.id && /^corner_(fl|fr|br|bl)$/.test(gr.id)) return true;
              return gr?.kind === pf;
            });
      const hits = raycaster.intersectObjects(candidates, false);
      if (hits.length === 0) return null;
      // 遮挡/距离优先：只有离最近命中 ≤0.8mm 的候选才有资格用 pickPriority 排先后
      // （顶面拾取板已经按孔/槽挖洞，点顶面不会再命中更远的孔内壁/型腔侧壁）
      hits.sort((a, b) => a.distance - b.distance);
      const _nearD = hits[0].distance;
      const _nearHits = hits.filter((h) => h.distance <= _nearD + 0.8);
      _nearHits.sort((a, b) => {
        const pa = (a.object.userData?.pickPriority as number) ?? 50;
        const pb = (b.object.userData?.pickPriority as number) ?? 50;
        if (pa !== pb) return pa - pb;
        return a.distance - b.distance;
      });
      return _nearHits[0];
    };

    // 从一次命中里解析出「哪个面」：双击该面 → 直接进入这个面的 2D 草图
    const getFaceRefFromHit = (hit: ReturnType<typeof getHit>): SelectedGeomRef | null => {
      if (!hit) return null;
      const ud = hit.object.userData;
      if (ud?.customModelFace && hit.point) {
        const p = stateRef.current.part;
        const [oxCur, oyCur] = getOriginOffset(p);
        const px = Number((hit.point.x + oxCur).toFixed(1));
        const py = Number((-hit.point.z + oyCur).toFixed(1));
        const pz = Number(hit.point.y.toFixed(1));
        const ny = hit.face?.normal ? Math.abs(hit.face.normal.y) : 1;
        const isHoriz = ny > 0.78;
        return {
          id: `custom_face_${Math.round(pz * 10)}_${isHoriz ? 'h' : `v_${Math.round(px)}_${Math.round(py)}`}`,
          kind: 'face',
          label: isHoriz ? `导入模型水平面 (Z=${pz}mm)` : `导入模型侧面 (${px}, ${py}, Z=${pz})`,
          position: [px, py, pz],
          normal: isHoriz ? [0, 0, 1] : [0, 1, 0],
          size_hint: isHoriz ? `高度 Z=${pz}mm · 可在此面建草图或飞面/打孔` : `侧壁位置 X${px} Y${py}`,
        };
      }
      const gr = ud?.geomRef as SelectedGeomRef | undefined;
      if (gr?.kind === 'face') return gr;
      return null;
    };

    const onMouseDownCapture = (e: PointerEvent) => {
      animRef.current = null;
      if (stateRef.current.navMode === 'fusion') {
        controls.mouseButtons.MIDDLE =
          e.button === 1 && e.shiftKey ? THREE.MOUSE.ROTATE : THREE.MOUSE.PAN;
      }
      // 建模/刀路视图下，左键直接按住雕刻文字/图片图层时拦截 OrbitControls，开启 3D 顶面直接拖动
      if (
        e.button === 0 &&
        !e.shiftKey &&
        !e.altKey &&
        !e.ctrlKey &&
        !e.metaKey &&
        stateRef.current.viewMode !== 'simulate' &&
        stateRef.current.onMoveFeature
      ) {
        const hit = getHit(e);
        const ud = hit?.object.userData;
        if (ud?.draggable && typeof ud.featureId === 'string') {
          const grp = draggableGroupsRef.current.get(ud.featureId) ?? null;
          const worldPt = raycastTopPlane(e);
          if (worldPt) {
            controls.enabled = false;
            activeDrag = {
              featureId: ud.featureId,
              label: (ud.dragLabel as string) || '组件',
              group: grp,
              origX: Number(ud.featureX ?? 0),
              origY: Number(ud.featureY ?? 0),
              curX: Number(ud.featureX ?? 0),
              curY: Number(ud.featureY ?? 0),
              startWorldX: worldPt.x,
              startWorldZ: worldPt.z,
              startClientX: e.clientX,
              startClientY: e.clientY,
              moved: false,
            };
            dom.style.cursor = 'grabbing';
            setHoverInfo(null);
          }
        }
      }
    };
    dom.addEventListener('pointerdown', onMouseDownCapture, true);

    const onKeyDown = (e: KeyboardEvent) => {
      if (
        document.activeElement?.tagName === 'INPUT' ||
        document.activeElement?.tagName === 'TEXTAREA' ||
        document.activeElement?.tagName === 'SELECT'
      ) {
        return;
      }
      if (!e.metaKey && !e.ctrlKey && !e.altKey && (e.key === 'f' || e.key === 'F')) {
        animateToView('iso');
      }
    };
    window.addEventListener('keydown', onKeyDown);

    const onPointerMove = (e: PointerEvent) => {
      if (activeDrag) {
        const distPx = Math.hypot(e.clientX - activeDrag.startClientX, e.clientY - activeDrag.startClientY);
        if (distPx >= 4) {
          activeDrag.moved = true;
        }
        if (activeDrag.moved) {
          const worldPt = raycastTopPlane(e);
          if (worldPt) {
            const p = stateRef.current.part;
            const step = e.shiftKey ? 0.1 : 0.5;
            const rawX = activeDrag.origX + (worldPt.x - activeDrag.startWorldX);
            const rawY = activeDrag.origY - (worldPt.z - activeDrag.startWorldZ);
            const clampedX = Math.max(0, Math.min(p.length_x, rawX));
            const clampedY = Math.max(0, Math.min(p.width_y, rawY));
            const nx = Math.round(clampedX / step) * step;
            const ny = Math.round(clampedY / step) * step;
            activeDrag.curX = Number(nx.toFixed(2));
            activeDrag.curY = Number(ny.toFixed(2));
            // 若有独立 3D 分组（雕刻），直接平移分组 60fps 零卡顿；同时刷新四边+邻近组件实时距离标尺
            if (activeDrag.group) {
              activeDrag.group.position.set(
                activeDrag.curX - activeDrag.origX,
                0,
                -(activeDrag.curY - activeDrag.origY),
              );
            }
            updateDragGuidesAndHud(activeDrag);
          }
        }
        dom.style.cursor = 'grabbing';
        return;
      }
      if (stateRef.current.viewMode === 'simulate' || e.buttons !== 0) {
        dom.style.cursor = 'default';
        setHoverInfo(null);
        return;
      }
      const hit = getHit(e);
      // 悬停高亮：鼠标停在任何可拾取对象（面/边/孔内壁/角点…）上时染成琥珀色 + 让原本几乎透明的拾取片显形
      const _hitObj = hit && hit.object.userData?.hoverTitle ? hit.object : null;
      if (hoveredPickRef.current !== _hitObj) {
        const _prev = hoveredPickRef.current;
        if (_prev) {
          const _pm = (_prev as THREE.Mesh).material as any;
          const _sv = (_prev.userData as any).__hovSaved;
          if (_pm && _sv) {
            if (_sv.c != null && _pm.color) _pm.color.setHex(_sv.c);
            if (_sv.o != null) _pm.opacity = _sv.o;
          }
        }
        if (_hitObj) {
          const _nm = (_hitObj as THREE.Mesh).material as any;
          if (_nm && _nm.color) {
            (_hitObj.userData as any).__hovSaved = { c: _nm.color.getHex(), o: _nm.opacity };
            _nm.color.set('#f59e0b');
            _nm.opacity = Math.max(_nm.opacity ?? 1, 0.22);
          }
        }
        hoveredPickRef.current = _hitObj;
        needsRenderRef.current = true;
      }
      if (hit && hit.object.userData?.hoverTitle) {
        dom.style.cursor = hit.object.userData?.draggable ? 'grab' : 'pointer';
        const rect = container.getBoundingClientRect();
        setHoverInfo({
          x: e.clientX - rect.left,
          y: e.clientY - rect.top,
          title: hit.object.userData.hoverTitle,
          subtitle: hit.object.userData.hoverSubtitle || '',
        });
      } else {
        dom.style.cursor = 'default';
        setHoverInfo(null);
      }
    };

    const onPointerDown = (e: PointerEvent) => {
      setCtxMenu(null);
      downPos = { x: e.clientX, y: e.clientY };
      downBtn = e.button;
    };

    const finishActiveDrag = (): boolean => {
      if (!activeDrag) return false;
      const finished = activeDrag;
      activeDrag = null;
      controls.enabled = true;
      clearDragGuides();
      setDragHud(null);
      dom.style.cursor = 'default';
      if (finished.moved) {
        stateRef.current.onMoveFeature?.(finished.featureId, finished.curX, finished.curY);
        return true;
      }
      if (finished.group) {
        finished.group.position.set(0, 0, 0);
        needsRenderRef.current = true;
      }
      return false;
    };

    const onWindowPointerUp = () => {
      if (activeDrag) {
        finishActiveDrag();
      }
    };
    window.addEventListener('pointerup', onWindowPointerUp);

    const onContextMenu = (e: MouseEvent) => {
      e.preventDefault();
    };

    const onPointerUp = (e: PointerEvent) => {
      if (activeDrag) {
        const consumedByDrag = finishActiveDrag();
        if (consumedByDrag) return;
      }
      // 仿真视图专注看切削，严禁误点弹出模型编辑面板
      if (stateRef.current.viewMode === 'simulate') return;
      const moved = Math.hypot(e.clientX - downPos.x, e.clientY - downPos.y);
      if (moved > 8) return;  // 5px 太严：触控板轻微抖动就被判「拖动」→ 点了没反应

      // 双击面 → 进入该面的 2D 草图（自己记时判定，避免第一次点击后选中状态/tooltip 干扰原生 dblclick）
      if (downBtn === 0 && !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey) {
        const faceRef = getFaceRefFromHit(getHit(e));
        if (faceRef) {
          const now = performance.now();
          const prev = lastFaceClickRef.current;
          if (
            prev &&
            prev.id === faceRef.id &&
            now - prev.t < 450 &&
            Math.hypot(e.clientX - prev.x, e.clientY - prev.y) < 8
          ) {
            lastFaceClickRef.current = null;
            if (stateRef.current.onOpenSketchOnFace) {
              e.preventDefault();
              e.stopPropagation();
              stateRef.current.onOpenSketchOnFace(faceRef);
              return;
            }
          }
          lastFaceClickRef.current = { id: faceRef.id, t: now, x: e.clientX, y: e.clientY };
        } else {
          lastFaceClickRef.current = null;
        }
      }

      // 短右键（未拖动旋转）弹出工业 CAD 上下文菜单
      if (downBtn === 2) {
        const sr = stateRef.current;
        const hit = getHit(e);
        const ud = hit?.object.userData;
        if (ud?.geomRef) {
          const gr = ud.geomRef as SelectedGeomRef;
          const planeCtx = ud.sketchPlane as SketchPlaneContext | undefined;
          const kindLabel = gr.kind === 'face' ? '面' : gr.kind === 'edge' ? '边' : '角';
          setCtxMenu({
            x: e.clientX,
            y: e.clientY,
            title: `${kindLabel}：${gr.label}`,
            items: [
              ...(gr.kind === 'face' && planeCtx && sr.onOpenSketchOnPlane
                ? [
                    {
                      id: 'sketch_on_face',
                      label: `在此面新建 2D 草图（画孔/掏空/凸台）`,
                      icon: <PencilRuler className="w-3.5 h-3.5 text-cyan-400" />,
                      onClick: () => sr.onOpenSketchOnPlane?.(planeCtx),
                    },
                  ]
                : []),
              {
                id: 'ai_geom_single',
                label: `选中此${kindLabel}让 AI 识别并修改`,
                icon: <Sparkles className="w-3.5 h-3.5 text-blue-400" />,
                onClick: () => sr.onToggleGeomRef?.(gr, false),
              },
              {
                id: 'ai_geom_multi',
                label: `加入多选（与其它面/边/角一起让 AI 改）`,
                icon: <CheckSquare className="w-3.5 h-3.5 text-emerald-400" />,
                onClick: () => sr.onToggleGeomRef?.(gr, true),
              },
              {
                id: 'fit_iso_geom',
                label: '居中适配视角',
                shortcut: 'F',
                icon: <Maximize2 className="w-3.5 h-3.5" />,
                dividerBefore: true,
                onClick: () => animateToView('iso'),
              },
            ],
          });
          return;
        }
        if (ud?.featureId) {
          const fid = ud.featureId as string;
          const featTitle = (ud.hoverTitle as string) || '加工特征';
          setCtxMenu({
            x: e.clientX,
            y: e.clientY,
            title: featTitle,
            items: [
              {
                id: 'ai_review',
                label: '选中并让 AI 审查 / 改尺寸',
                icon: <Sparkles className="w-3.5 h-3.5 text-blue-400" />,
                onClick: () => sr.onToggleFeature(fid, false),
              },
              ...(sr.onOpenSketch
                ? [
                    {
                      id: 'edit_sketch',
                      label: '进入 2D 草图画板编辑',
                      icon: <PencilRuler className="w-3.5 h-3.5" />,
                      onClick: () => sr.onOpenSketch?.(),
                    },
                  ]
                : []),
              ...(sr.onToggleEnableFeature
                ? [
                    {
                      id: 'toggle_en',
                      label: '抑制 / 启用此特征',
                      icon: <Eye className="w-3.5 h-3.5" />,
                      dividerBefore: true,
                      onClick: () => sr.onToggleEnableFeature?.(fid),
                    },
                  ]
                : []),
              ...(sr.onDeleteFeature
                ? [
                    {
                      id: 'del_feat',
                      label: '删除此特征',
                      danger: true,
                      icon: <Trash2 className="w-3.5 h-3.5" />,
                      onClick: () => sr.onDeleteFeature?.(fid),
                    },
                  ]
                : []),
            ],
          });
          return;
        }

        const hasStockNow = sr.part.has_stock !== false;
        setCtxMenu({
          x: e.clientX,
          y: e.clientY,
          title: '3D 视口与毛坯操作',
          items: [
            ...(sr.onOpenSketch
              ? [
                  {
                    id: 'open_sk',
                    label: '进入 2D 顶面草图绘制',
                    icon: <PencilRuler className="w-3.5 h-3.5 text-blue-400" />,
                    onClick: () => sr.onOpenSketch?.(),
                  },
                ]
              : []),
            ...(sr.onStartBlankSketch
              ? [
                  {
                    id: 'blank_sk',
                    label: '从空白草图重新起步',
                    icon: <Plus className="w-3.5 h-3.5" />,
                    onClick: () => sr.onStartBlankSketch?.(),
                  },
                ]
              : []),
            ...(sr.onJumpToStock
              ? [
                  {
                    id: 'edit_stock',
                    label: '编辑毛坯尺寸与余量',
                    icon: <Box className="w-3.5 h-3.5" />,
                    dividerBefore: true,
                    onClick: () => sr.onJumpToStock?.(),
                  },
                ]
              : []),
            ...(hasStockNow && sr.onDeleteStock
              ? [
                  {
                    id: 'del_stock',
                    label: '删除毛坯（移除毛坯包络与飞面）',
                    danger: true,
                    icon: <Trash2 className="w-3.5 h-3.5" />,
                    onClick: () => sr.onDeleteStock?.(),
                  },
                ]
              : !hasStockNow && sr.onRestoreStock
                ? [
                    {
                      id: 'add_stock',
                      label: '重新创建毛坯（+4mm包络/1mm飞面）',
                      icon: <Plus className="w-3.5 h-3.5 text-emerald-400" />,
                      onClick: () => sr.onRestoreStock?.(),
                    },
                  ]
                : []),
            ...(sr.part.has_body !== false && sr.onDeleteBody
              ? [
                  {
                    id: 'del_body',
                    label: '删除零件实体（彻底清空坐标系）',
                    danger: true,
                    icon: <Trash2 className="w-3.5 h-3.5" />,
                    onClick: () => sr.onDeleteBody?.(),
                  },
                ]
              : []),
            {
              id: 'fit_iso',
              label: '居中适配视角',
              shortcut: 'F',
              icon: <Maximize2 className="w-3.5 h-3.5" />,
              dividerBefore: true,
              onClick: () => animateToView('iso'),
            },
            {
              id: 'view_top',
              label: '切换正顶视图',
              onClick: () => animateToView('top'),
            },
          ],
        });
        return;
      }

      if (downBtn !== 0) return;
      const hit = getHit(e);
      if (!hit) {
        if (!e.shiftKey && !stateRef.current.multiSelectMode) {
          stateRef.current.onClearSelection();
        }
        return;
      }
      const ud = hit.object.userData;
      if (ud?.customModelFace && hit.point) {
        const p = stateRef.current.part;
        const [oxCur, oyCur] = getOriginOffset(p);
        const px = Number((hit.point.x + oxCur).toFixed(1));
        const py = Number((-hit.point.z + oyCur).toFixed(1));
        const pz = Number(hit.point.y.toFixed(1));
        const ny = hit.face?.normal ? Math.abs(hit.face.normal.y) : 1;
        const isHoriz = ny > 0.78;
        const customRef: SelectedGeomRef = {
          id: `custom_face_${Math.round(pz * 10)}_${isHoriz ? 'h' : `v_${Math.round(px)}_${Math.round(py)}`}`,
          kind: 'face',
          label: isHoriz ? `导入模型水平面 (Z=${pz}mm)` : `导入模型侧面 (${px}, ${py}, Z=${pz})`,
          position: [px, py, pz],
          normal: isHoriz ? [0, 0, 1] : [0, 1, 0],
          size_hint: isHoriz ? `高度 Z=${pz}mm · 可在此面建草图或飞面/打孔` : `侧壁位置 X${px} Y${py}`,
        };
        const isMulti = e.shiftKey || e.metaKey || e.ctrlKey || stateRef.current.multiSelectMode;
        stateRef.current.onToggleGeomRef?.(customRef, isMulti);
        return;
      }
      if (ud?.datumPlane && stateRef.current.onOpenSketchOnPlane) {
        stateRef.current.onOpenSketchOnPlane(ud.datumPlane as SketchPlaneContext);
        return;
      }
      if (ud?.originMode) {
        stateRef.current.onChangeOrigin(ud.originMode as OriginMode);
        return;
      }
      const isMulti = e.shiftKey || e.metaKey || e.ctrlKey || stateRef.current.multiSelectMode;
      if (ud?.geomRef && stateRef.current.onToggleGeomRef) {
        stateRef.current.onToggleGeomRef(ud.geomRef as SelectedGeomRef, isMulti);
        return;
      }
      if (ud?.featureId) {
        stateRef.current.onToggleFeature(ud.featureId as string, isMulti);
      }
    };

    const onPointerLeave = () => {
      const _prev = hoveredPickRef.current;
      if (_prev) {
        const _pm = (_prev as THREE.Mesh).material as any;
        const _sv = (_prev.userData as any).__hovSaved;
        if (_pm && _sv) {
          if (_sv.c != null && _pm.color) _pm.color.setHex(_sv.c);
          if (_sv.o != null) _pm.opacity = _sv.o;
        }
        hoveredPickRef.current = null;
        needsRenderRef.current = true;
      }
      setHoverInfo(null);
    };

    const onDblClick = (e: MouseEvent) => {
      if (e.button === 1) animateToView('iso');
    };

    dom.addEventListener('pointermove', onPointerMove);
    dom.addEventListener('pointerleave', onPointerLeave);
    dom.addEventListener('pointerdown', onPointerDown);
    dom.addEventListener('pointerup', onPointerUp);
    dom.addEventListener('contextmenu', onContextMenu);
    dom.addEventListener('auxclick', onDblClick);

    const ro = new ResizeObserver(() => {
      if (!container) return;
      const w = container.clientWidth;
      const h = Math.max(1, container.clientHeight);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
      TP_FAT_LINE_MATS.forEach((m) => m.resolution.set(w, h));
      needsRenderRef.current = true;
    });
    ro.observe(container);

    const viewMatrix = new THREE.Matrix4();
    const prevCamPos = camera.position.clone();
    const prevTarget = controls.target.clone();
    let rafId = 0;

    const animate = () => {
      rafId = requestAnimationFrame(animate);

      let dirty = needsRenderRef.current;

      if (animRef.current?.active) {
        const a = animRef.current;
        a.t = Math.min(1, a.t + 0.085);
        const ease = 1 - Math.pow(1 - a.t, 3);
        camera.position.lerpVectors(a.startPos, a.endPos, ease);
        controls.target.lerpVectors(a.startTarget, a.endTarget, ease);
        if (a.t >= 1) animRef.current = null;
        dirty = true;
      }

      if (buildAnimRef.current) {
        const ba = buildAnimRef.current;
        ba.t = Math.min(1, ba.t + 0.045);
        const be = 1 - Math.pow(1 - ba.t, 3);
        const pg = partGroupRef.current;
        if (pg) {
          pg.scale.y = Math.max(0.01, be);
          pg.position.y = -stateRef.current.part.thickness_z * (1 - be);
        }
        if (ba.t >= 1) {
          if (pg) {
            pg.scale.y = 1;
            pg.position.y = 0;
          }
          buildAnimRef.current = null;
        }
        dirty = true;
      }

      controls.update();

      if (
        prevCamPos.distanceToSquared(camera.position) > 1e-6 ||
        prevTarget.distanceToSquared(controls.target) > 1e-6
      ) {
        prevCamPos.copy(camera.position);
        prevTarget.copy(controls.target);
        dirty = true;
      }

      // 从毛坯底部往上看时隐藏地面网格：否则网格线会挡在底面与相机之间，看起来像“没有底”
      // 看门狗：仿真在跑（有 simCursor）时刀具必须可见 — 防止任何异常/重建把 toolMesh.visible 留在 false
      if (stateRef.current.viewMode === 'simulate' && simCursorAliveRef.current && toolMeshRef.current && !toolMeshRef.current.visible) {
        toolMeshRef.current.visible = true;
        dirty = true;
      }
      if (gridRef.current) {
        const gp = stateRef.current.part;
        // 工作台网格贴住参照底面：有实体 = 零件/毛坯底（以前固定 y=-28 → 薄板悬空看着像浮空）；
        // 空文档 / 清空后（has_body=false）= XY 基准面 y=0（不能沿用清空前的 thickness/stock 旧值）。
        const gridPlacement = viewportGridPlacement(gp, camera.position.y);
        const gy = gridPlacement.y;
        if (Math.abs(gridRef.current.position.y - gy) > 0.01) {
          gridRef.current.position.y = gy;
          dirty = true;
        }
        const wantGrid = gridPlacement.visible;
        if (gridRef.current.visible !== wantGrid) {
          gridRef.current.visible = wantGrid;
          dirty = true;
        }
      }

      // 仅在仿真模式且播放中旋转主轴刀具，静止与建模页零空转 GPU 开销
      if (toolGroup.visible && toolSpinRef.current && stateRef.current.viewMode === 'simulate' && stateRef.current.simPlaying) {
        toolSpinRef.current.rotation.y += 0.36 * toolSpinDirRef.current;
        dirty = true;
      }

      if (!dirty) return;
      needsRenderRef.current = false;

      viewMatrix.extractRotation(camera.matrixWorldInverse);
      if (cubeRef.current) {
        const e = viewMatrix.elements;
        const cssMatrix = [
          e[0], -e[1], e[2], 0,
          -e[4], e[5], -e[6], 0,
          e[8], -e[9], e[10], 0,
          0, 0, 0, 1,
        ];
        cubeRef.current.style.transform = `translateZ(-30px) matrix3d(${cssMatrix.join(',')})`;
      }

      const projectAxis = (
        vec: THREE.Vector3,
        lineEl: SVGLineElement | null,
        lblEl: SVGTextElement | null,
      ) => {
        if (!lineEl || !lblEl) return;
        const v = vec.clone().applyMatrix4(viewMatrix);
        const cx = 24;
        const cy = 24;
        const len = 16;
        lineEl.setAttribute('x2', (cx + v.x * len).toFixed(1));
        lineEl.setAttribute('y2', (cy - v.y * len).toFixed(1));
        lblEl.setAttribute('x', (cx + v.x * (len + 6)).toFixed(1));
        lblEl.setAttribute('y', (cy - v.y * (len + 6) + 3).toFixed(1));
      };
      projectAxis(new THREE.Vector3(1, 0, 0), axisXRef.current, labelXRef.current);
      projectAxis(new THREE.Vector3(0, 0, -1), axisYRef.current, labelYRef.current);
      projectAxis(new THREE.Vector3(0, 1, 0), axisZRef.current, labelZRef.current);

      renderer.render(scene, camera);
    };
    animate();

    return () => {
      cancelAnimationFrame(rafId);
      ro.disconnect();
      dom.removeEventListener('wheel', onWheel);
      dom.removeEventListener('pointerdown', onMouseDownCapture, true);
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('pointerup', onWindowPointerUp);
      dom.removeEventListener('pointermove', onPointerMove);
      dom.removeEventListener('pointerleave', onPointerLeave);
      dom.removeEventListener('pointerdown', onPointerDown);
      dom.removeEventListener('pointerup', onPointerUp);
      dom.removeEventListener('contextmenu', onContextMenu);
      dom.removeEventListener('auxclick', onDblClick);
      if (stockSimRef.current) {
        stockSimRef.current.dispose();
        stockSimRef.current = null;
      }
      controls.dispose();
      envTex.dispose();
      pmrem.dispose();
      renderer.dispose();
      container.removeChild(dom);
    };
  }, [animateToView]);

  useEffect(() => {
    const ctrl = controlsRef.current;
    if (!ctrl) return;
    if (navMode === 'fusion') {
      ctrl.mouseButtons = {
        LEFT: THREE.MOUSE.ROTATE,
        MIDDLE: THREE.MOUSE.PAN,
        RIGHT: THREE.MOUSE.ROTATE,
      };
    } else {
      ctrl.mouseButtons = {
        LEFT: THREE.MOUSE.ROTATE,
        MIDDLE: THREE.MOUSE.DOLLY,
        RIGHT: THREE.MOUSE.PAN,
      };
    }
  }, [navMode]);

  useEffect(() => {
    setHoverInfo(null);
  }, [part.id]);


  // 内核网格被清空（零件改了）→ 自动关掉叠加显示
  useEffect(() => {
    if (!kernelMesh) setShowKernelMesh(false);
  }, [kernelMesh]);


  // AI 操作特效：收到新的 aiFx token → 启动「盖房子」生长动画（partGroup 自下而上长出来）
  useEffect(() => {
    if (!aiFx?.token) return;
    buildAnimRef.current = { t: 0, kind: aiFx.kind };
    needsRenderRef.current = true;
    setAiFxLabel(
      aiFx.kind === 'build' ? '✨ AI 正在搭建模型…' : aiFx.kind === 'clear' ? '🧹 已清空实体与毛坯' : '⚡ AI 正在修改模型…',
    );
    if (aiFxTimerRef.current) window.clearTimeout(aiFxTimerRef.current);
    aiFxTimerRef.current = window.setTimeout(() => setAiFxLabel(null), 2200);
  }, [aiFx?.token]);

  // 重建 3D 金属零件与可拾取特征（含雕刻预览）
  useEffect(() => {
    const group = partGroupRef.current;
    if (!group) return;

    // 彻底释放旧零件几何体与材质显存，防止多次编辑后 WebGL 内存增长
    while (group.children.length > 0) {
      const old = group.children[0];
      disposeObject3D(old);
      group.remove(old);
    }
    pickablesBaseRef.current = [];
    draggableGroupsRef.current.clear();
    needsRenderRef.current = true;

    const lx = part.length_x;
    const ly = part.width_y;
    const lz = part.thickness_z;
    const [ox, oy] = getOriginOffset(part);

    const toThree = (cx: number, cy: number, cz: number): [number, number, number] => [
      cx - ox,
      cz,
      -(cy - oy),
    ];

    const contourFeat = part.features.find((f) => f.type === 'contour');
    const outerR =
      (part.edge_fillet ?? 0) > 0.05
        ? Math.min(part.edge_fillet ?? 0, lx * 0.25, ly * 0.25)
        : (contourFeat?.corner_radius ?? 0);

    const [bx, , bz] = toThree(lx / 2, ly / 2, 0);
    const metalColor =
      part.material_id === 'a3_steel'
        ? '#9aa3b2'
        : part.material_id === 'steel_45'
          ? '#8792a3'
          : part.material_id === 'brass_h59'
            ? '#d4b464'
            : part.material_id === 'cast_iron'
              ? '#646b75'
              : part.material_id === 'al_6061' || part.material_id === 'al_7075'
                ? '#d6dee8'
                : part.material_id === 'ss_304'
                  ? '#c2cbd6'
                  : '#e8edf3';

    const bodyMat =
      shadingMode === 'wireframe'
        ? new THREE.MeshBasicMaterial({
            color: '#475569',
            wireframe: true,
            transparent: true,
            opacity: 0.42,
          })
        : new THREE.MeshStandardMaterial({
            color: metalColor,
            metalness: part.material_id === 'pom' ? 0.08 : 0.72,
            roughness: part.material_id === 'pom' ? 0.52 : 0.3,
            envMapIntensity: 1.15,
            side: shadingMode === 'xray' ? THREE.DoubleSide : THREE.FrontSide,
            transparent: shadingMode === 'xray',
            opacity: shadingMode === 'xray' ? 0.36 : 1.0,
            depthWrite: shadingMode !== 'xray',
          });

    if (part.has_body !== false && part.custom_mesh_positions && part.custom_mesh_positions.length >= 9) {
      const raw = part.custom_mesh_positions;
      const threeVerts = new Float32Array(raw.length);
      for (let i = 0; i < raw.length; i += 3) {
        threeVerts[i] = raw[i] - ox;
        threeVerts[i + 1] = raw[i + 2];
        threeVerts[i + 2] = -(raw[i + 1] - oy);
      }
      const meshGeo = new THREE.BufferGeometry();
      meshGeo.setAttribute('position', new THREE.BufferAttribute(threeVerts, 3));
      meshGeo.computeVertexNormals();
      if (!useDexelStock) {
        const customMesh = new THREE.Mesh(meshGeo, bodyMat);
        customMesh.castShadow = shadingMode === 'solid';
        customMesh.receiveShadow = true;
        // 开放外部导入 STEP/STL 3D 网格的交互式点击选面（自动识别任意水平阶梯面/侧面并支持建草图或 AI 加工）
        customMesh.userData = {
          customModelFace: true,
          pickPriority: 32,
          hoverTitle: `导入 3D 模型：${part.name}`,
          hoverSubtitle: '单击选中当前平面让 AI 生成加工特征 · 右键可在此高度新建 2D 草图',
        };
        pickablesBaseRef.current.push(customMesh);
        group.add(customMesh);
      }

      const customEdges = new THREE.LineSegments(
        new THREE.EdgesGeometry(meshGeo, 26),
        new THREE.LineBasicMaterial({
          color: '#1e293b',
          transparent: true,
          opacity: useDexelStock ? 0.2 : 0.45,
        }),
      );
      group.add(customEdges);
    } else {
      // ===== 真实三维掏空与顶边 3D 倒圆角/倒斜角几何：通孔、盲孔、孔口圆角/斜角、盲型腔与顶边弧面全部真实建模！ =====
      const isCircularPart = part.part_shape === 'circular';
      const isRectPart = !part.part_shape || part.part_shape === 'rectangular';
      const topTreatments = !useDexelStock && part.has_body !== false && (isRectPart || isCircularPart)
        ? resolvePartTopEdgeTreatments(part)
        : null;

      let baseShape: THREE.Shape;
      let coreOffsetX = 0;
      let coreOffsetY = 0;
      if (topTreatments?.anyActive && topTreatments.isUniform) {
        baseShape = createPartOuterShape(part, outerR, -topTreatments.uniformSpec.size);
      } else if (topTreatments?.anyActive && isRectPart) {
        const sL = topTreatments.left.size;
        const sR = topTreatments.right.size;
        const sF = topTreatments.front.size;
        const sB = topTreatments.back.size;
        const coreW = Math.max(4, lx - sL - sR);
        const coreH = Math.max(4, ly - sF - sB);
        coreOffsetX = (sL - sR) / 2;
        coreOffsetY = (sF - sB) / 2;
        const [rFL, rFR, rBR, rBL] = getEffectiveCornerFillets(part, outerR);
        const coreShape = createRoundedRectShape(coreW, coreH, [
          Math.max(0, rFL - Math.max(sL, sF)),
          Math.max(0, rFR - Math.max(sR, sF)),
          Math.max(0, rBR - Math.max(sR, sB)),
          Math.max(0, rBL - Math.max(sL, sB)),
        ]);
        if (Math.abs(coreOffsetX) > 1e-4 || Math.abs(coreOffsetY) > 1e-4) {
          const pts = coreShape
            .getPoints(36)
            .map((p: THREE.Vector2) => new THREE.Vector2(p.x + coreOffsetX, p.y + coreOffsetY));
          baseShape = new THREE.Shape(pts);
        } else {
          baseShape = coreShape;
        }
      } else {
        baseShape = createPartOuterShape(part, outerR);
      }

      const partRad = Math.min(lx, ly) / 2;
      const getHoleBevelSpec = (hf: FeatureItem): { kind: 'chamfer' | 'fillet'; size: number } | null => {
        if (!hf.diameter) return null;
        const maxH = Math.min((hf.diameter / 2) * 0.65, Math.min(lz, hf.depth) * 0.65, lz * 0.45, 5.0);
        if ((hf.top_fillet ?? 0) > 0.15) return { kind: 'fillet', size: Math.min(hf.top_fillet!, maxH) };
        if ((hf.chamfer ?? 0) > 0.15) return { kind: 'chamfer', size: Math.min(hf.chamfer!, maxH, 3.5) };
        return null;
      };

      const cavityFloorMat =
        shadingMode === 'wireframe'
          ? bodyMat
          : new THREE.MeshStandardMaterial({
              color: part.material_id === 'pom' ? '#d8e0ea' : '#b7c3d4',
              metalness: part.material_id === 'pom' ? 0.08 : 0.76,
              roughness: part.material_id === 'pom' ? 0.48 : 0.26,
              envMapIntensity: 1.2,
              side: THREE.DoubleSide,
              transparent: shadingMode === 'xray',
              opacity: shadingMode === 'xray' ? 0.42 : 1.0,
              depthWrite: shadingMode !== 'xray',
            });

      const carvedPockets: Array<{ f: FeatureItem; hw: number; hh: number; nestedHoles: FeatureItem[] }> = [];
      const carvedTopHoles: FeatureItem[] = [];
      const carvedFootprints: Array<{ x: number; y: number; rx: number; ry: number; isCircle?: boolean }> = [];

      const insidePartBounds = (fx: number, fy: number, rx: number, ry: number): boolean => {
        if (isCircularPart) {
          return Math.hypot(fx - lx / 2, fy - ly / 2) + Math.hypot(rx, ry) < partRad - 0.6;
        }
        return fx - rx > 0.6 && fx + rx < lx - 0.6 && fy - ry > 0.6 && fy + ry < ly - 0.6;
      };

      const overlapsFootprint = (fx: number, fy: number, rx: number, ry: number, isCircle = false): boolean => {
        return carvedFootprints.some((fp) => {
          if (isCircle && fp.isCircle) {
            return Math.hypot(fx - fp.x, fy - fp.y) < rx + fp.rx + 0.15;
          }
          return Math.abs(fx - fp.x) < rx + fp.rx + 0.25 && Math.abs(fy - fp.y) < ry + fp.ry + 0.25;
        });
      };

      // 1. 先从顶面掏空所有独立型腔与键槽（支持矩形、圆角槽、圆弧槽以及正六边形/任意多边形草图切除）
      const coreInsetL = topTreatments?.anyActive ? (topTreatments.isUniform ? topTreatments.uniformSpec.size : topTreatments.left.size) : 0;
      const coreInsetR = topTreatments?.anyActive ? (topTreatments.isUniform ? topTreatments.uniformSpec.size : topTreatments.right.size) : 0;
      const coreInsetF = topTreatments?.anyActive ? (topTreatments.isUniform ? topTreatments.uniformSpec.size : topTreatments.front.size) : 0;
      const coreInsetB = topTreatments?.anyActive ? (topTreatments.isUniform ? topTreatments.uniformSpec.size : topTreatments.back.size) : 0;

      for (const f of part.features) {
        if (!f.enabled || f.sketch_plane_is_side || (f.type !== 'pocket' && f.type !== 'slot') || !f.length || !f.width) continue;
        const hw = f.length / 2;
        const hh = f.width / 2;
        if (f.polygon_points && f.polygon_points.length >= 3) {
          if (f.sketch_clipped) continue; // 超边裁剪特征改走 CSG 布尔（Earcut 孔触边会产生薄壳/碎三角）
          // 多边形/圆弧槽：将各顶点安全收敛至 baseShape 内轮廓内侧，防止顶边倒圆角内缩导致 Earcut 掏空静默失效
          // 贯通槽必须一直画到工件边缘（只留 0.05mm 防 Earcut 退化），普通槽仍留 0.35mm 安全边
          // sketch_clipped 是裁剪到边界的轮廓：不再向内缩 0.35，否则边缘会留一圈 0.35mm 薄壳
          const clampMargin = f.sketch_clipped ? 0.005 : f.span_axis ? 0.05 : 0.35;
          const minSafeX = coreInsetL + clampMargin;
          const maxSafeX = lx - coreInsetR - clampMargin;
          const minSafeY = coreInsetF + clampMargin;
          const maxSafeY = ly - coreInsetB - clampMargin;
          if (maxSafeX <= minSafeX + 1 || maxSafeY <= minSafeY + 1) continue;
          const clampedPts = f.polygon_points.map(([px, py]) => [
            Math.max(minSafeX, Math.min(maxSafeX, px)),
            Math.max(minSafeY, Math.min(maxSafeY, py)),
          ]);
          baseShape.holes.push(createPolygonPathCW(clampedPts, lx / 2, ly / 2));
          carvedPockets.push({ f: { ...f, polygon_points: clampedPts }, hw, hh, nestedHoles: [] });
          carvedFootprints.push({ x: f.x, y: f.y, rx: hw, ry: hh });
          continue;
        }
        if (!insidePartBounds(f.x, f.y, hw, hh) || overlapsFootprint(f.x, f.y, hw, hh)) continue;
        baseShape.holes.push(createRoundedRectPathCW(f.x - lx / 2, f.y - ly / 2, f.length, f.width, f.corner_radius));
        carvedPockets.push({ f, hw, hh, nestedHoles: [] });
        carvedFootprints.push({ x: f.x, y: f.y, rx: hw, ry: hh });
      }

      // 2. 预先计算所有顶面圆孔的安全对称孔口倒角尺寸（防止相邻近孔的沉孔领圈互相碰撞，导致 Three.js 丢弃其中一个孔不掏透！）
      const topHoleCandidates: FeatureItem[] = [];
      for (const f of part.features) {
        if (!f.enabled || f.sketch_plane_is_side || f.type !== 'hole' || !f.diameter) continue;
        const r = f.diameter / 2;
        const parentPocket = carvedPockets.find(
          (pk) =>
            Math.abs(f.x - pk.f.x) + r < pk.hw - 0.4 &&
            Math.abs(f.y - pk.f.y) + r < pk.hh - 0.4,
        );
        if (parentPocket) {
          parentPocket.nestedHoles.push(f);
          continue;
        }
        topHoleCandidates.push(f);
      }

      const effectiveHoleBevels = new Map<string, { kind: 'chamfer' | 'fillet'; size: number } | null>();
      for (const h of topHoleCandidates) {
        const r = (h.diameter ?? 8) / 2;
        const rawHb = getHoleBevelSpec(h);
        if (!rawHb) {
          effectiveHoleBevels.set(h.id, null);
          continue;
        }
        // 受限于零件四边距离与相邻圆孔净距的一半，双孔对称均分安全倒角宽度
        let maxSafe = rawHb.size;
        if (!isCircularPart) {
          const edgeMargin = Math.min(h.x - r, lx - (h.x + r), h.y - r, ly - (h.y + r)) - 0.7;
          maxSafe = Math.min(maxSafe, Math.max(0, edgeMargin));
        }
        for (const other of topHoleCandidates) {
          if (other.id === h.id || !other.diameter) continue;
          const dist = Math.hypot(h.x - other.x, h.y - other.y);
          const edgeGap = dist - r - other.diameter / 2;
          // 对称均分两孔之间的净距，留 0.3mm 实体脊梁防 Earcut 重叠
          maxSafe = Math.min(maxSafe, Math.max(0, (edgeGap - 0.3) / 2));
        }
        if (maxSafe >= 0.25) {
          effectiveHoleBevels.set(h.id, { kind: rawHb.kind, size: Number(maxSafe.toFixed(2)) });
        } else {
          effectiveHoleBevels.set(h.id, null);
        }
      }

      // 2b. 掏空所有顶面圆孔（通孔 + 盲孔均从顶面真正掏下去；带安全孔口 R/C 倒角时同步扩大挖孔并嵌装真 3D 领圈）
      for (const f of topHoleCandidates) {
        const r = (f.diameter ?? 8) / 2;
        const hb = effectiveHoleBevels.get(f.id) ?? null;
        let effCutR = r + (hb?.size ?? 0);
        // 若扩大后的倒角半径仍与已有型腔/圆孔冲突，自动回退到纯孔半径 r，确保孔体 100% 掏透不消失
        if (!insidePartBounds(f.x, f.y, effCutR, effCutR) || overlapsFootprint(f.x, f.y, effCutR, effCutR, true)) {
          effectiveHoleBevels.set(f.id, null);
          effCutR = r;
        }
        if (!insidePartBounds(f.x, f.y, effCutR, effCutR) || overlapsFootprint(f.x, f.y, effCutR, effCutR, true)) {
          continue;
        }
        const holePath = new THREE.Path();
        holePath.absarc(f.x - lx / 2, f.y - ly / 2, effCutR, 0, Math.PI * 2, true);
        baseShape.holes.push(holePath);
        carvedTopHoles.push(f);
        carvedFootprints.push({ x: f.x, y: f.y, rx: effCutR, ry: effCutR, isCircle: true });
      }

      let extrudeGeo: THREE.BufferGeometry = new THREE.ExtrudeGeometry(baseShape, {
        depth: lz,
        bevelEnabled: false,
        curveSegments: 64,
      });
      extrudeGeo.rotateX(-Math.PI / 2);
      smoothCreaseNormals(extrudeGeo, 42);
      if (!useDexelStock) {
        extrudeGeo = applySideBooleansToBody(extrudeGeo, part, lx, ly, lz, ox, oy);
      }

      if (!useDexelStock && part.has_body !== false) {
        const bodyMesh = new THREE.Mesh(extrudeGeo, bodyMat);
        bodyMesh.position.set(bx, -lz, bz);
        bodyMesh.castShadow = shadingMode === 'solid';
        bodyMesh.receiveShadow = false;
        group.add(bodyMesh);

        // 2b. 若有真实顶边倒圆角 (R) 或 45° 倒斜角 (C)，构建下裙与圆润弧面 / 斜面实体
        if (topTreatments?.anyActive) {
          if (topTreatments.isUniform && topTreatments.uniformSpec.kind !== 'none') {
            const uSpec = topTreatments.uniformSpec;
            const bevelKind: 'chamfer' | 'fillet' = uSpec.kind === 'fillet' ? 'fillet' : 'chamfer';
            const skirtOuter = createPartOuterShape(part, outerR, 0);
            const skirtHolePts = createPartOuterShape(part, outerR, -uSpec.size).getPoints(64);
            const skirtHolePath = new THREE.Path(skirtHolePts.reverse());
            skirtOuter.holes.push(skirtHolePath);
            const skirtH = Math.max(0.2, lz - uSpec.size);
            const skirtGeo = new THREE.ExtrudeGeometry(skirtOuter, {
              depth: skirtH,
              bevelEnabled: false,
              curveSegments: 64,
            });
            skirtGeo.rotateX(-Math.PI / 2);
            smoothCreaseNormals(skirtGeo, 42);
            const skirtMesh = new THREE.Mesh(skirtGeo, bodyMat);
            skirtMesh.position.set(bx, -lz, bz);
            skirtMesh.castShadow = shadingMode === 'solid';
            skirtMesh.receiveShadow = false;
            group.add(skirtMesh);

            const shoulderGeo = isCircularPart
              ? buildCircularTopShoulderGeometry(partRad, bevelKind, uSpec.size)
              : buildRectUniformTopShoulderGeometry(
                  lx,
                  ly,
                  getEffectiveCornerFillets(part, outerR),
                  bevelKind,
                  uSpec.size,
                );
            const shoulderMesh = new THREE.Mesh(shoulderGeo, bodyMat);
            shoulderMesh.position.set(bx, 0, bz);
            shoulderMesh.castShadow = shadingMode === 'solid';
            shoulderMesh.receiveShadow = false;
            group.add(shoulderMesh);

            // 为外轮廓外裙添加干净外棱边线（仅外轮廓下缘和转折线，斜角 C45° 加刻斜边棱线）
            const skirtEdges = new THREE.LineSegments(
              new THREE.EdgesGeometry(skirtGeo, 42),
              new THREE.LineBasicMaterial({ color: '#1e293b', transparent: true, opacity: 0.45 }),
            );
            skirtEdges.position.copy(skirtMesh.position);
            group.add(skirtEdges);
            if (uSpec.kind === 'chamfer') {
              const shEdges = new THREE.LineSegments(
                new THREE.EdgesGeometry(shoulderGeo, 28),
                new THREE.LineBasicMaterial({ color: '#1e293b', transparent: true, opacity: 0.45 }),
              );
              shEdges.position.copy(shoulderMesh.position);
              group.add(shEdges);
            }
          } else if (isRectPart) {
            appendSelectiveEdgeBevelMeshes({
              group,
              lx,
              ly,
              lz,
              bx,
              bz,
              cornerRadii: getEffectiveCornerFillets(part, outerR),
              treatments: topTreatments,
              bodyMat,
              shadingMode,
            });
          }
        }

        // 2c. 为带孔口 R/C 倒角的圆孔生成真实 3D 圆弧或 45° 锥面孔口领圈（严格采用对称安全倒角尺寸）
        for (const h of carvedTopHoles) {
          const hb = effectiveHoleBevels.get(h.id) ?? null;
          if (!hb || !h.diameter) continue;
          const [hx, , hz] = toThree(h.x, h.y, 0);
          const collarGeo = buildHoleTopEdgeCollarGeometry({
            radius: h.diameter / 2,
            depth: h.depth,
            thicknessZ: lz,
            through: Boolean(h.through),
            kind: hb.kind,
            size: hb.size,
          });
          const collarMesh = new THREE.Mesh(collarGeo, bodyMat);
          collarMesh.position.set(hx, 0, hz);
          collarMesh.castShadow = shadingMode === 'solid';
          collarMesh.receiveShadow = true;
          group.add(collarMesh);
        }

        // 3. 为每个盲孔（depth < thickness_z）构建真实底部实心封底柱（顶面落在 -depth，底面封平 -lz）
        for (const h of carvedTopHoles) {
          const dep = Math.min(lz, Math.max(0.2, h.depth));
          if (h.through || dep >= lz - 0.15) continue;
          const r = (h.diameter ?? 8) / 2;
          const hb = effectiveHoleBevels.get(h.id) ?? null;
          const plugR = r + (hb?.size ?? 0) + 0.04;
          const plugH = lz - dep;
          const [hx, , hz] = toThree(h.x, h.y, 0);
          const plugGeo = new THREE.CylinderGeometry(plugR, plugR, plugH, 36);
          const plugMesh = new THREE.Mesh(plugGeo, cavityFloorMat);
          plugMesh.position.set(hx, -lz + plugH / 2, hz);
          plugMesh.receiveShadow = true;
          group.add(plugMesh);

          // 盲孔孔底圆边线（强化肉眼 10mm 掏空深度感）
          const floorRingPts: THREE.Vector3[] = [];
          for (let k = 0; k <= 36; k++) {
            const a = (k / 36) * Math.PI * 2;
            floorRingPts.push(new THREE.Vector3(hx + Math.cos(a) * r, -dep + 0.05, hz + Math.sin(a) * r));
          }
          group.add(
            new THREE.Line(
              new THREE.BufferGeometry().setFromPoints(floorRingPts),
              new THREE.LineBasicMaterial({ color: '#1e293b', transparent: true, opacity: 0.65 }),
            ),
          );
        }

        // 4. 为每个盲型腔/盲槽构建真实凹陷底板（并自动从底板掏空内部嵌套孔，如中心 Ø16 通孔）
        for (const pk of carvedPockets) {
          const dep = Math.min(lz, Math.max(0.2, pk.f.depth));
          if (pk.f.through || dep >= lz - 0.15) continue;
          const plugH = lz - dep;
          const plugShape =
            pk.f.polygon_points && pk.f.polygon_points.length >= 3
              ? createPolygonShapeCCW(pk.f.polygon_points, pk.f.x, pk.f.y)
              : createRoundedRectShape(pk.f.length!, pk.f.width!, pk.f.corner_radius);
          for (const nh of pk.nestedHoles) {
            if (!nh.diameter) continue;
            const nhPath = new THREE.Path();
            nhPath.absarc(nh.x - pk.f.x, nh.y - pk.f.y, nh.diameter / 2, 0, Math.PI * 2, true);
            plugShape.holes.push(nhPath);
          }
          const plugGeo = new THREE.ExtrudeGeometry(plugShape, {
            depth: plugH,
            bevelEnabled: false,
            curveSegments: 36,
          });
          plugGeo.rotateX(-Math.PI / 2);
          smoothCreaseNormals(plugGeo, 42);
          const [px, , pz] = toThree(pk.f.x, pk.f.y, 0);
          const plugMesh = new THREE.Mesh(plugGeo, cavityFloorMat);
          plugMesh.position.set(px, -lz, pz);
          plugMesh.receiveShadow = true;
          group.add(plugMesh);

          const plugEdges = new THREE.LineSegments(
            new THREE.EdgesGeometry(plugGeo, 42),
            new THREE.LineBasicMaterial({ color: '#1e293b', transparent: true, opacity: 0.48 }),
          );
          plugEdges.position.copy(plugMesh.position);
          group.add(plugEdges);

          // 若嵌套孔本身也是盲孔且深于型腔底面，补上它的深孔底面封底
          for (const nh of pk.nestedHoles) {
            const nhDep = Math.min(lz, Math.max(dep, nh.depth));
            if (nh.through || nhDep >= lz - 0.15 || !nh.diameter) continue;
            const nhPlugH = lz - nhDep;
            const [nhx, , nhz] = toThree(nh.x, nh.y, 0);
            const nhPlug = new THREE.Mesh(
              new THREE.CylinderGeometry(nh.diameter / 2 + 0.04, nh.diameter / 2 + 0.04, nhPlugH, 32),
              cavityFloorMat,
            );
            nhPlug.position.set(nhx, -lz + nhPlugH / 2, nhz);
            group.add(nhPlug);
          }
        }
      }

      if (!useDexelStock) {
        if (part.has_body !== false) {
          const hasAnyTopFillet =
            Boolean(topTreatments?.anyActive) &&
            (topTreatments?.front.kind === 'fillet' ||
              topTreatments?.back.kind === 'fillet' ||
              topTreatments?.left.kind === 'fillet' ||
              topTreatments?.right.kind === 'fillet');
          const _hasBooleanGeo = part.features.some((f) => f.enabled && (f.sketch_plane_is_side || f.sketch_clipped));
          if (!_hasBooleanGeo) {
            const edges = new THREE.EdgesGeometry(extrudeGeo, 42);
            const edgeLine = new THREE.LineSegments(
              edges,
              new THREE.LineBasicMaterial({
                color: '#1e293b',
                transparent: true,
                opacity: hasAnyTopFillet ? 0.16 : 0.48,
              }),
            );
            edgeLine.position.set(bx, -lz, bz);
            group.add(edgeLine);
          }

          // 5. 渲染拉伸凸台 (Boss)：在顶面 Z=0 上方生成真实 3D 金属凸台实体
          for (const bf of part.features) {
            if (!bf.enabled || bf.sketch_plane_is_side || bf.type !== 'boss' || bf.depth <= 0.1) continue;
            const bh = bf.depth;
            let bossGeo: THREE.BufferGeometry | null = null;
            if (bf.boss_shape === 'circle' && (bf.diameter || bf.width)) {
              const brad = (bf.diameter ?? bf.width ?? 20) / 2;
              bossGeo = new THREE.CylinderGeometry(brad, brad, bh, 40);
              bossGeo.translate(0, bh / 2, 0);
            } else if (bf.boss_shape === 'polygon' && bf.polygon_points && bf.polygon_points.length >= 3) {
              const ps = new THREE.Shape();
              ps.moveTo(bf.polygon_points[0][0] - bf.x, bf.polygon_points[0][1] - bf.y);
              for (let k = 1; k < bf.polygon_points.length; k++) {
                ps.lineTo(bf.polygon_points[k][0] - bf.x, bf.polygon_points[k][1] - bf.y);
              }
              ps.closePath();
              bossGeo = new THREE.ExtrudeGeometry(ps, { depth: bh, bevelEnabled: false, curveSegments: 20 });
              bossGeo.rotateX(-Math.PI / 2);
            } else if (bf.length && bf.width) {
              const bs = createRoundedRectShape(bf.length, bf.width, bf.corner_radius ?? 0);
              bossGeo = new THREE.ExtrudeGeometry(bs, { depth: bh, bevelEnabled: false, curveSegments: 20 });
              bossGeo.rotateX(-Math.PI / 2);
            }
            if (bossGeo) {
              const [bpx, , bpz] = toThree(bf.x, bf.y, 0);
              const bMesh = new THREE.Mesh(bossGeo, bodyMat);
              bMesh.position.set(bpx, 0, bpz);
              bMesh.castShadow = shadingMode === 'solid';
              bMesh.receiveShadow = true;
              group.add(bMesh);
              const bEdges = new THREE.LineSegments(
                new THREE.EdgesGeometry(bossGeo, 20),
                new THREE.LineBasicMaterial({ color: '#1e293b', transparent: true, opacity: 0.55 }),
              );
              bEdges.position.copy(bMesh.position);
              group.add(bEdges);
            }
          }
        }

        // 7. 在建模视图的顶面柔和投影显示未拉伸 2D 草图（已拉伸生成 3D 特征的草图默认隐藏，消除残留草图印子）
        if (viewMode === 'model' && part.sketch_entities && part.sketch_entities.length > 0) {
          for (const sk of part.sketch_entities) {
            if (sk.linked_feature_id && !showConsumedSketches) continue;
            if (sk.kind === 'centerline' && sk.x1 != null && sk.y1 != null && sk.x2 != null && sk.y2 != null) {
              const pA = toThree(sk.x1, sk.y1, 0.22);
              const pB = toThree(sk.x2, sk.y2, 0.22);
              const lGeo = new THREE.BufferGeometry().setFromPoints([
                new THREE.Vector3(pA[0], pA[1], pA[2]),
                new THREE.Vector3(pB[0], pB[1], pB[2]),
              ]);
              const lMat = new THREE.LineDashedMaterial({
                color: '#d97706',
                dashSize: 5,
                gapSize: 2.5,
                transparent: true,
                opacity: 0.85,
              });
              const line = new THREE.Line(lGeo, lMat);
              line.computeLineDistances();
              group.add(line);
            } else if (sk.kind === 'line' && sk.x1 != null && sk.y1 != null && sk.x2 != null && sk.y2 != null) {
              const pA = toThree(sk.x1, sk.y1, 0.22);
              const pB = toThree(sk.x2, sk.y2, 0.22);
              const lGeo = new THREE.BufferGeometry().setFromPoints([
                new THREE.Vector3(pA[0], pA[1], pA[2]),
                new THREE.Vector3(pB[0], pB[1], pB[2]),
              ]);
              group.add(
                new THREE.Line(
                  lGeo,
                  new THREE.LineBasicMaterial({ color: '#0284c7', transparent: true, opacity: 0.8 }),
                ),
              );
            } else if (sk.kind === 'polygon' && sk.points && sk.points.length >= 3) {
              const polyPts = sk.points.map(([px, py]) => {
                const [vx, vy, vz] = toThree(px, py, 0.22);
                return new THREE.Vector3(vx, vy, vz);
              });
              group.add(
                new THREE.LineLoop(
                  new THREE.BufferGeometry().setFromPoints(polyPts),
                  new THREE.LineBasicMaterial({ color: '#7c3aed', transparent: true, opacity: 0.72 }),
                ),
              );
            } else if (sk.kind === 'circle' && sk.cx != null && sk.cy != null && sk.diameter) {
              const cPts: THREE.Vector3[] = [];
              const cr = sk.diameter / 2;
              for (let k = 0; k <= 36; k++) {
                const a = (k / 36) * Math.PI * 2;
                const [px, py, pz] = toThree(sk.cx + Math.cos(a) * cr, sk.cy + Math.sin(a) * cr, 0.22);
                cPts.push(new THREE.Vector3(px, py, pz));
              }
              group.add(
                new THREE.Line(
                  new THREE.BufferGeometry().setFromPoints(cPts),
                  new THREE.LineBasicMaterial({ color: '#2563eb', transparent: true, opacity: 0.65 }),
                ),
              );
            } else if ((sk.kind === 'rect' || sk.kind === 'slot') && sk.cx != null && sk.cy != null && sk.width && sk.height) {
              const rShape = createRoundedRectShape(
                sk.width,
                sk.height,
                sk.kind === 'slot' ? Math.min(sk.width, sk.height) / 2 : (sk.corner_radius ?? 0),
              );
              const [sx, , sz] = toThree(sk.cx, sk.cy, 0);
              const rPts = rShape.getPoints(28).map((p) => new THREE.Vector3(sx + p.x, 0.22, sz - p.y));
              if (rPts.length > 2) rPts.push(rPts[0].clone());
              group.add(
                new THREE.Line(
                  new THREE.BufferGeometry().setFromPoints(rPts),
                  new THREE.LineBasicMaterial({ color: '#2563eb', transparent: true, opacity: 0.65 }),
                ),
              );
            }
          }
        }
      }
    }

    const centerKey = `${part.id}_${part.origin_mode}_${part.has_body !== false ? '1' : '0'}`;
    if (controlsRef.current && cameraRef.current && lastCenteredPartKeyRef.current !== centerKey) {
      lastCenteredPartKeyRef.current = centerKey;
      const span = Math.max(lx, ly, 100);
      controlsRef.current.target.set(bx, -lz / 2, bz);
      cameraRef.current.position.set(bx + span * 1.15, span * 1.1, bz + span * 1.3);
      controlsRef.current.update();
    }

    // 虚拟虎钳 / 压板装夹禁区
    if (part.fixtures && part.fixtures.length > 0) {
      for (const fz of part.fixtures) {
        const fw = Math.max(2, fz.x_max - fz.x_min);
        const fd = Math.max(2, fz.y_max - fz.y_min);
        const fh = Math.max(2, fz.z_max - fz.z_min);
        const fGeo = new THREE.BoxGeometry(fw, fh, fd);
        const isVise = fz.kind === 'vise_jaw';
        const fMat = new THREE.MeshStandardMaterial({
          color: isVise ? '#b91c1c' : '#ea580c',
          transparent: true,
          opacity: 0.38,
          roughness: 0.45,
        });
        const fMesh = new THREE.Mesh(fGeo, fMat);
        const fcx = (fz.x_min + fz.x_max) / 2 - ox;
        const fcy = (fz.z_min + fz.z_max) / 2;
        const fcz = -((fz.y_min + fz.y_max) / 2 - oy);
        fMesh.position.set(fcx, fcy, fcz);
        fMesh.userData = {
          pickPriority: 45,
          hoverTitle: `装夹禁区：${fz.name}`,
          hoverSubtitle: `高度 Z: ${fz.z_min}~${fz.z_max}mm · 碰撞检查已启用`,
        };
        pickablesBaseRef.current.push(fMesh);
        group.add(fMesh);

        const fEdges = new THREE.LineSegments(
          new THREE.EdgesGeometry(fGeo),
          new THREE.LineBasicMaterial({ color: isVise ? '#991b1b' : '#c2410c' }),
        );
        fEdges.position.copy(fMesh.position);
        group.add(fEdges);
      }
    }

    // 毛坯半透明外框（实时切削毛坯开启、用户已删除毛坯、或毛坯与成品完全等大无偏移时隐藏，避免共面 Z-fighting 闪屏！）
    const stockHasMargin =
      Math.abs(part.stock_x - lx) > 0.08 ||
      Math.abs(part.stock_y - ly) > 0.08 ||
      Math.abs(part.stock_z - lz) > 0.08 ||
      Math.abs(part.stock_top_allowance) > 0.05;
    if (showStock && !useDexelStock && part.has_stock !== false && stockHasMargin) {
      const stockCenterY = part.stock_top_allowance - part.stock_z / 2;
      const stockMat = new THREE.MeshBasicMaterial({
        color: '#64748b',
        transparent: true,
        opacity: 0.12,
        depthWrite: false,
        polygonOffset: true,
        polygonOffsetFactor: 2,
        polygonOffsetUnits: 2,
      });
      const stockEdgeMat = new THREE.LineBasicMaterial({ color: '#475569', transparent: true, opacity: 0.48 });

      let stockGeo: THREE.BufferGeometry;
      if (part.stock_shape === 'cylindrical') {
        const rad = (part.stock_diameter || Math.max(part.stock_x, part.stock_y)) / 2;
        stockGeo = new THREE.CylinderGeometry(rad, rad, part.stock_z, 40);
        const stockMesh = new THREE.Mesh(stockGeo, stockMat);
        stockMesh.position.set(bx, stockCenterY, bz);
        group.add(stockMesh);
        const stockEdges = new THREE.LineSegments(new THREE.EdgesGeometry(stockGeo, 20), stockEdgeMat);
        stockEdges.position.copy(stockMesh.position);
        group.add(stockEdges);
      } else if (part.stock_shape === 'l_shaped' || part.stock_shape === 'irregular_cast') {
        const sx = part.stock_x / 2;
        const sy = part.stock_y / 2;
        const cut = Math.min(sx, sy) * (part.stock_shape === 'l_shaped' ? 0.45 : 0.25);
        const shp = new THREE.Shape();
        shp.moveTo(-sx, -sy);
        shp.lineTo(sx, -sy);
        shp.lineTo(sx, sy - cut);
        shp.lineTo(sx - cut, sy);
        shp.lineTo(-sx + cut * 0.4, sy);
        shp.lineTo(-sx, sy - cut * 0.4);
        shp.closePath();
        stockGeo = new THREE.ExtrudeGeometry(shp, { depth: part.stock_z, bevelEnabled: false });
        stockGeo.rotateX(-Math.PI / 2);
        const stockMesh = new THREE.Mesh(stockGeo, stockMat);
        stockMesh.position.set(bx, part.stock_top_allowance - part.stock_z, bz);
        group.add(stockMesh);
        const stockEdges = new THREE.LineSegments(new THREE.EdgesGeometry(stockGeo, 15), stockEdgeMat);
        stockEdges.position.copy(stockMesh.position);
        group.add(stockEdges);
      } else {
        stockGeo = new THREE.BoxGeometry(part.stock_x, part.stock_z, part.stock_y);
        const stockMesh = new THREE.Mesh(stockGeo, stockMat);
        stockMesh.position.set(bx, stockCenterY, bz);
        group.add(stockMesh);
        const stockEdges = new THREE.LineSegments(new THREE.EdgesGeometry(stockGeo), stockEdgeMat);
        stockEdges.position.copy(stockMesh.position);
        group.add(stockEdges);
      }
    }


    // G54 三轴坐标箭头
    const axisLen = 28;
    const xArrow = new THREE.ArrowHelper(new THREE.Vector3(1, 0, 0), new THREE.Vector3(0, 0.4, 0), axisLen, 0xdc2626, 6, 3.5);
    const yArrow = new THREE.ArrowHelper(new THREE.Vector3(0, 0, -1), new THREE.Vector3(0, 0.4, 0), axisLen, 0x16a34a, 6, 3.5);
    const zArrow = new THREE.ArrowHelper(new THREE.Vector3(0, 1, 0), new THREE.Vector3(0, 0.4, 0), axisLen, 0x2563eb, 6, 3.5);
    group.add(xArrow, yArrow, zArrow);

    // 空白新建工程（has_body === false）：像 Fusion 360 一样在原点呈现 XY / XZ / YZ 三个可点击基准平面，选面即铺平进入 2D 草图！
    if (part.has_body === false && !useDexelStock) {
      const planeSize = 56;
      const datumDefs: Array<{
        id: string;
        label: string;
        subtitle: string;
        color: string;
        borderColor: string;
        rotX: number;
        rotY: number;
        pos: [number, number, number];
        ctx: SketchPlaneContext;
      }> = [
        {
          id: 'datum_xy',
          label: 'XY 顶面基准面（推荐）',
          subtitle: '三轴 CNC 主加工平面 · 点击铺平进入 2D 草图',
          color: '#3b82f6',
          borderColor: '#1d4ed8',
          rotX: -Math.PI / 2,
          rotY: 0,
          pos: [planeSize / 2, 0.05, -planeSize / 2],
          ctx: {
            id: 'plane_xy_datum',
            label: 'XY 平面 (Z=0)',
            zOffset: 0,
            boundsX: [0, part.length_x || 100],
            boundsY: [0, part.width_y || 80],
          },
        },
        {
          id: 'datum_xz',
          label: 'XZ 前视基准面',
          subtitle: '前视立面轮廓 · 点击铺平进入 2D 草图',
          color: '#10b981',
          borderColor: '#047857',
          rotX: 0,
          rotY: 0,
          pos: [planeSize / 2, planeSize / 2, 0],
          ctx: {
            id: 'plane_xz_datum',
            label: 'XZ 平面 (Y=0)',
            zOffset: 0,
            boundsX: [0, part.length_x || 100],
            boundsY: [0, part.thickness_z || 60],
            isSideFace: true,
          },
        },
        {
          id: 'datum_yz',
          label: 'YZ 右视基准面',
          subtitle: '侧视端面轮廓 · 点击铺平进入 2D 草图',
          color: '#f59e0b',
          borderColor: '#b45309',
          rotX: 0,
          rotY: Math.PI / 2,
          pos: [0, planeSize / 2, -planeSize / 2],
          ctx: {
            id: 'plane_yz_datum',
            label: 'YZ 平面 (X=0)',
            zOffset: 0,
            boundsX: [0, part.width_y || 80],
            boundsY: [0, part.thickness_z || 60],
            isSideFace: true,
          },
        },
      ];

      for (const d of datumDefs) {
        const pGeo = new THREE.PlaneGeometry(planeSize, planeSize);
        const pMat = new THREE.MeshBasicMaterial({
          color: d.color,
          transparent: true,
          opacity: d.id === 'datum_xy' ? 0.22 : 0.14,
          side: THREE.DoubleSide,
          depthWrite: false,
        });
        const pMesh = new THREE.Mesh(pGeo, pMat);
        pMesh.rotation.set(d.rotX, d.rotY, 0);
        pMesh.position.set(d.pos[0], d.pos[1], d.pos[2]);
        pMesh.userData = {
          datumPlane: d.ctx,
          pickPriority: d.id === 'datum_xy' ? 4 : 6,
          hoverTitle: d.label,
          hoverSubtitle: d.subtitle,
        };
        pickablesBaseRef.current.push(pMesh);
        group.add(pMesh);

        const eGeo = new THREE.EdgesGeometry(pGeo);
        const eLine = new THREE.LineSegments(
          eGeo,
          new THREE.LineBasicMaterial({ color: d.borderColor, transparent: true, opacity: 0.75 }),
        );
        eLine.rotation.copy(pMesh.rotation);
        eLine.position.copy(pMesh.position);
        group.add(eLine);
      }
    }

    if (currentStep === 2 && part.has_body !== false) {
      const datumHole =
        (part.datum_hole_id && part.features.find((f) => f.id === part.datum_hole_id)) ||
        part.features
          .filter((f) => f.type === 'hole' && f.enabled)
          .sort((a, b) => (b.diameter ?? 0) - (a.diameter ?? 0))[0];

      const candidates: Array<{ mode: OriginMode; cx: number; cy: number; label: string }> = [
        { mode: 'top_front_left', cx: 0, cy: 0, label: '顶面左下角（矩形板料推荐）' },
        { mode: 'top_center', cx: lx / 2, cy: ly / 2, label: '顶面正中心（对称件分中）' },
        { mode: 'top_back_left', cx: 0, cy: ly, label: '顶面左上角（靠虎钳固定口）' },
        { mode: 'top_front_right', cx: lx, cy: 0, label: '顶面右下角' },
        { mode: 'top_back_right', cx: lx, cy: ly, label: '顶面右上角' },
      ];
      if (datumHole) {
        candidates.push({
          mode: 'datum_hole_center',
          cx: datumHole.x,
          cy: datumHole.y,
          label: `主基准孔圆心（${datumHole.name} · 异型毛坯专用）`,
        });
      }
      for (const c of candidates) {
        const active = part.origin_mode === c.mode;
        const sphere = new THREE.Mesh(
          new THREE.SphereGeometry(active ? 3.8 : 2.8, 20, 20),
          new THREE.MeshStandardMaterial({
            color: active ? '#2563eb' : '#f59e0b',
            emissive: active ? '#2563eb' : '#d97706',
            emissiveIntensity: active ? 0.55 : 0.25,
          }),
        );
        const [sx, , sz] = toThree(c.cx, c.cy, 0);
        sphere.position.set(sx, 1.4, sz);
        sphere.userData = {
          originMode: c.mode,
          pickPriority: 1,
          hoverTitle: `设为对刀原点：${c.label}`,
          hoverSubtitle: active ? '当前已选为 G54 原点 (X0 Y0 Z0)' : '点击即可把原点切到这里',
        };
        pickablesBaseRef.current.push(sphere);
        group.add(sphere);
      }
    }
    // ── 侧面草图特征：不按顶面渲染；在所选侧面画半透明切除/凸台体积，并裁剪到该面边界内 ──
    for (const sf of part.features) {
      if (!sf.enabled || !sf.sketch_plane_is_side || sf.type === 'boss') continue; // 侧面凸台已停用
      const planeId = sf.sketch_plane_id || '';
      const isLR = planeId === 'face_left' || planeId === 'face_right';
      const pw = isLR ? ly : lx;
      const ph = lz;
      let rawPts: Array<[number, number]> = [];
      if (sf.type === 'hole' && sf.diameter) {
        rawPts = circlePolygonPoints(sf.x, sf.y, sf.diameter / 2);
      } else if (sf.polygon_points && sf.polygon_points.length >= 3) {
        rawPts = sf.polygon_points.map(([a, b]) => [a, b] as [number, number]);
      } else if (sf.length && sf.width) {
        const r2 = sf.type === 'slot' ? Math.min(sf.length, sf.width) / 2 : (sf.corner_radius ?? 0);
        const shp = createRoundedRectShape(sf.length, sf.width, r2);
        rawPts = shp.getPoints(24).map((p2) => [p2.x + sf.x, p2.y + sf.y] as [number, number]);
      }
      if (rawPts.length < 3) continue;
      const clippedPts = clipPolygonToRect(rawPts, 0, 0, pw, ph);
      if (clippedPts.length < 3) continue;
      const ssh = new THREE.Shape();
      clippedPts.forEach((p2, i2) => (i2 === 0 ? ssh.moveTo(p2[0], p2[1]) : ssh.lineTo(p2[0], p2[1])));
      ssh.closePath();
      const isBoss: boolean = false; // 侧面凸台已停用，这里只处理向内切除
      const sd = Math.max(0.1, Math.min(isBoss ? 200 : lz * 2, Math.abs(sf.depth || 1)));
      const sgeo = new THREE.ExtrudeGeometry(ssh, { depth: sd, bevelEnabled: false, curveSegments: 20 });
      const sm = new THREE.Matrix4();
      const xFaceL = toThree(0, 0, 0)[0];
      const xFaceR = toThree(lx, 0, 0)[0];
      const zFront = toThree(0, 0, 0)[2];
      const zBack = toThree(0, ly, 0)[2];
      if (planeId === 'face_back') {
        sm.set(1, 0, 0, -ox, 0, 1, 0, -lz, 0, 0, isBoss ? -1 : 1, zBack, 0, 0, 0, 1);
      } else if (planeId === 'face_left') {
        sm.set(0, 0, isBoss ? -1 : 1, xFaceL, 0, 1, 0, -lz, -1, 0, 0, oy, 0, 0, 0, 1);
      } else if (planeId === 'face_right') {
        sm.set(0, 0, isBoss ? 1 : -1, xFaceR, 0, 1, 0, -lz, -1, 0, 0, oy, 0, 0, 0, 1);
      } else {
        sm.set(1, 0, 0, -ox, 0, 1, 0, -lz, 0, 0, isBoss ? 1 : -1, zFront, 0, 0, 0, 1);
      }
      sgeo.applyMatrix4(sm);
      const smat = isBoss
        ? new THREE.MeshStandardMaterial({ color: '#d97706', transparent: true, opacity: 0.0, side: THREE.DoubleSide, depthWrite: false, roughness: 0.5 })
        : new THREE.MeshBasicMaterial({ color: '#2563eb', transparent: true, opacity: 0.0, side: THREE.DoubleSide, depthWrite: false });
      const smesh = new THREE.Mesh(sgeo, smat);
      smesh.renderOrder = 4;
      smesh.userData.featureId = sf.id;
      group.add(smesh);
      const sedge = new THREE.LineSegments(
        new THREE.EdgesGeometry(sgeo, 30),
        new THREE.LineBasicMaterial({ color: isBoss ? '#b45309' : '#1d4ed8', transparent: true, opacity: 0.75 }),
      );
      group.add(sedge);
    }
    // ===== 基准面（平行顶面，任意 Z 高度）：橙色线框，定位草图高度 ===== 
    for (const dp of part.datum_planes ?? []) {
      try {
        const dz = dp.offset;
        const dpts = [
          new THREE.Vector3(-ox, dz, oy),
          new THREE.Vector3(lx - ox, dz, oy),
          new THREE.Vector3(lx - ox, dz, -(ly - oy)),
          new THREE.Vector3(-ox, dz, -(ly - oy)),
        ];
        const dgeo = new THREE.BufferGeometry().setFromPoints(dpts);
        group.add(new THREE.LineLoop(dgeo, new THREE.LineBasicMaterial({ color: '#f59e0b', transparent: true, opacity: 0.85 })));
        const dface = new THREE.PlaneGeometry(lx, ly);
        dface.rotateX(-Math.PI / 2);
        const dm = new THREE.Mesh(
          dface,
          new THREE.MeshBasicMaterial({ color: '#f59e0b', transparent: true, opacity: 0.05, side: THREE.DoubleSide, depthWrite: false }),
        );
        dm.position.set(lx / 2 - ox, dz, oy - ly / 2);
        dm.renderOrder = 1;
        group.add(dm);
      } catch {
        /* 忽略单个基准面显示失败 */
      }
    }
    // ===== 统一建模内核（OpenCASCADE B-Rep 三角化）叠加图层 =====
    if (showKernelMesh && kernelMesh?.positions && kernelMesh?.indices && !useDexelStock) {
      try {
        const kg = new THREE.BufferGeometry();
        kg.setAttribute('position', new THREE.Float32BufferAttribute(kernelMesh.positions, 3));
        if (kernelMesh.normals && kernelMesh.normals.length === kernelMesh.positions.length) {
          kg.setAttribute('normal', new THREE.Float32BufferAttribute(kernelMesh.normals, 3));
        } else {
          kg.computeVertexNormals();
        }
        kg.setIndex(kernelMesh.indices);
        const kmat = new THREE.MeshStandardMaterial({
          color: '#0ea5e9',
          metalness: 0.15,
          roughness: 0.55,
          transparent: true,
          opacity: 0.62,
          side: THREE.DoubleSide,
          depthWrite: false,
          polygonOffset: true,
          polygonOffsetFactor: -1,
        });
        const kmeshObj = new THREE.Mesh(kg, kmat);
        kmeshObj.renderOrder = 3;
        // PartModel 坐标 (x,y,z) → three 视口坐标 (x-ox, z, -(y-oy))
        const kroot = new THREE.Group();
        kroot.rotation.x = -Math.PI / 2;
        kroot.position.set(-ox, 0, oy);
        kroot.add(kmeshObj);
        group.add(kroot);
      } catch (e) {
        console.warn('内核网格叠加失败', e);
      }
    }
    pickablesRef.current = [...pickablesBaseRef.current, ...pickablesOverlayRef.current];
  }, [part, currentStep, viewMode, showStock, showConsumedSketches, shadingMode, useDexelStock, showKernelMesh, kernelMesh]);

  // 选择高亮 / 几何子图元拾取层：独立 effect。只在选中或拾取过滤变化时重建，
  // 不再触发主实体重建（避免每次点选都重跑挤出 + CSG 布尔 + 法线平滑）。
  useEffect(() => {
    const group = overlayGroupRef.current;
    if (!group) return;

    while (group.children.length > 0) {
      const old = group.children[0];
      disposeObject3D(old);
      group.remove(old);
    }
    pickablesOverlayRef.current = [];
    needsRenderRef.current = true;

    const lx = part.length_x;
    const ly = part.width_y;
    const lz = part.thickness_z;
    const [ox, oy] = getOriginOffset(part);
    const toThree = (cx: number, cy: number, cz: number): [number, number, number] => [
      cx - ox,
      cz,
      -(cy - oy),
    ];
    const contourFeat = part.features.find((f) => f.type === 'contour');
    const outerR =
      (part.edge_fillet ?? 0) > 0.05
        ? Math.min(part.edge_fillet ?? 0, lx * 0.25, ly * 0.25)
        : (contourFeat?.corner_radius ?? 0);

    const [bx, , bz] = toThree(lx / 2, ly / 2, 0);

    // 顶面拾取板：把孔/槽/型腔挖掉（ShapeGeometry holes），这样射线穿过孔口时不会误击顶面大板，而是真正命中孔壁
    const makeFacePlateGeo = (sw: number, sh: number, throughOnly = false): THREE.BufferGeometry => {
      const shape = new THREE.Shape();
      shape.moveTo(-sw / 2, -sh / 2);
      shape.lineTo(sw / 2, -sh / 2);
      shape.lineTo(sw / 2, sh / 2);
      shape.lineTo(-sw / 2, sh / 2);
      shape.closePath();
      const addHoleIfInside = (hp: THREE.Path) => {
        const hpPts = hp.getPoints(8);
        if (hpPts.every((q) => Math.abs(q.x) < sw / 2 - 0.01 && Math.abs(q.y) < sh / 2 - 0.01)) {
          shape.holes.push(hp);
          return;
        }
        // 跨边界孔洞：Sutherland-Hodgman 裁剪到矩形内再当 hole 加进去（不能直接加 → earcut 会炸三角翼）
        let poly: Array<[number, number]> = hpPts.map((q) => [q.x, q.y]);
        const HX = sw / 2, HY = sh / 2;
        const planes: Array<[number, number, number]> = [[1, 0, HX], [-1, 0, HX], [0, 1, HY], [0, -1, HY]];
        for (const [nx, ny, c] of planes) {
          const inp = poly; poly = [];
          for (let i = 0; i < inp.length; i++) {
            const a = inp[i], b = inp[(i + 1) % inp.length];
            const da = nx * a[0] + ny * a[1] - c, db = nx * b[0] + ny * b[1] - c;
            if (da <= 0) poly.push(a);
            if ((da < 0 && db > 0) || (da > 0 && db < 0)) { const t = da / (da - db); poly.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]); }
          }
        }
        poly = poly.filter((q, i) => { const pv = poly[(i + poly.length - 1) % poly.length]; return Math.hypot(q[0] - pv[0], q[1] - pv[1]) > 1e-6; });
        if (poly.length >= 3) {
          const chp = new THREE.Path();
          chp.setFromPoints(poly.map(([x, y]) => new THREE.Vector2(x, y)));
          chp.closePath();
          shape.holes.push(chp);
        }
      };
      for (const f of part.features) {
        if (!f.enabled || f.sketch_plane_is_side) continue;
        // 底面只挖通孔（盲孔底面应保持完整）
        if (throughOnly && !(f.through || (f.depth ?? 0) >= lz - 0.2)) continue;
        const fx = f.x - lx / 2;
        const fy = f.y - ly / 2;
        if (f.type === 'hole' && f.diameter) {
          const hp = new THREE.Path();
          hp.absarc(fx, fy, f.diameter / 2, 0, Math.PI * 2, true);
          addHoleIfInside(hp);
        } else if ((f.type === 'pocket' || f.type === 'slot') && f.length && f.width) {
          if (f.polygon_points && f.polygon_points.length >= 3) {
            // 草图多边形（弧形/任意形状）：按真实轮廓挖，不能用 length×width 的矩形
            addHoleIfInside(createPolygonPathCW(f.polygon_points, lx / 2, ly / 2));
            continue;
          }
          const hw = f.length / 2;
          const hh = f.width / 2;
          const rc = Math.min(f.corner_radius ?? 0, hw * 0.99, hh * 0.99);
          const hp = new THREE.Path();
          if (f.type === 'slot' && rc > 0.15) {
            hp.moveTo(fx - hw + rc, fy - hh);
            hp.lineTo(fx + hw - rc, fy - hh);
            hp.absarc(fx + hw - rc, fy - hh + rc, rc, -Math.PI / 2, 0, false);
            hp.lineTo(fx + hw, fy + hh - rc);
            hp.absarc(fx + hw - rc, fy + hh - rc, rc, 0, Math.PI / 2, false);
            hp.lineTo(fx - hw + rc, fy + hh);
            hp.absarc(fx - hw + rc, fy + hh - rc, rc, Math.PI / 2, Math.PI, false);
            hp.lineTo(fx - hw, fy - hh + rc);
            hp.absarc(fx - hw + rc, fy - hh + rc, rc, Math.PI, Math.PI * 3 / 2, false);
          } else {
            hp.moveTo(fx - hw, fy - hh);
            hp.lineTo(fx + hw, fy - hh);
            hp.lineTo(fx + hw, fy + hh);
            hp.lineTo(fx - hw, fy + hh);
          }
          hp.closePath();
          addHoleIfInside(hp);
        }
      }
      return new THREE.ShapeGeometry(shape, 24);
    };

    // 可拾取高亮特征
    const registerPickable = (
      mesh: THREE.Object3D,
      feat: FeatureItem,
      subtitle: string,
      priority: number,
    ) => {
      mesh.userData = {
        featureId: feat.id,
        pickPriority: priority,
        hoverTitle: feat.name,
        hoverSubtitle: `${subtitle} · 单击选中（Shift 多选）`,
      };
      pickablesOverlayRef.current.push(mesh);
    };

    // 在实时切削毛坯模式下或实体已清空时，隐藏半透明特征色块以免遮挡或残留在空坐标系上
    if (!useDexelStock && part.has_body !== false) {
    for (const feat of part.features) {
      if (!feat.enabled || feat.sketch_plane_is_side) continue;
      const isSelected = selectedFeatureIds.includes(feat.id);
      const isOpHighlight = highlightedOpFeatureId === feat.id;
      const accent = isSelected ? '#2563eb' : isOpHighlight ? '#d97706' : null;

      if (feat.type === 'top_face') {
        const topGeo = makeFacePlateGeo(lx - 1, ly - 1);
        topGeo.rotateX(-Math.PI / 2);
        const topMat = new THREE.MeshBasicMaterial({
          color: accent || '#93c5fd',
          transparent: true,
          opacity: isSelected ? 0.34 : isOpHighlight ? 0.28 : 0.01,
          side: THREE.DoubleSide,
          depthWrite: false,
        });
        const topMesh = new THREE.Mesh(topGeo, topMat);
        topMesh.position.set(bx, 0.12, bz);
        registerPickable(topMesh, feat, `顶面飞面 · 余量 ${feat.depth}mm`, 60);
        group.add(topMesh);
      } else if (feat.type === 'hole' && feat.diameter) {
        const r = feat.diameter / 2;
        const dep = Math.min(lz, feat.depth);
        const stratText =
          feat.hole_strategy === 'helical_bore'
            ? '螺旋扩铣'
            : feat.hole_strategy === 'peck_drill'
              ? '啄钻'
              : '自动钻/镗';
        const kindTag = feat.through || dep >= lz - 0.15 ? '通孔' : '盲孔';
        const threadTag = feat.thread_spec ? ` · ${feat.thread_spec} 螺纹孔` : '';
        const holeSubtitle = `${kindTag} Ø${feat.diameter} × 深${feat.depth}mm${threadTag} · ${stratText}`;
        const [hx, , hz] = toThree(feat.x, feat.y, 0);

        // 选中或工序高亮时点亮内壁圆柱；常态保持透明以便真实看见金属掏空孔壁与孔底
        const cylGeo = new THREE.CylinderGeometry(r - 0.08, r - 0.08, dep, 32, 1, true);
        const cylMat = new THREE.MeshBasicMaterial({
          color: accent || '#2563eb',
          side: THREE.BackSide,
          transparent: true,
          opacity: isSelected ? 0.42 : isOpHighlight ? 0.34 : 0.004,
          depthWrite: false,
        });
        const cyl = new THREE.Mesh(cylGeo, cylMat);
        cyl.position.set(hx, -dep / 2, hz);
        registerPickable(cyl, feat, `${holeSubtitle} · 按住左键可拖动位置`, 10);
        cyl.userData.draggable = true;
        cyl.userData.featureX = feat.x;
        cyl.userData.featureY = feat.y;
        cyl.userData.dragLabel = feat.name;
        group.add(cyl);

        // 孔口细轮廓环（选中高亮，常态极低对比度不干扰视觉）
        const ringGeo = new THREE.RingGeometry(Math.max(0.4, r - 0.35), r + 0.30, 36);  // 以前外径 +0.75 太宽 → 点面时容易误选孔
        ringGeo.rotateX(-Math.PI / 2);
        const ringMat = new THREE.MeshBasicMaterial({
          color: accent || '#64748b',
          side: THREE.DoubleSide,
          transparent: true,
          opacity: isSelected ? 0.98 : isOpHighlight ? 0.9 : 0.14,
        });
        const ring = new THREE.Mesh(ringGeo, ringMat);
        ring.position.set(hx, 0.16, hz);
        registerPickable(ring, feat, `${holeSubtitle} · 按住左键可拖动位置`, 10);
        ring.userData.draggable = true;
        ring.userData.featureX = feat.x;
        ring.userData.featureY = feat.y;
        ring.userData.dragLabel = feat.name;
        group.add(ring);

        // 若为公制螺纹孔（如 M6 / M8），在顶面绘制国标 3/4 青绿色细实线外圆符号，一眼识别攻丝孔
        if (feat.thread_spec) {
          const majorR = r + 0.65;
          const thPts: THREE.Vector3[] = [];
          for (let k = 0; k <= 30; k++) {
            const a = (k / 30) * Math.PI * 1.55;
            thPts.push(new THREE.Vector3(hx + Math.cos(a) * majorR, 0.24, hz + Math.sin(a) * majorR));
          }
          group.add(
            new THREE.Line(
              new THREE.BufferGeometry().setFromPoints(thPts),
              new THREE.LineBasicMaterial({ color: '#0d9488' }),
            ),
          );
        }
      } else if ((feat.type === 'pocket' || feat.type === 'slot') && feat.length && feat.width) {
        // 型腔/槽已在实体上真实掏空（支持矩形/圆角槽/正六边形与任意多边形）
        const dep = Math.min(lz - 0.1, feat.depth);
        const pShape =
          feat.polygon_points && feat.polygon_points.length >= 3
            ? createPolygonShapeCCW(feat.polygon_points, feat.x, feat.y)
            : createRoundedRectShape(feat.length, feat.width, feat.corner_radius);
        const floorGeo = new THREE.ShapeGeometry(pShape, 20);
        floorGeo.rotateX(-Math.PI / 2);
        const floorMat = new THREE.MeshBasicMaterial({
          color: accent || '#2563eb',
          transparent: true,
          opacity: isSelected ? 0.34 : isOpHighlight ? 0.26 : 0.004,
          side: THREE.DoubleSide,
          depthWrite: false,
        });
        const [px, , pz] = toThree(feat.x, feat.y, 0);
        const floorMesh = new THREE.Mesh(floorGeo, floorMat);
        floorMesh.position.set(px, -dep + 0.08, pz);
        registerPickable(
          floorMesh,
          feat,
          `${feat.length}×${feat.width} × 深${feat.depth}mm · 内R角 R${feat.corner_radius} · 按住左键可拖动位置`,
          20,
        );
        floorMesh.userData.draggable = true;
        floorMesh.userData.featureX = feat.x;
        floorMesh.userData.featureY = feat.y;
        floorMesh.userData.dragLabel = feat.name;
        group.add(floorMesh);

        if (isSelected || isOpHighlight) {
          const pts = pShape.getPoints(36).map((p) => new THREE.Vector3(px + p.x, 0.18, pz - p.y));
          group.add(
            new THREE.LineLoop(
              new THREE.BufferGeometry().setFromPoints(pts),
              new THREE.LineBasicMaterial({ color: accent || '#2563eb' }),
            ),
          );
        }
      } else if (feat.type === 'engrave_text' || feat.type === 'engrave_image') {
        // 顶面雕刻图层独立分组（支持 3D 顶面直接按住左键自由拖动）
        const engraveGroup = new THREE.Group();
        draggableGroupsRef.current.set(feat.id, engraveGroup);

        const ew =
          feat.length ||
          (feat.engrave_text ? Math.max(12, feat.engrave_text.length * (feat.engrave_font_size || 8) * 0.78) : 30);
        const eh = feat.width || (feat.engrave_font_size || 8) * 1.25;
        const [ex, , ez] = toThree(feat.x, feat.y, 0);

        const padGeo = new THREE.PlaneGeometry(ew + 3, eh + 3);
        padGeo.rotateX(-Math.PI / 2);
        const hasStrokes = Boolean(feat.engrave_strokes && feat.engrave_strokes.length > 0);
        const padMat = new THREE.MeshBasicMaterial({
          color: accent || '#7c3aed',
          transparent: true,
          opacity: isSelected ? 0.14 : isOpHighlight ? 0.12 : hasStrokes ? 0.025 : 0.08,
          side: THREE.DoubleSide,
          depthWrite: false,
        });
        const pad = new THREE.Mesh(padGeo, padMat);
        pad.position.set(ex, 0.26, ez);
        const sub =
          feat.type === 'engrave_text'
            ? `文字雕刻「${feat.engrave_text || ''}」· 按住左键可直接拖动位置（Shift 0.1mm 精调）`
            : `图片雕刻 ${ew}×${eh}mm · 按住左键可直接拖动位置（Shift 0.1mm 精调）`;
        registerPickable(pad, feat, sub, 8);
        pad.userData.draggable = true;
        pad.userData.featureX = feat.x;
        pad.userData.featureY = feat.y;
        pad.userData.dragLabel =
          feat.type === 'engrave_text'
            ? `文字「${feat.engrave_text || feat.name}」`
            : feat.name || '图片雕刻';
        engraveGroup.add(pad);

        const boxPts = [
          new THREE.Vector3(ex - ew / 2 - 1.5, 0.3, ez - eh / 2 - 1.5),
          new THREE.Vector3(ex + ew / 2 + 1.5, 0.3, ez - eh / 2 - 1.5),
          new THREE.Vector3(ex + ew / 2 + 1.5, 0.3, ez + eh / 2 + 1.5),
          new THREE.Vector3(ex - ew / 2 - 1.5, 0.3, ez + eh / 2 + 1.5),
        ];
        const border = new THREE.LineLoop(
          new THREE.BufferGeometry().setFromPoints(boxPts),
          new THREE.LineBasicMaterial({
            color: accent || '#7c3aed',
            transparent: true,
            opacity: isSelected || isOpHighlight ? 0.9 : 0.32,
          }),
        );
        engraveGroup.add(border);

        // 若有实际雕刻笔画点（以特征中心 feat.x, feat.y 为基准），在零件顶面清晰绘制真实字形/图样预览
        if (feat.engrave_strokes && feat.engrave_strokes.length > 0) {
          const lineCoords: number[] = [];
          const shadowCoords: number[] = [];
          for (const stroke of feat.engrave_strokes) {
            for (let i = 0; i < stroke.length - 1; i++) {
              const p1 = stroke[i];
              const p2 = stroke[i + 1];
              const [sx1, , sz1] = toThree(feat.x + p1[0], feat.y + p1[1], 0);
              const [sx2, , sz2] = toThree(feat.x + p2[0], feat.y + p2[1], 0);
              lineCoords.push(sx1, 0.36, sz1, sx2, 0.36, sz2);
              // 轻微错位 0.14mm 绘制双层微刻痕阴影，在金属顶面上文字一眼清晰锐利
              shadowCoords.push(sx1 + 0.14, 0.33, sz1 + 0.14, sx2 + 0.14, 0.33, sz2 + 0.14);
            }
          }
          if (lineCoords.length > 0) {
            const sg = new THREE.BufferGeometry();
            sg.setAttribute('position', new THREE.Float32BufferAttribute(lineCoords, 3));
            engraveGroup.add(
              new THREE.LineSegments(
                sg,
                new THREE.LineBasicMaterial({ color: isSelected ? '#1d4ed8' : '#3b0764' }),
              ),
            );
            const shg = new THREE.BufferGeometry();
            shg.setAttribute('position', new THREE.Float32BufferAttribute(shadowCoords, 3));
            engraveGroup.add(
              new THREE.LineSegments(
                shg,
                new THREE.LineBasicMaterial({
                  color: isSelected ? '#60a5fa' : '#7c3aed',
                  transparent: true,
                  opacity: 0.65,
                }),
              ),
            );
          }
        }
        group.add(engraveGroup);
      } else if (feat.type === 'contour') {
        const cShape = createPartOuterShape(part, feat.corner_radius, 0.3);
        const pts = cShape.getPoints(64);
        const linePts = pts.map((p) => new THREE.Vector3(p.x + bx, 0.28, -p.y + bz));
        const cLine = new THREE.LineLoop(
          new THREE.BufferGeometry().setFromPoints(linePts),
          new THREE.LineBasicMaterial({ color: accent || '#334155', linewidth: 2 }),
        );
        group.add(cLine);

        const rimDepth = Math.min(lz, feat.depth);
        const rimMat = new THREE.MeshBasicMaterial({
          color: accent || '#2563eb',
          transparent: true,
          opacity: isSelected ? 0.32 : isOpHighlight ? 0.22 : 0.01,
          side: THREE.DoubleSide,
          depthWrite: false,
        });
        const sub =
          part.part_shape === 'circular'
            ? `圆形外轮廓 Ø${Math.min(lx, ly)} × 切深${feat.depth}mm`
            : `外轮廓 ${lx}×${ly} × 切深${feat.depth}mm · 外R${feat.corner_radius}`;

        if (part.part_shape === 'circular') {
          const rad = Math.min(lx, ly) / 2;
          const cylWall = new THREE.Mesh(
            new THREE.CylinderGeometry(rad + 0.6, rad + 0.6, rimDepth, 48, 1, true),
            rimMat,
          );
          cylWall.position.set(bx, -rimDepth / 2, bz);
          registerPickable(cylWall, feat, sub, 35);
          group.add(cylWall);
        } else {
          const wallThick = 2.6;
          const sideDefs: Array<[number, number, number, number, number]> = [
            [lx + 2, rimDepth, wallThick, bx, bz + ly / 2 + 0.5],
            [lx + 2, rimDepth, wallThick, bx, bz - ly / 2 - 0.5],
            [wallThick, rimDepth, ly + 2, bx - lx / 2 - 0.5, bz],
            [wallThick, rimDepth, ly + 2, bx + lx / 2 + 0.5, bz],
          ];
          for (const [w, h, dSide, sx, sz] of sideDefs) {
            const wallMesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, dSide), rimMat);
            wallMesh.position.set(sx, -h / 2, sz);
            registerPickable(wallMesh, feat, sub, 35);
            group.add(wallMesh);
          }
        }
      }
    }

    // 8. 3D 几何子图元拾取层（面 / 边 / 角）：支持单选与 Shift/多选模式 多选，右键可直接「在此面新建 2D 草图」或交由 AI 识别修改！
    const selectedGeomIds = new Set(selectedGeomRefs.map((g) => g.id));
    const effCorners = getEffectiveCornerFillets(part, outerR);
    const ecMap = part.edge_chamfers ?? {};
    const getEdgeC = (key: string) => ecMap[key] ?? part.edge_chamfer ?? 0;

    // 8a. 6 个外表面（顶/底/前/后/左/右）+ 型腔底面 + 凸台顶面
    const faceDefs: Array<{
      ref: SelectedGeomRef;
      plane: SketchPlaneContext;
      w: number;
      h: number;
      pos: [number, number, number];
      rot: [number, number, number];
      priority: number;
    }> = [
      {
        ref: {
          id: 'face_top',
          kind: 'face',
          label: '顶面 (Z=0)',
          position: [lx / 2, ly / 2, 0],
          normal: [0, 0, 1],
          size_hint: `${lx}×${ly}mm`,
        },
        plane: { id: 'face_top', label: '顶面 (Z=0)', zOffset: 0 },
        w: Math.max(4, lx),
        h: Math.max(4, ly),
        pos: [bx, 0.14, bz],
        rot: [-Math.PI / 2, 0, 0],
        priority: 52,
      },
      {
        ref: {
          id: 'face_bottom',
          kind: 'face',
          label: `底面 (Z=-${lz})`,
          position: [lx / 2, ly / 2, -lz],
          normal: [0, 0, -1],
          size_hint: `${lx}×${ly}mm`,
        },
        plane: { id: 'face_bottom', label: `底面 (Z=-${lz})`, zOffset: -lz },
        w: Math.max(4, lx),
        h: Math.max(4, ly),
        pos: [bx, -lz - 0.14, bz],
        rot: [Math.PI / 2, 0, 0],
        priority: 54,
      },
      {
        ref: {
          id: 'face_front',
          kind: 'face',
          label: '前侧面 (Y=0)',
          position: [lx / 2, 0, -lz / 2],
          normal: [0, -1, 0],
          size_hint: `${lx}×${lz}mm`,
        },
        plane: { id: 'face_front', label: '前侧面 (Y=0)', zOffset: 0, isSideFace: true },
        w: Math.max(4, lx),
        h: Math.max(3, lz),
        pos: [bx, -lz / 2, bz + ly / 2 + 0.14],
        rot: [0, 0, 0],
        priority: 53,
      },
      {
        ref: {
          id: 'face_back',
          kind: 'face',
          label: `后侧面 (Y=${ly})`,
          position: [lx / 2, ly, -lz / 2],
          normal: [0, 1, 0],
          size_hint: `${lx}×${lz}mm`,
        },
        plane: { id: 'face_back', label: `后侧面 (Y=${ly})`, zOffset: 0, isSideFace: true },
        w: Math.max(4, lx),
        h: Math.max(3, lz),
        pos: [bx, -lz / 2, bz - ly / 2 - 0.14],
        rot: [0, Math.PI, 0],
        priority: 53,
      },
      {
        ref: {
          id: 'face_left',
          kind: 'face',
          label: '左侧面 (X=0)',
          position: [0, ly / 2, -lz / 2],
          normal: [-1, 0, 0],
          size_hint: `${ly}×${lz}mm`,
        },
        plane: { id: 'face_left', label: '左侧面 (X=0)', zOffset: 0, isSideFace: true },
        w: Math.max(4, ly),
        h: Math.max(3, lz),
        pos: [bx - lx / 2 - 0.14, -lz / 2, bz],
        rot: [0, -Math.PI / 2, 0],
        priority: 53,
      },
      {
        ref: {
          id: 'face_right',
          kind: 'face',
          label: `右侧面 (X=${lx})`,
          position: [lx, ly / 2, -lz / 2],
          normal: [1, 0, 0],
          size_hint: `${ly}×${lz}mm`,
        },
        plane: { id: 'face_right', label: `右侧面 (X=${lx})`, zOffset: 0, isSideFace: true },
        w: Math.max(4, ly),
        h: Math.max(3, lz),
        pos: [bx + lx / 2 + 0.14, -lz / 2, bz],
        rot: [0, Math.PI / 2, 0],
        priority: 53,
      },
    ];

    for (const fd of faceDefs) {
      const isSel = selectedGeomIds.has(fd.ref.id);
      const fGeo =
        fd.ref.id === 'face_top' ? makeFacePlateGeo(fd.w, fd.h)
        : fd.ref.id === 'face_bottom' ? (() => { const gb = makeFacePlateGeo(fd.w, fd.h, true); gb.scale(1, -1, 1); return gb; })()  // 底面 rotX(+90°) 会镜像 localY → 镜像回来（洞的位置才对）
        : new THREE.PlaneGeometry(fd.w, fd.h);
      const fMat = new THREE.MeshBasicMaterial({
        color: isSel ? '#2563eb' : '#06b6d4',
        transparent: true,
        opacity: isSel ? 0.32 : pickFilter === 'face' ? 0.04 : 0.002,
        side: THREE.DoubleSide,
        depthWrite: false,
      });
      const fMesh = new THREE.Mesh(fGeo, fMat);
      fMesh.position.set(fd.pos[0], fd.pos[1], fd.pos[2]);
      fMesh.rotation.set(fd.rot[0], fd.rot[1], fd.rot[2]);
      fMesh.userData = {
        geomRef: fd.ref,
        sketchPlane: fd.plane,
        pickPriority: fd.priority,
        hoverTitle: `面：${fd.ref.label}`,
        hoverSubtitle: `${fd.ref.size_hint} · 单击选中让 AI 修改，右键可在此面新建草图`,
      };
      pickablesOverlayRef.current.push(fMesh);
      group.add(fMesh);

      if (isSel) {
        const edgeLine = new THREE.LineSegments(
          new THREE.EdgesGeometry(fGeo),
          new THREE.LineBasicMaterial({ color: '#1d4ed8' }),
        );
        edgeLine.position.copy(fMesh.position);
        edgeLine.rotation.copy(fMesh.rotation);
        group.add(edgeLine);
      }
    }

    // 型腔底面、型腔四壁面、圆孔内圆柱壁面/盲孔底面、凸台顶面/侧面（在「面」模式下全部独立可点选/右键建草图/交由 AI 修改！）
    for (const feat of part.features) {
      if (!feat.enabled || feat.sketch_plane_is_side) continue;
      if (feat.type === 'hole' && feat.diameter) {
        const r = feat.diameter / 2;
        const dep = Math.min(lz, feat.depth);
        const isThroughHole = Boolean(feat.through || dep >= lz - 0.15);
        const [hx, , hz] = toThree(feat.x, feat.y, 0);

        // 1) 圆孔内部圆柱壁面（使用 BackSide 让射线直击可见内凹圆柱面，绝不挡住孔底圆面！）
        const hwRefId = `face_hole_wall_${feat.id}`;
        const hwSel = selectedGeomIds.has(hwRefId);
        const hwGeo = new THREE.CylinderGeometry(r - 0.12, r - 0.12, dep, 36, 1, true);
        const hwMesh = new THREE.Mesh(
          hwGeo,
          new THREE.MeshBasicMaterial({
            color: hwSel ? '#2563eb' : '#06b6d4',
            transparent: true,
            opacity: hwSel ? 0.48 : pickFilter === 'face' ? 0.12 : 0.002,
            side: THREE.BackSide,
            depthWrite: false,
          }),
        );
        hwMesh.position.set(hx, -dep / 2, hz);
        hwMesh.userData = {
          geomRef: {
            id: hwRefId,
            kind: 'face',
            label: `${feat.name} 孔内壁 (Ø${feat.diameter})`,
            position: [feat.x, feat.y, -dep / 2],
            normal: [1, 0, 0],
            size_hint: `Ø${feat.diameter} × 深${feat.depth}mm · ${isThroughHole ? '通孔' : '盲孔'}`,
            linked_feature_id: feat.id,
          } as SelectedGeomRef,
          pickPriority: 14,
          hoverTitle: `孔内圆柱壁面：${feat.name}`,
          hoverSubtitle: `Ø${feat.diameter} × 深${feat.depth}mm · 单击选中可用 AI 改孔径/位置/螺旋镗孔`,
        };
        pickablesOverlayRef.current.push(hwMesh);
        group.add(hwMesh);

        // 2) 盲孔底面（支持选中改深度/打穿通孔，或在此孔底新建草图打台阶孔）
        if (!isThroughHole) {
          const hbRefId = `face_hole_bottom_${feat.id}`;
          const hbSel = selectedGeomIds.has(hbRefId);
          const hbGeo = new THREE.CircleGeometry(Math.max(0.8, r - 0.14), 32);
          hbGeo.rotateX(-Math.PI / 2);
          const hbMesh = new THREE.Mesh(
            hbGeo,
            new THREE.MeshBasicMaterial({
              color: hbSel ? '#2563eb' : '#06b6d4',
              transparent: true,
              opacity: hbSel ? 0.52 : pickFilter === 'face' ? 0.15 : 0.002,
              side: THREE.DoubleSide,
              depthWrite: false,
            }),
          );
          hbMesh.position.set(hx, -dep + 0.12, hz);
          hbMesh.userData = {
            geomRef: {
              id: hbRefId,
              kind: 'face',
              label: `${feat.name} 盲孔底面 (Z=-${dep})`,
              position: [feat.x, feat.y, -dep],
              normal: [0, 0, 1],
              size_hint: `Ø${feat.diameter}mm · 深${feat.depth}mm`,
              linked_feature_id: feat.id,
            } as SelectedGeomRef,
            sketchPlane: {
              id: hbRefId,
              label: `${feat.name} 盲孔底面 (Z=-${dep})`,
              zOffset: -dep,
              boundsX: [feat.x - r, feat.x + r],
              boundsY: [feat.y - r, feat.y + r],
              linkedFeatureId: feat.id,
            } as SketchPlaneContext,
            pickPriority: 14,
            hoverTitle: `盲孔底面：${feat.name} (Z=-${dep})`,
            hoverSubtitle: `单击让 AI 改深度或打穿通孔，右键可在此孔底新建草图打台阶孔`,
          };
          pickablesOverlayRef.current.push(hbMesh);
          group.add(hbMesh);
        }
      } else if ((feat.type === 'pocket' || feat.type === 'slot') && feat.length && feat.width) {
        const _hasPolyPts = !!(feat.polygon_points && feat.polygon_points.length >= 3);
        const dep = Math.min(lz - 0.1, feat.depth);
        const [px, , pz] = toThree(feat.x, feat.y, 0);
        const hw = feat.length / 2;
        const hh = feat.width / 2;
        const refId = `face_pocket_${feat.id}`;
        const isSel = selectedGeomIds.has(refId);
        const pGeo = _hasPolyPts
          ? (() => { const g0 = new THREE.ShapeGeometry(createPolygonShapeCCW(feat.sketch_clipped ? clipPolygonToPartRect(feat.polygon_points!, lx, ly) : feat.polygon_points!, feat.x, feat.y), 20); g0.rotateX(-Math.PI / 2); return g0; })()
          : new THREE.PlaneGeometry(Math.max(2, feat.length - 0.6), Math.max(2, feat.width - 0.6));
        if (!_hasPolyPts) pGeo.rotateX(-Math.PI / 2);
        const pMesh = new THREE.Mesh(
          pGeo,
          new THREE.MeshBasicMaterial({
            color: isSel ? '#2563eb' : '#06b6d4',
            transparent: true,
            opacity: isSel ? 0.38 : pickFilter === 'face' ? 0.08 : 0.002,
            side: THREE.DoubleSide,
            depthWrite: false,
          }),
        );
        pMesh.position.set(px, -dep + 0.14, pz);
        pMesh.userData = {
          geomRef: {
            id: refId,
            kind: 'face',
            label: `${feat.name}底面 (Z=-${dep})`,
            position: [feat.x, feat.y, -dep],
            normal: [0, 0, 1],
            size_hint: `${feat.length}×${feat.width}mm`,
            linked_feature_id: feat.id,
          } as SelectedGeomRef,
          sketchPlane: {
            id: refId,
            label: `${feat.name}底面 (Z=-${dep})`,
            zOffset: -dep,
            boundsX: [feat.x - hw, feat.x + hw],
            boundsY: [feat.y - hh, feat.y + hh],
            linkedFeatureId: feat.id,
          } as SketchPlaneContext,
          pickPriority: 16,
          hoverTitle: `型腔底面：${feat.name} (Z=-${dep})`,
          hoverSubtitle: `可在此面新建草图继续向下掏孔/子型腔，或让 AI 修改`,
        };
        pickablesOverlayRef.current.push(pMesh);
        group.add(pMesh);
        if (isSel) {
          const flEdge = new THREE.LineSegments(
            new THREE.EdgesGeometry(pGeo),
            new THREE.LineBasicMaterial({ color: '#1d4ed8' }),
          );
          flEdge.position.copy(pMesh.position);
          flEdge.rotation.copy(pMesh.rotation);
          group.add(flEdge);
        }

        // 型腔 4 个竖直内壁面（朝内 FrontSide，避免近处背向侧壁遮挡视线与射线）
        const innerWalls: Array<{
          key: string;
          label: string;
          w: number;
          pos: [number, number, number];
          rotY: number;
          normal: [number, number, number];
        }> = [
          { key: 'front', label: '前内壁', w: Math.round(Math.max(2, feat.length - 0.6) * 100) / 100, pos: [px, -dep / 2, pz + hh - 0.08], rotY: Math.PI, normal: [0, 1, 0] },
          { key: 'back', label: '后内壁', w: Math.round(Math.max(2, feat.length - 0.6) * 100) / 100, pos: [px, -dep / 2, pz - hh + 0.08], rotY: 0, normal: [0, -1, 0] },
          { key: 'left', label: '左内壁', w: Math.round(Math.max(2, feat.width - 0.6) * 100) / 100, pos: [px - hw + 0.08, -dep / 2, pz], rotY: Math.PI / 2, normal: [1, 0, 0] },
          { key: 'right', label: '右内壁', w: Math.round(Math.max(2, feat.width - 0.6) * 100) / 100, pos: [px + hw - 0.08, -dep / 2, pz], rotY: -Math.PI / 2, normal: [-1, 0, 0] },
        ];
        for (const iw of (feat.type === 'slot' || _hasPolyPts ? [] : innerWalls)) {
          const wRefId = `face_pocket_wall_${feat.id}`;  // 整圈侧壁：4 面共用同一个 geomRef（点击任意一面 = 选中整圈侧壁）
          const wSel = selectedGeomIds.has(wRefId);
          const wGeo = new THREE.PlaneGeometry(iw.w, Math.max(1, dep - 0.2));
          const wMesh = new THREE.Mesh(
            wGeo,
            new THREE.MeshBasicMaterial({
              color: wSel ? '#2563eb' : '#06b6d4',
              transparent: true,
              opacity: wSel ? 0.42 : pickFilter === 'face' ? 0.08 : 0.002,
              side: THREE.FrontSide,
              depthWrite: false,
            }),
          );
          wMesh.position.set(iw.pos[0], iw.pos[1], iw.pos[2]);
          wMesh.rotation.set(0, iw.rotY, 0);
          wMesh.userData = {
            geomRef: {
              id: wRefId,
              kind: 'face',
              label: `${feat.name} 型腔整圈侧壁`,
              position: [feat.x, feat.y, -dep / 2],
              normal: iw.normal,
              size_hint: `壁宽 ${iw.w} × 深 ${dep}mm`,
              linked_feature_id: feat.id,
            } as SelectedGeomRef,
            pickPriority: 16,
            hoverTitle: `型腔侧壁（整圈）：${feat.name} ${iw.label}`,
            hoverSubtitle: `壁宽 ${iw.w} × 深 ${dep}mm · 单击让 AI 改型腔尺寸或精修余量`,
          };
          pickablesOverlayRef.current.push(wMesh);
          group.add(wMesh);
          if (wSel) {
            const wEdges = new THREE.LineSegments(new THREE.EdgesGeometry(wGeo), new THREE.LineBasicMaterial({ color: '#1d4ed8' }));
            wEdges.position.copy(wMesh.position);
            wEdges.rotation.copy(wMesh.rotation);
            group.add(wEdges);
          }
        }
      } else if (feat.type === 'boss' && feat.depth > 0.1) {
        const bw = feat.diameter ?? feat.length ?? 20;
        const bh = feat.diameter ?? feat.width ?? 20;
        const [px, , pz] = toThree(feat.x, feat.y, 0);
        const refId = `face_boss_${feat.id}`;
        const isSel = selectedGeomIds.has(refId);
        const bGeo =
          feat.boss_shape === 'circle'
            ? new THREE.CircleGeometry(bw / 2, 32)
            : new THREE.PlaneGeometry(bw, bh);
        bGeo.rotateX(-Math.PI / 2);
        const bMesh = new THREE.Mesh(
          bGeo,
          new THREE.MeshBasicMaterial({
            color: isSel ? '#2563eb' : '#06b6d4',
            transparent: true,
            opacity: isSel ? 0.38 : pickFilter === 'face' ? 0.1 : 0.004,
            side: THREE.DoubleSide,
            depthWrite: false,
          }),
        );
        bMesh.position.set(px, feat.depth + 0.14, pz);
        bMesh.userData = {
          geomRef: {
            id: refId,
            kind: 'face',
            label: `${feat.name}顶面 (Z=+${feat.depth})`,
            position: [feat.x, feat.y, feat.depth],
            normal: [0, 0, 1],
            size_hint: feat.boss_shape === 'circle' ? `Ø${bw}mm` : `${bw}×${bh}mm`,
            linked_feature_id: feat.id,
          } as SelectedGeomRef,
          sketchPlane: {
            id: refId,
            label: `${feat.name}顶面 (Z=+${feat.depth})`,
            zOffset: feat.depth,
            boundsX: [feat.x - bw / 2, feat.x + bw / 2],
            boundsY: [feat.y - bh / 2, feat.y + bh / 2],
            linkedFeatureId: feat.id,
          } as SketchPlaneContext,
          pickPriority: 18,
          hoverTitle: `凸台顶面：${feat.name} (Z=+${feat.depth})`,
          hoverSubtitle: `单击选中让 AI 修改，右键可在此凸台顶面新建草图打孔`,
        };
        pickablesOverlayRef.current.push(bMesh);
        group.add(bMesh);

        // 凸台侧面（外圆柱壁或四侧壁）
        const bwRefId = `face_boss_wall_${feat.id}`;
        const bwSel = selectedGeomIds.has(bwRefId);
        const sideGeo =
          feat.boss_shape === 'circle'
            ? new THREE.CylinderGeometry(bw / 2 + 0.12, bw / 2 + 0.12, feat.depth, 36, 1, true)
            : new THREE.BoxGeometry(bw + 0.25, feat.depth, bh + 0.25);
        const sideMesh = new THREE.Mesh(
          sideGeo,
          new THREE.MeshBasicMaterial({
            color: bwSel ? '#2563eb' : '#06b6d4',
            transparent: true,
            opacity: bwSel ? 0.36 : pickFilter === 'face' ? 0.08 : 0.002,
            side: THREE.FrontSide,
            depthWrite: false,
          }),
        );
        sideMesh.position.set(px, feat.depth / 2, pz);
        sideMesh.userData = {
          geomRef: {
            id: bwRefId,
            kind: 'face',
            label: `${feat.name}侧面 (高${feat.depth})`,
            position: [feat.x, feat.y, feat.depth / 2],
            size_hint: feat.boss_shape === 'circle' ? `Ø${bw} × 高${feat.depth}mm` : `${bw}×${bh} × 高${feat.depth}mm`,
            linked_feature_id: feat.id,
          } as SelectedGeomRef,
          pickPriority: 18,
          hoverTitle: `凸台侧面：${feat.name}`,
          hoverSubtitle: `高 ${feat.depth}mm · 单击让 AI 改凸台尺寸/高度`,
        };
        pickablesOverlayRef.current.push(sideMesh);
        group.add(sideMesh);
      }
    }

    // 8b. 4 条顶面外棱边（顶前/顶后/顶左/顶右）+ 孔口圆边（支持单选/多选倒斜角 C 或让 AI 审查）
    if (part.part_shape === 'rectangular' || !part.part_shape) {
      const edgeDefs: Array<{
        key: string;
        label: string;
        start: [number, number, number];
        end: [number, number, number];
        len: number;
      }> = [
        { key: 'top_front', label: '顶前边 (Y=0)', start: [effCorners[0], 0, 0], end: [lx - effCorners[1], 0, 0], len: lx },
        { key: 'top_back', label: `顶后边 (Y=${ly})`, start: [effCorners[3], ly, 0], end: [lx - effCorners[2], ly, 0], len: lx },
        { key: 'top_left', label: '顶左边 (X=0)', start: [0, effCorners[0], 0], end: [0, ly - effCorners[3], 0], len: ly },
        { key: 'top_right', label: `顶右边 (X=${lx})`, start: [lx, effCorners[1], 0], end: [lx, ly - effCorners[2], 0], len: ly },
        { key: 'bottom_front', label: `底前边 (Z=-${lz})`, start: [effCorners[0], 0, -lz], end: [lx - effCorners[1], 0, -lz], len: lx },
        { key: 'bottom_back', label: `底后边 (Z=-${lz})`, start: [effCorners[3], ly, -lz], end: [lx - effCorners[2], ly, -lz], len: lx },
        { key: 'bottom_left', label: `底左边 (Z=-${lz})`, start: [0, effCorners[0], -lz], end: [0, ly - effCorners[3], -lz], len: ly },
        { key: 'bottom_right', label: `底右边 (Z=-${lz})`, start: [lx, effCorners[1], -lz], end: [lx, ly - effCorners[2], -lz], len: ly },
      ];

      const getEdgeR = (key: string): number => {
        const tef = part.top_edge_fillets ?? {};
        if (Object.keys(tef).length > 0 && tef[key] != null) return tef[key];
        return part.top_fillet ?? 0;
      };
      for (const ed of edgeDefs) {
        const refId = `edge_${ed.key}`;
        const isSel = selectedGeomIds.has(refId);
        const curC = getEdgeC(ed.key);
        const curR = getEdgeR(ed.key);
        const [x1, y1, z1] = toThree(ed.start[0], ed.start[1], ed.start[2]);
        const [x2, y2, z2] = toThree(ed.end[0], ed.end[1], ed.end[2]);
        const yOff = ed.key.startsWith('bottom_') ? -0.15 : 0.15;
        const p1 = new THREE.Vector3(x1, y1 + yOff, z1);
        const p2 = new THREE.Vector3(x2, y2 + yOff, z2);
        const segLen = p1.distanceTo(p2);
        if (segLen < 2) continue;

        const dir = new THREE.Vector3().subVectors(p2, p1).normalize();
        const mid = new THREE.Vector3().addVectors(p1, p2).multiplyScalar(0.5);
        const quat = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir);

        // 不可见宽容拾取管（r=1.8mm，轻松点中不费眼）
        const hitCyl = new THREE.Mesh(
          new THREE.CylinderGeometry(0.5, 0.5, segLen, 8),
          new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.001, depthWrite: false }),
        );
        hitCyl.position.copy(mid);
        hitCyl.quaternion.copy(quat);
        const curEdgeDesc = curR > 0.15 ? `圆润 R${curR}` : `斜角 C${curC}`;
        hitCyl.userData = {
          geomRef: {
            id: refId,
            kind: 'edge',
            label: ed.label,
            position: [(ed.start[0] + ed.end[0]) / 2, (ed.start[1] + ed.end[1]) / 2, 0],
            size_hint: `长 ${ed.len}mm · 当前 ${curEdgeDesc}`,
            current_chamfer: curC,
            current_fillet: curR,
          } as SelectedGeomRef,
          pickPriority: 15,
          hoverTitle: `棱边：${ed.label}`,
          hoverSubtitle: `长 ${ed.len}mm · 当前 ${curEdgeDesc} · 可选倒 R 圆润角或 C 斜角`,
        };
        pickablesOverlayRef.current.push(hitCyl);
        group.add(hitCyl);

        // 可见高亮管（选中时亮蓝，切到「边」过滤模式时淡琥珀提示所有可选边）
        if (isSel || pickFilter === 'edge') {
          const visCyl = new THREE.Mesh(
            new THREE.CylinderGeometry(isSel ? 0.40 : 0.25, isSel ? 0.40 : 0.25, segLen, 10),
            new THREE.MeshBasicMaterial({
              color: isSel ? '#2563eb' : '#f59e0b',
              transparent: true,
              opacity: isSel ? 0.95 : 0.55,
            }),
          );
          visCyl.position.copy(mid);
          visCyl.quaternion.copy(quat);
          group.add(visCyl);
        }
      }

      // 8c. 4 个外竖直棱角（左下 FL / 右下 FR / 右上 BR / 左上 BL）：支持单选/多选独立倒 R 圆角！
      const cornerDefs: Array<{
        key: 'fl' | 'fr' | 'br' | 'bl';
        label: string;
        cx: number;
        cy: number;
        r: number;
      }> = [
        { key: 'fl', label: '左下角 (X=0, Y=0)', cx: 0, cy: 0, r: effCorners[0] },
        { key: 'fr', label: `右下角 (X=${lx}, Y=0)`, cx: lx, cy: 0, r: effCorners[1] },
        { key: 'br', label: `右上角 (X=${lx}, Y=${ly})`, cx: lx, cy: ly, r: effCorners[2] },
        { key: 'bl', label: `左上角 (X=0, Y=${ly})`, cx: 0, cy: ly, r: effCorners[3] },
      ];

      for (const cd of cornerDefs) {
        const refId = `corner_${cd.key}`;
        const isSel = selectedGeomIds.has(refId);
        // 若该角已有圆角 R，把拾取节点放在真实圆弧中点处，视觉更精准
        const inset = cd.r > 0.2 ? cd.r * 0.293 : 0;
        const px = cd.cx === 0 ? inset : lx - inset;
        const py = cd.cy === 0 ? inset : ly - inset;
        const [tx, , tz] = toThree(px, py, 0);

        const cornerHit = new THREE.Mesh(
          new THREE.CylinderGeometry(0.85, 0.85, lz + 1.5, 12),
          new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.001, depthWrite: false }),
        );
        cornerHit.position.set(tx, -lz / 2, tz);
        cornerHit.userData = {
          geomRef: {
            id: refId,
            kind: 'corner',
            label: cd.label,
            position: [cd.cx, cd.cy, 0],
            size_hint: `当前倒圆角 R${cd.r}`,
            current_fillet: cd.r,
          } as SelectedGeomRef,
          pickPriority: 12,
          hoverTitle: `棱角：${cd.label}`,
          hoverSubtitle: `当前 R${cd.r} · 单击/多选可让 AI 单独给这几个角倒圆角 R`,
        };
        pickablesOverlayRef.current.push(cornerHit);
        group.add(cornerHit);

        if (isSel || pickFilter === 'corner' || pickFilter === 'edge') {
          const visPillar = new THREE.Mesh(
            new THREE.CylinderGeometry(isSel ? 0.50 : 0.35, isSel ? 0.50 : 0.35, lz + 0.6, 12),
            new THREE.MeshBasicMaterial({
              color: isSel ? '#2563eb' : '#10b981',
              transparent: true,
              opacity: isSel ? 0.95 : 0.62,
            }),
          );
          visPillar.position.set(tx, -lz / 2, tz);
          group.add(visPillar);

          const topDot = new THREE.Mesh(
            new THREE.SphereGeometry(isSel ? 1.0 : 0.7, 14, 14),
            new THREE.MeshBasicMaterial({ color: isSel ? '#1d4ed8' : '#059669' }),
          );
          topDot.position.set(tx, 0.5, tz);
          group.add(topDot);
        }
      }
    }

    // 8d. 孔口圆边 / 盲孔底边 / 型腔顶口边 / 型腔内圆角 / 凸台顶口边 / 圆形外圆边（全部支持单选 & 多选）
    for (const feat of part.features) {
      if (!feat.enabled || feat.sketch_plane_is_side) continue;
      if (feat.type === 'hole' && feat.diameter) {
        const refId = `edge_hole_${feat.id}`;
        const isSel = selectedGeomIds.has(refId);
        const [hx, , hz] = toThree(feat.x, feat.y, 0);
        const torGeo = new THREE.TorusGeometry(feat.diameter / 2, isSel ? 0.35 : 0.30, 10, 36);
        torGeo.rotateX(Math.PI / 2);
        const torMesh = new THREE.Mesh(
          torGeo,
          new THREE.MeshBasicMaterial({
            color: isSel ? '#2563eb' : '#f59e0b',
            transparent: true,
            opacity: isSel ? 0.95 : pickFilter === 'edge' ? 0.68 : 0.002,
          }),
        );
        torMesh.position.set(hx, 0.25, hz);
        const holeEdgeTag =
          (feat.top_fillet ?? 0) > 0.15 ? `圆润 R${feat.top_fillet}` : `斜角 C${feat.chamfer ?? 0}`;
        torMesh.userData = {
          geomRef: {
            id: refId,
            kind: 'edge',
            label: `${feat.name} 孔口边 (Ø${feat.diameter})`,
            position: [feat.x, feat.y, 0],
            size_hint: `当前孔口 ${holeEdgeTag}`,
            current_chamfer: feat.chamfer ?? 0,
            current_fillet: feat.top_fillet ?? 0,
            linked_feature_id: feat.id,
          } as SelectedGeomRef,
          pickPriority: 11,
          hoverTitle: `孔口圆边：${feat.name}`,
          hoverSubtitle: `当前 ${holeEdgeTag} · 支持倒 R 圆润角或 C45° 斜角`,
        };
        pickablesOverlayRef.current.push(torMesh);
        group.add(torMesh);

        // 盲孔底部圆边
        const dep = Math.min(lz, feat.depth);
        if (!feat.through && dep < lz - 0.15) {
          const botRefId = `edge_hole_bottom_${feat.id}`;
          const botSel = selectedGeomIds.has(botRefId);
          const bTorGeo = new THREE.TorusGeometry(Math.max(0.5, feat.diameter / 2 - 0.1), botSel ? 0.35 : 0.30, 8, 32);
          bTorGeo.rotateX(Math.PI / 2);
          const bTor = new THREE.Mesh(
            bTorGeo,
            new THREE.MeshBasicMaterial({
              color: botSel ? '#2563eb' : '#f59e0b',
              transparent: true,
              opacity: botSel ? 0.95 : pickFilter === 'edge' ? 0.52 : 0.002,
            }),
          );
          bTor.position.set(hx, -dep + 0.18, hz);
          bTor.userData = {
            geomRef: {
              id: botRefId,
              kind: 'edge',
              label: `${feat.name} 孔底圆边`,
              position: [feat.x, feat.y, -dep],
              size_hint: `Ø${feat.diameter}mm · 深${feat.depth}mm`,
              linked_feature_id: feat.id,
            } as SelectedGeomRef,
            pickPriority: 13,
            hoverTitle: `孔底圆边：${feat.name}`,
            hoverSubtitle: `位于 Z=-${dep}mm · 可选中检查或修改孔底倒角/深度`,
          };
          pickablesOverlayRef.current.push(bTor);
          group.add(bTor);
        }
      } else if ((feat.type === 'pocket' || feat.type === 'slot') && feat.length && feat.width) {
        const _hasPolyPts = !!(feat.polygon_points && feat.polygon_points.length >= 3);
        const hw = feat.length / 2;
        const hh = feat.width / 2;
        const dep = Math.min(lz - 0.1, feat.depth);
        const pkCorners: Array<{ key: 'fl' | 'fr' | 'br' | 'bl'; label: string; cx: number; cy: number }> = [
          { key: 'fl', label: '左前内角', cx: feat.x - hw, cy: feat.y - hh },
          { key: 'fr', label: '右前内角', cx: feat.x + hw, cy: feat.y - hh },
          { key: 'br', label: '右后内角', cx: feat.x + hw, cy: feat.y + hh },
          { key: 'bl', label: '左后内角', cx: feat.x - hw, cy: feat.y + hh },
        ];
        // 型腔 4 个内竖直圆角（在「角」模式高亮绿柱，选中亮蓝）
        const rIn = Math.min(feat.corner_radius ?? 0, hw * 0.45, hh * 0.45);
        // slot 的圆角弧用真实 corner_radius → 直线顶口边也要按同样半径截断，否则直线会伸进圆弧里出现方角缺口
        const edgeTrim = feat.type === 'slot' ? Math.min(feat.corner_radius ?? 0, hw * 0.99, hh * 0.99) : rIn;
        // 长圆槽（slot）两端是半圆弧，没有「4 个内角」：别建内角拾取体，否则点槽口边会误选成内角
        for (const pc of (feat.type === 'slot' || _hasPolyPts ? [] : pkCorners)) {
          const cRefId = `corner_pocket_${feat.id}_${pc.key}`;
          const cSel = selectedGeomIds.has(cRefId);
          const inset = rIn > 0.2 ? rIn * 0.293 : 0;
          const pxIn = pc.cx < feat.x ? pc.cx + inset : pc.cx - inset;
          const pyIn = pc.cy < feat.y ? pc.cy + inset : pc.cy - inset;
          const [tx, , tz] = toThree(pxIn, pyIn, 0);
          const cHit = new THREE.Mesh(
            new THREE.CylinderGeometry(0.75, 0.75, dep + 0.6, 10),
            new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.001, depthWrite: false }),
          );
          cHit.position.set(tx, -dep / 2, tz);
          cHit.userData = {
            geomRef: {
              id: cRefId,
              kind: 'corner',
              label: `${feat.name} ${pc.label}`,
              position: [pxIn, pyIn, 0],
              size_hint: `当前内 R 角 R${feat.corner_radius}`,
              current_fillet: feat.corner_radius,
              linked_feature_id: feat.id,
            } as SelectedGeomRef,
            pickPriority: 12,
            hoverTitle: `型腔内角：${feat.name} ${pc.label}`,
            hoverSubtitle: `当前内圆角 R${feat.corner_radius} · 单击/多选可让 AI 改内 R 角防震刀`,
          };
          pickablesOverlayRef.current.push(cHit);
          group.add(cHit);
          if (cSel || pickFilter === 'corner') {
            const cVis = new THREE.Mesh(
              new THREE.CylinderGeometry(cSel ? 0.45 : 0.30, cSel ? 0.45 : 0.30, dep + 0.4, 10),
              new THREE.MeshBasicMaterial({ color: cSel ? '#2563eb' : '#10b981', transparent: true, opacity: cSel ? 0.95 : 0.65 }),
            );
            cVis.position.set(tx, -dep / 2, tz);
            group.add(cVis);
          }
        }

        // 型腔顶口 4 条边（支持选边加去毛刺倒斜角 C）
        const pkEdges: Array<{ key: string; label: string; a: [number, number]; b: [number, number] }> = [
          { key: 'front', label: '顶口前边', a: [feat.x - hw + edgeTrim, feat.y - hh], b: [feat.x + hw - edgeTrim, feat.y - hh] },
          { key: 'back', label: '顶口后边', a: [feat.x - hw + edgeTrim, feat.y + hh], b: [feat.x + hw - edgeTrim, feat.y + hh] },
          { key: 'left', label: '顶口左边', a: [feat.x - hw, feat.y - hh + edgeTrim], b: [feat.x - hw, feat.y + hh - edgeTrim] },
          { key: 'right', label: '顶口右边', a: [feat.x + hw, feat.y - hh + edgeTrim], b: [feat.x + hw, feat.y + hh - edgeTrim] },
        ];
        for (const pe of (feat.type === 'slot' || _hasPolyPts ? [] : pkEdges)) {
          const eRefId = `edge_pocket_rim_${feat.id}`;  // 顶口整圈边：4 直边 + 4 圆角弧边共用一个 geomRef
          const eSel = selectedGeomIds.has(eRefId);
          const [ax, , az] = toThree(pe.a[0], pe.a[1], 0);
          const [bxp, , bzp] = toThree(pe.b[0], pe.b[1], 0);
          const v1 = new THREE.Vector3(ax, 0.22, az);
          const v2 = new THREE.Vector3(bxp, 0.22, bzp);
          const slen = v1.distanceTo(v2);
          if (slen < 2) continue;
          const dir = new THREE.Vector3().subVectors(v2, v1).normalize();
          const mid = new THREE.Vector3().addVectors(v1, v2).multiplyScalar(0.5);
          const quat = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir);
          const eHit = new THREE.Mesh(
            new THREE.CylinderGeometry(0.5, 0.5, slen, 8),
            new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.001, depthWrite: false }),
          );
          eHit.position.copy(mid);
          eHit.quaternion.copy(quat);
          eHit.userData = {
            geomRef: {
              id: eRefId,
              kind: 'edge',
              label: `${feat.name} 顶口整圈边`,
              position: [(pe.a[0] + pe.b[0]) / 2, (pe.a[1] + pe.b[1]) / 2, 0],
              size_hint: `长 ${Math.round(slen * 10) / 10}mm · 当前倒角 C${feat.chamfer ?? 0}`,
              current_chamfer: feat.chamfer ?? 0,
              linked_feature_id: feat.id,
            } as SelectedGeomRef,
            pickPriority: 11,
            hoverTitle: `型腔顶边（整圈）：${feat.name} ${pe.label}`,
            hoverSubtitle: `当前倒角 C${feat.chamfer ?? 0} · 单击/多选可让 AI 倒斜角或修改`,
          };
          pickablesOverlayRef.current.push(eHit);
          group.add(eHit);
          if (eSel || pickFilter === 'edge') {
            const eVis = new THREE.Mesh(
              new THREE.CylinderGeometry(eSel ? 0.35 : 0.25, eSel ? 0.35 : 0.25, slen, 8),
              new THREE.MeshBasicMaterial({ color: eSel ? '#2563eb' : '#f59e0b', transparent: true, opacity: eSel ? 0.95 : 0.58 }),
            );
            eVis.position.copy(mid);
            eVis.quaternion.copy(quat);
            group.add(eVis);
          }
        }

        // 长圆槽两端的圆角弧边：slot 的圆角端没有直线「顶口边」，之前点它只能点到内壁 → 补 4 段弧顶边拾取
        if (feat.type === 'slot' && !_hasPolyPts) {
          const rc = Math.min(feat.corner_radius ?? 0, hh * 0.99, hw * 0.99);
          if (rc > 0.15) {
            // 整圈连续顶口边（4 直边 + 4 圆角弧一次成环）→ 单个 TubeGeometry，无拼接缝
            const loopPts: THREE.Vector3[] = [];
            const addLoopPt = (px: number, py: number) => {
              const [lpx, , lpz] = toThree(px, py, 0);
              loopPts.push(new THREE.Vector3(lpx, 0.22, lpz));
            };
            const xl = feat.x - hw, xr = feat.x + hw, yf = feat.y - hh, yb = feat.y + hh;
            addLoopPt(xl + rc, yf); addLoopPt(xr - rc, yf);
            for (let i = 1; i <= 12; i++) { const a = -Math.PI / 2 + (Math.PI / 2) * (i / 12); addLoopPt(xr - rc + rc * Math.cos(a), yf + rc + rc * Math.sin(a)); }
            addLoopPt(xr, yb - rc);
            for (let i = 1; i <= 12; i++) { const a = (Math.PI / 2) * (i / 12); addLoopPt(xr - rc + rc * Math.cos(a), yb - rc + rc * Math.sin(a)); }
            addLoopPt(xl + rc, yb);
            for (let i = 1; i <= 12; i++) { const a = Math.PI / 2 + (Math.PI / 2) * (i / 12); addLoopPt(xl + rc + rc * Math.cos(a), yb - rc + rc * Math.sin(a)); }
            addLoopPt(xl, yf + rc);
            for (let i = 1; i <= 11; i++) { const a = Math.PI + (Math.PI / 2) * (i / 12); addLoopPt(xl + rc + rc * Math.cos(a), yf + rc + rc * Math.sin(a)); }
            const loopCurve = new THREE.CatmullRomCurve3(loopPts, true, 'centripetal');
            const loopSel = selectedGeomIds.has(`edge_pocket_rim_${feat.id}`);
            const loopMesh = new THREE.Mesh(
              new THREE.TubeGeometry(loopCurve, 260, 0.35, 6, true),
              new THREE.MeshBasicMaterial({
                color: loopSel ? '#2563eb' : '#f59e0b',
                transparent: true,
                opacity: loopSel ? 0.95 : pickFilter === 'edge' ? 0.68 : 0.002,
              }),
            );
            loopMesh.userData = {
              geomRef: {
                id: `edge_pocket_rim_${feat.id}`,
                kind: 'edge',
                label: `${feat.name} 顶口整圈边`,
                position: [feat.x, feat.y, 0],
                size_hint: `整圈 · R${rc} · 当前倒角 C${feat.chamfer ?? 0}`,
                current_chamfer: feat.chamfer ?? 0,
                linked_feature_id: feat.id,
              } as SelectedGeomRef,
              pickPriority: 11,
              hoverTitle: `型腔顶边（整圈）：${feat.name}`,
              hoverSubtitle: `整圈连续圆角 R${rc} · 单击/多选可让 AI 倒斜角或修改`,
            };
            pickablesOverlayRef.current.push(loopMesh);
            group.add(loopMesh);
          }

          // slot 整圈内壁：沿圆角矩形轮廓向下挤出的 ribbon，一整张面（无拼接缝）
          if (rc > 0.15) {
            const wLoop: Array<[number, number]> = [];
            const addW = (px: number, py: number) => { wLoop.push([px, py]); };
            const wIn = 0.08, rcw = Math.max(0.05, rc - wIn); const xl2 = feat.x - hw + wIn, xr2 = feat.x + hw - wIn, yf2 = feat.y - hh + wIn, yb2 = feat.y + hh - wIn;
            addW(xl2 + rcw, yf2); addW(xr2 - rcw, yf2);
            for (let i = 1; i <= 12; i++) { const a = -Math.PI / 2 + (Math.PI / 2) * (i / 12); addW(xr2 - rcw + rcw * Math.cos(a), yf2 + rcw + rcw * Math.sin(a)); }
            addW(xr2, yb2 - rcw);
            for (let i = 1; i <= 12; i++) { const a = (Math.PI / 2) * (i / 12); addW(xr2 - rcw + rcw * Math.cos(a), yb2 - rcw + rcw * Math.sin(a)); }
            addW(xl2 + rcw, yb2);
            for (let i = 1; i <= 12; i++) { const a = Math.PI / 2 + (Math.PI / 2) * (i / 12); addW(xl2 + rcw + rcw * Math.cos(a), yb2 - rcw + rcw * Math.sin(a)); }
            addW(xl2, yf2 + rcw);
            for (let i = 1; i <= 11; i++) { const a = Math.PI + (Math.PI / 2) * (i / 12); addW(xl2 + rcw + rcw * Math.cos(a), yf2 + rcw + rcw * Math.sin(a)); }
            const wN = wLoop.length;
            const wPos: number[] = [];
            const wIdx: number[] = [];
            for (const [wx, wy] of wLoop) {
              const [txw, , tzw] = toThree(wx, wy, 0);
              wPos.push(txw, 0, tzw, txw, -dep, tzw);
            }
            for (let i = 0; i < wN; i++) {
              const a = i * 2, b = ((i + 1) % wN) * 2;
              wIdx.push(a, b, b + 1, a, b + 1, a + 1);
            }
            const wRibGeo = new THREE.BufferGeometry();
            wRibGeo.setAttribute('position', new THREE.Float32BufferAttribute(wPos, 3));
            wRibGeo.setIndex(wIdx);
            wRibGeo.computeVertexNormals();
            const wRibSel = selectedGeomIds.has(`face_pocket_wall_${feat.id}`);
            const wRibMesh = new THREE.Mesh(wRibGeo, new THREE.MeshBasicMaterial({
              color: wRibSel ? '#2563eb' : '#06b6d4',
              transparent: true,
              opacity: wRibSel ? 0.42 : pickFilter === 'face' ? 0.08 : 0.002,
              side: THREE.DoubleSide,
              depthWrite: false,
            }));
            wRibMesh.userData = {
              geomRef: {
                id: `face_pocket_wall_${feat.id}`,
                kind: 'face',
                label: `${feat.name} 型腔整圈侧壁`,
                position: [feat.x, feat.y, -dep / 2],
                normal: [0, 0, 1],
                size_hint: `整圈内壁 R${rcw} × 深 ${dep}mm`,
                linked_feature_id: feat.id,
              } as SelectedGeomRef,
              pickPriority: 16,
              hoverTitle: `型腔侧壁（整圈）：${feat.name}`,
              hoverSubtitle: `整圈连续内壁 R${rcw} × 深 ${dep}mm · 单击选中整圈侧壁`,
            };
            pickablesOverlayRef.current.push(wRibMesh);
            group.add(wRibMesh);
          }
        }
        if (_hasPolyPts) {
          const polyPts = feat.sketch_clipped ? clipPolygonToPartRect(feat.polygon_points!, lx, ly) : feat.polygon_points!;
          const dep2 = Math.min(lz - 0.1, feat.depth);
          let ccx = 0, ccy = 0;
          for (const [qx, qy] of polyPts) { ccx += qx; ccy += qy; }
          ccx /= polyPts.length; ccy /= polyPts.length;
          const shrunk = polyPts.map(([qx, qy]) => {
            const dx = qx - ccx, dy = qy - ccy;
            const dlen = Math.hypot(dx, dy) || 1;
            const fct = Math.max(0.2, 1 - 0.08 / dlen);
            return [ccx + dx * fct, ccy + dy * fct] as [number, number];
          });
          const wPos: number[] = [];
          const wIdx: number[] = [];
          for (const [qx, qy] of polyPts) {
            const [txq, , tzq] = toThree(qx, qy, 0);
            wPos.push(txq, 0, tzq, txq, -dep2, tzq);
          }
          for (let i = 0; i < polyPts.length; i++) { const a = i * 2, b = ((i + 1) % polyPts.length) * 2; wIdx.push(a, b, b + 1, a, b + 1, a + 1); }
          const wg = new THREE.BufferGeometry();
          wg.setAttribute('position', new THREE.Float32BufferAttribute(wPos, 3));
          wg.setIndex(wIdx); wg.computeVertexNormals();
          const pSel = selectedGeomIds.has(`face_pocket_wall_${feat.id}`);
          const wm = new THREE.Mesh(wg, new THREE.MeshBasicMaterial({ color: pSel ? '#2563eb' : '#06b6d4', transparent: true, opacity: pSel ? 0.42 : pickFilter === 'face' ? 0.08 : 0.002, side: THREE.DoubleSide, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -1 }));
          wm.userData = { geomRef: { id: `face_pocket_wall_${feat.id}`, kind: 'face', label: `${feat.name} 型腔整圈侧壁`, position: [feat.x, feat.y, -dep2 / 2], normal: [0, 0, 1], size_hint: `多边形内壁 × 深 ${dep2}mm`, linked_feature_id: feat.id } as SelectedGeomRef, pickPriority: 16, hoverTitle: `型腔侧壁（整圈）：${feat.name}`, hoverSubtitle: `多边形内壁 · 深 ${dep2}mm · 单击选中整圈侧壁` };
          pickablesOverlayRef.current.push(wm);
          group.add(wm);
          const rimPts = polyPts.map(([qx, qy]) => { const [txq, , tzq] = toThree(qx, qy, 0); return new THREE.Vector3(txq, 0.22, tzq); });
          const rimCurve = new THREE.CatmullRomCurve3(rimPts, true, 'centripetal');
          const rSel = selectedGeomIds.has(`edge_pocket_rim_${feat.id}`);
          const rm = new THREE.Mesh(new THREE.TubeGeometry(rimCurve, Math.max(24, polyPts.length * 2), 0.35, 6, true), new THREE.MeshBasicMaterial({ color: rSel ? '#2563eb' : '#f59e0b', transparent: true, opacity: rSel ? 0.95 : pickFilter === 'edge' ? 0.68 : 0.002 }));
          rm.userData = { geomRef: { id: `edge_pocket_rim_${feat.id}`, kind: 'edge', label: `${feat.name} 顶口整圈边`, position: [feat.x, feat.y, 0], size_hint: `多边形顶口整圈边`, current_chamfer: feat.chamfer ?? 0, linked_feature_id: feat.id } as SelectedGeomRef, pickPriority: 11, hoverTitle: `型腔顶边（整圈）：${feat.name}`, hoverSubtitle: `多边形顶口整圈边 · 单击/多选可让 AI 倒斜角或修改` };
          pickablesOverlayRef.current.push(rm);
          group.add(rm);
        }
      } else if (feat.type === 'boss' && feat.depth > 0.1) {
        const bw = feat.diameter ?? feat.length ?? 20;
        const [bxp, , bzp] = toThree(feat.x, feat.y, 0);
        if (feat.boss_shape === 'circle') {
          const bRefId = `edge_boss_${feat.id}`;
          const bSel = selectedGeomIds.has(bRefId);
          const btGeo = new THREE.TorusGeometry(bw / 2, bSel ? 0.35 : 0.30, 10, 32);
          btGeo.rotateX(Math.PI / 2);
          const btMesh = new THREE.Mesh(
            btGeo,
            new THREE.MeshBasicMaterial({
              color: bSel ? '#2563eb' : '#f59e0b',
              transparent: true,
              opacity: bSel ? 0.95 : pickFilter === 'edge' ? 0.65 : 0.002,
            }),
          );
          btMesh.position.set(bxp, feat.depth + 0.15, bzp);
          btMesh.userData = {
            geomRef: {
              id: bRefId,
              kind: 'edge',
              label: `${feat.name} 顶口圆边`,
              position: [feat.x, feat.y, feat.depth],
              size_hint: `Ø${bw}mm · 当前倒角 C${feat.chamfer ?? 0}`,
              current_chamfer: feat.chamfer ?? 0,
              linked_feature_id: feat.id,
            } as SelectedGeomRef,
            pickPriority: 11,
            hoverTitle: `凸台顶边：${feat.name}`,
            hoverSubtitle: `当前倒角 C${feat.chamfer ?? 0} · 单击/多选可让 AI 倒斜角`,
          };
          pickablesOverlayRef.current.push(btMesh);
          group.add(btMesh);
        }
      }
    }

    // 圆形零件外圆边 & 外圆柱面支持
    if (part.part_shape === 'circular') {
      const cRad = Math.min(lx, ly) / 2;
      const ocRefId = 'face_outer_cyl';
      const ocSel = selectedGeomIds.has(ocRefId);
      const ocGeo = new THREE.CylinderGeometry(cRad + 0.15, cRad + 0.15, lz, 40, 1, true);
      const ocMesh = new THREE.Mesh(
        ocGeo,
        new THREE.MeshBasicMaterial({
          color: ocSel ? '#2563eb' : '#06b6d4',
          transparent: true,
          opacity: ocSel ? 0.34 : pickFilter === 'face' ? 0.06 : 0.002,
          side: THREE.FrontSide,
          depthWrite: false,
        }),
      );
      ocMesh.position.set(bx, -lz / 2, bz);
      ocMesh.userData = {
        geomRef: { id: ocRefId, kind: 'face', label: `外圆柱面 (Ø${lx})`, position: [lx / 2, ly / 2, -lz / 2], size_hint: `Ø${lx} × 厚${lz}mm` } as SelectedGeomRef,
        pickPriority: 50,
        hoverTitle: `外圆柱面 Ø${lx}`,
        hoverSubtitle: `厚 ${lz}mm · 单击让 AI 改外径/厚度`,
      };
      pickablesOverlayRef.current.push(ocMesh);
      group.add(ocMesh);

      const oeRefId = 'edge_outer_top_circle';
      const oeSel = selectedGeomIds.has(oeRefId);
      const oeGeo = new THREE.TorusGeometry(cRad, oeSel ? 1.0 : 0.65, 10, 48);
      oeGeo.rotateX(Math.PI / 2);
      const oeMesh = new THREE.Mesh(
        oeGeo,
        new THREE.MeshBasicMaterial({ color: oeSel ? '#2563eb' : '#f59e0b', transparent: true, opacity: oeSel ? 0.95 : pickFilter === 'edge' ? 0.65 : 0.002 }),
      );
      oeMesh.position.set(bx, 0.2, bz);
      const circDesc = (part.top_fillet ?? 0) > 0.15 ? `圆润 R${part.top_fillet}` : `斜角 C${part.edge_chamfer ?? 0}`;
      oeMesh.userData = {
        geomRef: {
          id: oeRefId,
          kind: 'edge',
          label: `顶面外圆边 (Ø${lx})`,
          position: [lx / 2, ly / 2, 0],
          size_hint: `当前 ${circDesc}`,
          current_chamfer: part.edge_chamfer ?? 0,
          current_fillet: part.top_fillet ?? 0,
        } as SelectedGeomRef,
        pickPriority: 15,
        hoverTitle: `顶面外圆边 Ø${lx}`,
        hoverSubtitle: `当前 ${circDesc} · 支持倒 R 圆润角或 C45° 斜角`,
      };
      pickablesOverlayRef.current.push(oeMesh);
      group.add(oeMesh);
    }
    }

    pickablesRef.current = [...pickablesBaseRef.current, ...pickablesOverlayRef.current];
  }, [part, selectedFeatureIds, selectedGeomRefs, pickFilter, highlightedOpFeatureId, useDexelStock]);
  // 初始化 / 重建实时材料去除仿真引擎（仅当毛坯几何、原点或材料变化时重建）
  useEffect(() => {
    const simGroup = simStockGroupRef.current;
    if (!simGroup) return;

    while (simGroup.children.length > 0) {
      const child = simGroup.children[0];
      simGroup.remove(child);
    }
    if (stockSimRef.current) {
      stockSimRef.current.dispose();
      stockSimRef.current = null;
    }

    const [ox, oy] = getOriginOffset(part);
    const simulator = new StockSimulator(part, { ox, oy });
    stockSimRef.current = simulator;
    setSimReconcile(null);

    const mat = new THREE.MeshStandardMaterial({
      vertexColors: true,
      metalness: part.material_id === 'pom' ? 0.08 : 0.64,
      roughness: part.material_id === 'pom' ? 0.5 : 0.34,
      envMapIntensity: 1.15,
      side: THREE.DoubleSide,
    });
    const mesh = new THREE.Mesh(simulator.getGeometry(), mat);
    mesh.castShadow = false; // 省去每帧阴影深度渲染通道，大幅提速且凹槽光照更通透
    mesh.receiveShadow = false; // 避免阴影贴图纹素在密集切削高度场上产生锯齿马赛克闪烁
    mesh.visible = useDexelStock;
    simGroup.add(mesh);
    stockMeshRef.current = mesh;

    // 为所有启用圆孔构建 64 段高精度零穿透解析光滑孔壁、孔口封边环与动态光滑孔底（仅在刀具切入后按实时深度生长）
    const liners: Array<{
      featureId: string;
      r: number;
      maxDepth: number;
      through: boolean;
      wallMesh: THREE.Mesh;
      rimMesh: THREE.Mesh;
      floorMesh: THREE.Mesh;
      edgeRing: THREE.LineLoop;
    }> = [];
    const holeWallMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(0.18, 0.65, 0.49),
      metalness: part.material_id === 'pom' ? 0.08 : 0.62,
      roughness: part.material_id === 'pom' ? 0.48 : 0.28,
      envMapIntensity: 1.15,
      side: THREE.BackSide,
    });
    const holeFloorMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(0.24, 0.74, 0.50),
      metalness: part.material_id === 'pom' ? 0.08 : 0.62,
      roughness: part.material_id === 'pom' ? 0.48 : 0.30,
      envMapIntensity: 1.15,
      side: THREE.DoubleSide,
      polygonOffset: true,
      polygonOffsetFactor: -3,
      polygonOffsetUnits: -3,
    });
    const holeRimMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(0.34, 0.84, 0.53),
      metalness: part.material_id === 'pom' ? 0.08 : 0.62,
      roughness: part.material_id === 'pom' ? 0.48 : 0.34,
      envMapIntensity: 1.15,
      side: THREE.DoubleSide,
      polygonOffset: true,
      polygonOffsetFactor: -3,
      polygonOffsetUnits: -3,
    });
    const holeEdgeMat = new THREE.LineBasicMaterial({
      color: '#15803d',
      transparent: true,
      opacity: 0.42,
    });

    for (const f of part.features) {
      if (!f.enabled || f.sketch_plane_is_side || f.type !== 'hole' || !f.diameter || f.diameter <= 0.5) continue;
      const r = f.diameter / 2;
      // 略微内收 0.22mm 以彻底遮蔽高度场方格网格向内凸出的离散锯齿，实现 100% 零穿透光滑正圆孔壁与孔底
      const rWall = Math.max(0.4, r - 0.22);
      const hx = f.x - ox;
      const hz = -(f.y - oy);

      const wallGeo = new THREE.CylinderGeometry(rWall, rWall, 1, 64, 1, true);
      const wallMesh = new THREE.Mesh(wallGeo, holeWallMat);
      wallMesh.position.set(hx, -0.5, hz);
      wallMesh.visible = false;
      simGroup.add(wallMesh);

      const rimGeo = new THREE.RingGeometry(rWall, r + 0.82, 64);
      rimGeo.rotateX(-Math.PI / 2);
      const rimMesh = new THREE.Mesh(rimGeo, holeRimMat);
      rimMesh.position.set(hx, 0.04, hz);
      rimMesh.visible = false;
      simGroup.add(rimMesh);

      const floorGeo = new THREE.CircleGeometry(rWall + 0.05, 64);
      floorGeo.rotateX(-Math.PI / 2);
      const floorMesh = new THREE.Mesh(floorGeo, holeFloorMat);
      floorMesh.position.set(hx, -0.5, hz);
      floorMesh.visible = false;
      simGroup.add(floorMesh);

      const edgePts: THREE.Vector3[] = [];
      for (let k = 0; k < 64; k++) {
        const a = (k / 64) * Math.PI * 2;
        edgePts.push(new THREE.Vector3(hx + Math.cos(a) * rWall, 0.06, hz + Math.sin(a) * rWall));
      }
      const edgeRing = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(edgePts), holeEdgeMat);
      edgeRing.visible = false;
      simGroup.add(edgeRing);

      liners.push({
        featureId: f.id,
        r,
        maxDepth: f.through ? part.thickness_z : Math.min(part.thickness_z, f.depth),
        through: Boolean(f.through),
        wallMesh,
        rimMesh,
        floorMesh,
        edgeRing,
      });
    }
    simHoleLinersRef.current = liners;

    // 同步为所有型腔 / 槽（含圆弧槽、正多边形、矩形槽）构建高精度解析光滑侧壁衬套，彻底遮蔽正交网格斜边锯齿！
    const cavityLiners: Array<{
      featureId: string;
      maxDepth: number;
      through: boolean;
      wallMesh: THREE.Mesh;
      edgeRing: THREE.LineLoop;
      rimMesh: THREE.Mesh;
    }> = [];
    const cavityWallMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(0.22, 0.72, 0.50),
      metalness: part.material_id === 'pom' ? 0.08 : 0.62,
      roughness: part.material_id === 'pom' ? 0.48 : 0.3,
      envMapIntensity: 1.15,
      side: THREE.DoubleSide,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -2,
    });
    for (const f of part.features) {
      if (!f.enabled || f.sketch_plane_is_side || (f.type !== 'pocket' && f.type !== 'slot')) continue;
      let contourPts: Array<[number, number]> = [];
      if (f.polygon_points && f.polygon_points.length >= 3) {
        // sketch_clipped 的 polygon_points 带外扩清角段（超出工件）；仿真 liner 必须裁回工件矩形，
        // 与实体 CSG（clipPolygonToPartRect）一致，否则侧壁会悬空画到工件外（半圆型腔的 U 形尾巴）。
        contourPts = clipCavityLinerContour(f.polygon_points, f.sketch_clipped, part.length_x, part.width_y).map(
          ([px, py]) => [px - ox, -(py - oy)],
        );
      } else if (f.length && f.width) {
        const s = createRoundedRectShape(
          f.length,
          f.width,
          // 槽的 liner 轮廓必须与实体 CSG / 刀路一致：统一用设计 corner_radius
          // （腰形槽 corner_radius=槽宽/2；圆角矩形槽 corner_radius<槽宽/2）。
          // 旧版 slot 强行取 width/2 → corner_radius 较小的槽 liner 悬在切削边界外，槽端露锯齿/残料。
          f.corner_radius ?? 0,
        );
        // THREE.Shape.getPoints 会在弧段起止点产生重复点（实测 294 点里 2 对零长度边）→
        // 墙/rim 的退化三角形法线变成 (0,1,0)，槽端圆角处冒出一排亮色小尖刺。先去掉相邻重复点。
        contourPts = dedupeConsecutive(
          s.getPoints(36).map((p) => [f.x + p.x - ox, -(f.y + p.y - oy)] as [number, number]),
        );
      }
      if (contourPts.length < 3) continue;

      const pos: number[] = [];
      const idx: number[] = [];
      const n = contourPts.length;
      for (let i = 0; i < n; i++) {
        const [x, z] = contourPts[i];
        pos.push(x, 0, z);
        pos.push(x, -1, z);
      }
      for (let i = 0; i < n; i++) {
        const j = (i + 1) % n;
        const a0 = i * 2;
        const a1 = i * 2 + 1;
        const b0 = j * 2;
        const b1 = j * 2 + 1;
        idx.push(a0, a1, b0);
        idx.push(b0, a1, b1);
      }
      const rawWall = new THREE.BufferGeometry();
      rawWall.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      rawWall.setIndex(idx);
      const wallGeo = smoothCreaseNormals(rawWall, 42);
      const wallMesh = new THREE.Mesh(wallGeo, cavityWallMat);
      wallMesh.visible = false;
      simGroup.add(wallMesh);

      const edgePts = contourPts.map(([x, z]) => new THREE.Vector3(x, 0.04, z));
      const edgeRing = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(edgePts), holeEdgeMat);
      edgeRing.visible = false;
      simGroup.add(edgeRing);

      // 顶口 rim 条带：把 dexel 高度场在切削边界外 ±aaRim 的离散过渡带盖住。
      // 圆孔 liner 有 RingGeometry rim，而型腔 liner 之前只有竖直墙 → 顶口那圈「锯齿/阶梯」仍露在外面。
      // 这里沿真实轮廓外扩 0.82mm（与圆孔 rim 一致），sketch_clipped 沿工件边界时夹回边界内。
      const rimData = buildCavityRimGeometry(contourPts, {
        clipBounds: f.sketch_clipped ? cavityRimWorldBounds(part.length_x, part.width_y, ox, oy) : null,
      });
      const rimGeo = new THREE.BufferGeometry();
      rimGeo.setAttribute('position', new THREE.Float32BufferAttribute(rimData.positions, 3));
      rimGeo.setIndex(rimData.indices);
      rimGeo.computeVertexNormals();
      const rimMesh = new THREE.Mesh(rimGeo, holeRimMat);
      rimMesh.visible = false;
      simGroup.add(rimMesh);

      cavityLiners.push({
        featureId: f.id,
        maxDepth: f.through ? part.thickness_z : Math.min(part.thickness_z, f.depth),
        through: Boolean(f.through),
        wallMesh,
        edgeRing,
        rimMesh,
      });
    }
    simCavityLinersRef.current = cavityLiners;
    needsRenderRef.current = true;

    return () => {
      mat.dispose();
      holeWallMat.dispose();
      holeFloorMat.dispose();
      holeRimMat.dispose();
      holeEdgeMat.dispose();
      cavityWallMat.dispose();
      for (const l of liners) {
        l.wallMesh.geometry.dispose();
        l.rimMesh.geometry.dispose();
        l.floorMesh.geometry.dispose();
        l.edgeRing.geometry.dispose();
      }
      for (const c of cavityLiners) {
        c.wallMesh.geometry.dispose();
        c.edgeRing.geometry.dispose();
        c.rimMesh.geometry.dispose();
      }
      simHoleLinersRef.current = [];
      simCavityLinersRef.current = [];
    };
  }, [
    part.id,
    part.length_x,
    part.width_y,
    part.thickness_z,
    part.stock_shape,
    part.stock_x,
    part.stock_y,
    part.stock_z,
    part.stock_diameter,
    part.stock_top_allowance,
    part.origin_mode,
    part.datum_hole_id,
    part.material_id,
    part.features,
  ]);

  // 同步实时切削毛坯的显隐与着色模式（实体 / 透视 / 线框）
  useEffect(() => {
    const mesh = stockMeshRef.current;
    if (!mesh) return;
    mesh.visible = useDexelStock;
    if (!useDexelStock) {
      for (const l of simHoleLinersRef.current) {
        l.wallMesh.visible = false;
        l.rimMesh.visible = false;
        l.floorMesh.visible = false;
        l.edgeRing.visible = false;
      }
      for (const c of simCavityLinersRef.current) {
        c.wallMesh.visible = false;
        c.edgeRing.visible = false;
        c.rimMesh.visible = false;
      }
    }
    const mat = mesh.material as THREE.MeshStandardMaterial;
    mat.wireframe = shadingMode === 'wireframe';
    mat.transparent = shadingMode === 'xray';
    mat.opacity = shadingMode === 'xray' ? 0.5 : 1.0;
    mat.depthWrite = shadingMode !== 'xray';
    mat.needsUpdate = true;
    needsRenderRef.current = true;
  }, [useDexelStock, shadingMode]);

  // 被跳过（无法加工）的特征：红色轮廓提示（独立图层，不参与仿真切削与 G 代码）
  useEffect(() => {
    const grp = warningGroupRef.current;
    if (!grp) return;
    while (grp.children.length > 0) {
      const ch = grp.children[0] as THREE.LineSegments;
      if (ch.geometry) ch.geometry.dispose();
      if (ch.material && !Array.isArray(ch.material)) ch.material.dispose();
      grp.remove(ch);
    }
    const wps = plan?.warning_paths ?? [];
    if (!showToolpaths || wps.length === 0) {
      needsRenderRef.current = true;
      return;
    }
    const coords: number[] = [];
    for (const s of wps) {
      coords.push(s.x1, s.z1 + 0.25, -s.y1, s.x2, s.z2 + 0.25, -s.y2);
    }
    if (coords.length === 0) return;
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.Float32BufferAttribute(coords, 3));
    const mat = new THREE.LineBasicMaterial({ color: '#dc2626', transparent: true, opacity: 0.95, depthTest: false });
    const line = new THREE.LineSegments(geo, mat);
    line.renderOrder = 999;
    grp.add(line);
    needsRenderRef.current = true;
  }, [plan?.warning_paths, showToolpaths]);

  // 当刀路方案、视图模式或未切预览开关变化时重置缓存
  useEffect(() => {
    lastTpLimitRef.current = -1;
    if (stockSimRef.current) {
      stockSimRef.current.reset();
    }
    needsRenderRef.current = true;
  }, [toolpathSegments, simPathMode, viewMode]);

  // 绘制刀路：
  // - 建模视图 (model)：零刀路、零旋转刀具；
  // - 工艺/导出视图 (toolpath)：清晰静态刀路总览，不放旋转刀具干扰；
  // - 仿真视图 (simulate)：1:1 动态旋转刀具 + 刀到哪切到哪实时切削 + 已切/未切双色动态刀路！
  useEffect(() => {
    const tpGroup = toolpathGroupRef.current;
    const activeGroup = activeSegGroupRef.current;
    const toolMesh = toolMeshRef.current;
    if (!tpGroup || !activeGroup || !toolMesh) return;

    const clearGroup = (grp: THREE.Group) => {
      while (grp.children.length > 0) {
        const ch = grp.children[0] as any;
        if (ch.geometry) ch.geometry.dispose();
        if (ch.material && !Array.isArray(ch.material)) {
          TP_FAT_LINE_MATS.delete(ch.material);
          ch.material.dispose();
        }
        grp.remove(ch);
      }
    };

    if (!showToolpaths || toolpathSegments.length === 0) {
      simCursorAliveRef.current = false;
      clearGroup(tpGroup);
      clearGroup(activeGroup);
      lastTpLimitRef.current = -1;
      toolMesh.visible = false;
      needsRenderRef.current = true;
      return;
    }

    const total = toolpathSegments.length;

    const styles: Record<string, { color: string; opacity: number }> = {
      done_cut: { color: isSimMode ? '#10b981' : '#2563eb', opacity: 1.0 },
      done_helix: { color: '#06b6d4', opacity: 1.0 },
      done_plunge: { color: '#f59e0b', opacity: 1.0 },
      done_engrave: { color: '#7c3aed', opacity: 1.0 },
      done_rapid: { color: '#ef4444', opacity: 0.22 },
      rem_cut: { color: '#94a3b8', opacity: 0.20 },
      rem_engrave: { color: '#c4b5fd', opacity: 0.22 },
      rem_rapid: { color: '#fca5a5', opacity: 0.10 },
    };
    const opColorById = new Map<string, string>();
    (plan?.operations ?? []).forEach((o, i) => opColorById.set(o.id, TOOLPATH_OP_PALETTE[i % TOOLPATH_OP_PALETTE.length]));
    const _tpFlagKey = `${simPathMode}|${showRapidPaths ? 1 : 0}|${colorByOp ? 1 : 0}|${hoverOpId || ''}`;

    const pushSegSlice = (
      s: ToolpathSegment,
      f0: number,
      f1: number,
      isDone: boolean,
      buckets: Record<string, number[]>,
    ) => {
      if (f1 <= f0 + 1e-5) return;
      if (!showRapidPaths && s.kind === 'rapid') return;      // 快移线开关
      if (hoverOpId && s.op_id !== hoverOpId) return;        // 悬停某道工序 → 只亮它的刀路
      if ((s.kind === 'arc_cw' || s.kind === 'arc_ccw') && s.i != null && s.j != null) {
        const cx = s.x1 + s.i;
        const cy = s.y1 + s.j;
        const rad = Math.hypot(s.i, s.j);
        const startA = Math.atan2(s.y1 - cy, s.x1 - cx);
        const endA = Math.atan2(s.y2 - cy, s.x2 - cx);
        let sweep = endA - startA;
        if (s.kind === 'arc_ccw') {
          if (sweep <= 0.0001) sweep += Math.PI * 2;
        } else {
          if (sweep >= -0.0001) sweep -= Math.PI * 2;
        }
        // 弦差自适应细分：按「弦高 ≤ 1.5µm」算步数（旧版固定 18/rad 上限 64 → 大圆弧看起来折线）
        const _chordTol = 0.0015;
        const _stepAngle = 2 * Math.acos(Math.max(0.5, 1 - _chordTol / Math.max(rad, 0.05)));
        const steps = Math.max(4, Math.min(256, Math.ceil(Math.abs(sweep * (f1 - f0)) / Math.max(_stepAngle, 1e-3))));
        const isHelix = Math.abs(s.z2 - s.z1) > 0.01;
        let target = isDone
          ? isHelix
            ? buckets.done_helix
            : buckets.done_cut
          : buckets.rem_cut;
        if (colorByOp) {
          const oc = opColorById.get(s.op_id || '');
          if (oc) {
            const key = `op__${s.op_id}__${isDone ? 'd' : 'r'}`;
            if (!buckets[key]) buckets[key] = [];
            styles[key] = { color: oc, opacity: isDone ? 1.0 : 0.32 };
            target = buckets[key];
          }
        }
        let px = cx + rad * Math.cos(startA + sweep * f0);
        let py = cy + rad * Math.sin(startA + sweep * f0);
        let pz = s.z1 + (s.z2 - s.z1) * f0;
        for (let k = 1; k <= steps; k++) {
          const f = f0 + (f1 - f0) * (k / steps);
          const a = startA + sweep * f;
          const nx = cx + rad * Math.cos(a);
          const ny = cy + rad * Math.sin(a);
          const nz = s.z1 + (s.z2 - s.z1) * f;
          target.push(px, pz, -py, nx, nz, -ny);
          px = nx;
          py = ny;
          pz = nz;
        }
        return;
      }

      const x1 = s.x1 + (s.x2 - s.x1) * f0;
      const y1 = s.y1 + (s.y2 - s.y1) * f0;
      const z1 = s.z1 + (s.z2 - s.z1) * f0;
      const x2 = s.x1 + (s.x2 - s.x1) * f1;
      const y2 = s.y1 + (s.y2 - s.y1) * f1;
      const z2 = s.z1 + (s.z2 - s.z1) * f1;

      if (colorByOp) {
        const oc = opColorById.get(s.op_id || '');
        if (oc) {
          const key = `op__${s.op_id}__${isDone ? 'd' : 'r'}`;
          if (!buckets[key]) buckets[key] = [];
          styles[key] = { color: oc, opacity: isDone ? 1.0 : 0.32 };
          buckets[key].push(x1, z1, -y1, x2, z2, -y2);
          return;
        }
      }
      if (isDone) {
        if (s.kind === 'helix') buckets.done_helix.push(x1, z1, -y1, x2, z2, -y2);
        else if (s.kind === 'plunge') buckets.done_plunge.push(x1, z1, -y1, x2, z2, -y2);
        else if (s.kind === 'engrave') buckets.done_engrave.push(x1, z1, -y1, x2, z2, -y2);
        else if (s.kind === 'rapid') buckets.done_rapid.push(x1, z1, -y1, x2, z2, -y2);
        else buckets.done_cut.push(x1, z1, -y1, x2, z2, -y2);
      } else {
        if (s.kind === 'engrave') buckets.rem_engrave.push(x1, z1, -y1, x2, z2, -y2);
        else if (s.kind === 'rapid') buckets.rem_rapid.push(x1, z1, -y1, x2, z2, -y2);
        else buckets.rem_cut.push(x1, z1, -y1, x2, z2, -y2);
      }
    };

    const emitBuckets = (grp: THREE.Group, buckets: Record<string, number[]>) => {
      for (const [kind, coords] of Object.entries(buckets)) {
        if (coords.length === 0) continue;
        // 粗线（LineSegments2）：WebGL 的 LINE 线宽永远 1px（Retina 上又细又断）→ 实例化粗线 + 抗锯齿
        const geo = new LineSegmentsGeometry();
        geo.setPositions(coords);
        const mat = new LineMaterial({
          color: new THREE.Color(styles[kind].color),
          transparent: true,
          opacity: styles[kind].opacity,
          linewidth: kind.includes('rapid') ? 1.4 : 2.0, // 屏幕像素宽
          worldUnits: false,
          depthWrite: false,
        });
        mat.resolution.set(mountRef.current?.clientWidth || 1200, Math.max(1, mountRef.current?.clientHeight || 800));
        TP_FAT_LINE_MATS.add(mat);
        grp.add(new LineSegments2(geo, mat));
      }
    };

    // 模式 A：工艺与刀路 / G代码导出 -> 仅绘制完整静态刀路总览，隐藏动态旋转刀具
    if (!isSimMode) {
      simCursorAliveRef.current = false;
      clearGroup(activeGroup);
      toolMesh.visible = false;
      if (lastTpLimitRef.current !== -999 || lastSimPathModeRef.current !== _tpFlagKey) {
        lastTpLimitRef.current = -999;
        lastSimPathModeRef.current = _tpFlagKey;
        clearGroup(tpGroup);
        const overviewBuckets: Record<string, number[]> = {
          done_cut: [],
          done_helix: [],
          done_plunge: [],
          done_engrave: [],
          done_rapid: [],
        };
        for (let i = 0; i < total; i++) {
          pushSegSlice(toolpathSegments[i], 0, 1, true, overviewBuckets);
        }
        emitBuckets(tpGroup, overviewBuckets);
      }
      needsRenderRef.current = true;
      return;
    }

    // 模式 B：仿真与体检 (simulate) -> 可切换「近期尾迹 / 未切预览 / 全部刀路 / 无刀路」，默认只留近期尾迹避免满屏乱线遮挡切削面
    if (!simCursor) { simCursorAliveRef.current = false; return; }
    simCursorAliveRef.current = true;
    const segIdx = simCursor.segIdx;

    if (lastTpLimitRef.current !== segIdx || lastSimPathModeRef.current !== _tpFlagKey) {
      lastTpLimitRef.current = segIdx;
      lastSimPathModeRef.current = _tpFlagKey;
      clearGroup(tpGroup);
      if (simPathMode !== 'hidden') {
        const staticBuckets: Record<string, number[]> = {
          done_cut: [],
          done_helix: [],
          done_plunge: [],
          done_engrave: [],
          done_rapid: [],
          rem_cut: [],
          rem_engrave: [],
          rem_rapid: [],
        };
        if (simPathMode === 'all') {
          for (let i = 0; i < segIdx; i++) {
            pushSegSlice(toolpathSegments[i], 0, 1, true, staticBuckets);
          }
          for (let i = segIdx + 1; i < total; i++) {
            pushSegSlice(toolpathSegments[i], 0, 1, false, staticBuckets);
          }
        } else {
          // 'tail' 或 'remaining'：仅保留最近 16 段实际切削尾迹（过滤掉杂乱的 G00 历史空走红线），画面干净聚焦
          const tailStart = Math.max(0, segIdx - 16);
          for (let i = tailStart; i < segIdx; i++) {
            const s = toolpathSegments[i];
            if (s.kind === 'rapid') continue;
            pushSegSlice(s, 0, 1, true, staticBuckets);
          }
          if (simPathMode === 'remaining') {
            for (let i = segIdx + 1; i < total; i++) {
              const s = toolpathSegments[i];
              if (s.kind === 'rapid') continue;
              pushSegSlice(s, 0, 1, false, staticBuckets);
            }
          }
        }
        emitBuckets(tpGroup, staticBuckets);
      }
    }

    clearGroup(activeGroup);
    if (simPathMode !== 'hidden') {
      const activeBuckets: Record<string, number[]> = {
        done_cut: [],
        done_helix: [],
        done_plunge: [],
        done_engrave: [],
        done_rapid: [],
        rem_cut: [],
        rem_engrave: [],
        rem_rapid: [],
      };
      if (simPathMode === 'all' || simCursor.seg.kind !== 'rapid') {
        pushSegSlice(simCursor.seg, 0, simCursor.frac, true, activeBuckets);
      }
      if ((simPathMode === 'remaining' || simPathMode === 'all') && simCursor.frac < 1 - 1e-4) {
        if (simPathMode === 'all' || simCursor.seg.kind !== 'rapid') {
          pushSegSlice(simCursor.seg, simCursor.frac, 1, false, activeBuckets);
        }
      }
      emitBuckets(activeGroup, activeBuckets);
    }

    if (useDexelStock && stockSimRef.current) {
      stockSimRef.current.syncToCursor(toolpathSegments, segIdx, simCursor.frac, toolByNumber);
      const _atEnd = segIdx >= toolpathSegments.length - 1 && simCursor.frac >= 0.999;
      if (_atEnd) {
        const _s: any = stockSimRef.current;
        const [_rox, _roy] = getOriginOffset(part);
        const rec = reconcileThroughFeatures(part, {
          zTop: _s.zTop, cols: _s.cols, rows: _s.rows, xMin: _s.xMin, yMin: _s.yMin, dx: _s.dx, dy: _s.dy, zPunch: _s.zPunch,
        }, _rox, _roy);
        if (!rec.ok) {
          // 诊断：失败特征对应刀路的最深 z（区分「刀路没到 -6.2」还是「仿真没切到」）
          const _opFeat = new Map<string, string>();
          for (const o of plan?.operations ?? []) if (o.feature_id) _opFeat.set(o.id, o.feature_id);
          const _featMinZ = new Map<string, number>();
          for (const seg of toolpathSegments) {
            if (seg.kind === 'rapid') continue;
            const fid = _opFeat.get(seg.op_id);
            if (!fid) continue;
            const z = Math.min(seg.z1, seg.z2);
            if (z < (_featMinZ.get(fid) ?? 1e9)) _featMinZ.set(fid, z);
          }
          const diag = rec.fails.map((f) => {
            const mz = _featMinZ.get(f.featureId);
            return `${f.name}: 刀路最深Z=${mz === undefined ? '无' : mz.toFixed(2)} / 仿真zTop=${f.sampleMaxZ.toFixed(2)}`;
          }).join('；');
          rec.message += `｜诊断：${diag}｜段数=${toolpathSegments.length} 操作=${plan?.operations?.length ?? 0}`;
        }
        setSimReconcile((prev) => (prev && prev.message === rec.message ? prev : rec));
      } else {
        setSimReconcile((prev) => (prev ? null : prev));
      }
      if (simAuditMode) {
        setSimAuditResult(stockSimRef.current.applyDeviationHeatmap(part, true));
      }
    }

    // 同步 64 段高精度解析圆孔内壁 + 型腔/圆弧槽解析光滑侧壁（按当前已切深度实时生长，彻底消除正交网格斜边锯齿）
    const liners = simHoleLinersRef.current;
    const cavLiners = simCavityLinersRef.current;
    if (liners.length > 0 || cavLiners.length > 0) {
      if (!useDexelStock || shadingMode === 'wireframe') {
        for (const l of liners) {
          l.wallMesh.visible = false;
          l.rimMesh.visible = false;
          l.floorMesh.visible = false;
          l.edgeRing.visible = false;
        }
        for (const c of cavLiners) {
          c.wallMesh.visible = false;
          c.edgeRing.visible = false;
          c.rimMesh.visible = false;
        }
      } else {
        // 统计每个孔/型腔/槽特征截至当前刀路段的最大切削深度。
        // 工序类型白名单放在 simCavityLiner（单元测试锁定）：v0.9.110 就因漏了 slot_trochoidal，
        // 槽的 featCutDepth 恒为 0 → wall / rim / edgeRing 永远不显示 → 顶口仍露 dexel 阶梯锯齿。
        const featCutDepth = computeLinerCutDepths(toolpathSegments, segTimeline.opMap, segIdx, simCursor.frac);
        // 毛坯「当前真实顶面」高度：飞面完成 ≈0；若只加槽/型腔、没做顶面飞面，顶面还停在
        // stock_top_allowance（默认 1mm）。liner 的墙顶 / rim / edgeRing 必须贴住这个真实顶面——
        // 旧版固定 y=0 只对已飞面的件成立，没飞面时 rim 埋在 1mm 残料下面 → 顶口依然锯齿。
        const simAny: any = stockSimRef.current;
        const topY = simAny?.zTop && simAny?.present
          ? currentTopSurfaceY(simAny.zTop as ArrayLike<number>, simAny.present as ArrayLike<number>)
          : 0;
        for (const l of liners) {
          const d = Math.min(l.maxDepth, featCutDepth.get(l.featureId) ?? 0);
          if (d > 0.25) {
            l.wallMesh.visible = true;
            // 孔壁衬套贴到真实顶面（顶 = topY，底 = -d）
            l.wallMesh.scale.set(1, topY + d, 1);
            l.wallMesh.position.y = (topY - d) / 2;
            l.rimMesh.visible = shadingMode !== 'xray';
            l.rimMesh.position.y = 0.04 + topY;
            l.edgeRing.visible = true;
            l.edgeRing.position.y = topY;
            const punchedThrough = l.through && d >= l.maxDepth - 0.25;
            l.floorMesh.visible = !punchedThrough && shadingMode !== 'xray';
            l.floorMesh.position.y = -d + 0.08;
          } else {
            l.wallMesh.visible = false;
            l.rimMesh.visible = false;
            l.floorMesh.visible = false;
            l.edgeRing.visible = false;
          }
        }
        for (const c of cavLiners) {
          const d = Math.min(c.maxDepth, featCutDepth.get(c.featureId) ?? 0);
          if (d > 0.25) {
            c.wallMesh.visible = true;
            // 型腔/槽壁衬套贴到真实顶面（几何的 y 原点是设计顶面 0，底为 -1）
            c.wallMesh.scale.set(1, topY + d, 1);
            c.wallMesh.position.y = topY;
            c.edgeRing.visible = true;
            c.edgeRing.position.y = topY;
            c.rimMesh.visible = shadingMode !== 'xray';
            c.rimMesh.position.y = topY;
          } else {
            c.wallMesh.visible = false;
            c.edgeRing.visible = false;
            c.rimMesh.visible = false;
          }
        }
      }
    }

    const activeSeg = simCursor.seg;
    const op = segTimeline.opMap.get(activeSeg.op_id);
    const activeTool =
      (op?.tool_id ? tools.find((t) => t.id === op.tool_id) : undefined) ??
      toolByNumber.get(activeSeg.tool_number) ??
      null;
    const machineCat = plan?.machine.category ?? 'industrial';
    const toolKey = activeTool
      ? `${activeTool.t_number}_${activeTool.type}_${activeTool.diameter}_${activeTool.flutes}_${activeTool.flute_length}_${activeTool.stickout}_${activeTool.v_angle_deg ?? ''}_${activeTool.coating}_${machineCat}`
      : `default_${activeSeg.tool_number}_${machineCat}`;

    if (lastToolKeyRef.current !== toolKey) {
      lastToolKeyRef.current = toolKey;
      while (toolMesh.children.length > 0) {
        const old = toolMesh.children[0];
        disposeObject3D(old);
        toolMesh.remove(old);
      }
      try {
        const built = buildRealisticToolAssembly(activeTool, machineCat);
        toolMesh.add(built.root);
        toolSpinRef.current = built.spinGroup;
      } catch (e) {
        console.error('刀具构建失败，退回默认刀:', e);
        const fallback = buildRealisticToolAssembly(null, machineCat);
        toolMesh.add(fallback.root);
        toolSpinRef.current = fallback.spinGroup;
      }
    }

    if (toolMesh.children.length === 0) {
      try {
        const fb = buildRealisticToolAssembly(activeTool, machineCat);
        toolMesh.add(fb.root);
        toolSpinRef.current = fb.spinGroup;
      } catch { /* ignore */ }
    }
    toolSpinDirRef.current = op?.spindle_direction === 'M04' ? 1 : -1;
    toolMesh.visible = true;
    toolMesh.position.set(simCursor.x, simCursor.z, -simCursor.y);
    needsRenderRef.current = true;
    // ---- 仿真 3D 刀体碰撞：刀柄（比刀刃粗的部分）是否撞到还没切掉的毛坯 ----
    {
      const simStock = stockSimRef.current;
      const cutR = activeTool ? activeTool.diameter / 2 : 0;
      const shankD =
        activeTool?.shank_diameter && activeTool.shank_diameter > activeTool.diameter
          ? activeTool.shank_diameter
          : activeTool?.diameter ?? 0;
      const shankR = shankD / 2;
      let label: string | null = null;
      if (useDexelStock && simStock && activeTool && shankR > cutR + 0.05) {
        const zShankBottom = simCursor.z + (activeTool.flute_length || 0);
        const top = simStock.maxTopAround(simCursor.x, simCursor.y, cutR + 0.05, shankR + 0.05);
        if (Number.isFinite(top) && top > zShankBottom + 0.15) {
          label = `刀柄 Ø${(shankR * 2).toFixed(1)} 在 Z=${simCursor.z.toFixed(1)} 撞到毛坯（毛坯顶 Z=${top.toFixed(1)}）`;
        }
      }
      if (simToolCollisionRef.current !== label) {
        simToolCollisionRef.current = label;
        setSimToolCollision(label);
      }
    }

  }, [
    toolpathSegments,
    showToolpaths,
    isSimMode,
    simPathMode,
    showRapidPaths,
    colorByOp,
    hoverOpId,
    simAuditMode,
    simCursor,
    useDexelStock,
    part,
    plan,
    tools,
    toolByNumber,
    segTimeline,
  ]);

  // 「重新算刀路」点击后给反馈：新 plan 到了就结束 busy（按钮变「重算中…」→ 恢复）
  useEffect(() => {
    if (replanBusy) setReplanBusy(false);
    setReplanTimeout(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [plan]);

  // 重算超时保护：8 秒还没新 plan → 解锁按钮并提示刷新
  useEffect(() => {
    if (!replanBusy) return;
    const t = window.setTimeout(() => {
      setReplanBusy(false);
      setReplanTimeout(true);
    }, 8000);
    return () => window.clearTimeout(t);
  }, [replanBusy]);

  const faceStyle =
    'absolute inset-0 flex items-center justify-center text-[10px] font-semibold tracking-wider text-slate-700 bg-[#f8fafc]/95 border border-slate-400/70 hover:bg-[#2563eb] hover:text-white hover:border-[#1d4ed8] transition-colors cursor-pointer select-none shadow-inner';

  return (
    <div id="tour-viewport" className="relative flex-1 h-full overflow-hidden cad-viewport-bg">
      <div ref={mountRef} className="w-full h-full" />

      {/* AI 操作特效浮层：光标 + 正在搭建提示 */}
      {aiFxLabel && (
        <div className="ai-fx-toast pointer-events-none absolute top-16 left-1/2 z-30 flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-sky-300 bg-white/95 px-3 py-1.5 text-[11px] font-semibold text-sky-800 shadow-lg">
          <span className="ai-fx-cursor text-sm leading-none">👆</span>
          <Sparkles className="w-3.5 h-3.5 text-sky-500" />
          {aiFxLabel}
        </div>
      )}

      {/* 左上角：Fusion 360 风格单行紧凑视口工具栏 */}
      <div className="absolute top-2.5 left-2.5 right-28 flex flex-wrap items-center gap-1 z-10 pointer-events-none">
        <div className="flex flex-wrap items-center gap-1 pointer-events-auto">
          {/* 着色模式分段切换（实体 / 透视 / 线框） */}
          <div className="inline-flex items-center rounded-md border border-slate-300/90 bg-white/95 backdrop-blur shadow-sm overflow-hidden">
            {(
              [
                { id: 'solid', label: '实体' },
                { id: 'xray', label: '透视' },
                { id: 'wireframe', label: '线框' },
              ] as Array<{ id: ShadingMode; label: string }>
            ).map((m) => (
              <button
                key={m.id}
                type="button"
                onClick={() => setShadingMode(m.id)}
                title={
                  m.id === 'xray'
                    ? '半透明透视模式：可直接看清盲孔、深型腔和内部螺旋刀路'
                    : m.id === 'wireframe'
                      ? '工程线框模式'
                      : '真实金属实体渲染'
                }
                className={`h-7 px-2 text-[11px] font-medium transition-colors ${
                  shadingMode === m.id
                    ? 'bg-[#181b20] text-white'
                    : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                {m.label}
              </button>
            ))}
          </div>

          {kernelMesh?.available && (
            <button
              type="button"
              onClick={() => setShowKernelMesh((v) => !v)}
              title="后端 OpenCASCADE 内核实体（B-Rep 三角化）叠加显示 — 核对建模结果与视口是否一致"
              className={`h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm transition-colors ${
                showKernelMesh
                  ? 'bg-sky-600 border-sky-700 text-white'
                  : 'bg-white/95 border-slate-300/90 text-slate-700 hover:bg-sky-50 hover:text-sky-800'
              }`}
            >
              内核实体
            </button>
          )}
          {/* 仿真模式：刀路精简模式切换 + 一键过切/残留热力体检 */}
          {isSimMode ? (
            <>
              <div
                className="inline-flex items-center rounded-md border border-slate-300/90 bg-white/95 backdrop-blur shadow-sm overflow-hidden"
                title="切换仿真刀路显示：近期尾迹（最清爽，只留最近16段切削轨迹）/ 未切预览 / 全部刀路 / 隐藏刀路"
              >
                {(
                  [
                    { id: 'tail', label: '近期尾迹' },
                    { id: 'remaining', label: '未切预览' },
                    { id: 'all', label: '全部刀路' },
                    { id: 'hidden', label: '隐藏刀路' },
                  ] as const
                ).map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => setSimPathMode(m.id)}
                    className={`h-7 px-2 text-[11px] font-medium whitespace-nowrap transition-colors ${
                      simPathMode === m.id
                        ? 'bg-[#2563eb] text-white'
                        : 'text-slate-600 hover:bg-slate-100'
                    }`}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={() => setShowRapidPaths((v) => !v)}
                className={`h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${showRapidPaths ? 'bg-white/95 border-slate-300/90 text-slate-800' : 'bg-white/70 border-slate-200 text-slate-400'}`}
                title="显示 / 隐藏 G00 快移红线"
              >
                快移线 {showRapidPaths ? '开' : '关'}
              </button>
              <button
                type="button"
                onClick={() => setColorByOp((v) => !v)}
                className={`h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${colorByOp ? 'bg-[#2563eb] border-[#2563eb] text-white' : 'bg-white/95 border-slate-300/90 text-slate-800'}`}
                title="按工序分色 → 鼠标悬停编号只看那道工序的刀路"
              >
                按工序分色
              </button>
              {colorByOp && (
                <div className="flex flex-wrap items-center gap-1 max-w-[560px]">
                  {(plan?.operations ?? []).map((o, i) => (
                    <button
                      key={o.id}
                      type="button"
                      onMouseEnter={() => setHoverOpId(o.id)}
                      onMouseLeave={() => setHoverOpId((cur) => (cur === o.id ? null : cur))}
                      className="h-6 min-w-6 px-1 rounded border-2 bg-white text-[10.5px] font-semibold"
                      style={{ borderColor: TOOLPATH_OP_PALETTE[i % TOOLPATH_OP_PALETTE.length], color: TOOLPATH_OP_PALETTE[i % TOOLPATH_OP_PALETTE.length] }}
                      title={`${i + 1}. ${o.feature_name} · ${o.op_label}`}
                    >
                      {i + 1}
                    </button>
                  ))}
                </div>
              )}
              <button
                type="button"
                onClick={() => {
                  const next = !simAuditMode;
                  setSimAuditMode(next);
                  if (stockSimRef.current) {
                    const res = stockSimRef.current.applyDeviationHeatmap(part, next);
                    setSimAuditResult(next ? res : null);
                    needsRenderRef.current = true;
                  }
                }}
                title="一键对比仿真结果与理想成品尺寸：绿色=合格、橙黄=残留漏切、红色=过切危险"
                className={`h-7 px-2.5 rounded-md border text-[11px] font-semibold shadow-sm whitespace-nowrap transition-colors ${
                  simAuditMode
                    ? 'bg-emerald-600 border-emerald-700 text-white'
                    : 'bg-white/95 border-slate-300/90 text-slate-700 hover:bg-emerald-50 hover:text-emerald-800'
                }`}
              >
                {simAuditMode ? '退出过切/残留体检' : '过切/残留热力体检'}
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                onClick={() => setShowRapidPaths((v) => !v)}
                className={`h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${showRapidPaths ? 'bg-white/95 border-slate-300/90 text-slate-800' : 'bg-white/70 border-slate-200 text-slate-400'}`}
                title="显示 / 隐藏 G00 快移红线"
              >
                快移线 {showRapidPaths ? '开' : '关'}
              </button>
              <button
                type="button"
                onClick={() => setColorByOp((v) => !v)}
                className={`h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${colorByOp ? 'bg-[#2563eb] border-[#2563eb] text-white' : 'bg-white/95 border-slate-300/90 text-slate-800'}`}
                title="按工序分色 → 鼠标悬停编号只看那道工序的刀路"
              >
                按工序分色
              </button>
              {colorByOp && (
                <div className="flex flex-wrap items-center gap-1 max-w-[560px]">
                  {(plan?.operations ?? []).map((o, i) => (
                    <button
                      key={o.id}
                      type="button"
                      onMouseEnter={() => setHoverOpId(o.id)}
                      onMouseLeave={() => setHoverOpId((cur) => (cur === o.id ? null : cur))}
                      className="h-6 min-w-6 px-1 rounded border-2 bg-white text-[10.5px] font-semibold"
                      style={{ borderColor: TOOLPATH_OP_PALETTE[i % TOOLPATH_OP_PALETTE.length], color: TOOLPATH_OP_PALETTE[i % TOOLPATH_OP_PALETTE.length] }}
                      title={`${i + 1}. ${o.feature_name} · ${o.op_label}`}
                    >
                      {i + 1}
                    </button>
                  ))}
                </div>
              )}
              {viewMode === 'model' && onOpenSketch && (
                <button
                  type="button"
                  onClick={onOpenSketch}
                  className="flex items-center gap-1 h-7 px-2 rounded-md border border-[#2563eb] bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-semibold shadow-sm whitespace-nowrap transition-colors"
                  title="先在 3D 视口点选一个面，再进入该面的 2D 草图；也可以直接双击那个面。支持画中心线/矩形/圆/槽/多边形并拉伸切除或凸台"
                >
                  <PencilRuler className="w-3.5 h-3.5" />
                  <span>2D 草图</span>
                </button>
              )}

              {part.has_stock !== false && (
                <button
                  type="button"
                  onClick={() => setShowStock((v) => !v)}
                  className={`flex items-center gap-1 h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${
                    showStock
                      ? 'bg-white/95 border-slate-300/90 text-slate-800'
                      : 'bg-white/70 border-slate-200 text-slate-500'
                  }`}
                  title="显示或隐藏半透明原始毛坯尺寸外框"
                >
                  <Box className="w-3.5 h-3.5 text-slate-500" />
                  <span>毛坯框</span>
                </button>
              )}

              {(part.sketch_entities ?? []).some((s) => Boolean(s.linked_feature_id)) && (
                <button
                  type="button"
                  onClick={() => setShowConsumedSketches((v) => !v)}
                  className={`flex items-center gap-1 h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${
                    showConsumedSketches
                      ? 'bg-cyan-50 border-cyan-300 text-cyan-800'
                      : 'bg-white/80 border-slate-200 text-slate-500 hover:text-slate-800'
                  }`}
                  title="显示或隐藏已拉伸成 3D 特征的原 2D 草图轮廓线（默认隐藏保持实体干净）"
                >
                  <span>草图线</span>
                </button>
              )}

              {/* 3D 选择过滤器：智能 / 面 / 边 / 角（轻松点选面、边、角并多选交由 AI 修改） */}
              <div
                className="flex items-center h-7 bg-white/95 backdrop-blur border border-slate-300/90 rounded-md p-0.5 shadow-sm text-[11px]"
                title="切换 3D 拾取过滤器：智能（自动优先孔/角/边/面）、只选面（可右键新建草图）、只选边（倒斜角C）、只选角（倒圆角R）"
              >
                {(
                  [
                    { id: 'auto', label: '智能' },
                    { id: 'face', label: '面' },
                    { id: 'edge', label: '边' },
                    { id: 'corner', label: '角' },
                  ] as Array<{ id: PickFilterMode; label: string }>
                ).map((pf) => (
                  <button
                    key={pf.id}
                    type="button"
                    onClick={() => setPickFilter(pf.id)}
                    className={`h-6 px-1.5 rounded text-[10.5px] font-medium whitespace-nowrap transition-colors ${
                      pickFilter === pf.id
                        ? 'bg-[#2563eb] text-white'
                        : 'text-slate-600 hover:text-slate-900 hover:bg-slate-100'
                    }`}
                  >
                    {pf.label}
                  </button>
                ))}
              </div>

              <button
                id="tour-multiselect-btn"
                type="button"
                onClick={() => setMultiSelectMode((v) => !v)}
                className={`flex items-center gap-1 h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${
                  multiSelectMode
                    ? 'bg-[#2563eb] border-[#2563eb] text-white'
                    : 'bg-white/95 border-slate-300/90 text-slate-700 hover:bg-slate-50'
                }`}
                title="开启后可直接连续点击多个面、边、角、孔、型腔，一次性让 AI 批量审查或修改"
              >
                {multiSelectMode ? <CheckSquare className="w-3.5 h-3.5" /> : <MousePointerClick className="w-3.5 h-3.5" />}
                <span>{multiSelectMode ? '多选中' : '多选'}</span>
              </button>
            </>
          )}

          <button
            type="button"
            onClick={() => setNavMode((m) => (m === 'fusion' ? 'standard' : 'fusion'))}
            className="flex items-center gap-1 h-7 px-2 rounded-md border border-slate-300/90 bg-white/95 hover:bg-slate-50 text-[11px] font-medium text-slate-700 shadow-sm whitespace-nowrap"
            title="Fusion 360 模式：触控板双指平移、Shift+双指旋转、捏合缩放；鼠标中键平移、右键/Shift+中键旋转"
          >
            <Compass className="w-3.5 h-3.5 text-blue-600" />
            <span>{navMode === 'fusion' ? 'Fusion' : '通用'}</span>
          </button>

          <button
            type="button"
            onClick={() => animateToView('iso')}
            className="flex items-center justify-center w-7 h-7 rounded-md border border-slate-300/90 bg-white/95 hover:bg-slate-50 text-slate-700 shadow-sm shrink-0"
            title="一键居中适配视角（快捷键 F）"
            aria-label="居中适配视角"
          >
            <Maximize2 className="w-3.5 h-3.5 text-slate-600" />
          </button>

          <div className="hidden 2xl:flex items-center gap-1 h-7 bg-white/85 border border-slate-200 rounded-md px-2 text-[11px] text-slate-600 shadow-sm whitespace-nowrap">
            <span>点选模型孔/槽/面用 AI 审查</span>
            <RichTooltip glossaryKey="multi_select_ai" />
          </div>
        </div>
      </div>

      {/* 右上角：Fusion 360 风格 3D ViewCube + 实时联动 XYZ 三轴 */}
      <div className="absolute top-2.5 right-2.5 z-10 flex flex-col items-end gap-1.5 select-none pointer-events-none">
        <div className="relative w-[102px] h-[102px] flex items-center justify-center pointer-events-auto">
          <button
            type="button"
            onClick={() => animateToView('iso')}
            title="回到默认立体等轴视角（Home / F）"
            className="absolute top-0 left-0 z-20 w-6 h-6 rounded bg-white/95 border border-slate-300 hover:bg-[#2563eb] hover:text-white hover:border-[#1d4ed8] text-slate-600 flex items-center justify-center shadow-sm transition-colors"
          >
            <Home className="w-3.5 h-3.5" />
          </button>

          <div style={{ perspective: '260px', width: 60, height: 60 }}>
            <div
              ref={cubeRef}
              style={{
                width: '100%',
                height: '100%',
                position: 'relative',
                transformStyle: 'preserve-3d',
                transform: 'translateZ(-30px)',
              }}
            >
              <button type="button" onClick={() => animateToView('front')} className={faceStyle} style={{ transform: 'rotateY(0deg) translateZ(30px)' }}>前</button>
              <button type="button" onClick={() => animateToView('back')} className={faceStyle} style={{ transform: 'rotateY(180deg) translateZ(30px)' }}>后</button>
              <button type="button" onClick={() => animateToView('right')} className={faceStyle} style={{ transform: 'rotateY(90deg) translateZ(30px)' }}>右</button>
              <button type="button" onClick={() => animateToView('left')} className={faceStyle} style={{ transform: 'rotateY(-90deg) translateZ(30px)' }}>左</button>
              <button type="button" onClick={() => animateToView('top')} className={faceStyle} style={{ transform: 'rotateX(90deg) translateZ(30px)' }}>顶</button>
              <button type="button" onClick={() => animateToView('bottom')} className={faceStyle} style={{ transform: 'rotateX(-90deg) translateZ(30px)' }}>底</button>
            </div>
          </div>

          <svg
            viewBox="0 0 48 48"
            className="absolute -bottom-1 -left-1 w-11 h-11 pointer-events-none drop-shadow-sm"
            aria-label="XYZ 机床三轴方向"
          >
            <circle cx="24" cy="24" r="2.2" fill="#334155" />
            <line ref={axisXRef} x1="24" y1="24" x2="40" y2="24" stroke="#dc2626" strokeWidth="2" strokeLinecap="round" />
            <line ref={axisYRef} x1="24" y1="24" x2="24" y2="12" stroke="#16a34a" strokeWidth="2" strokeLinecap="round" />
            <line ref={axisZRef} x1="24" y1="24" x2="24" y2="8" stroke="#2563eb" strokeWidth="2" strokeLinecap="round" />
            <text ref={labelXRef} x="44" y="27" fontSize="9.5" fontWeight="700" fill="#dc2626" textAnchor="middle">X</text>
            <text ref={labelYRef} x="24" y="8" fontSize="9.5" fontWeight="700" fill="#16a34a" textAnchor="middle">Y</text>
            <text ref={labelZRef} x="24" y="6" fontSize="9.5" fontWeight="700" fill="#2563eb" textAnchor="middle">Z</text>
          </svg>
        </div>

        {/* 精密尺寸标牌与刀路图例 */}
        <div className="bg-white/90 backdrop-blur border border-slate-300/80 rounded px-2 py-0.5 shadow-sm text-[10.5px] num-mono text-slate-700 whitespace-nowrap pointer-events-none">
          {part.has_body === false ? (
            <span className="font-sans text-slate-500">空坐标系（待草图拉伸）</span>
          ) : part.has_stock === false ? (
            <>成品 {part.length_x}×{part.width_y}×{part.thickness_z}（无毛坯余量）</>
          ) : (
            <>
              成品 {part.length_x}×{part.width_y}×{part.thickness_z}
              <span className="mx-1 text-slate-300">|</span>
              毛坯 {part.stock_x}×{part.stock_y}×{part.stock_z}
            </>
          )}
        </div>
        {hasThreadHole && (
          <div className="bg-white/90 backdrop-blur border border-slate-300/80 rounded px-2 py-0.5 shadow-sm text-[10.5px] text-slate-600 whitespace-nowrap pointer-events-none">
            <span className="text-teal-700 font-semibold">3/4 圈绿线</span> = 螺纹孔（国标画法）
          </div>
        )}
        {showToolpaths && (
          <div className="bg-white/95 backdrop-blur border border-slate-300/80 rounded px-2 py-0.5 shadow-sm flex items-center gap-2 text-[10.5px] text-slate-600 whitespace-nowrap pointer-events-none">
            {isSimMode ? (
              <>
                <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-emerald-500 inline-block" />已切</span>
                <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-slate-400 inline-block" />未切</span>
                <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-cyan-500 inline-block" />螺旋</span>
                {hasEngravePaths && (
                  <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-violet-600 inline-block" />雕刻</span>
                )}
                <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-red-500 inline-block" />快移</span>
              </>
            ) : (
              <>
                <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-[#2563eb] inline-block" />切削</span>
                <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-cyan-500 inline-block" />螺旋</span>
                <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-[#f59e0b] inline-block" />下刀</span>
                {hasEngravePaths && (
                  <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-violet-600 inline-block" />雕刻</span>
                )}
                <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-red-500 inline-block" />快移</span>
              </>
            )}
            {!!(plan?.warning_paths && plan.warning_paths.length > 0) && (
              <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-red-600 inline-block" />已跳过(红)</span>
            )}
          </div>
        )}
        {useDexelStock && (
          <div className="bg-white/95 backdrop-blur border border-slate-300/80 rounded px-2 py-0.5 shadow-sm flex items-center gap-2 text-[10px] text-slate-600 whitespace-nowrap pointer-events-none">
            <span className="flex items-center gap-1"><i className="w-2 h-2 rounded-[2px] bg-[#a3adb9] border border-slate-400 inline-block" />毛坯原色</span>
            <span className="flex items-center gap-1"><i className="w-2 h-2 rounded-[2px] bg-[#38b870] inline-block" />已切削(粗)</span>
            <span className="flex items-center gap-1"><i className="w-2 h-2 rounded-[2px] bg-[#5cdb8a] inline-block" />精修亮绿</span>
            <span className="flex items-center gap-1"><i className="w-2 h-2 rounded-[2px] bg-[#299e7a] inline-block" />孔壁</span>
          </div>
        )}
      </div>

      {/* 悬停 3D 部位标签 */}
      {hoverInfo && (
        <div
          style={{ left: hoverInfo.x + 14, top: hoverInfo.y + 14 }}
          className="absolute z-20 pointer-events-none bg-[#181b20]/95 text-white border border-slate-700 rounded px-2.5 py-1.5 shadow-xl max-w-xs"
        >
          <div className="text-[11px] font-semibold">{hoverInfo.title}</div>
          {hoverInfo.subtitle && (
            <div className="text-[10.5px] text-slate-300 mt-0.5">{hoverInfo.subtitle}</div>
          )}
        </div>
      )}

      {isSimMode && simToolCollision && (
        <div className="absolute bottom-16 left-1/2 -translate-x-1/2 z-20 rounded-md bg-red-600 text-white text-[11px] font-semibold px-3 py-1.5 shadow-xl pointer-events-none">
          ⚠ 3D 刀体碰撞：{simToolCollision}
        </div>
      )}

      {/* 底部居中：VERICUT / Fusion 风格悬浮精密 CNC DRO 坐标与仿真控制条 */}
      {droState && selectedFeatureIds.length === 0 && selectedGeomRefs.length === 0 && (
        <div className="absolute bottom-3 left-1/2 -translate-x-1/2 z-10 bg-[#181b20]/95 backdrop-blur-md text-slate-100 border border-[#303744] rounded-md shadow-2xl px-3 py-1.5 flex items-center gap-3 max-w-[calc(100%-24px)] select-none">
          {/* 实时 XYZ 数显坐标 */}
          <div className="flex items-center gap-2.5 num-mono text-[11px] shrink-0">
            <span className="flex items-center gap-1">
              <span className="text-red-400 font-bold">X</span>
              <span className="w-12 text-right">{droState.x.toFixed(2)}</span>
            </span>
            <span className="flex items-center gap-1">
              <span className="text-emerald-400 font-bold">Y</span>
              <span className="w-12 text-right">{droState.y.toFixed(2)}</span>
            </span>
            <span className="flex items-center gap-1">
              <span className="text-blue-400 font-bold">Z</span>
              <span className="w-12 text-right">{droState.z.toFixed(2)}</span>
            </span>
          </div>

          <div className="h-4 w-px bg-[#303744] shrink-0" />

          {/* 当前真实刀号与几何规格 / 转速 / 进给 */}
          <div className="hidden lg:flex items-center gap-2 num-mono text-[10.5px] text-slate-300 shrink-0">
            <span
              title={droState.toolName}
              className="px-1.5 py-0.5 rounded bg-[#262d38] text-amber-300 font-semibold whitespace-nowrap"
            >
              {droState.tNum}
              {droState.shortSpec ? ` · ${droState.shortSpec}` : ''}
            </span>
            <span>S{droState.rpm}</span>
            <span>F{droState.feed}</span>
            <span className="text-slate-300 font-sans max-w-[180px] truncate">
              {droState.opName ? `${droState.opName} · ` : ''}{droState.kindLabel}
            </span>
          </div>

          {onTogglePlay && onSeekSim && (
            <>
              <div className="h-4 w-px bg-[#303744] shrink-0 hidden lg:block" />
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={onTogglePlay}
                  title={simPlaying ? '暂停仿真' : '播放切削仿真'}
                  className="w-6 h-6 rounded bg-[#2563eb] hover:bg-blue-500 text-white flex items-center justify-center transition-colors"
                >
                  {simPlaying ? <Pause className="w-3 h-3" /> : <Play className="w-3 h-3" />}
                </button>
                {onResetSim && (
                  <button
                    type="button"
                    onClick={onResetSim}
                    title="从头回放"
                    className="w-6 h-6 rounded bg-[#262d38] hover:bg-[#323b49] text-slate-300 flex items-center justify-center transition-colors"
                  >
                    <RotateCcw className="w-3 h-3" />
                  </button>
                )}
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.0005}
                  value={simProgress}
                  onChange={(e) => onSeekSim(Number(e.target.value))}
                  aria-label="刀路仿真进度"
                  className="w-24 sm:w-32 accent-blue-500 h-1 cursor-pointer"
                />
                <span className="num-mono text-[10px] text-slate-400 w-10 text-right">
                  {(simProgress * 100).toFixed(1)}%
                </span>
                {onChangeSimSpeed && (
                  <SimSpeedSelect
                    dark
                    speed={simSpeed}
                    onChange={onChangeSimSpeed}
                    totalEstimatedSeconds={plan?.total_estimated_seconds}
                  />
                )}
              </div>
            </>
          )}
        </div>
      )}

      {/* 左下角手势速查条（无 DRO 且无选中浮窗时显示） */}
      {selectedFeatureIds.length === 0 && selectedGeomRefs.length === 0 && !droState && (
        <div className="absolute bottom-2.5 left-2.5 text-[10.5px] text-slate-600 bg-white/85 backdrop-blur px-2.5 py-1 rounded border border-slate-300/80 pointer-events-none flex items-center gap-2 shadow-sm">
          <Eye className="w-3 h-3 text-slate-500 shrink-0" />
          {navMode === 'fusion' ? (
            <span>
              <strong>触控板</strong>：双指平移 · Shift+双指旋转 · 双指捏合缩放
              <span className="mx-1.5 text-slate-300">|</span>
              <strong>鼠标</strong>：中键平移 · 右键/Shift+中键旋转 · 滚轮缩放 · F 居中
              <span className="mx-1.5 text-slate-300">|</span>
              <strong>快捷键</strong>：⌘/Ctrl+Z/Y 撤销重做 · A/C/V/X 全选复制粘贴
            </span>
          ) : (
            <span>左键拖动旋转 · 右键拖动平移 · 滚轮缩放 · 单击部位选中（Shift 多选）</span>
          )}
        </div>
      )}
      {/* 空白新建工程 3D 基准面选择浮条（不遮挡中央三基准面，支持直接点 3D 平面或点下方按钮铺平进草图） */}
      {part.has_body === false && viewMode === 'model' && (onOpenSketchOnPlane || onOpenSketch) && (
        <div className="absolute bottom-11 left-1/2 -translate-x-1/2 z-10 bg-white/95 backdrop-blur border border-slate-300 rounded-xl shadow-xl px-4 py-2.5 text-center space-y-2 max-w-lg">
          <div className="text-[11.5px] font-semibold text-slate-900">
            全新空白工程 · 请在 3D 视口或下方选择基准平面铺平画 2D 草图
          </div>
          <div className="flex flex-wrap items-center justify-center gap-1.5">
            <button
              type="button"
              onClick={() =>
                onOpenSketchOnPlane
                  ? onOpenSketchOnPlane({
                      id: 'plane_xy_datum',
                      label: 'XY 平面 (Z=0)',
                      zOffset: 0,
                      boundsX: [0, part.length_x || 100],
                      boundsY: [0, part.width_y || 80],
                    })
                  : onOpenSketch?.()
              }
              className="h-7 px-3 rounded-md bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-semibold inline-flex items-center gap-1.5 shadow-xs"
            >
              <PencilRuler className="w-3.5 h-3.5" />
              <span>XY 顶面基准面（推荐）</span>
            </button>
            <button
              type="button"
              onClick={() =>
                onOpenSketchOnPlane?.({
                  id: 'plane_xz_datum',
                  label: 'XZ 平面 (Y=0)',
                  zOffset: 0,
                  boundsX: [0, part.length_x || 100],
                  boundsY: [0, part.thickness_z || 60],
                  isSideFace: true,
                })
              }
              className="h-7 px-2.5 rounded-md border border-emerald-300 bg-emerald-50 hover:bg-emerald-100 text-emerald-900 text-[11px] font-medium"
            >
              XZ 前视面
            </button>
            <button
              type="button"
              onClick={() =>
                onOpenSketchOnPlane?.({
                  id: 'plane_yz_datum',
                  label: 'YZ 平面 (X=0)',
                  zOffset: 0,
                  boundsX: [0, part.width_y || 80],
                  boundsY: [0, part.thickness_z || 60],
                  isSideFace: true,
                })
              }
              className="h-7 px-2.5 rounded-md border border-amber-300 bg-amber-50 hover:bg-amber-100 text-amber-900 text-[11px] font-medium"
            >
              YZ 右视面
            </button>
          </div>
          <div className="text-[10.5px] text-slate-500">
            进入 2D 草图后可手动画图、标尺寸或用 AI 编辑草图，也可直接在右侧「大白话建模」一句话生成零件。
          </div>
        </div>
      )}

      {/* 正在 3D 顶面拖动任意组件（雕刻/圆孔/型腔/槽）时的实时智能距离标尺浮标 + 顶部读数汇总 */}
      {dragHud && (
        <>
          {dragHud.labels.map((lbl) => (
            <div
              key={lbl.id}
              style={{ left: `${lbl.x}px`, top: `${lbl.y}px` }}
              className={`absolute -translate-x-1/2 -translate-y-1/2 z-20 pointer-events-none px-1.5 py-0.5 rounded shadow-md num-mono text-[10.5px] font-semibold whitespace-nowrap border ${
                lbl.tone === 'peer'
                  ? 'bg-cyan-950/92 text-cyan-100 border-cyan-400/70'
                  : 'bg-orange-950/92 text-orange-100 border-orange-400/70'
              }`}
            >
              {lbl.text} mm
            </div>
          ))}
          <div className="absolute top-12 left-1/2 -translate-x-1/2 z-20 pointer-events-none bg-[#181b20]/94 text-white px-3 py-1.5 rounded-md shadow-xl border border-slate-600/80 flex flex-wrap items-center gap-2 text-[11px]">
            <span className="font-semibold text-blue-300">拖动 {dragHud.label}</span>
            <span className="num-mono font-bold text-white">
              X{dragHud.x.toFixed(1)} · Y{dragHud.y.toFixed(1)}
            </span>
            <span className="text-slate-500">|</span>
            <span className="num-mono text-orange-300">
              左 {dragHud.dLeft.toFixed(1)} · 右 {dragHud.dRight.toFixed(1)} · 底 {dragHud.dBottom.toFixed(1)} · 顶 {dragHud.dTop.toFixed(1)}
            </span>
            {dragHud.nearestText && (
              <>
                <span className="text-slate-500">|</span>
                <span className="num-mono text-cyan-300">{dragHud.nearestText}</span>
              </>
            )}
          </div>
        </>
      )}

      {/* 仿真过切 / 残留余量热力体检汇总浮条 */}
      {isSimMode && simAuditMode && simAuditResult && (
        <div className="absolute top-12 left-2.5 z-20 bg-[#181b20]/94 text-white px-3 py-2 rounded-lg shadow-xl border border-slate-600/80 text-[11px] flex flex-wrap items-center gap-3 pointer-events-none">
          <span className="font-semibold text-emerald-300">
            热力体检 · 合格率 {simAuditResult.passRatePct}%
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-sm bg-[#26c775]" />
            <span>合格(±0.25mm)</span>
          </span>
          <span className="inline-flex items-center gap-1 text-amber-300">
            <span className="w-2.5 h-2.5 rounded-sm bg-[#f5991f]" />
            <span>
              残留/漏切 {simAuditResult.undercutCount > 0 ? `最大+${simAuditResult.maxUndercutMm}mm` : '无'}
            </span>
          </span>
          <span className="inline-flex items-center gap-1 text-red-300">
            <span className="w-2.5 h-2.5 rounded-sm bg-[#eb2e38]" />
            <span>
              过切 {simAuditResult.overcutCount > 0 ? `最大-${simAuditResult.maxOvercutMm}mm` : '0 处'}
            </span>
          </span>
        </div>
      )}

      {/* 仿真 100% 对账浮条：模型 vs 仿真结果 */}
      {isSimMode && simReconcile && (
        <div className={`absolute top-12 left-1/2 -translate-x-1/2 z-20 px-3 py-1.5 rounded-lg shadow-lg border text-[11px] font-medium ${
          simReconcile.ok
            ? 'bg-emerald-50/95 border-emerald-300 text-emerald-900 pointer-events-none'
            : 'bg-amber-50/95 border-amber-400 text-amber-950'
        }`}>
          {simReconcile.message}
          {!simReconcile.ok && replanTimeout && (
            <div className="text-[10.5px] text-amber-800 mt-0.5">重算超时（8s 没等到新刀路）→ 请 Ctrl/⌘⇧R 硬刷新页面</div>
          )}
          {!simReconcile.ok && onReplan && (
            <button
              type="button"
              onClick={() => { setReplanBusy(true); setReplanTimeout(false); onReplan(); }}
              disabled={replanBusy}
              className="ml-2 underline font-semibold hover:text-amber-700 disabled:opacity-50"
              title="刀路可能是旧版本算的 / 改了参数没重算 → 点此重新生成刀路"
            >
              {replanBusy ? '⏳ 重算中…' : '🔄 重新算刀路'}
            </button>
          )}
        </div>
      )}

      {/* 3D 视口右键上下文菜单 */}
      <ContextMenu menu={ctxMenu} onClose={() => setCtxMenu(null)} />
    </div>
  );
};
