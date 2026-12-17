import { describe, expect, it, vi } from 'vitest';
import { getSimProgress, setSimProgress, subscribeSimProgress } from './simClock';

describe('simClock 仿真进度外部 store', () => {
  it('进度限制在 0..1，变化时通知订阅者，相同值不重复通知', () => {
    setSimProgress(0);
    const listener = vi.fn();
    const unsub = subscribeSimProgress(listener);

    setSimProgress(0.5);
    expect(getSimProgress()).toBe(0.5);
    expect(listener).toHaveBeenCalledTimes(1);

    setSimProgress(0.5);
    expect(listener).toHaveBeenCalledTimes(1);

    setSimProgress(9);
    expect(getSimProgress()).toBe(1);
    setSimProgress(-1);
    expect(getSimProgress()).toBe(0);
    expect(listener).toHaveBeenCalledTimes(3);

    unsub();
    setSimProgress(0.25);
    expect(listener).toHaveBeenCalledTimes(3);
    setSimProgress(0);
  });
});
