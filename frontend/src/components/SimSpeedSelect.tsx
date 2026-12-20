import React from 'react';

export const SIM_SPEED_PRESETS = [0.25, 0.5, 1, 3, 10, 30, 60];

/** 与 App 的仿真 rAF 推进公式保持一致：全程按 40 分钟封顶缩放。 */
export function simPlaybackTotalSec(totalEstimatedSeconds?: number | null): number {
  return Math.max(35, Math.min(2400, totalEstimatedSeconds ?? 180));
}

export function formatPlaybackDuration(sec: number): string {
  if (sec >= 60) {
    const m = sec / 60;
    return m >= 10 ? `${Math.round(m)} 分钟` : `${m.toFixed(1)} 分钟`;
  }
  return `${Math.max(1, Math.round(sec))} 秒`;
}

export function simSpeedLabel(speed: number): string {
  if (speed === 0.25) return '0.25× 最慢';
  if (speed === 0.5) return '0.5× 慢放';
  if (speed === 1) return '1× 默认';
  if (speed === 3) return '3×';
  return `${speed}×`;
}

interface SimSpeedSelectProps {
  speed: number;
  onChange: (speed: number) => void;
  totalEstimatedSeconds?: number | null;
  /** 深色 DRO 悬浮条上的紧凑样式 */
  dark?: boolean;
  className?: string;
}

/** 倍速下拉：直接列出全部档位，并标注每档的全程播放时长（不用再一下下点按钮循环）。 */
export const SimSpeedSelect: React.FC<SimSpeedSelectProps> = ({
  speed,
  onChange,
  totalEstimatedSeconds,
  dark = false,
  className = '',
}) => {
  const totalSec = simPlaybackTotalSec(totalEstimatedSeconds);
  const currentFull = totalSec / Math.max(0.1, speed);
  return (
    <select
      value={speed}
      onChange={(e) => onChange(Number(e.target.value))}
      aria-label="仿真播放倍速"
      title={`当前 ${speed}×：全程约 ${formatPlaybackDuration(currentFull)} 播完`}
      className={
        (dark
          ? 'h-5 rounded bg-[#262d38] hover:bg-[#323b49] border border-[#3a4352] text-slate-200 num-mono text-[11px] px-1 cursor-pointer '
          : 'h-8 rounded-md border border-slate-300 bg-white text-slate-700 text-xs px-2 cursor-pointer ') + className
      }
    >
      {SIM_SPEED_PRESETS.map((s) => (
        <option key={s} value={s}>
          {dark
            ? `${s}×`
            : `${simSpeedLabel(s)} · 全程约 ${formatPlaybackDuration(totalSec / s)}`}
        </option>
      ))}
    </select>
  );
};
