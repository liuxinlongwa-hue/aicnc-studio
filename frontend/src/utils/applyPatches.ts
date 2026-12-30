import type { FeatureItem, FeaturePatch, PartModel } from '../types/cnc';

/**
 * AI 对比补丁的紧凑展示（用于 toast / 结果摘要）。
 */
export function formatPatchCompact(p: FeaturePatch): string {
  const scope = p.target_scope ?? (p.feature_id === '__part__' ? 'part' : 'feature');
  if (scope === 'delete_feature') return `删除 ${p.feature_name}`;
  if (scope === 'add_feature') return `新增 ${p.feature_name}`;
  if (p.new_value && typeof p.new_value === 'object') {
    const entries = Object.entries(p.new_value as Record<string, unknown>)
      .filter(([, v]) => Number(v) > 0)
      .slice(0, 2)
      .map(([k, v]) => `${k}:${v}`);
    return `${p.field_label.split(' ')[0]} ${entries.length ? entries.join(',') : '清零'}`;
  }
  return `${p.field_label.split(' ')[0]} ${p.old_value ?? ''}→${p.new_value}`;
}

/**
 * 把 AI 返回的 FeaturePatch 应用到 PartModel（几何 / 零件级 / 新增 / 删除）。
 * 注意：target_scope='override' 不在这里处理（由上层写入 overrides 状态）。
 */
