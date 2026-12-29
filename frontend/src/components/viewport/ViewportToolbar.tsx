import React from 'react';
import { Box, CheckSquare, Compass, Maximize2, MousePointerClick, PencilRuler } from 'lucide-react';
import type { PartModel, PlanResponse } from '../../types/cnc';
import { RichTooltip } from '../RichTooltip';
import type { ViewDirection } from './ViewportViewCube';

export type ShadingMode = 'solid' | 'xray' | 'wireframe';
export type PickFilterMode = 'auto' | 'face' | 'edge' | 'corner';
export type SimPathMode = 'tail' | 'remaining' | 'all' | 'hidden';

const TOOLPATH_OP_PALETTE = [
  '#2563eb',
  '#0891b2',
  '#16a34a',
  '#d97706',
  '#9333ea',
  '#dc2626',
  '#0284c7',
  '#4d7c0f',
  '#c026d3',
  '#0f766e',
];

interface ViewportToolbarProps {
  part: PartModel;
  plan?: PlanResponse | null;
  viewMode: 'model' | 'toolpath' | 'simulate';
  isSimMode: boolean;
  shadingMode: ShadingMode;
  setShadingMode: (m: ShadingMode) => void;
  showKernelMesh: boolean;
  setShowKernelMesh: React.Dispatch<React.SetStateAction<boolean>>;
  kernelMeshAvailable: boolean;
  simPathMode: SimPathMode;
  setSimPathMode: (m: SimPathMode) => void;
  showRapidPaths: boolean;
  setShowRapidPaths: React.Dispatch<React.SetStateAction<boolean>>;
  colorByOp: boolean;
  setColorByOp: React.Dispatch<React.SetStateAction<boolean>>;
  setHoverOpId: React.Dispatch<React.SetStateAction<string | null>>;
  simAuditMode: boolean;
  onToggleSimAudit: () => void;
  showStock: boolean;
  setShowStock: React.Dispatch<React.SetStateAction<boolean>>;
  showConsumedSketches: boolean;
  setShowConsumedSketches: React.Dispatch<React.SetStateAction<boolean>>;
  pickFilter: PickFilterMode;
  setPickFilter: (m: PickFilterMode) => void;
  multiSelectMode: boolean;
  setMultiSelectMode: React.Dispatch<React.SetStateAction<boolean>>;
  navMode: 'fusion' | 'standard';
  setNavMode: React.Dispatch<React.SetStateAction<'fusion' | 'standard'>>;
  animateToView: (dir: ViewDirection) => void;
  onOpenSketch?: () => void;
}

