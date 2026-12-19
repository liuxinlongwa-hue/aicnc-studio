import {
  type StockSimInitPayload,
  type StockSimWorkerRequest,
  type StockSimWorkerResponse,
} from './stockSimProtocol';

export type SnapshotResult = { heights: Float32Array; minZ: number };

/**
 * stockSim.worker.ts 的轻量客户端封装。
 * 支持环境检测、请求-响应 snapshot Promise、进度回调与安全 dispose。
 */
export class StockSimWorkerClient {
  private worker: Worker | null = null;
  private reqSeq = 0;
  private pendingSnapshots = new Map<string, { resolve: (v: SnapshotResult) => void; reject: (e: Error) => void }>();
  private onProgress?: (info: { seq: number; segmentIndex: number; fraction: number; minZ: number }) => void;

  constructor(opts?: {
    onProgress?: (info: { seq: number; segmentIndex: number; fraction: number; minZ: number }) => void;
    workerFactory?: () => Worker;
  }) {
    this.onProgress = opts?.onProgress;
    if (opts?.workerFactory) {
      this.worker = opts.workerFactory();
    } else if (typeof Worker !== 'undefined') {
      this.worker = new Worker(new URL('../workers/stockSim.worker.ts', import.meta.url), { type: 'module' });
    }
    if (this.worker) {
      this.worker.onmessage = (ev: MessageEvent<StockSimWorkerResponse>) => this.handleMessage(ev.data);
      this.worker.onerror = (ev) => this.rejectAll(new Error(ev.message || 'StockSim worker error'));
    }
  }

  get available(): boolean {
    return this.worker !== null;
  }

  private post(msg: StockSimWorkerRequest): void {
    this.worker?.postMessage(msg);
  }

  init(payload: StockSimInitPayload): void {
    this.post({ type: 'init', payload });
  }

  step(seq: number, segmentIndex: number, fraction: number): void {
    this.post({ type: 'step', payload: { seq, segmentIndex, fraction } });
  }

  reset(): void {
    this.post({ type: 'reset' });
  }

  snapshot(): Promise<SnapshotResult> {
    if (!this.worker) return Promise.reject(new Error('StockSim worker unavailable'));
    const requestId = `snap_${++this.reqSeq}`;
    return new Promise((resolve, reject) => {
      this.pendingSnapshots.set(requestId, { resolve, reject });
      this.post({ type: 'snapshot', requestId });
    });
  }

  dispose(): void {
    this.rejectAll(new Error('StockSim worker disposed'));
    this.worker?.terminate();
    this.worker = null;
  }

  private handleMessage(msg: StockSimWorkerResponse): void {
    if (msg.type === 'progressed') {
      this.onProgress?.({ seq: msg.seq, segmentIndex: msg.segmentIndex, fraction: msg.fraction, minZ: msg.minZ });
      return;
    }
    if (msg.type === 'snapshot') {
      const waiter = this.pendingSnapshots.get(msg.requestId);
      if (waiter) {
        this.pendingSnapshots.delete(msg.requestId);
        waiter.resolve({ heights: msg.heights, minZ: msg.minZ });
      }
      return;
    }
    if (msg.type === 'error') {
      this.rejectAll(new Error(msg.message));
    }
  }

  private rejectAll(err: Error): void {
    for (const waiter of this.pendingSnapshots.values()) waiter.reject(err);
    this.pendingSnapshots.clear();
  }
}
