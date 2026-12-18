import type { PartModel, SketchEntity } from '../types/cnc';
import { arcSegmentCount } from './arcSampling';

export interface Pt {
  x: number;
  y: number;
}

export type SnapKind = 'midpoint' | 'endpoint' | 'center' | 'intersection' | 'align';
export type AngleConstraintKind = 'none' | 'H' | 'V' | 'perp';

export interface SegmentItem {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  dir: [number, number];
  label: string;
}

export interface SnapPointItem {
  x: number;
  y: number;
  kind: Exclude<SnapKind, 'align'>;
  label: string;
  hostDir?: [number, number];
}

export interface SnapTargets {
  segments: SegmentItem[];
  points: SnapPointItem[];
  alignXs: Array<{ val: number; label: string }>;
  alignYs: Array<{ val: number; label: string }>;
}

export interface SmartSnapResult {
  x: number;
  y: number;
  label?: string;
  snapKind?: SnapKind;
  snapHostDir?: [number, number];
  angleConstraint: AngleConstraintKind;
  perpRefDir?: [number, number];
  lengthMm?: number;
  angleDeg?: number;
  guides: Array<{ x1: number; y1: number; x2: number; y2: number; kind: 'align' | 'perp' }>;
  hoveredSegmentMidpoint?: { x: number; y: number; label: string; hostDir: [number, number] };
}

export function round1(v: number): number {
  return Math.round(v * 10) / 10;
}

export function round2(v: number): number {
  return Math.round(v * 100) / 100;
}

function unitDir(x1: number, y1: number, x2: number, y2: number): [number, number] | null {
  const len = Math.hypot(x2 - x1, y2 - y1);
  if (len < 1e-6) return null;
  return [(x2 - x1) / len, (y2 - y1) / len];
}

function distToSegment(px: number, py: number, s: SegmentItem): number {
  const vx = s.x2 - s.x1;
  const vy = s.y2 - s.y1;
  const l2 = vx * vx + vy * vy;
  if (l2 < 1e-8) return Math.hypot(px - s.x1, py - s.y1);
  const t = Math.max(0, Math.min(1, ((px - s.x1) * vx + (py - s.y1) * vy) / l2));
  return Math.hypot(px - (s.x1 + t * vx), py - (s.y1 + t * vy));
}

function segmentIntersection(a: SegmentItem, b: SegmentItem): Pt | null {
  const x1 = a.x1;
  const y1 = a.y1;
  const x2 = a.x2;
  const y2 = a.y2;
  const x3 = b.x1;
  const y3 = b.y1;
  const x4 = b.x2;
  const y4 = b.y2;
  const denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4);
  if (Math.abs(denom) < 1e-6) return null;
  const t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom;
  const u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / denom;
  if (t >= -0.001 && t <= 1.001 && u >= -0.001 && u <= 1.001) {
    return { x: round2(x1 + t * (x2 - x1)), y: round2(y1 + t * (y2 - y1)) };
  }
  return null;
}

/** 提取草图中所有线段的端点、中点、圆心、交点及对齐辅助线基准 */
export function extractSnapTargets(part: PartModel, sketches: SketchEntity[]): SnapTargets {
  const lx = part.length_x;
  const ly = part.width_y;
  const segments: SegmentItem[] = [];
  const points: SnapPointItem[] = [];
  const alignXs: Array<{ val: number; label: string }> = [
    { val: 0, label: '左边界 X=0' },
    { val: round2(lx / 2), label: '零件中心 X' },
    { val: lx, label: `右边界 X=${lx}` },
  ];
  const alignYs: Array<{ val: number; label: string }> = [
    { val: 0, label: '底边界 Y=0' },
    { val: round2(ly / 2), label: '零件中心 Y' },
    { val: ly, label: `顶边界 Y=${ly}` },
  ];

  const pushSeg = (x1: number, y1: number, x2: number, y2: number, label: string, addMid = true) => {
    const dir = unitDir(x1, y1, x2, y2);
    if (!dir) return;
    segments.push({ x1, y1, x2, y2, dir, label });
    points.push({ x: round2(x1), y: round2(y1), kind: 'endpoint', label: `${label}端点`, hostDir: dir });
    points.push({ x: round2(x2), y: round2(y2), kind: 'endpoint', label: `${label}端点`, hostDir: dir });
    if (addMid) {
      points.push({
        x: round2((x1 + x2) / 2),
        y: round2((y1 + y2) / 2),
        kind: 'midpoint',
        label: `${label}中点`,
        hostDir: dir,
      });
    }
  };

  // 1. 零件外框四边
  pushSeg(0, 0, lx, 0, '底边');
  pushSeg(lx, 0, lx, ly, '右边');
  pushSeg(lx, ly, 0, ly, '顶边');
  pushSeg(0, ly, 0, 0, '左边');
  points.push({ x: round2(lx / 2), y: round2(ly / 2), kind: 'center', label: '零件中心' });

  // 2. 草图图元
  const lineSegsForIntersect: SegmentItem[] = [];
  for (const s of sketches) {
    if ((s.kind === 'line' || s.kind === 'centerline') && s.x1 != null && s.y1 != null && s.x2 != null && s.y2 != null) {
      const name = s.kind === 'centerline' ? '中心线' : '直线';
      pushSeg(s.x1, s.y1, s.x2, s.y2, name);
      const d = unitDir(s.x1, s.y1, s.x2, s.y2);
      if (d) lineSegsForIntersect.push({ x1: s.x1, y1: s.y1, x2: s.x2, y2: s.y2, dir: d, label: name });
      alignXs.push({ val: round2(s.x1), label: name }, { val: round2(s.x2), label: name }, { val: round2((s.x1 + s.x2) / 2), label: `${name}中点` });
      alignYs.push({ val: round2(s.y1), label: name }, { val: round2(s.y2), label: name }, { val: round2((s.y1 + s.y2) / 2), label: `${name}中点` });
    } else if ((s.kind === 'rect' || s.kind === 'slot') && s.cx != null && s.cy != null && s.width && s.height) {
      points.push({ x: s.cx, y: s.cy, kind: 'center', label: s.kind === 'slot' ? '槽中心' : '矩形中心' });
      alignXs.push({ val: s.cx, label: '图元中心' });
      alignYs.push({ val: s.cy, label: '图元中心' });
      const hw = s.width / 2;
      const hh = s.height / 2;
      pushSeg(s.cx - hw, s.cy - hh, s.cx + hw, s.cy - hh, '矩形底边');
      pushSeg(s.cx + hw, s.cy - hh, s.cx + hw, s.cy + hh, '矩形右边');
      pushSeg(s.cx + hw, s.cy + hh, s.cx - hw, s.cy + hh, '矩形顶边');
      pushSeg(s.cx - hw, s.cy + hh, s.cx - hw, s.cy - hh, '矩形左边');
    } else if (s.kind === 'arc' && s.x1 != null && s.y1 != null && s.x2 != null && s.y2 != null) {
      points.push({ x: round2(s.x1), y: round2(s.y1), kind: 'endpoint', label: '圆弧端点' });
      points.push({ x: round2(s.x2), y: round2(s.y2), kind: 'endpoint', label: '圆弧端点' });
      if (s.mid_x != null && s.mid_y != null) {
        points.push({ x: round2(s.mid_x), y: round2(s.mid_y), kind: 'midpoint', label: '圆弧中点' });
        const arcInfo = computeArcFrom3Points(
          { x: s.x1, y: s.y1 },
          { x: s.x2, y: s.y2 },
          { x: s.mid_x, y: s.mid_y },
        );
        if (arcInfo) {
          points.push({ x: round2(arcInfo.cx), y: round2(arcInfo.cy), kind: 'center', label: '圆弧圆心' });
          alignXs.push({ val: round2(arcInfo.cx), label: '圆弧圆心' });
          alignYs.push({ val: round2(arcInfo.cy), label: '圆弧圆心' });
        }
      }
    } else if (s.kind === 'circle' && s.cx != null && s.cy != null && s.diameter) {
      points.push({ x: s.cx, y: s.cy, kind: 'center', label: '圆心' });
      const r = s.diameter / 2;
      points.push({ x: round2(s.cx + r), y: s.cy, kind: 'endpoint', label: '象限点' });
      points.push({ x: round2(s.cx - r), y: s.cy, kind: 'endpoint', label: '象限点' });
      points.push({ x: s.cx, y: round2(s.cy + r), kind: 'endpoint', label: '象限点' });
      points.push({ x: s.cx, y: round2(s.cy - r), kind: 'endpoint', label: '象限点' });
      alignXs.push({ val: s.cx, label: '圆心' });
      alignYs.push({ val: s.cy, label: '圆心' });
    } else if (s.kind === 'polygon' && s.points && s.points.length >= 2) {
      for (let i = 0; i < s.points.length; i++) {
        const a = s.points[i];
        const b = s.points[(i + 1) % s.points.length];
        pushSeg(a[0], a[1], b[0], b[1], '多边形边');
      }
      const xs = s.points.map((p) => p[0]);
      const ys = s.points.map((p) => p[1]);
      points.push({
        x: round2(xs.reduce((acc, v) => acc + v, 0) / xs.length),
        y: round2(ys.reduce((acc, v) => acc + v, 0) / ys.length),
        kind: 'center',
        label: '多边形中心',
      });
    }
  }

  // 3. 直线/中心线交点
  for (let i = 0; i < lineSegsForIntersect.length; i++) {
    for (let j = i + 1; j < lineSegsForIntersect.length; j++) {
      const inter = segmentIntersection(lineSegsForIntersect[i], lineSegsForIntersect[j]);
      if (inter) {
        points.push({ x: inter.x, y: inter.y, kind: 'intersection', label: '交点' });
      }
    }
  }

  // 4. 已有 3D 特征中心
  for (const f of part.features) {
    if (f.type === 'hole' || f.type === 'pocket' || f.type === 'slot' || f.type === 'boss') {
      points.push({ x: round2(f.x), y: round2(f.y), kind: 'center', label: `特征中心(${f.name})` });
      alignXs.push({ val: round2(f.x), label: f.name });
      alignYs.push({ val: round2(f.y), label: f.name });
    }
  }

  return { segments, points, alignXs, alignYs };
}

