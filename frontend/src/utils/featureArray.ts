import type { FeatureItem, PartModel } from '../types/cnc';

export type ArrayAxis = 'x' | 'y';

export interface ArrayCopyOptions {
  axis: ArrayAxis;
  /** 阵列总数量（含原特征），2~20 */
  count: number;
  /** 间距 mm */
  spacing: number;
}

export interface CopyResult {
  ok: boolean;
  copies: FeatureItem[];
  error?: string;
}

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}

function cloneFeature(f: FeatureItem): FeatureItem {
  return JSON.parse(JSON.stringify(f)) as FeatureItem;
}

function shiftFeature(copy: FeatureItem, src: FeatureItem, dx: number, dy: number): void {
  copy.x = round2(src.x + dx);
  copy.y = round2(src.y + dy);
  if (src.polygon_points) {
    copy.polygon_points = src.polygon_points.map(([px, py]) => [round2(px + dx), round2(py + dy)]);
  }
  if (src.engrave_strokes) {
    copy.engrave_strokes = src.engrave_strokes.map((st) =>
      st.map((p) => [round2(p[0] + dx), round2(p[1] + dy), p[2]]),
    );
  }
}

function mirrorFeature(copy: FeatureItem, src: FeatureItem, part: PartModel, axis: ArrayAxis): void {
  copy.x = round2(axis === 'x' ? part.length_x - src.x : src.x);
  copy.y = round2(axis === 'y' ? part.width_y - src.y : src.y);
  if (src.polygon_points) {
    copy.polygon_points = src.polygon_points.map(([px, py]) => [
      round2(axis === 'x' ? part.length_x - px : px),
      round2(axis === 'y' ? part.width_y - py : py),
    ]);
  }
  if (src.engrave_strokes) {
    copy.engrave_strokes = src.engrave_strokes.map((st) =>
      st.map((p) => [
        round2(axis === 'x' ? part.length_x - p[0] : p[0]),
        round2(axis === 'y' ? part.width_y - p[1] : p[1]),
        p[2],
      ]),
    );
  }
}

function featureFitsPart(f: FeatureItem, part: PartModel): boolean {
  const fits = (x: number, y: number): boolean => x >= -0.01 && x <= part.length_x + 0.01 && y >= -0.01 && y <= part.width_y + 0.01;
  if (f.polygon_points && f.polygon_points.length > 0) {
    return f.polygon_points.every(([px, py]) => fits(px, py));
  }
  if (f.diameter && f.diameter > 0) {
    const r = f.diameter / 2;
    return fits(f.x - r, f.y - r) && fits(f.x + r, f.y + r);
  }
  const hw = (f.length ?? 0) / 2;
  const hh = (f.width ?? 0) / 2;
  return fits(f.x - hw, f.y - hh) && fits(f.x + hw, f.y + hh);
}

function selectableForCopy(features: FeatureItem[]): FeatureItem[] {
  return features.filter((f) => f.type !== 'top_face');
}

/** 线性阵列：返回新增的副本（不含原特征）。超出零件范围时整体放弃。 */
export function buildArrayCopies(features: FeatureItem[], part: PartModel, opts: ArrayCopyOptions): CopyResult {
  const srcList = selectableForCopy(features);
  if (srcList.length === 0) {
    return { ok: false, copies: [], error: '请先选中要阵列的特征（顶面飞面不能阵列）' };
  }
  const total = Math.round(opts.count);
  if (!Number.isFinite(total) || total < 2) return { ok: false, copies: [], error: '阵列数量至少 2 个（含原特征）' };
  if (total > 20) return { ok: false, copies: [], error: '阵列数量最多 20 个（含原特征）' };
  const spacing = Number(opts.spacing);
  if (!Number.isFinite(spacing) || spacing <= 0.1) return { ok: false, copies: [], error: '阵列间距要大于 0.1mm' };

  const stamp = Date.now().toString(36);
  const copies: FeatureItem[] = [];
  for (let ci = 1; ci < total; ci++) {
    for (let si = 0; si < srcList.length; si++) {
      const src = srcList[si];
      const dx = opts.axis === 'x' ? spacing * ci : 0;
      const dy = opts.axis === 'y' ? spacing * ci : 0;
      const cp = cloneFeature(src);
      cp.id = `${src.id}_arr_${stamp}_${ci}_${si}`;
      cp.name = `${src.name} 阵列${ci}`;
      shiftFeature(cp, src, dx, dy);
      if (!featureFitsPart(cp, part)) {
        return { ok: false, copies: [], error: '阵列超出零件范围：请减小数量或间距' };
      }
      copies.push(cp);
    }
  }
  return { ok: true, copies };
}

