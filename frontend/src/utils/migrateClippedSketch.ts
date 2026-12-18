import type { PartModel, SketchEntity, ToolItem } from '../types/cnc';
import { circlePolygonPoints } from './arcSampling';
import { getBoundaryClearance, extendClippedPolygon } from './clippedBoundary';
import { rectToPolygonPoints } from './sketchGeometry';

function round2(v: number): number {
  return Math.round(v * 100) / 100;
}

function fullOutlineFromSketch(sk: SketchEntity): number[][] | null {
  if (sk.kind === 'circle' && sk.cx != null && sk.cy != null && sk.diameter) {
    const r = sk.diameter / 2;
    // 旧版固定 64 点 → 弦高约 0.03~0.07mm，仿真边界锯齿；改弦高 ≤0.01mm 自适应
    return circlePolygonPoints(sk.cx, sk.cy, r).map(([px, py]) => [round2(px), round2(py)]);
  }
  if ((sk.kind === 'rect' || sk.kind === 'slot') && sk.cx != null && sk.cy != null && sk.width && sk.height) {
    return rectToPolygonPoints(sk.cx, sk.cy, sk.width, sk.height);
  }
  if (sk.kind === 'polygon' && sk.points && sk.points.length >= 3) {
    return sk.points.map((p) => [p[0], p[1]]);
  }
  return null;
}

/**
 * 旧版本把“超边轮廓”裁成边界内多边形后再保存，导致刀心到不了边界尖角、留下残料。
 * 这里从仍保留的 linked sketch 实体恢复原始完整轮廓（与 v0.9.6 之后生成的形状一致）。
 */
export function migrateClippedSketchOutlines(part: PartModel, tools: ToolItem[] = []): PartModel {
  if (!part?.features?.some((f) => f.sketch_clipped)) return part;
  const sketches = part.sketch_entities ?? [];
  let changed = false;
  const features = part.features.map((f) => {
    if (!f.sketch_clipped) return f;
    const sk =
      sketches.find((s) => s.linked_feature_id === f.id) ??
      sketches.find((s) => s.id === f.id);
    if (!sk) return f;
    const fullPts = fullOutlineFromSketch(sk);
    if (!fullPts || fullPts.length < 3) return f;
    // 只延伸一个刀半径清角，不要把整圆都拿回来空跑
    const ext = getBoundaryClearance(tools);
    const padded = extendClippedPolygon(fullPts, part.length_x, part.width_y, ext);
    const pts = padded.length >= 3 ? padded : fullPts;
    const xs = pts.map((p) => p[0]);
    const ys = pts.map((p) => p[1]);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    changed = true;
    return {
      ...f,
      type: 'pocket' as const,
      x: round2((minX + maxX) / 2),
      y: round2((minY + maxY) / 2),
      length: round2(Math.max(0.5, maxX - minX)),
      width: round2(Math.max(0.5, maxY - minY)),
      corner_radius: 0,
      polygon_points: pts,
      sketch_clipped: true,
    };
  });
  return changed ? { ...part, features } : part;
}
