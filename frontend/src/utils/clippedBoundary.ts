import type { ToolItem } from '../types/cnc';
import { clipPolygonToRect } from './clipPolygon';

/** 清边界尖角时，边界外最多延伸一个刀半径 + 0.5（不再拿整个越界圆空跑） */
export function getBoundaryClearance(tools: ToolItem[]): number {
  const ds = (tools ?? [])
    .filter((t) => t.enabled !== false && t.type === 'end_mill')
    .map((t) => Number(t.diameter) || 0)
    .filter((d) => d > 0.5);
  const r = ds.length > 0 ? Math.max(...ds) / 2 : 5;
  return Math.max(2, Math.min(15, r + 0.5));
}

/** 把原轮廓只裁到『面边界外扩 ext』的范围：既让刀心能出去清角，又不产生整圈空刀 */
export function extendClippedPolygon(
  pts: number[][],
  lx: number,
  ly: number,
  ext: number,
): Array<[number, number]> {
  return clipPolygonToRect(
    pts.map((p) => [p[0], p[1]] as [number, number]),
    -ext, -ext, lx + ext, ly + ext,
  );
}
