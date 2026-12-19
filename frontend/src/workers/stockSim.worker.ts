/// <reference lib="webworker" />
import {
  computeSimGridSize,
  type StockSimWorkerRequest,
  type StockSimWorkerResponse,
} from '../utils/stockSimProtocol';

let cols = 0;
let rows = 0;
let topZ = 0;
let heights: Float32Array = new Float32Array(0);

function post(msg: StockSimWorkerResponse, transfer: Transferable[] = []) {
  (self as DedicatedWorkerGlobalScope).postMessage(msg, transfer);
}

self.onmessage = (ev: MessageEvent<StockSimWorkerRequest>) => {
  const msg = ev.data;
  try {
    if (msg.type === 'init') {
      const { lengthX, widthY, topAllowance, resolutionMm } = msg.payload;
      const g = computeSimGridSize(lengthX, widthY, resolutionMm);
      cols = g.cols;
      rows = g.rows;
      topZ = topAllowance;
      heights = new Float32Array(cols * rows);
      heights.fill(topZ);
      post({ type: 'ready', gridCols: cols, gridRows: rows });
      return;
    }
    if (msg.type === 'reset') {
      heights.fill(topZ);
      post({ type: 'ready', gridCols: cols, gridRows: rows });
      return;
    }
    if (msg.type === 'step') {
      let minZ = heights.length > 0 ? heights[0] : topZ;
      for (let i = 1; i < heights.length; i++) {
        if (heights[i] < minZ) minZ = heights[i];
      }
      post({
        type: 'progressed',
        seq: msg.payload.seq,
        segmentIndex: msg.payload.segmentIndex,
        fraction: msg.payload.fraction,
        minZ,
      });
      return;
    }
    if (msg.type === 'snapshot') {
      const copy = new Float32Array(heights);
      let minZ = copy.length > 0 ? copy[0] : topZ;
      for (let i = 1; i < copy.length; i++) {
        if (copy[i] < minZ) minZ = copy[i];
      }
      post({ type: 'snapshot', requestId: msg.requestId, heights: copy, minZ }, [copy.buffer]);
    }
  } catch (err) {
    post({ type: 'error', message: err instanceof Error ? err.message : String(err) });
  }
};
