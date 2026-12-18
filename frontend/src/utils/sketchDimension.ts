import type { FeatureItem, PartModel, SketchEntity } from '../types/cnc';

export interface DimPt {
  x: number;
  y: number;
}

export type DimRefKind = 'point' | 'edge' | 'circle';

export interface DimRef {
  id: string;
  kind: DimRefKind;
  source: 'part' | 'sketch' | 'feature';
  targetId: string; // 'part' | sketch.id | feature.id
  sub?:
    | 'left'
    | 'right'
    | 'bottom'
    | 'top'
    | 'fl'
    | 'fr'
    | 'br'
    | 'bl'
    | 'p1'
    | 'p2'
    | 'mid'
    | 'center'
    | 'seg'
    | 'rim';
  label: string;
  // 用于高亮预览与计算几何
  p1: DimPt;
  p2?: DimPt;
  radius?: number;
  orientation?: 'h' | 'v' | 'any';
}

export interface SketchDimensionItem {
  id: string;
  ref1: DimRef;
  ref2: DimRef | null;
  offsetPt: DimPt;
  axisHint?: 'x' | 'y' | 'aligned' | 'diameter';
  // 所属草图面（不同面各自显示自己的标注）
  sketch_plane_id?: string | null;
}

export interface DimensionVisual {
  value: number;
  prefix: '' | 'Ø';
  axis: 'x' | 'y' | 'aligned' | 'diameter';
  a1: DimPt;
  a2: DimPt;
  d1: DimPt;
  d2: DimPt;
  ext1Start: DimPt;
  ext1End: DimPt;
  ext2Start: DimPt;
  ext2End: DimPt;
  labelPt: DimPt;
  title: string;
}

const r2 = (v: number) => Math.round(v * 100) / 100;

function distPtToSeg(p: DimPt, a: DimPt, b: DimPt): { dist: number; proj: DimPt } {
  const vx = b.x - a.x;
  const vy = b.y - a.y;
  const l2 = vx * vx + vy * vy;
  if (l2 < 1e-6) return { dist: Math.hypot(p.x - a.x, p.y - a.y), proj: a };
  const t = Math.max(0, Math.min(1, ((p.x - a.x) * vx + (p.y - a.y) * vy) / l2));
  const proj = { x: a.x + vx * t, y: a.y + vy * t };
  return { dist: Math.hypot(p.x - proj.x, p.y - proj.y), proj };
}

