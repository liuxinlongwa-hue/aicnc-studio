import * as THREE from 'three';
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js';
import { LineSegments2 } from 'three/examples/jsm/lines/LineSegments2.js';
import { LineSegmentsGeometry } from 'three/examples/jsm/lines/LineSegmentsGeometry.js';
import type { ToolpathSegment } from '../types/cnc';

export const TOOLPATH_OP_PALETTE = [
  '#2563eb',
  '#0891b2',
  '#16a34a',
  '#d97706',
  '#9333ea',
  '#dc2626',
  '#0284c7',
  '#4d7c0f',
  '#c026d3',
  '#0f766e',
];

export interface ToolpathStyle {
  color: string;
  opacity: number;
}

export function createToolpathStyles(isSimMode: boolean): Record<string, ToolpathStyle> {
  return {
    done_cut: { color: isSimMode ? '#10b981' : '#1d6fd6', opacity: 1.0 },
    done_helix: { color: '#0d9488', opacity: 1.0 },
    done_plunge: { color: '#d97706', opacity: 1.0 },
    done_engrave: { color: '#6d28d9', opacity: 1.0 },
    done_rapid: { color: '#e07a5f', opacity: 0.3 },
    rem_cut: { color: '#94a3b8', opacity: 0.22 },
    rem_engrave: { color: '#c4b5fd', opacity: 0.22 },
    rem_rapid: { color: '#fca5a5', opacity: 0.12 },
  };
}

export function createEmptyToolpathBuckets(): Record<string, number[]> {
  return {
    done_cut: [],
    done_helix: [],
    done_plunge: [],
    done_engrave: [],
    done_rapid: [],
    rem_cut: [],
    rem_engrave: [],
    rem_rapid: [],
  };
}

export interface PushSliceOptions {
  showRapidPaths: boolean;
  hoverOpId: string | null;
  colorByOp: boolean;
  opColorById: Map<string, string>;
  styles: Record<string, ToolpathStyle>;
}

/** 将一条刀路段的 [f0, f1] 子区间采样并归入对应颜色/线型桶（支持圆弧弦差自适应细分）。 */
export function pushToolpathSlice(
  s: ToolpathSegment,
  f0: number,
  f1: number,
  isDone: boolean,
  buckets: Record<string, number[]>,
  opts: PushSliceOptions,
): void {
  if (f1 <= f0 + 1e-5) return;
  if (!opts.showRapidPaths && s.kind === 'rapid') return;
  if (opts.hoverOpId && s.op_id !== opts.hoverOpId) return;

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
    const chordTol = 0.0015;
    const stepAngle = 2 * Math.acos(Math.max(0.5, 1 - chordTol / Math.max(rad, 0.05)));
    const steps = Math.max(4, Math.min(256, Math.ceil(Math.abs(sweep * (f1 - f0)) / Math.max(stepAngle, 1e-3))));
    const isHelix = Math.abs(s.z2 - s.z1) > 0.01;
    let target = isDone
      ? isHelix
        ? buckets.done_helix
        : buckets.done_cut
      : buckets.rem_cut;
    if (opts.colorByOp) {
      const oc = opts.opColorById.get(s.op_id || '');
      if (oc) {
        const key = `op__${s.op_id}__${isDone ? 'd' : 'r'}`;
        if (!buckets[key]) buckets[key] = [];
        opts.styles[key] = { color: oc, opacity: isDone ? 1.0 : 0.32 };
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

  if (opts.colorByOp) {
    const oc = opts.opColorById.get(s.op_id || '');
    if (oc) {
      const key = `op__${s.op_id}__${isDone ? 'd' : 'r'}`;
      if (!buckets[key]) buckets[key] = [];
      opts.styles[key] = { color: oc, opacity: isDone ? 1.0 : 0.32 };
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
}

/** 将分桶顶点转为 Three.js LineSegments2 实例化粗线对象并挂载到组。 */
export function emitToolpathBuckets(
  grp: THREE.Group,
  buckets: Record<string, number[]>,
  styles: Record<string, ToolpathStyle>,
  isSimMode: boolean,
  resolution: { width: number; height: number },
  matRegistry: Set<LineMaterial>,
): void {
  const isOverview = !isSimMode;
  for (const [kind, coords] of Object.entries(buckets)) {
    if (coords.length === 0) continue;
    const geo = new LineSegmentsGeometry();
    geo.setPositions(coords);
    const mat = new LineMaterial({
      color: new THREE.Color(styles[kind].color),
      transparent: true,
      opacity: isOverview ? Math.min(styles[kind].opacity, kind.includes('rapid') ? 0.55 : 0.72) : styles[kind].opacity,
      linewidth: kind.includes('rapid') ? (isOverview ? 1.0 : 1.4) : (isOverview ? 1.35 : 2.0),
      worldUnits: false,
      depthWrite: false,
      depthTest: !isOverview,
      polygonOffset: true,
      polygonOffsetFactor: -8,
      polygonOffsetUnits: -8,
    });
    mat.resolution.set(resolution.width || 1200, Math.max(1, resolution.height || 800));
    matRegistry.add(mat);
    const lineObj = new LineSegments2(geo, mat);
    if (isOverview) lineObj.renderOrder = 20;
    grp.add(lineObj);
  }
}
