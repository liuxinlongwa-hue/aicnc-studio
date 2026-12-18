import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  CornerDownLeft,
  Loader2,
  PencilRuler,
  ScanSearch,
  ShieldAlert,
  Undo2,
  X,
  Zap,
} from 'lucide-react';
import type {
  FeatureItem,
  FeaturePatch,
  FeatureReviewResponse,
  SelectedGeomRef,
} from '../types/cnc';

interface SelectionAIBarProps {
  selectedFeatures: FeatureItem[];
  selectedGeomRefs?: SelectedGeomRef[];
  onClearSelection: () => void;
  onOpenSketchOnFace?: (faceRef: SelectedGeomRef) => void;
  onArrayFeatures?: (opts: { axis: 'x' | 'y'; count: number; spacing: number }) => void;
  onCircularArrayFeatures?: (opts: { cx: number; cy: number; count: number; totalAngle: number }) => void;
  partCenter?: { x: number; y: number };
  onMirrorFeatures?: (axis: 'x' | 'y') => void;
  onDuplicateFeatures?: () => void;
  onSetThreadSpec?: (spec: string | null) => void;
  onSetPocketStrategy?: (strategy: 'ring' | 'adaptive') => void;
  onReviewOrModify: (prompt: string, mode: 'review' | 'modify') => Promise<void>;
  reviewResult: FeatureReviewResponse | null;
  applied?: boolean;
  autoApplyAI?: boolean;
  onToggleAutoApplyAI?: () => void;
  loading: boolean;
  onApplyPatches: (patches: FeaturePatch[]) => void;
  canUndo: boolean;
  onUndo: () => void;
}

function formatPatchValue(val: unknown): string {
  if (val == null) return '—';
  if (typeof val === 'boolean') return val ? '是' : '否';
  if (typeof val === 'string' || typeof val === 'number') return String(val);
  if (typeof val === 'object') {
    const obj = val as Record<string, unknown>;
    // 新增特征预览
    if (obj.type && obj.name) {
      const dims = obj.diameter
        ? `Ø${obj.diameter}×深${obj.depth}`
        : obj.length && obj.width
          ? `${obj.length}×${obj.width}×深${obj.depth}`
          : `深${obj.depth ?? ''}`;
      return `${obj.name} (${dims})`;
    }
    // 局部倒角/圆角字典预览
    const keyMap: Record<string, string> = {
      fl: '左下',
      fr: '右下',
      br: '右上',
      bl: '左上',
      top_front: '前边',
      top_back: '后边',
      top_left: '左边',
      top_right: '右边',
      edge_outer_top_circle: '圆形顶边',
    };
    return Object.entries(obj)
      .map(([k, v]) => `${keyMap[k] ?? k}:${v}`)
      .join(' ');
  }
  return String(val);
}

