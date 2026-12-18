import type { DatumPlane, PartModel, SketchPlaneContext } from '../types/cnc';

/** 基准面显示名 */
export function datumPlaneName(dp: DatumPlane): string {
  const nm = (dp.name ?? '').trim();
  return nm || `基准面 Z=${dp.offset}`;
}

/** 把基准面转成 SketchCanvas2D 需要的 SketchPlaneContext（只支持平行顶面的 XY 平面） */
export function datumPlaneSketchContext(part: PartModel, dp: DatumPlane): SketchPlaneContext {
  return {
    id: `datum:${dp.id}`,
    label: `${datumPlaneName(dp)}（平行顶面）`,
    zOffset: dp.offset,
    planeWidth: part.length_x,
    planeHeight: part.width_y,
    planeAxes: 'X–Y',
  };
}

/** 合法的基准面高度范围：顶面 0 往下到 thickness_z（留 0.2mm 余量） */
export function clampDatumOffset(part: PartModel, v: number): number {
  const lo = -(Math.max(0.5, part.thickness_z) - 0.2);
  const rounded = Math.round(v * 100) / 100;
  return Math.max(lo, Math.min(-0.2, rounded));
}

/** 相同高度是否已存在基准面 */
export function datumOffsetExists(part: PartModel, offset: number): boolean {
  return (part.datum_planes ?? []).some((d) => Math.abs(d.offset - offset) < 0.05);
}