/** 收集画布上所有可标注的几何引用（零件外框边/角 + 草图边/点/圆 + 3D特征边/孔心/圆） */
export function collectDimensionRefs(part: PartModel, sketches: SketchEntity[]): DimRef[] {
  const refs: DimRef[] = [];
  const lx = part.length_x;
  const ly = part.width_y;

  // 1. 零件外框四边与四角
  if (part.has_body !== false && lx > 1 && ly > 1) {
    refs.push(
      { id: 'part:left', kind: 'edge', source: 'part', targetId: 'part', sub: 'left', label: '零件左边', p1: { x: 0, y: 0 }, p2: { x: 0, y: ly }, orientation: 'v' },
      { id: 'part:right', kind: 'edge', source: 'part', targetId: 'part', sub: 'right', label: '零件右边', p1: { x: lx, y: 0 }, p2: { x: lx, y: ly }, orientation: 'v' },
      { id: 'part:bottom', kind: 'edge', source: 'part', targetId: 'part', sub: 'bottom', label: '零件下边', p1: { x: 0, y: 0 }, p2: { x: lx, y: 0 }, orientation: 'h' },
      { id: 'part:top', kind: 'edge', source: 'part', targetId: 'part', sub: 'top', label: '零件上边', p1: { x: 0, y: ly }, p2: { x: lx, y: ly }, orientation: 'h' },
      { id: 'part:fl', kind: 'point', source: 'part', targetId: 'part', sub: 'fl', label: '零件左下角', p1: { x: 0, y: 0 } },
      { id: 'part:fr', kind: 'point', source: 'part', targetId: 'part', sub: 'fr', label: '零件右下角', p1: { x: lx, y: 0 } },
      { id: 'part:br', kind: 'point', source: 'part', targetId: 'part', sub: 'br', label: '零件右上角', p1: { x: lx, y: ly } },
      { id: 'part:bl', kind: 'point', source: 'part', targetId: 'part', sub: 'bl', label: '零件左上角', p1: { x: 0, y: ly } },
    );
  }

  // 2. 草图图元
  for (const s of sketches) {
    if ((s.kind === 'line' || s.kind === 'centerline') && s.x1 != null && s.y1 != null && s.x2 != null && s.y2 != null) {
      const p1 = { x: s.x1, y: s.y1 };
      const p2 = { x: s.x2, y: s.y2 };
      const dx = Math.abs(p2.x - p1.x);
      const dy = Math.abs(p2.y - p1.y);
      const ori: 'h' | 'v' | 'any' = dy < 0.05 ? 'h' : dx < 0.05 ? 'v' : 'any';
      refs.push(
        { id: `sk:${s.id}:seg`, kind: 'edge', source: 'sketch', targetId: s.id, sub: 'seg', label: s.label || '直线', p1, p2, orientation: ori },
        { id: `sk:${s.id}:p1`, kind: 'point', source: 'sketch', targetId: s.id, sub: 'p1', label: '直线起点', p1 },
        { id: `sk:${s.id}:p2`, kind: 'point', source: 'sketch', targetId: s.id, sub: 'p2', label: '直线终点', p1: p2 },
        { id: `sk:${s.id}:mid`, kind: 'point', source: 'sketch', targetId: s.id, sub: 'mid', label: '直线中点', p1: { x: (p1.x + p2.x) / 2, y: (p1.y + p2.y) / 2 } },
      );
    } else if (s.kind === 'circle' && s.cx != null && s.cy != null && s.diameter != null) {
      const c = { x: s.cx, y: s.cy };
      refs.push(
        { id: `sk:${s.id}:center`, kind: 'point', source: 'sketch', targetId: s.id, sub: 'center', label: `${s.label || '圆'}圆心`, p1: c },
        { id: `sk:${s.id}:rim`, kind: 'circle', source: 'sketch', targetId: s.id, sub: 'rim', label: s.label || '草图圆', p1: c, radius: s.diameter / 2 },
      );
    } else if ((s.kind === 'rect' || s.kind === 'slot') && s.cx != null && s.cy != null && s.width != null && s.height != null) {
      const xL = s.cx - s.width / 2;
      const xR = s.cx + s.width / 2;
      const yB = s.cy - s.height / 2;
      const yT = s.cy + s.height / 2;
      const nm = s.label || (s.kind === 'slot' ? '直槽' : '矩形');
      refs.push(
        { id: `sk:${s.id}:left`, kind: 'edge', source: 'sketch', targetId: s.id, sub: 'left', label: `${nm}左边`, p1: { x: xL, y: yB }, p2: { x: xL, y: yT }, orientation: 'v' },
        { id: `sk:${s.id}:right`, kind: 'edge', source: 'sketch', targetId: s.id, sub: 'right', label: `${nm}右边`, p1: { x: xR, y: yB }, p2: { x: xR, y: yT }, orientation: 'v' },
        { id: `sk:${s.id}:bottom`, kind: 'edge', source: 'sketch', targetId: s.id, sub: 'bottom', label: `${nm}下边`, p1: { x: xL, y: yB }, p2: { x: xR, y: yB }, orientation: 'h' },
        { id: `sk:${s.id}:top`, kind: 'edge', source: 'sketch', targetId: s.id, sub: 'top', label: `${nm}上边`, p1: { x: xL, y: yT }, p2: { x: xR, y: yT }, orientation: 'h' },
        { id: `sk:${s.id}:center`, kind: 'point', source: 'sketch', targetId: s.id, sub: 'center', label: `${nm}中心`, p1: { x: s.cx, y: s.cy } },
      );
    }
  }

  // 3. 3D 特征（未被草图关联的孔/型腔/槽/凸台，直接支持在草图里测量与修改尺寸/位置！）
  const linkedFids = new Set(sketches.map((s) => s.linked_feature_id).filter(Boolean));
  for (const f of part.features) {
    if (!f.enabled || linkedFids.has(f.id)) continue;
    if (f.type === 'hole' && f.diameter) {
      const c = { x: f.x, y: f.y };
      refs.push(
        { id: `ft:${f.id}:center`, kind: 'point', source: 'feature', targetId: f.id, sub: 'center', label: `${f.name}圆心`, p1: c },
        { id: `ft:${f.id}:rim`, kind: 'circle', source: 'feature', targetId: f.id, sub: 'rim', label: f.name, p1: c, radius: f.diameter / 2 },
      );
    } else if ((f.type === 'pocket' || f.type === 'slot' || f.type === 'boss') && f.length && f.width) {
      const xL = f.x - f.length / 2;
      const xR = f.x + f.length / 2;
      const yB = f.y - f.width / 2;
      const yT = f.y + f.width / 2;
      refs.push(
        { id: `ft:${f.id}:left`, kind: 'edge', source: 'feature', targetId: f.id, sub: 'left', label: `${f.name}左边`, p1: { x: xL, y: yB }, p2: { x: xL, y: yT }, orientation: 'v' },
        { id: `ft:${f.id}:right`, kind: 'edge', source: 'feature', targetId: f.id, sub: 'right', label: `${f.name}右边`, p1: { x: xR, y: yB }, p2: { x: xR, y: yT }, orientation: 'v' },
        { id: `ft:${f.id}:bottom`, kind: 'edge', source: 'feature', targetId: f.id, sub: 'bottom', label: `${f.name}下边`, p1: { x: xL, y: yB }, p2: { x: xR, y: yB }, orientation: 'h' },
        { id: `ft:${f.id}:top`, kind: 'edge', source: 'feature', targetId: f.id, sub: 'top', label: `${f.name}上边`, p1: { x: xL, y: yT }, p2: { x: xR, y: yT }, orientation: 'h' },
        { id: `ft:${f.id}:center`, kind: 'point', source: 'feature', targetId: f.id, sub: 'center', label: `${f.name}中心`, p1: { x: f.x, y: f.y } },
      );
    }
  }

  return refs;
}

