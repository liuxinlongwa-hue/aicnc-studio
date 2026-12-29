import type { OperationPlan, PlanResponse, ToolItem, ToolpathSegment } from '../types/cnc';

export const SEG_KIND_LABELS: Record<string, string> = {
  rapid: 'G00 快速定位',
  plunge: 'G01 垂直下刀',
  cut: 'G01 切削进给',
  helix: 'G02/G03 螺旋切入',
  arc_cw: 'G02 顺时针圆弧',
  arc_ccw: 'G03 逆时针圆弧',
  engrave: 'G01 精密雕刻',
};

export interface SegTimeline {
  cumTime: Float64Array;
  totalSec: number;
  opMap: Map<string, OperationPlan>;
}

export interface SimCursor {
  segIdx: number;
  frac: number;
  seg: ToolpathSegment;
  x: number;
  y: number;
  z: number;
}

export interface DroState {
  x: number;
  y: number;
  z: number;
  kindLabel: string;
  kind: ToolpathSegment['kind'];
  tNum: string;
  toolName: string;
  shortSpec: string;
  rpm: number;
  feed: number;
  opName: string;
}

/** 建立刀号 -> 完整实体刀具参数查找表（优先用户刀库，缺失时用 plan 工序信息兜底）。 */
export function buildToolByNumberMap(tools: ToolItem[], plan?: PlanResponse | null): Map<number, ToolItem> {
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
}

/** 计算每条刀路段的真实物理耗时（基于三维行程长度 / 实际进给 F）。 */
export function buildSegTimeline(toolpathSegments: ToolpathSegment[], plan?: PlanResponse | null): SegTimeline {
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
}

/** 根据连续进度 simProgress (0..1) 二分查找当前所在刀路段与段内精确插值点 (x, y, z)。 */
export function computeSimCursor(
  toolpathSegments: ToolpathSegment[],
  simProgress: number,
  segTimeline: SegTimeline,
): SimCursor | null {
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
}

/** 计算实时 CNC DRO 读数。 */
export function computeDroState(
  simCursor: SimCursor | null,
  segTimeline: SegTimeline,
  tools: ToolItem[],
  toolByNumber: Map<number, ToolItem>,
): DroState | null {
  if (!simCursor) return null;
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
}