/** 计算智能捕捉 + 中点高亮 + 水平/竖直/90°直角自动锁正 */
export function computeSmartSnap(params: {
  raw: Pt;
  origin: Pt | null;
  targets: SnapTargets;
  snapStep: number;
  tol: number;
  perpRefDirs?: Array<[number, number]>;
}): SmartSnapResult {
  const { raw, origin, targets, snapStep, tol, perpRefDirs = [] } = params;

  // 悬停线段检测：当鼠标靠近任意线段时，显示该线的中点 △ 供快速对准线中心
  let hoveredSegmentMidpoint: SmartSnapResult['hoveredSegmentMidpoint'];
  let bestSegDist = tol * 1.15;
  for (const seg of targets.segments) {
    const d = distToSegment(raw.x, raw.y, seg);
    if (d < bestSegDist) {
      bestSegDist = d;
      hoveredSegmentMidpoint = {
        x: round2((seg.x1 + seg.x2) / 2),
        y: round2((seg.y1 + seg.y2) / 2),
        label: `${seg.label}中点`,
        hostDir: seg.dir,
      };
    }
  }

  // 1. 强几何点捕捉（优先顺序：中点 > 交点 > 圆心 > 端点）
  const kindRank: Record<SnapPointItem['kind'], number> = {
    midpoint: 1,
    intersection: 2,
    center: 3,
    endpoint: 4,
  };
  let bestPt: SnapPointItem | null = null;
  let bestScore = Infinity;
  for (const pt of targets.points) {
    const d = Math.hypot(raw.x - pt.x, raw.y - pt.y);
    if (d <= tol) {
      const score = kindRank[pt.kind] * 100 + d;
      if (score < bestScore) {
        bestScore = score;
        bestPt = pt;
      }
    }
  }

  if (bestPt) {
    const res: SmartSnapResult = {
      x: bestPt.x,
      y: bestPt.y,
      label: bestPt.label,
      snapKind: bestPt.kind,
      snapHostDir: bestPt.hostDir,
      angleConstraint: 'none',
      guides: [],
      hoveredSegmentMidpoint,
    };
    if (origin) {
      const dx = res.x - origin.x;
      const dy = res.y - origin.y;
      const len = Math.hypot(dx, dy);
      if (len > 0.1) {
        res.lengthMm = round2(len);
        res.angleDeg = round1((Math.atan2(dy, dx) * 180) / Math.PI);
        if (Math.abs(dy) < 0.05) res.angleConstraint = 'H';
        else if (Math.abs(dx) < 0.05) res.angleConstraint = 'V';
      }
    }
    return res;
  }

  // 2. 正在拉直线/中心线/多边形边时的几何角度约束（⊥ 90°直角 / H 水平 / V 竖直）
  let sx = raw.x;
  let sy = raw.y;
  let angleConstraint: AngleConstraintKind = 'none';
  let perpRefDir: [number, number] | undefined;
  let label: string | undefined;
  let snapKind: SnapKind | undefined;
  const guides: SmartSnapResult['guides'] = [];

  if (origin) {
    const vx = raw.x - origin.x;
    const vy = raw.y - origin.y;
    const rawLen = Math.hypot(vx, vy);
    const angleTolRad = (3.8 * Math.PI) / 180;

    if (rawLen > 2.0) {
      // 2a. 优先检测与停靠母线或上一条线段的 90° 垂直约束 (⊥)
      for (const refDir of perpRefDirs) {
        const dot = (vx * refDir[0] + vy * refDir[1]) / rawLen;
        if (Math.abs(dot) <= Math.sin(angleTolRad)) {
          // 垂直方向单位向量 (-ry, rx)
          const px = -refDir[1];
          const py = refDir[0];
          const proj = vx * px + vy * py;
          const snappedLen = Math.round(proj / snapStep) * snapStep;
          sx = round2(origin.x + snappedLen * px);
          sy = round2(origin.y + snappedLen * py);
          angleConstraint = 'perp';
          perpRefDir = refDir;
          label = '90° 直角 (⊥)';
          // 延伸垂直导引虚线
          guides.push({
            x1: origin.x - px * 20,
            y1: origin.y - py * 20,
            x2: origin.x + px * (Math.abs(snappedLen) + 30) * Math.sign(snappedLen || 1),
            y2: origin.y + py * (Math.abs(snappedLen) + 30) * Math.sign(snappedLen || 1),
            kind: 'perp',
          });
          break;
        }
      }

      // 2b. 水平 (H) / 竖直 (V) 锁正
      if (angleConstraint === 'none') {
        const ang = Math.atan2(vy, vx);
        if (Math.abs(Math.sin(ang)) <= Math.sin(angleTolRad)) {
          sx = round2(Math.round(raw.x / snapStep) * snapStep);
          sy = round2(origin.y);
          angleConstraint = 'H';
          label = '水平 (0°/180°)';
        } else if (Math.abs(Math.cos(ang)) <= Math.sin(angleTolRad)) {
          sx = round2(origin.x);
          sy = round2(Math.round(raw.y / snapStep) * snapStep);
          angleConstraint = 'V';
          label = '竖直 (90°)';
        }
      }
    }
  }

  // 3. 若未被角度锁死两个自由度，检测 X / Y 基准对齐辅助虚线
  const alignTol = tol * 0.72;
  if (angleConstraint !== 'V') {
    for (const ax of targets.alignXs) {
      if (Math.abs(raw.x - ax.val) <= alignTol) {
        sx = ax.val;
        snapKind = 'align';
        label = label ?? `对齐 ${ax.label}`;
        guides.push({ x1: ax.val, y1: Math.min(raw.y, origin?.y ?? raw.y) - 40, x2: ax.val, y2: Math.max(raw.y, origin?.y ?? raw.y) + 40, kind: 'align' });
        break;
      }
    }
  }
  if (angleConstraint !== 'H') {
    for (const ay of targets.alignYs) {
      if (Math.abs(raw.y - ay.val) <= alignTol) {
        sy = ay.val;
        snapKind = 'align';
        label = label ?? `对齐 ${ay.label}`;
        guides.push({ x1: Math.min(raw.x, origin?.x ?? raw.x) - 40, y1: ay.val, x2: Math.max(raw.x, origin?.x ?? raw.x) + 40, y2: ay.val, kind: 'align' });
        break;
      }
    }
  }

  // 4. 网格步距收尾（仅限未对齐且未锁定轴）
  if (angleConstraint === 'none' && snapKind !== 'align') {
    sx = round2(Math.round(raw.x / snapStep) * snapStep);
    sy = round2(Math.round(raw.y / snapStep) * snapStep);
  } else {
    sx = round2(sx);
    sy = round2(sy);
  }

  let lengthMm: number | undefined;
  let angleDeg: number | undefined;
  if (origin) {
    const dx = sx - origin.x;
    const dy = sy - origin.y;
    const len = Math.hypot(dx, dy);
    lengthMm = round2(len);
    angleDeg = len > 0.05 ? round1((Math.atan2(dy, dx) * 180) / Math.PI) : 0;
  }

  return {
    x: sx,
    y: sy,
    label,
    snapKind,
    angleConstraint,
    perpRefDir,
    lengthMm,
    angleDeg,
    guides,
    hoveredSegmentMidpoint,
  };
}

