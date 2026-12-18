import { describe, expect, it, vi } from 'vitest';
import { generatePlan } from './client';

describe('generatePlan 响应缓存', () => {
  it('bypassCache=true 会绕过缓存重新请求（「🔄 重新算刀路」必须能拿到新刀路）', async () => {
    const calls: string[] = [];
    const orig = globalThis.fetch;
    globalThis.fetch = vi.fn(async (url: any) => {
      calls.push(String(url));
      return new Response(JSON.stringify({ operations: [], toolpath_segments: [], safety_checks: [], gcode_files: [] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as any;
    const payload = { part: { id: 'p' }, machine_id: 'm', tools: [], overrides: [] } as any;
    await generatePlan(payload);
    await generatePlan(payload);
    expect(calls.length).toBe(1);
    await generatePlan(payload, { bypassCache: true });
    expect(calls.length).toBe(2);
    globalThis.fetch = orig;
  });
});
