import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Pause,
  Play,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react';
import type { PartModel, PlanResponse } from '../types/cnc';
import { fetchSolidMesh } from '../api/client';
import { analyzeUndercut, type UndercutCheckResult } from '../utils/undercutCheck';
import { RichTooltip } from './RichTooltip';
import { useSimProgress } from '../utils/simClock';
import { SimSpeedSelect, simPlaybackTotalSec, formatPlaybackDuration } from './SimSpeedSelect';

interface Step4SimulateCheckProps {
  part: PartModel;
  plan: PlanResponse | null;
  simPlaying: boolean;
  simSpeed: number;
  onChangeSimSpeed: (speed: number) => void;
  onTogglePlay: () => void;
  onResetSim: () => void;
  onSeekSim: (p: number) => void;
}

function formatDuration(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return m > 0 ? `${m} 分 ${s} 秒` : `${s} 秒`;
}

export const Step4SimulateCheck: React.FC<Step4SimulateCheckProps> = React.memo(({
  part,
  plan,
  simPlaying,
  simSpeed,
  onChangeSimSpeed,
  onTogglePlay,
  onResetSim,
  onSeekSim,
}) => {
  const simProgress = useSimProgress();
  const [undercutRes, setUndercutRes] = useState<UndercutCheckResult | null>(null);
  const [undercutBusy, setUndercutBusy] = useState(false);
  const [undercutErr, setUndercutErr] = useState('');

  const runUndercutCheck = async () => {
    setUndercutBusy(true);
    setUndercutErr('');
    try {
      const res = await fetchSolidMesh(part, 0.2);
      if (!res.available || !res.mesh?.positions || !res.mesh?.indices) {
        setUndercutErr(res.reason || '实体内核不可用，无法做倒扣体检');
      } else {
        setUndercutRes(analyzeUndercut(res.mesh, part));
      }
    } catch (e) {
      setUndercutErr(String(e).slice(0, 120));
    } finally {
      setUndercutBusy(false);
    }
  };

  // 自动运行倒扣体检：进入第 4 步 / 零件变化后自动跑（不用手动点按钮）；按钮仍可手动重跑
  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      if (!cancelled) void runUndercutCheck();
    }, 400);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [part]);

  if (!plan) {
    return <div className="text-xs text-slate-500 py-8 text-center">暂无仿真数据</div>;
  }
  const skippedCount = plan.operations.filter((o) => o.skipped).length;

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-sm font-semibold text-slate-900">④ 3D 刀路仿真与上机安全体检</h2>
        <p className="text-xs text-slate-500 mt-1">
          每一行 G 代码都已通过状态机安检。请播放刀路动画，肉眼确认没有异常穿越工件后再导出。
        </p>
      </div>


      {/* 小白看图说明：解释“椭圆 → 矩形”、中心小圆与刀路的区别 */}
      <details className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
        <summary className="font-semibold text-slate-700 cursor-pointer">看不懂刀路？30 秒看懂仿真</summary>
        <ul className="mt-1.5 space-y-1 pl-1 leading-relaxed">
          <li>· 淡绿/青色细线是<b>刀路</b>，不是成品形状；仿真中的实体是<b>毛坯被刀路切掉后的样子</b>（不是 CAD 最终模型），成品看深色面和侧壁。</li>
          <li>· 粗加工从中间向外一圈圈扩：每一圈是<b>临时形状</b>，前几圈可能圆圆的像椭圆，不算最终轮廓。</li>
          <li>· <b>最后一遍精修</b>才沿最终轮廓走：矩形就是矩形，有 R 角就按 R 角。粗切圈与最后轮廓不一致时，四角会突然补切一大块——那是刀路有问题，别直接上机。</li>
          <li>· 中间的小圆：如果你模型里没有圆形特征，它通常是<b>螺旋/斜坡下刀（ramp）</b>的入口轨迹，不是另一个成品圆孔。</li>
          <li>· 看到中间“圆形凸台”只剩薄薄一层/像薄壁？仿真按<b>毛坯高度</b>切：先看毛坯顶面余量是否 ≥ 凸台高度。不够高时毛坯顶部没料，凸台就只能剩一点（第 4 步体检会报「凸台毛坯高度检查」）。</li>
          <li>· 底部数显旁会显示当前正走哪类刀路（如「全刃精修」「斜坡降速」）；可以拖进度条分段看。</li>
          <li>· <b>红色轮廓线</b>「已跳过(红)」= 该特征无法按模型加工（内切空间不足、尖角/小 R、或毛坯不够高），系统<b>已跳过，不会写进 G 代码</b>；请换更小刀或修改特征后再重做。</li>
        </ul>
      </details>

      {/* 体检总状态横幅 */}
      <div
        className={`rounded-xl border p-3 flex items-start gap-2.5 ${
          plan.can_export
            ? skippedCount > 0
              ? 'bg-amber-50 border-amber-300 text-amber-950'
              : 'bg-emerald-50 border-emerald-200 text-emerald-950'
            : 'bg-red-50 border-red-200 text-red-950'
        }`}
      >
        {plan.can_export ? (
          skippedCount > 0 ? (
            <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
          ) : (
            <ShieldCheck className="w-5 h-5 text-emerald-600 shrink-0 mt-0.5" />
          )
        ) : (
          <ShieldAlert className="w-5 h-5 text-red-600 shrink-0 mt-0.5" />
        )}
        <div>
          <div className="text-xs font-semibold">
            {plan.can_export
              ? skippedCount > 0
                ? `有 ${skippedCount} 道工序已跳过 · 可导出其余（未完整加工）`
                : '安检通过，可以安全导出上机'
              : '存在红色高风险项，已拦截导出！'}
          </div>
          <div className="text-[11px] opacity-85 mt-0.5">
            {plan.can_export
              ? skippedCount > 0
                ? `被跳过区域不会加工（红色轮廓标出）；其余共生成 ${plan.gcode_files.length} 个程序文件，预计总加工时间 ${formatDuration(plan.total_estimated_seconds)}。`
                : `共生成 ${plan.gcode_files.length} 个程序文件，预计总加工时间 ${formatDuration(plan.total_estimated_seconds)}。`
              : '请先按下方红标提示修复缺刀、R 角过小或超行程问题。'}
          </div>
        </div>
      </div>

      {/* 仿真播放控制卡片 */}
      <div className="rounded-md border border-[#d5dce6] bg-white p-3 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold text-slate-800">切削刀路动画控制</span>
          <span className="font-mono text-[11px] text-slate-500">
            {(simProgress * 100).toFixed(1)}%
          </span>
        </div>
        <input
          type="range"
          min={0}
          max={1}
          step={0.0005}
          value={simProgress}
          onChange={(e) => onSeekSim(Number(e.target.value))}
          aria-label="刀路仿真进度"
          className="w-full accent-blue-700"
        />
        <div className="flex items-center justify-between gap-2 text-[11px] text-slate-600">
          <span className="flex items-center gap-1">
            <span className="font-medium text-slate-700">播放倍速</span>
            <SimSpeedSelect
              speed={simSpeed}
              onChange={onChangeSimSpeed}
              totalEstimatedSeconds={plan.total_estimated_seconds}
            />
          </span>
          <span className="text-slate-500 num-mono">
            全程约 {formatPlaybackDuration(simPlaybackTotalSec(plan.total_estimated_seconds) / Math.max(0.1, simSpeed))}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onTogglePlay}
            className="flex-1 h-8 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-medium flex items-center justify-center gap-1.5"
          >
            {simPlaying ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
            <span>{simPlaying ? '暂停仿真' : '播放走刀仿真'}</span>
          </button>
          <button
            type="button"
            onClick={onResetSim}
            className="h-8 px-2.5 rounded-lg border border-slate-200 hover:bg-slate-50 text-xs text-slate-700 flex items-center gap-1"
            title="从第一刀重新播放"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            重播
          </button>
        </div>
        <div className="flex items-center justify-between text-[11px] text-slate-500 pt-1 border-t border-slate-100">
          <span className="flex items-center gap-1">
            <Clock className="w-3 h-3" /> 预计耗时 {formatDuration(plan.total_estimated_seconds)}
          </span>
          <RichTooltip glossaryKey="rapid_z">
            <span className="text-slate-500">红线快移说明</span>
          </RichTooltip>
        </div>
      </div>

      {/* 逐项体检明细 */}
      <div className="space-y-2">
        <div className="text-xs font-semibold text-slate-800">逐项安全检查清单</div>
        {plan.safety_checks.map((chk) => (
          <div
            key={chk.id}
            className={`rounded-xl border p-2.5 text-xs ${
              chk.status === 'error'
                ? 'bg-red-50/80 border-red-200 text-red-900'
                : chk.status === 'warn'
                  ? 'bg-amber-50/70 border-amber-200 text-amber-950'
                  : 'bg-white border-slate-200 text-slate-700'
            }`}
          >
            <div className="flex items-center gap-1.5 font-semibold">
              {chk.status === 'ok' && <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />}
              {chk.status === 'warn' && <AlertTriangle className="w-3.5 h-3.5 text-amber-500 shrink-0" />}
              {chk.status === 'error' && <ShieldAlert className="w-3.5 h-3.5 text-red-600 shrink-0" />}
              <span>{chk.title}</span>
            </div>
            <p className="mt-1 text-[11px] opacity-90 leading-relaxed">{chk.detail}</p>
            {chk.suggestion && (
              <p className="mt-1 text-[11px] font-medium">建议：{chk.suggestion}</p>
            )}
          </div>
        ))}
      </div>

      {/* 多层 dexel 倒扣体检 */}
      <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-3 space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-semibold text-indigo-900">多层 dexel 倒扣体检</span>
          <button
            type="button"
            disabled={undercutBusy}
            onClick={runUndercutCheck}
            className="h-6 px-2 rounded border border-indigo-300 bg-white hover:bg-indigo-100 text-[10.5px] font-medium text-indigo-800 disabled:opacity-50"
          >
            {undercutBusy ? '分析中…' : (undercutRes ? '重新体检' : '运行倒扣体检')}
          </button>
        </div>
        <div className="text-[10.5px] leading-relaxed text-indigo-900/80">
          用内核三角网格逐列沿 Z 求交，看有无「同列多层实体 / 悬空」——3 轴自上而下铣不到这些地方。
        </div>
        {undercutRes && (
          <div
            className={`rounded-md border px-2 py-1.5 text-[11px] font-medium ${
              undercutRes.ok
                ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                : 'border-amber-300 bg-amber-50 text-amber-900'
            }`}
          >
            {undercutRes.message}
          </div>
        )}
        {undercutErr && <div className="text-[11px] text-red-600">{undercutErr}</div>}
      </div>
    </div>
  );
});