/** 点 p 关于无限直线 (ax,ay)-(bx,by) 的精确镜像反射 */
function reflectPt(px: number, py: number, ax: number, ay: number, bx: number, by: number): [number, number] {
  const dx = bx - ax;
  const dy = by - ay;
  const len = Math.hypot(dx, dy);
  if (len < 1e-6) return [px, py];
  // 法向量 n = (-dy/len, dx/len)
  const nx = -dy / len;
  const ny = dx / len;
  const dist = (px - ax) * nx + (py - ay) * ny;
  return [round2(px - 2 * dist * nx), round2(py - 2 * dist * ny)];
}

/** 精确镜像所选草图图元（支持任意中心线 / 直线角度反射） */
export function mirrorEntitiesAcrossLine(
  entities: SketchEntity[],
  axis: { x1: number; y1: number; x2: number; y2: number },
  idPrefix = 'sk_mir',
): SketchEntity[] {
  const ang = Math.atan2(axis.y2 - axis.y1, axis.x2 - axis.x1);
  // 若镜像轴接近 ±45°/±135°，矩形和直槽的宽高对调
  const swapWH = Math.abs(Math.sin(2 * ang)) > 0.72;
  const out: SketchEntity[] = [];

  entities.forEach((ent, idx) => {
    const nid = `${idPrefix}_${idx}_${Date.now().toString().slice(-4)}`;
    const copy: SketchEntity = {
      ...ent,
      id: nid,
      linked_feature_id: null,
      label: `${ent.label || ent.kind} (镜像)`,
    };
    if ((ent.kind === 'line' || ent.kind === 'centerline') && ent.x1 != null && ent.y1 != null && ent.x2 != null && ent.y2 != null) {
      const [rx1, ry1] = reflectPt(ent.x1, ent.y1, axis.x1, axis.y1, axis.x2, axis.y2);
      const [rx2, ry2] = reflectPt(ent.x2, ent.y2, axis.x1, axis.y1, axis.x2, axis.y2);
      copy.x1 = rx1;
      copy.y1 = ry1;
      copy.x2 = rx2;
      copy.y2 = ry2;
    } else if (ent.kind === 'polygon' && ent.points) {
      copy.points = ent.points.map(([px, py]) => reflectPt(px, py, axis.x1, axis.y1, axis.x2, axis.y2));
    } else if (ent.cx != null && ent.cy != null) {
      const [rcx, rcy] = reflectPt(ent.cx, ent.cy, axis.x1, axis.y1, axis.x2, axis.y2);
      copy.cx = rcx;
      copy.cy = rcy;
      if (swapWH && (ent.kind === 'rect' || ent.kind === 'slot')) {
        copy.width = ent.height;
        copy.height = ent.width;
      }
    }
    out.push(copy);
  });
  return out;
}

function cloneTranslatedEntity(ent: SketchEntity, dx: number, dy: number, nid: string, suffix: string): SketchEntity {
  const copy: SketchEntity = {
    ...ent,
    id: nid,
    linked_feature_id: null,
    label: `${ent.label || ent.kind}${suffix}`,
  };
  if ((ent.kind === 'line' || ent.kind === 'centerline') && ent.x1 != null && ent.y1 != null && ent.x2 != null && ent.y2 != null) {
    copy.x1 = round2(ent.x1 + dx);
    copy.y1 = round2(ent.y1 + dy);
    copy.x2 = round2(ent.x2 + dx);
    copy.y2 = round2(ent.y2 + dy);
  } else if (ent.kind === 'polygon' && ent.points) {
    copy.points = ent.points.map(([px, py]) => [round2(px + dx), round2(py + dy)]);
  } else if (ent.cx != null && ent.cy != null) {
    copy.cx = round2(ent.cx + dx);
    copy.cy = round2(ent.cy + dy);
  }
  return copy;
}

/** 矩形阵列（跳过原点 (0,0) 本身） */
export function rectangularPatternEntities(
  entities: SketchEntity[],
  opts: { nx: number; ny: number; dx: number; dy: number; symmetric?: boolean },
  idPrefix = 'sk_rpat',
): SketchEntity[] {
  const nx = Math.max(1, Math.min(12, Math.round(opts.nx)));
  const ny = Math.max(1, Math.min(12, Math.round(opts.dy === 0 && opts.ny === 1 ? 1 : opts.ny)));
  const out: SketchEntity[] = [];
  const xStart = opts.symmetric ? -Math.floor((nx - 1) / 2) : 0;
  const yStart = opts.symmetric ? -Math.floor((ny - 1) / 2) : 0;
  let seq = 0;

  for (let ix = 0; ix < nx; ix++) {
    for (let iy = 0; iy < ny; iy++) {
      const kx = xStart + ix;
      const ky = yStart + iy;
      if (kx === 0 && ky === 0) continue;
      for (const ent of entities) {
        seq += 1;
        out.push(
          cloneTranslatedEntity(
            ent,
            kx * opts.dx,
            ky * opts.dy,
            `${idPrefix}_${seq}_${Date.now().toString().slice(-4)}`,
            ` 阵列(${ix + 1},${iy + 1})`,
          ),
        );
      }
    }
  }
  return out;
}

function rotatePtAround(px: number, py: number, cx: number, cy: number, rad: number): [number, number] {
  const c = Math.cos(rad);
  const s = Math.sin(rad);
  const rx = px - cx;
  const ry = py - cy;
  return [round2(cx + rx * c - ry * s), round2(cy + rx * s + ry * c)];
}

/** 圆形/圆周均布阵列（围绕 cx,cy 均匀复制 count-1 份） */
export function circularPatternEntities(
  entities: SketchEntity[],
  opts: { cx: number; cy: number; count: number; totalAngleDeg?: number; rotateItems?: boolean },
  idPrefix = 'sk_cpat',
): SketchEntity[] {
  const count = Math.max(2, Math.min(24, Math.round(opts.count)));
  const totalDeg = opts.totalAngleDeg ?? 360;
  const fullCircle = Math.abs(totalDeg - 360) < 0.5;
  const stepDeg = fullCircle ? 360 / count : totalDeg / Math.max(1, count - 1);
  const out: SketchEntity[] = [];
  let seq = 0;

  for (let k = 1; k < count; k++) {
    const rad = (k * stepDeg * Math.PI) / 180;
    for (const ent of entities) {
      seq += 1;
      const copy: SketchEntity = {
        ...ent,
        id: `${idPrefix}_${seq}_${Date.now().toString().slice(-4)}`,
        linked_feature_id: null,
        label: `${ent.label || ent.kind} 圆阵#${k + 1}`,
      };
      if ((ent.kind === 'line' || ent.kind === 'centerline') && ent.x1 != null && ent.y1 != null && ent.x2 != null && ent.y2 != null) {
        const [rx1, ry1] = rotatePtAround(ent.x1, ent.y1, opts.cx, opts.cy, rad);
        const [rx2, ry2] = rotatePtAround(ent.x2, ent.y2, opts.cx, opts.cy, rad);
        copy.x1 = rx1;
        copy.y1 = ry1;
        copy.x2 = rx2;
        copy.y2 = ry2;
      } else if (ent.kind === 'polygon' && ent.points) {
        copy.points = ent.points.map(([px, py]) => rotatePtAround(px, py, opts.cx, opts.cy, rad));
      } else if (ent.cx != null && ent.cy != null) {
        const [rcx, rcy] = rotatePtAround(ent.cx, ent.cy, opts.cx, opts.cy, rad);
        copy.cx = rcx;
        copy.cy = rcy;
        if (opts.rotateItems && (ent.kind === 'rect' || ent.kind === 'slot') && ent.width && ent.height) {
          // 若旋转接近 90°/270° 奇数倍，对调宽高近似表现
          if (Math.abs(Math.sin(rad)) > 0.72) {
            copy.width = ent.height;
            copy.height = ent.width;
          }
        }
      }
      out.push(copy);
    }
  }
  return out;
}

