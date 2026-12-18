import type { SolidKernelMesh } from '../types/cnc';

/** 多层 dexel 倒扣体检的结论 */
export interface UndercutCheckResult {
  ok: boolean;
  totalColumns: number;
  undercutColumns: number;
  ratioPct: number;
  maxLayers: number;
  multiLayerColumns: number;
  floatingColumns: number;
  message: string;
}

/**
 * 多层 dexel 倒扣体检：
 * 用实体内核的三角网格在 XY 上布采样网格，沿 Z 做竖直射线求交 → 得到每列「实体 z 区间」（dexel 线）。
 * 正常 3 轴可加工件每列只有 1 个区间（从底到顶的单值高度场）；
 * 出现多个区间（同列多层）/ 悬浮（悬空）→ 就是倒扣，3 轴自上而下铣不到。
 */
export function analyzeUndercut(
  mesh: SolidKernelMesh,
  dims: { length_x: number; width_y: number; thickness_z: number },
  samplesPerAxis = 56,
): UndercutCheckResult {
  const pos = mesh.positions ?? [];
  const idx = mesh.indices ?? [];
  const lx = Math.max(1, dims.length_x);
  const ly = Math.max(1, dims.width_y);
  const zBottom = -Math.abs(dims.thickness_z);
  const nBase = Math.max(16, Math.min(100, Math.floor(samplesPerAxis)));
  const nx = Math.max(8, Math.round(nBase * Math.sqrt(lx / Math.max(1e-6, ly))));
  const ny = Math.max(8, Math.round(nBase * Math.sqrt(ly / Math.max(1e-6, lx))));
  const stepX = lx / nx;
  const stepY = ly / ny;
  const triCount = Math.floor(idx.length / 3);

  // 三角形按采样网格分桶（避免每列遍历全部三角形）
  const cellTris: number[][] = Array.from({ length: nx * ny }, () => []);
  for (let t = 0; t < triCount; t++) {
    const ia = idx[t * 3] * 3;
    const ib = idx[t * 3 + 1] * 3;
    const ic = idx[t * 3 + 2] * 3;
    const x1 = pos[ia], y1 = pos[ia + 1];
    const x2 = pos[ib], y2 = pos[ib + 1];
    const x3 = pos[ic], y3 = pos[ic + 1];
    const xmin = Math.min(x1, x2, x3), xmax = Math.max(x1, x2, x3);
    const ymin = Math.min(y1, y2, y3), ymax = Math.max(y1, y2, y3);
    if (xmax < 0 || ymax < 0 || xmin > lx || ymin > ly) continue;
    const ix0 = Math.max(0, Math.floor(xmin / stepX));
    const ix1 = Math.min(nx - 1, Math.floor(Math.min(lx - 1e-9, xmax) / stepX));
    const iy0 = Math.max(0, Math.floor(ymin / stepY));
    const iy1 = Math.min(ny - 1, Math.floor(Math.min(ly - 1e-9, ymax) / stepY));
    for (let iy = iy0; iy <= iy1; iy++) {
      for (let ix = ix0; ix <= ix1; ix++) cellTris[iy * nx + ix].push(t);
    }
  }

  let totalColumns = 0;
  let undercutColumns = 0;
  let multiLayerColumns = 0;
  let floatingColumns = 0;
  let maxLayers = 0;

  for (let iy = 0; iy < ny; iy++) {
    for (let ix = 0; ix < nx; ix++) {
      const cx = (ix + 0.5) * stepX;
      const cy = (iy + 0.5) * stepY;
      const zs: number[] = [];
      for (const t of cellTris[iy * nx + ix]) {
        const ia = idx[t * 3] * 3;
        const ib = idx[t * 3 + 1] * 3;
        const ic = idx[t * 3 + 2] * 3;
        const x1 = pos[ia], y1 = pos[ia + 1], z1 = pos[ia + 2];
        const x2 = pos[ib], y2 = pos[ib + 1], z2 = pos[ib + 2];
        const x3 = pos[ic], y3 = pos[ic + 1], z3 = pos[ic + 2];
        const d1 = (cx - x2) * (y1 - y2) - (x1 - x2) * (cy - y2);
        const d2 = (cx - x3) * (y2 - y3) - (x2 - x3) * (cy - y3);
        const d3 = (cx - x1) * (y3 - y1) - (x3 - x1) * (cy - y1);
        const neg = d1 < 0 || d2 < 0 || d3 < 0;
        const posv = d1 > 0 || d2 > 0 || d3 > 0;
        if (neg && posv) continue;
        const denom = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3);
        if (Math.abs(denom) < 1e-12) continue;
        const a = ((y2 - y3) * (cx - x3) + (x3 - x2) * (cy - y3)) / denom;
        const b = ((y3 - y1) * (cx - x3) + (x1 - x3) * (cy - y3)) / denom;
        zs.push(a * z1 + b * z2 + (1 - a - b) * z3);
      }
      if (zs.length === 0) continue;
      zs.sort((a, b) => a - b);
      const uniq: number[] = [];
      for (const z of zs) if (uniq.length === 0 || z - uniq[uniq.length - 1] > 0.05) uniq.push(z);
      if (uniq.length === 0) continue;
      totalColumns++;
      const layers = Math.max(1, Math.floor((uniq.length + 1) / 2));
      if (layers > maxLayers) maxLayers = layers;
      if (layers > 1) {
        multiLayerColumns++;
        undercutColumns++;
      } else if (uniq[0] > zBottom + 0.3) {
        // 单层但悬空：底面没到最底下 → 上方被遮挡（悬垂）
        floatingColumns++;
        undercutColumns++;
      }
    }
  }

  const ratioPct = totalColumns > 0 ? Number(((undercutColumns / totalColumns) * 100).toFixed(1)) : 0;
  const ok = undercutColumns === 0;
  const message = ok
    ? `✅ 多层 dexel 检查通过：${totalColumns} 列都是单值高度场（每列 1 层），3 轴自上而下可加工`
    : `⚠ 倒扣：${undercutColumns} / ${totalColumns} 列（${ratioPct}%），最高 ${maxLayers} 层（同列多层 ${multiLayerColumns} 列 · 悬空 ${floatingColumns} 列）——3 轴自上而下铣不到这些区域`;

  return { ok, totalColumns, undercutColumns, ratioPct, maxLayers, multiLayerColumns, floatingColumns, message };
}
