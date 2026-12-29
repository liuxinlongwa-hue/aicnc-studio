import React from 'react';
import type { SketchEntity } from '../../types/cnc';

export type SketchOpModeLocal = 'none' | 'mirror' | 'rect_pattern' | 'circular_pattern' | 'offset' | 'move_rotate';

interface SketchOpPanelProps {
  activeOp: SketchOpModeLocal;
  setActiveOp: (op: SketchOpModeLocal) => void;
  lx: number;
  ly: number;
  sketches: SketchEntity[];
  selectedEntities: SketchEntity[];
  mirrorPickStage: 'elements' | 'axis';
  setMirrorPickStage: (s: 'elements' | 'axis') => void;
  mirrorSourceIds: string[];
  mirrorAxisId: string;
  setMirrorAxisId: (id: string) => void;
  resolvedMirrorAxis: { label: string };
  opPreviewEntities: SketchEntity[];
  rectPatOpts: { nx: number; ny: number; dx: number; dy: number; symmetric: boolean };
  setRectPatOpts: (o: { nx: number; ny: number; dx: number; dy: number; symmetric: boolean }) => void;
  circPatOpts: { count: number; totalAngleDeg: number; cx: number; cy: number; rotateItems: boolean };
  setCircPatOpts: (o: { count: number; totalAngleDeg: number; cx: number; cy: number; rotateItems: boolean }) => void;
  offsetDist: number;
  setOffsetDist: (d: number) => void;
  moveRotOpts: { dx: number; dy: number; angleDeg: number; copy: boolean };
  setMoveRotOpts: (o: { dx: number; dy: number; angleDeg: number; copy: boolean }) => void;
  onConfirm: () => void;
}

const round1 = (v: number) => Math.round(v * 10) / 10;