/** 等距偏移图元（distance > 0 外扩，distance < 0 内缩） */
export function offsetSketchEntity(ent: SketchEntity, distance: number, idPrefix = 'sk_off'): SketchEntity | null {
  const nid = `${idPrefix}_${Date.now().toString().slice(-5)}`;
  if (ent.kind === 'circle' && ent.diameter) {
    const nd = round2(ent.diameter + distance * 2);
    if (nd < 1) return null;
    return { ...ent, id: nid, linked_feature_id: null, diameter: nd, label: `偏移圆 Ø${round1(nd)}` };
  }
  if ((ent.kind === 'rect' || ent.kind === 'slot') && ent.width && ent.height) {
    const nw = round2(ent.width + distance * 2);
    const nh = round2(ent.height + distance * 2);
    if (nw < 2 || nh < 2) return null;
    const nr = Math.max(0, round2((ent.corner_radius ?? 0) + distance));
    return {
      ...ent,
      id: nid,
      linked_feature_id: null,
      width: nw,
      height: nh,
      corner_radius: ent.kind === 'slot' ? round2(Math.min(nw, nh) / 2) : Math.min(nr, Math.min(nw, nh) / 2 - 0.1),
      label: `偏移${ent.kind === 'slot' ? '槽' : '矩形'} ${round1(nw)}×${round1(nh)}`,
    };
  }
  if ((ent.kind === 'line' || ent.kind === 'centerline') && ent.x1 != null && ent.y1 != null && ent.x2 != null && ent.y2 != null) {
    const d = unitDir(ent.x1, ent.y1, ent.x2, ent.y2);
    if (!d) return null;
    const nx = -d[1];
    const ny = d[0];
    return {
      ...ent,
      id: nid,
      linked_feature_id: null,
      x1: round2(ent.x1 + nx * distance),
      y1: round2(ent.y1 + ny * distance),
      x2: round2(ent.x2 + nx * distance),
      y2: round2(ent.y2 + ny * distance),
      label: `${ent.label || '线段'} 偏移`,
    };
  }
  if (ent.kind === 'polygon' && ent.points && ent.points.length >= 3) {
    const pts = ent.points;
    const cx = pts.reduce((a, p) => a + p[0], 0) / pts.length;
    const cy = pts.reduce((a, p) => a + p[1], 0) / pts.length;
    const nextPts = pts.map(([px, py]) => {
      const vx = px - cx;
      const vy = py - cy;
      const r = Math.hypot(vx, vy) || 1;
      const nr = Math.max(1, r + distance);
      return [round2(cx + (vx / r) * nr), round2(cy + (vy / r) * nr)];
    });
    return { ...ent, id: nid, linked_feature_id: null, points: nextPts, label: '偏移多边形' };
  }
  return null;
}

/** 移动 / 旋转选中的草图图元（支持原地变换或复制） */
export function transformSketchEntities(
  entities: SketchEntity[],
  opts: { dx: number; dy: number; angleDeg: number; cx: number; cy: number; copy: boolean },
  idPrefix = 'sk_xf',
): SketchEntity[] {
  const rad = (opts.angleDeg * Math.PI) / 180;
  return entities.map((ent, idx) => {
    const res: SketchEntity = {
      ...ent,
      id: opts.copy ? `${idPrefix}_${idx}_${Date.now().toString().slice(-4)}` : ent.id,
      linked_feature_id: opts.copy ? null : ent.linked_feature_id,
    };
    const xform = (px: number, py: number): [number, number] => {
      const [rx, ry] = Math.abs(rad) > 1e-5 ? rotatePtAround(px, py, opts.cx, opts.cy, rad) : [px, py];
      return [round2(rx + opts.dx), round2(ry + opts.dy)];
    };
    if ((ent.kind === 'line' || ent.kind === 'centerline') && ent.x1 != null && ent.y1 != null && ent.x2 != null && ent.y2 != null) {
      [res.x1, res.y1] = xform(ent.x1, ent.y1);
      [res.x2, res.y2] = xform(ent.x2, ent.y2);
    } else if (ent.kind === 'polygon' && ent.points) {
      res.points = ent.points.map(([px, py]) => xform(px, py));
    } else if (ent.cx != null && ent.cy != null) {
      [res.cx, res.cy] = xform(ent.cx, ent.cy);
      if ((ent.kind === 'rect' || ent.kind === 'slot') && Math.abs(Math.sin(rad)) > 0.72) {
        res.width = ent.height;
        res.height = ent.width;
      }
    }
    return res;
  });
}

/** 生成正 N 边形（如正六边形螺母沉台/梅花轮廓） */
export function createRegularPolygonEntity(
  cx: number,
  cy: number,
  radius: number,
  sides: number,
  rotationDeg = 0,
  id = `sk_rpoly_${Date.now().toString().slice(-5)}`,
): SketchEntity {
  const n = Math.max(3, Math.min(24, Math.round(sides)));
  const r = Math.max(1.5, radius);
  const startRad = (rotationDeg * Math.PI) / 180;
  const pts: number[][] = [];
  for (let i = 0; i < n; i++) {
    const a = startRad + (i / n) * Math.PI * 2;
    pts.push([round2(cx + Math.cos(a) * r), round2(cy + Math.sin(a) * r)]);
  }
  return {
    id,
    kind: 'polygon',
    construction: false,
    points: pts,
    label: `正${n}边形 R${round1(r)}`,
  };
}

/**
 * 当特征尺寸/深度/圆角/倒角/通盲孔属性变更时，自动同步特征名称中的数字文本，
 * 避免左侧工程树与 3D 选中标签继续显示旧尺寸（如 Ø20 改 Ø26、R3 改 R6、盲孔打穿改通孔）。
 */
export function syncFeatureDisplayNames(part: PartModel): PartModel {
  if (!part.features || part.features.length === 0) return part;
  let changed = false;
  const nextFeatures = part.features.map((f) => {
    let nextName = f.name;
    if (f.type === 'hole' && f.diameter) {
      const dStr = `${round1(f.diameter)}`;
      const depStr = `${round1(f.depth)}`;
      const isThr = Boolean(f.through) || f.depth >= part.thickness_z - 0.3;
      nextName = nextName.replace(/[Øø]\s*\d+(?:\.\d+)?\s*[×xX*]\s*深?\s*\d+(?:\.\d+)?/, `Ø${dStr}×${depStr}`);
      nextName = nextName.replace(/[Øø]\s*\d+(?:\.\d+)?(?![×xX*\d.])/, `Ø${dStr}`);
      if (isThr) {
        nextName = nextName.replace(/盲孔/g, '通孔');
      } else {
        nextName = nextName.replace(/通孔/g, '盲孔');
      }
    } else if ((f.type === 'pocket' || f.type === 'slot') && f.length && f.width) {
      const lStr = `${round1(f.length)}`;
      const wStr = `${round1(f.width)}`;
      const depStr = `${round1(f.depth)}`;
      const rStr = `${round1(f.corner_radius)}`;
      nextName = nextName.replace(
        /\d+(?:\.\d+)?\s*[×xX*]\s*\d+(?:\.\d+)?\s*[×xX*]\s*深?\s*\d+(?:\.\d+)?/,
        `${lStr}×${wStr}×深${depStr}`,
      );
      nextName = nextName.replace(
        /\d+(?:\.\d+)?\s*[×xX*]\s*\d+(?:\.\d+)?(?![×xX*\d.])/,
        `${lStr}×${wStr}`,
      );
      nextName = nextName.replace(/R\s*\d+(?:\.\d+)?/g, `R${rStr}`);
    } else if (f.type === 'boss') {
      const hStr = `${round1(f.depth)}`;
      nextName = nextName.replace(/高\s*\d+(?:\.\d+)?/, `高${hStr}`);
    } else if (f.type === 'chamfer_edge') {
      const cStr = `${round1(f.chamfer || f.depth)}`;
      nextName = nextName.replace(/C\s*\d+(?:\.\d+)?/g, `C${cStr}`);
    }
    if (nextName !== f.name) {
      changed = true;
      return { ...f, name: nextName };
    }
    return f;
  });
  return changed ? { ...part, features: nextFeatures } : part;
}

