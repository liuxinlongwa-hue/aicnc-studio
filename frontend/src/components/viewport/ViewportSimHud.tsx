import React from 'react';
import { Eye, Pause, PencilRuler, Play, RotateCcw } from 'lucide-react';
import type { PartModel, PlanResponse, SelectedGeomRef, SketchPlaneContext } from '../../types/cnc';
import type { DeviationAuditResult } from '../../utils/materialRemoval';
import type { SimReconcileResult } from '../../utils/simReconcile';
import type { DroState } from '../../utils/viewportSim';
import { SimSpeedSelect } from '../SimSpeedSelect';

interface DragHudState {
  label: string;
  x: number;
  y: number;
  dLeft: number;
  dRight: number;
  dBottom: number;
  dTop: number;
  nearestText?: string;
  labels: Array<{ id: string; x: number; y: number; text: string; tone: 'edge' | 'peer' }>;
}

interface ViewportSimHudProps {
  part: PartModel;
  plan?: PlanResponse | null;
  viewMode: 'model' | 'toolpath' | 'simulate';
  navMode: 'fusion' | 'standard';
  isSimMode: boolean;
  simPlaying: boolean;
  simSpeed: number;
  simProgress: number;
  selectedFeatureIds: string[];
  selectedGeomRefs: SelectedGeomRef[];
  droState: DroState | null;
  dragHud: DragHudState | null;
  simAuditMode: boolean;
  simAuditResult: DeviationAuditResult | null;
  simReconcile: SimReconcileResult | null;
  replanBusy: boolean;
  replanTimeout: boolean;
  onTogglePlay?: () => void;
  onResetSim?: () => void;
  onSeekSim?: (progress: number) => void;
  onChangeSimSpeed?: (speed: number) => void;
  onOpenSketch?: () => void;
  onOpenSketchOnPlane?: (plane: SketchPlaneContext) => void;
  onReplan?: () => void;
  onTriggerReplan: () => void;
}