/** 3D 视口左上角单行紧凑工具栏（着色、仿真刀路模式、按工序分色、草图、拾取过滤与导航模式）。 */
export const ViewportToolbar: React.FC<ViewportToolbarProps> = ({
  part,
  plan,
  viewMode,
  isSimMode,
  shadingMode,
  setShadingMode,
  showKernelMesh,
  setShowKernelMesh,
  kernelMeshAvailable,
  simPathMode,
  setSimPathMode,
  showRapidPaths,
  setShowRapidPaths,
  colorByOp,
  setColorByOp,
  setHoverOpId,
  simAuditMode,
  onToggleSimAudit,
  showStock,
  setShowStock,
  showConsumedSketches,
  setShowConsumedSketches,
  pickFilter,
  setPickFilter,
  multiSelectMode,
  setMultiSelectMode,
  navMode,
  setNavMode,
  animateToView,
  onOpenSketch,
}) => (
  <div className="absolute top-2.5 left-2.5 right-28 flex flex-wrap items-center gap-1 z-10 pointer-events-none">
    <div className="flex flex-wrap items-center gap-1 pointer-events-auto">
      <div className="inline-flex items-center rounded-lg cad-glass-bar overflow-hidden">
        {(
          [
            { id: 'solid', label: '实体' },
            { id: 'xray', label: '透视' },
            { id: 'wireframe', label: '线框' },
          ] as Array<{ id: ShadingMode; label: string }>
        ).map((m) => (
          <button
            key={m.id}
            type="button"
            onClick={() => setShadingMode(m.id)}
            title={
              m.id === 'xray'
                ? '半透明透视模式：可直接看清盲孔、深型腔和内部螺旋刀路'
                : m.id === 'wireframe'
                  ? '工程线框模式'
                  : '真实金属实体渲染'
            }
            className={`h-7 px-2 text-[11px] font-medium transition-colors ${
              shadingMode === m.id ? 'bg-[#181b20] text-white' : 'text-slate-600 hover:bg-slate-100'
            }`}
          >
            {m.label}
          </button>
        ))}
      </div>

      {kernelMeshAvailable && (
        <button
          type="button"
          onClick={() => setShowKernelMesh((v) => !v)}
          title="后端 OpenCASCADE 内核实体（B-Rep 三角化）叠加显示 — 核对建模结果与视口是否一致"
          className={`h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm transition-colors ${
            showKernelMesh
              ? 'bg-sky-600 border-sky-700 text-white'
              : 'bg-white/95 border-slate-300/90 text-slate-700 hover:bg-sky-50 hover:text-sky-800'
          }`}
        >
          内核实体
        </button>
      )}

      {isSimMode && (
        <div
          className="inline-flex items-center rounded-lg cad-glass-bar overflow-hidden"
          title="切换仿真刀路显示：近期尾迹（最清爽，只留最近16段切削轨迹）/ 未切预览 / 全部刀路 / 隐藏刀路"
        >
          {(
            [
              { id: 'tail', label: '近期尾迹' },
              { id: 'remaining', label: '未切预览' },
              { id: 'all', label: '全部刀路' },
              { id: 'hidden', label: '隐藏刀路' },
            ] as const
          ).map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => setSimPathMode(m.id)}
              className={`h-7 px-2 text-[11px] font-medium whitespace-nowrap transition-colors ${
                simPathMode === m.id ? 'bg-[#2563eb] text-white' : 'text-slate-600 hover:bg-slate-100'
              }`}
            >
              {m.label}
            </button>
          ))}
        </div>
      )}

      {/* 刀路显隐与分色控件：仅在工艺/仿真视图显示，避免建模态 1280px 屏工具栏折行撞车 */}
      {viewMode !== 'model' && (
        <>
          <button
            type="button"
            onClick={() => setShowRapidPaths((v) => !v)}
            className={`h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${
              showRapidPaths ? 'bg-white/95 border-slate-300/90 text-slate-800' : 'bg-white/70 border-slate-200 text-slate-400'
            }`}
            title="显示 / 隐藏 G00 快移红线"
          >
            快移线 {showRapidPaths ? '开' : '关'}
          </button>
          <button
            type="button"
            onClick={() => setColorByOp((v) => !v)}
            className={`h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${
              colorByOp ? 'bg-[#2563eb] border-[#2563eb] text-white' : 'bg-white/95 border-slate-300/90 text-slate-800'
            }`}
            title="按工序分色 → 鼠标悬停编号只看那道工序的刀路"
          >
            按工序分色
          </button>
          {colorByOp && (
            <div className="flex flex-wrap items-center gap-1 max-w-[560px]">
              {(plan?.operations ?? []).map((o, i) => (
                <button
                  key={o.id}
                  type="button"
                  onMouseEnter={() => setHoverOpId(o.id)}
                  onMouseLeave={() => setHoverOpId((cur) => (cur === o.id ? null : cur))}
                  className="h-6 min-w-6 px-1 rounded border-2 bg-white text-[11px] font-semibold"
                  style={{
                    borderColor: TOOLPATH_OP_PALETTE[i % TOOLPATH_OP_PALETTE.length],
                    color: TOOLPATH_OP_PALETTE[i % TOOLPATH_OP_PALETTE.length],
                  }}
                  title={`${i + 1}. ${o.feature_name} · ${o.op_label}`}
                >
                  {i + 1}
                </button>
              ))}
            </div>
          )}
        </>
      )}

      {isSimMode ? (
        <button
          type="button"
          onClick={onToggleSimAudit}
          title="一键对比仿真结果与理想成品尺寸：绿色=合格、橙黄=残留漏切、红色=过切危险"
          className={`h-7 px-2.5 rounded-md border text-[11px] font-semibold shadow-sm whitespace-nowrap transition-colors ${
            simAuditMode
              ? 'bg-emerald-600 border-emerald-700 text-white'
              : 'bg-white/95 border-slate-300/90 text-slate-700 hover:bg-emerald-50 hover:text-emerald-800'
          }`}
        >
          {simAuditMode ? '退出过切/残留体检' : '过切/残留热力体检'}
        </button>
      ) : (
        <>
          {viewMode === 'model' && onOpenSketch && (
            <button
              type="button"
              onClick={onOpenSketch}
              className="flex items-center gap-1 h-7 px-2 rounded-md border border-[#2563eb] bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-semibold shadow-sm whitespace-nowrap transition-colors"
              title="先在 3D 视口点选一个面，再进入该面的 2D 草图；也可以直接双击那个面。支持画中心线/矩形/圆/槽/多边形并拉伸切除或凸台"
            >
              <PencilRuler className="w-3.5 h-3.5" />
              <span>2D 草图</span>
            </button>
          )}

          {part.has_stock !== false && (
            <button
              type="button"
              onClick={() => setShowStock((v) => !v)}
              className={`flex items-center gap-1 h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${
                showStock ? 'bg-white/95 border-slate-300/90 text-slate-800' : 'bg-white/70 border-slate-200 text-slate-500'
              }`}
              title="显示或隐藏半透明原始毛坯尺寸外框"
            >
              <Box className="w-3.5 h-3.5 text-slate-500" />
              <span>毛坯框</span>
            </button>
          )}

          {(part.sketch_entities ?? []).some((s) => Boolean(s.linked_feature_id)) && (
            <button
              type="button"
              onClick={() => setShowConsumedSketches((v) => !v)}
              className={`flex items-center gap-1 h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${
                showConsumedSketches
                  ? 'bg-cyan-50 border-cyan-300 text-cyan-800'
                  : 'bg-white/80 border-slate-200 text-slate-500 hover:text-slate-800'
              }`}
              title="显示或隐藏已拉伸成 3D 特征的原 2D 草图轮廓线（默认隐藏保持实体干净）"
            >
              <span>草图线</span>
            </button>
          )}

          <div
            className="flex items-center h-7 cad-glass-bar rounded-lg p-0.5 text-[11px]"
            title="切换 3D 拾取过滤器：智能（自动优先孔/角/边/面）、只选面（可右键新建草图）、只选边（倒斜角C）、只选角（倒圆角R）"
          >
            {(
              [
                { id: 'auto', label: '智能' },
                { id: 'face', label: '面' },
                { id: 'edge', label: '边' },
                { id: 'corner', label: '角' },
              ] as Array<{ id: PickFilterMode; label: string }>
            ).map((pf) => (
              <button
                key={pf.id}
                type="button"
                onClick={() => setPickFilter(pf.id)}
                className={`h-6 px-1.5 rounded text-[11px] font-medium whitespace-nowrap transition-colors ${
                  pickFilter === pf.id
                    ? 'bg-[#2563eb] text-white'
                    : 'text-slate-600 hover:text-slate-900 hover:bg-slate-100'
                }`}
              >
                {pf.label}
              </button>
            ))}
          </div>

          <button
            id="tour-multiselect-btn"
            type="button"
            onClick={() => setMultiSelectMode((v) => !v)}
            className={`flex items-center gap-1 h-7 px-2 rounded-md border text-[11px] font-medium shadow-sm whitespace-nowrap transition-colors ${
              multiSelectMode
                ? 'bg-[#2563eb] border-[#2563eb] text-white'
                : 'bg-white/95 border-slate-300/90 text-slate-700 hover:bg-slate-50'
            }`}
            title="开启后可直接连续点击多个面、边、角、孔、型腔，一次性让 AI 批量审查或修改"
          >
            {multiSelectMode ? <CheckSquare className="w-3.5 h-3.5" /> : <MousePointerClick className="w-3.5 h-3.5" />}
            <span>{multiSelectMode ? '多选中' : '多选'}</span>
          </button>
        </>
      )}

      <button
        type="button"
        onClick={() => setNavMode((m) => (m === 'fusion' ? 'standard' : 'fusion'))}
        className="flex items-center gap-1 h-7 px-2 rounded-md border border-slate-300/90 bg-white/95 hover:bg-slate-50 text-[11px] font-medium text-slate-700 shadow-sm whitespace-nowrap"
        title="Fusion 360 模式：触控板双指平移、Shift+双指旋转、捏合缩放；鼠标中键平移、右键/Shift+中键旋转"
      >
        <Compass className="w-3.5 h-3.5 text-blue-600" />
        <span>{navMode === 'fusion' ? 'Fusion' : '通用'}</span>
      </button>

      <button
        type="button"
        onClick={() => animateToView('iso')}
        className="flex items-center justify-center w-7 h-7 rounded-md border border-slate-300/90 bg-white/95 hover:bg-slate-50 text-slate-700 shadow-sm shrink-0"
        title="一键居中适配视角（快捷键 F）"
        aria-label="居中适配视角"
      >
        <Maximize2 className="w-3.5 h-3.5 text-slate-600" />
      </button>

      <div className="hidden 2xl:flex items-center gap-1 h-7 bg-white/85 border border-slate-200 rounded-md px-2 text-[11px] text-slate-600 shadow-sm whitespace-nowrap">
        <span>点选模型孔/槽/面用 AI 审查</span>
        <RichTooltip glossaryKey="multi_select_ai" />
      </div>
    </div>
  </div>
);
