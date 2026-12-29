import React from 'react';
import { AlertTriangle, ArrowDownToLine, ArrowUpFromLine, Box, Trash2 } from 'lucide-react';
import type { SketchEntity } from '../../types/cnc';
import type { SketchOpModeLocal } from './SketchOpPanel';

const round2 = (v: number) => Math.round(v * 100) / 100;

interface SketchSingleEntityPanelProps {
  selectedEntity: SketchEntity;
  selectedClosedLoop: { memberIds: string[] } | null;
  thicknessZ: number;
  hasExistingBody: boolean;
  isSidePlane: boolean;
  dfmRTooSmall: boolean;
  minSteelToolRadius: number;
  arcExtrudeMode: 'slot' | 'chord';
  setArcExtrudeMode: (m: 'slot' | 'chord') => void;
  arcSlotWidth: number;
  setArcSlotWidth: (v: number) => void;
  extrudeDepth: number;
  setExtrudeDepth: (v: number) => void;
  extrudeBossHeight: number;
  setExtrudeBossHeight: (v: number) => void;
  extrudeThrough: boolean;
  setExtrudeThrough: (v: boolean) => void;
  extrudeCornerR: number;
  setExtrudeCornerR: (v: number) => void;
  extrudeBodyThickness: number;
  setExtrudeBodyThickness: (v: number) => void;
  sweepDiameter: number;
  setSweepDiameter: (v: number) => void;
  revolveAxisX: number;
  setRevolveAxisX: (v: number) => void;
  onDeleteSelected: () => void;
  onPatchSelected: (patch: Partial<SketchEntity>) => void;
  onToggleConstruction: (ent: SketchEntity) => void;
  onOpenOpPanel: (mode: SketchOpModeLocal) => void;
  onSweepSelected: (ent: SketchEntity, mode: 'add' | 'cut') => void;
  onRevolveSelected: (ent: SketchEntity, mode: 'add' | 'cut') => void;
  onExtrudeCut: (targetsOverride?: SketchEntity[]) => void;
  onExtrudeBoss: (targetsOverride?: SketchEntity[]) => void;
  onExtrudeBaseBody: () => void;
  onSetAsOuterOutline: () => void;
}