/**
 * 双向参数化联动：当 3D 特征被 AI 或手动修改（移动 X/Y、改直径、改长宽/R角、删除特征）时，
 * 同步更新或清理已关联的 2D 草图图元并刷新特征名称尺寸，避免草图印子或旧名称残留。
 */
export function syncSketchesWithFeatures(part: PartModel): PartModel {
  const syncedNamesPart = syncFeatureDisplayNames(part);
  const sketches = syncedNamesPart.sketch_entities;
  if (!sketches || sketches.length === 0) return syncedNamesPart;

  const featMap = new Map(syncedNamesPart.features.map((f) => [f.id, f]));
  let changed = false;
  const nextSketches: SketchEntity[] = [];

  for (const sk of sketches) {
    if (!sk.linked_feature_id) {
      nextSketches.push(sk);
      continue;
    }
    const feat = featMap.get(sk.linked_feature_id);
    if (!feat) {
      // 关联的特征已被删除或被 AI 整体重建替换 -> 移除旧残留已消费草图
      changed = true;
      continue;
    }

    if (sk.kind === 'circle') {
      const nextD = feat.diameter ?? sk.diameter ?? 10;
      const nextCx = round2(feat.x);
      const nextCy = round2(feat.y);
      if (sk.cx !== nextCx || sk.cy !== nextCy || sk.diameter !== nextD) {
        changed = true;
        nextSketches.push({
          ...sk,
          cx: nextCx,
          cy: nextCy,
          diameter: nextD,
          label: `圆 Ø${round1(nextD)}`,
        });
      } else {
        nextSketches.push(sk);
      }
    } else if (sk.kind === 'rect' || sk.kind === 'slot') {
      const nextW = feat.length ?? sk.width ?? 20;
      const nextH = feat.width ?? sk.height ?? 16;
      const nextCx = round2(feat.x);
      const nextCy = round2(feat.y);
      const nextR = feat.corner_radius ?? sk.corner_radius ?? 0;
      if (
        sk.cx !== nextCx ||
        sk.cy !== nextCy ||
        sk.width !== nextW ||
        sk.height !== nextH ||
        (sk.corner_radius ?? 0) !== nextR
      ) {
        changed = true;
        nextSketches.push({
          ...sk,
          cx: nextCx,
          cy: nextCy,
          width: nextW,
          height: nextH,
          corner_radius: nextR,
          label: `${sk.kind === 'slot' ? '直槽' : '矩形'} ${round1(nextW)}×${round1(nextH)}`,
        });
      } else {
        nextSketches.push(sk);
      }
    } else if (sk.kind === 'polygon' && sk.points && sk.points.length >= 3) {
      const xs = sk.points.map((p) => p[0]);
      const ys = sk.points.map((p) => p[1]);
      const oldCx = (Math.min(...xs) + Math.max(...xs)) / 2;
      const oldCy = (Math.min(...ys) + Math.max(...ys)) / 2;
      const dx = feat.x - oldCx;
      const dy = feat.y - oldCy;
      if (Math.hypot(dx, dy) > 0.05) {
        changed = true;
        nextSketches.push({
          ...sk,
          points: sk.points.map(([px, py]) => [round2(px + dx), round2(py + dy)]),
        });
      } else {
        nextSketches.push(sk);
      }
    } else {
      nextSketches.push(sk);
    }
  }

  return changed ? { ...syncedNamesPart, sketch_entities: nextSketches } : syncedNamesPart;
}

export interface Arc3PtInfo {
  cx: number;
  cy: number;
  radius: number;
  startAngle: number;
  endAngle: number;
  /** 世界坐标系（Y 向上）下从 p1 经 pMid 到 p2 是否为逆时针 */
  ccw: boolean;
  /** 圆弧跨角是否大于 180° */
  largeArc: boolean;
  sweepDeg: number;
}

/**
 * 根据三点（起点 p1、终点 p2、弧上经过点 pMid）精确计算圆心、半径与 SVG 弧参数。
 * 若三点几乎共线则返回 null。
 */
export function computeArcFrom3Points(p1: Pt, p2: Pt, pMid: Pt): Arc3PtInfo | null {
  const ax = p1.x;
  const ay = p1.y;
  const bx = pMid.x;
  const by = pMid.y;
  const cxPt = p2.x;
  const cyPt = p2.y;

  const d = 2 * (ax * (by - cyPt) + bx * (cyPt - ay) + cxPt * (ay - by));
  if (Math.abs(d) < 1e-4) return null;

  const a2 = ax * ax + ay * ay;
  const b2 = bx * bx + by * by;
  const c2 = cxPt * cxPt + cyPt * cyPt;

  const ux = (a2 * (by - cyPt) + b2 * (cyPt - ay) + c2 * (ay - by)) / d;
  const uy = (a2 * (cxPt - bx) + b2 * (ax - cxPt) + c2 * (bx - ax)) / d;
  const radius = Math.hypot(ax - ux, ay - uy);
  if (!Number.isFinite(radius) || radius < 0.2 || radius > 20000) return null;

  const a1 = Math.atan2(ay - uy, ax - ux);
  const aM = Math.atan2(by - uy, bx - ux);
  const a2Ang = Math.atan2(cyPt - uy, cxPt - ux);

  const normCCW = (from: number, to: number) => {
    let diff = (to - from) % (Math.PI * 2);
    if (diff < 0) diff += Math.PI * 2;
    return diff;
  };

  const ccw1toM = normCCW(a1, aM);
  const ccw1to2 = normCCW(a1, a2Ang);
  const ccw = ccw1toM < ccw1to2;
  const sweepRad = ccw ? ccw1to2 : Math.PI * 2 - ccw1to2;

  return {
    cx: round2(ux),
    cy: round2(uy),
    radius: round2(radius),
    startAngle: a1,
    endAngle: a2Ang,
    ccw,
    largeArc: sweepRad > Math.PI,
    sweepDeg: round1((sweepRad * 180) / Math.PI),
  };
}

/**
 * 将三点圆弧转换为 SVG `<path d="...">` 字符串（自动适配世界 Y 向上 -> SVG Y 向下翻转）。
 */
export function arc3PointsToSvgPath(
  p1: Pt,
  p2: Pt,
  pMid: Pt,
  toSvgY: (y: number) => number,
): string {
  const info = computeArcFrom3Points(p1, p2, pMid);
  const sy1 = toSvgY(p1.y);
  const sy2 = toSvgY(p2.y);
  if (!info) {
    return `M ${p1.x} ${sy1} L ${p2.x} ${sy2}`;
  }
  // SVG Y 向下与世界 Y 向上镜像，故世界 CCW 对应 SVG sweepFlag = 0，CW 对应 sweepFlag = 1
  const sweepFlag = info.ccw ? 0 : 1;
  const largeArcFlag = info.largeArc ? 1 : 0;
  return `M ${p1.x} ${sy1} A ${info.radius} ${info.radius} 0 ${largeArcFlag} ${sweepFlag} ${p2.x} ${sy2}`;
}

export function arcEntityToSvgPath(ent: SketchEntity, toSvgY: (y: number) => number): string | null {
  if (ent.kind !== 'arc' || ent.x1 == null || ent.y1 == null || ent.x2 == null || ent.y2 == null) return null;
  const mx = ent.mid_x ?? (ent.x1 + ent.x2) / 2;
  const my = ent.mid_y ?? (ent.y1 + ent.y2) / 2;
  return arc3PointsToSvgPath({ x: ent.x1, y: ent.y1 }, { x: ent.x2, y: ent.y2 }, { x: mx, y: my }, toSvgY);
}

