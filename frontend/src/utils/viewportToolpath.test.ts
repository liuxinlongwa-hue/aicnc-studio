import { describe, expect, it } from 'vitest';
import {
  TOOLPATH_OP_PALETTE,
  createEmptyToolpathBuckets,
  createToolpathStyles,
  pushToolpathSlice,
} from './viewportToolpath';
import type { ToolpathSegment } from '../types/cnc';

describe('viewportToolpath', () => {
  it('buckets linear rapid/cut and arc segments with optional op coloring', () => {
    const styles = createToolpathStyles(false);
    const buckets = createEmptyToolpathBuckets();
    const opColorById = new Map([['op1', TOOLPATH_OP_PALETTE[0]]]);

    const rapid: ToolpathSegment = { kind: 'rapid', x1: 0, y1: 0, z1: 10, x2: 10, y2: 0, z2: 10, op_id: 'op1', tool_number: 1 };
    const arc: ToolpathSegment = { kind: 'arc_ccw', x1: 10, y1: 0, z1: 0, x2: 0, y2: 10, z2: 0, i: -10, j: 0, op_id: 'op1', tool_number: 1 };

    pushToolpathSlice(rapid, 0, 1, true, buckets, {
      showRapidPaths: false,
      hoverOpId: null,
      colorByOp: false,
      opColorById,
      styles,
    });
    expect(buckets.done_rapid.length).toBe(0);

    pushToolpathSlice(arc, 0, 1, true, buckets, {
      showRapidPaths: true,
      hoverOpId: null,
      colorByOp: false,
      opColorById,
      styles,
    });
    expect(buckets.done_cut.length).toBeGreaterThan(0);

    pushToolpathSlice(arc, 0, 0.5, false, buckets, {
      showRapidPaths: true,
      hoverOpId: 'op1',
      colorByOp: true,
      opColorById,
      styles,
    });
    expect(buckets['op__op1__r'].length).toBeGreaterThan(0);
    expect(styles['op__op1__r'].color).toBe(TOOLPATH_OP_PALETTE[0]);
  });
});
