import React from 'react';
import {
  Check,
  CheckSquare,
  Circle,
  Crosshair,
  Download,
  FlipHorizontal2,
  Grid2x2,
  Hexagon,
  LocateFixed,
  Maximize2,
  Minus,
  MousePointer2,
  MousePointerClick,
  Move,
  Orbit,
  Pentagon,
  RectangleHorizontal,
  Redo2,
  Ruler,
  Scissors,
  Slash,
  Spline,
  Square,
  Undo2,
  Upload,
} from 'lucide-react';
import { exportSketchDxf, importSketchDxf } from '../../api/client';
import type { PartModel, SketchConstraint, SketchEntity, SketchPlaneContext } from '../../types/cnc';
import type { SketchOpModeLocal } from './SketchOpPanel';

export type SketchToolLocal =
  | 'select'
  | 'line'
  | 'arc'
  | 'centerline'
  | 'rect'
  | 'circle'
  | 'slot'
  | 'polygon'
  | 'reg_poly'
  | 'dimension'
  | 'fillet_2d'
  | 'chamfer_2d'
  | 'trim';

interface SketchToolbarProps {
  part: PartModel;
  sketches: SketchEntity[];
  sketchPlane?: SketchPlaneContext | null;
  hAxis: string;
  vAxis: string;
  lx: number;
  ly: number;
  tool: SketchToolLocal;
  setTool: (t: SketchToolLocal) => void;
  activeOp: SketchOpModeLocal;
  setActiveOp: (op: SketchOpModeLocal) => void;
  regPolySides: number;
  selectedIds: string[];
  undoCount: number;
  redoCount: number;
  autoExitOnExtrude: boolean;
  setAutoExitOnExtrude: (v: boolean) => void;
  sketchFilletSize: number;
  setSketchFilletSize: (v: number) => void;
  sketchChamferSize: number;
  setSketchChamferSize: (v: number) => void;
  multiSelectMode: boolean;
  setMultiSelectMode: React.Dispatch<React.SetStateAction<boolean>>;
  snapStep: number;
  setSnapStep: (v: number) => void;
  dxfFileRef: React.RefObject<HTMLInputElement>;
  onResetDrawDrafts: () => void;
  onApplyConstraint: (kind: SketchConstraint['kind']) => void;
  onUndo: () => void;
  onRedo: () => void;
  onExitSketch: () => void;
  onOpenOpPanel: (op: SketchOpModeLocal) => void;
  onCommitSketches: (next: SketchEntity[]) => void;
  onAddCrossCenterlines: () => void;
  onFitView: () => void;
  onChangePart: (next: PartModel) => void;
  onChangeEdgeChamfer: (c: number) => void;
  showToast: (msg: string) => void;
}