/** 拾取光标附近最近的几何引用（点优先于边，方便精准选角点/圆心） */
export function findNearestDimRef(
  pt: DimPt,
  part: PartModel,
  sketches: SketchEntity[],
  tol: number,
  excludeId?: string,
): DimRef | null {
  const refs = collectDimensionRefs(part, sketches);
  let bestPt: { ref: DimRef; d: number } | null = null;
  let bestEdge: { ref: DimRef; d: number } | null = null;

  for (const ref of refs) {
    if (excludeId && ref.id === excludeId) continue;
    if (ref.kind === 'point') {
      const d = Math.hypot(pt.x - ref.p1.x, pt.y - ref.p1.y);
      if (d <= tol * 0.9 && (!bestPt || d < bestPt.d)) {
        bestPt = { ref, d };
      }
    } else if (ref.kind === 'circle' && ref.radius != null) {
      const d = Math.abs(Math.hypot(pt.x - ref.p1.x, pt.y - ref.p1.y) - ref.radius);
      if (d <= tol && (!bestEdge || d < bestEdge.d)) {
        bestEdge = { ref, d };
      }
    } else if (ref.kind === 'edge' && ref.p2) {
      const { dist } = distPtToSeg(pt, ref.p1, ref.p2);
      if (dist <= tol && (!bestEdge || dist < bestEdge.d)) {
        bestEdge = { ref, d: dist };
      }
    }
  }

  if (bestPt && (!bestEdge || bestPt.d <= tol * 0.7)) return bestPt.ref;
  return bestEdge?.ref ?? bestPt?.ref ?? null;
}

/** 根据当前模型最新状态重新解析 DimRef 的实时坐标 */
export function resolveLiveDimRef(ref: DimRef, part: PartModel, sketches: SketchEntity[]): DimRef | null {
  const all = collectDimensionRefs(part, sketches);
  return all.find((r) => r.id === ref.id) ?? null;
}

