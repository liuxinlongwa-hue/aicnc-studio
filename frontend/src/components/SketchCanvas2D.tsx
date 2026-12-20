import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDownToLine,
  ArrowUpFromLine,
  Box,
  Check,
  CheckSquare,
  Circle,
  Copy,
  Crosshair,
  Download,
  FlipHorizontal2,
  Grid2x2,
  Hexagon,
  Loader2,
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
  Sparkles,
  Spline,
  Square,
  Trash2,
  Undo2,
  Upload,
} from 'lucide-react';
import { assistSketchWithAI, exportSketchDxf, importSketchDxf, solveSketchConstraints } from '../api/client';
import type {
  AIChatMessage,
  AIChatTurn,
  AIProviderConfig,
  FeatureItem,
  PartModel,
  SketchEntity,
  SketchPlaneContext,
  ToolItem,
} from '../types/cnc';
import { ContextMenu, type ContextMenuItem, type ContextMenuState } from './ContextMenu';
import { filletPolygonCorners } from '../utils/polygonFillet';
import { clipPolygonToRect } from '../utils/clipPolygon';
import { getBoundaryClearance, extendClippedPolygon } from '../utils/clippedBoundary';
import { circlePolygonPoints } from '../utils/arcSampling';
import {
  arc3PointsToSvgPath,
  arcEntityToSvgPath,
  arcToClosedPolygon,
  circularPatternEntities,
  computeArcFrom3Points,
  computeSmartSnap,
  createRegularPolygonEntity,
  extractSnapTargets,
  filletPolygonVertex,
  filletTwoLines,
  findClosedLoopPolygon,
  mirrorEntitiesAcrossLine,
  offsetSketchEntity,
  rectangularPatternEntities,
  rectToPolygonPoints,
  round1,
  round2,
  sampleArcPoints,
  transformSketchEntities,
  trimLineAtPoint,
  type Pt,
  type SmartSnapResult,
} from '../utils/sketchGeometry';
import {
  applyDimensionValue,
  computeDimensionVisual,
  findNearestDimRef,
  type DimRef,
  type SketchDimensionItem,
} from '../utils/sketchDimension';

type SketchTool =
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
type SketchOpMode = 'none' | 'mirror' | 'rect_pattern' | 'circular_pattern' | 'offset' | 'move_rotate';

interface SketchCanvas2DProps {
  part: PartModel;
  tools: ToolItem[];
  aiConfig: AIProviderConfig;
  sketchPlane?: SketchPlaneContext | null;
  chatHistory?: AIChatTurn[];
  recentActions?: string[];
  onAppendAIMessage?: (msg: Omit<AIChatMessage, 'id' | 'timestamp'>) => void;
  onRecordAction?: (label: string) => void;
  onTryLocalUndo?: (prompt: string) => { handled: boolean; reply: string };
  onUndoSteps?: (steps: number) => string[];
  onRedoSteps?: (steps: number) => string[];
  onChangePart: (part: PartModel, actionLabel?: string) => void;
  onExitSketch: () => void;
}

