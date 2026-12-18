import type { PartModel } from '../types/cnc';

export interface SimReconcileView {
  zTop: Float32Array;
  cols: number;
  rows: number;
  xMin: number;
  yMin: number;
  dx: number;
  dy: number;
  zPunch: number;
}

export interface SimReconcileResult {
  ok: boolean;
  checked: number;
  issues: string[];
  /** 结构化失败信息（供诊断显示：刀路最深 z vs 仿真 zTop） */
  fails: Array<{ featureId: string; name: string; sampleMaxZ: number }>;
  message: string;
}

/**
 * 仿真 100% 完成后「所见即所得」对账：
 * 把模型里的通孔 / 通槽 / 通型腔逐个采样，看仿真高度场是否真的切到 zPunch 以下（打穿）。
 * 只要有一个采样点还高于 zPunch → 说明仿真没打穿，直接报出是哪个特征。
 */
export function reconcileThroughFeatures(
  part: PartModel,
  view: SimReconcileView,
  ox: number,
  oy: number,
): SimReconcileResult {
  const issues: string[] = [];
  const fails: Array<{ featureId: string; name: string; sampleMaxZ: number }> = [];
  let checked = 0;
  const feats = part.features.filter(
    (f) =>
      f.enabled &&
      (f.type === 'hole' || f.type === 'slot' || f.type === 'pocket') &&
      (f.through || (f.depth ?? 0) >= part.thickness_z - 0.15),
  );

  for (const f of feats) {
    const pts: Array<[number, number]> = [];
    if (f.type === 'hole' && f.diameter) {
      const r = f.diameter / 2;
      pts.push([f.x, f.y]);
      for (let k = 0; k < 8; k++) {
        const a = (k / 8) * Math.PI * 2;
        pts.push([f.x + Math.cos(a) * r * 0.55, f.y + Math.sin(a) * r * 0.55]);
      }
    } else if (f.length && f.width) {
      pts.push([f.x, f.y]);
      pts.push(
        [f.x - f.length * 0.25, f.y],
        [f.x + f.length * 0.25, f.y],
        [f.x, f.y - f.width * 0.25],
        [f.x, f.y + f.width * 0.25],
      );
    } else {
      continue;
    }
    checked++;
    let bad = 0;
    let worst = -Infinity;
    for (const [x, y] of pts) {
      const ix = Math.round((x - ox - view.xMin) / view.dx);
      const iy = Math.round((y - oy - view.yMin) / view.dy);
      if (ix < 0 || iy < 0 || ix >= view.cols || iy >= view.rows) continue;
      const z = view.zTop[iy * view.cols + ix];
      if (z > view.zPunch) {
        bad++;
        if (z > worst) worst = z;
      }
    }
    if (bad > 0) {
      issues.push(`${f.name || f.id} 没打穿（${bad}/${pts.length} 采样点，最高 z=${worst.toFixed(2)}）`);
      fails.push({ featureId: f.id, name: f.name || f.id, sampleMaxZ: worst });
    }
  }

  const ok = issues.length === 0;
  const message = ok
    ? `✅ 仿真对账通过：${checked} 个通孔/通槽都已打穿，与 3D 模型一致`
    : `⚠ 仿真对账：${issues.join('；')}`;
  return { ok, checked, issues, fails, message };
}