/** 计算标注的延伸引出线、尺寸线与数值（遵循 GB/T 与 Fusion 360 风格） */
export function computeDimensionVisual(
  dim: Pick<SketchDimensionItem, 'ref1' | 'ref2' | 'offsetPt' | 'axisHint'>,
  part: PartModel,
  sketches: SketchEntity[],
  strokeUnit: number,
): DimensionVisual | null {
  const r1 = resolveLiveDimRef(dim.ref1, part, sketches);
  if (!r1) return null;
  const r2Live = dim.ref2 ? resolveLiveDimRef(dim.ref2, part, sketches) : null;
  const off = dim.offsetPt;
  const gap = strokeUnit * 2.5;
  const over = strokeUnit * 4.5;

  // 情况 1：单圆直径标注 Ø
  if (r1.kind === 'circle' && !r2Live && r1.radius != null) {
    const c = r1.p1;
    const rad = r1.radius;
    const ang = Math.atan2(off.y - c.y, off.x - c.x);
    const ux = Math.cos(ang);
    const uy = Math.sin(ang);
    const a1 = { x: c.x - ux * rad, y: c.y - uy * rad };
    const a2 = { x: c.x + ux * rad, y: c.y + uy * rad };
    const distOff = Math.max(rad + strokeUnit * 10, Math.hypot(off.x - c.x, off.y - c.y));
    const labelPt = { x: c.x + ux * distOff, y: c.y + uy * distOff };
    return {
      value: r2(rad * 2),
      prefix: 'Ø',
      axis: 'diameter',
      a1,
      a2,
      d1: a1,
      d2: a2,
      ext1Start: a2,
      ext1End: labelPt,
      ext2Start: a2,
      ext2End: a2,
      labelPt,
      title: `${r1.label} 直径`,
    };
  }

  // 情况 2：单边长度标注
  if (r1.kind === 'edge' && r1.p2 && !r2Live) {
    const p1 = r1.p1;
    const p2 = r1.p2;
    const dx = p2.x - p1.x;
    const dy = p2.y - p1.y;
    const len = Math.hypot(dx, dy);
    if (len < 0.05) return null;
    if (r1.orientation === 'h') {
      const yLine = off.y;
      const sgn1 = yLine >= p1.y ? 1 : -1;
      return {
        value: r2(Math.abs(dx)),
        prefix: '',
        axis: 'x',
        a1: p1,
        a2: p2,
        d1: { x: p1.x, y: yLine },
        d2: { x: p2.x, y: yLine },
        ext1Start: { x: p1.x, y: p1.y + sgn1 * gap },
        ext1End: { x: p1.x, y: yLine + sgn1 * over },
        ext2Start: { x: p2.x, y: p2.y + sgn1 * gap },
        ext2End: { x: p2.x, y: yLine + sgn1 * over },
        labelPt: { x: (p1.x + p2.x) / 2, y: yLine },
        title: `${r1.label} 长度`,
      };
    }
    if (r1.orientation === 'v') {
      const xLine = off.x;
      const sgn1 = xLine >= p1.x ? 1 : -1;
      return {
        value: r2(Math.abs(dy)),
        prefix: '',
        axis: 'y',
        a1: p1,
        a2: p2,
        d1: { x: xLine, y: p1.y },
        d2: { x: xLine, y: p2.y },
        ext1Start: { x: p1.x + sgn1 * gap, y: p1.y },
        ext1End: { x: xLine + sgn1 * over, y: p1.y },
        ext2Start: { x: p2.x + sgn1 * gap, y: p2.y },
        ext2End: { x: xLine + sgn1 * over, y: p2.y },
        labelPt: { x: xLine, y: (p1.y + p2.y) / 2 },
        title: `${r1.label} 长度`,
      };
    }
    // 任意斜线：沿法线方向拉出两条垂直引出线
    const nx = -dy / len;
    const ny = dx / len;
    const proj = (off.x - p1.x) * nx + (off.y - p1.y) * ny;
    const sgn = proj >= 0 ? 1 : -1;
    const d1 = { x: p1.x + nx * proj, y: p1.y + ny * proj };
    const d2 = { x: p2.x + nx * proj, y: p2.y + ny * proj };
    return {
      value: r2(len),
      prefix: '',
      axis: 'aligned',
      a1: p1,
      a2: p2,
      d1,
      d2,
      ext1Start: { x: p1.x + nx * sgn * gap, y: p1.y + ny * sgn * gap },
      ext1End: { x: d1.x + nx * sgn * over, y: d1.y + ny * sgn * over },
      ext2Start: { x: p2.x + nx * sgn * gap, y: p2.y + ny * sgn * gap },
      ext2End: { x: d2.x + nx * sgn * over, y: d2.y + ny * sgn * over },
      labelPt: { x: (d1.x + d2.x) / 2, y: (d1.y + d2.y) / 2 },
      title: `${r1.label} 长度`,
    };
  }

  // 情况 3：双对象距离标注（边↔边、边↔点、点↔点）
  if (!r2Live) return null;

  // 若两条边均为竖直边，则必然测水平距离 X
  let axis: 'x' | 'y' | 'aligned' = dim.axisHint === 'x' || dim.axisHint === 'y' ? dim.axisHint : 'aligned';
  const r1V = r1.kind === 'edge' && r1.orientation === 'v';
  const r2V = r2Live.kind === 'edge' && r2Live.orientation === 'v';
  const r1H = r1.kind === 'edge' && r1.orientation === 'h';
  const r2H = r2Live.kind === 'edge' && r2Live.orientation === 'h';

  if (r1V || r2V) axis = 'x';
  else if (r1H || r2H) axis = 'y';
  else {
    // 两点之间：根据光标拖出方向智能判断水平 X / 垂直 Y / 斜距
    const dx = Math.abs(r2Live.p1.x - r1.p1.x);
    const dy = Math.abs(r2Live.p1.y - r1.p1.y);
    if (dy < 0.05) axis = 'x';
    else if (dx < 0.05) axis = 'y';
    else if (!dim.axisHint) {
      const minX = Math.min(r1.p1.x, r2Live.p1.x);
      const maxX = Math.max(r1.p1.x, r2Live.p1.x);
      const minY = Math.min(r1.p1.y, r2Live.p1.y);
      const maxY = Math.max(r1.p1.y, r2Live.p1.y);
      if (off.x >= minX && off.x <= maxX && (off.y > maxY + 2 || off.y < minY - 2)) axis = 'x';
      else if (off.y >= minY && off.y <= maxY && (off.x > maxX + 2 || off.x < minX - 2)) axis = 'y';
      else axis = 'aligned';
    }
  }

  const pickAnchor = (ref: DimRef, targetY: number, targetX: number): DimPt => {
    if (ref.kind === 'edge' && ref.p2) {
      if (ref.orientation === 'v') {
        const yMin = Math.min(ref.p1.y, ref.p2.y);
        const yMax = Math.max(ref.p1.y, ref.p2.y);
        return { x: ref.p1.x, y: targetY >= (yMin + yMax) / 2 ? yMax : yMin };
      }
      if (ref.orientation === 'h') {
        const xMin = Math.min(ref.p1.x, ref.p2.x);
        const xMax = Math.max(ref.p1.x, ref.p2.x);
        return { x: targetX >= (xMin + xMax) / 2 ? xMax : xMin, y: ref.p1.y };
      }
      return { x: (ref.p1.x + ref.p2.x) / 2, y: (ref.p1.y + ref.p2.y) / 2 };
    }
    return ref.p1;
  };

  const a1 = pickAnchor(r1, off.y, off.x);
  const a2 = pickAnchor(r2Live, off.y, off.x);

  if (axis === 'x') {
    const val = Math.abs(a2.x - a1.x);
    const yLine = off.y;
    const s1 = yLine >= a1.y ? 1 : -1;
    const s2 = yLine >= a2.y ? 1 : -1;
    return {
      value: r2(val),
      prefix: '',
      axis: 'x',
      a1,
      a2,
      d1: { x: a1.x, y: yLine },
      d2: { x: a2.x, y: yLine },
      ext1Start: { x: a1.x, y: a1.y + s1 * gap },
      ext1End: { x: a1.x, y: yLine + s1 * over },
      ext2Start: { x: a2.x, y: a2.y + s2 * gap },
      ext2End: { x: a2.x, y: yLine + s2 * over },
      labelPt: { x: (a1.x + a2.x) / 2, y: yLine },
      title: `${r1.label} ↔ ${r2Live.label} (水平)`,
    };
  }

  if (axis === 'y') {
    const val = Math.abs(a2.y - a1.y);
    const xLine = off.x;
    const s1 = xLine >= a1.x ? 1 : -1;
    const s2 = xLine >= a2.x ? 1 : -1;
    return {
      value: r2(val),
      prefix: '',
      axis: 'y',
      a1,
      a2,
      d1: { x: xLine, y: a1.y },
      d2: { x: xLine, y: a2.y },
      ext1Start: { x: a1.x + s1 * gap, y: a1.y },
      ext1End: { x: xLine + s1 * over, y: a1.y },
      ext2Start: { x: a2.x + s2 * gap, y: a2.y },
      ext2End: { x: xLine + s2 * over, y: a2.y },
      labelPt: { x: xLine, y: (a1.y + a2.y) / 2 },
      title: `${r1.label} ↔ ${r2Live.label} (垂直)`,
    };
  }

  // aligned 点到点斜距
  const dx = a2.x - a1.x;
  const dy = a2.y - a1.y;
  const len = Math.hypot(dx, dy);
  if (len < 0.05) return null;
  const nx = -dy / len;
  const ny = dx / len;
  const proj = (off.x - a1.x) * nx + (off.y - a1.y) * ny;
  const sgn = proj >= 0 ? 1 : -1;
  const d1 = { x: a1.x + nx * proj, y: a1.y + ny * proj };
  const d2 = { x: a2.x + nx * proj, y: a2.y + ny * proj };
  return {
    value: r2(len),
    prefix: '',
    axis: 'aligned',
    a1,
    a2,
    d1,
    d2,
    ext1Start: { x: a1.x + nx * sgn * gap, y: a1.y + ny * sgn * gap },
    ext1End: { x: d1.x + nx * sgn * over, y: d1.y + ny * sgn * over },
    ext2Start: { x: a2.x + nx * sgn * gap, y: a2.y + ny * sgn * gap },
    ext2End: { x: d2.x + nx * sgn * over, y: d2.y + ny * sgn * over },
    labelPt: { x: (d1.x + d2.x) / 2, y: (d1.y + d2.y) / 2 },
    title: `${r1.label} ↔ ${r2Live.label}`,
  };
}

