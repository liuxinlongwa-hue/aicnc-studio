/**
 * 切削仿真 Web Worker 消息协议（主线程 ↔ stockSim.worker.ts 解耦底座）。
 *
 * 将 StockSimulator 的高密度高度场计算逐步迁入 Worker 后，主线程只负责 Three.js 渲染
 * 与进度条 UI 响应，不再因 Dexel 更新掉帧。
 */
export interface StockSimInitPayload {
  lengthX: number;
  widthY: number;
  thicknessZ: number;
  topAllowance: number;
  resolutionMm: number;
}

export interface StockSimStepPayload {
  seq: number;
  segmentIndex: number;
  fraction: number;
}

export type StockSimWorkerRequest =
  | { type: 'init'; payload: StockSimInitPayload }
  | { type: 'step'; payload: StockSimStepPayload }
  | { type: 'reset' }
  | { type: 'snapshot'; requestId: string };

export type StockSimWorkerResponse =
  | { type: 'ready'; gridCols: number; gridRows: number }
  | { type: 'progressed'; seq: number; segmentIndex: number; fraction: number; minZ: number }
  | { type: 'snapshot'; requestId: string; heights: Float32Array; minZ: number }
  | { type: 'error'; message: string };

export function computeSimGridSize(
  lengthX: number,
  widthY: number,
  resolutionMm: number,
  maxCellsPerAxis = 512,
): { cols: number; rows: number; stepMm: number } {
  const safeRes = Math.max(0.05, resolutionMm);
  const rawCols = Math.max(2, Math.ceil(lengthX / safeRes) + 1);
  const rawRows = Math.max(2, Math.ceil(widthY / safeRes) + 1);
  const scale = Math.max(1, rawCols / maxCellsPerAxis, rawRows / maxCellsPerAxis);
  const cols = Math.min(maxCellsPerAxis, Math.max(2, Math.ceil(rawCols / scale)));
  const rows = Math.min(maxCellsPerAxis, Math.max(2, Math.ceil(rawRows / scale)));
  const stepMm = Math.max(lengthX / (cols - 1), widthY / (rows - 1));
  return { cols, rows, stepMm };
}