/** 2D 草图顶部双排紧凑 CAD 工具栏（浅冷灰配色，含绘图/约束/修改/DXF/外边倒角）。 */
export const SketchToolbar: React.FC<SketchToolbarProps> = ({
  part,
  sketches,
  sketchPlane,
  hAxis,
  vAxis,
  lx,
  ly,
  tool,
  setTool,
  activeOp,
  setActiveOp,
  regPolySides,
  selectedIds,
  undoCount,
  redoCount,
  autoExitOnExtrude,
  setAutoExitOnExtrude,
  sketchFilletSize,
  setSketchFilletSize,
  sketchChamferSize,
  setSketchChamferSize,
  multiSelectMode,
  setMultiSelectMode,
  snapStep,
  setSnapStep,
  dxfFileRef,
  onResetDrawDrafts,
  onApplyConstraint,
  onUndo,
  onRedo,
  onExitSketch,
  onOpenOpPanel,
  onCommitSketches,
  onAddCrossCenterlines,
  onFitView,
  onChangePart,
  onChangeEdgeChamfer,
  showToast,
}) => (
  <div className="bg-[#eef2f7] border-b border-slate-300/80 text-slate-800 shrink-0">
    {/* 第一排：核心绘图工具 + 撤销/重做 + 完成草图 */}
    <div className="px-2 py-1 flex items-center justify-between gap-1.5">
      <div className="flex flex-wrap items-center gap-0.5 min-w-0">
        <span className="px-1.5 py-0.5 rounded bg-blue-50 border border-blue-200 text-blue-700 text-[11px] font-semibold mr-0.5">
          2D 草图
        </span>
        {sketchPlane && (
          <span
            title={`当前草图基准面：${sketchPlane.label}（Z=${sketchPlane.zOffset}mm）`}
            className="px-1.5 py-0.5 rounded bg-white border border-slate-300 text-slate-700 text-[11px] font-medium mr-0.5 max-w-[160px] truncate"
          >
            面：{sketchPlane.label}
            {sketchPlane.planeWidth && sketchPlane.planeHeight
              ? ` · ${sketchPlane.planeWidth}×${sketchPlane.planeHeight} (${hAxis}–${vAxis})`
              : ''}
          </span>
        )}
        {(
          [
            { id: 'select', label: '选择', icon: MousePointer2 },
            { id: 'line', label: '直线', icon: Slash },
            { id: 'arc', label: '圆弧(A)', icon: Spline },
            { id: 'centerline', label: '中心线', icon: Minus },
            { id: 'rect', label: '矩形', icon: Square },
            { id: 'circle', label: '圆', icon: Circle },
            { id: 'slot', label: '直槽', icon: RectangleHorizontal },
            { id: 'polygon', label: '多边形', icon: Hexagon },
            { id: 'reg_poly', label: `正${regPolySides}边形`, icon: Pentagon },
            { id: 'dimension', label: '尺寸(D)', icon: Ruler },
          ] as Array<{ id: SketchToolLocal; label: string; icon: React.ComponentType<{ className?: string }> }>
        ).map((item) => {
          const Icon = item.icon;
          const active = tool === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                setTool(item.id);
                setActiveOp('none');
                onResetDrawDrafts();
              }}
              className={`h-6 px-1.5 rounded text-[11px] font-medium inline-flex items-center gap-1 transition-colors whitespace-nowrap ${
                active ? 'bg-[#2563eb] text-white shadow-sm' : 'text-slate-700 hover:bg-white hover:text-slate-900'
              }`}
            >
              <Icon className="w-3 h-3" />
              <span>{item.label}</span>
            </button>
          );
        })}
        <select
          aria-label="草图几何约束"
          title="先选图元：固定/水平/垂直选1个；其余选2个图元（SolveSpace 联立求解）"
          className="h-6 px-1.5 rounded bg-white border border-slate-300 text-slate-700 text-[11px]"
          value=""
          onChange={(e) => {
            const v = e.target.value;
            e.target.value = '';
            if (v) onApplyConstraint(v as SketchConstraint['kind']);
          }}
        >
          <option value="">约束…</option>
          <option value="fix">固定</option>
          <option value="horizontal">水平</option>
          <option value="vertical">垂直</option>
          <option value="parallel">平行</option>
          <option value="perpendicular">垂直90°</option>
          <option value="equal_length">等长</option>
          <option value="concentric">同心</option>
          <option value="coincident">重合</option>
          <option value="midpoint">中点重合</option>
          <option value="tangent">相切</option>
        </select>
      </div>

      <div className="flex items-center gap-1.5 shrink-0">
        <div className="flex items-center gap-0.5">
          <button
            type="button"
            disabled={undoCount === 0}
            onClick={onUndo}
            title="撤销草图操作 (Ctrl/Cmd+Z)"
            className="h-6 w-6 rounded bg-white border border-slate-300 hover:bg-slate-100 disabled:opacity-35 text-slate-700 flex items-center justify-center"
          >
            <Undo2 className="w-3 h-3" />
          </button>
          <button
            type="button"
            disabled={redoCount === 0}
            onClick={onRedo}
            title="重做草图操作 (Ctrl/Cmd+Shift+Z)"
            className="h-6 w-6 rounded bg-white border border-slate-300 hover:bg-slate-100 disabled:opacity-35 text-slate-700 flex items-center justify-center"
          >
            <Redo2 className="w-3 h-3" />
          </button>
        </div>
        <label
          title="勾选后：点击「拉伸为零件本体 / 拉伸切除 / 拉伸凸台」后立即切回 3D 查看实体效果"
          className="hidden lg:inline-flex items-center gap-1 text-[11px] text-slate-600 cursor-pointer select-none whitespace-nowrap"
        >
          <input
            type="checkbox"
            checked={autoExitOnExtrude}
            onChange={(e) => setAutoExitOnExtrude(e.target.checked)}
            className="accent-emerald-500 rounded"
          />
          <span>拉伸后回3D</span>
        </label>
        <button
          type="button"
          onClick={onExitSketch}
          className="h-6 px-2.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-semibold inline-flex items-center gap-1 shadow-sm shrink-0 whitespace-nowrap"
        >
          <Check className="w-3 h-3" />
          <span>完成草图 · 回 3D</span>
        </button>
      </div>
    </div>

    {/* 第二排：修改与阵列工具 */}
    <div className="px-2 py-1 bg-[#f6f8fb] border-t border-slate-200 flex flex-wrap items-center justify-between gap-1.5 text-[11px]">
      <div className="flex flex-wrap items-center gap-1">
        {(
          [
            { id: 'mirror', label: '镜像', icon: FlipHorizontal2, tip: '交互式镜像：先选镜像元素，再在画布点击任意中心线或直线作为对称轴' },
            { id: 'rect_pattern', label: '矩形阵列', icon: Grid2x2, tip: '按行/列间距生成矩形孔/槽阵列' },
            { id: 'circular_pattern', label: '圆形阵列', icon: Orbit, tip: '围绕中心做法兰盘圆周均布阵列' },
            { id: 'offset', label: '偏移', icon: Maximize2, tip: '对选中矩形/圆/多边形或零件外框内外等距偏移' },
            { id: 'move_rotate', label: '移动/旋转', icon: Move, tip: '精确按数值平移或旋转图元（支持复制）' },
          ] as Array<{ id: SketchOpModeLocal; label: string; icon: React.ComponentType<{ className?: string }>; tip: string }>
        ).map((op) => {
          const Icon = op.icon;
          const isAct = activeOp === op.id;
          return (
            <button
              key={op.id}
              type="button"
              title={op.tip}
              onClick={() => onOpenOpPanel(op.id)}
              className={`h-6 px-1.5 rounded inline-flex items-center gap-1 transition-colors whitespace-nowrap ${
                isAct ? 'bg-[#2563eb] text-white font-medium' : 'bg-white border border-slate-200 hover:bg-slate-100 text-slate-700'
              }`}
            >
              <Icon className="w-3 h-3" />
              <span>{op.label}</span>
            </button>
          );
        })}

        <div className="h-3.5 w-px bg-slate-300 mx-0.5" />

        <div className="inline-flex items-center rounded bg-white border border-slate-200 overflow-hidden">
          <button
            type="button"
            title="草图圆角 (F)：单击矩形/多边形单个顶点，或依次单击两条相交直线生成相切圆弧"
            onClick={() => {
              const next = tool === 'fillet_2d' ? 'select' : 'fillet_2d';
              setTool(next);
              setActiveOp('none');
              onResetDrawDrafts();
              if (next === 'fillet_2d') showToast(`草图圆角 R${sketchFilletSize}：点绿色顶点，或依次点两条直线`);
            }}
            className={`h-6 px-1.5 inline-flex items-center gap-1 whitespace-nowrap ${
              tool === 'fillet_2d' ? 'bg-emerald-600 text-white font-semibold' : 'text-emerald-700 hover:bg-emerald-50'
            }`}
          >
            <Spline className="w-3 h-3" />
            <span>草图圆角R</span>
          </button>
          <input
            type="number"
            min={0.5}
            max={60}
            step={0.5}
            value={sketchFilletSize}
            onChange={(e) => setSketchFilletSize(Math.max(0.5, Number(e.target.value) || 2))}
            title="草图单角/两线圆角半径 R (mm)"
            className="w-9 h-6 bg-slate-50 text-right pr-1 num-mono text-emerald-700 text-[11px] focus:outline-none border-l border-slate-200"
          />
        </div>

        <div className="inline-flex items-center rounded bg-white border border-slate-200 overflow-hidden">
          <button
            type="button"
            title="草图倒斜角：单击矩形/多边形单个顶点，或依次单击两条相交直线生成 45° 斜角"
            onClick={() => {
              const next = tool === 'chamfer_2d' ? 'select' : 'chamfer_2d';
              setTool(next);
              setActiveOp('none');
              onResetDrawDrafts();
              if (next === 'chamfer_2d') showToast(`草图倒斜角 C${sketchChamferSize}：点绿色顶点，或依次点两条直线`);
            }}
            className={`h-6 px-1.5 inline-flex items-center gap-1 whitespace-nowrap ${
              tool === 'chamfer_2d' ? 'bg-amber-600 text-white font-semibold' : 'text-amber-700 hover:bg-amber-50'
            }`}
          >
            <span>倒斜角C</span>
          </button>
          <input
            type="number"
            min={0.5}
            max={40}
            step={0.5}
            value={sketchChamferSize}
            onChange={(e) => setSketchChamferSize(Math.max(0.5, Number(e.target.value) || 1))}
            title="草图倒斜角距离 C (mm)"
            className="w-8 h-6 bg-slate-50 text-right pr-1 num-mono text-slate-900 text-[11px] focus:outline-none border-l border-slate-200"
          />
        </div>

        <button
          type="button"
          onClick={() => {
            const next = tool === 'trim' ? 'select' : 'trim';
            setTool(next);
            setActiveOp('none');
            onResetDrawDrafts();
            if (next === 'trim') showToast('剪刀修剪 (T)：单击直线多余线段按交点剪断');
          }}
          title="剪刀修剪 (T)：单击相交线段的多余部分将其剪除"
          className={`h-6 px-1.5 rounded inline-flex items-center gap-1 whitespace-nowrap ${
            tool === 'trim' ? 'bg-rose-600 text-white font-semibold' : 'bg-white border border-rose-200 hover:bg-rose-50 text-rose-700'
          }`}
        >
          <Scissors className="w-3 h-3" />
          <span>修剪</span>
        </button>

        <button
          type="button"
          disabled={selectedIds.length === 0}
          onClick={() => {
            if (selectedIds.length === 0) return;
            const picked = sketches.filter((s) => selectedIds.includes(s.id));
            const allConst = picked.every((s) => Boolean(s.construction));
            onCommitSketches(sketches.map((s) => (selectedIds.includes(s.id) ? { ...s, construction: !allConst } : s)));
            showToast(!allConst ? '已切换为构造辅助线（虚线，不参与拉伸）' : '已恢复为实线轮廓');
          }}
          title="构造线切换 (X)：选中图元后在「实线轮廓 ↔ 虚线构造辅助线」间切换"
          className="h-6 px-1.5 rounded bg-white border border-slate-200 hover:bg-slate-100 disabled:opacity-35 text-slate-700 inline-flex items-center gap-1 whitespace-nowrap"
        >
          <span>构造线(X)</span>
        </button>

        <button
          type="button"
          onClick={onAddCrossCenterlines}
          title="在零件正中心一键添加水平+竖直十字中心线"
          className="h-6 px-1.5 rounded bg-white border border-slate-200 hover:bg-amber-50 text-amber-700 inline-flex items-center gap-1 whitespace-nowrap"
        >
          <Crosshair className="w-3 h-3" />
          <span>+十字线</span>
        </button>

        <div className="h-3.5 w-px bg-slate-300 mx-0.5" />
        <input
          ref={dxfFileRef}
          type="file"
          accept=".dxf"
          className="hidden"
          onChange={async (e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (!file) return;
            try {
              const res = await importSketchDxf(file);
              const added = res.entities || [];
              if (added.length === 0) {
                showToast('DXF 文件里未解析到支持的图元（LINE/CIRCLE/ARC/LWPOLYLINE）');
                return;
              }
              onCommitSketches([...sketches, ...added]);
              showToast(`已导入 ${added.length} 个 DXF 图元`);
            } catch (err) {
              showToast(err instanceof Error ? err.message : '导入 DXF 失败');
            }
          }}
        />
        <button
          type="button"
          onClick={() => dxfFileRef.current?.click()}
          title="从本地导入标准 .dxf 图纸（基于 ezdxf）"
          className="h-6 px-1.5 rounded bg-white border border-slate-200 hover:bg-slate-100 text-slate-700 inline-flex items-center gap-1 whitespace-nowrap"
        >
          <Upload className="w-3 h-3 text-slate-500" />
          <span>导入DXF</span>
        </button>
        <button
          type="button"
          disabled={sketches.length === 0}
          onClick={async () => {
            try {
              const blob = await exportSketchDxf({ ...part, sketch_entities: sketches });
              const url = URL.createObjectURL(blob);
              const a = document.createElement('a');
              a.href = url;
              a.download = `${part.id || 'aicnc'}_sketch.dxf`;
              a.click();
              URL.revokeObjectURL(url);
              showToast(`已导出 ${sketches.length} 个草图图元为 .dxf`);
            } catch (err) {
              showToast(err instanceof Error ? err.message : '导出 DXF 失败');
            }
          }}
          title="将当前 2D 草图导出为标准 R2010 .dxf 文件（可用 CAD / 激光切割软件打开）"
          className="h-6 px-1.5 rounded bg-white border border-slate-200 hover:bg-slate-100 disabled:opacity-35 text-slate-700 inline-flex items-center gap-1 whitespace-nowrap"
        >
          <Download className="w-3 h-3 text-slate-500" />
          <span>导出DXF</span>
        </button>

        <button
          type="button"
          onClick={() => setMultiSelectMode((v) => !v)}
          title="开启后连续点击多个草图图元即可批量镜像、阵列或一次拉伸切除"
          className={`h-6 px-1.5 rounded inline-flex items-center gap-1 whitespace-nowrap ${
            multiSelectMode ? 'bg-[#2563eb] text-white' : 'bg-white border border-slate-200 hover:bg-slate-100 text-slate-700'
          }`}
        >
          {multiSelectMode ? <CheckSquare className="w-3 h-3" /> : <MousePointerClick className="w-3 h-3" />}
          <span>{multiSelectMode ? '多选中' : '多选'}</span>
        </button>

        <button
          type="button"
          onClick={onFitView}
          title="适应画布居中显示（支持触控板两指平移、双指捏合缩放、按住空格+左键拖动平移）"
          className="h-6 px-1.5 rounded bg-white border border-slate-200 hover:bg-slate-100 text-slate-700 inline-flex items-center gap-1 whitespace-nowrap"
        >
          <LocateFixed className="w-3 h-3" />
          <span>居中</span>
        </button>

        <select
          value={snapStep}
          onChange={(e) => setSnapStep(Number(e.target.value))}
          title="网格捕捉步距"
          className="h-6 px-1 rounded bg-white border border-slate-200 text-[11px] text-slate-700"
        >
          <option value={0.5}>捕捉 0.5mm</option>
          <option value={1}>捕捉 1mm</option>
          <option value={5}>捕捉 5mm</option>
        </select>
      </div>

      <div className="flex items-center gap-1.5">
        <label className="inline-flex items-center gap-1 text-slate-700 bg-white border border-slate-200 rounded px-1.5 h-6">
          <span>外倒圆R</span>
          <input
            type="number"
            min={0}
            max={Math.min(lx, ly) * 0.25}
            step={0.5}
            value={part.edge_fillet ?? 0}
            onChange={(e) => onChangePart({ ...part, edge_fillet: Math.max(0, Number(e.target.value) || 0), corner_fillets: {} })}
            className="w-9 bg-transparent text-right num-mono text-slate-900 focus:outline-none"
          />
        </label>
        <label className="inline-flex items-center gap-1 text-slate-700 bg-white border border-slate-200 rounded px-1.5 h-6">
          <span>外倒斜角C</span>
          <input
            type="number"
            min={0}
            max={3.5}
            step={0.2}
            value={part.edge_chamfer ?? 0}
            onChange={(e) => onChangeEdgeChamfer(Number(e.target.value) || 0)}
            className="w-9 bg-transparent text-right num-mono text-slate-900 focus:outline-none"
          />
        </label>
      </div>
    </div>
  </div>
);