export const SketchCanvas2D: React.FC<SketchCanvas2DProps> = ({
  part,
  tools,
  aiConfig,
  sketchPlane = null,
  chatHistory = [],
  recentActions = [],
  onAppendAIMessage,
  onRecordAction,
  onTryLocalUndo,
  onUndoSteps,
  onRedoSteps,
  onChangePart,
  onExitSketch,
}) => {
  const isSidePlane = Boolean(sketchPlane?.isSideFace);
  // 每个面的 2D 画板尺寸不同：顶/底 X×Y、前/后 X×Z、左/右 Y×Z
  const lx = sketchPlane?.planeWidth ?? part.length_x;
  const ly = sketchPlane?.planeHeight ?? part.width_y;
  const _planeAxes = (sketchPlane?.planeAxes ?? 'X–Y').split('–');
  const hAxis = _planeAxes[0] ?? 'X';
  const vAxis = _planeAxes[1] ?? 'Y';
  const allSketches = part.sketch_entities ?? [];
  const activeSketchPlaneId = sketchPlane?.id ?? null;
  // 每个面一个草图：有面归属的图元只在本面显示；老的无归属草图保留给所有面兼容
  const sketches = activeSketchPlaneId
    ? allSketches.filter((s) => !s.sketch_plane_id || s.sketch_plane_id === activeSketchPlaneId)
    : allSketches;
  // 写回 part 时保留别的面的草图，并给本面新图元打上 sketch_plane_id
  const mergeVisibleSketches = (visibleNext: SketchEntity[]): SketchEntity[] => {
    if (!activeSketchPlaneId) return visibleNext;
    const tagged = visibleNext.map((s) =>
      s.sketch_plane_id ? s : { ...s, sketch_plane_id: activeSketchPlaneId },
    );
    const hidden = allSketches.filter(
      (s) => s.sketch_plane_id && s.sketch_plane_id !== activeSketchPlaneId,
    );
    return [...hidden, ...tagged];
  };

  // 已有真实 3D 本体时，拉伸新轮廓不能再静默用『拉伸为零件本体』覆盖原外形
  const hasExistingBody =
    part.has_body !== false && part.features.some((f) => f.enabled !== false && f.type !== 'top_face');

  const [tool, setTool] = useState<SketchTool>('select');
  const [snapStep, setSnapStep] = useState<number>(1);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [multiSelectMode, setMultiSelectMode] = useState<boolean>(false);

  // 草图本地撤销/重做栈 + 剪贴板（支持 Ctrl / ⌘ Command + Z/Y/A/C/V/X/D 与按钮）
  const [undoStack, setUndoStack] = useState<SketchEntity[][]>([]);
  const [redoStack, setRedoStack] = useState<SketchEntity[][]>([]);
  const clipboardRef = useRef<SketchEntity[]>([]);
  const pasteCountRef = useRef<number>(0);
  const [shortcutToast, setShortcutToast] = useState<string | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const openOpPanelRef = useRef<(mode: SketchOpMode) => void>(() => {});

  const showToast = useCallback((msg: string) => {
    setShortcutToast(msg);
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setShortcutToast(null), 1650);
  }, []);

  // 视图缩放与平移（世界坐标 mm，左下角 (0,0)，Y 向上）
  const pad = Math.max(lx, ly) * 0.25 + 16;
  const [viewBox, setViewBox] = useState(() => ({
    minX: -pad,
    minY: -pad,
    width: lx + pad * 2,
    height: ly + pad * 2,
  }));

  const svgRef = useRef<SVGSVGElement | null>(null);
  const [cursorWorld, setCursorWorld] = useState<SmartSnapResult>({
    x: lx / 2,
    y: ly / 2,
    angleConstraint: 'none',
    guides: [],
  });

  // 交互式绘制状态（同时支持「单击起点→移动→单击终点」与「按住拖拽→松手完成」）
  const [dragStart, setDragStart] = useState<
    (Pt & {
      hostDir?: [number, number];
      startClientX: number;
      startClientY: number;
      awaitingSecondClick?: boolean;
    }) | null
  >(null);
  const [polyPts, setPolyPts] = useState<Pt[]>([]);
  const [regPolySides, setRegPolySides] = useState<number>(6);
  const [arcDraft, setArcDraft] = useState<{ p1: Pt; p2?: Pt } | null>(null);
  const [arcExtrudeMode, setArcExtrudeMode] = useState<'slot' | 'chord'>('slot');
  const [arcSlotWidth, setArcSlotWidth] = useState<number>(6);
  const [sketchFilletSize, setSketchFilletSize] = useState<number>(4);
  const [sketchChamferSize, setSketchChamferSize] = useState<number>(2);
  const [cornerPickFirstLineId, setCornerPickFirstLineId] = useState<string | null>(null);
  const [spaceDown, setSpaceDown] = useState<boolean>(false);
  const panMovedRef = useRef<boolean>(false);
  const [draggingEntityId, setDraggingEntityId] = useState<string | null>(null);
  const dxfFileRef = useRef<HTMLInputElement | null>(null);
  const [dragEntityOrigin, setDragEntityOrigin] = useState<{ startWorld: Pt; orig: SketchEntity; pushedUndo: boolean } | null>(null);
  const [panState, setPanState] = useState<{ startClientX: number; startClientY: number; origVB: typeof viewBox; clearSelOnClick?: boolean } | null>(null);

  // 智能尺寸标注与参数驱动（D 键：点单边 / 点两边 / 点两点 / 点圆 → 拉出引出线测长并可直接改数同步草图+3D+刀路）
  // 尺寸标注持久化在 part.sketch_dimensions（重进草图/刷新后仍在，可继续改数值驱动）
  const dimensions = part.sketch_dimensions ?? [];
  const setDimensions = (updater: SketchDimensionItem[] | ((prev: SketchDimensionItem[]) => SketchDimensionItem[])) => {
    const prev = part.sketch_dimensions ?? [];
    const next = typeof updater === 'function' ? updater(prev) : updater;
    onChangePart({ ...part, sketch_dimensions: next }, '草图尺寸标注');
  };
  const [dimHoverRef, setDimHoverRef] = useState<DimRef | null>(null);
  const [dimPick1, setDimPick1] = useState<DimRef | null>(null);
  const [dimPick2, setDimPick2] = useState<DimRef | null>(null);
  const [editingDimId, setEditingDimId] = useState<string | null>(null);
  const [editingDimDraft, setEditingDimDraft] = useState<string>('');

  // 交互式 CAD 修改模式（镜像 / 矩形阵列 / 圆形阵列 / 偏移 / 移动旋转）
  const [activeOp, setActiveOp] = useState<SketchOpMode>('none');
  const [mirrorPickStage, setMirrorPickStage] = useState<'elements' | 'axis'>('elements');
  const [mirrorSourceIds, setMirrorSourceIds] = useState<string[]>([]);
  const [mirrorAxisId, setMirrorAxisId] = useState<string>('axis_v_center');
  const [rectPatOpts, setRectPatOpts] = useState({ nx: 2, ny: 2, dx: 40, dy: 30, symmetric: false });
  const [circPatOpts, setCircPatOpts] = useState({ count: 6, cx: round2(lx / 2), cy: round2(ly / 2), totalAngleDeg: 360, rotateItems: true });
  const [offsetDist, setOffsetDist] = useState<number>(-6);
  const [moveRotOpts, setMoveRotOpts] = useState({ dx: 15, dy: 0, angleDeg: 0, copy: false });

  // 拉伸参数
  const [extrudeDepth, setExtrudeDepth] = useState<number>(8);
  const [revolveAxisX, setRevolveAxisX] = useState<number>(() => Math.round(part.length_x / 2));
  const [sweepDiameter, setSweepDiameter] = useState<number>(8);
  const [loftHeight, setLoftHeight] = useState<number>(10);
  const [extrudeThrough, setExtrudeThrough] = useState<boolean>(false);
  const [extrudeBossHeight, setExtrudeBossHeight] = useState<number>(5);
  const [extrudeBodyThickness, setExtrudeBodyThickness] = useState<number>(() => part.thickness_z || 20);
  const [extrudeCornerR, setExtrudeCornerR] = useState<number>(4);
  const [autoExitOnExtrude, setAutoExitOnExtrude] = useState<boolean>(true);

  // 右键菜单状态（区分短右键弹菜单 vs 长按右键拖动画布）
  const [ctxMenu, setCtxMenu] = useState<ContextMenuState | null>(null);
  const rightDownRef = useRef<{ x: number; y: number; entityId: string | null } | null>(null);

  // AI 草图助手状态
  const [aiPrompt, setAiPrompt] = useState('');
  const [aiBarOpen, setAiBarOpen] = useState(false);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiNotice, setAiNotice] = useState<{ text: string; actions?: string[]; provider: string } | null>(null);

  const applySketchConstraint = async (kind: string) => {
    const single = kind === 'horizontal' || kind === 'vertical' || kind === 'fix';
    if (selectedIds.length < (single ? 1 : 2)) {
      showToast(single ? '请先选中 1 个图元（固定 / 水平 / 垂直）' : '请先开启「多选」并选中 2 个图元（平行/垂直90°/等长/同心/重合/中点重合/相切）');
      return;
    }
    const c = {
      id: `c_${Date.now()}_${Math.floor(Math.random() * 9999)}`,
      kind,
      a: selectedIds[0],
      b: single ? null : selectedIds[1],
    } as any;
    try {
      const res = await solveSketchConstraints({ ...part, sketch_constraints: [...(part.sketch_constraints ?? []), c] });
      onChangePart(res.part, `草图约束 ${kind}`);
      if (res.notes?.length) showToast(res.notes.join('；'));
    } catch (e) {
      showToast('约束求解失败: ' + String(e).slice(0, 80));
    }
  };

  const selectedId = selectedIds[0] ?? null;
  const selectedEntity = useMemo(
    () => sketches.find((s) => s.id === selectedId) ?? null,
    [sketches, selectedId],
  );
  const selectedEntities = useMemo(
    () => sketches.filter((s) => selectedIds.includes(s.id)),
    [sketches, selectedIds],
  );
  const selectedClosedLoop = useMemo(() => {
    if (selectedIds.length === 0) return null;
    return findClosedLoopPolygon(selectedIds, sketches);
  }, [selectedIds, sketches]);

  const selectedExtrudable = useMemo(
    () =>
      selectedEntities.filter(
        (s) =>
          !s.construction &&
          s.kind !== 'centerline' &&
          (s.kind !== 'line' || Boolean(findClosedLoopPolygon([s.id], sketches))),
      ),
    [selectedEntities, sketches],
  );

  const fitViewToPart = useCallback(() => {
    const p = Math.max(lx, ly) * 0.25 + 16;
    setViewBox({ minX: -p, minY: -p, width: lx + p * 2, height: ly + p * 2 });
  }, [lx, ly]);

  // 触控板双指平面平移 + 双指捏合/鼠标滚轮以光标为中心缩放（原生非被动 wheel 监听，避免页面回弹与警告）
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const onNativeWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = svg.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;

      const isPinch = e.ctrlKey;
      const isLikelyMouseWheel =
        !isPinch &&
        (e.deltaMode === 1 || (Math.abs(e.deltaX) === 0 && Math.abs(e.deltaY) >= 80 && Number.isInteger(e.deltaY)));

      if (isPinch || isLikelyMouseWheel) {
        const factor = isPinch ? Math.exp(e.deltaY * 0.01) : e.deltaY > 0 ? 1.12 : 0.89;
        setViewBox((vb) => {
          const scale = Math.min(rect.width / vb.width, rect.height / vb.height);
          const renderedW = vb.width * scale;
          const renderedH = vb.height * scale;
          const offsetX = (rect.width - renderedW) / 2;
          const offsetY = (rect.height - renderedH) / 2;
          const curSvgX = vb.minX + (e.clientX - rect.left - offsetX) / scale;
          const curSvgY = vb.minY + (e.clientY - rect.top - offsetY) / scale;
          const nw = Math.max(15, Math.min(1800, vb.width * factor));
          const nh = Math.max(15, Math.min(1800, vb.height * factor));
          const rx = (curSvgX - vb.minX) / vb.width;
          const ry = (curSvgY - vb.minY) / vb.height;
          return { minX: curSvgX - rx * nw, minY: curSvgY - ry * nh, width: nw, height: nh };
        });
      } else {
        // macOS 触控板双指滑动 -> 平滑 2D 平面平移视角
        setViewBox((vb) => {
          const scale = Math.min(rect.width / vb.width, rect.height / vb.height);
          if (scale <= 1e-6) return vb;
          return {
            ...vb,
            minX: vb.minX + e.deltaX / scale,
            minY: vb.minY + e.deltaY / scale,
          };
        });
      }
    };
    svg.addEventListener('wheel', onNativeWheel, { passive: false });
    return () => svg.removeEventListener('wheel', onNativeWheel);
  }, []);

  // 按住空格键进入临时抓手平移模式（任意绘图工具下均可按住空格+左键/三指拖动视角）
  useEffect(() => {
    const onSpaceDown = (e: KeyboardEvent) => {
      if (e.code !== 'Space' || e.repeat) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
      e.preventDefault();
      setSpaceDown(true);
    };
    const onSpaceUp = (e: KeyboardEvent) => {
      if (e.code === 'Space') setSpaceDown(false);
    };
    const onBlur = () => setSpaceDown(false);
    window.addEventListener('keydown', onSpaceDown);
    window.addEventListener('keyup', onSpaceUp);
    window.addEventListener('blur', onBlur);
    return () => {
      window.removeEventListener('keydown', onSpaceDown);
      window.removeEventListener('keyup', onSpaceUp);
      window.removeEventListener('blur', onBlur);
    };
  }, []);

  // 刀库最小钢用立铣刀半径（实时 DFM 可加工性提醒）
  const minSteelToolRadius = useMemo(() => {
    const steelEM = tools.filter((t) => t.type === 'end_mill' && t.suitable_for_steel);
    if (steelEM.length === 0) return 2.0;
    return Math.min(...steelEM.map((t) => t.diameter / 2));
  }, [tools]);

  const toSvgY = useCallback((wy: number) => ly - wy, [ly]);

  const clientToWorldRaw = useCallback(
    (clientX: number, clientY: number): Pt => {
      const svg = svgRef.current;
      if (!svg) return { x: 0, y: 0 };
      const rect = svg.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return { x: 0, y: 0 };
      const scale = Math.min(rect.width / viewBox.width, rect.height / viewBox.height);
      const renderedW = viewBox.width * scale;
      const renderedH = viewBox.height * scale;
      const offsetX = (rect.width - renderedW) / 2;
      const offsetY = (rect.height - renderedH) / 2;
      const sx = viewBox.minX + (clientX - rect.left - offsetX) / scale;
      const sy = viewBox.minY + (clientY - rect.top - offsetY) / scale;
      return { x: sx, y: ly - sy };
    },
    [viewBox, ly],
  );

  const snapTargets = useMemo(() => extractSnapTargets(part, sketches), [part, sketches]);

  const perpRefDirs = useMemo(() => {
    const dirs: Array<[number, number]> = [];
    if (dragStart?.hostDir) dirs.push(dragStart.hostDir);
    if (tool === 'polygon' && polyPts.length >= 2) {
      const a = polyPts[polyPts.length - 2];
      const b = polyPts[polyPts.length - 1];
      const l = Math.hypot(b.x - a.x, b.y - a.y);
      if (l > 0.2) dirs.push([(b.x - a.x) / l, (b.y - a.y) / l]);
    }
    return dirs;
  }, [dragStart, tool, polyPts]);

  const runSmartSnap = useCallback(
    (raw: Pt, originOverride?: Pt | null): SmartSnapResult => {
      const origin =
        originOverride !== undefined
          ? originOverride
          : dragStart
            ? { x: dragStart.x, y: dragStart.y }
            : tool === 'polygon' && polyPts.length > 0
              ? polyPts[polyPts.length - 1]
              : null;
      const tol = Math.max(1.4, viewBox.width * 0.017);
      return computeSmartSnap({
        raw,
        origin,
        targets: snapTargets,
        snapStep,
        tol,
        perpRefDirs,
      });
    },
    [dragStart, tool, polyPts, viewBox.width, snapTargets, snapStep, perpRefDirs],
  );

  const commitSketches = useCallback(
    (next: SketchEntity[], recordHistory = true) => {
      if (recordHistory) {
        setUndoStack((prev) => [...prev.slice(-24), sketches]);
        setRedoStack([]);
      }
      onChangePart({ ...part, sketch_entities: mergeVisibleSketches(next) });
    },
    [onChangePart, part, sketches],
  );

  const handleUndo = useCallback(() => {
    if (undoStack.length === 0) return;
    const prev = undoStack[undoStack.length - 1];
    setUndoStack((s) => s.slice(0, -1));
    setRedoStack((s) => [...s.slice(-24), sketches]);
    onChangePart({ ...part, sketch_entities: mergeVisibleSketches(prev) });
  }, [undoStack, sketches, onChangePart, part]);

  const handleRedo = useCallback(() => {
    if (redoStack.length === 0) return;
    const next = redoStack[redoStack.length - 1];
    setRedoStack((s) => s.slice(0, -1));
    setUndoStack((s) => [...s.slice(-24), sketches]);
    onChangePart({ ...part, sketch_entities: mergeVisibleSketches(next) });
  }, [redoStack, sketches, onChangePart, part]);

  const cloneOffsetEntities = useCallback((list: SketchEntity[], dx: number, dy: number): SketchEntity[] => {
    const ts = Date.now().toString().slice(-5);
    return list.map((ent, idx) => {
      const nid = `sk_cp_${ts}_${idx}`;
      const copy: SketchEntity = {
        ...ent,
        id: nid,
        linked_feature_id: null,
        label: ent.label ? (ent.label.endsWith('副本') ? ent.label : `${ent.label} 副本`) : `${ent.kind} 副本`,
      };
      if ((ent.kind === 'line' || ent.kind === 'centerline') && ent.x1 != null && ent.y1 != null && ent.x2 != null && ent.y2 != null) {
        copy.x1 = round2(ent.x1 + dx);
        copy.y1 = round2(ent.y1 + dy);
        copy.x2 = round2(ent.x2 + dx);
        copy.y2 = round2(ent.y2 + dy);
      } else if (ent.kind === 'polygon' && ent.points) {
        copy.points = ent.points.map(([px, py]) => [round2(px + dx), round2(py + dy)]);
      } else if (ent.cx != null && ent.cy != null) {
        copy.cx = round2(ent.cx + dx);
        copy.cy = round2(ent.cy + dy);
      }
      return copy;
    });
  }, []);

  // 全套跨平台快捷键（支持 Windows Ctrl 与 macOS ⌘ Command）
  useEffect(() => {
    const isEditable = (el: EventTarget | null): boolean => {
      const node = el as HTMLElement | null;
      if (!node) return false;
      const tag = node.tagName;
      return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || node.isContentEditable;
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (isEditable(e.target) || isEditable(document.activeElement)) return;
      const mod = e.metaKey || e.ctrlKey;
      const key = e.key.toLowerCase();

      if (mod) {
        if (key === 'z') {
          e.preventDefault();
          if (e.shiftKey) {
            if (redoStack.length > 0) {
              handleRedo();
              showToast('已重做草图');
            }
          } else if (undoStack.length > 0) {
            handleUndo();
            showToast('已撤销上一步草图');
          }
          return;
        }
        if (key === 'y') {
          e.preventDefault();
          if (redoStack.length > 0) {
            handleRedo();
            showToast('已重做草图');
          }
          return;
        }
        if (key === 'a') {
          e.preventDefault();
          const allIds = sketches.map((s) => s.id);
          setSelectedIds(allIds);
          showToast(allIds.length > 0 ? `已全选 ${allIds.length} 个草图图元` : '当前画布暂无图元');
          return;
        }
        if (key === 'c') {
          if (selectedIds.length === 0) return;
          e.preventDefault();
          const picked = sketches.filter((s) => selectedIds.includes(s.id));
          clipboardRef.current = picked.map((s) => ({
            ...s,
            points: s.points ? s.points.map((p) => [...p]) : undefined,
          }));
          pasteCountRef.current = 0;
          showToast(`已复制 ${picked.length} 个草图图元`);
          return;
        }
        if (key === 'x') {
          if (selectedIds.length === 0) return;
          e.preventDefault();
          const picked = sketches.filter((s) => selectedIds.includes(s.id));
          clipboardRef.current = picked.map((s) => ({
            ...s,
            points: s.points ? s.points.map((p) => [...p]) : undefined,
          }));
          pasteCountRef.current = 0;
          commitSketches(sketches.filter((s) => !selectedIds.includes(s.id)));
          setSelectedIds([]);
          showToast(`已剪切 ${picked.length} 个草图图元`);
          return;
        }
        if (key === 'v') {
          if (clipboardRef.current.length === 0) return;
          e.preventDefault();
          pasteCountRef.current += 1;
          const step = pasteCountRef.current * 10;
          const pasted = cloneOffsetEntities(clipboardRef.current, step, step);
          commitSketches([...sketches, ...pasted]);
          setSelectedIds(pasted.map((p) => p.id));
          showToast(`已粘贴 ${pasted.length} 个草图图元`);
          return;
        }
        if (key === 'd') {
          if (selectedIds.length === 0) return;
          e.preventDefault();
          const picked = sketches.filter((s) => selectedIds.includes(s.id));
          const duped = cloneOffsetEntities(picked, 10, 10);
          commitSketches([...sketches, ...duped]);
          setSelectedIds(duped.map((p) => p.id));
          showToast(`已快捷复制 ${duped.length} 个图元`);
          return;
        }
        return;
      }

      if (e.key === 'Escape') {
        setDragStart(null);
        setPolyPts([]);
        setArcDraft(null);
        setCornerPickFirstLineId(null);
        setDimPick1(null);
        setDimPick2(null);
        setEditingDimId(null);
        if (activeOp !== 'none') setActiveOp('none');
        else if (tool !== 'select') setTool('select');
        else setSelectedIds([]);
        return;
      }
      if ((e.key === 'Backspace' || e.key === 'Delete') && selectedIds.length > 0 && activeOp === 'none') {
        e.preventDefault();
        const count = selectedIds.length;
        deleteSketchEntities(selectedIds);
        showToast(`已删除 ${count} 个草图图元`);
        return;
      }

      // 单键快速切草图工具（无修饰键）
      if (!e.altKey && activeOp === 'none') {
        if (key === 'v') {
          setTool('select');
          showToast('选择工具 (V)');
        } else if (key === 'l') {
          setTool('line');
          showToast('直线工具 (L)');
        } else if (key === 'a') {
          setTool('arc');
          setArcDraft(null);
          showToast('三点圆弧工具 (A)：依次点起点、终点、弧上经过点');
        } else if (key === 'r') {
          setTool('rect');
          showToast('矩形工具 (R)');
        } else if (key === 'c') {
          setTool('circle');
          showToast('画圆工具 (C)');
        } else if (key === 'f') {
          setTool('fillet_2d');
          setCornerPickFirstLineId(null);
          showToast(`草图圆角 (F)：点矩形/多边形顶点，或依次点两条相交直线 (R${sketchFilletSize})`);
        } else if (key === 't') {
          setTool('trim');
          showToast('剪刀修剪 (T)：单击直线多余线段即可按交点剪断');
        } else if (key === 'd') {
          setTool('dimension');
          setDragStart(null);
          setDimPick1(null);
          setDimPick2(null);
          showToast('尺寸标注 (D)：点单边 / 点两边 / 点两点拉出长度并可改数');
        } else if (key === 'm') {
          openOpPanelRef.current('mirror');
          showToast('交互式镜像 (M)');
        } else if (key === 'o') {
          openOpPanelRef.current('offset');
          showToast('等距偏移 (O)');
        } else if (key === 'x') {
          if (selectedIds.length > 0) {
            const picked = sketches.filter((s) => selectedIds.includes(s.id));
            const allConst = picked.every((s) => Boolean(s.construction) || s.kind === 'centerline');
            commitSketches(
              sketches.map((s) => {
                if (!selectedIds.includes(s.id)) return s;
                if (s.kind === 'line' || s.kind === 'centerline') {
                  const nk = allConst ? 'line' : 'centerline';
                  return { ...s, kind: nk, construction: !allConst };
                }
                return { ...s, construction: !allConst };
              }),
            );
            showToast(!allConst ? `已将 ${picked.length} 个图元切换为构造辅助线 (X)` : `已将 ${picked.length} 个图元恢复为实线轮廓 (X)`);
          } else {
            setTool('centerline');
            showToast('中心线工具 (X)');
          }
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    handleUndo,
    handleRedo,
    undoStack.length,
    redoStack.length,
    selectedIds,
    activeOp,
    tool,
    commitSketches,
    sketches,
    cloneOffsetEntities,
    showToast,
  ]);

  const addCrossCenterlines = () => {
    const ts = Date.now().toString().slice(-4);
    commitSketches([
      ...sketches,
      {
        id: `sk_cl_v_${ts}`,
        kind: 'centerline',
        construction: true,
        x1: round2(lx / 2),
        y1: -6,
        x2: round2(lx / 2),
        y2: round2(ly + 6),
        label: `竖直中心线 X=${round1(lx / 2)}`,
      },
      {
        id: `sk_cl_h_${ts}`,
        kind: 'centerline',
        construction: true,
        x1: -6,
        y1: round2(ly / 2),
        x2: round2(lx + 6),
        y2: round2(ly / 2),
        label: `水平中心线 Y=${round1(ly / 2)}`,
      },
    ]);
  };

  // 解析镜像轴线坐标
  const resolvedMirrorAxis = useMemo(() => {
    if (mirrorAxisId === 'axis_v_center') {
      return { x1: lx / 2, y1: -10, x2: lx / 2, y2: ly + 10, label: `竖直中心线 X=${round1(lx / 2)}` };
    }
    if (mirrorAxisId === 'axis_h_center') {
      return { x1: -10, y1: ly / 2, x2: lx + 10, y2: ly / 2, label: `水平中心线 Y=${round1(ly / 2)}` };
    }
    const lineEnt = sketches.find(
      (s) => s.id === mirrorAxisId && (s.kind === 'centerline' || s.kind === 'line') && s.x1 != null && s.y1 != null && s.x2 != null && s.y2 != null,
    );
    if (lineEnt) {
      return {
        x1: lineEnt.x1!,
        y1: lineEnt.y1!,
        x2: lineEnt.x2!,
        y2: lineEnt.y2!,
        label: lineEnt.label || (lineEnt.kind === 'centerline' ? '自定义中心线' : '自定义直线'),
      };
    }
    return { x1: lx / 2, y1: -10, x2: lx / 2, y2: ly + 10, label: `竖直中心线 X=${round1(lx / 2)}` };
  }, [mirrorAxisId, sketches, lx, ly]);

  // 实时计算交互修改操作的绿色虚线 Ghost Preview
  const opPreviewEntities = useMemo<SketchEntity[]>(() => {
    if (activeOp === 'mirror') {
      const srcs = sketches.filter((s) => mirrorSourceIds.includes(s.id) && s.id !== mirrorAxisId);
      if (srcs.length === 0) return [];
      return mirrorEntitiesAcrossLine(srcs, resolvedMirrorAxis, 'prev_mir');
    }
    if (activeOp === 'rect_pattern') {
      const srcs = selectedEntities.filter((s) => s.kind !== 'centerline');
      if (srcs.length === 0) return [];
      return rectangularPatternEntities(srcs, rectPatOpts, 'prev_rp');
    }
    if (activeOp === 'circular_pattern') {
      const srcs = selectedEntities.filter((s) => s.kind !== 'centerline');
      if (srcs.length === 0) return [];
      return circularPatternEntities(srcs, circPatOpts, 'prev_cp');
    }
    if (activeOp === 'offset') {
      const srcs = selectedEntities.length > 0 ? selectedEntities : [
        { id: '__outer__', kind: 'rect' as const, cx: lx / 2, cy: ly / 2, width: lx, height: ly, corner_radius: part.edge_fillet ?? 0 },
      ];
      return srcs
        .map((s) => offsetSketchEntity(s, offsetDist, 'prev_off'))
        .filter((x): x is SketchEntity => x !== null);
    }
    if (activeOp === 'move_rotate') {
      if (selectedEntities.length === 0) return [];
      return transformSketchEntities(
        selectedEntities,
        { ...moveRotOpts, cx: lx / 2, cy: ly / 2 },
        'prev_xf',
      );
    }
    return [];
  }, [
    activeOp,
    sketches,
    mirrorSourceIds,
    mirrorAxisId,
    resolvedMirrorAxis,
    selectedEntities,
    rectPatOpts,
    circPatOpts,
    offsetDist,
    moveRotOpts,
    lx,
    ly,
    part.edge_fillet,
  ]);

  const openOpPanel = (mode: SketchOpMode) => {
    setTool('select');
    if (mode === 'mirror') {
      const defaultSrcs = selectedEntities.filter((s) => s.kind !== 'centerline').map((s) => s.id);
      setMirrorSourceIds(defaultSrcs.length > 0 ? defaultSrcs : sketches.filter((s) => s.kind !== 'centerline' && s.kind !== 'line').slice(-1).map((s) => s.id));
      const firstCl = sketches.find((s) => s.kind === 'centerline');
      setMirrorAxisId(firstCl ? firstCl.id : 'axis_v_center');
      setMirrorPickStage(defaultSrcs.length > 0 ? 'axis' : 'elements');
    } else if (mode === 'circular_pattern') {
      setCircPatOpts((prev) => ({ ...prev, cx: round2(lx / 2), cy: round2(ly / 2) }));
    }
    setActiveOp((cur) => (cur === mode ? 'none' : mode));
  };
  openOpPanelRef.current = openOpPanel;

  const handleConfirmActiveOp = () => {
    if (activeOp === 'none') return;
    if (activeOp === 'move_rotate' && !moveRotOpts.copy) {
      const movedMap = new Map(opPreviewEntities.map((e) => [e.id, e]));
      const next = sketches.map((s) => movedMap.get(s.id) ?? s);
      commitSketches(next);
      setActiveOp('none');
      return;
    }
    if (opPreviewEntities.length === 0) return;
    const prefix = activeOp === 'mirror' ? 'sk_mir' : activeOp === 'rect_pattern' ? 'sk_rp' : activeOp === 'circular_pattern' ? 'sk_cp' : 'sk_op';
    const finalized = opPreviewEntities.map((e, i) => ({
      ...e,
      id: `${prefix}_${Date.now().toString().slice(-5)}_${i}`,
    }));
    commitSketches([...sketches, ...finalized]);
    setSelectedIds(finalized.map((f) => f.id));
    setActiveOp('none');
  };

  // 将任意闭合图元或圆弧/线弧闭环转为 FeatureItem（支持单选或多选批量拉伸切除）
  const buildCutFeatureForEntity = (ent: SketchEntity, idxSuffix: string): FeatureItem | null => {
    if (ent.kind === 'centerline') return null;
    const fid = `f_sk_cut_${Date.now().toString().slice(-5)}_${idxSuffix}`;
    const planeDrop = sketchPlane && sketchPlane.zOffset < 0 ? Math.abs(sketchPlane.zOffset) : 0;
    const planeNote = sketchPlane ? `（基于${sketchPlane.label}向下掏空 ${round1(extrudeDepth)}mm）` : '';

    if (ent.kind === 'circle' && ent.diameter) {
      const dep = extrudeThrough
        ? part.thickness_z
        : Math.min(part.thickness_z, Math.max(0.5, planeDrop + extrudeDepth));
      const d = ent.diameter;
      return {
        id: fid,
        name: `草图${extrudeThrough ? '通孔' : '盲孔'} Ø${round1(d)}×${round1(dep)}`,
        type: 'hole',
        x: round2(ent.cx ?? lx / 2),
        y: round2(ent.cy ?? ly / 2),
        diameter: round2(d),
        depth: round2(dep),
        through: extrudeThrough || dep >= part.thickness_z - 0.2,
        corner_radius: 0,
        hole_strategy: d > 12 ? 'helical_bore' : 'auto',
        wall_finish_allowance: 0.15,
        floor_finish_allowance: 0.1,
        chamfer: 0,
        enabled: true,
        notes: `由 2D 草图拉伸切除生成${planeNote}`,
      };
    }
    if (ent.kind === 'rect' && ent.width && ent.height) {
      const dep = Math.min(part.thickness_z, Math.max(0.5, planeDrop + extrudeDepth));
      const rC = Math.max(0, ent.corner_radius || extrudeCornerR);
      return {
        id: fid,
        name: `草图型腔 ${round1(ent.width)}×${round1(ent.height)} 深${round1(dep)}`,
        type: 'pocket',
        x: round2(ent.cx ?? lx / 2),
        y: round2(ent.cy ?? ly / 2),
        length: round2(ent.width),
        width: round2(ent.height),
        depth: round2(dep),
        through: dep >= part.thickness_z - 0.2,
        corner_radius: round2(rC),
        hole_strategy: 'auto',
        anti_witness_mark: true,
        wall_finish_allowance: 0.15,
        floor_finish_allowance: 0.1,
        chamfer: 0,
        enabled: true,
        notes: `由 2D 矩形草图拉伸切除生成${planeNote}`,
      };
    }
    if (ent.kind === 'slot' && ent.width && ent.height) {
      const dep = Math.min(part.thickness_z, Math.max(0.5, planeDrop + extrudeDepth));
      const sl = Math.max(ent.width, ent.height);
      const sw = Math.min(ent.width, ent.height);
      return {
        id: fid,
        name: `草图直槽 ${round1(sl)}×${round1(sw)} 深${round1(dep)}`,
        type: 'slot',
        x: round2(ent.cx ?? lx / 2),
        y: round2(ent.cy ?? ly / 2),
        length: round2(sl),
        width: round2(sw),
        depth: round2(dep),
        through: dep >= part.thickness_z - 0.2,
        corner_radius: round2(sw / 2),
        hole_strategy: 'auto',
        slot_strategy: 'auto',
        anti_witness_mark: true,
        wall_finish_allowance: 0.15,
        floor_finish_allowance: 0.1,
        chamfer: 0,
        enabled: true,
        notes: `由 2D 槽口草图拉伸切除生成${planeNote}`,
      };
    }
    if (ent.kind === 'polygon' && ent.points && ent.points.length >= 3) {
      const xs = ent.points.map((p) => p[0]);
      const ys = ent.points.map((p) => p[1]);
      const minX = Math.min(...xs);
      const maxX = Math.max(...xs);
      const minY = Math.min(...ys);
      const maxY = Math.max(...ys);
      const dep = Math.min(part.thickness_z, Math.max(0.5, planeDrop + extrudeDepth));
      const _polyR = Math.max(0, extrudeCornerR);
      const _polyPts =
        _polyR > 0.05
          ? filletPolygonCorners(
              ent.points.map((pt) => [pt[0], pt[1]] as [number, number]),
              _polyR,
            )
          : ent.points;
      return {
        id: fid,
        name: `草图多边形型腔 深${round1(dep)}`,
        type: 'pocket',
        x: round2((minX + maxX) / 2),
        y: round2((minY + maxY) / 2),
        length: round2(Math.max(4, maxX - minX)),
        width: round2(Math.max(4, maxY - minY)),
        depth: round2(dep),
        through: dep >= part.thickness_z - 0.2,
        corner_radius: round2(_polyR),
        hole_strategy: 'auto',
        anti_witness_mark: true,
        wall_finish_allowance: 0.15,
        floor_finish_allowance: 0.1,
        chamfer: 0,
        polygon_points: _polyPts,
        enabled: true,
        notes: `由 2D 多边形草图拉伸切除生成${planeNote}`,
      };
    }
    if (ent.kind === 'arc' || ent.kind === 'line') {
      const loop = findClosedLoopPolygon([ent.id], sketches);
      const pts = loop?.points ?? (ent.kind === 'arc' ? arcToClosedPolygon(ent, arcExtrudeMode, arcSlotWidth) : null);
      if (pts && pts.length >= 3) {
        const dep = Math.min(part.thickness_z, Math.max(0.5, planeDrop + extrudeDepth));
        const xs = pts.map((p) => p[0]);
        const ys = pts.map((p) => p[1]);
        const minX = Math.min(...xs);
        const maxX = Math.max(...xs);
        const minY = Math.min(...ys);
        const maxY = Math.max(...ys);
        const isArcSlot = !loop && ent.kind === 'arc' && arcExtrudeMode === 'slot';
        const centerStroke = isArcSlot
          ? [sampleArcPoints(ent, 56).map(([px, py]) => [px, py, 0])]
          : [];
        const label = loop
          ? `线弧闭合槽 深${round1(dep)}`
          : isArcSlot
            ? `圆弧槽 宽${round1(arcSlotWidth)}×深${round1(dep)}`
            : `弓形槽 深${round1(dep)}`;
        return {
          id: fid,
          name: label,
          type: isArcSlot ? 'slot' : 'pocket',
          x: round2((minX + maxX) / 2),
          y: round2((minY + maxY) / 2),
          length: round2(Math.max(4, maxX - minX)),
          width: isArcSlot ? round2(arcSlotWidth) : round2(Math.max(4, maxY - minY)),
          depth: round2(dep),
          through: dep >= part.thickness_z - 0.2,
          corner_radius: isArcSlot ? round2(arcSlotWidth / 2) : 0,
          hole_strategy: 'auto',
          slot_strategy: isArcSlot ? 'auto' : undefined,
          anti_witness_mark: true,
          wall_finish_allowance: 0.15,
          floor_finish_allowance: 0.1,
          chamfer: 0,
          polygon_points: pts,
          engrave_strokes: centerStroke,
          enabled: true,
          notes: `由 2D 圆弧/线弧草图拉伸切除生成${planeNote}`,
        };
      }
    }
    return null;
  };

  // 草图轮廓超出本面边界 → 用矩形裁剪保留边界内部分（能掏多少掏多少）
  const clipCutFeatureToFace = (f: FeatureItem): FeatureItem => {
    if (isSidePlane) return f; // 侧面叠层已做边界裁剪；侧面工序仍红标跳过
    let pts: Array<[number, number]> | null = null;
    if (f.polygon_points && f.polygon_points.length >= 3) {
      pts = f.polygon_points.map((p) => [p[0], p[1]] as [number, number]);
    } else if (f.type === 'hole' && f.diameter) {
      const rr = f.diameter / 2;
      // 弦高 ≤0.01mm 自适应（旧固定 64 点 → 圆边界锯齿）
      pts = circlePolygonPoints(f.x, f.y, rr);
    } else if (f.length && f.width) {
      pts = rectToPolygonPoints(f.x, f.y, f.length, f.width).map((p) => [p[0], p[1]] as [number, number]);
    }
    if (!pts || pts.length < 3) return f;
    const EPS = 0.01;
    const outside = pts.some(([x, y]) => x < -EPS || x > lx + EPS || y < -EPS || y > ly + EPS);
    if (!outside) return f;
    const clipped = clipPolygonToRect(pts, 0, 0, lx, ly);
    if (clipped.length < 3) return f;
    let area2 = 0;
    for (let i = 0; i < clipped.length; i++) {
      const a = clipped[i];
      const b = clipped[(i + 1) % clipped.length];
      area2 += a[0] * b[1] - b[0] * a[1];
    }
    if (Math.abs(area2) / 2 < 0.05) return f;
    // 刀路用原始完整轮廓（越界部分在外面是空气，可以让刀越出边界清掉边界处尖角残料）；
    // 3D 实体由 CSG 自动只切到零件内，不会因此切到工件外。
    // 只在面边界外延伸一个刀半径用于清边界尖角，不再拿整圆越界跑空刀
    const _ext = getBoundaryClearance(tools);
    const _padPts = extendClippedPolygon(pts, lx, ly, _ext);
    const _outPts = _padPts.length >= 3 ? _padPts : pts;
    const xs = _outPts.map((p) => p[0]);
    const ys = _outPts.map((p) => p[1]);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    return {
      ...f,
      name: `${f.name}（超边裁剪）`,
      type: 'pocket',
      x: round2((minX + maxX) / 2),
      y: round2((minY + maxY) / 2),
      length: round2(Math.max(0.5, maxX - minX)),
      width: round2(Math.max(0.5, maxY - minY)),
      corner_radius: 0,
      polygon_points: _outPts.map(([px, py]) => [round2(px), round2(py)]),
      sketch_clipped: true,
      notes: `${f.notes || ''}（轮廓超出本面边界：边界外仅延伸 ${_ext.toFixed(1)}mm 用于清角，3D 由 CSG 裁剪）`,
    };
  };

  const buildBossFeatureForEntity = (ent: SketchEntity, idxSuffix: string): FeatureItem | null => {
    if (ent.kind === 'centerline') return null;
    const fid = `f_sk_boss_${Date.now().toString().slice(-5)}_${idxSuffix}`;
    const h = Math.max(0.5, extrudeBossHeight);
    if (ent.kind === 'circle' && ent.diameter) {
      return {
        id: fid,
        name: `圆柱凸台 Ø${round1(ent.diameter)}×高${round1(h)}`,
        type: 'boss',
        boss_shape: 'circle',
        x: round2(ent.cx ?? lx / 2),
        y: round2(ent.cy ?? ly / 2),
        diameter: round2(ent.diameter),
        depth: round2(h),
        through: false,
        corner_radius: 0,
        hole_strategy: 'auto',
        wall_finish_allowance: 0.15,
        floor_finish_allowance: 0.1,
        chamfer: 0,
        enabled: true,
        notes: '由 2D 圆草图向上拉伸凸台',
      };
    }
    if ((ent.kind === 'rect' || ent.kind === 'slot') && ent.width && ent.height) {
      return {
        id: fid,
        name: `矩形凸台 ${round1(ent.width)}×${round1(ent.height)}×高${round1(h)}`,
        type: 'boss',
        boss_shape: 'rect',
        x: round2(ent.cx ?? lx / 2),
        y: round2(ent.cy ?? ly / 2),
        length: round2(ent.width),
        width: round2(ent.height),
        depth: round2(h),
        through: false,
        corner_radius: round2(ent.corner_radius ?? 0),
        hole_strategy: 'auto',
        wall_finish_allowance: 0.15,
        floor_finish_allowance: 0.1,
        chamfer: 0,
        enabled: true,
        notes: '由 2D 矩形草图向上拉伸凸台',
      };
    }
    if (ent.kind === 'polygon' && ent.points && ent.points.length >= 3) {
      const xs = ent.points.map((p) => p[0]);
      const ys = ent.points.map((p) => p[1]);
      return {
        id: fid,
        name: `异形凸台 高${round1(h)}`,
        type: 'boss',
        boss_shape: 'polygon',
        x: round2((Math.min(...xs) + Math.max(...xs)) / 2),
        y: round2((Math.min(...ys) + Math.max(...ys)) / 2),
        length: round2(Math.max(4, Math.max(...xs) - Math.min(...xs))),
        width: round2(Math.max(4, Math.max(...ys) - Math.min(...ys))),
        depth: round2(h),
        through: false,
        corner_radius: 0,
        hole_strategy: 'auto',
        wall_finish_allowance: 0.15,
        floor_finish_allowance: 0.1,
        chamfer: 0,
        polygon_points: ent.points,
        enabled: true,
        notes: '由 2D 多边形草图向上拉伸凸台',
      };
    }
    if (ent.kind === 'arc' || ent.kind === 'line') {
      const loop = findClosedLoopPolygon([ent.id], sketches);
      const pts = loop?.points ?? (ent.kind === 'arc' ? arcToClosedPolygon(ent, arcExtrudeMode, arcSlotWidth) : null);
      if (pts && pts.length >= 3) {
        const xs = pts.map((p) => p[0]);
        const ys = pts.map((p) => p[1]);
        const label = loop
          ? `线弧闭合凸台 高${round1(h)}`
          : arcExtrudeMode === 'slot'
            ? `圆弧凸筋 宽${round1(arcSlotWidth)}×高${round1(h)}`
            : `弓形凸台 高${round1(h)}`;
        return {
          id: fid,
          name: label,
          type: 'boss',
          boss_shape: 'polygon',
          x: round2((Math.min(...xs) + Math.max(...xs)) / 2),
          y: round2((Math.min(...ys) + Math.max(...ys)) / 2),
          length: round2(Math.max(4, Math.max(...xs) - Math.min(...xs))),
          width: round2(Math.max(4, Math.max(...ys) - Math.min(...ys))),
          depth: round2(h),
          through: false,
          corner_radius: 0,
          hole_strategy: 'auto',
          wall_finish_allowance: 0.15,
          floor_finish_allowance: 0.1,
          chamfer: 0,
          polygon_points: pts,
          enabled: true,
          notes: '由 2D 圆弧/线弧草图向上拉伸凸台',
        };
      }
    }
    return null;
  };

  const handleExtrudeCut = (targetsOverride?: SketchEntity[]) => {
    const targets = targetsOverride ?? selectedExtrudable;
    if (targets.length === 0) return;
    const created: FeatureItem[] = [];
    const linkMap = new Map<string, string>();
    targets.forEach((ent, i) => {
      const built = buildCutFeatureForEntity(ent, `${i}`);
      let feat: FeatureItem | null = built
        ? { ...built, sketch_plane_id: activeSketchPlaneId, sketch_plane_is_side: isSidePlane }
        : null;
      if (feat) feat = clipCutFeatureToFace(feat);
      if (feat) {
        created.push(feat);
        linkMap.set(ent.id, feat.id);
      }
    });
    if (created.length === 0) return;
    const nextSketches = sketches.map((s) => (linkMap.has(s.id) ? { ...s, linked_feature_id: linkMap.get(s.id) } : s));
    onChangePart({
      ...part,
      has_body: true,
      sketch_entities: mergeVisibleSketches(nextSketches),
      features: [...part.features, ...created],
    });
    if (autoExitOnExtrude) onExitSketch();
  };

  const handleExtrudeBoss = (targetsOverride?: SketchEntity[]) => {
    if (isSidePlane) return; // 侧面按简化策略：只支持向内切除（凹），侧面凸台已停用
    const targets = targetsOverride ?? selectedExtrudable;
    if (targets.length === 0) return;
    const created: FeatureItem[] = [];
    const linkMap = new Map<string, string>();
    targets.forEach((ent, i) => {
      const built = buildBossFeatureForEntity(ent, `${i}`);
      const feat = built
        ? { ...built, sketch_plane_id: activeSketchPlaneId, sketch_plane_is_side: isSidePlane }
        : null;
      if (feat) {
        created.push(feat);
        linkMap.set(ent.id, feat.id);
      }
    });
    if (created.length === 0) return;
    const nextSketches = sketches.map((s) => (linkMap.has(s.id) ? { ...s, linked_feature_id: linkMap.get(s.id) } : s));
    onChangePart({
      ...part,
      has_body: true,
      sketch_entities: mergeVisibleSketches(nextSketches),
      features: [...part.features, ...created],
    });
    if (autoExitOnExtrude) onExitSketch();
  };


  // 旋转 360°：选中的闭合轮廓绕竖直轴（X = revolveAxisX）转一圈 → revolve 特征（建模用）
  const handleRevolveSelected = (ent: SketchEntity, mode: 'add' | 'cut') => {
    const pts: number[][] | null = (() => {
      if (ent.kind === 'polygon' && ent.points && ent.points.length >= 3) return ent.points.map((q) => [q[0], q[1]]);
      if (ent.kind === 'rect' && ent.cx != null && ent.cy != null && ent.width && ent.height)
        return rectToPolygonPoints(ent.cx, ent.cy, ent.width, ent.height);
      if (ent.kind === 'circle' && ent.cx != null && ent.cy != null && ent.diameter) {
        return circlePolygonPoints(ent.cx, ent.cy, ent.diameter / 2);
      }
      if ((ent.kind === 'line' || ent.kind === 'arc') && selectedClosedLoop)
        return selectedClosedLoop.points.map((q) => [q[0], q[1]]);
      return null;
    })();
    if (!pts || pts.length < 3) {
      showToast('请选中一个闭合草图轮廓（多边形/矩形/圆/线弧闭环）再旋转');
      return;
    }
    const axis = Math.max(1, Math.min(part.length_x - 1, revolveAxisX));
    const sides = pts.map((q) => q[0] - axis);
    if (sides.some((v) => v > 1e-6) && sides.some((v) => v < -1e-6)) {
      showToast('轮廓跨过旋转轴：请把轴 X 调到轮廓外侧');
      return;
    }
    if (sides.every((v) => Math.abs(v) < 1e-6)) {
      showToast('轮廓全在旋转轴上，旋转不出东西');
      return;
    }
    const xs = pts.map((q) => q[0]);
    const ys = pts.map((q) => q[1]);
    const feat: FeatureItem = {
      id: `f_rev_${Date.now().toString().slice(-5)}`,
      name: `旋转${mode === 'add' ? '凸台' : '切除'}（绕轴 X=${axis}）`,
      type: 'revolve',
      x: round2((Math.min(...xs) + Math.max(...xs)) / 2),
      y: round2((Math.min(...ys) + Math.max(...ys)) / 2),
      depth: 0,
      through: false,
      corner_radius: 0,
      hole_strategy: 'auto',
      wall_finish_allowance: 0,
      floor_finish_allowance: 0,
      chamfer: 0,
      enabled: true,
      polygon_points: pts.map((q) => [round2(q[0]), round2(q[1])]),
      revolve_op: mode,
      revolve_axis: 'y',
      revolve_axis_pos: axis,
      revolve_angle: 360,
      notes: '2D 剖面绕竖直轴旋转 360°（建模特征，3 轴刀路不生成）',
    };
    onChangePart({ ...part, has_body: true, features: [...part.features, feat] });
    showToast(`已生成旋转${mode === 'add' ? '凸台' : '切除'}（轴 X=${axis}）`);
    if (autoExitOnExtrude) onExitSketch();
  };


  // 沿路径扫掠圆管（Sweep）：选中 直线/圆弧/中心线 作为路径 → sweep 特征
  const handleSweepSelected = (ent: SketchEntity, mode: 'add' | 'cut') => {
    let pts: number[][] = [];
    if (ent.kind === 'line' || ent.kind === 'centerline') {
      if (ent.x1 != null && ent.y1 != null && ent.x2 != null && ent.y2 != null) {
        pts = [[ent.x1, ent.y1], [ent.x2, ent.y2]];
      }
    } else if (ent.kind === 'arc') {
      pts = sampleArcPoints(ent, 48);
    }
    if (pts.length < 2) {
      showToast('请选中一条直线 / 圆弧 / 中心线作为扫掠路径');
      return;
    }
    let plen = 0;
    for (let i = 1; i < pts.length; i++) plen += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
    if (plen < 1) {
      showToast('扫掠路径太短');
      return;
    }
    const d = Math.max(0.5, Math.min(60, Number(sweepDiameter) || 8));
    const xs = pts.map((q) => q[0]);
    const ys = pts.map((q) => q[1]);
    const feat: FeatureItem = {
      id: `f_swp_${Date.now().toString().slice(-5)}`,
      name: `扫掠${mode === 'add' ? '凸台' : '切除'} Ø${d}`,
      type: 'sweep',
      x: round2((Math.min(...xs) + Math.max(...xs)) / 2),
      y: round2((Math.min(...ys) + Math.max(...ys)) / 2),
      depth: 0,
      through: false,
      corner_radius: 0,
      hole_strategy: 'auto',
      wall_finish_allowance: 0,
      floor_finish_allowance: 0,
      chamfer: 0,
      enabled: true,
      sweep_op: mode,
      sweep_diameter: d,
      sweep_path: pts.map((q) => [round2(q[0]), round2(q[1])]),
      notes: '沿草图路径扫掠圆管（建模特征，3 轴刀路不生成）',
    };
    onChangePart({ ...part, has_body: true, features: [...part.features, feat] });
    showToast(`已生成扫掠${mode === 'add' ? '凸台' : '切除'} Ø${d}`);
    if (autoExitOnExtrude) onExitSketch();
  };  // 将闭合草图（矩形 / 圆 / 槽 / 多边形 / 圆弧或线弧闭环）直接「拉伸为零件 3D 实体 + CNC 毛坯」
  const handleExtrudeBaseBody = (entityOverride?: SketchEntity) => {
    const target = entityOverride ?? selectedEntity;
    if (!target || target.kind === 'centerline') return;
    if (hasExistingBody) {
      const ok = window.confirm(
        '当前零件已有 3D 本体。\n\n「拉伸为零件本体」会把这个草图当作新的整体外形，原来的法兰外形会被替换掉。\n\n' +
          '想保留原零件做混合设计：点取消 → 用「拉伸凸台」加料，或「拉伸切除」去料。\n\n' +
          '仍要替换整个本体吗？',
      );
      if (!ok) return;
    }
    const thick = Math.max(2, round1(extrudeBodyThickness || 20));
    // 尊重用户意愿：从空白草图拉伸实体时，默认不强行套外扩毛坯和飞面；仅保留已设置的毛坯偏移
    const keepStock = part.has_stock === true;
    const sideOffX = keepStock ? Math.max(0, round2((part.stock_x - part.length_x) / 2)) : 0;
    const sideOffY = keepStock ? Math.max(0, round2((part.stock_y - part.width_y) / 2)) : 0;
    const topAl = keepStock ? Math.max(0, round2(part.stock_top_allowance)) : 0;
    const botOff = keepStock ? Math.max(0, round2(part.stock_z - part.thickness_z - topAl)) : 0;
    const nextSketches = sketches.filter((s) => s.id !== target.id);
    const syncTopFace = (nlx: number, nly: number): FeatureItem[] => {
      if (!keepStock || topAl <= 0.05) {
        return part.features.filter((f) => f.type !== 'top_face');
      }
      const hasTop = part.features.some((f) => f.type === 'top_face');
      if (hasTop) {
        return part.features.map((f) =>
          f.type === 'top_face'
            ? { ...f, x: round2(nlx / 2), y: round2(nly / 2), length: nlx, width: nly, depth: topAl, enabled: true }
            : f,
        );
      }
      return [
        {
          id: 'f_top',
          name: '顶面飞面找平',
          type: 'top_face',
          x: round2(nlx / 2),
          y: round2(nly / 2),
          length: nlx,
          width: nly,
          depth: topAl,
          through: false,
          corner_radius: 0,
          hole_strategy: 'auto',
          wall_finish_allowance: 0,
          floor_finish_allowance: 0,
          chamfer: 0,
          enabled: true,
          notes: '顶面毛坯飞面余量',
        },
        ...part.features,
      ];
    };

    if ((target.kind === 'rect' || target.kind === 'slot') && target.width && target.height) {
      const nlx = Math.max(5, round2(target.width));
      const nly = Math.max(5, round2(target.height));
      const filletR =
        target.kind === 'slot'
          ? round2(Math.min(nlx, nly) / 2)
          : (target.corner_radius ?? part.edge_fillet ?? 0);
      onChangePart({
        ...part,
        has_body: true,
        has_stock: keepStock,
        part_shape: 'rectangular',
        length_x: nlx,
        width_y: nly,
        thickness_z: thick,
        edge_fillet: filletR,
        corner_fillets: {},
        stock_shape: 'rectangular',
        stock_x: round2(nlx + sideOffX * 2),
        stock_y: round2(nly + sideOffY * 2),
        stock_z: round2(thick + topAl + botOff),
        stock_top_allowance: topAl,
        sketch_entities: mergeVisibleSketches(nextSketches),
        features: syncTopFace(nlx, nly),
      });
      if (autoExitOnExtrude) onExitSketch();
    } else if (target.kind === 'circle' && target.diameter) {
      const d = Math.max(5, round2(target.diameter));
      const sideR = Math.max(sideOffX, sideOffY);
      onChangePart({
        ...part,
        has_body: true,
        has_stock: keepStock,
        part_shape: 'circular',
        length_x: d,
        width_y: d,
        thickness_z: thick,
        corner_fillets: {},
        stock_shape: 'cylindrical',
        stock_diameter: round2(d + sideR * 2),
        stock_x: round2(d + sideR * 2),
        stock_y: round2(d + sideR * 2),
        stock_z: round2(thick + topAl + botOff),
        stock_top_allowance: topAl,
        sketch_entities: mergeVisibleSketches(nextSketches),
        features: syncTopFace(d, d),
      });
      if (autoExitOnExtrude) onExitSketch();
    } else if (target.kind === 'polygon' && target.points && target.points.length >= 3) {
      const xs = target.points.map((p) => p[0]);
      const ys = target.points.map((p) => p[1]);
      const minX = Math.min(...xs);
      const minY = Math.min(...ys);
      const nlx = Math.max(5, round2(Math.max(...xs) - minX));
      const nly = Math.max(5, round2(Math.max(...ys) - minY));
      const normPts = target.points.map(([px, py]) => [round2(px - minX), round2(py - minY)]);
      onChangePart({
        ...part,
        has_body: true,
        has_stock: keepStock,
        part_shape: 'freeform',
        outline_points: normPts,
        length_x: nlx,
        width_y: nly,
        thickness_z: thick,
        corner_fillets: {},
        stock_shape: 'rectangular',
        stock_x: round2(nlx + sideOffX * 2),
        stock_y: round2(nly + sideOffY * 2),
        stock_z: round2(thick + topAl + botOff),
        stock_top_allowance: topAl,
        sketch_entities: mergeVisibleSketches(nextSketches),
        features: syncTopFace(nlx, nly),
      });
      if (autoExitOnExtrude) onExitSketch();
    } else if (target.kind === 'arc' || target.kind === 'line') {
      const loop = findClosedLoopPolygon([target.id], sketches);
      const pts = loop?.points ?? (target.kind === 'arc' ? arcToClosedPolygon(target, arcExtrudeMode, arcSlotWidth) : null);
      if (pts && pts.length >= 3) {
        const xs = pts.map((p) => p[0]);
        const ys = pts.map((p) => p[1]);
        const minX = Math.min(...xs);
        const minY = Math.min(...ys);
        const nlx = Math.max(5, round2(Math.max(...xs) - minX));
        const nly = Math.max(5, round2(Math.max(...ys) - minY));
        const normPts = pts.map(([px, py]) => [round2(px - minX), round2(py - minY)]);
        const dropIds = new Set(loop ? loop.memberIds : [target.id]);
        onChangePart({
          ...part,
          has_body: true,
          has_stock: keepStock,
          part_shape: 'freeform',
          outline_points: normPts,
          length_x: nlx,
          width_y: nly,
          thickness_z: thick,
          corner_fillets: {},
          stock_shape: 'rectangular',
          stock_x: round2(nlx + sideOffX * 2),
          stock_y: round2(nly + sideOffY * 2),
          stock_z: round2(thick + topAl + botOff),
          stock_top_allowance: topAl,
          sketch_entities: mergeVisibleSketches(sketches.filter((s) => !dropIds.has(s.id))),
          features: syncTopFace(nlx, nly),
        });
        if (autoExitOnExtrude) onExitSketch();
      }
    }
  };


  // 闭合轮廓 → 点列（圆/矩形/多边形；供放样等用）
  const closedEntityPoints = (ent: SketchEntity): number[][] | null => {
    if (ent.kind === 'polygon' && ent.points && ent.points.length >= 3) return ent.points.map((q) => [q[0], q[1]]);
    if (ent.kind === 'rect' && ent.cx != null && ent.cy != null && ent.width && ent.height)
      return rectToPolygonPoints(ent.cx, ent.cy, ent.width, ent.height);
    if (ent.kind === 'circle' && ent.cx != null && ent.cy != null && ent.diameter) {
      return circlePolygonPoints(ent.cx, ent.cy, ent.diameter / 2);
    }
    return null;
  };

  // 放样（Loft）：多选 2 个闭合轮廓 → 上下渐变放样实体（凸台向上 / 切除向下）
  const handleLoftSelected = (mode: 'add' | 'cut') => {
    const ents = selectedExtrudable.slice(0, 2);
    if (ents.length !== 2) {
      showToast('请先用「多选」选中 2 个闭合轮廓再放样');
      return;
    }
    const pa = closedEntityPoints(ents[0]);
    const pb = closedEntityPoints(ents[1]);
    if (!pa || !pb) {
      showToast('放样需要两个闭合轮廓（圆 / 矩形 / 多边形）');
      return;
    }
    const h = Math.max(1, Math.min(part.thickness_z * 2, Number(loftHeight) || 10));
    const allx = [...pa, ...pb].map((q) => q[0]);
    const ally = [...pa, ...pb].map((q) => q[1]);
    const feat: FeatureItem = {
      id: `f_loft_${Date.now().toString().slice(-5)}`,
      name: `放样${mode === 'add' ? '凸台' : '切除'} 高${h}`,
      type: 'loft',
      x: round2((Math.min(...allx) + Math.max(...allx)) / 2),
      y: round2((Math.min(...ally) + Math.max(...ally)) / 2),
      depth: 0,
      through: false,
      corner_radius: 0,
      hole_strategy: 'auto',
      wall_finish_allowance: 0,
      floor_finish_allowance: 0,
      chamfer: 0,
      enabled: true,
      loft_op: mode,
      loft_height: h,
      loft_sections: [
        pa.map((q) => [round2(q[0]), round2(q[1])]),
        pb.map((q) => [round2(q[0]), round2(q[1])]),
      ],
      notes: '两个草图闭合轮廓放样（建模特征，3 轴刀路不生成）',
    };
    onChangePart({ ...part, has_body: true, features: [...part.features, feat] });
    showToast(`已生成放样${mode === 'add' ? '凸台' : '切除'} 高${h}`);
    if (autoExitOnExtrude) onExitSketch();
  };
  const handleDuplicateEntity = (ent: SketchEntity) => {
    const nid = `sk_dup_${Date.now().toString().slice(-5)}`;
    const copy: SketchEntity = {
      ...ent,
      id: nid,
      linked_feature_id: null,
      label: `${ent.label || ent.kind} 副本`,
    };
    if ((ent.kind === 'centerline' || ent.kind === 'line') && ent.x1 != null && ent.x2 != null && ent.y1 != null && ent.y2 != null) {
      copy.x1 = round2(ent.x1 + 8);
      copy.x2 = round2(ent.x2 + 8);
    } else if (ent.kind === 'polygon' && ent.points) {
      copy.points = ent.points.map(([px, py]) => [round2(px + 8), round2(py + 8)]);
    } else if (ent.cx != null && ent.cy != null) {
      copy.cx = round2(ent.cx + 10);
      copy.cy = round2(ent.cy + 10);
    }
    commitSketches([...sketches, copy]);
    setSelectedIds([nid]);
  };

  const handleToggleConstruction = (ent: SketchEntity) => {
    if (ent.kind !== 'line' && ent.kind !== 'centerline') return;
    const nextKind = ent.kind === 'centerline' ? 'line' : 'centerline';
    commitSketches(
      sketches.map((s) =>
        s.id === ent.id
          ? { ...s, kind: nextKind, construction: nextKind === 'centerline', label: nextKind === 'centerline' ? '中心线' : '直线' }
          : s,
      ),
    );
  };

  const handleSetAsOuterOutline = () => {
    if (!selectedEntity || selectedEntity.kind !== 'polygon' || !selectedEntity.points || selectedEntity.points.length < 3) return;
    onChangePart({
      ...part,
      part_shape: 'freeform',
      outline_points: selectedEntity.points,
    });
  };

  const handleChangeEdgeChamfer = (cVal: number) => {
    const cleanC = Math.max(0, Math.min(3.5, round2(cVal)));
    const existingIdx = part.features.findIndex((f) => f.type === 'chamfer_edge');
    let nextFeatures = [...part.features];
    if (cleanC >= 0.2) {
      const chFeat: FeatureItem = {
        id: existingIdx >= 0 ? part.features[existingIdx].id : `f_chamfer_outer`,
        name: `顶面外边缘倒斜角 C${cleanC}`,
        type: 'chamfer_edge',
        x: round2(lx / 2),
        y: round2(ly / 2),
        length: lx,
        width: ly,
        depth: cleanC,
        through: false,
        corner_radius: 0,
        hole_strategy: 'auto',
        wall_finish_allowance: 0,
        floor_finish_allowance: 0,
        chamfer: cleanC,
        enabled: true,
        notes: 'T08 90° 倒角刀自动去毛刺倒斜角',
      };
      if (existingIdx >= 0) nextFeatures[existingIdx] = chFeat;
      else nextFeatures.push(chFeat);
    } else if (existingIdx >= 0) {
      nextFeatures = nextFeatures.filter((_, i) => i !== existingIdx);
    }
    onChangePart({ ...part, edge_chamfer: cleanC, features: nextFeatures });
  };

  const handleRunAISketch = async (overridePrompt?: string) => {
    const text = (overridePrompt ?? aiPrompt).trim();
    if (!text) return;

    // 优先响应纯撤销/重做意图：有草图本地撤销栈时先撤草图一步，否则调全局历史撤销
    const isPureUndo = /^(?:请|帮我)?(?:撤销|撤回|回到上一步|undo)(?:\s*([一两二三四五六]|\d+)\s*步)?[。！!]?$/i.test(text);
    const isPureRedo = /^(?:请|帮我)?(?:重做|恢复撤销|redo)(?:\s*([一两二三四五六]|\d+)\s*步)?[。！!]?$/i.test(text);
    if (isPureUndo && undoStack.length > 0) {
      handleUndo();
      if (!overridePrompt) setAiPrompt('');
      setAiNotice({ text: '已撤销上一步草图绘制', provider: '历史引擎' });
      onAppendAIMessage?.({ role: 'user', text: `[草图] ${text}`, channel: 'sketch' });
      onAppendAIMessage?.({ role: 'assistant', text: '已撤销上一步草图绘制', provider: '历史引擎', channel: 'sketch' });
      return;
    }
    if (isPureRedo && redoStack.length > 0) {
      handleRedo();
      if (!overridePrompt) setAiPrompt('');
      setAiNotice({ text: '已重做上一步草图绘制', provider: '历史引擎' });
      onAppendAIMessage?.({ role: 'user', text: `[草图] ${text}`, channel: 'sketch' });
      onAppendAIMessage?.({ role: 'assistant', text: '已重做上一步草图绘制', provider: '历史引擎', channel: 'sketch' });
      return;
    }
    if ((isPureUndo || isPureRedo) && onTryLocalUndo) {
      const localRes = onTryLocalUndo(text);
      if (localRes.handled) {
        if (!overridePrompt) setAiPrompt('');
        setAiNotice({ text: localRes.reply, provider: '历史引擎' });
        return;
      }
    }

    setAiLoading(true);
    setAiNotice(null);
    setUndoStack((prev) => [...prev.slice(-24), sketches]);
    if (!overridePrompt) setAiPrompt('');
    onAppendAIMessage?.({ role: 'user', text: `[草图] ${text}`, channel: 'sketch' });

    try {
      const res = await assistSketchWithAI({
        part,
        prompt: text,
        selected_sketch_ids: selectedIds,
        ai_config: aiConfig,
        chat_history: chatHistory,
        recent_actions: recentActions.slice(-10),
      });

      if ((res.undo_steps ?? 0) > 0 && onUndoSteps) {
        const labels = onUndoSteps(res.undo_steps || 1);
        const msg = labels.length > 0 ? `已撤销：${labels.join('、')}` : '当前没有可撤销的操作';
        setAiNotice({ text: msg, provider: res.provider_label });
        onAppendAIMessage?.({ role: 'assistant', text: msg, provider: res.provider_label, channel: 'sketch' });
        return;
      }
      if ((res.redo_steps ?? 0) > 0 && onRedoSteps) {
        const labels = onRedoSteps(res.redo_steps || 1);
        const msg = labels.length > 0 ? `已重做：${labels.join('、')}` : '当前没有可重做的操作';
        setAiNotice({ text: msg, provider: res.provider_label });
        onAppendAIMessage?.({ role: 'assistant', text: msg, provider: res.provider_label, channel: 'sketch' });
        return;
      }

      onChangePart(res.part, `草图AI：${res.summary}`);
      onRecordAction?.(`草图AI：${res.summary}`);
      setAiNotice({ text: res.summary, actions: res.actions, provider: res.provider_label });
      onAppendAIMessage?.({
        role: 'assistant',
        text: res.summary,
        detail: res.actions,
        provider: res.provider_label,
        channel: 'sketch',
      });
      if (res.auto_exit_to_3d && autoExitOnExtrude) {
        onExitSketch();
      }
    } catch (err) {
      setAiNotice({ text: `AI 草图联动失败：${String(err)}`, provider: '错误' });
    } finally {
      setAiLoading(false);
    }
  };

  const toggleSelectEntity = (id: string, isMulti: boolean) => {
    if (activeOp === 'mirror') {
      const ent = sketches.find((s) => s.id === id);
      if (!ent) return;
      if (mirrorPickStage === 'axis') {
        if (ent.kind === 'centerline' || ent.kind === 'line') {
          setMirrorAxisId(id);
          return;
        }
      }
      setMirrorSourceIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
      return;
    }
    setSelectedIds((prev) => {
      if (isMulti) {
        return prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id];
      }
      return [id];
    });
  };

  const commitDrawnShape = (p0: Pt, p1: Pt) => {
    const ts = Date.now().toString().slice(-5);
    if (tool === 'line' || tool === 'centerline') {
      const x2 = p1.x;
      const y2 = p1.y;
      const len = Math.hypot(x2 - p0.x, y2 - p0.y);
      if (len >= 1.5) {
        const isCl = tool === 'centerline';
        const id = `sk_${isCl ? 'cl' : 'ln'}_${ts}`;
        commitSketches([
          ...sketches,
          {
            id,
            kind: isCl ? 'centerline' : 'line',
            construction: isCl,
            x1: round2(p0.x),
            y1: round2(p0.y),
            x2: round2(x2),
            y2: round2(y2),
            label: `${isCl ? '中心线' : '直线'} L=${round1(len)}`,
          },
        ]);
        setSelectedIds([id]);
      }
    } else if (tool === 'rect') {
      const w = Math.abs(p1.x - p0.x);
      const h = Math.abs(p1.y - p0.y);
      if (w >= 2 && h >= 2) {
        const id = `sk_rect_${ts}`;
        commitSketches([
          ...sketches,
          {
            id,
            kind: 'rect',
            cx: round2((p0.x + p1.x) / 2),
            cy: round2((p0.y + p1.y) / 2),
            width: round2(w),
            height: round2(h),
            corner_radius: 0,
            label: `矩形 ${round1(w)}×${round1(h)}`,
          },
        ]);
        setSelectedIds([id]);
        setTool('select');
      }
    } else if (tool === 'slot') {
      const w = Math.abs(p1.x - p0.x);
      const h = Math.abs(p1.y - p0.y);
      if (w >= 3 && h >= 2) {
        const id = `sk_slot_${ts}`;
        commitSketches([
          ...sketches,
          {
            id,
            kind: 'slot',
            cx: round2((p0.x + p1.x) / 2),
            cy: round2((p0.y + p1.y) / 2),
            width: round2(w),
            height: round2(h),
            corner_radius: round2(Math.min(w, h) / 2),
            label: `直槽 ${round1(w)}×${round1(h)}`,
          },
        ]);
        setSelectedIds([id]);
        setTool('select');
      }
    } else if (tool === 'circle') {
      const rad = Math.hypot(p1.x - p0.x, p1.y - p0.y);
      if (rad >= 1) {
        const id = `sk_cir_${ts}`;
        commitSketches([
          ...sketches,
          {
            id,
            kind: 'circle',
            cx: round2(p0.x),
            cy: round2(p0.y),
            diameter: round2(rad * 2),
            label: `圆 Ø${round1(rad * 2)}`,
          },
        ]);
        setSelectedIds([id]);
        setTool('select');
      }
    } else if (tool === 'reg_poly') {
      const rad = Math.hypot(p1.x - p0.x, p1.y - p0.y);
      if (rad >= 1.5) {
        const rotDeg = (Math.atan2(p1.y - p0.y, p1.x - p0.x) * 180) / Math.PI;
        const polyEnt = createRegularPolygonEntity(p0.x, p0.y, rad, regPolySides, rotDeg, `sk_rpoly_${ts}`);
        commitSketches([...sketches, polyEnt]);
        setSelectedIds([polyEnt.id]);
        setTool('select');
      }
    }
  };

  const handleApplyDimensionEdit = (dimId: string, rawText: string) => {
    const dim = dimensions.find((d) => d.id === dimId);
    const num = parseFloat(rawText);
    if (!dim || Number.isNaN(num) || num <= 0) {
      setEditingDimId(null);
      return;
    }
    const res = applyDimensionValue(dim, num, part);
    if (res) {
      onChangePart(res.nextPart, res.summary);
      showToast(res.summary);
    }
    setEditingDimId(null);
  };

  // 对单个多边形/矩形顶点执行倒圆角(fillet)或倒斜角(chamfer)
  const applyVertexCornerOp = useCallback(
    (entId: string, vertexIdx: number, mode: 'fillet' | 'chamfer') => {
      const target = sketches.find((s) => s.id === entId);
      if (!target) return;
      const size = mode === 'fillet' ? sketchFilletSize : sketchChamferSize;
      const basePts =
        target.kind === 'polygon' && target.points && target.points.length >= 3
          ? target.points
          : target.kind === 'rect' && target.cx != null && target.cy != null && target.width && target.height
            ? rectToPolygonPoints(target.cx, target.cy, target.width, target.height)
            : null;
      if (!basePts) return;
      const nextPts = filletPolygonVertex(basePts, vertexIdx, size, mode, 10);
      if (!nextPts) {
        showToast(`该顶点相邻边过短，无法倒 ${mode === 'fillet' ? `R${size}` : `C${size}`}`);
        return;
      }
      const nextEnt: SketchEntity = {
        ...target,
        kind: 'polygon',
        points: nextPts,
        label:
          mode === 'fillet'
            ? `${target.label || '轮廓'} · 角R${round1(size)}`
            : `${target.label || '轮廓'} · 角C${round1(size)}`,
      };
      commitSketches(sketches.map((s) => (s.id === entId ? nextEnt : s)));
      setSelectedIds([entId]);
      showToast(mode === 'fillet' ? `已对该顶点倒 R${size} 圆弧角` : `已对该顶点倒 C${size} 斜角`);
    },
    [sketches, sketchFilletSize, sketchChamferSize, commitSketches, showToast],
  );

  // 鼠标事件处理
  const handlePointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    setCtxMenu(null);
    if (e.button === 1 || e.button === 2 || (e.button === 0 && spaceDown)) {
      e.preventDefault();
      if (e.button === 2) {
        const hitEntId = (e.target as Element)?.closest?.('[data-sketch-id]')?.getAttribute('data-sketch-id') ?? null;
        rightDownRef.current = { x: e.clientX, y: e.clientY, entityId: hitEntId };
      }
      panMovedRef.current = false;
      setPanState({ startClientX: e.clientX, startClientY: e.clientY, origVB: { ...viewBox } });
      return;
    }
    if (e.button !== 0) return;

    const rawWorld = clientToWorldRaw(e.clientX, e.clientY);
    const snapped = runSmartSnap(rawWorld);
    setCursorWorld(snapped);

    // 三点圆弧工具：第 1 点起点 -> 第 2 点终点 -> 第 3 点弧上经过点
    if (tool === 'arc') {
      if (!arcDraft) {
        setArcDraft({ p1: { x: snapped.x, y: snapped.y } });
        showToast('已定圆弧起点：请点击圆弧终点');
        return;
      }
      if (!arcDraft.p2) {
        if (Math.hypot(snapped.x - arcDraft.p1.x, snapped.y - arcDraft.p1.y) < 0.8) {
          showToast('圆弧终点不能与起点重合');
          return;
        }
        setArcDraft({ p1: arcDraft.p1, p2: { x: snapped.x, y: snapped.y } });
        showToast('已定圆弧终点：移动鼠标调整弧度后单击确定圆弧');
        return;
      }
      const info = computeArcFrom3Points(arcDraft.p1, arcDraft.p2, { x: snapped.x, y: snapped.y });
      const newId = `sk_arc_${Date.now().toString().slice(-5)}`;
      const newArc: SketchEntity = {
        id: newId,
        kind: 'arc',
        construction: false,
        x1: round2(arcDraft.p1.x),
        y1: round2(arcDraft.p1.y),
        x2: round2(arcDraft.p2.x),
        y2: round2(arcDraft.p2.y),
        mid_x: round2(snapped.x),
        mid_y: round2(snapped.y),
        cx: info ? info.cx : null,
        cy: info ? info.cy : null,
        radius: info ? info.radius : null,
        label: info ? `圆弧 R${round1(info.radius)}` : '圆弧',
      };
      commitSketches([...sketches, newArc]);
      setArcDraft(null);
      setSelectedIds([newId]);
      showToast(info ? `已创建三点圆弧 R${round1(info.radius)}mm` : '已创建圆弧');
      return;
    }

    // 草图倒圆角 / 草图倒斜角：支持点多边形/矩形顶点、或依次点两条相交直线
    if (tool === 'fillet_2d' || tool === 'chamfer_2d') {
      const mode: 'fillet' | 'chamfer' = tool === 'fillet_2d' ? 'fillet' : 'chamfer';
      const size = mode === 'fillet' ? sketchFilletSize : sketchChamferSize;
      const vTol = Math.max(2.8, viewBox.width * 0.025);

      // 1) 优先检测是否点中了某个多边形或矩形的顶点
      let bestHit: { entId: string; vIdx: number; dist: number } | null = null;
      for (const s of sketches) {
        const pts =
          s.kind === 'polygon' && s.points && s.points.length >= 3
            ? s.points
            : s.kind === 'rect' && s.cx != null && s.cy != null && s.width && s.height
              ? rectToPolygonPoints(s.cx, s.cy, s.width, s.height)
              : null;
        if (!pts) continue;
        for (let vi = 0; vi < pts.length; vi++) {
          const d = Math.hypot(rawWorld.x - pts[vi][0], rawWorld.y - pts[vi][1]);
          if (d <= vTol && (!bestHit || d < bestHit.dist)) {
            bestHit = { entId: s.id, vIdx: vi, dist: d };
          }
        }
      }
      if (bestHit) {
        applyVertexCornerOp(bestHit.entId, bestHit.vIdx, mode);
        setCornerPickFirstLineId(null);
        return;
      }

      // 2) 其次检测是否点中了直线（两条相交直线倒圆角/斜角）
      const hitElId = (e.target as Element)?.closest?.('[data-sketch-id]')?.getAttribute('data-sketch-id') ?? null;
      const hitEnt = hitElId ? sketches.find((s) => s.id === hitElId) : null;
      if (hitEnt && (hitEnt.kind === 'line' || hitEnt.kind === 'centerline')) {
        if (!cornerPickFirstLineId || cornerPickFirstLineId === hitEnt.id) {
          setCornerPickFirstLineId(hitEnt.id);
          setSelectedIds([hitEnt.id]);
          showToast(`已选第 1 条直线，请单击相邻的第 2 条直线生成 ${mode === 'fillet' ? `R${size} 圆弧` : `C${size} 斜角`}`);
          return;
        }
        const firstLine = sketches.find((s) => s.id === cornerPickFirstLineId);
        if (firstLine) {
          const res = filletTwoLines(firstLine, hitEnt, size, mode);
          if (res) {
            const nextList = sketches
              .map((s) => (s.id === firstLine.id ? res.nextA : s.id === hitEnt.id ? res.nextB : s))
              .concat(res.bridge);
            commitSketches(nextList);
            setSelectedIds([res.bridge.id]);
            showToast(mode === 'fillet' ? `已在两直线交点生成 R${round1(res.bridge.radius ?? size)} 圆角弧` : `已在两直线交点生成 C${size} 斜角`);
          } else {
            showToast('这两条直线近似平行或长度不足，无法生成倒角');
          }
        }
        setCornerPickFirstLineId(null);
        return;
      }

      // 3) 若点中了矩形/直槽内部，则统一设置四角圆角
      if (hitEnt && hitEnt.kind === 'rect' && mode === 'fillet') {
        const maxR = Math.min((hitEnt.width ?? 10) / 2, (hitEnt.height ?? 10) / 2);
        const nr = round2(Math.min(size, maxR));
        commitSketches(sketches.map((s) => (s.id === hitEnt.id ? { ...s, corner_radius: nr } : s)));
        showToast(`已将矩形四角统一倒 R${nr} 圆角（单击单个顶点可单角倒圆）`);
        return;
      }

      showToast(`请单击矩形/多边形的绿色顶点，或依次单击两条相交直线`);
      return;
    }

    // 剪刀修剪工具：单击直线多余线段按交点剪除；单击圆弧删除
    if (tool === 'trim') {
      const hitElId = (e.target as Element)?.closest?.('[data-sketch-id]')?.getAttribute('data-sketch-id') ?? null;
      const hitEnt = hitElId ? sketches.find((s) => s.id === hitElId) : null;
      if (!hitEnt) {
        showToast('请将剪刀对准要修剪的直线线段单击');
        return;
      }
      if (hitEnt.kind === 'line' || hitEnt.kind === 'centerline') {
        const replacements = trimLineAtPoint(hitEnt, rawWorld, sketches, lx, ly);
        if (replacements) {
          const nextList: SketchEntity[] = [];
          for (const s of sketches) {
            if (s.id === hitEnt.id) nextList.push(...replacements);
            else nextList.push(s);
          }
          commitSketches(nextList);
          showToast(replacements.length === 0 ? '已修剪移除该线段' : `已按交点修剪，保留 ${replacements.length} 段`);
        }
        return;
      }
      commitSketches(sketches.filter((s) => s.id !== hitEnt.id));
      showToast(`已修剪移除「${hitEnt.label || hitEnt.kind}」`);
      return;
    }

    // 智能尺寸标注模式（点单边 / 点两边 / 点两点 / 点圆 → 拉出引出线放置并弹出数值修改框）
    if (tool === 'dimension') {
      const tol = Math.max(2.6, viewBox.width * 0.025);
      const hitRef = findNearestDimRef(rawWorld, part, sketches, tol, dimPick1?.id);

      // 阶段 3：已选好两个对象（或单圆），本次点击确定尺寸线放置位置并打开数值编辑
      if (dimPick1 && (dimPick2 || dimPick1.kind === 'circle')) {
        const newDim: SketchDimensionItem = {
          id: `dim_${Date.now().toString().slice(-5)}`,
          ref1: dimPick1,
          ref2: dimPick2,
          offsetPt: { x: round2(rawWorld.x), y: round2(rawWorld.y) },
          sketch_plane_id: activeSketchPlaneId,
        };
        const vis = computeDimensionVisual(newDim, part, sketches, strokeUnit);
        if (vis) {
          newDim.axisHint = vis.axis;
          setDimensions((prev) => [...prev, newDim]);
          setEditingDimId(newDim.id);
          setEditingDimDraft(String(vis.value));
        }
        setDimPick1(null);
        setDimPick2(null);
        return;
      }

      // 阶段 2：已选第一条边/点；如果点到第二个对象就测两者间距，如果点空白处且第一个是单边则直接放置单边长度标注
      if (dimPick1) {
        if (hitRef) {
          setDimPick2(hitRef);
          showToast(`已选「${dimPick1.label}」↔「${hitRef.label}」，移动拉出尺寸线后单击放置`);
          return;
        }
        if (dimPick1.kind === 'edge') {
          const newDim: SketchDimensionItem = {
            id: `dim_${Date.now().toString().slice(-5)}`,
            ref1: dimPick1,
            ref2: null,
            offsetPt: { x: round2(rawWorld.x), y: round2(rawWorld.y) },
          sketch_plane_id: activeSketchPlaneId,
          };
          const vis = computeDimensionVisual(newDim, part, sketches, strokeUnit);
          if (vis) {
            newDim.axisHint = vis.axis;
            setDimensions((prev) => [...prev, newDim]);
            setEditingDimId(newDim.id);
            setEditingDimDraft(String(vis.value));
          }
          setDimPick1(null);
          return;
        }
        return;
      }

      // 阶段 1：拾取第一个边 / 点 / 圆
      if (hitRef) {
        setDimPick1(hitRef);
        setDimPick2(null);
        showToast(
          hitRef.kind === 'circle'
            ? `已选「${hitRef.label}」，拉出直径线后单击放置并改尺寸`
            : hitRef.kind === 'edge'
              ? `已选「${hitRef.label}」：再点另一条边/点测间距，或点空白处直接标此边长度`
              : `已选起点「${hitRef.label}」：请点击第二个点或边`,
        );
      }
      return;
    }

    if (tool === 'select') {
      if (e.target === svgRef.current || (e.target as Element).getAttribute('data-bg') === '1') {
        // 空白处左键/三指拖动直接平移 2D 视角；原地单击(<4px)松手则取消选中
        panMovedRef.current = false;
        setPanState({
          startClientX: e.clientX,
          startClientY: e.clientY,
          origVB: { ...viewBox },
          clearSelOnClick: activeOp === 'none' && !e.shiftKey && !multiSelectMode,
        });
      }
      return;
    }

    if (tool === 'polygon') {
      if (polyPts.length >= 3) {
        const first = polyPts[0];
        if (Math.hypot(snapped.x - first.x, snapped.y - first.y) <= Math.max(2.0, viewBox.width * 0.02)) {
          const newId = `sk_poly_${Date.now().toString().slice(-5)}`;
          commitSketches([
            ...sketches,
            {
              id: newId,
              kind: 'polygon',
              construction: false,
              points: polyPts.map((p) => [round2(p.x), round2(p.y)]),
              label: `多边形 (${polyPts.length}点)`,
            },
          ]);
          setPolyPts([]);
          setSelectedIds([newId]);
          setTool('select');
          return;
        }
      }
      setPolyPts((prev) => [...prev, { x: snapped.x, y: snapped.y }]);
      return;
    }

    // 双模式画图：如果处于「单击起点后等待第二次单击落终点」状态，本次单击立即落点完成！
    if (dragStart && dragStart.awaitingSecondClick) {
      commitDrawnShape(dragStart, snapped);
      setDragStart(null);
      return;
    }

    setDragStart({
      x: snapped.x,
      y: snapped.y,
      hostDir: snapped.snapHostDir,
      startClientX: e.clientX,
      startClientY: e.clientY,
      awaitingSecondClick: false,
    });
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (panState && svgRef.current) {
      if (Math.hypot(e.clientX - panState.startClientX, e.clientY - panState.startClientY) >= 4) {
        panMovedRef.current = true;
      }
      const rect = svgRef.current.getBoundingClientRect();
      const scale = Math.min(rect.width / panState.origVB.width, rect.height / panState.origVB.height);
      const dx = (e.clientX - panState.startClientX) / scale;
      const dy = (e.clientY - panState.startClientY) / scale;
      setViewBox({
        ...panState.origVB,
        minX: panState.origVB.minX - dx,
        minY: panState.origVB.minY - dy,
      });
      return;
    }

    const rawWorld = clientToWorldRaw(e.clientX, e.clientY);
    const originForDrag = draggingEntityId && dragEntityOrigin ? dragEntityOrigin.startWorld : undefined;
    const snapped = runSmartSnap(rawWorld, originForDrag);
    setCursorWorld(snapped);

    if (tool === 'dimension') {
      const tol = Math.max(2.6, viewBox.width * 0.025);
      setDimHoverRef(findNearestDimRef(rawWorld, part, sketches, tol, dimPick1?.id));
    } else if (dimHoverRef) {
      setDimHoverRef(null);
    }

    if (draggingEntityId && dragEntityOrigin) {
      const dx = snapped.x - dragEntityOrigin.startWorld.x;
      const dy = snapped.y - dragEntityOrigin.startWorld.y;
      if (Math.hypot(dx, dy) < 0.05) return;
      const orig = dragEntityOrigin.orig;
      const moved: SketchEntity = { ...orig };
      if ((orig.kind === 'centerline' || orig.kind === 'line') && orig.x1 != null && orig.y1 != null && orig.x2 != null && orig.y2 != null) {
        moved.x1 = round2(orig.x1 + dx);
        moved.y1 = round2(orig.y1 + dy);
        moved.x2 = round2(orig.x2 + dx);
        moved.y2 = round2(orig.y2 + dy);
      } else if (orig.kind === 'arc' && orig.x1 != null && orig.y1 != null && orig.x2 != null && orig.y2 != null) {
        moved.x1 = round2(orig.x1 + dx);
        moved.y1 = round2(orig.y1 + dy);
        moved.x2 = round2(orig.x2 + dx);
        moved.y2 = round2(orig.y2 + dy);
        if (orig.mid_x != null) moved.mid_x = round2(orig.mid_x + dx);
        if (orig.mid_y != null) moved.mid_y = round2(orig.mid_y + dy);
        if (orig.cx != null) moved.cx = round2(orig.cx + dx);
        if (orig.cy != null) moved.cy = round2(orig.cy + dy);
      } else if (orig.kind === 'polygon' && orig.points) {
        moved.points = orig.points.map(([px, py]) => [round2(px + dx), round2(py + dy)]);
      } else if (orig.cx != null && orig.cy != null) {
        moved.cx = round2(orig.cx + dx);
        moved.cy = round2(orig.cy + dy);
      }
      if (!dragEntityOrigin.pushedUndo) {
        setDragEntityOrigin({ ...dragEntityOrigin, pushedUndo: true });
        commitSketches(sketches.map((s) => (s.id === draggingEntityId ? moved : s)), true);
      } else {
        commitSketches(sketches.map((s) => (s.id === draggingEntityId ? moved : s)), false);
      }
    }
  };

  const openSketchContextMenu = (clientX: number, clientY: number, entityId: string | null) => {
    const ent = entityId ? sketches.find((s) => s.id === entityId) ?? null : null;
    if (ent) {
      if (!selectedIds.includes(ent.id)) setSelectedIds([ent.id]);
      const items: ContextMenuItem[] = [];
      if (ent.kind !== 'centerline' && ent.kind !== 'line') {
        items.push(
          {
            id: 'ext_cut',
            label: `拉伸切除（深 ${extrudeDepth}mm）`,
            icon: <ArrowDownToLine className="w-3.5 h-3.5" />,
            onClick: () => handleExtrudeCut([ent]),
          },
          {
            id: 'ext_boss',
            label: `拉伸凸台（高 ${extrudeBossHeight}mm）`,
            icon: <ArrowUpFromLine className="w-3.5 h-3.5" />,
            onClick: () => handleExtrudeBoss([ent]),
          },
        );
        if (isSidePlane) {
          const _bi = items.findIndex((it) => it.id === 'ext_boss');
          if (_bi >= 0) items.splice(_bi, 1);
        }
        if (!hasExistingBody && (ent.kind === 'rect' || ent.kind === 'circle' || ent.kind === 'polygon')) {
          items.push({
            id: 'ext_body',
            label: `拉伸为零件本体（厚 ${extrudeBodyThickness}mm）`,
            icon: <Box className="w-3.5 h-3.5" />,
            onClick: () => handleExtrudeBaseBody(ent),
          });
        }
        items.push(
          {
            id: 'op_mirror',
            label: '镜像（可选中心线）...',
            icon: <FlipHorizontal2 className="w-3.5 h-3.5 text-cyan-400" />,
            dividerBefore: true,
            onClick: () => {
              setSelectedIds([ent.id]);
              openOpPanel('mirror');
            },
          },
          {
            id: 'op_rpat',
            label: '矩形阵列...',
            icon: <Grid2x2 className="w-3.5 h-3.5" />,
            onClick: () => {
              setSelectedIds([ent.id]);
              openOpPanel('rect_pattern');
            },
          },
          {
            id: 'op_cpat',
            label: '圆形/法兰阵列...',
            icon: <Orbit className="w-3.5 h-3.5" />,
            onClick: () => {
              setSelectedIds([ent.id]);
              openOpPanel('circular_pattern');
            },
          },
          {
            id: 'op_offset',
            label: '等距偏移（内外缩放）...',
            icon: <Maximize2 className="w-3.5 h-3.5" />,
            onClick: () => {
              setSelectedIds([ent.id]);
              openOpPanel('offset');
            },
          },
          {
            id: 'dup',
            label: '复制一份图元',
            icon: <Copy className="w-3.5 h-3.5" />,
            onClick: () => handleDuplicateEntity(ent),
          },
          {
            id: 'ai_polish',
            label: '让 AI 精修此图元（对称/阵列/倒角）',
            icon: <Sparkles className="w-3.5 h-3.5 text-blue-400" />,
            onClick: () =>
              handleRunAISketch(`优化选中的草图图元（${ent.label || ent.kind}）：保持对称美观并自动倒圆角/倒角`),
          },
        );
      } else {
        items.push({
          id: 'toggle_constr',
          label: ent.kind === 'centerline' ? '转为实线（直线）' : '转为中心线（构造线）',
          icon: <Slash className="w-3.5 h-3.5" />,
          onClick: () => handleToggleConstruction(ent),
        });
        items.push({
          id: 'use_as_axis',
          label: '设为主镜像轴并打开镜像面板',
          icon: <FlipHorizontal2 className="w-3.5 h-3.5 text-amber-400" />,
          onClick: () => {
            openOpPanel('mirror');
            setMirrorAxisId(ent.id);
          },
        });
      }
      items.push({
        id: 'del',
        label: '删除此草图图元',
        danger: true,
        dividerBefore: true,
        icon: <Trash2 className="w-3.5 h-3.5" />,
        onClick: () => {
          commitSketches(sketches.filter((s) => s.id !== ent.id));
          setSelectedIds((prev) => prev.filter((x) => x !== ent.id));
        },
      });
      setCtxMenu({ x: clientX, y: clientY, title: ent.label || '草图图元', items });
      return;
    }

    // 空白画板右键菜单
    setCtxMenu({
      x: clientX,
      y: clientY,
      title: '2D 草图画板',
      items: [
        {
          id: 't_line',
          label: '画直线（支持中点与90°直角捕捉）',
          icon: <Slash className="w-3.5 h-3.5 text-blue-400" />,
          onClick: () => setTool('line'),
        },
        {
          id: 'add_cl',
          label: '添加十字中心线',
          icon: <Crosshair className="w-3.5 h-3.5 text-amber-400" />,
          onClick: addCrossCenterlines,
        },
        {
          id: 't_rect',
          label: '画矩形',
          icon: <Square className="w-3.5 h-3.5" />,
          dividerBefore: true,
          onClick: () => setTool('rect'),
        },
        {
          id: 't_circle',
          label: '画圆',
          icon: <Circle className="w-3.5 h-3.5" />,
          onClick: () => setTool('circle'),
        },
        {
          id: 't_slot',
          label: '画直槽口',
          icon: <RectangleHorizontal className="w-3.5 h-3.5" />,
          onClick: () => setTool('slot'),
        },
        {
          id: 't_poly',
          label: '画多边形 / 正六边形',
          icon: <Hexagon className="w-3.5 h-3.5" />,
          onClick: () => setTool('reg_poly'),
        },
        {
          id: 'op_m',
          label: '交互式镜像 / 阵列 / 偏移',
          icon: <FlipHorizontal2 className="w-3.5 h-3.5 text-emerald-400" />,
          dividerBefore: true,
          onClick: () => openOpPanel('mirror'),
        },
        {
          id: 'c1',
          label: '外边缘加倒斜角 C1',
          onClick: () => handleChangeEdgeChamfer(1.0),
        },
        {
          id: 'r5',
          label: '外四角倒圆角 R5',
          onClick: () => onChangePart({ ...part, edge_fillet: 5 }),
        },
        {
          id: 'exit',
          label: '完成草图 · 回到 3D',
          dividerBefore: true,
          icon: <Check className="w-3.5 h-3.5 text-emerald-400" />,
          onClick: onExitSketch,
        },
      ],
    });
  };

  const handlePointerUp = (e: React.PointerEvent<SVGSVGElement>) => {
    if (rightDownRef.current && e.button === 2) {
      const dist = Math.hypot(e.clientX - rightDownRef.current.x, e.clientY - rightDownRef.current.y);
      const hitId = rightDownRef.current.entityId;
      rightDownRef.current = null;
      setPanState(null);
      if (dist < 5) {
        openSketchContextMenu(e.clientX, e.clientY, hitId);
      }
      return;
    }
    if (panState) {
      if (panState.clearSelOnClick && !panMovedRef.current) {
        setSelectedIds([]);
      }
      setPanState(null);
      return;
    }
    if (draggingEntityId) {
      setDraggingEntityId(null);
      setDragEntityOrigin(null);
      return;
    }
    if (!dragStart) return;

    // 双模式判断：按住拖拽 >= 6px 松手即完成；原地单击松手(<6px)则保持起点进入「单击-移动-再单击」模式！
    const screenDist = Math.hypot(e.clientX - dragStart.startClientX, e.clientY - dragStart.startClientY);
    if (screenDist < 6) {
      if (!dragStart.awaitingSecondClick) {
        setDragStart((prev) => (prev ? { ...prev, awaitingSecondClick: true } : null));
      }
      return;
    }

    commitDrawnShape(dragStart, { x: cursorWorld.x, y: cursorWorld.y });
    setDragStart(null);
  };

  const handleDoubleClick = () => {
    if (tool === 'polygon' && polyPts.length >= 3) {
      const id = `sk_poly_${Date.now().toString().slice(-5)}`;
      commitSketches([
        ...sketches,
        {
          id,
          kind: 'polygon',
          points: polyPts.map((p) => [round2(p.x), round2(p.y)]),
          label: `多边形 (${polyPts.length}点)`,
        },
      ]);
      setPolyPts([]);
      setSelectedIds([id]);
      setTool('select');
    }
  };

  const patchSelected = (patch: Partial<SketchEntity>) => {
    if (!selectedEntity) return;
    commitSketches(sketches.map((s) => (s.id === selectedEntity.id ? { ...s, ...patch } : s)), false);
  };

  // 删除草图图元：如果它已拉伸成 3D 特征，必须同步删掉那个 feature（否则 3D 留下“幽灵凸台”）
  const deleteSketchEntities = (ids: string[]) => {
    if (ids.length === 0) return;
    const idSet = new Set(ids);
    const linkedFeatureIds = new Set<string>();
    sketches.forEach((s) => {
      if (idSet.has(s.id) && s.linked_feature_id) linkedFeatureIds.add(s.linked_feature_id);
    });
    const nextSketches = sketches.filter((s) => !idSet.has(s.id));
    if (linkedFeatureIds.size === 0) {
      commitSketches(nextSketches);
    } else {
      setUndoStack((prev) => [...prev.slice(-24), sketches]);
      setRedoStack([]);
      onChangePart(
        {
          ...part,
          sketch_entities: mergeVisibleSketches(nextSketches),
          features: part.features.filter((f) => !linkedFeatureIds.has(f.id)),
        },
        `删除草图图元及关联的 ${linkedFeatureIds.size} 个3D特征`,
      );
    }
    setSelectedIds([]);
  };

  const deleteSelected = () => {
    deleteSketchEntities(selectedIds);
  };

  // 生成网格线（10mm 主网格）
  const gridLines = useMemo(() => {
    const step = 10;
    const xs: number[] = [];
    const ys: number[] = [];
    const xStart = Math.floor(viewBox.minX / step) * step;
    const xEnd = Math.ceil((viewBox.minX + viewBox.width) / step) * step;
    const yStart = Math.floor(viewBox.minY / step) * step;
    const yEnd = Math.ceil((viewBox.minY + viewBox.height) / step) * step;
    for (let x = xStart; x <= xEnd && xs.length < 160; x += step) xs.push(x);
    for (let y = yStart; y <= yEnd && ys.length < 160; y += step) ys.push(y);
    return { xs, ys };
  }, [viewBox]);

  const strokeUnit = Math.max(0.22, viewBox.width / 460);
  // 2D 草图的零件外形按 part_shape 画，不能永远画成矩形（圆法兰 / L型 / 抱箍 / 自由异形都要对得上 3D）
  const partOutlineSvgPoints = (() => {
    if (isSidePlane) return '';
    const shape = part.part_shape;
    if (shape === 'freeform') {
      const outlinePts = part.outline_points ?? [];
      if (outlinePts.length >= 3) {
        return outlinePts.map((pt) => `${pt[0]},${toSvgY(pt[1])}`).join(' ');
      }
    }
    if (shape === 'l_shaped') {
      const cx45 = lx * 0.45;
      const cy45 = ly * 0.45;
      return [[0, 0], [0, ly], [lx - cx45, ly], [lx - cx45, ly - cy45], [lx, ly - cy45], [lx, 0]]
        .map((pt) => `${pt[0]},${toSvgY(pt[1])}`)
        .join(' ');
    }
    if (shape === 'clamp_profile') {
      const rad = ly / 2;
      const top = ly - 4;
      const bot = 4;
      const pts: number[][] = [[lx, bot], [lx, top], [rad, top], [rad, ly]];
      for (let k = 1; k < 16; k++) {
        const ang = Math.PI / 2 + (Math.PI * k) / 16;
        pts.push([rad + rad * Math.cos(ang), rad + rad * Math.sin(ang)]);
      }
      pts.push([rad, bot]);
      return pts.map((pt) => `${pt[0]},${toSvgY(pt[1])}`).join(' ');
    }
    return '';
  })();

  const dfmRTooSmall =
    selectedEntity &&
    (selectedEntity.kind === 'rect' || selectedEntity.kind === 'slot') &&
    (selectedEntity.corner_radius ?? 0) > 0 &&
    (selectedEntity.corner_radius ?? 0) < minSteelToolRadius;

  // 计算直角小方框坐标 (90° ⊥ 提示)
  const perpSquarePts = useMemo(() => {
    if (!dragStart || cursorWorld.angleConstraint !== 'perp' || !cursorWorld.perpRefDir) return null;
    const [rx, ry] = cursorWorld.perpRefDir;
    const vx = cursorWorld.x - dragStart.x;
    const vy = cursorWorld.y - dragStart.y;
    const vLen = Math.hypot(vx, vy);
    if (vLen < 2) return null;
    const px = vx / vLen;
    const py = vy / vLen;
    // 方框边长按当前视图缩放
    const sz = strokeUnit * 7.5;
    // 拐角参考朝向选择偏向视图有方向一侧
    const refSign = (cursorWorld.hoveredSegmentMidpoint ? 1 : 1);
    const p1 = { x: dragStart.x + rx * sz * refSign, y: dragStart.y + ry * sz * refSign };
    const p2 = { x: p1.x + px * sz, y: p1.y + py * sz };
    const p3 = { x: dragStart.x + px * sz, y: dragStart.y + py * sz };
    return `${p1.x},${toSvgY(p1.y)} ${p2.x},${toSvgY(p2.y)} ${p3.x},${toSvgY(p3.y)}`;
  }, [dragStart, cursorWorld, strokeUnit, toSvgY]);

  return (
    <div className="absolute inset-0 z-30 flex flex-col bg-[#f2f5fa] select-none">
      {/* 顶部双排紧凑 CAD 工具栏（浅冷灰配色与 3D 视口自然衔接，告别从浅蹦到黑） */}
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
              ] as Array<{ id: SketchTool; label: string; icon: React.ComponentType<{ className?: string }> }>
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
                    setDragStart(null);
                    setPolyPts([]);
                    setArcDraft(null);
                    setCornerPickFirstLineId(null);
                    setDimPick1(null);
                    setDimPick2(null);
                  }}
                  className={`h-6 px-1.5 rounded text-[11px] font-medium inline-flex items-center gap-1 transition-colors whitespace-nowrap ${
                    active
                      ? 'bg-[#2563eb] text-white shadow-sm'
                      : 'text-slate-700 hover:bg-white hover:text-slate-900'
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
                if (v) void applySketchConstraint(v);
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
                disabled={undoStack.length === 0}
                onClick={handleUndo}
                title="撤销草图操作 (Ctrl/Cmd+Z)"
                className="h-6 w-6 rounded bg-white border border-slate-300 hover:bg-slate-100 disabled:opacity-35 text-slate-700 flex items-center justify-center"
              >
                <Undo2 className="w-3 h-3" />
              </button>
              <button
                type="button"
                disabled={redoStack.length === 0}
                onClick={handleRedo}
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
              ] as Array<{ id: SketchOpMode; label: string; icon: React.ComponentType<{ className?: string }>; tip: string }>
            ).map((op) => {
              const Icon = op.icon;
              const isAct = activeOp === op.id;
              return (
                <button
                  key={op.id}
                  type="button"
                  title={op.tip}
                  onClick={() => openOpPanel(op.id)}
                  className={`h-6 px-1.5 rounded inline-flex items-center gap-1 transition-colors whitespace-nowrap ${
                    isAct
                      ? 'bg-[#2563eb] text-white font-medium'
                      : 'bg-white border border-slate-200 hover:bg-slate-100 text-slate-700'
                  }`}
                >
                  <Icon className="w-3 h-3" />
                  <span>{op.label}</span>
                </button>
              );
            })}

            <div className="h-3.5 w-px bg-slate-300 mx-0.5" />

            {/* 草图单角/两线倒圆角 R、倒斜角 C、剪刀修剪 Trim、构造线切换 X、适应画布 */}
            <div className="inline-flex items-center rounded bg-white border border-slate-200 overflow-hidden">
              <button
                type="button"
                title="草图圆角 (F)：单击矩形/多边形单个顶点，或依次单击两条相交直线生成相切圆弧"
                onClick={() => {
                  setTool(tool === 'fillet_2d' ? 'select' : 'fillet_2d');
                  setActiveOp('none');
                  setArcDraft(null);
                  setCornerPickFirstLineId(null);
                  if (tool !== 'fillet_2d') showToast(`草图圆角 R${sketchFilletSize}：点绿色顶点，或依次点两条直线`);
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
                  setTool(tool === 'chamfer_2d' ? 'select' : 'chamfer_2d');
                  setActiveOp('none');
                  setArcDraft(null);
                  setCornerPickFirstLineId(null);
                  if (tool !== 'chamfer_2d') showToast(`草图倒斜角 C${sketchChamferSize}：点绿色顶点，或依次点两条直线`);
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
                setTool(tool === 'trim' ? 'select' : 'trim');
                setActiveOp('none');
                setArcDraft(null);
                setCornerPickFirstLineId(null);
                if (tool !== 'trim') showToast('剪刀修剪 (T)：单击直线多余线段按交点剪断');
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
                commitSketches(sketches.map((s) => (selectedIds.includes(s.id) ? { ...s, construction: !allConst } : s)));
                showToast(!allConst ? '已切换为构造辅助线（虚线，不参与拉伸）' : '已恢复为实线轮廓');
              }}
              title="构造线切换 (X)：选中图元后在「实线轮廓 ↔ 虚线构造辅助线」间切换"
              className="h-6 px-1.5 rounded bg-white border border-slate-200 hover:bg-slate-100 disabled:opacity-35 text-slate-700 inline-flex items-center gap-1 whitespace-nowrap"
            >
              <span>构造线(X)</span>
            </button>

            <button
              type="button"
              onClick={addCrossCenterlines}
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
                  commitSketches([...sketches, ...added]);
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
              onClick={fitViewToPart}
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
                onChange={(e) =>
                  onChangePart({ ...part, edge_fillet: Math.max(0, Number(e.target.value) || 0), corner_fillets: {} })
                }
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
                onChange={(e) => handleChangeEdgeChamfer(Number(e.target.value) || 0)}
                className="w-9 bg-transparent text-right num-mono text-slate-900 focus:outline-none"
              />
            </label>
          </div>
        </div>
      </div>

      {/* 主体：无限缩放 CAD 矢量画板 + 悬浮参数/操作面板 */}
      <div className="relative flex-1 min-h-0 overflow-hidden">
        <svg
          ref={svgRef}
          viewBox={`${viewBox.minX} ${viewBox.minY} ${viewBox.width} ${viewBox.height}`}
          preserveAspectRatio="xMidYMid meet"
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onDoubleClick={handleDoubleClick}
          onContextMenu={(e) => e.preventDefault()}
          className={`w-full h-full select-none ${
            panState
              ? 'cursor-grabbing'
              : spaceDown
                ? 'cursor-grab'
                : tool === 'select'
                  ? 'cursor-default'
                  : tool === 'trim' || tool === 'fillet_2d' || tool === 'chamfer_2d'
                    ? 'cursor-pointer'
                    : 'cursor-crosshair'
          }`}
        >
          {/* 1. 背景 10mm 工程网格 */}
          <g data-bg="1" opacity={0.45}>
            {gridLines.xs.map((x) => (
              <line
                key={`gx_${x}`}
                x1={x}
                y1={viewBox.minY}
                x2={x}
                y2={viewBox.minY + viewBox.height}
                stroke={x === 0 ? '#94a3b8' : '#cbd5e1'}
                strokeWidth={x === 0 ? strokeUnit * 1.1 : strokeUnit * 0.55}
              />
            ))}
            {gridLines.ys.map((y) => (
              <line
                key={`gy_${y}`}
                x1={viewBox.minX}
                y1={y}
                x2={viewBox.minX + viewBox.width}
                y2={y}
                stroke={y === ly ? '#94a3b8' : '#cbd5e1'}
                strokeWidth={y === ly ? strokeUnit * 1.1 : strokeUnit * 0.55}
              />
            ))}
          </g>

          {/* 2. 毛坯轮廓（虚线参考）→ 零件顶面真实外形（按 part_shape 画 圆 / L形 / 抱箍 / 自由异形） */}
          {part.has_stock !== false && !isSidePlane &&
            (part.stock_shape === 'cylindrical' ? (
              <circle
                data-bg="1"
                cx={lx / 2}
                cy={toSvgY(ly / 2)}
                r={(part.stock_diameter ?? Math.max(part.stock_x, part.stock_y)) / 2}
                fill="none"
                stroke="#94a3b8"
                strokeWidth={strokeUnit}
                strokeDasharray={`${strokeUnit * 4} ${strokeUnit * 3}`}
              />
            ) : (
              <rect
                data-bg="1"
                x={-Math.max(0, (part.stock_x - lx) / 2)}
                y={toSvgY(ly + Math.max(0, (part.stock_y - ly) / 2))}
                width={part.stock_x}
                height={part.stock_y}
                fill="none"
                stroke="#94a3b8"
                strokeWidth={strokeUnit}
                strokeDasharray={`${strokeUnit * 4} ${strokeUnit * 3}`}
              />
            ))}

          {part.part_shape === 'circular' && !isSidePlane ? (
            <circle
              data-bg="1"
              cx={lx / 2}
              cy={toSvgY(ly / 2)}
              r={Math.min(lx, ly) / 2}
              fill="#ffffff"
              fillOpacity={part.has_body === false ? 0.55 : 0.9}
              stroke={part.has_body === false ? '#64748b' : '#1e293b'}
              strokeWidth={strokeUnit * (part.has_body === false ? 1.1 : 1.6)}
              strokeDasharray={part.has_body === false ? `${strokeUnit * 5} ${strokeUnit * 3}` : undefined}
            />
          ) : part.part_shape !== 'rectangular' && !isSidePlane && partOutlineSvgPoints ? (
            <polygon
              data-bg="1"
              points={partOutlineSvgPoints}
              fill="#ffffff"
              fillOpacity={part.has_body === false ? 0.55 : 0.9}
              stroke={part.has_body === false ? '#64748b' : '#1e293b'}
              strokeWidth={strokeUnit * (part.has_body === false ? 1.1 : 1.6)}
              strokeDasharray={part.has_body === false ? `${strokeUnit * 5} ${strokeUnit * 3}` : undefined}
              strokeLinejoin="round"
            />
          ) : (
            <rect
              data-bg="1"
              x={0}
              y={0}
              width={lx}
              height={ly}
              rx={Math.min(part.edge_fillet ?? 0, lx * 0.25, ly * 0.25)}
              fill="#ffffff"
              fillOpacity={part.has_body === false ? 0.55 : 0.9}
              stroke={part.has_body === false ? '#64748b' : '#1e293b'}
              strokeWidth={strokeUnit * (part.has_body === false ? 1.1 : 1.6)}
              strokeDasharray={part.has_body === false ? `${strokeUnit * 5} ${strokeUnit * 3}` : undefined}
            />
          )}
          {(part.edge_chamfer ?? 0) > 0.1 && part.part_shape === 'circular' && (
            <circle
              data-bg="1"
              cx={lx / 2}
              cy={toSvgY(ly / 2)}
              r={Math.max(1, Math.min(lx, ly) / 2 - (part.edge_chamfer ?? 0))}
              fill="none"
              stroke="#d97706"
              strokeWidth={strokeUnit * 0.9}
              strokeDasharray={`${strokeUnit * 3} ${strokeUnit * 2}`}
            />
          )}
          {(part.edge_chamfer ?? 0) > 0.1 && (part.part_shape === 'rectangular' || !part.part_shape) && (
            <rect
              data-bg="1"
              x={part.edge_chamfer}
              y={part.edge_chamfer}
              width={Math.max(2, lx - (part.edge_chamfer ?? 0) * 2)}
              height={Math.max(2, ly - (part.edge_chamfer ?? 0) * 2)}
              rx={Math.max(0, (part.edge_fillet ?? 0) - (part.edge_chamfer ?? 0))}
              fill="none"
              stroke="#d97706"
              strokeWidth={strokeUnit * 0.9}
              strokeDasharray={`${strokeUnit * 3} ${strokeUnit * 2}`}
            />
          )}
          {sketchPlane?.boundsX && sketchPlane?.boundsY && (
            <rect
              data-bg="1"
              x={sketchPlane.boundsX[0]}
              y={toSvgY(sketchPlane.boundsY[1])}
              width={Math.max(2, sketchPlane.boundsX[1] - sketchPlane.boundsX[0])}
              height={Math.max(2, sketchPlane.boundsY[1] - sketchPlane.boundsY[0])}
              fill="#06b6d4"
              fillOpacity={0.12}
              stroke="#0891b2"
              strokeWidth={strokeUnit * 1.4}
              strokeDasharray={`${strokeUnit * 4} ${strokeUnit * 2}`}
            />
          )}

          {/* 原点坐标箭头 */}
          <g pointerEvents="none">
            <line x1={0} y1={toSvgY(0)} x2={12} y2={toSvgY(0)} stroke="#dc2626" strokeWidth={strokeUnit * 1.5} />
            <line x1={0} y1={toSvgY(0)} x2={0} y2={toSvgY(12)} stroke="#16a34a" strokeWidth={strokeUnit * 1.5} />
            <text x={lx / 2} y={-strokeUnit * 4} textAnchor="middle" fontSize={strokeUnit * 7} fill="#475569" fontFamily="monospace">
              {part.part_shape === 'circular' && !isSidePlane ? `Ø ${Math.min(lx, ly)} mm` : `${hAxis} = ${lx} mm`}
            </text>
            {part.part_shape !== 'circular' && (
              <text x={-strokeUnit * 5} y={ly / 2} textAnchor="end" fontSize={strokeUnit * 7} fill="#475569" fontFamily="monospace">
                {vAxis} = {ly}
              </text>
            )}
          </g>

          {/* 3. 已有 3D 特征浅色底图参考（按真实形状画：圆孔/圆形凸台/多边形/圆弧槽/真实圆角矩形） */}
          <g pointerEvents="none" opacity={0.45}>
            {part.features.map((f) => {
              if (isSidePlane) return null;
              if (!f.enabled) return null;
              const fill = f.type === 'boss' ? '#fef3c7' : '#e0f2fe';
              const stroke = f.type === 'boss' ? '#b45309' : '#64748b';
              if (f.type === 'hole' && f.diameter) {
                return (
                  <circle
                    key={`ref_${f.id}`}
                    cx={f.x}
                    cy={toSvgY(f.y)}
                    r={f.diameter / 2}
                    fill={fill}
                    stroke={stroke}
                    strokeWidth={strokeUnit * 0.9}
                  />
                );
              }
              if (f.type !== 'pocket' && f.type !== 'slot' && f.type !== 'boss') return null;
              // 六边形/星形/圆弧槽/弯曲槽/旋转槽/贯通槽等：直接画真实 polygon_points，不能拿外接矩形糊弄
              if (f.polygon_points && f.polygon_points.length >= 3) {
                return (
                  <polygon
                    key={`ref_${f.id}`}
                    points={f.polygon_points.map((p) => `${p[0]},${toSvgY(p[1])}`).join(' ')}
                    fill={fill}
                    stroke={stroke}
                    strokeWidth={strokeUnit * 0.9}
                    strokeLinejoin="round"
                  />
                );
              }
              // 圆形凸台（boss_shape='circle'，没有 length/width 也能画）
              if (f.type === 'boss' && f.boss_shape === 'circle') {
                const br = (f.diameter ?? f.width ?? f.length ?? 0) / 2;
                if (br > 0) {
                  return (
                    <circle
                      key={`ref_${f.id}`}
                      cx={f.x}
                      cy={toSvgY(f.y)}
                      r={br}
                      fill={fill}
                      stroke={stroke}
                      strokeWidth={strokeUnit * 0.9}
                    />
                  );
                }
              }
              if (f.length && f.width) {
                return (
                  <rect
                    key={`ref_${f.id}`}
                    x={f.x - f.length / 2}
                    y={toSvgY(f.y + f.width / 2)}
                    width={f.length}
                    height={f.width}
                    rx={f.corner_radius}
                    fill={fill}
                    stroke={stroke}
                    strokeWidth={strokeUnit * 0.9}
                  />
                );
              }
              return null;
            })}
          </g>

          {/* 4. 用户 2D 草图图元 */}
          {sketches.map((s) => {
            const isSel = selectedIds.includes(s.id);
            const isMirrorSrc = activeOp === 'mirror' && mirrorSourceIds.includes(s.id);
            const isMirrorAxis = activeOp === 'mirror' && mirrorAxisId === s.id;
            const highlight = isSel || isMirrorSrc;

            const onEntDown = (ev: React.PointerEvent) => {
              if (tool !== 'select') return;
              ev.stopPropagation();
              if (activeOp === 'mirror') {
                toggleSelectEntity(s.id, true);
                return;
              }
              const isMulti = ev.shiftKey || ev.metaKey || ev.ctrlKey || multiSelectMode;
              toggleSelectEntity(s.id, isMulti);
              if (!isMulti && activeOp === 'none') {
                const wPt = runSmartSnap(clientToWorldRaw(ev.clientX, ev.clientY));
                setDraggingEntityId(s.id);
                setDragEntityOrigin({ startWorld: wPt, orig: s, pushedUndo: false });
              }
            };

            if ((s.kind === 'centerline' || s.kind === 'line') && s.x1 != null && s.y1 != null && s.x2 != null && s.y2 != null) {
              const isCl = s.kind === 'centerline' || Boolean(s.construction);
              const len = Math.hypot(s.x2 - s.x1, s.y2 - s.y1);
              const mx = (s.x1 + s.x2) / 2;
              const my = (s.y1 + s.y2) / 2;
              return (
                <g key={s.id} data-sketch-id={s.id} onPointerDown={onEntDown} className="cursor-pointer">
                  <line
                    x1={s.x1}
                    y1={toSvgY(s.y1)}
                    x2={s.x2}
                    y2={toSvgY(s.y2)}
                    stroke="transparent"
                    strokeWidth={strokeUnit * 9}
                  />
                  <line
                    x1={s.x1}
                    y1={toSvgY(s.y1)}
                    x2={s.x2}
                    y2={toSvgY(s.y2)}
                    stroke={isMirrorAxis ? '#ea580c' : highlight ? '#2563eb' : isCl ? '#d97706' : '#0f4c81'}
                    strokeWidth={strokeUnit * (isMirrorAxis ? 2.4 : highlight ? 2.0 : isCl ? 1.2 : 1.6)}
                    strokeDasharray={isCl ? `${strokeUnit * 8} ${strokeUnit * 3} ${strokeUnit * 1.5} ${strokeUnit * 3}` : undefined}
                  />
                  {/* 端点与中点微弱标记 */}
                  <circle cx={s.x1} cy={toSvgY(s.y1)} r={strokeUnit * 1.4} fill={isCl ? '#d97706' : '#1d4ed8'} />
                  <circle cx={s.x2} cy={toSvgY(s.y2)} r={strokeUnit * 1.4} fill={isCl ? '#d97706' : '#1d4ed8'} />
                  <circle cx={mx} cy={toSvgY(my)} r={strokeUnit * 1.2} fill="#06b6d4" opacity={0.7} />
                  {!isCl && (
                    <text
                      x={mx}
                      y={toSvgY(my) - strokeUnit * 3}
                      textAnchor="middle"
                      fontSize={strokeUnit * 5.8}
                      fill={highlight ? '#1d4ed8' : '#334155'}
                      fontFamily="monospace"
                    >
                      L={round1(len)}
                    </text>
                  )}
                </g>
              );
            }

            if (s.kind === 'circle' && s.cx != null && s.cy != null && s.diameter) {
              const isConst = Boolean(s.construction);
              return (
                <g key={s.id} data-sketch-id={s.id} onPointerDown={onEntDown} className="cursor-pointer">
                  <circle
                    cx={s.cx}
                    cy={toSvgY(s.cy)}
                    r={s.diameter / 2}
                    fill={isConst ? 'none' : highlight ? '#3b82f6' : s.linked_feature_id ? '#10b981' : '#2563eb'}
                    fillOpacity={isConst ? 0 : highlight ? 0.22 : 0.08}
                    stroke={isConst ? '#d97706' : highlight ? '#1d4ed8' : s.linked_feature_id ? '#059669' : '#2563eb'}
                    strokeWidth={strokeUnit * (highlight ? 2.1 : 1.4)}
                    strokeDasharray={isConst ? `${strokeUnit * 5} ${strokeUnit * 3}` : undefined}
                  />
                  <circle cx={s.cx} cy={toSvgY(s.cy)} r={strokeUnit * 1.8} fill="#2563eb" />
                  <text
                    x={s.cx}
                    y={toSvgY(s.cy) - s.diameter / 2 - strokeUnit * 2.5}
                    textAnchor="middle"
                    fontSize={strokeUnit * 6.2}
                    fill={highlight ? '#1d4ed8' : '#334155'}
                    fontFamily="monospace"
                  >
                    Ø{round1(s.diameter)}
                  </text>
                </g>
              );
            }

            if ((s.kind === 'rect' || s.kind === 'slot') && s.cx != null && s.cy != null && s.width && s.height) {
              const rx = s.kind === 'slot' ? Math.min(s.width, s.height) / 2 : (s.corner_radius ?? 0);
              const isConst = Boolean(s.construction);
              return (
                <g key={s.id} data-sketch-id={s.id} onPointerDown={onEntDown} className="cursor-pointer">
                  <rect
                    x={s.cx - s.width / 2}
                    y={toSvgY(s.cy + s.height / 2)}
                    width={s.width}
                    height={s.height}
                    rx={rx}
                    fill={isConst ? 'none' : highlight ? '#3b82f6' : s.linked_feature_id ? '#10b981' : '#2563eb'}
                    fillOpacity={isConst ? 0 : highlight ? 0.2 : 0.08}
                    stroke={isConst ? '#d97706' : highlight ? '#1d4ed8' : s.linked_feature_id ? '#059669' : '#2563eb'}
                    strokeWidth={strokeUnit * (highlight ? 2.1 : 1.4)}
                    strokeDasharray={isConst ? `${strokeUnit * 5} ${strokeUnit * 3}` : undefined}
                  />
                  <circle cx={s.cx} cy={toSvgY(s.cy)} r={strokeUnit * 1.6} fill="#2563eb" />
                  <text
                    x={s.cx}
                    y={toSvgY(s.cy + s.height / 2) - strokeUnit * 2.5}
                    textAnchor="middle"
                    fontSize={strokeUnit * 6.0}
                    fill={highlight ? '#1d4ed8' : '#334155'}
                    fontFamily="monospace"
                  >
                    {round1(s.width)}×{round1(s.height)}
                    {s.kind === 'rect' && (s.corner_radius ?? 0) > 0 ? ` R${round1(s.corner_radius!)}` : ''}
                  </text>
                </g>
              );
            }

            if (s.kind === 'arc' && s.x1 != null && s.y1 != null && s.x2 != null && s.y2 != null) {
              const pathD = arcEntityToSvgPath(s, toSvgY);
              if (!pathD) return null;
              const isConst = Boolean(s.construction);
              const mx = s.mid_x ?? (s.x1 + s.x2) / 2;
              const my = s.mid_y ?? (s.y1 + s.y2) / 2;
              const info = computeArcFrom3Points({ x: s.x1, y: s.y1 }, { x: s.x2, y: s.y2 }, { x: mx, y: my });
              return (
                <g key={s.id} data-sketch-id={s.id} onPointerDown={onEntDown} className="cursor-pointer">
                  <path d={pathD} fill="none" stroke="transparent" strokeWidth={strokeUnit * 10} />
                  <path
                    d={pathD}
                    fill="none"
                    stroke={highlight ? '#2563eb' : isConst ? '#d97706' : '#0284c7'}
                    strokeWidth={strokeUnit * (highlight ? 2.2 : isConst ? 1.3 : 1.7)}
                    strokeDasharray={isConst ? `${strokeUnit * 5} ${strokeUnit * 3}` : undefined}
                  />
                  <circle cx={s.x1} cy={toSvgY(s.y1)} r={strokeUnit * 1.4} fill="#0284c7" />
                  <circle cx={s.x2} cy={toSvgY(s.y2)} r={strokeUnit * 1.4} fill="#0284c7" />
                  {info && (
                    <text
                      x={mx}
                      y={toSvgY(my) - strokeUnit * 3}
                      textAnchor="middle"
                      fontSize={strokeUnit * 5.8}
                      fill={highlight ? '#1d4ed8' : '#0369a1'}
                      fontFamily="monospace"
                    >
                      R{round1(info.radius)}
                    </text>
                  )}
                </g>
              );
            }

            if (s.kind === 'polygon' && s.points && s.points.length >= 3) {
              const ptsStr = s.points.map(([px, py]) => `${px},${toSvgY(py)}`).join(' ');
              const isConst = Boolean(s.construction);
              return (
                <g key={s.id} data-sketch-id={s.id} onPointerDown={onEntDown} className="cursor-pointer">
                  <polygon
                    points={ptsStr}
                    fill={isConst ? 'none' : highlight ? '#3b82f6' : s.linked_feature_id ? '#10b981' : '#7c3aed'}
                    fillOpacity={isConst ? 0 : highlight ? 0.22 : 0.09}
                    stroke={isConst ? '#d97706' : highlight ? '#1d4ed8' : s.linked_feature_id ? '#059669' : '#6d28d9'}
                    strokeWidth={strokeUnit * (highlight ? 2.1 : 1.4)}
                    strokeDasharray={isConst ? `${strokeUnit * 5} ${strokeUnit * 3}` : undefined}
                  />
                </g>
              );
            }
            return null;
          })}

          {/* 4a. 三点圆弧绘制实时预览（第 1 点后显示弦线，第 2 点后实时预览平滑圆弧与 R 半径） */}
          {tool === 'arc' && arcDraft && (
            <g pointerEvents="none">
              <circle cx={arcDraft.p1.x} cy={toSvgY(arcDraft.p1.y)} r={strokeUnit * 2.2} fill="#0284c7" />
              {!arcDraft.p2 ? (
                <line
                  x1={arcDraft.p1.x}
                  y1={toSvgY(arcDraft.p1.y)}
                  x2={cursorWorld.x}
                  y2={toSvgY(cursorWorld.y)}
                  stroke="#0284c7"
                  strokeWidth={strokeUnit * 1.4}
                  strokeDasharray={`${strokeUnit * 4} ${strokeUnit * 3}`}
                />
              ) : (
                <>
                  <circle cx={arcDraft.p2.x} cy={toSvgY(arcDraft.p2.y)} r={strokeUnit * 2.2} fill="#0284c7" />
                  <path
                    d={arc3PointsToSvgPath(arcDraft.p1, arcDraft.p2, cursorWorld, toSvgY)}
                    fill="none"
                    stroke="#2563eb"
                    strokeWidth={strokeUnit * 2.0}
                    strokeDasharray={`${strokeUnit * 5} ${strokeUnit * 2.5}`}
                  />
                  {(() => {
                    const info = computeArcFrom3Points(arcDraft.p1, arcDraft.p2, cursorWorld);
                    if (!info) return null;
                    return (
                      <text
                        x={cursorWorld.x}
                        y={toSvgY(cursorWorld.y) - strokeUnit * 4}
                        textAnchor="middle"
                        fontSize={strokeUnit * 6.5}
                        fill="#1d4ed8"
                        fontWeight="bold"
                        fontFamily="monospace"
                      >
                        R{round1(info.radius)} ({info.sweepDeg}°)
                      </text>
                    );
                  })()}
                </>
              )}
            </g>
          )}

          {/* 4a2. 草图倒圆角 / 倒斜角模式下，高亮所有矩形与多边形可单角倒圆/倒斜的绿色顶点热区 */}
          {(tool === 'fillet_2d' || tool === 'chamfer_2d') && (
            <g pointerEvents="none">
              {sketches.map((s) => {
                const pts =
                  s.kind === 'polygon' && s.points && s.points.length >= 3
                    ? s.points
                    : s.kind === 'rect' && s.cx != null && s.cy != null && s.width && s.height
                      ? rectToPolygonPoints(s.cx, s.cy, s.width, s.height)
                      : null;
                if (!pts) return null;
                return pts.map(([vx, vy], idx) => (
                  <circle
                    key={`vhot_${s.id}_${idx}`}
                    cx={vx}
                    cy={toSvgY(vy)}
                    r={strokeUnit * 3.1}
                    fill={tool === 'fillet_2d' ? '#10b981' : '#f59e0b'}
                    fillOpacity={0.28}
                    stroke={tool === 'fillet_2d' ? '#059669' : '#d97706'}
                    strokeWidth={strokeUnit * 1.2}
                  />
                ));
              })}
            </g>
          )}

          {/* 4b. 镜像对称轴（含默认中心虚线高亮）+ 圆形阵列分度圆 + 翠绿虚线 Ghost Preview */}
          {activeOp === 'mirror' && (
            <line
              x1={resolvedMirrorAxis.x1}
              y1={toSvgY(resolvedMirrorAxis.y1)}
              x2={resolvedMirrorAxis.x2}
              y2={toSvgY(resolvedMirrorAxis.y2)}
              stroke="#ea580c"
              strokeWidth={strokeUnit * 2.2}
              strokeDasharray={`${strokeUnit * 7} ${strokeUnit * 3}`}
              pointerEvents="none"
            />
          )}
          {activeOp === 'circular_pattern' && selectedEntities[0]?.cx != null && selectedEntities[0]?.cy != null && (
            <circle
              cx={circPatOpts.cx}
              cy={toSvgY(circPatOpts.cy)}
              r={Math.hypot(selectedEntities[0].cx - circPatOpts.cx, selectedEntities[0].cy - circPatOpts.cy)}
              fill="none"
              stroke="#0891b2"
              strokeWidth={strokeUnit * 1.1}
              strokeDasharray={`${strokeUnit * 4} ${strokeUnit * 3}`}
              pointerEvents="none"
            />
          )}
          {opPreviewEntities.length > 0 && (
            <g pointerEvents="none" opacity={0.85}>
              {opPreviewEntities.map((pe) => {
                const dash = `${strokeUnit * 4} ${strokeUnit * 2.5}`;
                if ((pe.kind === 'line' || pe.kind === 'centerline') && pe.x1 != null && pe.y1 != null && pe.x2 != null && pe.y2 != null) {
                  return <line key={pe.id} x1={pe.x1} y1={toSvgY(pe.y1)} x2={pe.x2} y2={toSvgY(pe.y2)} stroke="#10b981" strokeWidth={strokeUnit * 1.8} strokeDasharray={dash} />;
                }
                if (pe.kind === 'circle' && pe.cx != null && pe.cy != null && pe.diameter) {
                  return <circle key={pe.id} cx={pe.cx} cy={toSvgY(pe.cy)} r={pe.diameter / 2} fill="#10b981" fillOpacity={0.14} stroke="#059669" strokeWidth={strokeUnit * 1.6} strokeDasharray={dash} />;
                }
                if ((pe.kind === 'rect' || pe.kind === 'slot') && pe.cx != null && pe.cy != null && pe.width && pe.height) {
                  return (
                    <rect
                      key={pe.id}
                      x={pe.cx - pe.width / 2}
                      y={toSvgY(pe.cy + pe.height / 2)}
                      width={pe.width}
                      height={pe.height}
                      rx={pe.kind === 'slot' ? Math.min(pe.width, pe.height) / 2 : (pe.corner_radius ?? 0)}
                      fill="#10b981"
                      fillOpacity={0.12}
                      stroke="#059669"
                      strokeWidth={strokeUnit * 1.6}
                      strokeDasharray={dash}
                    />
                  );
                }
                if (pe.kind === 'polygon' && pe.points && pe.points.length >= 3) {
                  return <polygon key={pe.id} points={pe.points.map(([px, py]) => `${px},${toSvgY(py)}`).join(' ')} fill="#10b981" fillOpacity={0.12} stroke="#059669" strokeWidth={strokeUnit * 1.6} strokeDasharray={dash} />;
                }
                return null;
              })}
            </g>
          )}

          {/* 5. 对齐导引虚线 & 正在绘制中的实时橡皮筋 + 长度/角度/直角符号 */}
          {cursorWorld.guides.map((g, gi) => (
            <line
              key={`gd_${gi}`}
              x1={g.x1}
              y1={toSvgY(g.y1)}
              x2={g.x2}
              y2={toSvgY(g.y2)}
              stroke={g.kind === 'perp' ? '#10b981' : '#06b6d4'}
              strokeWidth={strokeUnit * 1.0}
              strokeDasharray={`${strokeUnit * 3.5} ${strokeUnit * 2.5}`}
              pointerEvents="none"
            />
          ))}

          {dragStart && (tool === 'line' || tool === 'centerline') && (
            <g pointerEvents="none">
              <line
                x1={dragStart.x}
                y1={toSvgY(dragStart.y)}
                x2={cursorWorld.x}
                y2={toSvgY(cursorWorld.y)}
                stroke={
                  cursorWorld.angleConstraint === 'perp'
                    ? '#10b981'
                    : cursorWorld.angleConstraint === 'H' || cursorWorld.angleConstraint === 'V'
                      ? '#0284c7'
                      : tool === 'centerline'
                        ? '#d97706'
                        : '#2563eb'
                }
                strokeWidth={strokeUnit * 1.8}
                strokeDasharray={tool === 'centerline' ? `${strokeUnit * 6} ${strokeUnit * 3}` : undefined}
              />
              {/* 90° 直角小方框 */}
              {perpSquarePts && (
                <polyline points={perpSquarePts} fill="none" stroke="#10b981" strokeWidth={strokeUnit * 1.5} />
              )}
              {/* 水平 H / 竖直 V / 直角 ⊥ 徽标与实时长度角度 */}
              {(() => {
                const mx = (dragStart.x + cursorWorld.x) / 2;
                const my = toSvgY((dragStart.y + cursorWorld.y) / 2);
                const len = Math.hypot(cursorWorld.x - dragStart.x, cursorWorld.y - dragStart.y);
                const ang = round1((Math.atan2(cursorWorld.y - dragStart.y, cursorWorld.x - dragStart.x) * 180) / Math.PI);
                const tag =
                  cursorWorld.angleConstraint === 'perp'
                    ? ' ⊥90°'
                    : cursorWorld.angleConstraint === 'H'
                      ? ' H水平'
                      : cursorWorld.angleConstraint === 'V'
                        ? ' V竖直'
                        : ` ∠${ang}°`;
                return len > 1 ? (
                  <text
                    x={mx}
                    y={my - strokeUnit * 4}
                    textAnchor="middle"
                    fontSize={strokeUnit * 6.8}
                    fontWeight="bold"
                    fontFamily="monospace"
                    fill={cursorWorld.angleConstraint === 'perp' ? '#047857' : '#1d4ed8'}
                  >
                    L={round1(len)}mm{tag}
                  </text>
                ) : null;
              })()}
            </g>
          )}

          {dragStart && (tool === 'rect' || tool === 'slot') && (
            <g pointerEvents="none">
              <rect
                x={Math.min(dragStart.x, cursorWorld.x)}
                y={toSvgY(Math.max(dragStart.y, cursorWorld.y))}
                width={Math.abs(cursorWorld.x - dragStart.x)}
                height={Math.abs(cursorWorld.y - dragStart.y)}
                rx={tool === 'slot' ? Math.min(Math.abs(cursorWorld.x - dragStart.x), Math.abs(cursorWorld.y - dragStart.y)) / 2 : 0}
                fill="#2563eb"
                fillOpacity={0.12}
                stroke="#2563eb"
                strokeWidth={strokeUnit * 1.5}
                strokeDasharray={`${strokeUnit * 3} ${strokeUnit * 2}`}
              />
              <text
                x={(dragStart.x + cursorWorld.x) / 2}
                y={toSvgY(Math.max(dragStart.y, cursorWorld.y)) - strokeUnit * 3}
                textAnchor="middle"
                fontSize={strokeUnit * 7}
                fill="#1d4ed8"
                fontFamily="monospace"
                fontWeight="bold"
              >
                {round1(Math.abs(cursorWorld.x - dragStart.x))} × {round1(Math.abs(cursorWorld.y - dragStart.y))} mm
              </text>
            </g>
          )}

          {dragStart && (tool === 'circle' || tool === 'reg_poly') && (
            <g pointerEvents="none">
              {(() => {
                const rad = Math.hypot(cursorWorld.x - dragStart.x, cursorWorld.y - dragStart.y);
                const rotDeg = (Math.atan2(cursorWorld.y - dragStart.y, cursorWorld.x - dragStart.x) * 180) / Math.PI;
                const previewPoly =
                  tool === 'reg_poly' && rad >= 1
                    ? createRegularPolygonEntity(dragStart.x, dragStart.y, rad, regPolySides, rotDeg, 'pv')
                    : null;
                return (
                  <>
                    <circle
                      cx={dragStart.x}
                      cy={toSvgY(dragStart.y)}
                      r={rad}
                      fill="#2563eb"
                      fillOpacity={tool === 'circle' ? 0.12 : 0.04}
                      stroke="#2563eb"
                      strokeWidth={strokeUnit * 1.4}
                      strokeDasharray={tool === 'reg_poly' ? `${strokeUnit * 3} ${strokeUnit * 2}` : undefined}
                    />
                    {previewPoly?.points && (
                      <polygon
                        points={previewPoly.points.map(([px, py]) => `${px},${toSvgY(py)}`).join(' ')}
                        fill="#7c3aed"
                        fillOpacity={0.14}
                        stroke="#6d28d9"
                        strokeWidth={strokeUnit * 1.6}
                      />
                    )}
                    <text
                      x={dragStart.x}
                      y={toSvgY(dragStart.y) - rad - strokeUnit * 3}
                      textAnchor="middle"
                      fontSize={strokeUnit * 7}
                      fill="#1d4ed8"
                      fontFamily="monospace"
                      fontWeight="bold"
                    >
                      {tool === 'circle' ? `Ø${round1(rad * 2)} mm` : `正${regPolySides}边形 R${round1(rad)}`}
                    </text>
                  </>
                );
              })()}
            </g>
          )}

          {tool === 'polygon' && polyPts.length > 0 && (
            <g pointerEvents="none">
              <polyline
                points={[...polyPts, { x: cursorWorld.x, y: cursorWorld.y }]
                  .map((p) => `${p.x},${toSvgY(p.y)}`)
                  .join(' ')}
                fill="none"
                stroke="#7c3aed"
                strokeWidth={strokeUnit * 1.5}
              />
              {polyPts.map((p, i) => (
                <circle
                  key={i}
                  cx={p.x}
                  cy={toSvgY(p.y)}
                  r={strokeUnit * (i === 0 ? 3.2 : 2.0)}
                  fill={i === 0 ? '#10b981' : '#7c3aed'}
                />
              ))}
            </g>
          )}

          {/* 6. 悬停线段中点 △ 提示 + 智能捕捉几何符号（△中点 / □端点 / ◎圆心 / ×交点） */}
          {cursorWorld.hoveredSegmentMidpoint && (
            <g pointerEvents="none">
              {(() => {
                const mp = cursorWorld.hoveredSegmentMidpoint;
                const sy = toSvgY(mp.y);
                const r = strokeUnit * 3.8;
                return (
                  <polygon
                    points={`${mp.x},${sy - r} ${mp.x - r * 0.9},${sy + r * 0.75} ${mp.x + r * 0.9},${sy + r * 0.75}`}
                    fill="none"
                    stroke="#06b6d4"
                    strokeWidth={strokeUnit * 1.5}
                  />
                );
              })()}
            </g>
          )}

          <g pointerEvents="none">
            {cursorWorld.snapKind === 'midpoint' ? (
              <polygon
                points={`${cursorWorld.x},${toSvgY(cursorWorld.y) - strokeUnit * 4.2} ${cursorWorld.x - strokeUnit * 3.8},${toSvgY(cursorWorld.y) + strokeUnit * 3.2} ${cursorWorld.x + strokeUnit * 3.8},${toSvgY(cursorWorld.y) + strokeUnit * 3.2}`}
                fill="#06b6d4"
                fillOpacity={0.25}
                stroke="#0891b2"
                strokeWidth={strokeUnit * 1.6}
              />
            ) : cursorWorld.snapKind === 'endpoint' ? (
              <rect
                x={cursorWorld.x - strokeUnit * 3}
                y={toSvgY(cursorWorld.y) - strokeUnit * 3}
                width={strokeUnit * 6}
                height={strokeUnit * 6}
                fill="#2563eb"
                fillOpacity={0.2}
                stroke="#1d4ed8"
                strokeWidth={strokeUnit * 1.5}
              />
            ) : cursorWorld.snapKind === 'intersection' ? (
              <g stroke="#d97706" strokeWidth={strokeUnit * 1.6}>
                <line x1={cursorWorld.x - strokeUnit * 3.5} y1={toSvgY(cursorWorld.y) - strokeUnit * 3.5} x2={cursorWorld.x + strokeUnit * 3.5} y2={toSvgY(cursorWorld.y) + strokeUnit * 3.5} />
                <line x1={cursorWorld.x + strokeUnit * 3.5} y1={toSvgY(cursorWorld.y) - strokeUnit * 3.5} x2={cursorWorld.x - strokeUnit * 3.5} y2={toSvgY(cursorWorld.y) + strokeUnit * 3.5} />
              </g>
            ) : (
              <circle
                cx={cursorWorld.x}
                cy={toSvgY(cursorWorld.y)}
                r={strokeUnit * (cursorWorld.label ? 3.5 : 2.0)}
                fill="none"
                stroke={cursorWorld.label ? '#10b981' : '#64748b'}
                strokeWidth={strokeUnit * 1.4}
              />
            )}
          </g>

          {/* 智能尺寸标注层：高亮可拾取边/点 + 实时拉出引出线预览 + 已放置可点击修改的工程尺寸线 */}
          <g>
            {/* 悬停或已选中的基准边/点高亮 */}
            {[dimHoverRef, dimPick1, dimPick2].filter(Boolean).map((ref, idx) => {
              const r = ref as DimRef;
              const isPicked = idx > 0;
              const col = isPicked ? '#2563eb' : '#0891b2';
              if (r.kind === 'point') {
                return (
                  <circle
                    key={`dh_${idx}_${r.id}`}
                    cx={r.p1.x}
                    cy={toSvgY(r.p1.y)}
                    r={strokeUnit * 4.5}
                    fill={col}
                    fillOpacity={0.28}
                    stroke={col}
                    strokeWidth={strokeUnit * 1.8}
                    className="pointer-events-none"
                  />
                );
              }
              if (r.kind === 'circle' && r.radius != null) {
                return (
                  <circle
                    key={`dh_${idx}_${r.id}`}
                    cx={r.p1.x}
                    cy={toSvgY(r.p1.y)}
                    r={r.radius}
                    fill="none"
                    stroke={col}
                    strokeWidth={strokeUnit * 2.4}
                    className="pointer-events-none"
                  />
                );
              }
              if (r.kind === 'edge' && r.p2) {
                return (
                  <line
                    key={`dh_${idx}_${r.id}`}
                    x1={r.p1.x}
                    y1={toSvgY(r.p1.y)}
                    x2={r.p2.x}
                    y2={toSvgY(r.p2.y)}
                    stroke={col}
                    strokeWidth={strokeUnit * 2.8}
                    strokeLinecap="round"
                    className="pointer-events-none"
                  />
                );
              }
              return null;
            })}

            {/* 正在拉出的实时尺寸预览 + 所有已放置的尺寸标注 */}
            {[
              ...dimensions
                .filter((d) => !d.sketch_plane_id || d.sketch_plane_id === activeSketchPlaneId)
                .map((d) => ({ item: d, isDraft: false })),
              ...(tool === 'dimension' && dimPick1
                ? [
                    {
                      item: {
                        id: '__dim_draft__',
                        ref1: dimPick1,
                        ref2: dimPick2 ?? (dimHoverRef && dimHoverRef.id !== dimPick1.id ? dimHoverRef : null),
                        offsetPt: { x: cursorWorld.x, y: cursorWorld.y },
                      } as SketchDimensionItem,
                      isDraft: true,
                    },
                  ]
                : []),
            ].map(({ item, isDraft }) => {
              const vis = computeDimensionVisual(item, part, sketches, strokeUnit);
              if (!vis) return null;
              const isEditing = editingDimId === item.id;
              const col = isEditing ? '#ea580c' : isDraft ? '#0284c7' : '#1d4ed8';
              const dx = vis.d2.x - vis.d1.x;
              const dy = toSvgY(vis.d2.y) - toSvgY(vis.d1.y);
              const dLen = Math.hypot(dx, dy);
              const ux = dLen > 1e-4 ? dx / dLen : 1;
              const uy = dLen > 1e-4 ? dy / dLen : 0;
              const arrL = strokeUnit * 5.2;
              const arrW = strokeUnit * 2.1;
              const d1y = toSvgY(vis.d1.y);
              const d2y = toSvgY(vis.d2.y);
              const a1Pts = `${vis.d1.x},${d1y} ${vis.d1.x + ux * arrL - uy * arrW},${d1y + uy * arrL + ux * arrW} ${vis.d1.x + ux * arrL + uy * arrW},${d1y + uy * arrL - ux * arrW}`;
              const a2Pts = `${vis.d2.x},${d2y} ${vis.d2.x - ux * arrL - uy * arrW},${d2y - uy * arrL + ux * arrW} ${vis.d2.x - ux * arrL + uy * arrW},${d2y - uy * arrL - ux * arrW}`;
              const txt = `${vis.prefix}${vis.value.toFixed(1)} mm`;
              const pillW = Math.max(strokeUnit * 32, txt.length * strokeUnit * 4.5);
              const pillH = strokeUnit * 11.5;
              const lxSvg = vis.labelPt.x;
              const lySvg = toSvgY(vis.labelPt.y);

              return (
                <g key={item.id} className={isDraft ? 'pointer-events-none opacity-85' : ''}>
                  {/* 两条延伸引出线 */}
                  <line
                    x1={vis.ext1Start.x}
                    y1={toSvgY(vis.ext1Start.y)}
                    x2={vis.ext1End.x}
                    y2={toSvgY(vis.ext1End.y)}
                    stroke={col}
                    strokeWidth={strokeUnit * 1.0}
                    strokeDasharray={isDraft ? `${strokeUnit * 3} ${strokeUnit * 2}` : undefined}
                  />
                  <line
                    x1={vis.ext2Start.x}
                    y1={toSvgY(vis.ext2Start.y)}
                    x2={vis.ext2End.x}
                    y2={toSvgY(vis.ext2End.y)}
                    stroke={col}
                    strokeWidth={strokeUnit * 1.0}
                    strokeDasharray={isDraft ? `${strokeUnit * 3} ${strokeUnit * 2}` : undefined}
                  />
                  {/* 尺寸主线 + 双端箭头 */}
                  <line
                    x1={vis.d1.x}
                    y1={d1y}
                    x2={vis.d2.x}
                    y2={d2y}
                    stroke={col}
                    strokeWidth={strokeUnit * 1.3}
                  />
                  {dLen > arrL * 1.6 && (
                    <>
                      <polygon points={a1Pts} fill={col} />
                      <polygon points={a2Pts} fill={col} />
                    </>
                  )}
                  {/* 可点击修改数值的尺寸标签 */}
                  <g
                    onPointerDown={(ev) => {
                      if (isDraft) return;
                      ev.stopPropagation();
                      setEditingDimId(item.id);
                      setEditingDimDraft(String(vis.value));
                    }}
                    className={isDraft ? '' : 'cursor-pointer'}
                  >
                    <rect
                      x={lxSvg - pillW / 2}
                      y={lySvg - pillH / 2}
                      width={pillW}
                      height={pillH}
                      rx={strokeUnit * 2.5}
                      fill={isEditing ? '#fff7ed' : '#ffffff'}
                      stroke={col}
                      strokeWidth={strokeUnit * (isEditing ? 1.8 : 1.1)}
                    />
                    <text
                      x={lxSvg}
                      y={lySvg + strokeUnit * 2.4}
                      textAnchor="middle"
                      fontSize={strokeUnit * 6.8}
                      fontWeight={600}
                      fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                      fill={col}
                    >
                      {txt}
                    </text>
                  </g>
                </g>
              );
            })}
          </g>
        </svg>

        {/* 尺寸数值内联编辑浮窗（修改后实时同步草图 + 3D 模型 + CAM 刀路） */}
        {editingDimId && (() => {
          const curDim = dimensions.find((d) => d.id === editingDimId);
          const curVis = curDim ? computeDimensionVisual(curDim, part, sketches, strokeUnit) : null;
          if (!curDim || !curVis) return null;
          return (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                handleApplyDimensionEdit(curDim.id, editingDimDraft);
              }}
              className="absolute top-12 left-1/2 -translate-x-1/2 z-40 w-max max-w-[calc(100%-24px)] flex items-center gap-2 px-3 py-2 rounded-lg bg-[#181b20] text-white border border-blue-500/60 shadow-2xl text-xs"
            >
              <Ruler className="w-3.5 h-3.5 text-sky-400 shrink-0" />
              <span className="text-[11px] text-slate-300 max-w-[180px] min-w-0 truncate">{curVis.title}</span>
              <input
                type="number"
                step="0.1"
                min="0.5"
                autoFocus
                value={editingDimDraft}
                onChange={(e) => setEditingDimDraft(e.target.value)}
                onFocus={(e) => e.target.select()}
                className="w-24 shrink-0 h-7 px-2 rounded bg-white text-slate-900 num-mono font-semibold text-xs focus:outline-none focus:ring-2 focus:ring-blue-400"
              />
              <span className="text-[11px] text-slate-400 shrink-0 whitespace-nowrap">mm</span>
              <button
                type="submit"
                className="h-7 px-2.5 shrink-0 whitespace-nowrap rounded bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-medium"
              >
                确定同步
              </button>
              <button
                type="button"
                onClick={() => {
                  setDimensions((prev) => prev.filter((d) => d.id !== curDim.id));
                  setEditingDimId(null);
                }}
                className="h-7 px-2 shrink-0 whitespace-nowrap rounded bg-red-500/20 hover:bg-red-500/35 text-red-200 text-[11px]"
                title="移除这条尺寸标注"
              >
                删标注
              </button>
              <button
                type="button"
                onClick={() => setEditingDimId(null)}
                className="h-7 px-2 shrink-0 whitespace-nowrap rounded hover:bg-slate-700 text-slate-300 text-[11px]"
              >
                取消
              </button>
            </form>
          );
        })()}

        {/* 左上角实时坐标 + 捕捉/角度/垂直约束 HUD */}
        <div className="absolute top-2.5 left-2.5 bg-white/95 border border-slate-300 rounded px-2.5 py-1 shadow-sm text-[11px] num-mono text-slate-700 flex flex-wrap items-center gap-2 pointer-events-none max-w-[calc(100%-290px)]">
          <span>X {cursorWorld.x.toFixed(1)}</span>
          <span>Y {cursorWorld.y.toFixed(1)}</span>
          {cursorWorld.lengthMm != null && (
            <span className="text-blue-700 font-semibold">
              L {cursorWorld.lengthMm.toFixed(1)}mm · ∠{cursorWorld.angleDeg?.toFixed(1)}°
            </span>
          )}
          {cursorWorld.angleConstraint === 'perp' && (
            <span className="px-1.5 py-0.5 rounded bg-emerald-100 border border-emerald-300 text-emerald-800 font-sans text-[11px] font-semibold">
              ⊥ 90° 直角已锁
            </span>
          )}
          {cursorWorld.angleConstraint === 'H' && (
            <span className="px-1.5 py-0.5 rounded bg-sky-100 border border-sky-300 text-sky-800 font-sans text-[11px] font-semibold">
              H 水平锁正
            </span>
          )}
          {cursorWorld.angleConstraint === 'V' && (
            <span className="px-1.5 py-0.5 rounded bg-sky-100 border border-sky-300 text-sky-800 font-sans text-[11px] font-semibold">
              V 竖直锁正
            </span>
          )}
          {cursorWorld.label && cursorWorld.angleConstraint === 'none' && (
            <span className="px-1.5 py-0.5 rounded bg-cyan-50 border border-cyan-300 text-cyan-800 font-sans text-[11px] font-medium">
              {cursorWorld.snapKind === 'midpoint' ? '△ ' : cursorWorld.snapKind === 'endpoint' ? '□ ' : cursorWorld.snapKind === 'intersection' ? '× ' : '◎ '}
              {cursorWorld.label}
            </span>
          )}
          {!cursorWorld.label && cursorWorld.hoveredSegmentMidpoint && (
            <span className="px-1.5 py-0.5 rounded bg-cyan-50 border border-cyan-200 text-cyan-700 font-sans text-[11px]">
              △ 已标出{cursorWorld.hoveredSegmentMidpoint.label} ({cursorWorld.hoveredSegmentMidpoint.x}, {cursorWorld.hoveredSegmentMidpoint.y})
            </span>
          )}
          {tool === 'reg_poly' && (
            <span className="text-violet-700 font-sans text-[11px]">拖拽半径生成正{regPolySides}边形</span>
          )}
        </div>

        {/* 右上角：正多边形边数调节（激活正多边形工具且无操作面板时） */}
        {tool === 'reg_poly' && activeOp === 'none' && selectedIds.length === 0 && (
          <div className="absolute top-2.5 right-2.5 w-52 bg-white/95 backdrop-blur border border-slate-300 rounded-md shadow-lg p-2.5 text-xs space-y-1.5">
            <div className="font-semibold text-slate-800 text-[11px]">正多边形设置</div>
            <label className="flex items-center justify-between text-[11px] text-slate-600">
              <span>边数 (3~12)</span>
              <input
                type="number"
                min={3}
                max={12}
                value={regPolySides}
                onChange={(e) => setRegPolySides(Math.max(3, Math.min(12, Number(e.target.value) || 6)))}
                className="w-14 h-6 px-1.5 rounded border border-slate-300 num-mono text-right"
              />
            </label>
          </div>
        )}

        {/* 右上角：交互式 CAD 修改操作面板（镜像 / 矩形阵列 / 圆形阵列 / 偏移 / 移动旋转） */}
        {activeOp !== 'none' && (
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
                onClick={handleConfirmActiveOp}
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
        )}

        {/* 右上角：多选批量操作 & 批量拉伸切除/凸台面板 */}
        {activeOp === 'none' && selectedIds.length > 1 && (
          <div className="absolute top-2.5 right-2.5 w-64 bg-white/95 backdrop-blur border border-slate-300 rounded-md shadow-xl p-2.5 space-y-2 text-xs">
            <div className="flex items-center justify-between border-b border-slate-100 pb-1.5">
              <span className="font-semibold text-slate-900 text-[11.5px]">
                已多选 {selectedIds.length} 个草图图元
              </span>
              <button
                type="button"
                onClick={deleteSelected}
                title="批量删除选中图元"
                className="p-1 rounded text-slate-400 hover:text-red-600 hover:bg-red-50"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
            <div className="flex flex-wrap gap-1">
              <button type="button" onClick={() => openOpPanel('mirror')} className="px-2 py-1 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium">
                批量镜像
              </button>
              <button type="button" onClick={() => openOpPanel('rect_pattern')} className="px-2 py-1 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium">
                矩形阵列
              </button>
              <button type="button" onClick={() => openOpPanel('circular_pattern')} className="px-2 py-1 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium">
                圆形阵列
              </button>
            </div>
            {selectedExtrudable.length > 0 && (
              <div className="pt-1.5 border-t border-slate-200 space-y-2">
                <div className="grid grid-cols-2 gap-1.5">
                  <label>
                    <span className="text-[11px] text-slate-500">批量切深 (mm)</span>
                    <input type="number" step={0.5} min={0.5} max={part.thickness_z} value={extrudeDepth} onChange={(e) => setExtrudeDepth(Number(e.target.value) || 5)} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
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
                  <span>全部打穿为通孔（深 {part.thickness_z}mm）</span>
                </label>
                <div className="grid grid-cols-2 gap-1.5">
                  <button
                    type="button"
                    onClick={() => handleExtrudeCut()}
                    className="h-7 rounded bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-medium inline-flex items-center justify-center gap-1"
                  >
                    <ArrowDownToLine className="w-3 h-3" />
                    <span>批量拉伸切除 ({selectedExtrudable.length})</span>
                  </button>
                  {!isSidePlane && (
                  <button
                    type="button"
                    onClick={() => handleExtrudeBoss()}
                    className="h-7 rounded bg-amber-600 hover:bg-amber-700 text-white text-[11px] font-medium inline-flex items-center justify-center gap-1"
                  >
                    <ArrowUpFromLine className="w-3 h-3" />
                    <span>批量凸台</span>
                  </button>
                  )}
                </div>
              </div>
            )}
            {selectedExtrudable.length === 2 && (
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
                  <button
                    type="button"
                    onClick={() => handleLoftSelected('cut')}
                    className="h-7 rounded bg-[#0f766e] hover:bg-[#115e59] text-white text-[11px] font-medium"
                  >
                    放样切除
                  </button>
                  <button
                    type="button"
                    onClick={() => handleLoftSelected('add')}
                    className="h-7 rounded bg-[#b45309] hover:bg-[#92400e] text-white text-[11px] font-medium"
                  >
                    放样凸台
                  </button>
                </div>
                <div className="text-[11px] text-slate-400">先选的轮廓在 z=0，后选的在上/下方 h 处</div>
              </div>
            )}
          </div>
        )}

        {/* 右上角：单选图元精确尺寸编辑 + 一键拉伸切除 / 拉伸凸台面板 */}
        {activeOp === 'none' && selectedIds.length === 1 && selectedEntity && (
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
                onClick={deleteSelected}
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
                    <input type="number" step={0.5} value={selectedEntity.x1 ?? 0} onChange={(e) => patchSelected({ x1: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                  </label>
                  <label>
                    <span className="text-[11px] text-slate-500">起点 Y1</span>
                    <input type="number" step={0.5} value={selectedEntity.y1 ?? 0} onChange={(e) => patchSelected({ y1: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                  </label>
                  <label>
                    <span className="text-[11px] text-slate-500">终点 X2</span>
                    <input type="number" step={0.5} value={selectedEntity.x2 ?? 0} onChange={(e) => patchSelected({ x2: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                  </label>
                  <label>
                    <span className="text-[11px] text-slate-500">终点 Y2</span>
                    <input type="number" step={0.5} value={selectedEntity.y2 ?? 0} onChange={(e) => patchSelected({ y2: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                  </label>
                </div>
                <div className="flex items-center justify-between text-[11px] text-slate-600 bg-slate-50 rounded px-2 py-1">
                  <span className="num-mono">
                    长度：{round2(Math.hypot((selectedEntity.x2 ?? 0) - (selectedEntity.x1 ?? 0), (selectedEntity.y2 ?? 0) - (selectedEntity.y1 ?? 0)))} mm
                  </span>
                  <button
                    type="button"
                    onClick={() => handleToggleConstruction(selectedEntity)}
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
                  <input type="number" step={0.5} value={selectedEntity.cx ?? 0} onChange={(e) => patchSelected({ cx: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                </label>
                <label>
                  <span className="text-[11px] text-slate-500">中心 Y</span>
                  <input type="number" step={0.5} value={selectedEntity.cy ?? 0} onChange={(e) => patchSelected({ cy: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                </label>
                <label>
                  <span className="text-[11px] text-slate-500">直径 Ø</span>
                  <input type="number" step={0.5} min={1} value={selectedEntity.diameter ?? 10} onChange={(e) => patchSelected({ diameter: Math.max(1, Number(e.target.value) || 1) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                </label>
              </div>
            )}

            {(selectedEntity.kind === 'rect' || selectedEntity.kind === 'slot') && (
              <div className="grid grid-cols-2 gap-1.5">
                <label>
                  <span className="text-[11px] text-slate-500">中心 X</span>
                  <input type="number" step={0.5} value={selectedEntity.cx ?? 0} onChange={(e) => patchSelected({ cx: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                </label>
                <label>
                  <span className="text-[11px] text-slate-500">中心 Y</span>
                  <input type="number" step={0.5} value={selectedEntity.cy ?? 0} onChange={(e) => patchSelected({ cy: Number(e.target.value) || 0 })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                </label>
                <label>
                  <span className="text-[11px] text-slate-500">宽 W (mm)</span>
                  <input type="number" step={0.5} min={2} value={selectedEntity.width ?? 20} onChange={(e) => patchSelected({ width: Math.max(2, Number(e.target.value) || 2) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                </label>
                <label>
                  <span className="text-[11px] text-slate-500">高 H (mm)</span>
                  <input type="number" step={0.5} min={2} value={selectedEntity.height ?? 16} onChange={(e) => patchSelected({ height: Math.max(2, Number(e.target.value) || 2) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                </label>
                {selectedEntity.kind === 'rect' && (
                  <label className="col-span-2">
                    <span className="text-[11px] text-slate-500">内圆角 R (mm)</span>
                    <input type="number" step={0.5} min={0} value={selectedEntity.corner_radius ?? 0} onChange={(e) => patchSelected({ corner_radius: Math.max(0, Number(e.target.value) || 0) })} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
                  </label>
                )}
              </div>
            )}

            {dfmRTooSmall && (
              <div className="rounded bg-amber-50 border border-amber-200 p-1.5 text-[11px] text-amber-900 space-y-1">
                <div className="flex items-start gap-1">
                  <AlertTriangle className="w-3.5 h-3.5 text-amber-600 shrink-0 mt-0.5" />
                  <span>
                    内圆角 R{selectedEntity.corner_radius} 小于刀库最小钢用刀半径 R{minSteelToolRadius}，无法清角。
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => patchSelected({ corner_radius: minSteelToolRadius + 0.5 })}
                  className="px-2 py-0.5 rounded bg-amber-600 text-white text-[11px] font-medium"
                >
                  一键改为 R{minSteelToolRadius + 0.5}
                </button>
              </div>
            )}

            {/* 快捷镜像 / 阵列 / 偏移入口 */}
            {selectedEntity.kind !== 'centerline' && selectedEntity.kind !== 'line' && (
              <div className="grid grid-cols-4 gap-1">
                <button type="button" onClick={() => openOpPanel('mirror')} className="h-6 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium text-slate-700">镜像</button>
                <button type="button" onClick={() => openOpPanel('rect_pattern')} className="h-6 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium text-slate-700">矩阵</button>
                <button type="button" onClick={() => openOpPanel('circular_pattern')} className="h-6 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium text-slate-700">圆阵</button>
                <button type="button" onClick={() => openOpPanel('offset')} className="h-6 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium text-slate-700">偏移</button>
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
                  <button
                    type="button"
                    onClick={() => handleSweepSelected(selectedEntity, 'cut')}
                    className="h-7 rounded bg-[#0f766e] hover:bg-[#115e59] text-white text-[11px] font-medium"
                  >
                    扫掠切除
                  </button>
                  <button
                    type="button"
                    onClick={() => handleSweepSelected(selectedEntity, 'add')}
                    className="h-7 rounded bg-[#b45309] hover:bg-[#92400e] text-white text-[11px] font-medium"
                  >
                    扫掠凸台
                  </button>
                </div>
                <div className="text-[11px] text-slate-400">建模特征，3 轴刀路不生成</div>
              </div>
            )}
            {selectedEntity.kind !== 'centerline' &&
              (selectedEntity.kind !== 'line' || Boolean(selectedClosedLoop)) && (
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
                        className={`h-6 rounded text-[11px] font-medium transition-colors ${
                          arcExtrudeMode === 'slot'
                            ? 'bg-sky-600 text-white'
                            : 'bg-white border border-sky-200 text-slate-600 hover:bg-sky-50'
                        }`}
                      >
                        圆弧开槽/凸筋
                      </button>
                      <button
                        type="button"
                        onClick={() => setArcExtrudeMode('chord')}
                        className={`h-6 rounded text-[11px] font-medium transition-colors ${
                          arcExtrudeMode === 'chord'
                            ? 'bg-sky-600 text-white'
                            : 'bg-white border border-sky-200 text-slate-600 hover:bg-sky-50'
                        }`}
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
                    <input type="number" step={0.5} min={0.5} max={part.thickness_z} value={extrudeDepth} onChange={(e) => setExtrudeDepth(Number(e.target.value) || 5)} className="w-full h-7 px-1.5 rounded border border-slate-300 num-mono text-[11px]" />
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
                    <span>打穿为通孔（深 {part.thickness_z}mm）</span>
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
                    onClick={() => handleExtrudeCut([selectedEntity])}
                    className="h-7 rounded bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-medium inline-flex items-center justify-center gap-1"
                  >
                    <ArrowDownToLine className="w-3 h-3" />
                    <span>拉伸切除</span>
                  </button>
                  {!isSidePlane && (
                  <button
                    type="button"
                    onClick={() => handleExtrudeBoss([selectedEntity])}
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
                    <input
                      type="number"
                      step={1}
                      value={revolveAxisX}
                      onChange={(e) => setRevolveAxisX(Number(e.target.value) || 0)}
                      className="w-16 h-6 px-1.5 rounded border border-slate-300 num-mono text-[11px]"
                    />
                    <span>mm</span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    <button
                      type="button"
                      onClick={() => handleRevolveSelected(selectedEntity, 'cut')}
                      className="h-7 rounded bg-[#0f766e] hover:bg-[#115e59] text-white text-[11px] font-medium"
                    >
                      旋转切除
                    </button>
                    <button
                      type="button"
                      onClick={() => handleRevolveSelected(selectedEntity, 'add')}
                      className="h-7 rounded bg-[#b45309] hover:bg-[#92400e] text-white text-[11px] font-medium"
                    >
                      旋转凸台
                    </button>
                  </div>
                  <div className="text-[11px] text-slate-400">
                    闭合轮廓绕竖直轴转一圈 → 环状 3D 体（建模特征，3 轴刀路不生成）
                  </div>
                </div>
                {!hasExistingBody && (selectedEntity.kind === 'rect' ||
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
                      onClick={() => handleExtrudeBaseBody()}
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
                    onClick={handleSetAsOuterOutline}
                    className="w-full h-7 rounded bg-violet-600 hover:bg-violet-700 text-white text-[11px] font-medium"
                  >
                    设为零件自由异形外轮廓
                  </button>
                )}
              </div>
            )}
          </div>
        )}

        {/* 快捷键轻量反馈 Toast */}
        {shortcutToast && (
          <div className="absolute bottom-[106px] left-1/2 -translate-x-1/2 z-40 px-3 py-1 rounded-full bg-[#181b20]/95 text-emerald-300 border border-slate-600/80 text-[11px] font-medium shadow-lg pointer-events-none">
            {shortcutToast}
          </div>
        )}

        {/* 底部内嵌 AI 全能草图联动条（默认折叠成小按钮，避免遮挡右侧草图参数面板） */}
        {!aiBarOpen ? (
          <button
            type="button"
            onClick={() => setAiBarOpen(true)}
            className="absolute bottom-3 left-3 z-30 h-7 px-2.5 rounded-md bg-[#181b20]/95 border border-[#303744] shadow-xl text-[11px] text-blue-200 flex items-center gap-1 hover:bg-[#232a36]"
          >
            <Sparkles className="w-3.5 h-3.5 text-blue-400" />
            AI 草图助手（点击展开）
          </button>
        ) : (
        <div className="absolute bottom-3 left-1/2 -translate-x-1/2 w-[min(740px,calc(100%-24px))] bg-[#181b20]/95 backdrop-blur-md border border-[#303744] rounded-md shadow-2xl p-2 space-y-1.5 text-slate-100">
          {aiNotice && (
            <div className="px-2 py-1 rounded bg-[#232934] border border-blue-500/30 text-[11px] text-blue-200 flex items-center justify-between gap-2">
              <span className="truncate" title={aiNotice.actions?.join('；')}>
                {aiNotice.text}
                {aiNotice.actions && aiNotice.actions.length > 0 ? `（已执行 ${aiNotice.actions.length} 步操作）` : ''}
              </span>
              <span className="num-mono text-[11px] text-slate-400 shrink-0">{aiNotice.provider}</span>
            </div>
          )}
          <div className="flex items-center gap-1.5">
            <Sparkles className="w-4 h-4 text-blue-400 shrink-0 ml-1" />
            <input
              type="text"
              value={aiPrompt}
              onChange={(e) => setAiPrompt(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') handleRunAISketch();
              }}
              placeholder="用大白话指挥 AI 自动调用全套草图工具：镜像 / 圆形阵列 / 矩形阵列 / 偏移 / 直线 / 正六边形 / 拉伸切除..."
              className="flex-1 h-7 px-2 rounded bg-[#232830] border border-[#353d4a] text-[11.5px] text-white placeholder:text-slate-400 focus:border-blue-500 focus:outline-none"
            />
            <button
              type="button"
              disabled={aiLoading || !aiPrompt.trim()}
              onClick={() => handleRunAISketch()}
              className="h-7 px-3 rounded bg-[#2563eb] hover:bg-blue-500 disabled:bg-slate-600 text-white text-[11px] font-medium inline-flex items-center gap-1 shrink-0"
            >
              {aiLoading ? <Loader2 className="w-3 h-3 animate-spin" /> : null}
              <span>AI 自动操作</span>
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-1 text-[11px]">
            {[
              '加十字中心线并把当前选中/已有圆镜像对称',
              '围绕中心做 6 个 Ø8 分度圆 56 法兰圆形阵列并拉伸通孔',
              '外框向内偏移 10mm 画矩形并拉伸切除深 8 R4',
              '四角 2×2 矩形阵列 Ø10 通孔（间距 60×44）',
            ].map((chip) => (
              <button
                key={chip}
                type="button"
                disabled={aiLoading}
                onClick={() => handleRunAISketch(chip)}
                className="px-2 py-0.5 rounded bg-[#252b36] hover:bg-[#313a48] text-slate-300 transition-colors"
              >
                {chip}
              </button>
            ))}
          </div>
          <div className="flex justify-end">
            <button type="button" onClick={() => setAiBarOpen(false)} className="text-[11px] text-slate-400 hover:text-white">收起 ✕</button>
          </div>
        </div>
        )}

        {/* 空白草图起步引导提示条 */}
        {part.has_body === false && selectedIds.length === 0 && activeOp === 'none' && (
          <div className="absolute top-2.5 left-1/2 -translate-x-1/2 bg-blue-950/90 text-blue-100 border border-blue-500/40 rounded px-3 py-1 text-[11px] shadow-md pointer-events-none">
            空白草图起步：先画外轮廓（矩形/圆/多边形）或让下方 AI 画图，再点「拉伸为零件本体」
          </div>
        )}
      </div>

      {/* 2D 草图右键上下文菜单 */}
      <ContextMenu menu={ctxMenu} onClose={() => setCtxMenu(null)} />
    </div>
  );
};