/** 将矩形转为逆时针 4 顶点多边形，用于支持对矩形单个角独立倒圆角/斜角。 */
export function rectToPolygonPoints(cx: number, cy: number, width: number, height: number): number[][] {
  const hw = width / 2;
  const hh = height / 2;
  return [
    [round2(cx - hw), round2(cy - hh)],
    [round2(cx + hw), round2(cy - hh)],
    [round2(cx + hw), round2(cy + hh)],
    [round2(cx - hw), round2(cy + hh)],
  ];
}

/**
 * 对闭合多边形的指定单个顶点 `vertexIdx` 倒圆角 (fillet) 或 45° 斜角 (chamfer)。
 * 返回替换后的新顶点数组，若邻边太短无法倒角则返回 null。
 */
export function filletPolygonVertex(
  points: number[][],
  vertexIdx: number,
  size: number,
  mode: 'fillet' | 'chamfer',
  arcSteps = 10,
): number[][] | null {
  const n = points.length;
  if (n < 3 || vertexIdx < 0 || vertexIdx >= n || size <= 0.1) return null;

  const prev = points[(vertexIdx - 1 + n) % n];
  const curr = points[vertexIdx];
  const next = points[(vertexIdx + 1) % n];

  const v1x = prev[0] - curr[0];
  const v1y = prev[1] - curr[1];
  const v2x = next[0] - curr[0];
  const v2y = next[1] - curr[1];
  const len1 = Math.hypot(v1x, v1y);
  const len2 = Math.hypot(v2x, v2y);
  if (len1 < 0.8 || len2 < 0.8) return null;

  const u1x = v1x / len1;
  const u1y = v1y / len1;
  const u2x = v2x / len2;
  const u2y = v2y / len2;

  const dot = Math.max(-0.999, Math.min(0.999, u1x * u2x + u1y * u2y));
  const angle = Math.acos(dot); // 顶点内角 (0, pi)
  if (angle < 0.12 || angle > Math.PI - 0.08) return null;

  const maxTrim = Math.min(len1 * 0.45, len2 * 0.45);
  const inserted: number[][] = [];

  if (mode === 'chamfer') {
    const trim = Math.min(size, maxTrim);
    if (trim < 0.15) return null;
    inserted.push(
      [round2(curr[0] + u1x * trim), round2(curr[1] + u1y * trim)],
      [round2(curr[0] + u2x * trim), round2(curr[1] + u2y * trim)],
    );
  } else {
    const tanHalf = Math.tan(angle / 2);
    const desiredTrim = size / Math.max(0.05, tanHalf);
    const trim = Math.min(desiredTrim, maxTrim);
    const effR = trim * tanHalf;
    if (effR < 0.15) return null;

    const t1x = curr[0] + u1x * trim;
    const t1y = curr[1] + u1y * trim;
    const t2x = curr[0] + u2x * trim;
    const t2y = curr[1] + u2y * trim;

    // 角平分线方向
    let bx = u1x + u2x;
    let by = u1y + u2y;
    const bLen = Math.hypot(bx, by);
    if (bLen < 1e-6) return null;
    bx /= bLen;
    by /= bLen;

    const distToCenter = effR / Math.sin(angle / 2);
    const cx = curr[0] + bx * distToCenter;
    const cy = curr[1] + by * distToCenter;

    const a1 = Math.atan2(t1y - cy, t1x - cx);
    const a2 = Math.atan2(t2y - cy, t2x - cx);
    let delta = a2 - a1;
    while (delta > Math.PI) delta -= Math.PI * 2;
    while (delta < -Math.PI) delta += Math.PI * 2;

    const adaptiveSteps = Math.max(arcSteps, arcSegmentCount(effR, Math.abs(delta)));
    for (let i = 0; i <= adaptiveSteps; i++) {
      const th = a1 + (delta * i) / adaptiveSteps;
      inserted.push([round2(cx + effR * Math.cos(th)), round2(cy + effR * Math.sin(th))]);
    }
  }

  const out: number[][] = [];
  for (let i = 0; i < n; i++) {
    if (i === vertexIdx) {
      out.push(...inserted);
    } else {
      out.push([points[i][0], points[i][1]]);
    }
  }
  return out;
}

/**
 * 对两条相交直线进行草图倒圆角 (fillet -> 插入精确相切圆弧) 或倒斜角 (chamfer -> 插入斜线段)，
 * 自动裁剪两条直线在交点处伸出的端头。
 */
export function filletTwoLines(
  lineA: SketchEntity,
  lineB: SketchEntity,
  size: number,
  mode: 'fillet' | 'chamfer',
): { nextA: SketchEntity; nextB: SketchEntity; bridge: SketchEntity } | null {
  if (
    lineA.x1 == null || lineA.y1 == null || lineA.x2 == null || lineA.y2 == null ||
    lineB.x1 == null || lineB.y1 == null || lineB.x2 == null || lineB.y2 == null
  ) {
    return null;
  }
  const ax1 = lineA.x1, ay1 = lineA.y1, ax2 = lineA.x2, ay2 = lineA.y2;
  const bx1 = lineB.x1, by1 = lineB.y1, bx2 = lineB.x2, by2 = lineB.y2;

  // 无限直线求交点
  const denom = (ax1 - ax2) * (by1 - by2) - (ay1 - ay2) * (bx1 - bx2);
  if (Math.abs(denom) < 1e-5) return null;
  const ix = ((ax1 * ay2 - ay1 * ax2) * (bx1 - bx2) - (ax1 - ax2) * (bx1 * by2 - by1 * bx2)) / denom;
  const iy = ((ax1 * ay2 - ay1 * ax2) * (by1 - by2) - (ay1 - ay2) * (bx1 * by2 - by1 * bx2)) / denom;

  // 选择各自远离交点的保留端点
  const dA1 = Math.hypot(ax1 - ix, ay1 - iy);
  const dA2 = Math.hypot(ax2 - ix, ay2 - iy);
  const keepA = dA1 >= dA2 ? { x: ax1, y: ay1 } : { x: ax2, y: ay2 };
  const lenA = Math.max(dA1, dA2);

  const dB1 = Math.hypot(bx1 - ix, by1 - iy);
  const dB2 = Math.hypot(bx2 - ix, by2 - iy);
  const keepB = dB1 >= dB2 ? { x: bx1, y: by1 } : { x: bx2, y: by2 };
  const lenB = Math.max(dB1, dB2);

  if (lenA < 0.8 || lenB < 0.8) return null;
  const u1x = (keepA.x - ix) / lenA;
  const u1y = (keepA.y - iy) / lenA;
  const u2x = (keepB.x - ix) / lenB;
  const u2y = (keepB.y - iy) / lenB;

  const dot = Math.max(-0.999, Math.min(0.999, u1x * u2x + u1y * u2y));
  const angle = Math.acos(dot);
  if (angle < 0.12 || angle > Math.PI - 0.08) return null;

  const maxTrim = Math.min(lenA * 0.75, lenB * 0.75);
  const trim = mode === 'chamfer' ? Math.min(size, maxTrim) : Math.min(size / Math.max(0.05, Math.tan(angle / 2)), maxTrim);
  if (trim < 0.15) return null;

  const t1: Pt = { x: round2(ix + u1x * trim), y: round2(iy + u1y * trim) };
  const t2: Pt = { x: round2(ix + u2x * trim), y: round2(iy + u2y * trim) };

  const nextA: SketchEntity = {
    ...lineA,
    x1: round2(keepA.x),
    y1: round2(keepA.y),
    x2: t1.x,
    y2: t1.y,
  };
  const nextB: SketchEntity = {
    ...lineB,
    x1: round2(keepB.x),
    y1: round2(keepB.y),
    x2: t2.x,
    y2: t2.y,
  };

  if (mode === 'chamfer') {
    const bridge: SketchEntity = {
      id: `sk_ch_${Date.now().toString().slice(-5)}`,
      kind: 'line',
      construction: false,
      x1: t1.x,
      y1: t1.y,
      x2: t2.x,
      y2: t2.y,
      label: `斜角 C${round1(trim)}`,
    };
    return { nextA, nextB, bridge };
  }

  const effR = trim * Math.tan(angle / 2);
  let bx = u1x + u2x;
  let by = u1y + u2y;
  const bLen = Math.hypot(bx, by);
  if (bLen < 1e-6) return null;
  bx /= bLen;
  by /= bLen;
  const distToCenter = effR / Math.sin(angle / 2);
  const cx = ix + bx * distToCenter;
  const cy = iy + by * distToCenter;
  // 圆弧中点沿角平分线指向顶点方向（距离圆心 effR）
  const midX = round2(cx - bx * effR);
  const midY = round2(cy - by * effR);

  const bridge: SketchEntity = {
    id: `sk_arc_${Date.now().toString().slice(-5)}`,
    kind: 'arc',
    construction: false,
    x1: t1.x,
    y1: t1.y,
    x2: t2.x,
    y2: t2.y,
    mid_x: midX,
    mid_y: midY,
    cx: round2(cx),
    cy: round2(cy),
    radius: round2(effR),
    label: `圆角 R${round1(effR)}`,
  };
  return { nextA, nextB, bridge };
}