/** 2D 草图右上角单选图元精确尺寸编辑 + 一键拉伸切除 / 凸台 / 扫掠 / 旋转面板。 */
export const SketchSingleEntityPanel: React.FC<SketchSingleEntityPanelProps> = ({
  selectedEntity,
  selectedClosedLoop,
  thicknessZ,
  hasExistingBody,
  isSidePlane,
  dfmRTooSmall,
  minSteelToolRadius,
  arcExtrudeMode,
  setArcExtrudeMode,
  arcSlotWidth,
  setArcSlotWidth,
  extrudeDepth,
  setExtrudeDepth,
  extrudeBossHeight,
  setExtrudeBossHeight,
  extrudeThrough,
  setExtrudeThrough,
  extrudeCornerR,
  setExtrudeCornerR,
  extrudeBodyThickness,
  setExtrudeBodyThickness,
  sweepDiameter,
  setSweepDiameter,
  revolveAxisX,
  setRevolveAxisX,
  onDeleteSelected,
  onPatchSelected,
  onToggleConstruction,
  onOpenOpPanel,
  onSweepSelected,
  onRevolveSelected,
  onExtrudeCut,
  onExtrudeBoss,
  onExtrudeBaseBody,
  onSetAsOuterOutline,
}) => (
  <div className="absolute top-2.5 right-2.5 w-64 bg-white/95 backdrop-blur border border-slate-300 rounded-md shadow-xl p-2.5 space-y-2 text-xs">
    <div className="flex items-center justify-between border-b border-slate-100 pb-1.5">
      <span className="font-semibold text-slate-900 text-[11.5px]">
        {selectedEntity.kind === 'centerline'
          ? '中心线（构造线）'
          : selectedEntity.kind === 'line'
            ? '草图直线'
            : selectedEntity.kind === 'circle'
              ? '草图圆'
              : selectedEntity.kind === 'rect'
                ? '草图矩形'
                : selectedEntity.kind === 'slot'
                  ? '草图直槽口'
                  : '草图多边形'}
      </span>
      <button
        type="button"
        onClick={onDeleteSelected}
        title="删除此草图图元"
        className="p-1 rounded text-slate-400 hover:text-red-600 hover:bg-red-50"
      >
        <Trash2 className="w-3.5 h-3.5" />
      </button>
    </div>

    {(selectedEntity.kind === 'line' || selectedEntity.kind === 'centerline') && (
      <div className="space-y-1.5">
        <div className="grid grid-cols-2 gap-1.5">
          <label>
            <span className="text-[11px] text-slate-500">起点 X1</span>
            <input type="number" step={0.5} value={selectedEntity.x1 ?? 0} onChange={(e) => onPatchSelected({ x1: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
          </label>
          <label>
            <span className="text-[11px] text-slate-500">起点 Y1</span>
            <input type="number" step={0.5} value={selectedEntity.y1 ?? 0} onChange={(e) => onPatchSelected({ y1: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
          </label>
          <label>
            <span className="text-[11px] text-slate-500">终点 X2</span>
            <input type="number" step={0.5} value={selectedEntity.x2 ?? 0} onChange={(e) => onPatchSelected({ x2: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
          </label>
          <label>
            <span className="text-[11px] text-slate-500">终点 Y2</span>
            <input type="number" step={0.5} value={selectedEntity.y2 ?? 0} onChange={(e) => onPatchSelected({ y2: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
          </label>
        </div>
        <div className="flex items-center justify-between text-[11px] text-slate-600 bg-slate-50 rounded px-2 py-1">
          <span className="num-mono">
            长度：{round2(Math.hypot((selectedEntity.x2 ?? 0) - (selectedEntity.x1 ?? 0), (selectedEntity.y2 ?? 0) - (selectedEntity.y1 ?? 0)))} mm
          </span>
          <button
            type="button"
            onClick={() => onToggleConstruction(selectedEntity)}
            className="text-blue-600 hover:underline font-medium"
          >
            {selectedEntity.kind === 'centerline' ? '转为实线' : '转为中心线'}
          </button>
        </div>
      </div>
    )}

    {selectedEntity.kind === 'circle' && (
      <div className="grid grid-cols-3 gap-1.5">
        <label>
          <span className="text-[11px] text-slate-500">中心 X</span>
          <input type="number" step={0.5} value={selectedEntity.cx ?? 0} onChange={(e) => onPatchSelected({ cx: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
        </label>
        <label>
          <span className="text-[11px] text-slate-500">中心 Y</span>
          <input type="number" step={0.5} value={selectedEntity.cy ?? 0} onChange={(e) => onPatchSelected({ cy: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
        </label>
        <label>
          <span className="text-[11px] text-slate-500">直径 Ø</span>
          <input type="number" step={0.5} min={1} value={selectedEntity.diameter ?? 10} onChange={(e) => onPatchSelected({ diameter: Math.max(1, Number(e.target.value) || 1) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
        </label>
      </div>
    )}

    {(selectedEntity.kind === 'rect' || selectedEntity.kind === 'slot') && (
      <div className="grid grid-cols-2 gap-1.5">
        <label>
          <span className="text-[11px] text-slate-500">中心 X</span>
          <input type="number" step={0.5} value={selectedEntity.cx ?? 0} onChange={(e) => onPatchSelected({ cx: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
        </label>
        <label>
          <span className="text-[11px] text-slate-500">中心 Y</span>
          <input type="number" step={0.5} value={selectedEntity.cy ?? 0} onChange={(e) => onPatchSelected({ cy: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
        </label>
        <label>
          <span className="text-[11px] text-slate-500">宽 W (mm)</span>
          <input type="number" step={0.5} min={2} value={selectedEntity.width ?? 20} onChange={(e) => onPatchSelected({ width: Math.max(2, Number(e.target.value) || 2) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
        </label>
        <label>
          <span className="text-[11px] text-slate-500">高 H (mm)</span>
          <input type="number" step={0.5} min={2} value={selectedEntity.height ?? 16} onChange={(e) => onPatchSelected({ height: Math.max(2, Number(e.target.value) || 2) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
        </label>
        {selectedEntity.kind === 'rect' && (
          <label className="col-span-2">
            <span className="text-[11px] text-slate-500">内圆角 R (mm)</span>
            <input type="number" step={0.5} min={0} value={selectedEntity.corner_radius ?? 0} onChange={(e) => onPatchSelected({ corner_radius: Math.max(0, Number(e.target.value) || 0) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
          </label>
        )}
      </div>
    )}

    {dfmRTooSmall && (
      <div className="rounded bg-amber-50 border border-amber-200 p-1.5 text-[11px] text-amber-900 space-y-1">
        <div className="flex items-start gap-1">
          <AlertTriangle className="w-3.5 h-3.5 text-amber-600 shrink-0 mt-0.5" />
          <span>内圆角 R{selectedEntity.corner_radius} 小于刀库最小钢用刀半径 R{minSteelToolRadius}，无法清角。</span>
        </div>
        <button
          type="button"
          onClick={() => onPatchSelected({ corner_radius: minSteelToolRadius + 0.5 })}
          className="px-2 py-0.5 rounded bg-amber-600 text-white text-[11px] font-medium"
        >
          一键改为 R{minSteelToolRadius + 0.5}
        </button>
      </div>
    )}

    {selectedEntity.kind !== 'centerline' && selectedEntity.kind !== 'line' && (
      <div className="grid grid-cols-4 gap-1">
        <button type="button" onClick={() => onOpenOpPanel('mirror')} className="h-6 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium text-slate-700">镜像</button>
        <button type="button" onClick={() => onOpenOpPanel('rect_pattern')} className="h-6 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium text-slate-700">矩阵</button>
        <button type="button" onClick={() => onOpenOpPanel('circular_pattern')} className="h-6 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium text-slate-700">圆阵</button>
        <button type="button" onClick={() => onOpenOpPanel('offset')} className="h-6 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium text-slate-700">偏移</button>
      </div>
    )}

    {(selectedEntity.kind === 'line' || selectedEntity.kind === 'arc' || selectedEntity.kind === 'centerline') && (
      <div className="pt-1.5 border-t border-slate-200 space-y-1">
        <div className="text-[11px] font-semibold text-slate-700">沿路径扫掠圆管（Sweep）</div>
        <div className="flex items-center gap-1 text-[11px] text-slate-600">
          <span>管径 Ø</span>
          <input
            type="number"
            step={0.5}
            min={0.5}
            max={60}
            value={sweepDiameter}
            onChange={(e) => setSweepDiameter(Number(e.target.value) || 8)}
            className="w-16 h-6 px-1.5 rounded border border-slate-300 num-mono text-[11px]"
          />
          <span>mm · 沿所选直线/圆弧路径扫一圈</span>
        </div>
        <div className="grid grid-cols-2 gap-1.5">
          <button type="button" onClick={() => onSweepSelected(selectedEntity, 'cut')} className="h-7 rounded bg-[#0f766e] hover:bg-[#115e59] text-white text-[11px] font-medium">扫掠切除</button>
          <button type="button" onClick={() => onSweepSelected(selectedEntity, 'add')} className="h-7 rounded bg-[#b45309] hover:bg-[#92400e] text-white text-[11px] font-medium">扫掠凸台</button>
        </div>
        <div className="text-[11px] text-slate-400">建模特征，3 轴刀路不生成</div>
      </div>
    )}

    {selectedEntity.kind !== 'centerline' && (selectedEntity.kind !== 'line' || Boolean(selectedClosedLoop)) && (
      <div className="pt-1.5 border-t border-slate-200 space-y-2">
        <div className="text-[11px] font-semibold text-slate-700">草图转 3D 实体特征</div>
        {selectedClosedLoop && (selectedEntity.kind === 'arc' || selectedEntity.kind === 'line') && (
          <div className="rounded bg-emerald-50 border border-emerald-200 px-2 py-1 text-[11px] text-emerald-800 font-medium">
            已识别闭合线弧轮廓（{selectedClosedLoop.memberIds.length} 段），将自动整体拉伸
          </div>
        )}
        {selectedEntity.kind === 'arc' && !selectedClosedLoop && (
          <div className="space-y-1.5 rounded bg-sky-50/80 border border-sky-200 p-1.5">
            <div className="grid grid-cols-2 gap-1">
              <button
                type="button"
                onClick={() => setArcExtrudeMode('slot')}
                className={`h-6 rounded text-[11px] font-medium transition-colors ${arcExtrudeMode === 'slot' ? 'bg-sky-600 text-white' : 'bg-white border border-sky-200 text-slate-600 hover:bg-sky-50'}`}
              >
                圆弧开槽/凸筋
              </button>
              <button
                type="button"
                onClick={() => setArcExtrudeMode('chord')}
                className={`h-6 rounded text-[11px] font-medium transition-colors ${arcExtrudeMode === 'chord' ? 'bg-sky-600 text-white' : 'bg-white border border-sky-200 text-slate-600 hover:bg-sky-50'}`}
              >
                弓形弦线闭合
              </button>
            </div>
            {arcExtrudeMode === 'slot' && (
              <label className="flex items-center justify-between gap-2 text-[11px] text-slate-600">
                <span>圆弧槽宽 / 筋宽 (mm)</span>
                <input
                  type="number"
                  step={0.5}
                  min={2}
                  max={40}
                  value={arcSlotWidth}
                  onChange={(e) => setArcSlotWidth(Math.max(2, Number(e.target.value) || 6))}
                  className="w-16 h-6 px-1.5 rounded border border-sky-300 bg-white num-mono text-right text-[11px]"
                />
              </label>
            )}
          </div>
        )}
        <div className="grid grid-cols-2 gap-1.5">
          <label>
            <span className="text-[11px] text-slate-500">切除深 (mm)</span>
            <input type="number" step={0.5} min={0.5} max={thicknessZ} value={extrudeDepth} onChange={(e) => setExtrudeDepth(Number(e.target.value) || 5)} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
          </label>
          {!isSidePlane && (
            <label>
              <span className="text-[11px] text-slate-500">凸台高 (mm)</span>
              <input type="number" step={0.5} min={0.5} value={extrudeBossHeight} onChange={(e) => setExtrudeBossHeight(Number(e.target.value) || 4)} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
          )}
        </div>
        {selectedEntity.kind === 'circle' && (
          <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-700 cursor-pointer">
            <input type="checkbox" checked={extrudeThrough} onChange={(e) => setExtrudeThrough(e.target.checked)} />
            <span>打穿为通孔（深 {thicknessZ}mm）</span>
          </label>
        )}
        {selectedEntity.kind === 'polygon' && (
          <label className="block">
            <span className="text-[11px] text-slate-500">切除型腔内 R 角</span>
            <input type="number" step={0.5} min={0} value={extrudeCornerR} onChange={(e) => setExtrudeCornerR(Number(e.target.value) || 3)} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
          </label>
        )}
        <div className="grid grid-cols-2 gap-1.5">
          <button
            type="button"
            onClick={() => onExtrudeCut([selectedEntity])}
            className="h-7 rounded bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-medium inline-flex items-center justify-center gap-1"
          >
            <ArrowDownToLine className="w-3 h-3" />
            <span>拉伸切除</span>
          </button>
          {!isSidePlane && (
            <button
              type="button"
              onClick={() => onExtrudeBoss([selectedEntity])}
              className="h-7 rounded bg-amber-600 hover:bg-amber-700 text-white text-[11px] font-medium inline-flex items-center justify-center gap-1"
            >
              <ArrowUpFromLine className="w-3 h-3" />
              <span>拉伸凸台</span>
            </button>
          )}
        </div>
        {isSidePlane && (
          <div className="rounded border border-slate-200 bg-slate-50 px-2 py-1.5 text-[11px] text-slate-600">
            侧面草图只支持向内「拉伸切除」（凹）；侧面凸台已停用。
          </div>
        )}
        <div className="pt-1.5 border-t border-slate-200 space-y-1">
          <div className="flex items-center gap-1 text-[11px] text-slate-600">
            <span>旋转 360° · 竖直轴 X =</span>
            <input type="number" step={1} value={revolveAxisX} onChange={(e) => setRevolveAxisX(Number(e.target.value) || 0)} className="w-16 h-6 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            <span>mm</span>
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <button type="button" onClick={() => onRevolveSelected(selectedEntity, 'cut')} className="h-7 rounded bg-[#0f766e] hover:bg-[#115e59] text-white text-[11px] font-medium">旋转切除</button>
            <button type="button" onClick={() => onRevolveSelected(selectedEntity, 'add')} className="h-7 rounded bg-[#b45309] hover:bg-[#92400e] text-white text-[11px] font-medium">旋转凸台</button>
          </div>
          <div className="text-[11px] text-slate-400">闭合轮廓绕竖直轴转一圈 → 环状 3D 体（建模特征，3 轴刀路不生成）</div>
        </div>
        {!hasExistingBody &&
          (selectedEntity.kind === 'rect' ||
            selectedEntity.kind === 'circle' ||
            selectedEntity.kind === 'polygon' ||
            selectedEntity.kind === 'slot' ||
            selectedEntity.kind === 'arc' ||
            Boolean(selectedClosedLoop)) && (
            <div className="flex items-center gap-1.5 pt-0.5">
              <input
                type="number"
                min={2}
                step={1}
                value={extrudeBodyThickness}
                onChange={(e) => setExtrudeBodyThickness(Math.max(2, Number(e.target.value) || 20))}
                title="拉伸生成零件本体的厚度 (mm)"
                className="w-14 h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]"
              />
              <button
                type="button"
                onClick={onExtrudeBaseBody}
                className="flex-1 h-7 rounded bg-slate-800 hover:bg-slate-900 text-white text-[11px] font-medium inline-flex items-center justify-center gap-1"
              >
                <Box className="w-3 h-3" />
                <span>拉伸为零件本体</span>
              </button>
            </div>
          )}
        {hasExistingBody && !isSidePlane && (
          <div className="mt-1.5 rounded border border-amber-200 bg-amber-50 px-2 py-1.5 text-[11px] leading-relaxed text-amber-800">
            当前已有 3D 本体 → 混合设计请用上面「拉伸凸台」<b>加料（并集）</b> 或「拉伸切除」<b>去料（差集）</b>，会保留原法兰；
            「拉伸为零件本体」会覆盖原外形，已隐藏（如需重新做本体请用「空白草图起步」）。
          </div>
        )}
        {selectedEntity.kind === 'polygon' && (
          <button
            type="button"
            onClick={onSetAsOuterOutline}
            className="w-full h-7 rounded bg-violet-600 hover:bg-violet-700 text-white text-[11px] font-medium"
          >
            设为零件自由异形外轮廓
          </button>
        )}
      </div>
    )}
  </div>
);
