import { describe, expect, it } from 'vitest';
import { computeSimGridSize } from './stockSimProtocol';

describe('stockSimProtocol', () => {
  it('computes bounded grid dimensions for small and large parts', () => {
    const small = computeSimGridSize(45, 58, 0.25);
    expect(small.cols).toBeGreaterThanOrEqual(180);
    expect(small.rows).toBeGreaterThanOrEqual(230);
    expect(small.cols).toBeLessThanOrEqual(512);
    expect(small.rows).toBeLessThanOrEqual(512);

    const large = computeSimGridSize(600, 400, 0.2, 512);
    expect(large.cols).toBeLessThanOrEqual(512);
    expect(large.rows).toBeLessThanOrEqual(512);
    expect(large.stepMm).toBeGreaterThan(0.5);
  });
});
