import type { FeaturePatch, PartModel, PlanResponse } from '../types/cnc';

export interface AIRiskAssessment {
  level: 'low' | 'medium' | 'high';
  reasons: string[];
}

/**
 * AI 修改的人工确认门槛：凡涉及删除、比例过大的尺寸变化、超机床范围的转速/切深等，
 * 一律升级为 high，需要用户在浏览器里明确确认；不改任何安全相关的实际判断。
 */
export function assessPatchRisk(
  patches: FeaturePatch[],
  part: PartModel,
  plan: PlanResponse | null,
): AIRiskAssessment {
  const reasons: string[] = [];
  let level: 'low' | 'medium' | 'high' = 'low';
  const raise = (lv: 'medium' | 'high', why: string) => {
    if (lv === 'high' || level === 'low') level = lv;
    reasons.push(why);
  };

  for (const p of patches) {
    const scope = p.target_scope ?? 'feature';
    if (scope === 'delete_feature') {
      raise('high', `删除特征「${p.feature_name}」`);
      continue;
    }
    if (scope === 'add_feature') {
      const nf = p.new_value as Record<string, unknown> | null;
      if (nf && typeof nf === 'object') {
        const nx = Number(nf.x ?? 0);
        const ny = Number(nf.y ?? 0);
        const nd = Number(nf.depth ?? 0);
        if (nx < -2 || nx > part.length_x + 2 || ny < -2 || ny > part.width_y + 2) {
          raise('high', `新增特征「${p.feature_name}」坐标 (${nx}, ${ny}) 超出工件范围`);
        }
        if (nd > part.thickness_z * 1.5) {
          raise('high', `新增特征「${p.feature_name}」深度 ${nd}mm 超过板厚 1.5 倍`);
        }
      }
      continue;
    }

    if (scope === 'part') {
      if (['length_x', 'width_y', 'thickness_z'].includes(p.field)) {
        const oldV = Number((part as unknown as Record<string, unknown>)[p.field] ?? 0);
        const newV = Number(p.new_value);
        if (oldV > 0 && Math.abs(newV - oldV) / oldV > 0.3) {
          raise('high', `${p.field} 变化超过 30%（${oldV} → ${newV}）`);
        }
        const m = plan?.machine;
        if (m) {
          const lim = p.field === 'length_x' ? m.travel_x : p.field === 'width_y' ? m.travel_y : m.travel_z;
          if (Number.isFinite(newV) && newV > lim) {
            raise('high', `${p.field} (${newV}mm) 超出当前机床行程 (${lim}mm)`);
          }
        }
      }
      if (p.field === 'stock_top_allowance' && Number(p.new_value) > 5) raise('high', '飞面余量 > 5mm');
      continue;
    }

    if (scope === 'override') {
      const op = plan?.operations.find((o) => o.feature_id === p.feature_id);
      const machine = plan?.machine;
      if (p.field === 'tool_id') {
        if (!op || String(p.new_value) !== op.tool_id) {
          raise('high', `${p.feature_name} 更换刀具（需确认刀长与刀库一致）`);
        }
        continue;
      }
      const isNum = typeof p.new_value === 'number' || (typeof p.new_value === 'string' && p.new_value !== '');
      const nv = Number(p.new_value);
      if (!isNum || !Number.isFinite(nv)) continue;
      if (!plan) {
        raise('medium', `当前尚无刀路基准，调整 ${p.feature_name} 的 ${p.field} 为 ${nv} 建议人工核对`);
      }
      if (p.field === 'rpm') {
        if (machine && (nv < machine.min_rpm || nv > machine.max_rpm)) {
          raise('high', `${p.feature_name} 转速 ${nv} 超出机床范围 ${machine.min_rpm}~${machine.max_rpm}`);
        } else if (!machine && (nv < 100 || nv > 30000)) {
          raise('high', `${p.feature_name} 转速 ${nv} 超出常规安全区间`);
        }
      } else if (p.field === 'feed_xy' || p.field === 'feed_z' || p.field === 'feed_finish' || p.field === 'feed_ramp' || p.field === 'max_feed_xy' || p.field === 'step_down' || p.field === 'step_over') {
        const base = Number((op as unknown as Record<string, unknown> | undefined)?.[p.field] ?? 0);
        if (base > 0 && (nv > base * 1.8 || nv < base * 0.25)) {
          raise('high', `${p.feature_name} 的 ${p.field} 变化过大（${base} → ${nv}）`);
        } else if (base > 0 && nv > base * 1.35) {
          raise('medium', `${p.feature_name} 的 ${p.field} 上调超过 35%`);
        }
        if (p.field === 'step_down' && nv > part.thickness_z) raise('high', `${p.feature_name} 每层切深超过工件厚度`);
      } else if (p.field === 'corner_decel_pct') {
        if (nv < 45 || nv > 100) raise('high', `${p.feature_name} 拐角减速百分比超出 45~100 范围`);
      } else if (p.field === 'ramp_angle_deg') {
        if (nv < 0.5 || nv > 45) raise('high', `${p.feature_name} 斜插角度 ${nv}° 超出 0.5~45° 范围`);
      }
      continue;
    }

    // feature scope
    const fid = p.feature_id;
    const feat = part.features.find((f) => f.id === fid);
    if (!feat) continue;
    if (['diameter', 'length', 'width'].includes(p.field) && Number(p.new_value) <= 0) {
      raise('high', `${p.feature_name} 的 ${p.field} 设为了非正数`);
    }
    if (p.field === 'depth' && Number(p.new_value) > part.thickness_z * 1.5) {
      raise('high', `${p.feature_name} 深度 ${p.new_value} 超过厚度 1.5 倍`);
    }
    if (p.field === 'x' || p.field === 'y') {
      const lim = p.field === 'x' ? part.length_x : part.width_y;
      const nv = Number(p.new_value);
      if (nv < -1 || nv > lim + 1) raise('high', `${p.feature_name} 坐标超出工件范围`);
    }
  }
  return { level, reasons: reasons.slice(0, 6) };
}