/** 镜像：关于零件中心线镜像（axis=x 左右镜像；axis=y 上下镜像）。 */
export function buildMirrorCopies(features: FeatureItem[], part: PartModel, axis: ArrayAxis): CopyResult {
  const srcList = selectableForCopy(features);
  if (srcList.length === 0) {
    return { ok: false, copies: [], error: '请先选中要镜像的特征（顶面飞面不能镜像）' };
  }
  const stamp = Date.now().toString(36);
  const copies = srcList.map((src, i) => {
    const cp = cloneFeature(src);
    cp.id = `${src.id}_mir_${stamp}_${i}`;
    cp.name = `${src.name} 镜像`;
    mirrorFeature(cp, src, part, axis);
    return cp;
  });
  return { ok: true, copies };
}

/** 复制一份：向右偏移 12mm（超出则向左 12mm）。 */
export function buildDuplicateCopies(features: FeatureItem[], part: PartModel): CopyResult {
  const srcList = selectableForCopy(features);
  if (srcList.length === 0) {
    return { ok: false, copies: [], error: '请先选中要复制的特征（顶面飞面不能复制）' };
  }
  const stamp = Date.now().toString(36);
  const copies: FeatureItem[] = [];
  for (let i = 0; i < srcList.length; i++) {
    const src = srcList[i];
    let dx = 12;
    if (src.x + dx > part.length_x) dx = -12;
    const cp = cloneFeature(src);
    cp.id = `${src.id}_dup_${stamp}_${i}`;
    cp.name = `${src.name} 副本`;
    shiftFeature(cp, src, dx, 0);
    copies.push(cp);
  }
  return { ok: true, copies };
}

export interface CircularArrayOptions {
  /** 旋转中心（缺省 = 零件中心） */
  cx?: number;
  cy?: number;
  /** 阵列总数量（含原特征），2~24 */
  count: number;
  /** 总角度（默认 360 满圆；<360 时按扇形均布，含首尾） */
  totalAngle?: number;
}

function rotPt(px: number, py: number, cx: number, cy: number, deg: number): [number, number] {
  const a = (deg * Math.PI) / 180;
  const c = Math.cos(a);
  const s2 = Math.sin(a);
  const dx = px - cx;
  const dy = py - cy;
  return [round2(cx + dx * c - dy * s2), round2(cy + dx * s2 + dy * c)];
}

/** 圆形阵列（极坐标）：绕 (cx,cy) 把选中特征旋转均布，返回新增副本（不含原特征）。 */
export function buildCircularCopies(
  features: FeatureItem[],
  part: PartModel,
  opts: CircularArrayOptions,
): CopyResult {
  const srcList = selectableForCopy(features);
  if (srcList.length === 0) {
    return { ok: false, copies: [], error: '请先选中要圆形阵列的特征（顶面飞面不能阵列）' };
  }
  const total = Math.round(opts.count);
  if (!Number.isFinite(total) || total < 2) return { ok: false, copies: [], error: '圆形阵列数量至少 2 个（含原特征）' };
  if (total > 24) return { ok: false, copies: [], error: '圆形阵列最多 24 个' };
  const cx = opts.cx ?? part.length_x / 2;
  const cy = opts.cy ?? part.width_y / 2;
  const angTotal = Number.isFinite(Number(opts.totalAngle)) ? Number(opts.totalAngle) : 360;
  if (!(angTotal >= 1 && angTotal <= 360)) return { ok: false, copies: [], error: '阵列总角度要在 1°~360° 之间' };
  const full = Math.abs(angTotal - 360) < 0.01;
  const step = full ? angTotal / total : angTotal / (total - 1);

  // 源特征如果全部在旋转中心 → 旋转后重合，没有意义
  const onCenter = srcList.every((f) => Math.hypot(f.x - cx, f.y - cy) < 0.05);
  if (onCenter) return { ok: false, copies: [], error: '特征在旋转中心上，转出来会重合：请把旋转中心改到别处' };

  const stamp = Date.now().toString(36);
  const copies: FeatureItem[] = [];
  for (let ci = 1; ci < total; ci++) {
    const ang = step * ci;
    for (let si = 0; si < srcList.length; si++) {
      const src = srcList[si];
      const cp = cloneFeature(src);
      cp.id = `${src.id}_carr_${stamp}_${ci}_${si}`;
      cp.name = `${src.name} 圆阵${ci}`;
      [cp.x, cp.y] = rotPt(src.x, src.y, cx, cy, ang);
      if (src.polygon_points) {
        cp.polygon_points = src.polygon_points.map(([px, py]) => rotPt(px, py, cx, cy, ang));
      }
      if (src.engrave_strokes) {
        cp.engrave_strokes = src.engrave_strokes.map((st) =>
          st.map((q) => [...rotPt(q[0], q[1], cx, cy, ang), q[2]]),
        );
      }
      if (!featureFitsPart(cp, part)) {
        return { ok: false, copies: [], error: '圆形阵列超出零件范围：请减小半径/数量，或调整旋转中心' };
      }
      copies.push(cp);
    }
  }
  return { ok: true, copies };
}