export function applyPatchesToPart(basePart: PartModel, patches: FeaturePatch[]): PartModel {
  let nextPart: PartModel = {
    ...basePart,
    corner_fillets: { ...(basePart.corner_fillets ?? {}) },
    edge_chamfers: { ...(basePart.edge_chamfers ?? {}) },
    top_edge_fillets: { ...(basePart.top_edge_fillets ?? {}) },
    features: basePart.features.map((f) => ({ ...f })),
  };

  const syncOuterEdgeFeature = (kind: 'chamfer_edge' | 'fillet_edge', val: number, label: string, notes: string) => {
    const idx = nextPart.features.findIndex((f) => f.type === kind);
    if (val >= 0.2) {
      const feat: FeatureItem = {
        id: idx >= 0 ? nextPart.features[idx].id : kind === 'fillet_edge' ? 'f_fillet_outer' : 'f_chamfer_outer',
        name: label,
        type: kind,
        x: nextPart.length_x / 2,
        y: nextPart.width_y / 2,
        length: nextPart.length_x,
        width: nextPart.width_y,
        depth: val,
        through: false,
        corner_radius: 0,
        hole_strategy: 'auto',
        wall_finish_allowance: 0,
        floor_finish_allowance: 0,
        chamfer: kind === 'chamfer_edge' ? val : 0,
        top_fillet: kind === 'fillet_edge' ? val : 0,
        enabled: true,
        notes,
      };
      if (idx >= 0) nextPart.features[idx] = feat;
      else nextPart.features.push(feat);
    } else if (idx >= 0) {
      nextPart.features = nextPart.features.filter((_, i) => i !== idx);
    }
  };

  for (const patch of patches) {
    const scope = patch.target_scope ?? (patch.feature_id === '__part__' ? 'part' : 'feature');
    if (scope === 'override') continue; // 工艺参数覆盖单独写入 overrides，不参与几何 patch
    if (scope === 'part') {
      if (patch.field === 'corner_fillets' && patch.new_value && typeof patch.new_value === 'object') {
        nextPart.corner_fillets = {
          ...(nextPart.corner_fillets ?? {}),
          ...(patch.new_value as Record<string, number>),
        };
        const maxCornerR = Math.max(0, ...Object.values(nextPart.corner_fillets).map((v) => Number(v) || 0));
        if (maxCornerR > 0.1 && !nextPart.features.some((f) => f.type === 'contour' && f.enabled)) {
          nextPart.features.push({
            id: `f_contour_cf_${Date.now().toString().slice(-4)}`,
            name: `外轮廓竖角圆角精修 (R${maxCornerR})`,
            type: 'contour',
            x: Number((nextPart.length_x / 2).toFixed(2)),
            y: Number((nextPart.width_y / 2).toFixed(2)),
            length: nextPart.length_x,
            width: nextPart.width_y,
            depth: nextPart.thickness_z,
            through: true,
            corner_radius: maxCornerR,
            hole_strategy: 'auto',
            anti_witness_mark: true,
            wall_finish_allowance: 0.15,
            floor_finish_allowance: 0,
            chamfer: 0,
            enabled: true,
            notes: '竖直外棱边倒 R 圆角自动配套外轮廓精修刀路',
          });
        }
      } else if (patch.field === 'edge_chamfers' && patch.new_value && typeof patch.new_value === 'object') {
        const incoming = patch.new_value as Record<string, number>;
        nextPart.edge_chamfers = {
          ...(nextPart.edge_chamfers ?? {}),
          ...incoming,
        };
        for (const [k, v] of Object.entries(incoming)) {
          if (Number(v) > 0.15 && nextPart.top_edge_fillets) {
            delete nextPart.top_edge_fillets[k];
          }
        }
        const vals = Object.values(nextPart.edge_chamfers).filter((v) => v > 0.15);
        const maxC = vals.length > 0 ? Math.max(...vals) : 0;
        if (maxC >= 0.2) {
          nextPart.top_fillet = 0;
          syncOuterEdgeFeature('fillet_edge', 0, '', '');
        }
        syncOuterEdgeFeature('chamfer_edge', maxC, `顶面选定边倒斜角 C${maxC}`, '按选定棱边自动联动 T08 90° 倒角刀出刀路');
      } else if (patch.field === 'top_edge_fillets' && patch.new_value && typeof patch.new_value === 'object') {
        const incoming = patch.new_value as Record<string, number>;
        nextPart.top_edge_fillets = {
          ...(nextPart.top_edge_fillets ?? {}),
          ...incoming,
        };
        for (const [k, v] of Object.entries(incoming)) {
          if (Number(v) > 0.15 && nextPart.edge_chamfers) {
            delete nextPart.edge_chamfers[k];
          }
        }
        const vals = Object.values(nextPart.top_edge_fillets).filter((v) => v > 0.15);
        const maxR = vals.length > 0 ? Math.max(...vals) : 0;
        if (maxR >= 0.2) {
          nextPart.edge_chamfer = 0;
          syncOuterEdgeFeature('chamfer_edge', 0, '', '');
        }
        syncOuterEdgeFeature('fillet_edge', maxR, `顶面选定边圆角 R${maxR}`, 'T09 球头刀 3D 轮廓圆弧多刀扫掠（或换用专用圆角刀）');
      } else if (patch.field === 'edge_fillet') {
        nextPart.edge_fillet = Math.max(0, Number(patch.new_value) || 0);
        nextPart.corner_fillets = {};
      } else if (patch.field === 'edge_chamfer') {
        const cVal = Math.max(0, Math.min(3.5, Number(patch.new_value) || 0));
        nextPart.edge_chamfer = cVal;
        nextPart.edge_chamfers = {};
        if (cVal > 0) {
          nextPart.top_fillet = 0;
          nextPart.top_edge_fillets = {};
          syncOuterEdgeFeature('fillet_edge', 0, '', '');
        }
        syncOuterEdgeFeature('chamfer_edge', cVal, `顶面外边缘倒斜角 C${cVal}`, 'T08 90° 倒角刀自动去毛刺倒斜角');
      } else if (patch.field === 'top_fillet') {
        const rVal = Math.max(0, Math.min(8.0, Number(patch.new_value) || 0));
        nextPart.top_fillet = rVal;
        nextPart.top_edge_fillets = {};
        if (rVal > 0) {
          nextPart.edge_chamfer = 0;
          nextPart.edge_chamfers = {};
          syncOuterEdgeFeature('chamfer_edge', 0, '', '');
        }
        syncOuterEdgeFeature('fillet_edge', rVal, `顶面外边缘圆润圆角 R${rVal}`, 'T09 球头刀 3D 轮廓圆弧多刀扫掠（或换用专用圆角刀）');
      } else if (patch.field === 'length_x') {
        const v = Math.max(10, Number(patch.new_value) || nextPart.length_x);
        nextPart.length_x = v;
        if (nextPart.has_stock !== false) nextPart.stock_x = Math.max(nextPart.stock_x, v + 4);
      } else if (patch.field === 'width_y') {
        const v = Math.max(10, Number(patch.new_value) || nextPart.width_y);
        nextPart.width_y = v;
        if (nextPart.has_stock !== false) nextPart.stock_y = Math.max(nextPart.stock_y, v + 4);
      } else if (patch.field === 'thickness_z') {
        const v = Math.max(3, Number(patch.new_value) || nextPart.thickness_z);
        nextPart.thickness_z = v;
        if (nextPart.has_stock !== false) nextPart.stock_z = Math.max(nextPart.stock_z, v + (nextPart.stock_top_allowance || 1) + 0.5);
      } else if (patch.field === 'stock_top_allowance') {
        const v = Math.max(0, Math.min(5, Number(patch.new_value) || 0));
        nextPart.stock_top_allowance = v;
        nextPart.features = nextPart.features.map((f) => (f.type === 'top_face' ? { ...f, depth: v } : f));
      }
    } else if (scope === 'add_feature' && patch.new_value && typeof patch.new_value === 'object') {
      const nf = patch.new_value as FeatureItem;
      if (!nextPart.features.some((f) => f.id === nf.id)) {
        nextPart.has_body = true;
        nextPart.features.push(nf);
      }
    } else if (scope === 'delete_feature') {
      nextPart.features = nextPart.features.filter((f) => !(f.id === patch.feature_id && f.type !== 'top_face'));
    } else {
      nextPart.features = nextPart.features.map((feat) => {
        if (feat.id !== patch.feature_id) return feat;
        const updated = { ...feat, [patch.field]: patch.new_value } as FeatureItem;
        // 移动 x/y 时同步平移 polygon_points 与 engrave_strokes，防止多边形/弯曲槽轮廓留在原位
        if (patch.field === 'x' || patch.field === 'y') {
          const dx = patch.field === 'x' ? (Number(patch.new_value) - Number(feat.x || 0)) : 0;
          const dy = patch.field === 'y' ? (Number(patch.new_value) - Number(feat.y || 0)) : 0;
          if (Math.abs(dx) > 1e-6 || Math.abs(dy) > 1e-6) {
            if (Array.isArray(feat.polygon_points) && feat.polygon_points.length > 0) {
              updated.polygon_points = feat.polygon_points.map((pt) => [
                Number((pt[0] + dx).toFixed(3)),
                Number((pt[1] + dy).toFixed(3)),
              ]);
            }
            if (Array.isArray(feat.engrave_strokes) && feat.engrave_strokes.length > 0) {
              updated.engrave_strokes = feat.engrave_strokes.map((st) =>
                st.map((pt) =>
                  pt.length >= 3
                    ? [Number((pt[0] + dx).toFixed(3)), Number((pt[1] + dy).toFixed(3)), pt[2]]
                    : [Number((pt[0] + dx).toFixed(3)), Number((pt[1] + dy).toFixed(3))]
                )
              );
            }
          }
        }
        // 修改盲孔深度小于板厚时自动关闭 through，并清零残留的底面倒角，防止“盲孔 + 反面倒角”脏状态
        if (patch.field === 'depth' && feat.type === 'hole') {
          const newDepth = Number(patch.new_value);
          if (Number.isFinite(newDepth) && newDepth < nextPart.thickness_z - 0.05) {
            updated.through = false;
            updated.bottom_chamfer = 0;
            updated.bottom_fillet = 0;
          }
        }
        if (patch.field === 'through' && feat.type === 'hole' && !patch.new_value) {
          updated.bottom_chamfer = 0;
          updated.bottom_fillet = 0;
        }
        if (patch.field === 'top_fillet' && Number(patch.new_value) > 0) {
          updated.chamfer = 0;
        } else if (patch.field === 'chamfer' && Number(patch.new_value) > 0) {
          updated.top_fillet = 0;
        } else if (patch.field === 'bottom_fillet' && Number(patch.new_value) > 0) {
          updated.bottom_chamfer = 0;
        } else if (patch.field === 'bottom_chamfer' && Number(patch.new_value) > 0) {
          updated.bottom_fillet = 0;
        }
        return updated;
      });
    }
  }

  return nextPart;
}
