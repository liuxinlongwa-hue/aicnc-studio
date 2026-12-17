import { useSyncExternalStore } from 'react';

// 仿真进度独立于 App 的 React state：60fps 的 requestAnimationFrame 更新只通知真正订阅它的组件，
// 避免每一帧都重渲染整个 App（2500 行 JSX）。
let simProgress = 0;
const listeners = new Set<() => void>();

export function getSimProgress(): number {
  return simProgress;
}

export function setSimProgress(next: number): void {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(next) ? next : 0));
  if (clamped === simProgress) return;
  simProgress = clamped;
  for (const listener of listeners) listener();
}

export function subscribeSimProgress(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useSimProgress(): number {
  return useSyncExternalStore(subscribeSimProgress, getSimProgress, getSimProgress);
}