/**
 * 剪刀修剪 (Trim)：计算目标直线与画布中其它线段/矩形/多边形/圆/零件外框的所有交点，
 * 仅删除用户单击的那一段，保留剩余 0、1 或 2 段。
 */
export function trimLineAtPoint(
  target: SketchEntity,
  clickPt: Pt,
  allEntities: SketchEntity[],
  lx: number,
  ly: number,
): SketchEntity[] | null {
  if (
    (target.kind !== 'line' && target.kind !== 'centerline') ||
    target.x1 == null || target.y1 == null || target.x2 == null || target.y2 == null
  ) {
    return null;
  }
  const x1 = target.x1, y1 = target.y1, x2 = target.x2, y2 = target.y2;
  const dx = x2 - x1;
  const dy = y2 - y1;
  const len2 = dx * dx + dy * dy;
  if (len2 < 1e-4) return null;

  const tClick = Math.max(0, Math.min(1, ((clickPt.x - x1) * dx + (clickPt.y - y1) * dy) / len2));
  const cuts: number[] = [0, 1];

  const addSegCut = (sx1: number, sy1: number, sx2: number, sy2: number) => {
    const denom = (x1 - x2) * (sy1 - sy2) - (y1 - y2) * (sx1 - sx2);
    if (Math.abs(denom) < 1e-6) return;
    const t = ((x1 - sx1) * (sy1 - sy2) - (y1 - sy1) * (sx1 - sx2)) / denom;
    const u = -((x1 - x2) * (y1 - sy1) - (y1 - y2) * (x1 - sx1)) / denom;
    if (t > 0.005 && t < 0.995 && u >= -0.005 && u <= 1.005) {
      cuts.push(t);
    }
  };

  const addCircleCut = (cx: number, cy: number, r: number) => {
    const fx = x1 - cx;
    const fy = y1 - cy;
    const a = len2;
    const b = 2 * (fx * dx + fy * dy);
    const c = fx * fx + fy * fy - r * r;
    const disc = b * b - 4 * a * c;
    if (disc < 0) return;
    const sq = Math.sqrt(disc);
    const t1 = (-b - sq) / (2 * a);
    const t2 = (-b + sq) / (2 * a);
    if (t1 > 0.005 && t1 < 0.995) cuts.push(t1);
    if (t2 > 0.005 && t2 < 0.995) cuts.push(t2);
  };

  // 零件外框四边也可作为修剪边界
  addSegCut(0, 0, lx, 0);
  addSegCut(lx, 0, lx, ly);
  addSegCut(lx, ly, 0, ly);
  addSegCut(0, ly, 0, 0);

  for (const ent of allEntities) {
    if (ent.id === target.id) continue;
    if ((ent.kind === 'line' || ent.kind === 'centerline') && ent.x1 != null && ent.y1 != null && ent.x2 != null && ent.y2 != null) {
      addSegCut(ent.x1, ent.y1, ent.x2, ent.y2);
    } else if ((ent.kind === 'rect' || ent.kind === 'slot') && ent.cx != null && ent.cy != null && ent.width && ent.height) {
      const hw = ent.width / 2;
      const hh = ent.height / 2;
      addSegCut(ent.cx - hw, ent.cy - hh, ent.cx + hw, ent.cy - hh);
      addSegCut(ent.cx + hw, ent.cy - hh, ent.cx + hw, ent.cy + hh);
      addSegCut(ent.cx + hw, ent.cy + hh, ent.cx - hw, ent.cy + hh);
      addSegCut(ent.cx - hw, ent.cy + hh, ent.cx - hw, ent.cy - hh);
    } else if (ent.kind === 'polygon' && ent.points && ent.points.length >= 2) {
      for (let i = 0; i < ent.points.length; i++) {
        const a = ent.points[i];
        const b = ent.points[(i + 1) % ent.points.length];
        addSegCut(a[0], a[1], b[0], b[1]);
      }
    } else if (ent.kind === 'circle' && ent.cx != null && ent.cy != null && ent.diameter) {
      addCircleCut(ent.cx, ent.cy, ent.diameter / 2);
    } else if (ent.kind === 'arc' && ent.x1 != null && ent.y1 != null && ent.x2 != null && ent.y2 != null && ent.mid_x != null && ent.mid_y != null) {
      const info = computeArcFrom3Points({ x: ent.x1, y: ent.y1 }, { x: ent.x2, y: ent.y2 }, { x: ent.mid_x, y: ent.mid_y });
      if (info) addCircleCut(info.cx, info.cy, info.radius);
    }
  }

  // 排序并去重交点参数
  cuts.sort((a, b) => a - b);
  const uniq: number[] = [];
  for (const t of cuts) {
    if (uniq.length === 0 || t - uniq[uniq.length - 1] > 0.008) uniq.push(t);
  }
  if (uniq.length <= 2) {
    // 无任何交点：修剪整条线（删除）
    return [];
  }

  // 找到点击所在的区间 [uniq[idx], uniq[idx+1]]
  let segIdx = 0;
  for (let i = 0; i < uniq.length - 1; i++) {
    if (tClick >= uniq[i] - 0.001 && tClick <= uniq[i + 1] + 0.001) {
      segIdx = i;
      break;
    }
  }

  const out: SketchEntity[] = [];
  const tLeft = uniq[segIdx];
  const tRight = uniq[segIdx + 1];
  if (tLeft > 0.01) {
    out.push({
      ...target,
      id: `${target.id}_a`,
      x1: round2(x1),
      y1: round2(y1),
      x2: round2(x1 + dx * tLeft),
      y2: round2(y1 + dy * tLeft),
    });
  }
  if (1 - tRight > 0.01) {
    out.push({
      ...target,
      id: `${target.id}_b`,
      x1: round2(x1 + dx * tRight),
      y1: round2(y1 + dy * tRight),
      x2: round2(x2),
      y2: round2(y2),
    });
  }
  return out;
}

/**
 * 沿三点圆弧真实弧长自适应高密均匀采样为 `steps + 1` 个 [x, y] 点（从起点 p1 经 pMid 到终点 p2）。
 */
export function sampleArcPoints(ent: SketchEntity, steps = 48): number[][] {
  if (ent.kind !== 'arc' || ent.x1 == null || ent.y1 == null || ent.x2 == null || ent.y2 == null) {
    return [];
  }
  const mx = ent.mid_x ?? (ent.x1 + ent.x2) / 2;
  const my = ent.mid_y ?? (ent.y1 + ent.y2) / 2;
  const info = computeArcFrom3Points({ x: ent.x1, y: ent.y1 }, { x: ent.x2, y: ent.y2 }, { x: mx, y: my });
  if (!info) {
    return [
      [round2(ent.x1), round2(ent.y1)],
      [round2(ent.x2), round2(ent.y2)],
    ];
  }
  const normCCW = (from: number, to: number) => {
    let diff = (to - from) % (Math.PI * 2);
    if (diff < 0) diff += Math.PI * 2;
    return diff;
  };
  const ccwSpan = normCCW(info.startAngle, info.endAngle);
  const delta = info.ccw ? ccwSpan : -(Math.PI * 2 - ccwSpan);
  // 弦高 ≤0.01mm 自适应；steps 仅作为最少段数（旧 120 段上限会让大圆弧变折线）
  const n = Math.max(1, Math.max(steps, arcSegmentCount(info.radius, delta)));
  const pts: number[][] = [];
  for (let i = 0; i <= n; i++) {
    const th = info.startAngle + (delta * i) / n;
    pts.push([round2(info.cx + info.radius * Math.cos(th)), round2(info.cy + info.radius * Math.sin(th))]);
  }
  return pts;
}

