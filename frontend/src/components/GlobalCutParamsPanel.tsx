import React, { useState } from 'react';
import { RotateCcw, SlidersHorizontal } from 'lucide-react';
import type { GlobalCutParams } from '../types/cnc';

type ScaleKey = 'rpm_scale' | 'feed_xy_scale' | 'feed_z_scale' | 'feed_finish_scale' | 'step_down_scale' | 'step_over_scale';
type AbsKey = 'rpm' | 'feed_xy' | 'feed_z' | 'feed_finish' | 'feed_ramp' | 'max_feed_xy' | 'step_down' | 'step_over' | 'through_allowance' | 'slot_overshoot_mm' | 'ramp_angle_deg' | 'corner_decel_pct';

const SCALE_FIELDS: Array<{ key: ScaleKey; label: string; tip: string }> = [
  { key: 'rpm_scale', label: '转速 S', tip: '主轴转速整体倍率' },
  { key: 'feed_xy_scale', label: '横向进给 Fxy', tip: '切削进给整体倍率' },
  { key: 'feed_z_scale', label: '下刀进给 Fz', tip: '垂直下刀整体倍率' },
  { key: 'feed_finish_scale', label: '精修进给 Ffinish', tip: '光刀进给整体倍率' },
  { key: 'step_down_scale', label: '每层切深 ap', tip: '单层吃刀深度倍率' },
  { key: 'step_over_scale', label: '横向步距 ae', tip: '横向行距倍率' },
];

const ABS_NUM_FIELDS: Array<{ key: AbsKey; label: string; unit: string; min: number; step: number }> = [
  { key: 'rpm', label: '转速 S', unit: 'rpm', min: 500, step: 100 },
  { key: 'feed_xy', label: '横向进给 Fxy', unit: 'mm/min', min: 30, step: 10 },
  { key: 'feed_z', label: '下刀进给 Fz', unit: 'mm/min', min: 20, step: 10 },
  { key: 'feed_finish', label: '精修进给 Ffinish', unit: 'mm/min', min: 20, step: 10 },
  { key: 'feed_ramp', label: '斜插进给 Framp', unit: 'mm/min', min: 20, step: 10 },
  { key: 'max_feed_xy', label: '最大进给上限 Fmax', unit: 'mm/min', min: 30, step: 10 },
  { key: 'step_down', label: '每层切深 ap', unit: 'mm', min: 0.05, step: 0.05 },
  { key: 'step_over', label: '横向步距 ae', unit: 'mm', min: 0.05, step: 0.05 },
  { key: 'through_allowance', label: '通孔穿通余量', unit: 'mm', min: 0, step: 0.05 },
  { key: 'slot_overshoot_mm', label: '贯通槽端部越界', unit: 'mm', min: 0, step: 0.5 },
  { key: 'ramp_angle_deg', label: '斜插角度', unit: '°', min: 0.5, step: 0.5 },
  { key: 'corner_decel_pct', label: '拐角减速', unit: '%', min: 45, step: 5 },
];

const scaleToPct = (v: number | null | undefined): number => Math.round((v ?? 1) * 100);

interface Props {
  value: GlobalCutParams;
  onChange: (v: GlobalCutParams) => void;
  hasOverrides?: boolean;
  onClearOverrides?: () => void;
}

/**
 * 全局工艺参数面板：一份默认值作用于整件所有工序；每道工序仍可在列表里单独覆盖。
 * - 默认用倍率：对系统按机床/材料/刀具算出的安全值做整体缩放（新手最安全）；
 * - 高级里可直接指定绝对值，填了就覆盖自动计算。
 */
