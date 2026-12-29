import * as THREE from 'three';
import type { PartModel, ToolItem, ToolpathSegment } from '../types/cnc';
import { circlePolygonPoints } from './arcSampling';

export interface OriginOffset {
  ox: number;
  oy: number;
}

export interface DeviationAuditResult {
  passRatePct: number;
  undercutCount: number;
  overcutCount: number;
  maxOvercutMm: number;
  maxUndercutMm: number;
}

/**
 * 高清平滑 3 轴 CNC 实时材料去除引擎（连续顶点高度场 + 脏矩形局部分帧法线更新）：
 * - 分辨率 ~0.45mm（约 38,000 顶点），彻底消除低分辨率方块锯齿（“狗啃”感），圆孔与圆角边缘顺滑圆润；
 * - 支持段内连续推进 syncToCursor(segments, segIdx, frac)：严格做到「刀走到哪里，金属就正好切到哪里」，绝不提前整排消失；
 * - 增量脏矩形更新每帧耗时 < 0.2ms，60 FPS 丝滑无卡顿，同时同步收矮外侧壁与镂空通孔。
 */
function pointInPolygon2D(px: number, py: number, pts: number[][]): boolean {
  let inside = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const xi = pts[i][0], yi = pts[i][1];
    const xj = pts[j][0], yj = pts[j][1];
    const intersect = (yi > py) !== (yj > py) && px < ((xj - xi) * (py - yi)) / ((yj - yi) || 1e-12) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

export class StockSimulator {
  readonly cols: number; // 顶点数 X = nx + 1
  readonly rows: number; // 顶点数 Y = ny + 1
  readonly nx: number;   // 格子数 X
  readonly ny: number;   // 格子数 Y
  readonly xMin: number;
  readonly yMin: number;
  readonly dx: number;
  readonly dy: number;
  readonly zInit: number;
  readonly zBottom: number;
  readonly zPunch: number;
  readonly materialId: string;
  private readonly offset: OriginOffset;

  private readonly present: Uint8Array;
  private readonly zTop: Float32Array;
  private readonly state: Uint8Array; // 0=未切毛坯, 1=铣削亮面, 2=孔壁/孔底, 3=雕刻凹槽

  private readonly geometry: THREE.BufferGeometry;
  private readonly posArr: Float32Array;
  private readonly normArr: Float32Array;
  private readonly colArr: Float32Array;
  private readonly idxArr: Uint32Array;
  private readonly topVertCount: number;
  private readonly skirtStartVert: number;
  private readonly skirtQuadCount: number;
  private readonly topIndexCount: number;
  // 矩形毛坯的可打穿底面网格（和顶面同分辨率）：通孔打穿后底面也必须露出孔洞
  private readonly botIndexStart: number;
  private readonly botVertStart: number;
  private readonly skirtBoundary: Array<{ idxA: number; idxB: number; nxv: number; nzv: number }>;

  private curSegIdx = 0;
  private curFrac = 0;
  public rapidCrashCount = 0;
  public lastRapidCrash: { x: number; y: number; z: number; stockZ: number; opId: string } | null = null;
  private dirtyX0 = 0;
  private dirtyX1 = -1;
  private dirtyY0 = 0;
  private dirtyY1 = -1;
  private punchDirty = false;

  // 拖动进度条回退/大跳：按刀路段存 zTop/state 快照，回退时从最近快照恢复再补切，
  // 不再每次往回拖都从第 0 段重新模拟（原来 100%→90% 要 150ms+，拖动卡手）。
  private checkpoints = new Map<number, { zTop: Float32Array; state: Uint8Array }>();
  private checkpointStride = 0;

  constructor(part: PartModel, offset: OriginOffset) {
    this.materialId = part.material_id;
    this.offset = offset;
    const sx = Math.max(20, part.stock_x);
    const sy = Math.max(20, part.stock_y);
    const aspect = sx / sy;

    // 超清连续高度场：~180,000 网格单元（100×80mm 零件步距仅 ~0.20mm，配合子像素边缘抗锯齿彻底消除马赛克感）
    const targetCells = 180000;
    const ny = Math.max(160, Math.min(380, Math.round(Math.sqrt(targetCells / Math.max(0.35, Math.min(3.0, aspect))))));
    const nx = Math.max(160, Math.min(480, Math.round(ny * aspect)));

    this.nx = nx;
    this.ny = ny;
    this.cols = nx + 1;
    this.rows = ny + 1;
    this.dx = sx / nx;
    this.dy = sy / ny;

    const cx = part.length_x / 2 - offset.ox;
    const cy = part.width_y / 2 - offset.oy;
    this.xMin = cx - sx / 2;
    this.yMin = cy - sy / 2;

    this.zInit = part.stock_top_allowance;
    this.zBottom = Math.min(-part.thickness_z, part.stock_top_allowance - part.stock_z);
    this.zPunch = -part.thickness_z + 0.12;

    const vTotal = this.cols * this.rows;
    this.topVertCount = vTotal;
    this.present = new Uint8Array(vTotal);
    this.zTop = new Float32Array(vTotal);
    this.state = new Uint8Array(vTotal);

    // 按毛坯真实外形初始化存在掩码
    const shape = part.stock_shape ?? 'rectangular';
    const rad = (part.stock_diameter || Math.max(sx, sy)) / 2;
    const halfX = sx / 2;
    const halfY = sy / 2;
    const cut = Math.min(halfX, halfY) * (shape === 'l_shaped' ? 0.45 : 0.25);

    for (let iy = 0; iy < this.rows; iy++) {
      const ly = iy * this.dy - halfY;
      for (let ix = 0; ix < this.cols; ix++) {
        const lx = ix * this.dx - halfX;
        const idx = iy * this.cols + ix;
        let inside = true;
        if (shape === 'cylindrical') {
          inside = lx * lx + ly * ly <= (rad + this.dx * 0.35) ** 2;
        } else if (shape === 'l_shaped') {
          inside = !(lx > halfX - cut && ly > halfY - cut);
        } else if (shape === 'irregular_cast') {
          const cutTR = lx + ly > halfX + halfY - cut;
          const cutTL = -lx + ly > halfX + halfY - cut * 0.4;
          inside = !cutTR && !cutTL;
        }
        this.present[idx] = inside ? 1 : 0;
        this.zTop[idx] = this.zInit;
        this.state[idx] = 0;
      }
    }

    // 收集外轮廓封边裙墙（让毛坯四周完全实体封闭，且顶部随飞面实时变矮）
    const boundary: Array<{ idxA: number; idxB: number; nxv: number; nzv: number }> = [];
    const quadAlive = (ix: number, iy: number): boolean => {
      if (ix < 0 || ix >= nx || iy < 0 || iy >= ny) return false;
      const i00 = iy * this.cols + ix;
      return (
        this.present[i00] === 1 &&
        this.present[i00 + 1] === 1 &&
        this.present[i00 + this.cols] === 1 &&
        this.present[i00 + this.cols + 1] === 1
      );
    };

    for (let iy = 0; iy < ny; iy++) {
      for (let ix = 0; ix < nx; ix++) {
        if (!quadAlive(ix, iy)) continue;
        const i00 = iy * this.cols + ix;
        const i10 = i00 + 1;
        const i01 = i00 + this.cols;
        const i11 = i01 + 1;
        if (!quadAlive(ix, iy - 1)) boundary.push({ idxA: i00, idxB: i10, nxv: 0, nzv: 1 });
        if (!quadAlive(ix, iy + 1)) boundary.push({ idxA: i11, idxB: i01, nxv: 0, nzv: -1 });
        if (!quadAlive(ix - 1, iy)) boundary.push({ idxA: i01, idxB: i00, nxv: -1, nzv: 0 });
        if (!quadAlive(ix + 1, iy)) boundary.push({ idxA: i10, idxB: i11, nxv: 1, nzv: 0 });
      }
    }
    this.skirtBoundary = boundary;
    this.skirtQuadCount = boundary.length;
    this.skirtStartVert = vTotal;

    // 非矩形毛坯同样封底（圆形/L形/异形）：否则从底部看是镂空的
    let extraBottomPts: Array<[number, number]> = [];
    let extraBottomFaces: number[][] = [];
    if (shape !== 'rectangular') {
      const ccx = this.xMin + sx / 2;
      const ccz = -(this.yMin + sy / 2);
      if (shape === 'cylindrical') {
        const rad = (part.stock_diameter || Math.max(sx, sy)) / 2;
        extraBottomPts.push([ccx, ccz]);
        // 圆形毛坯封底也按弦高 ≤0.01mm 自适应（旧 64 点 → 大直径底边有可见折线）
        const rimPts = circlePolygonPoints(0, 0, rad);
        for (const [px, pz] of rimPts) extraBottomPts.push([ccx + px, ccz + pz]);
        const rimN = rimPts.length;
        for (let i = 1; i <= rimN; i++) extraBottomFaces.push([0, i === rimN ? 1 : i + 1, i]);
      } else {
        const hx = sx / 2;
        const hy = sy / 2;
        const cut = Math.min(hx, hy) * (shape === 'l_shaped' ? 0.45 : 0.25);
        const poly: Array<[number, number]> =
          shape === 'l_shaped'
            ? [[-hx, -hy], [hx, -hy], [hx, hy - cut], [hx - cut, hy - cut], [hx - cut, hy], [-hx, hy]]
            : [[-hx, -hy], [hx, -hy], [hx, hy - cut], [hx - cut, hy], [-hx + 0.4 * cut, hy], [-hx, hy - 0.4 * cut]];
        extraBottomPts = poly.map(([u, v]) => [ccx + u, ccz - v] as [number, number]);
        extraBottomFaces = THREE.ShapeUtils.triangulateShape(
          extraBottomPts.map(([x, z]) => new THREE.Vector2(x, z)),
          [],
        );
      }
    }

    // 预分配统一 Indexed BufferGeometry：顶面连续网格 + 四周外侧裙墙 + 底部封底
    const bottomGridCount = shape === 'rectangular' ? vTotal : 0;
    const totalVerts = vTotal + this.skirtQuadCount * 4 + bottomGridCount + 4 + extraBottomPts.length;
    const topQuads = nx * ny;
    this.topIndexCount = topQuads * 6;
    const bottomGridIndexCount = shape === 'rectangular' ? this.topIndexCount : 0;
    const totalIndices = this.topIndexCount + this.skirtQuadCount * 6 + bottomGridIndexCount + 6 + extraBottomFaces.length * 3;
    this.botVertStart = vTotal + this.skirtQuadCount * 4;
    this.botIndexStart = this.topIndexCount + this.skirtQuadCount * 6;

    this.posArr = new Float32Array(totalVerts * 3);
    this.normArr = new Float32Array(totalVerts * 3);
    this.colArr = new Float32Array(totalVerts * 3);
    this.idxArr = new Uint32Array(totalIndices);

    // 1. 初始化顶面顶点坐标与法线
    const palette = this.getColors();
    const [r0, g0, b0] = palette[0];
    for (let iy = 0; iy < this.rows; iy++) {
      const tz = -(this.yMin + iy * this.dy);
      for (let ix = 0; ix < this.cols; ix++) {
        const idx = iy * this.cols + ix;
        const o = idx * 3;
        this.posArr[o] = this.xMin + ix * this.dx;
        this.posArr[o + 1] = this.zInit;
        this.posArr[o + 2] = tz;
        this.normArr[o] = 0;
        this.normArr[o + 1] = 1;
        this.normArr[o + 2] = 0;
        this.colArr[o] = r0;
        this.colArr[o + 1] = g0;
        this.colArr[o + 2] = b0;
      }
    }

    // 2. 初始化四周外侧裙墙顶点与索引
    let io = this.topIndexCount;
    for (let s = 0; s < this.skirtQuadCount; s++) {
      const { nxv, nzv } = boundary[s];
      const vb = this.skirtStartVert + s * 4;
      for (let k = 0; k < 4; k++) {
        const o = (vb + k) * 3;
        this.normArr[o] = nxv;
        this.normArr[o + 1] = 0;
        this.normArr[o + 2] = nzv;
        this.colArr[o] = r0 * 0.9;
        this.colArr[o + 1] = g0 * 0.9;
        this.colArr[o + 2] = b0 * 0.9;
      }
      this.idxArr[io++] = vb;
      this.idxArr[io++] = vb + 1;
      this.idxArr[io++] = vb + 2;
      this.idxArr[io++] = vb;
      this.idxArr[io++] = vb + 2;
      this.idxArr[io++] = vb + 3;
    }

    // 3. 底面：矩形毛坯用「跟顶面同分辨率」的底面网格（通孔/通槽打穿后底面也露出孔洞）
    //    之前是一整块 2 个三角形的底面封板，永远不会被打穿 → 从底部看通孔是封死的（用户说的「没铣透」）
    const botV = this.botVertStart;
    if (shape === 'rectangular') {
      for (let iy = 0; iy < this.rows; iy++) {
        for (let ix = 0; ix < this.cols; ix++) {
          const i = iy * this.cols + ix;
          const o = (botV + i) * 3;
          this.posArr[o] = this.xMin + ix * this.dx;
          this.posArr[o + 1] = this.zBottom;
          this.posArr[o + 2] = -(this.yMin + iy * this.dy);
          this.normArr[o] = 0;
          this.normArr[o + 1] = -1;
          this.normArr[o + 2] = 0;
          this.colArr[o] = r0 * 0.8;
          this.colArr[o + 1] = g0 * 0.8;
          this.colArr[o + 2] = b0 * 0.8;
        }
      }
      // 底面索引由 rebuildTopIndices → writeBottomQuadIndices 写入（与顶面的 punched 掩码一致）
    } else if (extraBottomPts.length > 0) {
      const ebV = this.skirtStartVert + this.skirtQuadCount * 4 + 4;
      for (let k = 0; k < extraBottomPts.length; k++) {
        const o = (ebV + k) * 3;
        this.posArr[o] = extraBottomPts[k][0];
        this.posArr[o + 1] = this.zBottom;
        this.posArr[o + 2] = extraBottomPts[k][1];
        this.normArr[o] = 0;
        this.normArr[o + 1] = -1;
        this.normArr[o + 2] = 0;
        this.colArr[o] = r0 * 0.8;
        this.colArr[o + 1] = g0 * 0.8;
        this.colArr[o + 2] = b0 * 0.8;
      }
      for (const f of extraBottomFaces) {
        this.idxArr[io++] = ebV + f[0];
        this.idxArr[io++] = ebV + f[1];
        this.idxArr[io++] = ebV + f[2];
      }
    }

    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(this.posArr, 3));
    geo.setAttribute('normal', new THREE.BufferAttribute(this.normArr, 3));
    geo.setAttribute('color', new THREE.BufferAttribute(this.colArr, 3));
    geo.setIndex(new THREE.BufferAttribute(this.idxArr, 1));
    this.geometry = geo;

    this.rebuildTopIndices();
    this.updateSkirtPositions();
    this.geometry.computeBoundingSphere();
  }

  getGeometry(): THREE.BufferGeometry {
    return this.geometry;
  }

  dispose(): void {
    this.geometry.dispose();
  }

  /**
   * 仿真过切 / 残留余量热力对比体检：
   * - enabled=true：将每个顶点实际切削高度 zTop 与理想成品目标高度逐点比对，
   *   公差内(|Δz|<=0.25mm)染翠绿、残留漏切(>0.25mm)染橙黄、过切(<-0.35mm)染警报红；
   * - enabled=false：恢复正常真实金属/绿色切削着色。
   */
  applyDeviationHeatmap(part: PartModel, enabled: boolean): DeviationAuditResult {
    if (!enabled) {
      this.dirtyX0 = 0;
      this.dirtyX1 = this.cols - 1;
      this.dirtyY0 = 0;
      this.dirtyY1 = this.rows - 1;
      this.flushDirtyRegion();
      this.dirtyX0 = 0;
      this.dirtyX1 = -1;
      this.dirtyY0 = 0;
      this.dirtyY1 = -1;
      return { passRatePct: 100, undercutCount: 0, overcutCount: 0, maxOvercutMm: 0, maxUndercutMm: 0 };
    }

    const ox = this.offset.ox;
    const oy = this.offset.oy;
    const lx = part.length_x;
    const ly = part.width_y;
    const lz = part.thickness_z;
    const holes = part.features.filter((f) => f.enabled && f.type === 'hole' && f.diameter);
    const pockets = part.features.filter(
      (f) => f.enabled && (f.type === 'pocket' || f.type === 'slot') && ((f.length && f.width) || (f.polygon_points && f.polygon_points.length >= 3)),
    );
    const bosses = part.features.filter(
      (f) => f.enabled && f.type === 'boss' && f.depth > 0,
    );

    let totalInPart = 0;
    let passCount = 0;
    let undercutCount = 0;
    let overcutCount = 0;
    let maxOvercutMm = 0;
    let maxUndercutMm = 0;

    for (let iy = 0; iy < this.rows; iy++) {
      const wy = this.yMin + iy * this.dy;
      const py = wy + oy; // 零件本地 Y (0..ly)
      const rowOff = iy * this.cols;
      for (let ix = 0; ix < this.cols; ix++) {
        const idx = rowOff + ix;
        if (this.present[idx] === 0) continue;
        const wx = this.xMin + ix * this.dx;
        const px = wx + ox; // 零件本地 X (0..lx)
        const o = idx * 3;

        // 零件外侧的余料区用浅灰表示
        if (px < 0.3 || px > lx - 0.3 || py < 0.3 || py > ly - 0.3) {
          this.colArr[o] = 0.72;
          this.colArr[o + 1] = 0.76;
          this.colArr[o + 2] = 0.82;
          continue;
        }

        let zTarget = 0;
        let inThrough = false;
        for (const bs of bosses) {
          let inBoss = false;
          if (bs.polygon_points && bs.polygon_points.length >= 3) {
            inBoss = pointInPolygon2D(px, py, bs.polygon_points);
          } else if (bs.diameter && (!bs.length || !bs.width)) {
            const br = Math.max(0.2, bs.diameter / 2 - 0.25);
            inBoss = (px - bs.x) * (px - bs.x) + (py - bs.y) * (py - bs.y) <= br * br;
          } else if (bs.length && bs.width) {
            const bhw = bs.length / 2 - 0.25;
            const bhh = bs.width / 2 - 0.25;
            inBoss = bhw > 0 && bhh > 0 && Math.abs(px - bs.x) <= bhw && Math.abs(py - bs.y) <= bhh;
          }
          if (inBoss) {
            zTarget = Math.max(zTarget, bs.depth);
          }
        }
        for (const h of holes) {
          const r = (h.diameter || 0) / 2 - 0.35;
          if (r > 0.2 && (px - h.x) * (px - h.x) + (py - h.y) * (py - h.y) <= r * r) {
            if (h.through || h.depth >= lz - 0.15) {
              zTarget = Math.min(zTarget, -lz);
              inThrough = true;
            } else {
              zTarget = Math.min(zTarget, -h.depth);
            }
          }
        }
        for (const pk of pockets) {
          if (pk.polygon_points && pk.polygon_points.length >= 3) {
            if (pointInPolygon2D(px, py, pk.polygon_points)) {
              zTarget = Math.min(zTarget, -pk.depth);
            }
          } else {
            const hw = (pk.length || 0) / 2 - 0.35;
            const hh = (pk.width || 0) / 2 - 0.35;
            if (hw > 0 && hh > 0 && Math.abs(px - pk.x) <= hw && Math.abs(py - pk.y) <= hh) {
              zTarget = Math.min(zTarget, -pk.depth);
            }
          }
        }

        totalInPart++;
        const actualZ = this.zTop[idx];
        const delta = actualZ - zTarget;

        if (inThrough && actualZ <= this.zPunch) {
          passCount++;
          this.colArr[o] = 0.14;
          this.colArr[o + 1] = 0.78;
          this.colArr[o + 2] = 0.45;
        } else if (delta > 0.28) {
          // 残留未切到位（橙黄色）
          undercutCount++;
          if (delta > maxUndercutMm) maxUndercutMm = delta;
          this.colArr[o] = 0.96;
          this.colArr[o + 1] = 0.6;
          this.colArr[o + 2] = 0.12;
        } else if (delta < -0.38) {
          // 过切（警报红）
          overcutCount++;
          if (-delta > maxOvercutMm) maxOvercutMm = -delta;
          this.colArr[o] = 0.92;
          this.colArr[o + 1] = 0.18;
          this.colArr[o + 2] = 0.22;
        } else {
          // 公差内合格（翡翠绿）
          passCount++;
          this.colArr[o] = 0.15;
          this.colArr[o + 1] = 0.78;
          this.colArr[o + 2] = 0.46;
        }
      }
    }

    (this.geometry.getAttribute('color') as THREE.BufferAttribute).needsUpdate = true;
    const passRatePct = totalInPart > 0 ? Number(((passCount / totalInPart) * 100).toFixed(1)) : 100;
    return {
      passRatePct,
      undercutCount,
      overcutCount,
      maxOvercutMm: Number(maxOvercutMm.toFixed(2)),
      maxUndercutMm: Number(maxUndercutMm.toFixed(2)),
    };
  }

  reset(): void {
    this.zTop.fill(this.zInit);
    this.state.fill(0);
    this.curSegIdx = 0;
    this.curFrac = 0;
    this.rapidCrashCount = 0;
    this.lastRapidCrash = null;
    // 刀路变了 / 重算刀路后 reset()：旧刀路的 checkpoints 必须清掉！
    // 否则大跳进度时会 restore 上一版刀路的 zTop 快照 → 仿真还是旧结果（例如改完刀具/板厚仍然「没打穿」）
    this.checkpoints.clear();
    this.checkpointStride = 0;

    const palette = this.getColors();
    const [r0, g0, b0] = palette[0];
    for (let i = 0; i < this.topVertCount; i++) {
      const o = i * 3;
      this.posArr[o + 1] = this.zInit;
      this.normArr[o] = 0;
      this.normArr[o + 1] = 1;
      this.normArr[o + 2] = 0;
      this.colArr[o] = r0;
      this.colArr[o + 1] = g0;
      this.colArr[o + 2] = b0;
    }
    this.rebuildTopIndices();
    this.updateSkirtPositions();
    (this.geometry.getAttribute('position') as THREE.BufferAttribute).needsUpdate = true;
    (this.geometry.getAttribute('normal') as THREE.BufferAttribute).needsUpdate = true;
    (this.geometry.getAttribute('color') as THREE.BufferAttribute).needsUpdate = true;
    if (this.geometry.index) this.geometry.index.needsUpdate = true;
  }

  private captureCheckpoint(idx: number): void {
    if (this.checkpoints.has(idx)) return;
    this.checkpoints.set(idx, { zTop: this.zTop.slice(), state: this.state.slice() });
  }

  private bestCheckpointAtOrBefore(targetIdx: number): number | null {
    let best: number | null = null;
    for (const k of this.checkpoints.keys()) {
      if (k <= targetIdx && (best === null || k > best)) best = k;
    }
    return best;
  }

  private restoreCheckpoint(idx: number): void {
    const cp = this.checkpoints.get(idx);
    if (!cp) return;
    this.zTop.set(cp.zTop);
    this.state.set(cp.state);
    this.curSegIdx = idx;
    this.curFrac = 0;
    // 全量重算派生数据（位置、法线、颜色、索引、裙墙）
    this.dirtyX0 = 0;
    this.dirtyX1 = this.cols - 1;
    this.dirtyY0 = 0;
    this.dirtyY1 = this.rows - 1;
    this.punchDirty = true;
    this.flushDirtyRegion();
  }

  /**
   * 精确推进到第 segIdx 条刀路的段内比例 frac ∈ [0, 1]：
   * 真正做到「刀走到哪里，金属就正好切到哪里」，绝不提前把整排材料切掉！
   */
  /**
   * 仿真 3D 刀体碰撞查询：以 (x, y) 为圆心、半径 [rIn, rOut] 的圆环范围内，
   * 返回现存毛坯的最高顶面 Z（没有毛坯时返回 -Infinity）。
   */
  maxTopAround(x: number, y: number, rIn: number, rOut: number): number {
    const ix0 = Math.max(0, Math.floor((x - rOut - this.xMin) / this.dx));
    const ix1 = Math.min(this.cols - 1, Math.ceil((x + rOut - this.xMin) / this.dx));
    const iy0 = Math.max(0, Math.floor((y - rOut - this.yMin) / this.dy));
    const iy1 = Math.min(this.rows - 1, Math.ceil((y + rOut - this.yMin) / this.dy));
    let best = -Infinity;
    for (let iy = iy0; iy <= iy1; iy++) {
      const py = this.yMin + iy * this.dy;
      for (let ix = ix0; ix <= ix1; ix++) {
        const idx = iy * this.cols + ix;
        if (this.present[idx] === 0) continue;
        const px = this.xMin + ix * this.dx;
        const d = Math.hypot(px - x, py - y);
        if (d < rIn || d > rOut) continue;
        if (this.zTop[idx] > best) best = this.zTop[idx];
      }
    }
    return best;
  }

  syncToCursor(
    segments: ToolpathSegment[],
    segIdx: number,
    frac: number,
    toolByNumber: Map<number, ToolItem>,
  ): void {
    if (segments.length === 0) return;
    const targetIdx = Math.max(0, Math.min(segments.length - 1, segIdx));
    const targetFrac = Math.max(0, Math.min(1, frac));

    if (targetIdx === 0 && targetFrac <= 1e-4) {
      if (this.curSegIdx !== 0 || this.curFrac > 1e-4) {
        this.reset();
      }
      return;
    }

    if (this.checkpointStride === 0) {
      // 全程最多约 12 个快照（每个 0.9MB），足够把回退补切的工作量压到 1/12 以内
      this.checkpointStride = Math.max(200, Math.ceil(segments.length / 12));
    }

    const movingBackward =
      targetIdx < this.curSegIdx ||
      (targetIdx === this.curSegIdx && targetFrac < this.curFrac - 1e-4);

    if (movingBackward) {
      const cp = this.bestCheckpointAtOrBefore(targetIdx);
      if (cp !== null) this.restoreCheckpoint(cp);
      else this.reset();
    } else if (targetIdx - this.curSegIdx > this.checkpointStride) {
      // 向前大跳（点滑块）时也先跳到最近快照，省掉整段补切
      const cp = this.bestCheckpointAtOrBefore(targetIdx);
      if (cp !== null && cp > this.curSegIdx + 1) this.restoreCheckpoint(cp);
    }

    // 重置本帧脏矩形
    this.dirtyX0 = this.cols;
    this.dirtyX1 = -1;
    this.dirtyY0 = this.rows;
    this.dirtyY1 = -1;
    this.punchDirty = false;

    if (targetIdx === this.curSegIdx) {
      if (targetFrac > this.curFrac + 1e-5) {
        const seg = segments[targetIdx];
        if (seg.kind !== 'rapid') {
          this.carveSegmentSlice(seg, this.curFrac, targetFrac, toolByNumber.get(seg.tool_number) ?? null);
        } else {
          this.checkRapidInterference(seg, this.curFrac, targetFrac);
        }
      }
    } else {
      // 1. 补切完 curSegIdx 的剩余部分 (curFrac -> 1)
      const firstSeg = segments[this.curSegIdx];
      if (firstSeg && this.curFrac < 1 - 1e-5) {
        if (firstSeg.kind !== 'rapid') {
          this.carveSegmentSlice(firstSeg, this.curFrac, 1.0, toolByNumber.get(firstSeg.tool_number) ?? null);
        } else {
          this.checkRapidInterference(firstSeg, this.curFrac, 1.0);
        }
      }
      // 2. 完整切削中间跨过的整段
      for (let i = this.curSegIdx + 1; i < targetIdx; i++) {
        const seg = segments[i];
        if (seg.kind !== 'rapid') {
          this.carveSegmentSlice(seg, 0.0, 1.0, toolByNumber.get(seg.tool_number) ?? null);
        } else {
          this.checkRapidInterference(seg, 0.0, 1.0);
        }
        if ((i + 1) % this.checkpointStride === 0) this.captureCheckpoint(i + 1);
      }
      // 3. 仅切削当前段 targetIdx 从 0 -> targetFrac 的实时部分！
      const lastSeg = segments[targetIdx];
      if (lastSeg && targetFrac > 1e-5) {
        if (lastSeg.kind !== 'rapid') {
          this.carveSegmentSlice(lastSeg, 0.0, targetFrac, toolByNumber.get(lastSeg.tool_number) ?? null);
        } else {
          this.checkRapidInterference(lastSeg, 0.0, targetFrac);
        }
      }
    }

    this.curSegIdx = targetIdx;
    this.curFrac = targetFrac;
    if (targetFrac <= 1e-5 && targetIdx % this.checkpointStride === 0) this.captureCheckpoint(targetIdx);

    // 仅刷新脏矩形内的顶点坐标、法线和着色（每帧 < 0.2ms！）
    if (this.dirtyX1 >= this.dirtyX0 && this.dirtyY1 >= this.dirtyY0) {
      this.flushDirtyRegion();
    }
  }

  /** 轻量检测低空快速移动（G00）是否穿过未切除的毛坯实体。 */
  private checkRapidInterference(seg: ToolpathSegment, fStart: number, fEnd: number): void {
    const zMinSeg = Math.min(seg.z1, seg.z2);
    if (zMinSeg >= this.zInit - 0.15) return;
    const horiz = Math.hypot(seg.x2 - seg.x1, seg.y2 - seg.y1);
    const steps = horiz > 0.5 ? 5 : 2;
    for (let s = 1; s <= steps; s++) {
      const f = fStart + ((fEnd - fStart) * s) / steps;
      const wx = seg.x1 + (seg.x2 - seg.x1) * f;
      const wy = seg.y1 + (seg.y2 - seg.y1) * f;
      const wz = seg.z1 + (seg.z2 - seg.z1) * f;
      if (wz >= this.zInit - 0.15) continue;
      const ix = Math.round((wx - this.xMin) / this.dx);
      const iy = Math.round((wy - this.yMin) / this.dy);
      if (ix < 0 || ix >= this.cols || iy < 0 || iy >= this.rows) continue;
      const idx = iy * this.cols + ix;
      if (this.present[idx] === 0) continue;
      const stockZ = this.zTop[idx];
      if (wz < stockZ - 0.35) {
        this.rapidCrashCount++;
        this.lastRapidCrash = {
          x: Number(wx.toFixed(2)),
          y: Number(wy.toFixed(2)),
          z: Number(wz.toFixed(2)),
          stockZ: Number(stockZ.toFixed(2)),
          opId: seg.op_id,
        };
        return;
      }
    }
  }

  private carveSegmentSlice(
    seg: ToolpathSegment,
    fStart: number,
    fEnd: number,
    tool: ToolItem | null,
  ): void {
    const toolType = tool?.type ?? 'end_mill';
    const rawD = tool?.diameter ?? 6.0;
    let effRadius = Math.max(0.5, rawD / 2);
    const vAngle = tool?.v_angle_deg ?? (toolType === 'chamfer_mill' ? 90 : 60);
    const halfVRad = ((vAngle / 2) * Math.PI) / 180;
    const tipR = Math.max(0.15, (tool?.tip_diameter ?? 0.2) / 2);

    if (toolType === 'v_bit' || seg.kind === 'engrave') {
      const cutDepthEst = Math.max(0.15, Math.abs(Math.min(seg.z1, seg.z2)));
      // 按 60°/90° V 刀真实几何槽宽计算半径，避免小字汉字（如「鲨鲨」）仿真刻痕过粗糊成一团
      effRadius = Math.min(rawD / 2, Math.max(0.22, tipR + cutDepthEst * Math.tan(halfVRad)));
    }

    const cutState: number =
      seg.kind === 'engrave' || toolType === 'v_bit'
        ? 3
        : seg.pass_role === 'finish' || seg.pass_role === 'spring' || seg.pass_role === 'corner'
          ? 4
          : seg.kind === 'plunge' || seg.kind === 'helix' || toolType === 'drill'
            ? 2
            : 1;

    if ((seg.kind === 'arc_cw' || seg.kind === 'arc_ccw') && seg.i != null && seg.j != null) {
      const cx = seg.x1 + seg.i;
      const cy = seg.y1 + seg.j;
      const rad = Math.hypot(seg.i, seg.j);
      const startA = Math.atan2(seg.y1 - cy, seg.x1 - cx);
      const endA = Math.atan2(seg.y2 - cy, seg.x2 - cx);
      let sweep = endA - startA;
      if (seg.kind === 'arc_ccw') {
        if (sweep <= 0.0001) sweep += Math.PI * 2;
      } else {
        if (sweep >= -0.0001) sweep -= Math.PI * 2;
      }
      const sliceSweep = sweep * (fEnd - fStart);
      const steps = Math.max(4, Math.min(72, Math.ceil(Math.abs(sliceSweep) * 20)));
      let px = cx + rad * Math.cos(startA + sweep * fStart);
      let py = cy + rad * Math.sin(startA + sweep * fStart);
      let pz = seg.z1 + (seg.z2 - seg.z1) * fStart;
      for (let k = 1; k <= steps; k++) {
        const f = fStart + (fEnd - fStart) * (k / steps);
        const a = startA + sweep * f;
        const nx = cx + rad * Math.cos(a);
        const ny = cy + rad * Math.sin(a);
        const nz = seg.z1 + (seg.z2 - seg.z1) * f;
        this.carveChord(px, py, pz, nx, ny, nz, effRadius, toolType, halfVRad, tipR, cutState);
        px = nx;
        py = ny;
        pz = nz;
      }
      return;
    }

    const x1 = seg.x1 + (seg.x2 - seg.x1) * fStart;
    const y1 = seg.y1 + (seg.y2 - seg.y1) * fStart;
    const z1 = seg.z1 + (seg.z2 - seg.z1) * fStart;
    const x2 = seg.x1 + (seg.x2 - seg.x1) * fEnd;
    const y2 = seg.y1 + (seg.y2 - seg.y1) * fEnd;
    const z2 = seg.z1 + (seg.z2 - seg.z1) * fEnd;
    this.carveChord(x1, y1, z1, x2, y2, z2, effRadius, toolType, halfVRad, tipR, cutState);
  }

  private carveChord(
    x1: number,
    y1: number,
    z1: number,
    x2: number,
    y2: number,
    z2: number,
    radius: number,
    toolType: string,
    halfVRad: number,
    tipR: number,
    cutState: number,
  ): void {
    if (Math.min(z1, z2) > this.zInit + 0.05) return;

    const minX = Math.min(x1, x2) - radius - this.dx;
    const maxX = Math.max(x1, x2) + radius + this.dx;
    const minY = Math.min(y1, y2) - radius - this.dy;
    const maxY = Math.max(y1, y2) + radius + this.dy;

    const ix0 = Math.max(0, Math.floor((minX - this.xMin) / this.dx));
    const ix1 = Math.min(this.cols - 1, Math.ceil((maxX - this.xMin) / this.dx));
    const iy0 = Math.max(0, Math.floor((minY - this.yMin) / this.dy));
    const iy1 = Math.min(this.rows - 1, Math.ceil((maxY - this.yMin) / this.dy));

    if (ix0 > ix1 || iy0 > iy1) return;

    const vx = x2 - x1;
    const vy = y2 - y1;
    const len2 = vx * vx + vy * vy;
    const r2 = radius * radius;
    const aaRim =
      toolType === 'end_mill' || toolType === 'face_mill'
        ? Math.min(radius * 0.35, Math.max(this.dx, this.dy) * 1.15)
        : 0;
    const rOuter = radius + aaRim;
    const rOuter2 = rOuter * rOuter;
    const tanDrill = Math.tan((59 * Math.PI) / 180);
    const tanV = Math.max(0.15, Math.tan(halfVRad));
    const floorLimit = this.zBottom - 0.25;
    let touched = false;

    for (let iy = iy0; iy <= iy1; iy++) {
      const gy = this.yMin + iy * this.dy;
      const rowOffset = iy * this.cols;
      for (let ix = ix0; ix <= ix1; ix++) {
        const idx = rowOffset + ix;
        if (this.present[idx] === 0) continue;

        const gx = this.xMin + ix * this.dx;
        let t = 0;
        if (len2 > 1e-8) {
          t = ((gx - x1) * vx + (gy - y1) * vy) / len2;
          if (t < 0) t = 0;
          else if (t > 1) t = 1;
        }
        const px = x1 + vx * t;
        const py = y1 + vy * t;
        const dist2 = (gx - px) * (gx - px) + (gy - py) * (gy - py);
        if (dist2 > rOuter2) continue;

        // 垂直下刀（plunge）vx=vy=0 → len2=0 时 t 恒为 0，旧代码 zt=z1 只按「下刀起点」切，永远切不到这一刀的下端！
        // 垂直段要取较深的那个 z（min(z1,z2)）才对。
        const zt = len2 > 1e-8 ? z1 + (z2 - z1) * t : Math.min(z1, z2);
        let dz = 0;
        if (toolType === 'drill' || toolType === 'center_drill') {
          if (dist2 > r2) continue;
          dz = Math.sqrt(dist2) / tanDrill;
        } else if (toolType === 'v_bit' || toolType === 'chamfer_mill') {
          if (dist2 > r2) continue;
          dz = Math.max(0, Math.sqrt(dist2) - tipR) / tanV;
        } else if (toolType === 'ball_mill') {
          if (dist2 > r2) continue;
          dz = radius - Math.sqrt(Math.max(0, r2 - dist2));
        }

        const prevZ = this.zTop[idx];
        let cutZ = zt + dz;
        // 0.65 网格宽子像素抗锯齿平滑过渡：消除斜向/圆弧槽壁上的阶梯马赛克锯齿
        if (aaRim > 0 && dist2 > r2) {
          const dist = Math.sqrt(dist2);
          const u = Math.min(1, Math.max(0, (dist - radius) / aaRim));
          const smooth = u * u * (3 - 2 * u);
          cutZ = cutZ + (prevZ - cutZ) * smooth;
        }
        if (cutZ < prevZ - 0.002) {
          const nextZ = cutZ < floorLimit ? floorLimit : cutZ;
          this.zTop[idx] = nextZ;
          if (dist2 <= r2) {
            this.state[idx] = cutState;
          }
          touched = true;
          if (prevZ > this.zPunch && nextZ <= this.zPunch) {
            this.punchDirty = true;
          }
        } else if (cutState === 4 && dist2 <= r2 && cutZ <= prevZ + 0.002) {
          // 本刀没有再压低高度（槽底已经切到目标层深），但刀刃确实贴到了这个表面：
          // 仍要更新「表面种类」，让后一道精修亮绿覆盖前道粗切绿 / 毛坯原色。
          // 旧逻辑只在压低的瞬间写 state → 先被粗切到的槽底永远保留旧色，
          // 于是槽底出现 state 1/4/0 混色的锯齿状绿色斑块。改成「最后贴到该表面的刀路说了算」。
          // 仅让精修/弹簧光刀（cutState=4）覆盖：随后的 lead_in 切入段 cutState=1，不能把精修面又涂回粗切色。
          this.state[idx] = cutState;
          touched = true;
        }
      }
    }

    if (touched) {
      if (ix0 < this.dirtyX0) this.dirtyX0 = ix0;
      if (ix1 > this.dirtyX1) this.dirtyX1 = ix1;
      if (iy0 < this.dirtyY0) this.dirtyY0 = iy0;
      if (iy1 > this.dirtyY1) this.dirtyY1 = iy1;
    }
  }

  private flushDirtyRegion(): void {
    const x0 = Math.max(0, this.dirtyX0 - 2);
    const x1 = Math.min(this.cols - 1, this.dirtyX1 + 2);
    const y0 = Math.max(0, this.dirtyY0 - 2);
    const y1 = Math.min(this.rows - 1, this.dirtyY1 + 2);
    const palette = this.getColors();

    // 1. 先更新脏区内顶点高度，并对陡峭切削侧壁过渡顶点做 1 轮保边轻度平滑，消除斜向/圆弧墙面的网格阶梯锯齿
    for (let iy = y0; iy <= y1; iy++) {
      const rowOff = iy * this.cols;
      for (let ix = x0; ix <= x1; ix++) {
        const idx = rowOff + ix;
        const h = this.zTop[idx];
        let outH = h < this.zBottom ? this.zBottom : h;
        if (ix > 0 && ix < this.cols - 1 && iy > 0 && iy < this.rows - 1 && this.present[idx] === 1) {
          const hL = this.zTop[idx - 1];
          const hR = this.zTop[idx + 1];
          const hD = this.zTop[idx - this.cols];
          const hU = this.zTop[idx + this.cols];
          const maxN = Math.max(hL, hR, hD, hU);
          const minN = Math.min(hL, hR, hD, hU);
          // 仅对处于陡壁坡面中间的过渡点做微平滑，绝不糊掉水平顶面或槽底
          if (maxN - minN > 0.6 && h < maxN - 0.12 && h > minN + 0.12) {
            const avg = (h * 2 + hL + hR + hD + hU) / 6;
            // 只许压低、不许抬高：旧逻辑在槽端圆角等陡坡过渡点把高度平均到 -2.2（原 -3.6），
            // 凭空冒出 1mm 高的小尖刺。压低只会把台阶抹平，不会造出局部凸点。
            const smoothed = avg < h ? avg : h;
            outH = smoothed < this.zBottom ? this.zBottom : smoothed;
          }
        }
        this.posArr[idx * 3 + 1] = outH;
      }
    }

    // 2. 使用 3×3 Sobel 各向同性平滑法线 + 坡度自适应融合着色：
    //    彻底消除 XY 正交网格在圆孔陡壁产生的 45°/90° 褶皱反光与孔口双色锯齿花边
    const inv8Dx = 1.0 / (8.0 * this.dx);
    const inv8Dy = 1.0 / (8.0 * this.dy);
    const [wr, wg, wb] = palette[2]; // 孔壁/侧壁青绿基色
    for (let iy = y0; iy <= y1; iy++) {
      const iyPrev = iy > 0 ? iy - 1 : 0;
      const iyNext = iy < this.rows - 1 ? iy + 1 : this.rows - 1;
      const rowPrev = iyPrev * this.cols;
      const rowCur = iy * this.cols;
      const rowNext = iyNext * this.cols;
      for (let ix = x0; ix <= x1; ix++) {
        const ixPrev = ix > 0 ? ix - 1 : 0;
        const ixNext = ix < this.cols - 1 ? ix + 1 : this.cols - 1;
        const idx = rowCur + ix;

        const hDL = Math.max(this.zBottom, this.zTop[rowPrev + ixPrev]);
        const hD = Math.max(this.zBottom, this.zTop[rowPrev + ix]);
        const hDR = Math.max(this.zBottom, this.zTop[rowPrev + ixNext]);
        const hL = Math.max(this.zBottom, this.zTop[rowCur + ixPrev]);
        const hR = Math.max(this.zBottom, this.zTop[rowCur + ixNext]);
        const hUL = Math.max(this.zBottom, this.zTop[rowNext + ixPrev]);
        const hU = Math.max(this.zBottom, this.zTop[rowNext + ix]);
        const hUR = Math.max(this.zBottom, this.zTop[rowNext + ixNext]);

        // Three.js Z = -cncY => dz/d(threeZ) = -(up - down) / (8*dy)
        const dhdx = (hUR + 2.0 * hR + hDR - (hUL + 2.0 * hL + hDL)) * inv8Dx;
        const dhdz = -(hUL + 2.0 * hU + hUR - (hDL + 2.0 * hD + hDR)) * inv8Dy;
        let nxv = -dhdx;
        let nyv = 1.0;
        let nzv = -dhdz;
        const invLen = 1.0 / Math.hypot(nxv, nyv, nzv);
        nxv *= invLen;
        nyv *= invLen;
        nzv *= invLen;

        const o = idx * 3;
        this.normArr[o] = nxv;
        this.normArr[o + 1] = nyv;
        this.normArr[o + 2] = nzv;

        // 坡度自适应平滑着色：已切区域按表面坡度平滑过渡顶面亮绿与孔壁青绿，消除孔口锯齿色边
        const st = this.state[idx];
        if (st === 0 || st === 3) {
          const [cr, cg, cb] = palette[st] ?? palette[0];
          this.colArr[o] = cr;
          this.colArr[o + 1] = cg;
          this.colArr[o + 2] = cb;
        } else {
          const base = st === 4 ? palette[4] : palette[1];
          const wallT = nyv < 0.88 ? Math.min(1, (0.88 - nyv) / 0.55) : 0;
          this.colArr[o] = base[0] + (wr - base[0]) * wallT;
          this.colArr[o + 1] = base[1] + (wg - base[1]) * wallT;
          this.colArr[o + 2] = base[2] + (wb - base[2]) * wallT;
        }
      }
    }

    // 3. 若脏区触及外边界，同步压低外侧裙墙顶边（飞面经过边缘时外侧壁实时变矮）
    if (x0 === 0 || x1 === this.cols - 1 || y0 === 0 || y1 === this.rows - 1 || this.skirtQuadCount > 0) {
      this.updateSkirtPositions();
    }

    if (this.punchDirty) {
      this.rebuildTopIndices();
    } else {
      // 仅对脏矩形内的方格重选自适应对角线，使圆孔壁三角形自动贴合圆弧切线，消除“狗啃”锯齿
      this.updateDirtyTopIndices(x0, x1, y0, y1);
    }
    if (this.geometry.index) this.geometry.index.needsUpdate = true;

    (this.geometry.getAttribute('position') as THREE.BufferAttribute).needsUpdate = true;
    (this.geometry.getAttribute('normal') as THREE.BufferAttribute).needsUpdate = true;
    (this.geometry.getAttribute('color') as THREE.BufferAttribute).needsUpdate = true;
  }

  private updateSkirtPositions(): void {
    const zBot = this.zBottom;
    for (let s = 0; s < this.skirtQuadCount; s++) {
      const { idxA, idxB } = this.skirtBoundary[s];
      const oA = idxA * 3;
      const oB = idxB * 3;
      const ax = this.posArr[oA];
      const ay = this.posArr[oA + 1];
      const az = this.posArr[oA + 2];
      const bx = this.posArr[oB];
      const by = this.posArr[oB + 1];
      const bz = this.posArr[oB + 2];

      const vb = (this.skirtStartVert + s * 4) * 3;
      // 顶A -> 底A -> 底B -> 顶B
      this.posArr[vb] = ax; this.posArr[vb + 1] = ay; this.posArr[vb + 2] = az;
      this.posArr[vb + 3] = ax; this.posArr[vb + 4] = zBot; this.posArr[vb + 5] = az;
      this.posArr[vb + 6] = bx; this.posArr[vb + 7] = zBot; this.posArr[vb + 8] = bz;
      this.posArr[vb + 9] = bx; this.posArr[vb + 10] = by; this.posArr[vb + 11] = bz;
    }
  }

  private writeQuadIndices(ix: number, iy: number): void {
    const rowA = iy * this.cols;
    const rowB = rowA + this.cols;
    const i00 = rowA + ix;
    const i10 = i00 + 1;
    const i01 = rowB + ix;
    const i11 = i01 + 1;
    let io = (iy * this.nx + ix) * 6;

    const alive =
      this.present[i00] === 1 &&
      this.present[i10] === 1 &&
      this.present[i01] === 1 &&
      this.present[i11] === 1;
    const punched =
      this.zTop[i00] <= this.zPunch &&
      this.zTop[i10] <= this.zPunch &&
      this.zTop[i01] <= this.zPunch &&
      this.zTop[i11] <= this.zPunch;

    if (alive && !punched) {
      // 自适应对角线剖分：沿高度差更小的对角线切分，圆孔/圆角陡壁自动贴合切线方向，彻底消除锯齿尖刺
      const dA = Math.abs(this.zTop[i00] - this.zTop[i11]);
      const dB = Math.abs(this.zTop[i10] - this.zTop[i01]);
      if (dA <= dB) {
        // 对角线 i00-i11（法线朝 +Y）
        this.idxArr[io++] = i00;
        this.idxArr[io++] = i10;
        this.idxArr[io++] = i11;
        this.idxArr[io++] = i00;
        this.idxArr[io++] = i11;
        this.idxArr[io++] = i01;
      } else {
        // 对角线 i10-i01（法线朝 +Y）
        this.idxArr[io++] = i00;
        this.idxArr[io++] = i10;
        this.idxArr[io++] = i01;
        this.idxArr[io++] = i10;
        this.idxArr[io++] = i11;
        this.idxArr[io++] = i01;
      }
    } else {
      this.idxArr[io++] = 0;
      this.idxArr[io++] = 0;
      this.idxArr[io++] = 0;
      this.idxArr[io++] = 0;
      this.idxArr[io++] = 0;
      this.idxArr[io++] = 0;
    }
  }

  private writeBottomQuadIndices(ix: number, iy: number): void {
    if (this.botIndexStart < 0) return;
    const rowA = iy * this.cols;
    const i00 = rowA + ix;
    const i10 = i00 + 1;
    const i01 = i00 + this.cols;
    const i11 = i01 + 1;
    let io = this.botIndexStart + (iy * this.nx + ix) * 6;
    const alive =
      this.present[i00] === 1 && this.present[i10] === 1 &&
      this.present[i01] === 1 && this.present[i11] === 1;
    // 与顶面同一套 punched 判定：四点都低于 zPunch 才把这块底面挖掉
    const punched =
      this.zTop[i00] <= this.zPunch && this.zTop[i10] <= this.zPunch &&
      this.zTop[i01] <= this.zPunch && this.zTop[i11] <= this.zPunch;
    if (alive && !punched) {
      const a = this.botVertStart + i00;
      const b = this.botVertStart + i10;
      const c = this.botVertStart + i11;
      const d = this.botVertStart + i01;
      this.idxArr[io++] = a; this.idxArr[io++] = b; this.idxArr[io++] = c;
      this.idxArr[io++] = a; this.idxArr[io++] = c; this.idxArr[io++] = d;
    } else {
      this.idxArr[io++] = 0; this.idxArr[io++] = 0; this.idxArr[io++] = 0;
      this.idxArr[io++] = 0; this.idxArr[io++] = 0; this.idxArr[io++] = 0;
    }
  }

  private updateDirtyTopIndices(x0: number, x1: number, y0: number, y1: number): void {
    const qx0 = Math.max(0, x0 - 1);
    const qx1 = Math.min(this.nx - 1, x1);
    const qy0 = Math.max(0, y0 - 1);
    const qy1 = Math.min(this.ny - 1, y1);
    for (let iy = qy0; iy <= qy1; iy++) {
      for (let ix = qx0; ix <= qx1; ix++) {
        this.writeQuadIndices(ix, iy);
        this.writeBottomQuadIndices(ix, iy);
      }
    }
  }

  private rebuildTopIndices(): void {
    for (let iy = 0; iy < this.ny; iy++) {
      for (let ix = 0; ix < this.nx; ix++) {
        this.writeQuadIndices(ix, iy);
        this.writeBottomQuadIndices(ix, iy);
      }
    }
  }

  private getColors(): Record<number, [number, number, number]> {
    // 毛坯保持材料真实金属原色（state=0），凡被刀具切削到的表面清晰变为专业仿真绿色（粗切翠绿 / 精修亮绿 / 孔壁青绿）
    const cutRough: [number, number, number] = [0.22, 0.72, 0.44];  // 粗切削面：工业翠绿
    const cutHole: [number, number, number] = [0.16, 0.62, 0.48];   // 钻孔/螺旋孔壁：青翠绿
    const cutEngrave: [number, number, number] = [0.12, 0.52, 0.34];// 精密雕刻槽：深绿
    const cutFinish: [number, number, number] = [0.36, 0.86, 0.54]; // 精修/光刀亮面：高亮嫩绿

    if (this.materialId === 'al_6061' || this.materialId === 'al_7075') {
      return {
        0: [0.76, 0.8, 0.85],  // 铝合金原色毛坯（银白金属原色）
        1: cutRough,
        2: cutHole,
        3: cutEngrave,
        4: cutFinish,
      };
    }
    if (this.materialId === 'brass_h59') {
      return {
        0: [0.8, 0.68, 0.36],  // 黄铜原色毛坯
        1: cutRough,
        2: cutHole,
        3: cutEngrave,
        4: cutFinish,
      };
    }
    if (this.materialId === 'cast_iron') {
      return {
        0: [0.46, 0.49, 0.54], // 灰铸铁原色毛坯
        1: cutRough,
        2: cutHole,
        3: cutEngrave,
        4: cutFinish,
      };
    }
    if (this.materialId === 'ss_304') {
      return {
        0: [0.7, 0.74, 0.79],  // 304 不锈钢原色毛坯
        1: cutRough,
        2: cutHole,
        3: cutEngrave,
        4: cutFinish,
      };
    }
    if (this.materialId === 'pom') {
      return {
        0: [0.86, 0.88, 0.91], // POM 赛钢原色毛坯
        1: cutRough,
        2: cutHole,
        3: cutEngrave,
        4: cutFinish,
      };
    }
    return {
      0: [0.64, 0.68, 0.74],   // 碳钢原色毛坯（冷冽钢灰原色）
      1: cutRough,
      2: cutHole,
      3: cutEngrave,
      4: cutFinish,
    };
  }
}