/**
 * 将单段开放圆弧转为可拉伸切除 / 拉伸凸台的闭合多边形轮廓：
 * - mode === 'slot'：沿圆弧两侧各偏置 slotWidth/2 并两端做半圆封口（圆弧槽 / 弧形凸筋）
 * - mode === 'chord'：用首尾弦线直接封闭成弓形（D 形 / 月牙形）
 */
export function arcToClosedPolygon(
  ent: SketchEntity,
  mode: 'slot' | 'chord',
  slotWidth = 6,
  steps = 56,
): number[][] | null {
  const arcPts = sampleArcPoints(ent, steps);
  if (arcPts.length < 3) return null;

  if (mode === 'chord') {
    return arcPts;
  }

  // 圆弧开槽：沿弧线法向左右各偏置 halfW，并在起止端点添加高细分半圆端帽
  const halfW = Math.max(0.8, slotWidth / 2);
  const mx = ent.mid_x ?? ((ent.x1 ?? 0) + (ent.x2 ?? 0)) / 2;
  const my = ent.mid_y ?? ((ent.y1 ?? 0) + (ent.y2 ?? 0)) / 2;
  const info =
    ent.x1 != null && ent.y1 != null && ent.x2 != null && ent.y2 != null
      ? computeArcFrom3Points({ x: ent.x1, y: ent.y1 }, { x: ent.x2, y: ent.y2 }, { x: mx, y: my })
      : null;

  if (!info) return null;
  const rOut = info.radius + halfW;
  const rIn = Math.max(0.4, info.radius - halfW);

  const normCCW = (from: number, to: number) => {
    let diff = (to - from) % (Math.PI * 2);
    if (diff < 0) diff += Math.PI * 2;
    return diff;
  };
  const ccwSpan = normCCW(info.startAngle, info.endAngle);
  const delta = info.ccw ? ccwSpan : -(Math.PI * 2 - ccwSpan);
  // 外弧半径最大 → 以它为准按弦高自适应；内弧共用同一 n，只会更密
  const n = Math.max(1, Math.max(steps, arcSegmentCount(rOut, delta)));

  const poly: number[][] = [];
  // 1) 外侧弧：start -> end
  for (let i = 0; i <= n; i++) {
    const th = info.startAngle + (delta * i) / n;
    poly.push([round2(info.cx + rOut * Math.cos(th)), round2(info.cy + rOut * Math.sin(th))]);
  }
  // 2) 终点半圆帽（绕终点圆心从外侧旋转到内侧）
  const endTh = info.startAngle + delta;
  const endCx = info.cx + info.radius * Math.cos(endTh);
  const endCy = info.cy + info.radius * Math.sin(endTh);
  // 端帽半径是 halfW：同样按弦高 ≤0.01mm 自适应（旧固定 14 段在 halfW 大时不够圆）
  const capSteps = Math.max(4, arcSegmentCount(halfW, Math.PI));
  const endDir = info.ccw ? 1 : -1;
  for (let i = 1; i < capSteps; i++) {
    const a = endTh + (endDir * Math.PI * i) / capSteps;
    poly.push([round2(endCx + halfW * Math.cos(a)), round2(endCy + halfW * Math.sin(a))]);
  }
  // 3) 内侧弧：end -> start
  for (let i = n; i >= 0; i--) {
    const th = info.startAngle + (delta * i) / n;
    poly.push([round2(info.cx + rIn * Math.cos(th)), round2(info.cy + rIn * Math.sin(th))]);
  }
  // 4) 起点半圆帽（绕起点圆心从内侧旋转回外侧）
  const startCx = info.cx + info.radius * Math.cos(info.startAngle);
  const startCy = info.cy + info.radius * Math.sin(info.startAngle);
  for (let i = 1; i < capSteps; i++) {
    const a = info.startAngle + Math.PI + (endDir * Math.PI * i) / capSteps;
    poly.push([round2(startCx + halfW * Math.cos(a)), round2(startCy + halfW * Math.sin(a))]);
  }
  // 去除相邻重复点（避免 Three.js Earcut 三角化出现零长度边）
  const clean: number[][] = [];
  for (const pt of poly) {
    const prev = clean[clean.length - 1];
    if (!prev || Math.hypot(pt[0] - prev[0], pt[1] - prev[1]) > 0.05) {
      clean.push(pt);
    }
  }
  if (clean.length > 2) {
    const first = clean[0];
    const last = clean[clean.length - 1];
    if (Math.hypot(first[0] - last[0], first[1] - last[1]) <= 0.05) clean.pop();
  }
  return clean.length >= 3 ? clean : null;
}

/**
 * 从选中的直线/圆弧出发，自动在草图中搜索首尾相接（容差 tol mm）的闭合线弧轮廓环，
 * 将圆弧平滑采样后拼合成单一闭合多边形顶点数组，可直接拉伸切除、拉伸凸台或拉伸为零件本体。
 */
export function findClosedLoopPolygon(
  seedIds: string[],
  allEntities: SketchEntity[],
  tol = 1.6,
): { points: number[][]; memberIds: string[] } | null {
  const segs = allEntities.filter(
    (s) =>
      !s.construction &&
      (s.kind === 'line' || s.kind === 'arc') &&
      s.x1 != null &&
      s.y1 != null &&
      s.x2 != null &&
      s.y2 != null,
  );
  if (segs.length < 2) return null;
  const seed = segs.find((s) => seedIds.includes(s.id));
  if (!seed) return null;

  const getEnds = (s: SketchEntity): [Pt, Pt] => [
    { x: s.x1!, y: s.y1! },
    { x: s.x2!, y: s.y2! },
  ];
  const samePt = (a: Pt, b: Pt) => Math.hypot(a.x - b.x, a.y - b.y) <= tol;

  type ChainStep = { ent: SketchEntity; reversed: boolean };
  const [startPt, firstEnd] = getEnds(seed);

  const visited = new Set<string>([seed.id]);
  const path: ChainStep[] = [{ ent: seed, reversed: false }];

  const dfs = (curEnd: Pt, depth: number): boolean => {
    if (depth >= 2 && samePt(curEnd, startPt)) return true;
    if (depth > 32) return false;
    for (const cand of segs) {
      if (visited.has(cand.id)) continue;
      const [pA, pB] = getEnds(cand);
      if (samePt(curEnd, pA)) {
        visited.add(cand.id);
        path.push({ ent: cand, reversed: false });
        if (dfs(pB, depth + 1)) return true;
        path.pop();
        visited.delete(cand.id);
      } else if (samePt(curEnd, pB)) {
        visited.add(cand.id);
        path.push({ ent: cand, reversed: true });
        if (dfs(pA, depth + 1)) return true;
        path.pop();
        visited.delete(cand.id);
      }
    }
    return false;
  };

  if (!dfs(firstEnd, 1)) return null;

  const poly: number[][] = [];
  for (const step of path) {
    let pts: number[][];
    if (step.ent.kind === 'arc') {
      pts = sampleArcPoints(step.ent, 18);
    } else {
      pts = [
        [round2(step.ent.x1!), round2(step.ent.y1!)],
        [round2(step.ent.x2!), round2(step.ent.y2!)],
      ];
    }
    if (step.reversed) pts.reverse();
    // 去掉最后一点以免与下一段起点重复
    for (let i = 0; i < pts.length - 1; i++) {
      poly.push(pts[i]);
    }
  }
  if (poly.length < 3) return null;
  return { points: poly, memberIds: path.map((p) => p.ent.id) };
}