/** 3D 视口底部悬浮 UI：CNC DRO 坐标与播放控制条、手势速查、空白基准面入口、拖动标尺与仿真对账/热力体检浮条。 */
export const ViewportSimHud: React.FC<ViewportSimHudProps> = ({
  part,
  plan,
  viewMode,
  navMode,
  isSimMode,
  simPlaying,
  simSpeed,
  simProgress,
  selectedFeatureIds,
  selectedGeomRefs,
  droState,
  dragHud,
  simAuditMode,
  simAuditResult,
  simReconcile,
  replanBusy,
  replanTimeout,
  onTogglePlay,
  onResetSim,
  onSeekSim,
  onChangeSimSpeed,
  onOpenSketch,
  onOpenSketchOnPlane,
  onReplan,
  onTriggerReplan,
}) => (
  <>
    {droState && selectedFeatureIds.length === 0 && selectedGeomRefs.length === 0 && (
      <div className="absolute bottom-3 left-1/2 -translate-x-1/2 z-10 bg-[#181b20]/95 backdrop-blur-md text-slate-100 border border-[#303744] rounded-md shadow-2xl px-3 py-1.5 flex items-center gap-3 max-w-[calc(100%-24px)] select-none">
        <div className="flex items-center gap-2.5 num-mono text-[11px] shrink-0">
          <span className="flex items-center gap-1">
            <span className="text-red-400 font-bold">X</span>
            <span className="w-12 text-right">{droState.x.toFixed(2)}</span>
          </span>
          <span className="flex items-center gap-1">
            <span className="text-emerald-400 font-bold">Y</span>
            <span className="w-12 text-right">{droState.y.toFixed(2)}</span>
          </span>
          <span className="flex items-center gap-1">
            <span className="text-blue-400 font-bold">Z</span>
            <span className="w-12 text-right">{droState.z.toFixed(2)}</span>
          </span>
        </div>

        <div className="h-4 w-px bg-[#303744] shrink-0" />

        <div className="hidden lg:flex items-center gap-2 num-mono text-[11px] text-slate-300 shrink-0">
          <span
            title={droState.toolName}
            className="px-1.5 py-0.5 rounded bg-[#262d38] text-amber-300 font-semibold whitespace-nowrap"
          >
            {droState.tNum}
            {droState.shortSpec ? ` · ${droState.shortSpec}` : ''}
          </span>
          <span>S{droState.rpm}</span>
          <span>F{droState.feed}</span>
          <span className="text-slate-300 font-sans max-w-[180px] truncate">
            {droState.opName ? `${droState.opName} · ` : ''}{droState.kindLabel}
          </span>
        </div>

        {onTogglePlay && onSeekSim && (
          <>
            <div className="h-4 w-px bg-[#303744] shrink-0 hidden lg:block" />
            <div className="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                onClick={onTogglePlay}
                title={simPlaying ? '暂停仿真' : '播放切削仿真'}
                className="w-6 h-6 rounded bg-[#2563eb] hover:bg-blue-500 text-white flex items-center justify-center transition-colors"
              >
                {simPlaying ? <Pause className="w-3 h-3" /> : <Play className="w-3 h-3" />}
              </button>
              {onResetSim && (
                <button
                  type="button"
                  onClick={onResetSim}
                  title="从头回放"
                  className="w-6 h-6 rounded bg-[#262d38] hover:bg-[#323b49] text-slate-300 flex items-center justify-center transition-colors"
                >
                  <RotateCcw className="w-3 h-3" />
                </button>
              )}
              <input
                type="range"
                min={0}
                max={1}
                step={0.0005}
                value={simProgress}
                onChange={(e) => onSeekSim(Number(e.target.value))}
                aria-label="刀路仿真进度"
                className="w-24 sm:w-32 accent-blue-500 h-1 cursor-pointer"
              />
              <span className="num-mono text-[11px] text-slate-400 w-10 text-right">
                {(simProgress * 100).toFixed(1)}%
              </span>
              {onChangeSimSpeed && (
                <SimSpeedSelect
                  dark
                  speed={simSpeed}
                  onChange={onChangeSimSpeed}
                  totalEstimatedSeconds={plan?.total_estimated_seconds}
                />
              )}
            </div>
          </>
        )}
      </div>
    )}

    {selectedFeatureIds.length === 0 && selectedGeomRefs.length === 0 && !droState && (
      <div className="absolute bottom-2.5 left-2.5 text-[11px] text-slate-600 cad-glass-bar px-2.5 py-1 rounded-full pointer-events-none flex items-center gap-2">
        <Eye className="w-3 h-3 text-slate-500 shrink-0" />
        {navMode === 'fusion' ? (
          <span>
            <strong>触控板</strong>：双指平移 · Shift+双指旋转 · 双指捏合缩放
            <span className="mx-1.5 text-slate-300">|</span>
            <strong>鼠标</strong>：中键平移 · 右键/Shift+中键旋转 · 滚轮缩放 · F 居中
            <span className="mx-1.5 text-slate-300">|</span>
            <strong>快捷键</strong>：⌘/Ctrl+Z/Y 撤销重做 · A/C/V/X 全选复制粘贴
          </span>
        ) : (
          <span>左键拖动旋转 · 右键拖动平移 · 滚轮缩放 · 单击部位选中（Shift 多选）</span>
        )}
      </div>
    )}

    {part.has_body === false && viewMode === 'model' && (onOpenSketchOnPlane || onOpenSketch) && (
      <div className="absolute bottom-11 left-1/2 -translate-x-1/2 z-10 bg-white/95 backdrop-blur border border-slate-300 rounded-xl shadow-xl px-4 py-2.5 text-center space-y-2 max-w-lg">
        <div className="text-[11.5px] font-semibold text-slate-900">
          全新空白工程 · 请在 3D 视口或下方选择基准平面铺平画 2D 草图
        </div>
        <div className="flex flex-wrap items-center justify-center gap-1.5">
          <button
            type="button"
            onClick={() =>
              onOpenSketchOnPlane
                ? onOpenSketchOnPlane({
                    id: 'plane_xy_datum',
                    label: 'XY 平面 (Z=0)',
                    zOffset: 0,
                    boundsX: [0, part.length_x || 100],
                    boundsY: [0, part.width_y || 80],
                  })
                : onOpenSketch?.()
            }
            className="h-7 px-3 rounded-md bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-semibold inline-flex items-center gap-1.5 shadow-xs"
          >
            <PencilRuler className="w-3.5 h-3.5" />
            <span>XY 顶面基准面（推荐）</span>
          </button>
          <button
            type="button"
            onClick={() =>
              onOpenSketchOnPlane?.({
                id: 'plane_xz_datum',
                label: 'XZ 平面 (Y=0)',
                zOffset: 0,
                boundsX: [0, part.length_x || 100],
                boundsY: [0, part.thickness_z || 60],
                isSideFace: true,
              })
            }
            className="h-7 px-2.5 rounded-md border border-emerald-300 bg-emerald-50 hover:bg-emerald-100 text-emerald-900 text-[11px] font-medium"
          >
            XZ 前视面
          </button>
          <button
            type="button"
            onClick={() =>
              onOpenSketchOnPlane?.({
                id: 'plane_yz_datum',
                label: 'YZ 平面 (X=0)',
                zOffset: 0,
                boundsX: [0, part.width_y || 80],
                boundsY: [0, part.thickness_z || 60],
                isSideFace: true,
              })
            }
            className="h-7 px-2.5 rounded-md border border-amber-300 bg-amber-50 hover:bg-amber-100 text-amber-900 text-[11px] font-medium"
          >
            YZ 右视面
          </button>
        </div>
        <div className="text-[11px] text-slate-500">
          进入 2D 草图后可手动画图、标尺寸或用 AI 编辑草图，也可直接在右侧「大白话建模」一句话生成零件。
        </div>
      </div>
    )}

    {dragHud && (
      <>
        {dragHud.labels.map((lbl) => (
          <div
            key={lbl.id}
            style={{ left: `${lbl.x}px`, top: `${lbl.y}px` }}
            className={`absolute -translate-x-1/2 -translate-y-1/2 z-20 pointer-events-none px-1.5 py-0.5 rounded shadow-md num-mono text-[11px] font-semibold whitespace-nowrap border ${
              lbl.tone === 'peer'
                ? 'bg-cyan-950/92 text-cyan-100 border-cyan-400/70'
                : 'bg-orange-950/92 text-orange-100 border-orange-400/70'
            }`}
          >
            {lbl.text} mm
          </div>
        ))}
        <div className="absolute top-12 left-1/2 -translate-x-1/2 z-20 pointer-events-none bg-[#181b20]/94 text-white px-3 py-1.5 rounded-md shadow-xl border border-slate-600/80 flex flex-wrap items-center gap-2 text-[11px]">
          <span className="font-semibold text-blue-300">拖动 {dragHud.label}</span>
          <span className="num-mono font-bold text-white">
            X{dragHud.x.toFixed(1)} · Y{dragHud.y.toFixed(1)}
          </span>
          <span className="text-slate-500">|</span>
          <span className="num-mono text-orange-300">
            左 {dragHud.dLeft.toFixed(1)} · 右 {dragHud.dRight.toFixed(1)} · 底 {dragHud.dBottom.toFixed(1)} · 顶 {dragHud.dTop.toFixed(1)}
          </span>
          {dragHud.nearestText && (
            <>
              <span className="text-slate-500">|</span>
              <span className="num-mono text-cyan-300">{dragHud.nearestText}</span>
            </>
          )}
        </div>
      </>
    )}

    {isSimMode && simAuditMode && simAuditResult && (
      <div className="absolute top-12 left-2.5 z-20 bg-[#181b20]/94 text-white px-3 py-2 rounded-lg shadow-xl border border-slate-600/80 text-[11px] flex flex-wrap items-center gap-3 pointer-events-none">
        <span className="font-semibold text-emerald-300">
          热力体检 · 合格率 {simAuditResult.passRatePct}%
        </span>
        <span className="inline-flex items-center gap-1">
          <span className="w-2.5 h-2.5 rounded-sm bg-[#26c775]" />
          <span>合格(±0.25mm)</span>
        </span>
        <span className="inline-flex items-center gap-1 text-amber-300">
          <span className="w-2.5 h-2.5 rounded-sm bg-[#f5991f]" />
          <span>
            残留/漏切 {simAuditResult.undercutCount > 0 ? `最大+${simAuditResult.maxUndercutMm}mm` : '无'}
          </span>
        </span>
        <span className="inline-flex items-center gap-1 text-red-300">
          <span className="w-2.5 h-2.5 rounded-sm bg-[#eb2e38]" />
          <span>
            过切 {simAuditResult.overcutCount > 0 ? `最大-${simAuditResult.maxOvercutMm}mm` : '0 处'}
          </span>
        </span>
      </div>
    )}

    {isSimMode && simReconcile && (
      <div
        className={`absolute top-12 left-1/2 -translate-x-1/2 z-20 px-3 py-1.5 rounded-lg shadow-lg border text-[11px] font-medium ${
          simReconcile.ok
            ? 'bg-emerald-50/95 border-emerald-300 text-emerald-900 pointer-events-none'
            : 'bg-amber-50/95 border-amber-400 text-amber-950'
        }`}
      >
        {simReconcile.message}
        {!simReconcile.ok && replanTimeout && (
          <div className="text-[11px] text-amber-800 mt-0.5">重算超时（8s 没等到新刀路）→ 请 Ctrl/⌘⇧R 硬刷新页面</div>
        )}
        {!simReconcile.ok && onReplan && (
          <button
            type="button"
            onClick={onTriggerReplan}
            disabled={replanBusy}
            className="ml-2 underline font-semibold hover:text-amber-700 disabled:opacity-50"
            title="刀路可能是旧版本算的 / 改了参数没重算 → 点此重新生成刀路"
          >
            {replanBusy ? '⏳ 重算中…' : '🔄 重新算刀路'}
          </button>
        )}
      </div>
    )}
  </>
);
