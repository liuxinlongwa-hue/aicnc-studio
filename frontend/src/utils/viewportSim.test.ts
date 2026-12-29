import { describe, expect, it } from 'vitest';
import {
  buildSegTimeline,
  buildToolByNumberMap,
  computeDroState,
  computeSimCursor,
} from './viewportSim';
import type { ToolpathSegment } from '../types/cnc';

describe('viewportSim', () => {
  const segs: ToolpathSegment[] = [
    { kind: 'rapid', x1: 0, y1: 0, z1: 10, x2: 10, y2: 0, z2: 10, op_id: 'op1', tool_number: 1 },
    { kind: 'cut', x1: 10, y1: 0, z1: 0, x2: 30, y2: 0, z2: 0, feed: 600, op_id: 'op1', tool_number: 1 },
    { kind: 'arc_ccw', x1: 30, y1: 0, z1: 0, x2: 10, y2: 0, z2: 0, i: -10, j: 0, feed: 600, op_id: 'op1', tool_number: 1 },
  ];

  it('computes cumulative timeline and interpolates linear/arc cursor', () => {
    const tl = buildSegTimeline(segs, null);
    expect(tl.totalSec).toBeGreaterThan(0);
    expect(tl.cumTime.length).toBe(segs.length + 1);

    const start = computeSimCursor(segs, 0, tl);
    expect(start?.segIdx).toBe(0);
    expect(start?.x).toBeCloseTo(0, 3);

    const end = computeSimCursor(segs, 1, tl);
    expect(end?.segIdx).toBe(2);
    expect(end?.x).toBeCloseTo(10, 3);
    expect(end?.y).toBeCloseTo(0, 3);
  });

  it('builds fallback tool map and DRO readout cleanly', () => {
    const toolMap = buildToolByNumberMap([], null);
    const tl = buildSegTimeline(segs, null);
    const cur = computeSimCursor(segs, 0.3, tl);
    const dro = computeDroState(cur, tl, [], toolMap);
    expect(dro).not.toBeNull();
    expect(dro?.tNum).toBe('T01');
  });
});
