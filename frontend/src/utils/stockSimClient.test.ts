import { describe, expect, it, vi } from 'vitest';
import { StockSimWorkerClient } from './stockSimClient';
import type { StockSimWorkerRequest, StockSimWorkerResponse } from './stockSimProtocol';

describe('StockSimWorkerClient', () => {
  it('handles snapshot request-response and progress callbacks via fake worker', async () => {
    let onMsg: ((ev: MessageEvent<StockSimWorkerResponse>) => void) | null = null;
    const posted: StockSimWorkerRequest[] = [];
    const fakeWorker = {
      set onmessage(fn: ((ev: MessageEvent<StockSimWorkerResponse>) => void) | null) {
        onMsg = fn;
      },
      onerror: null,
      postMessage: (msg: StockSimWorkerRequest) => {
        posted.push(msg);
        if (msg.type === 'step') {
          onMsg?.({
            data: { type: 'progressed', seq: msg.payload.seq, segmentIndex: msg.payload.segmentIndex, fraction: msg.payload.fraction, minZ: -2 },
          } as MessageEvent<StockSimWorkerResponse>);
        }
        if (msg.type === 'snapshot') {
          onMsg?.({
            data: { type: 'snapshot', requestId: msg.requestId, heights: new Float32Array([0, -2]), minZ: -2 },
          } as MessageEvent<StockSimWorkerResponse>);
        }
      },
      terminate: vi.fn(),
    } as unknown as Worker;

    const progress = vi.fn();
    const client = new StockSimWorkerClient({ onProgress: progress, workerFactory: () => fakeWorker });
    expect(client.available).toBe(true);
    client.init({ lengthX: 50, widthY: 40, thicknessZ: 10, topAllowance: 1, resolutionMm: 0.5 });
    client.step(1, 3, 0.5);
    expect(progress).toHaveBeenCalledWith({ seq: 1, segmentIndex: 3, fraction: 0.5, minZ: -2 });

    const snap = await client.snapshot();
    expect(snap.minZ).toBe(-2);
    expect(Array.from(snap.heights)).toEqual([0, -2]);
    client.dispose();
    expect(fakeWorker.terminate).toHaveBeenCalledTimes(1);
    expect(posted.length).toBe(3);
  });
});