/** 移动单个草图图元并同步关联的 3D 特征 */
function shiftSketchAndFeature(
  part: PartModel,
  sketchId: string,
  dx: number,
  dy: number,
  pointSub?: 'p1' | 'p2',
): PartModel {
  let linkedFid: string | null = null;
  const nextSketches = (part.sketch_entities ?? []).map((s) => {
    if (s.id !== sketchId) return s;
    linkedFid = s.linked_feature_id ?? null;
    if ((s.kind === 'line' || s.kind === 'centerline') && s.x1 != null && s.y1 != null && s.x2 != null && s.y2 != null) {
      if (pointSub === 'p1') return { ...s, x1: r2(s.x1 + dx), y1: r2(s.y1 + dy) };
      if (pointSub === 'p2') return { ...s, x2: r2(s.x2 + dx), y2: r2(s.y2 + dy) };
      return { ...s, x1: r2(s.x1 + dx), y1: r2(s.y1 + dy), x2: r2(s.x2 + dx), y2: r2(s.y2 + dy) };
    }
    if (s.kind === 'polygon' && s.points) {
      return { ...s, points: s.points.map(([px, py]) => [r2(px + dx), r2(py + dy)]) };
    }
    if (s.cx != null && s.cy != null) {
      return { ...s, cx: r2(s.cx + dx), cy: r2(s.cy + dy) };
    }
    return s;
  });

  const nextFeatures = linkedFid
    ? part.features.map((f) => (f.id === linkedFid ? { ...f, x: r2(f.x + dx), y: r2(f.y + dy) } : f))
    : part.features;

  return { ...part, sketch_entities: nextSketches, features: nextFeatures };
}