export const SelectionAIBar: React.FC<SelectionAIBarProps> = ({
  selectedFeatures,
  selectedGeomRefs = [],
  onClearSelection,
  onOpenSketchOnFace,
  onArrayFeatures,
  onCircularArrayFeatures,
  partCenter,
  onMirrorFeatures,
  onDuplicateFeatures,
  onSetThreadSpec,
  onSetPocketStrategy,
  onReviewOrModify,
  reviewResult,
  applied = false,
  autoApplyAI = false,
  onToggleAutoApplyAI,
  loading,
  onApplyPatches,
  canUndo,
  onUndo,
}) => {
  const [prompt, setPrompt] = useState('');
  const [showDetail, setShowDetail] = useState(false);
  const [arrayOpen, setArrayOpen] = useState(false);
  const [arrayAxis, setArrayAxis] = useState<'x' | 'y'>('x');
  const [arrayCount, setArrayCount] = useState(3);
  const [arraySpacing, setArraySpacing] = useState(20);
  const [circOpen, setCircOpen] = useState(false);
  const [circCx, setCircCx] = useState(partCenter?.x ?? 0);
  const [circCy, setCircCy] = useState(partCenter?.y ?? 0);
  const [circCount, setCircCount] = useState(6);
  const [circTotal, setCircTotal] = useState(360);

  useEffect(() => {
    setShowDetail(false);
  }, [reviewResult, applied]);

  const totalSelected = selectedFeatures.length + selectedGeomRefs.length;
  if (totalSelected === 0) return null;

  const hasHole = selectedFeatures.some((f) => f.type === 'hole');
  const hasPocket = selectedFeatures.some((f) => f.type === 'pocket' || f.type === 'slot');
  const selectedFaces = selectedGeomRefs.filter((g) => g.kind === 'face');
  const selectedEdges = selectedGeomRefs.filter((g) => g.kind === 'edge');
  const selectedCorners = selectedGeomRefs.filter((g) => g.kind === 'corner');

  const hasHoleWallOrBottomFace = selectedFaces.some(
    (f) => f.id.startsWith('face_hole_wall_') || f.id.startsWith('face_hole_bottom_'),
  );
  const hasBlindHoleBottom = selectedFaces.some((f) => f.id.startsWith('face_hole_bottom_'));
  const hasPocketFace = selectedFaces.some(
    (f) => f.id.startsWith('face_pocket_') || f.id.startsWith('face_pocket_wall_'),
  );
  const hasPocketCorner = selectedCorners.some((c) => c.id.startsWith('corner_pocket_'));
  const hasOuterCorner = selectedCorners.some((c) => !c.id.startsWith('corner_pocket_'));

  const quickActions: Array<{ label: string; cmd: string; mode: 'review' | 'modify' }> = [
    { label: 'AI 识别与审查', cmd: '', mode: 'review' },
  ];
  if (hasOuterCorner) {
    quickActions.push({ label: '所选角倒 R6 圆角', cmd: '把选中的角倒 R6 圆角', mode: 'modify' });
    quickActions.push({ label: '所选角倒 R10 圆角', cmd: '把选中的角倒 R10 圆角', mode: 'modify' });
    quickActions.push({ label: '取消圆角恢复直角', cmd: '取消所选角的圆角恢复 90° 直角', mode: 'modify' });
  }
  if (hasPocketCorner) {
    quickActions.push({ label: '型腔内角改 R4', cmd: '把所选型腔内角改成 R4 避免小刀震刀', mode: 'modify' });
    quickActions.push({ label: '型腔内角改 R6', cmd: '把所选型腔内角改成 R6 圆角', mode: 'modify' });
  }
  if (selectedEdges.length > 0) {
    const hasHoleEdge = selectedEdges.some((e) => e.id.startsWith('edge_hole_'));
    const hasTopOuterEdge = selectedEdges.some((e) => !e.id.startsWith('edge_hole_'));
    if (hasTopOuterEdge) {
      quickActions.push({ label: '圆润圆角 R3', cmd: '把选中的边倒 R3 圆润圆角', mode: 'modify' });
      quickActions.push({ label: '圆润圆角 R2', cmd: '把选中的边倒 R2 圆润圆角', mode: 'modify' });
      quickActions.push({ label: '45°斜角 C1', cmd: '把选中的边倒 C1 斜角去毛刺', mode: 'modify' });
      quickActions.push({ label: '取消倒角/圆角', cmd: '取消所选边的倒角和圆角恢复锐边', mode: 'modify' });
    }
    if (hasHoleEdge) {
      quickActions.push({ label: '孔口圆角 R2', cmd: '给选中的圆孔孔口倒 R2 圆润圆角', mode: 'modify' });
      quickActions.push({ label: '孔口斜角 C1', cmd: '给选中的圆孔孔口倒 C1 沉头斜角', mode: 'modify' });
      if (!hasTopOuterEdge) {
        quickActions.push({ label: '取消孔口倒角', cmd: '取消所选圆孔的孔口倒角和圆角', mode: 'modify' });
      }
    }
  }
  if (hasHoleWallOrBottomFace) {
    quickActions.push({ label: '改为螺旋镗孔', cmd: '把选中的孔改为螺旋镗孔', mode: 'modify' });
    quickActions.push({ label: '孔口圆角 R2', cmd: '给选中的圆孔孔口倒 R2 圆润圆角', mode: 'modify' });
    quickActions.push({ label: '孔口斜角 C1', cmd: '给选中的圆孔孔口倒 C1 沉头斜角', mode: 'modify' });
    quickActions.push({ label: '孔径改 Ø16', cmd: '把选中孔的直径改成 16mm', mode: 'modify' });
    if (hasBlindHoleBottom) {
      quickActions.push({ label: '打穿为通孔', cmd: '把选中的盲孔打穿为通孔', mode: 'modify' });
    } else {
      quickActions.push({ label: '深改 15mm', cmd: '把选中孔的深度改成 15mm', mode: 'modify' });
    }
  } else if (hasPocketFace) {
    quickActions.push({ label: '精修余量 0.15mm', cmd: '把所选型腔侧壁余量改成 0.15mm', mode: 'modify' });
    quickActions.push({ label: '内 R 角放大 R4', cmd: '把所选型腔内 R 角改成 R4', mode: 'modify' });
  } else if (selectedFaces.length > 0) {
    const primaryFace = selectedFaces[0];
    const isSide = ['face_front', 'face_back', 'face_left', 'face_right'].includes(primaryFace.id);
    if (isSide) {
      quickActions.push({ label: '零件长度改 130mm', cmd: '把零件长度改成 130mm', mode: 'modify' });
      quickActions.push({ label: '零件宽度改 90mm', cmd: '把零件宽度改成 90mm', mode: 'modify' });
    } else {
      quickActions.push({ label: '顶四边 R3 圆角', cmd: '把顶部四条边倒 R3 圆润圆角', mode: 'modify' });
      quickActions.push({ label: '顶四边 C1 斜角', cmd: '把顶部四条边倒 C1 斜角去毛刺', mode: 'modify' });
      quickActions.push({ label: '中心掏 Ø16 深 10 盲孔', cmd: '在选中面中心掏一个直径 16 深度 10 的盲孔', mode: 'modify' });
    }
  }
  if (hasHole) {
    quickActions.push({ label: '改为螺旋镗孔', cmd: '把选中的孔改为螺旋镗孔', mode: 'modify' });
    quickActions.push({ label: '孔口圆角 R2', cmd: '给选中的圆孔孔口倒 R2 圆润圆角', mode: 'modify' });
    quickActions.push({ label: '孔口斜角 C1', cmd: '给选中的圆孔孔口倒 C1 沉头斜角', mode: 'modify' });
    quickActions.push({ label: '孔径改 Ø12', cmd: '把选中的孔直径改成 12mm 并使用螺旋镗孔', mode: 'modify' });
  }
  if (hasPocket) {
    quickActions.push({ label: '内 R 角放大至 R4', cmd: '把选中型腔的内 R 角改成 R4 避免换小刀震刀', mode: 'modify' });
    quickActions.push({ label: '精修余量 0.15mm', cmd: '把选中型腔侧壁余量改成 0.15mm', mode: 'modify' });
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cur = prompt;
    if (cur.trim()) setPrompt('');
    onReviewOrModify(cur, cur.trim() ? 'modify' : 'review');
  };

  const geomBadgeStyle = (kind: SelectedGeomRef['kind']) => {
    if (kind === 'face') return 'bg-cyan-500/20 border-cyan-400/45 text-cyan-100';
    if (kind === 'edge') return 'bg-amber-500/20 border-amber-400/45 text-amber-100';
    return 'bg-emerald-500/20 border-emerald-400/45 text-emerald-100';
  };
  const geomKindTag = (kind: SelectedGeomRef['kind']) =>
    kind === 'face' ? '面' : kind === 'edge' ? '边' : '角';

  return (
    <div
      id="tour-selection-ai"
      className="absolute bottom-11 left-1/2 -translate-x-1/2 z-20 w-[min(760px,calc(100%-24px))] bg-white/98 backdrop-blur border border-[#c8d0dc] rounded-md shadow-2xl overflow-hidden"
    >
      {/* 头部：深石墨工作站顶条 + 已选面/边/角/部位芯片 + 撤销 + 关闭 */}
      <div className="px-3 py-2 bg-[#181b20] text-slate-100 border-b border-[#2b303a] flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 flex-wrap min-w-0">
          <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-white shrink-0">
            <ScanSearch className="w-3.5 h-3.5 text-blue-400" />
            已选 {totalSelected} 项：
          </span>
          {selectedGeomRefs.slice(0, 5).map((g) => (
            <span
              key={g.id}
              className={`px-1.5 py-0.5 rounded border text-[10.5px] font-medium truncate max-w-[175px] ${geomBadgeStyle(g.kind)}`}
            >
              {geomKindTag(g.kind)} · {g.label}
            </span>
          ))}
          {selectedFeatures.slice(0, 4).map((f) => (
            <span
              key={f.id}
              className="px-1.5 py-0.5 rounded bg-[#2563eb]/25 border border-blue-400/40 text-blue-100 text-[10.5px] font-medium truncate max-w-[160px]"
            >
              {f.name}
            </span>
          ))}
          {totalSelected > 9 && (
            <span className="text-[10.5px] text-slate-400">+{totalSelected - 9}</span>
          )}
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {onToggleAutoApplyAI && (
            <button
              type="button"
              onClick={onToggleAutoApplyAI}
              title={autoApplyAI ? '已开启直接生效：修改指令立即更新 3D 模型与刀路，无需再次确认' : '已切换为先出方案再手动确认'}
              className={`flex items-center gap-1 px-2 py-0.5 rounded text-[10.5px] font-medium border transition-colors ${
                autoApplyAI
                  ? 'bg-emerald-500/20 border-emerald-400/50 text-emerald-200'
                  : 'bg-[#262b34] border-slate-600 text-slate-400 hover:text-slate-200'
              }`}
            >
              <Zap className="w-3 h-3" />
              <span>直接生效</span>
            </button>
          )}
          {canUndo && (
            <button
              type="button"
              onClick={onUndo}
              className="flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-medium text-slate-300 hover:bg-[#262b34] hover:text-white"
              title="撤销上一次修改 (⌘/Ctrl+Z)"
            >
              <Undo2 className="w-3 h-3" />
              撤销
            </button>
          )}
          <button
            type="button"
            onClick={onClearSelection}
            className="p-1 rounded text-slate-400 hover:text-white hover:bg-[#262b34]"
            aria-label="取消选中"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* 快捷操作（含选面新建草图） + 白话 AI 指令输入 */}
      <div className="p-3 space-y-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {selectedFaces.length === 1 && onOpenSketchOnFace && (
            <button
              type="button"
              onClick={() => onOpenSketchOnFace(selectedFaces[0])}
              className="px-2.5 py-1 rounded-md text-xs font-semibold border border-cyan-600 bg-cyan-600 hover:bg-cyan-700 text-white inline-flex items-center gap-1 shadow-sm transition-colors"
              title="像 Fusion 360 一样，在当前选中的面上直接建立 2D 草图并拉伸掏空/建凸台"
            >
              <PencilRuler className="w-3.5 h-3.5" />
              <span>在此面新建 2D 草图</span>
            </button>
          )}
          {quickActions.slice(0, 6).map((qa) => (
            <button
              key={qa.label}
              type="button"
              disabled={loading}
              onClick={() => onReviewOrModify(qa.cmd, qa.mode)}
              className={`px-2.5 py-1 rounded-md text-xs font-medium border transition-colors ${
                qa.mode === 'review'
                  ? 'bg-slate-900 border-slate-900 text-white hover:bg-slate-800'
                  : 'bg-white border-slate-200 text-slate-700 hover:border-blue-300 hover:text-blue-800 hover:bg-blue-50/50'
              }`}
            >
              {qa.label}
            </button>
          ))}
        </div>

        {(onArrayFeatures || onMirrorFeatures || onDuplicateFeatures || onSetThreadSpec || onSetPocketStrategy || onCircularArrayFeatures) &&
          selectedFeatures.some((f) => f.type !== 'top_face') && (
            <div className="rounded-md border border-slate-200 bg-slate-50/70 px-2 py-1.5 space-y-1.5">
              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                <span className="text-[10.5px] text-slate-500 font-medium">批量改特征：</span>
                {onArrayFeatures && (
                  <button
                    type="button"
                    onClick={() => setArrayOpen((v) => !v)}
                    className={`px-2 py-0.5 rounded border text-[10.5px] font-medium transition-colors ${
                      arrayOpen
                        ? 'bg-[#181b20] border-[#181b20] text-white'
                        : 'bg-white border-slate-200 text-slate-700 hover:border-blue-300 hover:text-blue-800'
                    }`}
                    title="把选中的特征沿 X 或 Y 等距复制 N 个"
                  >
                    阵列…
                  </button>
                )}
                {onCircularArrayFeatures && (
                  <button
                    type="button"
                    onClick={() => setCircOpen((v) => !v)}
                    className={`px-2 py-0.5 rounded border text-[10.5px] font-medium transition-colors ${
                      circOpen
                        ? 'bg-[#181b20] border-[#181b20] text-white'
                        : 'bg-white border-slate-200 text-slate-700 hover:border-blue-300 hover:text-blue-800'
                    }`}
                    title="绕一个中心把选中特征按角度均布（例如 6 个孔均布在 Ø56 分度圆上）"
                  >
                    圆形阵列…
                  </button>
                )}
                {onMirrorFeatures && (
                  <>
                    <button
                      type="button"
                      onClick={() => onMirrorFeatures('x')}
                      className="px-2 py-0.5 rounded border border-slate-200 bg-white text-slate-700 text-[10.5px] font-medium hover:border-blue-300 hover:text-blue-800"
                      title="关于零件竖直中线左右镜像一份"
                    >
                      左右镜像
                    </button>
                    <button
                      type="button"
                      onClick={() => onMirrorFeatures('y')}
                      className="px-2 py-0.5 rounded border border-slate-200 bg-white text-slate-700 text-[10.5px] font-medium hover:border-blue-300 hover:text-blue-800"
                      title="关于零件水平中线上下镜像一份"
                    >
                      上下镜像
                    </button>
                  </>
                )}
                {onDuplicateFeatures && (
                  <button
                    type="button"
                    onClick={onDuplicateFeatures}
                    className="px-2 py-0.5 rounded border border-slate-200 bg-white text-slate-700 text-[10.5px] font-medium hover:border-blue-300 hover:text-blue-800"
                    title="向右偏移 12mm 复制一份（也可用 Ctrl+D）"
                  >
                    复制一份
                  </button>
                )}
              </div>
              {arrayOpen && onArrayFeatures && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-600">
                  <span>方向</span>
                  {(['x', 'y'] as const).map((ax) => (
                    <button
                      key={ax}
                      type="button"
                      onClick={() => setArrayAxis(ax)}
                      className={`px-1.5 py-0.5 rounded border text-[10.5px] ${
                        arrayAxis === ax
                          ? 'bg-blue-600 border-blue-600 text-white'
                          : 'bg-white border-slate-200 text-slate-700'
                      }`}
                    >
                      {ax === 'x' ? '左右 X' : '上下 Y'}
                    </button>
                  ))}
                  <label className="flex items-center gap-1">
                    数量
                    <input
                      type="number"
                      min={2}
                      max={20}
                      value={arrayCount}
                      onChange={(e) => setArrayCount(Number(e.target.value) || 2)}
                      className="w-14 h-6 px-1 rounded border border-slate-300 bg-white num-mono text-[11px]"
                    />
                  </label>
                  <label className="flex items-center gap-1">
                    间距
                    <input
                      type="number"
                      min={0.5}
                      step={0.5}
                      value={arraySpacing}
                      onChange={(e) => setArraySpacing(Number(e.target.value) || 1)}
                      className="w-16 h-6 px-1 rounded border border-slate-300 bg-white num-mono text-[11px]"
                    />
                    mm
                  </label>
                  <button
                    type="button"
                    onClick={() => {
                      onArrayFeatures({ axis: arrayAxis, count: arrayCount, spacing: arraySpacing });
                      setArrayOpen(false);
                    }}
                    className="px-2 py-0.5 rounded bg-blue-700 hover:bg-blue-800 text-white text-[10.5px] font-medium"
                  >
                    生成阵列
                  </button>
                  <span className="text-[10px] text-slate-400">（数量含原特征）</span>
                </div>
              )}
              {hasHole && onSetThreadSpec && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-600">
                  <span className="text-[10.5px] text-slate-500 font-medium">螺纹（选中孔）：</span>
                  <select
                    aria-label="孔螺纹规格"
                    value={selectedFeatures.find((f) => f.type === 'hole' && f.thread_spec)?.thread_spec || ''}
                    onChange={(e) => onSetThreadSpec(e.target.value || null)}
                    className="h-6 rounded border border-slate-300 bg-white text-[10.5px] px-1 text-slate-700"
                  >
                    <option value="">无螺纹</option>
                    <option value="M3">M3（底孔 Ø2.5）</option>
                    <option value="M4">M4（底孔 Ø3.3）</option>
                    <option value="M5">M5（底孔 Ø4.2）</option>
                    <option value="M6">M6（底孔 Ø5.0）</option>
                    <option value="M8">M8（底孔 Ø6.8）</option>
                    <option value="M10">M10（底孔 Ø8.5）</option>
                    <option value="M12">M12（底孔 Ø10.2）</option>
                  </select>
                  <span className="text-[10px] text-slate-400">设完 Step3 自动生成攻丝/螺纹铣工序（会同步改底孔直径）</span>
                </div>
              )}
              {selectedFeatures.some((f) => f.type === 'pocket') && onSetPocketStrategy && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-600">
                  <span className="text-[10.5px] text-slate-500 font-medium">型腔开粗：</span>
                  <select
                    aria-label="型腔开粗策略"
                    value={selectedFeatures.find((f) => f.type === 'pocket' && f.pocket_strategy === 'adaptive') ? 'adaptive' : 'ring'}
                    onChange={(e) => onSetPocketStrategy(e.target.value === 'adaptive' ? 'adaptive' : 'ring')}
                    className="h-6 rounded border border-slate-300 bg-white text-[10.5px] px-1 text-slate-700"
                  >
                    <option value="ring">常规环切</option>
                    <option value="adaptive">自适应摆线（小切宽）</option>
                  </select>
                  <span className="text-[10px] text-slate-400">自适应 = 摆线清腔，小切宽恒定负荷，深腔/钢件更稳</span>
                </div>
              )}
              {circOpen && onCircularArrayFeatures && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-600">
                  <label className="flex items-center gap-1">
                    中心X
                    <input type="number" value={circCx} onChange={(e) => setCircCx(Number(e.target.value) || 0)} className="w-16 h-6 px-1 rounded border border-slate-300 bg-white num-mono text-[11px]" />
                  </label>
                  <label className="flex items-center gap-1">
                    中心Y
                    <input type="number" value={circCy} onChange={(e) => setCircCy(Number(e.target.value) || 0)} className="w-16 h-6 px-1 rounded border border-slate-300 bg-white num-mono text-[11px]" />
                  </label>
                  <label className="flex items-center gap-1">
                    数量
                    <input type="number" min={2} max={24} value={circCount} onChange={(e) => setCircCount(Number(e.target.value) || 2)} className="w-14 h-6 px-1 rounded border border-slate-300 bg-white num-mono text-[11px]" />
                  </label>
                  <label className="flex items-center gap-1">
                    总角度
                    <input type="number" min={1} max={360} step={15} value={circTotal} onChange={(e) => setCircTotal(Number(e.target.value) || 360)} className="w-16 h-6 px-1 rounded border border-slate-300 bg-white num-mono text-[11px]" />
                    °
                  </label>
                  <button
                    type="button"
                    onClick={() => {
                      onCircularArrayFeatures({ cx: circCx, cy: circCy, count: circCount, totalAngle: circTotal });
                      setCircOpen(false);
                    }}
                    className="px-2 py-0.5 rounded bg-blue-700 hover:bg-blue-800 text-white text-[10.5px] font-medium"
                  >
                    生成圆形阵列
                  </button>
                  <span className="text-[10px] text-slate-400">（数量含原特征；360°=等分满圆，小于 360° 按扇形含首尾均布）</span>
                </div>
              )}
            </div>
          )}

        <form onSubmit={handleSubmit} className="flex items-center gap-2">
          <input
            type="text"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="直接下达大白话指令：如 改大到Ø20 / 往右移10mm / 倒R6 / 删掉这个孔 / 撤销上一步..."
            className="flex-1 h-8 px-3 rounded-md border border-slate-300 bg-white text-xs text-slate-900 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-600/30 focus:border-blue-600"
          />
          <button
            type="submit"
            disabled={loading}
            className="h-8 px-3 rounded-md bg-blue-700 hover:bg-blue-800 disabled:bg-slate-300 text-white text-xs font-medium flex items-center gap-1.5 shrink-0 transition-colors"
          >
            {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CornerDownLeft className="w-3.5 h-3.5" />}
            <span>{prompt.trim() ? (autoApplyAI ? '立即修改' : '生成方案') : 'AI 审查'}</span>
          </button>
        </form>

        {/* 极简回执区：直接生效模式默认仅显示 1 行绿色确认条 + 撤销 + 详情折叠 */}
        {reviewResult && (
          <div className="pt-1.5 border-t border-slate-200 space-y-2">
            {applied ? (
              <div className="flex items-center justify-between gap-2 rounded-md border border-emerald-200 bg-emerald-50/90 px-2.5 py-1.5 text-[11px]">
                <div className="flex items-center gap-1.5 min-w-0">
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                  <span className="font-medium text-emerald-950 truncate">已生效：{reviewResult.summary}</span>
                  {reviewResult.findings.some((fd) => fd.severity !== 'ok') && (
                    <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 text-[10px] font-medium shrink-0">
                      {reviewResult.findings.filter((fd) => fd.severity !== 'ok').length} 项工艺提醒
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  {canUndo && (
                    <button
                      type="button"
                      onClick={onUndo}
                      className="px-1.5 py-0.5 rounded bg-white border border-emerald-300 text-emerald-800 hover:bg-emerald-100 text-[10.5px] font-medium inline-flex items-center gap-0.5"
                    >
                      <Undo2 className="w-3 h-3" />
                      撤销
                    </button>
                  )}
                  {(reviewResult.findings.length > 0 || reviewResult.patches.length > 0) && (
                    <button
                      type="button"
                      onClick={() => setShowDetail((v) => !v)}
                      className="px-1.5 py-0.5 rounded text-slate-600 hover:text-slate-900 hover:bg-white text-[10.5px] inline-flex items-center gap-0.5"
                    >
                      <span>{showDetail ? '收起' : '详情'}</span>
                      {showDetail ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="font-medium text-slate-800 truncate">{reviewResult.summary}</span>
                <div className="flex items-center gap-1.5 shrink-0">
                  {reviewResult.patches.length > 0 && (
                    <button
                      type="button"
                      onClick={() => onApplyPatches(reviewResult.patches)}
                      className="px-2.5 py-1 rounded bg-blue-700 hover:bg-blue-800 text-white text-[11px] font-medium shadow-sm transition-colors"
                    >
                      应用修改（{reviewResult.patches.length}）
                    </button>
                  )}
                  {(reviewResult.findings.length > 0 || reviewResult.patches.length > 0) && (
                    <button
                      type="button"
                      onClick={() => setShowDetail((v) => !v)}
                      className="px-1.5 py-0.5 rounded border border-slate-200 text-slate-600 hover:text-slate-900 text-[10.5px] inline-flex items-center gap-0.5"
                    >
                      <span>{showDetail ? '收起' : '详情'}</span>
                      {showDetail ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                    </button>
                  )}
                </div>
              </div>
            )}

            {(showDetail || (!applied && reviewResult.patches.length === 0 && reviewResult.findings.length > 0)) && (
              <div className="max-h-44 overflow-y-auto overflow-x-hidden space-y-1.5 pr-0.5">
                {reviewResult.patches.length > 0 && (
                  <div className="space-y-1">
                    {reviewResult.patches.map((p, idx) => (
                      <div
                        key={`${p.feature_id}-${p.field}-${idx}`}
                        className="flex items-center justify-between gap-2 text-[11px] bg-slate-50 rounded px-2.5 py-1 border border-slate-200"
                      >
                        <span className="text-slate-700 truncate">
                          <strong className="text-slate-900">{p.feature_name}</strong> · {p.field_label}
                        </span>
                        <span className="font-mono shrink-0 text-right">
                          <span className="text-slate-400 line-through mr-1.5">{formatPatchValue(p.old_value)}</span>
                          <span className="text-blue-700 font-semibold">→ {formatPatchValue(p.new_value)}</span>
                        </span>
                      </div>
                    ))}
                  </div>
                )}

                {reviewResult.findings.map((fd, idx) => (
                  <div
                    key={`${fd.feature_id}-${idx}`}
                    className={`rounded border px-2.5 py-1.5 text-[11px] ${
                      fd.severity === 'error'
                        ? 'bg-red-50/80 border-red-200 text-red-900'
                        : fd.severity === 'warn'
                          ? 'bg-amber-50/80 border-amber-200 text-amber-900'
                          : 'bg-emerald-50/60 border-emerald-200 text-emerald-900'
                    }`}
                  >
                    <div className="flex items-center gap-1.5 font-semibold">
                      {fd.severity === 'error' ? (
                        <ShieldAlert className="w-3.5 h-3.5 text-red-600 shrink-0" />
                      ) : fd.severity === 'warn' ? (
                        <AlertTriangle className="w-3.5 h-3.5 text-amber-600 shrink-0" />
                      ) : (
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                      )}
                      <span>{fd.feature_name}：{fd.title}</span>
                    </div>
                    {fd.explanation && <p className="mt-0.5 text-[10.5px] opacity-90">{fd.explanation}</p>}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
