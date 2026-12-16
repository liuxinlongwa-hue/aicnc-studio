import { describe, expect, it } from 'vitest';
import type { ToolItem } from '../types/cnc';
import { extendClippedPolygon, getBoundaryClearance } from './clippedBoundary';

describe('clipped boundary clearance', () => {
  it('uses one tool radius + 0.5 as the boundary overhang', () => {
    const tools = [{ enabled: true, type: 'end_mill', diameter: 10 }] as unknown as ToolItem[];
    expect(getBoundaryClearance(tools)).toBeCloseTo(5.5);
  });
  it('only extends one radius outside the part, not the whole circle', () => {
    const pts = Array.from({ length: 64 }, (_, i) => {
      const a = (Math.PI * 2 * i) / 64;
      return [89 + 24 * Math.cos(a), 50 + 24 * Math.sin(a)];
    });
    const out = extendClippedPolygon(pts, 100, 80, 5.5);
    expect(Math.max(...out.map((p) => p[0]))).toBeLessThanOrEqual(105.51);
    expect(out.length).toBeLessThan(64);
    expect(out.length).toBeGreaterThan(20);
  });
});