/** 2D 草图右上角交互式 CAD 修改操作面板（镜像 / 矩形阵列 / 圆形阵列 / 等距偏移 / 移动旋转）。 */
export const SketchOpPanel: React.FC<SketchOpPanelProps> = ({
  activeOp,
  setActiveOp,
  lx,
  ly,
  sketches,
  selectedEntities,
  mirrorPickStage,
  setMirrorPickStage,
  mirrorSourceIds,
  mirrorAxisId,
  setMirrorAxisId,
  resolvedMirrorAxis,
  opPreviewEntities,
  rectPatOpts,
  setRectPatOpts,
  circPatOpts,
  setCircPatOpts,
  offsetDist,
  setOffsetDist,
  moveRotOpts,
  setMoveRotOpts,
  onConfirm,
}) => {
  if (activeOp === 'none') return null;
  return (
    <div className="absolute top-2.5 right-2.5 w-68 max-w-[272px] bg-white/98 backdrop-blur border border-cyan-400/70 rounded-md shadow-2xl p-2.5 space-y-2 text-xs">
      <div className="flex items-center justify-between border-b border-slate-100 pb-1.5">
        <span className="font-semibold text-slate-900 text-[11.5px]">
          {activeOp === 'mirror'
            ? '镜像对称（预览绿色虚线）'
            : activeOp === 'rect_pattern'
              ? '矩形阵列'
              : activeOp === 'circular_pattern'
                ? '圆形/法兰均布阵列'
                : activeOp === 'offset'
                  ? '等距偏移'
                  : '移动 / 旋转图元'}
        </span>
        <button
          type="button"
          onClick={() => setActiveOp('none')}
          className="text-[11px] text-slate-400 hover:text-slate-700"
        >
          关闭
        </button>
      </div>

      {activeOp === 'mirror' && (
        <div className="space-y-2">
          <div className="grid grid-cols-2 gap-1">
            <button
              type="button"
              onClick={() => setMirrorPickStage('elements')}
              className={`h-7 px-1.5 rounded text-[11px] font-medium border ${
                mirrorPickStage === 'elements'
                  ? 'bg-blue-600 border-blue-600 text-white'
                  : 'bg-slate-50 border-slate-200 text-slate-700'
              }`}
            >
              1. 选元素 ({mirrorSourceIds.length})
            </button>
            <button
              type="button"
              onClick={() => setMirrorPickStage('axis')}
              className={`h-7 px-1.5 rounded text-[11px] font-medium border ${
                mirrorPickStage === 'axis'
                  ? 'bg-amber-600 border-amber-600 text-white'
                  : 'bg-slate-50 border-slate-200 text-slate-700'
              }`}
            >
              2. 选中心线/轴
            </button>
          </div>
          <p className="text-[11px] text-slate-500 leading-snug">
            {mirrorPickStage === 'elements'
              ? '在画布上点击要镜像的图元（圆/矩形/槽/直线），可多选。'
              : '在画布上直接点击任意中心线或直线作为对称轴，或点下方预设轴：'}
          </p>
          <div className="flex flex-wrap gap-1">
            <button
              type="button"
              onClick={() => setMirrorAxisId('axis_v_center')}
              className={`px-2 py-0.5 rounded text-[11px] border ${
                mirrorAxisId === 'axis_v_center' ? 'bg-amber-50 border-amber-400 text-amber-800 font-medium' : 'border-slate-200 text-slate-600'
              }`}
            >
              竖直中轴 (X={round1(lx / 2)})
            </button>
            <button
              type="button"
              onClick={() => setMirrorAxisId('axis_h_center')}
              className={`px-2 py-0.5 rounded text-[11px] border ${
                mirrorAxisId === 'axis_h_center' ? 'bg-amber-50 border-amber-400 text-amber-800 font-medium' : 'border-slate-200 text-slate-600'
              }`}
            >
              水平中轴 (Y={round1(ly / 2)})
            </button>
            {sketches
              .filter((s) => s.kind === 'centerline' || s.kind === 'line')
              .map((cl) => (
                <button
                  key={cl.id}
                  type="button"
                  onClick={() => setMirrorAxisId(cl.id)}
                  className={`px-2 py-0.5 rounded text-[11px] border truncate max-w-[120px] ${
                    mirrorAxisId === cl.id ? 'bg-amber-50 border-amber-400 text-amber-800 font-medium' : 'border-slate-200 text-slate-600'
                  }`}
                >
                  {cl.label || cl.id}
                </button>
              ))}
          </div>
          <div className="text-[11px] text-emerald-700 bg-emerald-50 border border-emerald-200 rounded px-2 py-1">
            当前轴：{resolvedMirrorAxis.label} · 预览 {opPreviewEntities.length} 个镜像件
          </div>
        </div>
      )}

      {activeOp === 'rect_pattern' && (
        <div className="space-y-1.5">
          {selectedEntities.length === 0 && (
            <p className="text-[11px] text-amber-700 bg-amber-50 border border-amber-200 rounded px-2 py-1">
              请先在画布点击要阵列的图元（圆/矩形/槽）。
            </p>
          )}
          <div className="grid grid-cols-2 gap-1.5">
            <label>
              <span className="text-[11px] text-slate-500">X 方向数量</span>
              <input type="number" min={1} max={12} value={rectPatOpts.nx} onChange={(e) => setRectPatOpts({ ...rectPatOpts, nx: Math.max(1, Number(e.target.value) || 1) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
            <label>
              <span className="text-[11px] text-slate-500">Y 方向数量</span>
              <input type="number" min={1} max={12} value={rectPatOpts.ny} onChange={(e) => setRectPatOpts({ ...rectPatOpts, ny: Math.max(1, Number(e.target.value) || 1) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
            <label>
              <span className="text-[11px] text-slate-500">X 间距 (mm)</span>
              <input type="number" step={1} value={rectPatOpts.dx} onChange={(e) => setRectPatOpts({ ...rectPatOpts, dx: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
            <label>
              <span className="text-[11px] text-slate-500">Y 间距 (mm)</span>
              <input type="number" step={1} value={rectPatOpts.dy} onChange={(e) => setRectPatOpts({ ...rectPatOpts, dy: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
          </div>
          <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-700 cursor-pointer">
            <input type="checkbox" checked={rectPatOpts.symmetric} onChange={(e) => setRectPatOpts({ ...rectPatOpts, symmetric: e.target.checked })} />
            <span>以原图元为中心双向对称阵列</span>
          </label>
        </div>
      )}

      {activeOp === 'circular_pattern' && (
        <div className="space-y-1.5">
          {selectedEntities.length === 0 && (
            <p className="text-[11px] text-amber-700 bg-amber-50 border border-amber-200 rounded px-2 py-1">
              请先点击一个偏心图元（例如圆）作为法兰首孔。
            </p>
          )}
          <div className="grid grid-cols-2 gap-1.5">
            <label>
              <span className="text-[11px] text-slate-500">圆周数量</span>
              <input type="number" min={2} max={24} value={circPatOpts.count} onChange={(e) => setCircPatOpts({ ...circPatOpts, count: Math.max(2, Number(e.target.value) || 2) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
            <label>
              <span className="text-[11px] text-slate-500">总角度 (°)</span>
              <input type="number" min={15} max={360} step={15} value={circPatOpts.totalAngleDeg} onChange={(e) => setCircPatOpts({ ...circPatOpts, totalAngleDeg: Number(e.target.value) || 360 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
            <label>
              <span className="text-[11px] text-slate-500">旋转中心 X</span>
              <input type="number" step={0.5} value={circPatOpts.cx} onChange={(e) => setCircPatOpts({ ...circPatOpts, cx: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
            <label>
              <span className="text-[11px] text-slate-500">旋转中心 Y</span>
              <input type="number" step={0.5} value={circPatOpts.cy} onChange={(e) => setCircPatOpts({ ...circPatOpts, cy: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
          </div>
        </div>
      )}

      {activeOp === 'offset' && (
        <div className="space-y-1.5">
          <div className="text-[11px] text-slate-500">
            {selectedEntities.length > 0
              ? `对已选 ${selectedEntities.length} 个图元做等距偏移（负值内缩 / 正值外扩）`
              : '未选图元时将直接对零件外框做等距偏移（快速画内型腔草图）'}
          </div>
          <label className="block">
            <span className="text-[11px] text-slate-500">偏移距离 (mm)</span>
            <input type="number" step={1} value={offsetDist} onChange={(e) => setOffsetDist(Number(e.target.value) || 0)} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
          </label>
        </div>
      )}

      {activeOp === 'move_rotate' && (
        <div className="space-y-1.5">
          <div className="grid grid-cols-3 gap-1">
            <label>
              <span className="text-[11px] text-slate-500">ΔX</span>
              <input type="number" step={1} value={moveRotOpts.dx} onChange={(e) => setMoveRotOpts({ ...moveRotOpts, dx: Number(e.target.value) || 0 })} className="w-full h-7 px-1 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
            <label>
              <span className="text-[11px] text-slate-500">ΔY</span>
              <input type="number" step={1} value={moveRotOpts.dy} onChange={(e) => setMoveRotOpts({ ...moveRotOpts, dy: Number(e.target.value) || 0 })} className="w-full h-7 px-1 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
            <label>
              <span className="text-[11px] text-slate-500">旋转 °</span>
              <input type="number" step={15} value={moveRotOpts.angleDeg} onChange={(e) => setMoveRotOpts({ ...moveRotOpts, angleDeg: Number(e.target.value) || 0 })} className="w-full h-7 px-1 rounded border border-slate-300 num-mono text-[11px]" />
            </label>
          </div>
          <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-700 cursor-pointer">
            <input type="checkbox" checked={moveRotOpts.copy} onChange={(e) => setMoveRotOpts({ ...moveRotOpts, copy: e.target.checked })} />
            <span>保留原图元（复制移动/旋转）</span>
          </label>
        </div>
      )}

      <div className="flex items-center gap-1.5 pt-1">
        <button
          type="button"
          disabled={opPreviewEntities.length === 0}
          onClick={onConfirm}
          className="flex-1 h-7 rounded bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-300 text-white text-[11px] font-semibold"
        >
          确认生成 ({opPreviewEntities.length})
        </button>
        <button
          type="button"
          onClick={() => setActiveOp('none')}
          className="h-7 px-2.5 rounded border border-slate-300 text-slate-600 hover:bg-slate-100 text-[11px]"
        >
          取消
        </button>
      </div>
    </div>
  );
};