/** 修改尺寸数值并全链路驱动草图、3D 模型与 CAM 刀路同步更新 */
export function applyDimensionValue(
  dim: SketchDimensionItem,
  newValue: number,
  part: PartModel,
): { nextPart: PartModel; summary: string } | null {
  const val = Math.max(0.5, r2(newValue));
  const sketches = part.sketch_entities ?? [];
  const vis = computeDimensionVisual(dim, part, sketches, 0.5);
  if (!vis) return null;

  const r1 = resolveLiveDimRef(dim.ref1, part, sketches);
  const r2Live = dim.ref2 ? resolveLiveDimRef(dim.ref2, part, sketches) : null;
  if (!r1) return null;

  // 1. 零件外框长度 X 或宽度 Y（左边↔右边 / 上边↔下边 / 单选零件边）
  const isPartX =
    (!r2Live && r1.source === 'part' && (r1.sub === 'top' || r1.sub === 'bottom')) ||
    (r2Live &&
      r1.source === 'part' &&
      r2Live.source === 'part' &&
      vis.axis === 'x' &&
      Math.abs(vis.a2.x - vis.a1.x) > 1);
  if (isPartX) {
    const lx = Math.max(10, val);
    const nextFeatures = part.features.map((f) =>
      f.type === 'contour' ? { ...f, length: lx, x: r2(lx / 2) } : f,
    );
    const nextPart: PartModel = {
      ...part,
      length_x: lx,
      stock_x: part.has_stock !== false ? Math.max(lx + 4, part.stock_x > part.length_x + 20 ? part.stock_x : lx + 4) : part.stock_x,
      features: nextFeatures,
    };
    return { nextPart, summary: `标注驱动零件长度 X → ${lx}mm（3D 模型与刀路已同步）` };
  }

  const isPartY =
    (!r2Live && r1.source === 'part' && (r1.sub === 'left' || r1.sub === 'right')) ||
    (r2Live &&
      r1.source === 'part' &&
      r2Live.source === 'part' &&
      vis.axis === 'y' &&
      Math.abs(vis.a2.y - vis.a1.y) > 1);
  if (isPartY) {
    const ly = Math.max(10, val);
    const nextFeatures = part.features.map((f) =>
      f.type === 'contour' ? { ...f, width: ly, y: r2(ly / 2) } : f,
    );
    const nextPart: PartModel = {
      ...part,
      width_y: ly,
      stock_y: part.has_stock !== false ? Math.max(ly + 4, part.stock_y > part.width_y + 20 ? part.stock_y : ly + 4) : part.stock_y,
      features: nextFeatures,
    };
    return { nextPart, summary: `标注驱动零件宽度 Y → ${ly}mm（3D 模型与刀路已同步）` };
  }

  // 2. 单圆直径（草图圆或 3D 孔）
  if (!r2Live && r1.kind === 'circle') {
    if (r1.source === 'sketch') {
      let linkedFid: string | null = null;
      const nextSk = sketches.map((s) => {
        if (s.id !== r1.targetId) return s;
        linkedFid = s.linked_feature_id ?? null;
        return { ...s, diameter: val, label: `圆 Ø${val}` };
      });
      const nextFeats = linkedFid
        ? part.features.map((f) => (f.id === linkedFid ? { ...f, diameter: val } : f))
        : part.features;
      return {
        nextPart: { ...part, sketch_entities: nextSk, features: nextFeats },
        summary: `标注驱动圆直径 → Ø${val}mm（草图/3D/刀路已同步）`,
      };
    }
    if (r1.source === 'feature') {
      const nextFeats = part.features.map((f) => (f.id === r1.targetId ? { ...f, diameter: val } : f));
      return {
        nextPart: { ...part, features: nextFeats },
        summary: `标注驱动孔径 → Ø${val}mm（3D/刀路已同步）`,
      };
    }
  }

  // 3. 同一草图矩形/直槽 或 同一 3D 型腔/槽的宽/高（单边或对边）
  const sameRectOrFeat =
    (!r2Live && r1.kind === 'edge' && (r1.sub === 'left' || r1.sub === 'right' || r1.sub === 'top' || r1.sub === 'bottom')) ||
    (r2Live && r1.source === r2Live.source && r1.targetId === r2Live.targetId && (vis.axis === 'x' || vis.axis === 'y'));
  if (sameRectOrFeat && r1.source !== 'part') {
    const changeX = vis.axis === 'x';
    if (r1.source === 'sketch') {
      let linkedFid: string | null = null;
      const nextSk = sketches.map((s) => {
        if (s.id !== r1.targetId) return s;
        linkedFid = s.linked_feature_id ?? null;
        const nw = changeX ? val : (s.width ?? 20);
        const nh = changeX ? (s.height ?? 20) : val;
        return { ...s, width: nw, height: nh, label: `${s.kind === 'slot' ? '直槽' : '矩形'} ${nw}×${nh}` };
      });
      const nextFeats = linkedFid
        ? part.features.map((f) => (f.id === linkedFid ? { ...f, [changeX ? 'length' : 'width']: val } : f))
        : part.features;
      return {
        nextPart: { ...part, sketch_entities: nextSk, features: nextFeats },
        summary: `标注驱动${changeX ? '长度' : '宽度'} → ${val}mm（草图/3D/刀路已同步）`,
      };
    }
    if (r1.source === 'feature') {
      const nextFeats = part.features.map((f) =>
        f.id === r1.targetId ? { ...f, [changeX ? 'length' : 'width']: val } : f,
      );
      return {
        nextPart: { ...part, features: nextFeats },
        summary: `标注驱动特征${changeX ? '长度' : '宽度'} → ${val}mm（3D/刀路已同步）`,
      };
    }
  }

  // 4. 单条直线 / 中心线长度（固定起点，按当前方向伸缩终点）
  if (!r2Live && r1.source === 'sketch' && r1.sub === 'seg') {
    const nextSk = sketches.map((s) => {
      if (s.id !== r1.targetId || s.x1 == null || s.y1 == null || s.x2 == null || s.y2 == null) return s;
      const dx = s.x2 - s.x1;
      const dy = s.y2 - s.y1;
      const curLen = Math.hypot(dx, dy);
      if (curLen < 1e-4) return s;
      const ux = dx / curLen;
      const uy = dy / curLen;
      return {
        ...s,
        x2: r2(s.x1 + ux * val),
        y2: r2(s.y1 + uy * val),
        label: `${s.kind === 'centerline' ? '中心线' : '直线'} L=${val}`,
      };
    });
    return {
      nextPart: { ...part, sketch_entities: nextSk },
      summary: `标注驱动直线长度 → ${val}mm`,
    };
  }

  // 5. 双对象距离（保持基准 ref1 不动，平移 ref2 到目标距离；若 ref2 是零件外框则改移 ref1）
  if (r2Live) {
    const moveSecond = r2Live.source !== 'part';
    const anchorPt = moveSecond ? vis.a1 : vis.a2;
    const movingPt = moveSecond ? vis.a2 : vis.a1;
    const movingRef = moveSecond ? r2Live : r1;

    let dx = 0;
    let dy = 0;
    if (vis.axis === 'x') {
      const sign = movingPt.x >= anchorPt.x ? 1 : -1;
      dx = anchorPt.x + sign * val - movingPt.x;
    } else if (vis.axis === 'y') {
      const sign = movingPt.y >= anchorPt.y ? 1 : -1;
      dy = anchorPt.y + sign * val - movingPt.y;
    } else {
      const vx = movingPt.x - anchorPt.x;
      const vy = movingPt.y - anchorPt.y;
      const curL = Math.hypot(vx, vy);
      if (curL < 1e-4) return null;
      dx = (vx / curL) * (val - curL);
      dy = (vy / curL) * (val - curL);
    }

    if (movingRef.source === 'sketch') {
      const ptSub = movingRef.sub === 'p1' || movingRef.sub === 'p2' ? movingRef.sub : undefined;
      const nextPart = shiftSketchAndFeature(part, movingRef.targetId, dx, dy, ptSub);
      return { nextPart, summary: `标注驱动间距 → ${val}mm（草图/3D/刀路已同步）` };
    }
    if (movingRef.source === 'feature') {
      const nextFeats: FeatureItem[] = part.features.map((f) =>
        f.id === movingRef.targetId ? { ...f, x: r2(f.x + dx), y: r2(f.y + dy) } : f,
      );
      return {
        nextPart: { ...part, features: nextFeats },
        summary: `标注驱动特征位置间距 → ${val}mm（3D/刀路已同步）`,
      };
    }
  }

  return null;
}