export const GlobalCutParamsPanel: React.FC<Props> = ({ value, onChange, hasOverrides, onClearOverrides }) => {
  const [expanded, setExpanded] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);

  const setScale = (key: ScaleKey, pct: number) => {
    const next = { ...value };
    if (pct === 100) next[key] = null;
    else next[key] = Math.round(pct) / 100;
    onChange(next);
  };

  const setAbs = (key: AbsKey, raw: string) => {
    const next = { ...value };
    if (raw.trim() === '') next[key] = null;
    else next[key] = Number(raw);
    onChange(next);
  };

  const hasAny = Object.values(value).some((v) => v !== null && v !== undefined);
  const maxScalePct = Math.max(
    scaleToPct(value.rpm_scale),
    scaleToPct(value.feed_xy_scale),
    scaleToPct(value.feed_z_scale),
    scaleToPct(value.step_down_scale),
    scaleToPct(value.step_over_scale),
  );
  const isAggressiveWarning = maxScalePct > 130;

  return (
    <div className="rounded-md border border-[#d5dce6] bg-white p-2.5 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="flex items-center gap-1.5 text-left min-w-0 flex-1"
        >
          <SlidersHorizontal className="w-3.5 h-3.5 text-slate-500 shrink-0" />
          <span className="text-xs font-semibold text-slate-800 truncate">
            全局快慢微调（{hasAny ? `已调整 · 最高 ${maxScalePct}%` : '默认 100%'}）
          </span>
          <span className="text-[11px] text-blue-600 ml-auto shrink-0">{expanded ? '收起' : '展开微调'}</span>
        </button>
        {hasAny && (
          <button
            type="button"
            onClick={() => onChange({})}
            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded border border-slate-200 bg-white hover:bg-slate-100 text-[11px] text-slate-600 shrink-0"
            title="清空全局参数，恢复系统自动计算"
          >
            <RotateCcw className="w-3 h-3" />
            恢复默认
          </button>
        )}
      </div>

      {isAggressiveWarning && (
        <div className="rounded border border-red-200 bg-red-50 px-2 py-1.5 text-[11px] text-red-800 font-medium">
          ⚠ 风险预警：当前倍率已超过 130%（{maxScalePct}%），切削负荷显著增大，新手首件试切易震刀或断刀，建议保持 ≤ 120%。
        </div>
      )}

      {expanded && (
        <>
          <p className="text-[11px] text-slate-500 leading-relaxed">
            在这里设一次，作用于所有工序的默认值；某一道工序要单独改，再点下面工序卡微调。默认 100% 最安全。
          </p>

          {hasOverrides && onClearOverrides && (
            <div className="flex items-center justify-between gap-2 rounded border border-amber-200 bg-amber-50 px-2 py-1.5">
              <span className="text-[11px] text-amber-800">
                ⚠ 当前有工序单独设定，会覆盖这里的全局值。
              </span>
              <button
                type="button"
                onClick={onClearOverrides}
                className="shrink-0 px-1.5 py-0.5 rounded border border-amber-300 bg-white hover:bg-amber-100 text-[11px] text-amber-800 font-medium"
              >
                清除全部单独设定
              </button>
            </div>
          )}

          <div className="grid grid-cols-2 gap-x-3 gap-y-2">
            {SCALE_FIELDS.map((f) => {
              const pct = scaleToPct(value[f.key]);
              return (
                <label key={f.key as string} className="block" title={f.tip}>
                  <div className="flex items-center justify-between text-[11px] text-slate-600">
                    <span className="font-medium">{f.label}</span>
                    <span className={`num-mono ${pct > 130 ? 'text-red-600 font-semibold' : pct === 100 ? 'text-slate-400' : 'text-blue-700 font-semibold'}`}>
                      {pct}%
                    </span>
                  </div>
                  <input
                    type="range"
                    min={50}
                    max={200}
                    step={5}
                    value={pct}
                    onChange={(e) => setScale(f.key, Number(e.target.value))}
                    className="w-full accent-blue-600 h-1 cursor-pointer"
                  />
                </label>
              );
            })}
          </div>

          <div className="border-t border-slate-100 pt-1">
            <button
              type="button"
              onClick={() => setShowAdvanced((v) => !v)}
              className="inline-flex items-center gap-1 text-[11px] text-slate-600 hover:text-slate-900"
            >
              <span>{showAdvanced ? '收起高级' : '高级：直接指定绝对值'}</span>
            </button>
            {showAdvanced && (
              <div className="grid grid-cols-3 gap-2 mt-2">
                {ABS_NUM_FIELDS.map((f) => (
                  <label key={f.key as string} className="block">
                    <span className="text-[11px] text-slate-500">{f.label}</span>
                    <input
                      type="number"
                      min={f.min}
                      step={f.step}
                      value={value[f.key] ?? ''}
                      onChange={(e) => setAbs(f.key, e.target.value)}
                      placeholder="自动"
                      className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-[#fafbfd] text-xs num-mono"
                    />
                  </label>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
};
