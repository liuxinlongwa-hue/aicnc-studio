import React from 'react';
import { ArrowDownToLine, ArrowUpFromLine, Trash2 } from 'lucide-react';
import type { SketchEntity } from '../../types/cnc';
import type { SketchOpModeLocal } from './SketchOpPanel';

interface SketchMultiSelectPanelProps {
  selectedCount: number;
  selectedExtrudableCount: number;
  thicknessZ: number;
  isSidePlane: boolean;
  extrudeDepth: number;
  setExtrudeDepth: (v: number) => void;
  extrudeBossHeight: number;
  setExtrudeBossHeight: (v: number) => void;
  extrudeThrough: boolean;
  setExtrudeThrough: (v: boolean) => void;
  loftHeight: number;
  setLoftHeight: (v: number) => void;
  onDeleteSelected: () => void;
  onOpenOpPanel: (mode: SketchOpModeLocal) => void;
  onExtrudeCut: (targetsOverride?: SketchEntity[]) => void;
  onExtrudeBoss: (targetsOverride?: SketchEntity[]) => void;
  onLoftSelected: (mode: 'add' | 'cut') => void;
}

/** 2D 草图右上角多选批量操作面板（批量镜像 / 阵列 / 拉伸切除 / 凸台 / 放样）。 */
export const SketchMultiSelectPanel: React.FC<SketchMultiSelectPanelProps> = ({
  selectedCount,
  selectedExtrudableCount,
  thicknessZ,
  isSidePlane,
  extrudeDepth,
  setExtrudeDepth,
  extrudeBossHeight,
  setExtrudeBossHeight,
  extrudeThrough,
  setExtrudeThrough,
  loftHeight,
  setLoftHeight,
  onDeleteSelected,
  onOpenOpPanel,
  onExtrudeCut,
  onExtrudeBoss,
  onLoftSelected,
}) => (
  <div className="absolute top-2.5 right-2.5 w-64 bg-white/95 backdrop-blur border border-slate-300 rounded-md shadow-xl p-2.5 space-y-2 text-xs">
    <div className="flex items-center justify-between border-b border-slate-100 pb-1.5">
      <span className="font-semibold text-slate-900 text-[11.5px]">已多选 {selectedCount} 个草图图元</span>
      <button
        type="button"
        onClick={onDeleteSelected}
        title="批量删除选中图元"
        className="p-1 rounded text-slate-400 hover:text-red-600 hover:bg-red-50"
      >
        <Trash2 className="w-3.5 h-3.5" />
      </button>
    </div>
    <div className="flex flex-wrap gap-1">
      <button type="button" onClick={() => onOpenOpPanel('mirror')} className="px-2 py-1 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium">
        批量镜像
      </button>
      <button type="button" onClick={() => onOpenOpPanel('rect_pattern')} className="px-2 py-1 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium">
        矩形阵列
      </button>
      <button type="button" onClick={() => onOpenOpPanel('circular_pattern')} className="px-2 py-1 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium">
        圆形阵列
      </button>
    </div>
    {selectedExtrudableCount > 0 && (
      <div className="pt-1.5 border-t border-slate-200 space-y-2">
        <div className="grid grid-cols-2 gap-1.5">
          <label>
            <span className="text-[11px] text-slate-500">批量切深 (mm)</span>
            <input type="number" step={0.5} min={0.5} max={thicknessZ} value={extrudeDepth} onChange={(e) => setExtrudeDepth(Number(e.target.value) || 5)} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
          </label>
          {!isSidePlane && (
            <label>
              <span className="text-[11px] text-slate-500">凸台高 (mm)</span>
              <input type="number" step={0.5} min={0.5} value={extrudeBossHeight} onChange={(e) => setExtrudeBossHeight(Number(e.target.value) || 4)} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
          )}
        </div>
        <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-700 cursor-pointer">
          <input type="checkbox" checked={extrudeThrough} onChange={(e) => setExtrudeThrough(e.target.checked)} />
          <span>全部打穿为通孔（深 {thicknessZ}mm）</span>
        </label>
        <div className="grid grid-cols-2 gap-1.5">
          <button
            type="button"
            onClick={() => onExtrudeCut()}
            className="h-7 rounded bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-medium inline-flex items-center justify-center gap-1"
          >
            <ArrowDownToLine className="w-3 h-3" />
            <span>批量拉伸切除 ({selectedExtrudableCount})</span>
          </button>
          {!isSidePlane && (
            <button
              type="button"
              onClick={() => onExtrudeBoss()}
              className="h-7 rounded bg-amber-600 hover:bg-amber-700 text-white text-[11px] font-medium inline-flex items-center justify-center gap-1"
            >
              <ArrowUpFromLine className="w-3 h-3" />
              <span>批量凸台</span>
            </button>
          )}
        </div>
      </div>
    )}
    {selectedExtrudableCount === 2 && (
      <div className="pt-1.5 border-t border-slate-200 space-y-1">
        <div className="text-[11px] font-semibold text-slate-700">放样（Loft）· 两个闭合轮廓渐变</div>
        <div className="flex items-center gap-1 text-[11px] text-slate-600">
          <span>放样高度</span>
          <input
            type="number"
            step={0.5}
            min={1}
            value={loftHeight}
            onChange={(e) => setLoftHeight(Number(e.target.value) || 10)}
            className="w-16 h-6 px-1.5 rounded border border-slate-300 num-mono text-[11px]"
          />
          <span>mm（凸台向上 / 切除向下）</span>
        </div>
        <div className="grid grid-cols-2 gap-1.5">
          <button type="button" onClick={() => onLoftSelected('cut')} className="h-7 rounded bg-[#0f766e] hover:bg-[#115e59] text-white text-[11px] font-medium">
            放样切除
          </button>
          <button type="button" onClick={() => onLoftSelected('add')} className="h-7 rounded bg-[#b45309] hover:bg-[#92400e] text-white text-[11px] font-medium">
            放样凸台
          </button>
        </div>
        <div className="text-[11px] text-slate-400">先选的轮廓在 z=0，后选的在上/下方 h 处</div>
      </div>
    )}
  </div>
);
