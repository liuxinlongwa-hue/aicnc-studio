import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ChevronRight, Download, Loader2, Pause, Play } from 'lucide-react';
import {
  exportRealStep,
  exportSetupSheetHtml,
  exportZipBundle,
  fetchPresets,
  fetchSolidMesh,
  fetchServerAIStatus,
  generatePlan,
  optimizeParamsWithAI,
  previewTextEngrave,
  reviewFeaturesWithAI,
} from './api/client';
import type {
  AgentPlanResponse,
  AIChatMessage,
  AIChatTurn,
  AIOptimizeParamsResponse,
  AIProviderConfig,
  CutAggressiveness,
  DatumPlane,
  FeatureItem,
  FeaturePatch,
  FeatureReviewResponse,
  GlobalCommandResponse,
  GlobalCutParams,
  CustomGCode,
  HistorySnapshot,
  MachineOverride,
  MachineProfile,
  MaterialPreset,
  OperationOverride,
  OriginMode,
  PartModel,
  PlanResponse,
  PostConfig,
  SelectedGeomRef,
  ServerAIStatus,
  SketchPlaneContext,
  SolidMeshResponse,
  ToolChangeMode,
  ToolItem,
  ToolpathSegment,
} from './types/cnc';
import { migrateClippedSketchOutlines } from './utils/migrateClippedSketch';
import { datumPlaneSketchContext } from './utils/datumPlane';
import { STEPS, TopStepperBar } from './components/TopStepperBar';
import { BrowserTree } from './components/BrowserTree';
import { Viewport3D, type ViewportMode } from './components/Viewport3D';
const SketchCanvas2D = React.lazy(() => import('./components/SketchCanvas2D').then((m) => ({ default: m.SketchCanvas2D })));
import { SelectionAIBar } from './components/SelectionAIBar';
import { Step1Import } from './components/Step1Import';
import { Step2MachineStock } from './components/Step2MachineStock';
import { Step3ProcessTools } from './components/Step3ProcessTools';
import { Step4SimulateCheck } from './components/Step4SimulateCheck';
import { Step5Export } from './components/Step5Export';
const AISettingsDialog = React.lazy(() => import('./components/AISettingsDialog').then((m) => ({ default: m.AISettingsDialog })));
const AIAgentDialog = React.lazy(() => import('./components/AIAgentDialog').then((m) => ({ default: m.AIAgentDialog })));
const GlobalAIDialog = React.lazy(() => import('./components/GlobalAIDialog').then((m) => ({ default: m.GlobalAIDialog })));
const ToolLibraryDialog = React.lazy(() => import('./components/ToolLibraryDialog').then((m) => ({ default: m.ToolLibraryDialog })));
import { startOnboardingTour } from './components/OnboardingTour';
import { syncSketchesWithFeatures } from './utils/sketchGeometry';
import { inferHasBody } from './utils/partBodyState';
import { assessPatchRisk } from './utils/aiGuard';
import { applyPatchesToPart, formatPatchCompact } from './utils/applyPatches';
import { buildArrayCopies, buildMirrorCopies, buildDuplicateCopies, buildCircularCopies, type ArrayCopyOptions } from './utils/featureArray';
import { getSimProgress, setSimProgress } from './utils/simClock';

const DEFAULT_AI_CONFIG: AIProviderConfig = {
  provider: 'deepseek',
  base_url: 'https://api.deepseek.com',
  api_key: '',
  model: 'deepseek-flash',
  temperature: 0.15,
  reasoning_effort: 'high',
};

const WORKSPACE_STORAGE_KEY = 'aicnc_workspace_v3';
const EMPTY_TOOLPATH_SEGMENTS: ToolpathSegment[] = [];

interface SavedWorkspace {
  part?: PartModel | null;
  machineId?: string;
  customMachines?: MachineProfile[];
  machineOverride?: MachineOverride;
  toolChangeMode?: ToolChangeMode;
  cutAggressiveness?: CutAggressiveness;
  minimizeToolChanges?: boolean;
  tools?: ToolItem[];
  overrides?: OperationOverride[];
  globalCut?: GlobalCutParams;
  customGcode?: CustomGCode;
  currentStep?: number;
  useArcs?: boolean;
  useLineNumbers?: boolean;
  useHsmSmoothing?: boolean;
  includeFlipSetup?: boolean;
  workRotationDeg?: number;
  includeDryRunTrace?: boolean;
  includeSoftJawFixture?: boolean;
  postConfig?: PostConfig;
  aiMessages?: AIChatMessage[];
  recentActions?: string[];
  autoApplyAI?: boolean;
}

const CN_NUM_MAP: Record<string, number> = {
  一: 1,
  两: 2,
  二: 2,
  三: 3,
  四: 4,
  五: 5,
  六: 6,
};

function parseChineseCount(raw?: string): number {
  if (!raw) return 1;
  if (/^\d+$/.test(raw)) return Math.max(1, Math.min(10, Number(raw)));
  return CN_NUM_MAP[raw] ?? 1;
}

function loadSavedWorkspace(): SavedWorkspace | null {
  try {
    const raw = localStorage.getItem(WORKSPACE_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as SavedWorkspace;
    if (parsed && typeof parsed === 'object') {
      // 一次性迁移：旧版默认 autoApplyAI=true，现在必须默认关闭（需要用户明确同意）
      const gateKey = 'aicnc_ai_gate_v1';
      if (localStorage.getItem(gateKey) !== '1') {
        parsed.autoApplyAI = false;
        localStorage.setItem(gateKey, '1');
      }
      if (parsed.part) parsed.part = migrateClippedSketchOutlines(parsed.part, parsed.tools ?? []);
      // 迁移：旧版「本机试切手感总倍率」(machineOverride.feed_scale) 已合并进全局工艺参数面板
      if (parsed.machineOverride?.feed_scale != null && parsed.machineOverride.feed_scale !== 1.0) {
        const fs = parsed.machineOverride.feed_scale;
        parsed.globalCut = {
          ...(parsed.globalCut ?? {}),
          feed_xy_scale: fs,
          feed_z_scale: fs,
          feed_finish_scale: fs,
        };
        delete parsed.machineOverride.feed_scale;
      }
      if (parsed.part?.sketch_entities?.length) {
        const _fids = new Set(parsed.part.features.map((f) => f.id));
        parsed.part = {
          ...parsed.part,
          sketch_entities: parsed.part.sketch_entities.filter((sk) => !sk.linked_feature_id || _fids.has(sk.linked_feature_id)),
        };
      }
      // 旧存档自愈：清空后 AI 建模/草图拉伸漏置 has_body=true 的存档，重新载入时也自动补回
      if (parsed.part) parsed.part = inferHasBody(parsed.part);
      return parsed;
    }
  } catch (err) {
    console.warn('[AICNC] 读取本地工作区缓存失败:', err);
  }
  return null;
}

function loadSavedAIConfig(): AIProviderConfig {
  try {
    const raw = localStorage.getItem('aicnc_ai_config_v2');
    if (raw) return { ...DEFAULT_AI_CONFIG, ...JSON.parse(raw) };
  } catch (err) {
    console.warn('[AICNC] 读取本地工作区缓存失败:', err);
  }
  return DEFAULT_AI_CONFIG;
}

export default function App() {
  const initialSaved = useMemo(() => loadSavedWorkspace(), []);
  const [bootLoading, setBootLoading] = useState(true);
  const [bootError, setBootError] = useState('');

  const [machines, setMachines] = useState<MachineProfile[]>([]);
  const [materials, setMaterials] = useState<MaterialPreset[]>([]);
  const [defaultBlankPart, setDefaultBlankPart] = useState<PartModel | null>(null);
  const [tools, setTools] = useState<ToolItem[]>(() => initialSaved?.tools ?? []);
  const [cadKernelName, setCadKernelName] = useState<string>('');

  const [currentStep, setCurrentStep] = useState<number>(() =>
    initialSaved?.currentStep && initialSaved.currentStep >= 1 && initialSaved.currentStep <= 5
      ? initialSaved.currentStep
      : 1,
  );
  const [part, setPart] = useState<PartModel | null>(() => initialSaved?.part ?? null);
  const [partHistory, setPartHistory] = useState<HistorySnapshot[]>([]);
  const [partRedoStack, setPartRedoStack] = useState<HistorySnapshot[]>([]);
  const partRef = useRef<PartModel | null>(part);
  partRef.current = part;
  const partHistoryRef = useRef<HistorySnapshot[]>(partHistory);
  partHistoryRef.current = partHistory;
  const partRedoStackRef = useRef<HistorySnapshot[]>(partRedoStack);
  partRedoStackRef.current = partRedoStack;
  const featureClipboardRef = useRef<FeatureItem[]>([]);
  const featurePasteCountRef = useRef<number>(0);
  const [globalToast, setGlobalToast] = useState<string | null>(null);
  const globalToastTimerRef = useRef<number | null>(null);

  const [aiMessages, setAiMessages] = useState<AIChatMessage[]>(() => initialSaved?.aiMessages ?? []);
  const [recentActions, setRecentActions] = useState<string[]>(() => initialSaved?.recentActions ?? []);
  const [autoApplyAI, setAutoApplyAI] = useState<boolean>(() => initialSaved?.autoApplyAI ?? false);
  const aiMessagesRef = useRef<AIChatMessage[]>(aiMessages);
  aiMessagesRef.current = aiMessages;
  const recentActionsRef = useRef<string[]>(recentActions);
  recentActionsRef.current = recentActions;

  const showGlobalToast = useCallback((msg: string) => {
    setGlobalToast(msg);
    if (globalToastTimerRef.current) window.clearTimeout(globalToastTimerRef.current);
    globalToastTimerRef.current = window.setTimeout(() => setGlobalToast(null), 1950);
  }, []);

  const appendAIMessage = useCallback((msg: Omit<AIChatMessage, 'id' | 'timestamp'>) => {
    const item: AIChatMessage = {
      ...msg,
      id: `msg_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
      timestamp: Date.now(),
    };
    const next = [...aiMessagesRef.current.slice(-23), item];
    aiMessagesRef.current = next;
    setAiMessages(next);
  }, []);

  const recordAction = useCallback((label: string) => {
    const clean = label.trim();
    if (!clean) return;
    const next = [...recentActionsRef.current.slice(-11), clean];
    recentActionsRef.current = next;
    setRecentActions(next);
  }, []);

  const handleClearAIMemory = useCallback(() => {
    aiMessagesRef.current = [];
    recentActionsRef.current = [];
    setAiMessages([]);
    setRecentActions([]);
    showGlobalToast('已清空 AI 多轮记忆与对话记录');
  }, [showGlobalToast]);

  const updatePartWithHistory = useCallback(
    (updater: PartModel | ((prev: PartModel) => PartModel), actionLabel = '修改模型') => {
      const cur = partRef.current;
      if (!cur) return;
      const rawNext = typeof updater === 'function' ? updater(cur) : updater;
      // 清空后（has_body=false）的任何建模/草图拉伸结果：有启用实体特征就必须把 has_body 补回 true
      const next = inferHasBody(syncSketchesWithFeatures(rawNext));
      if (next === cur) return;
      const snap: HistorySnapshot = { part: cur, label: actionLabel, timestamp: Date.now() };
      const nextHist = [...partHistoryRef.current.slice(-29), snap];
      partHistoryRef.current = nextHist;
      partRedoStackRef.current = [];
      setPartHistory(nextHist);
      setPartRedoStack([]);
      setPart(next);
      setHasUnsavedChanges(true);
      recordAction(actionLabel);
    },
    [recordAction],
  );
  const [machineId, setMachineId] = useState<string>(() => initialSaved?.machineId ?? 'mitsubishi_m70_manual');
  const [customMachines, setCustomMachines] = useState<MachineProfile[]>(
    () => initialSaved?.customMachines ?? [],
  );
  const [defaultToolsPreset, setDefaultToolsPreset] = useState<ToolItem[]>([]);
  const [machineOverride, setMachineOverride] = useState<MachineOverride>(() => initialSaved?.machineOverride ?? {});
  const [toolChangeMode, setToolChangeMode] = useState<ToolChangeMode>(
    () => initialSaved?.toolChangeMode ?? 'split_by_tool',
  );
  const [cutAggressiveness, setCutAggressiveness] = useState<CutAggressiveness>(
    () => initialSaved?.cutAggressiveness ?? 'conservative',
  );
  const [minimizeToolChanges, setMinimizeToolChanges] = useState<boolean>(
    () => initialSaved?.minimizeToolChanges ?? true,
  );

  // 后处理与异形毛坯辅助参数
  const [useArcs, setUseArcs] = useState<boolean>(() => initialSaved?.useArcs ?? true);
  const [useLineNumbers, setUseLineNumbers] = useState<boolean>(() => initialSaved?.useLineNumbers ?? false);
  const [includeFlipSetup, setIncludeFlipSetup] = useState<boolean>(() => initialSaved?.includeFlipSetup ?? true);
  const [workRotationDeg, setWorkRotationDeg] = useState<number>(() => initialSaved?.workRotationDeg ?? 0);
  const [includeDryRunTrace, setIncludeDryRunTrace] = useState<boolean>(() => initialSaved?.includeDryRunTrace ?? true);
  const [includeSoftJawFixture, setIncludeSoftJawFixture] = useState<boolean>(
    () => initialSaved?.includeSoftJawFixture ?? false,
  );
  const [useHsmSmoothing, setUseHsmSmoothing] = useState<boolean>(() => initialSaved?.useHsmSmoothing ?? false);
  const [overrides, setOverrides] = useState<OperationOverride[]>(() => initialSaved?.overrides ?? []);
  const [globalCut, setGlobalCut] = useState<GlobalCutParams>(() => initialSaved?.globalCut ?? {});
  const [customGcode, setCustomGcode] = useState<CustomGCode>(() => initialSaved?.customGcode ?? {});
  const [postConfig, setPostConfig] = useState<PostConfig>(
    () =>
      initialSaved?.postConfig ?? {
        safe_retract_mode: 'g28_g91',
        end_park_mode: 'g28_y0',
        pre_stage_next_tool: false,
        emit_m01_optional_stop: false,
        xy_before_g43: true,
        native_helical_arcs: true,
        arc_format: 'ij',
        coord_decimals: 3,
        line_ending: 'lf',
        include_summary_header: true,
      },
  );
  const [simSource, setSimSource] = useState<'cam' | 'nc_backplot'>('cam');
  const [solidKernel, setSolidKernel] = useState<SolidMeshResponse | null>(null);
  const [solidKernelBusy, setSolidKernelBusy] = useState(false);
  // AI 操作特效：token 变化触发 3D 「盖房子」生长动画 + AI 光标浮层
  const [aiFx, setAiFx] = useState<{ token: number; kind: 'build' | 'op' | 'clear' } | null>(null);

  const [plan, setPlan] = useState<PlanResponse | null>(null);
  const [planLoading, setPlanLoading] = useState(false);
  const [planElapsed, setPlanElapsed] = useState(0);
  const [planError, setPlanError] = useState<string | null>(null);
  const [planReloadNonce, setPlanReloadNonce] = useState(0);
  const lastConsumedReloadNonceRef = useRef(0);

  // 仅包含影响 CAM 刀路与 G 代码的几何字段签名：避免 2D 草图画构造线/拖点时每笔触发全量 /api/plan
  const camPartSignature = useMemo(() => {
    if (!part) return '';
    const { sketch_entities: _se, sketch_constraints: _sc, sketch_dimensions: _sd, ...camPart } = part;
    return JSON.stringify(camPart);
  }, [part]);

  const [selectedFeatureIds, setSelectedFeatureIds] = useState<string[]>([]);
  const [selectedGeomRefs, setSelectedGeomRefs] = useState<SelectedGeomRef[]>([]);
  const [highlightedOpFeatureId, setHighlightedOpFeatureId] = useState<string | null>(null);
  const [activeSketchPlane, setActiveSketchPlane] = useState<SketchPlaneContext | null>(null);

  const [aiConfig, setAiConfig] = useState<AIProviderConfig>(loadSavedAIConfig);
  const [serverAIStatus, setServerAIStatus] = useState<ServerAIStatus | null>(null);
  const [aiReviewLoading, setAiReviewLoading] = useState(false);
  const [aiReviewResult, setAiReviewResult] = useState<FeatureReviewResponse | null>(null);
  const [aiReviewApplied, setAiReviewApplied] = useState(false);
  const [aiParamLoading, setAiParamLoading] = useState(false);
  const [aiParamResult, setAiParamResult] = useState<AIOptimizeParamsResponse | null>(null);

  const [aiDialogOpen, setAiDialogOpen] = useState(false);
  const [agentDialogOpen, setAgentDialogOpen] = useState(false);
  const [globalAiOpen, setGlobalAiOpen] = useState(false);
  const [toolDialogOpen, setToolDialogOpen] = useState(false);
  const [safetyPopoverOpen, setSafetyPopoverOpen] = useState(false);
  const [sketchMode, setSketchMode] = useState(false);
  const [sketchAnim, setSketchAnim] = useState<'enter' | 'exit' | null>(null);
  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
  const [pendingProjectAction, setPendingProjectAction] = useState<
    null | { kind: 'new' } | { kind: 'load'; file: File }
  >(null);

  // 刀路仿真播放状态：始终从 0% 第一刀进刀前开始（0.5x 慢放看进刀 / 1x 真实 / 3x 默认 / 10x / 30x）
  const [simPlaying, setSimPlaying] = useState(false);
  const [simSpeed, setSimSpeed] = useState<number>(1);
  const simRafRef = useRef<number | null>(null);
  const simLastTsRef = useRef<number>(0);
  const handleSaveProjectRef = useRef<() => Promise<boolean>>(async () => false);

  useEffect(() => {
    const onSaveKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        void handleSaveProjectRef.current();
      }
    };
    window.addEventListener('keydown', onSaveKey);
    return () => window.removeEventListener('keydown', onSaveKey);
  }, []);

  // 1. 拉取后端预置机床、材料、实装刀库、空白工程模板与服务端 AI 状态（刷新自动恢复本地工作区，不丢模型与参数）
  useEffect(() => {
    Promise.all([fetchPresets(), fetchServerAIStatus().catch(() => null)])
      .then(([data, aiStatus]) => {
        setMachines(data.machines);
        setMaterials(data.materials);
        setDefaultToolsPreset(data.default_tools);
        setTools((prev) => {
          if (prev.length === 0) return data.default_tools;
          const missing = data.default_tools.filter(
            (dt) => !prev.some((pt) => pt.id === dt.id || pt.t_number === dt.t_number)
          );
          return missing.length > 0 ? [...prev, ...missing] : prev;
        });
        const blank = data.default_part ?? null;
        setDefaultBlankPart(blank);
        setPart((prev) => prev ?? blank);
        if (data.cad_kernel?.kernel_name) {
          setCadKernelName(data.cad_kernel.kernel_name);
        }
        if (aiStatus) {
          setServerAIStatus(aiStatus);
        }
        setBootLoading(false);
      })
      .catch((err) => {
        setBootError(`无法连接 Python 后端服务，请确认 8000 端口已启动：${String(err)}`);
        setBootLoading(false);
      });
  }, []);

  // 1b. 自动持久化工作区到浏览器 localStorage（防抖 250ms，刷新页面后模型/特征/机床/材料/刚性/刀库/覆盖参数完整保留）
  useEffect(() => {
    if (bootLoading || !part) return;
    const timer = window.setTimeout(() => {
      try {
        const partToSave: PartModel =
          part.custom_mesh_positions && part.custom_mesh_positions.length > 300000
            ? { ...part, custom_mesh_positions: null }
            : part;
        const snapshot: SavedWorkspace = {
          part: partToSave,
          machineId,
          customMachines,
          machineOverride,
          toolChangeMode,
          cutAggressiveness,
          minimizeToolChanges,
          tools,
          overrides,
          globalCut,
          customGcode,
          currentStep,
          useArcs,
          useLineNumbers,
          useHsmSmoothing,
          includeFlipSetup,
          workRotationDeg,
          includeDryRunTrace,
          includeSoftJawFixture,
          aiMessages: aiMessages.slice(-24),
          recentActions: recentActions.slice(-12),
          autoApplyAI,
        };
        localStorage.setItem(WORKSPACE_STORAGE_KEY, JSON.stringify(snapshot));
      } catch (err) {
        console.warn('[AICNC] 保存本地工作区缓存失败（可能空间不足）:', err);
        showGlobalToast('本地浏览器自动保存空间已满，建议点击顶栏「保存」下载 .aicnc.json 工程文件备份');
      }
    }, 250);
    return () => window.clearTimeout(timer);
  }, [
    bootLoading,
    part,
    machineId,
    customMachines,
    machineOverride,
    toolChangeMode,
    cutAggressiveness,
    minimizeToolChanges,
    tools,
    overrides,
    globalCut,
    customGcode,
    currentStep,
    useArcs,
    useLineNumbers,
    useHsmSmoothing,
    includeFlipSetup,
    workRotationDeg,
    includeDryRunTrace,
    includeSoftJawFixture,
    aiMessages,
    recentActions,
    autoApplyAI,
  ]);

  // 2. 实时重算工艺 + 刀路 + G 代码 + 安全体检
  useEffect(() => {
    const curPart = partRef.current;
    if (!curPart || !camPartSignature) return;
    let cancelled = false;
    let planController: AbortController | null = null;
    const shouldBypassCache = planReloadNonce > lastConsumedReloadNonceRef.current;
    const timer = window.setTimeout(async () => {
      planController = new AbortController();
      setPlanLoading(true);
      setPlanError(null);
      try {
        const activeCustomMachine = customMachines.find((m) => m.id === machineId) ?? null;
        const res = await generatePlan({
          part: curPart,
          machine_id: machineId,
          custom_machine: activeCustomMachine,
          machine_override: machineOverride,
          tool_change_mode: toolChangeMode,
          cut_aggressiveness: cutAggressiveness,
          minimize_tool_changes: minimizeToolChanges,
          use_arcs: useArcs,
          use_line_numbers: useLineNumbers,
          use_hsm_smoothing: useHsmSmoothing,
          include_flip_setup: includeFlipSetup,
          work_rotation_deg: workRotationDeg,
          include_dry_run_trace: includeDryRunTrace,
          include_soft_jaw_fixture: includeSoftJawFixture,
          tools,
          overrides,
          global_cut: globalCut,
          custom_gcode: customGcode,
          post_config: postConfig,
        }, { signal: planController.signal, bypassCache: shouldBypassCache });
        if (shouldBypassCache) {
          lastConsumedReloadNonceRef.current = planReloadNonce;
        }
        if (!cancelled) {
          setPlan(res);
          setPlanError(null);
        }
      } catch (e) {
        if ((e as { name?: string } | null)?.name === 'AbortError') return;
        console.error('重算工艺失败:', e);
        if (!cancelled) {
          const msg = e instanceof Error ? e.message : String(e);
          setPlanError(`刀路重算失败：${msg.slice(0, 160)}。请确认后端 8000 端口运行正常后重试。`);
        }
      } finally {
        if (!cancelled) setPlanLoading(false);
      }
    }, 280);

    return () => {
      cancelled = true;
      planController?.abort();
      window.clearTimeout(timer);
    };
  }, [
    camPartSignature,
    machineId,
    customMachines,
    machineOverride,
    toolChangeMode,
    cutAggressiveness,
    minimizeToolChanges,
    useArcs,
    useLineNumbers,
    useHsmSmoothing,
    includeFlipSetup,
    workRotationDeg,
    includeDryRunTrace,
    includeSoftJawFixture,
    tools,
    overrides,
    globalCut,
    customGcode,
    postConfig,
    planReloadNonce,
  ]);

  // 重算刀路已用时（复杂 3D 曲面重算不是瞬时；至少让用户知道还在跑、等了多久）
  useEffect(() => {
    if (!planLoading) {
      setPlanElapsed(0);
      return;
    }
    const startedAt = Date.now();
    setPlanElapsed(0);
    const timerId = window.setInterval(() => {
      setPlanElapsed(Math.floor((Date.now() - startedAt) / 1000));
    }, 500);
    return () => window.clearInterval(timerId);
  }, [planLoading]);

  // 3. 物理时间驱动的 60 FPS requestAnimationFrame 丝滑仿真播放（1x = 真实机床进给速率，零卡顿）
  useEffect(() => {
    if (!simPlaying) {
      if (simRafRef.current) cancelAnimationFrame(simRafRef.current);
      simRafRef.current = null;
      return;
    }
    // 使用工艺预计总加工时长（约束在合理范围，确保极简零件不会瞬间结束、复杂零件可按 1x/5x/15x/40x 精准控制）
    const totalPhysicalSec = Math.max(35, Math.min(2400, plan?.total_estimated_seconds ?? 180));
    simLastTsRef.current = performance.now();

    const tick = (now: number) => {
      const dtSec = Math.min(0.1, Math.max(0, (now - simLastTsRef.current) / 1000));
      simLastTsRef.current = now;
      const next = getSimProgress() + (dtSec * simSpeed) / totalPhysicalSec;
      if (next >= 1) {
        setSimProgress(1);
        setSimPlaying(false);
        simRafRef.current = null;
      } else {
        setSimProgress(next);
        simRafRef.current = requestAnimationFrame(tick);
      }
    };
    simRafRef.current = requestAnimationFrame(tick);

    return () => {
      if (simRafRef.current) cancelAnimationFrame(simRafRef.current);
      simRafRef.current = null;
    };
  }, [simPlaying, simSpeed, plan?.total_estimated_seconds]);

  const selectedFeatures = useMemo(() => {
    if (!part) return [];
    return part.features.filter((f) => selectedFeatureIds.includes(f.id));
  }, [part, selectedFeatureIds]);

  const handleToggleFeature = useCallback((fid: string, multi: boolean) => {
    setAiReviewResult(null);
    setAiReviewApplied(false);
    if (!multi) setSelectedGeomRefs([]);
    setSelectedFeatureIds((prev) => {
      if (multi) {
        return prev.includes(fid) ? prev.filter((id) => id !== fid) : [...prev, fid];
      }
      return prev.length === 1 && prev[0] === fid ? [] : [fid];
    });
  }, []);

  const handleToggleGeomRef = useCallback((ref: SelectedGeomRef, multi: boolean) => {
    setAiReviewResult(null);
    setAiReviewApplied(false);
    if (!multi) setSelectedFeatureIds([]);
    setSelectedGeomRefs((prev) => {
      const exists = prev.some((g) => g.id === ref.id);
      if (multi) {
        return exists ? prev.filter((g) => g.id !== ref.id) : [...prev, ref];
      }
      return prev.length === 1 && exists ? [] : [ref];
    });
  }, []);

  const applyCopyResult = useCallback(
    (res: { ok: boolean; copies: FeatureItem[]; error?: string }, label: string) => {
      if (!res.ok) {
        showGlobalToast(res.error || '操作失败');
        return;
      }
      updatePartWithHistory(
        (prev) => ({ ...prev, has_body: true, features: [...prev.features, ...res.copies] }),
        label,
      );
      setAiReviewResult(null);
      setAiReviewApplied(false);
      setSelectedGeomRefs([]);
      setSelectedFeatureIds(res.copies.map((c) => c.id));
      showGlobalToast(`已生成 ${res.copies.length} 个副本`);
    },
    [updatePartWithHistory, showGlobalToast],
  );

  const handleArraySelected = useCallback(
    (opts: ArrayCopyOptions) => {
      const cur = partRef.current;
      if (!cur) return;
      const src = cur.features.filter((f) => selectedFeatureIds.includes(f.id));
      applyCopyResult(buildArrayCopies(src, cur, opts), `线性阵列：${opts.count} 个 · 间距 ${opts.spacing}mm`);
    },
    [selectedFeatureIds, applyCopyResult],
  );

  const handleCircularArraySelected = useCallback(
    (opts: { cx: number; cy: number; count: number; totalAngle: number }) => {
      const cur = partRef.current;
      if (!cur) return;
      const src = cur.features.filter((f) => selectedFeatureIds.includes(f.id));
      applyCopyResult(
        buildCircularCopies(src, cur, opts),
        `圆形阵列：${opts.count} 个 · 总角 ${opts.totalAngle}° · 中心 (${opts.cx.toFixed(1)}, ${opts.cy.toFixed(1)})`,
      );
    },
    [selectedFeatureIds, applyCopyResult],
  );

  const handleMirrorSelected = useCallback(
    (axis: 'x' | 'y') => {
      const cur = partRef.current;
      if (!cur) return;
      const src = cur.features.filter((f) => selectedFeatureIds.includes(f.id));
      applyCopyResult(buildMirrorCopies(src, cur, axis), axis === 'x' ? '左右镜像' : '上下镜像');
    },
    [selectedFeatureIds, applyCopyResult],
  );

  const handleDuplicateSelected = useCallback(() => {
    const cur = partRef.current;
    if (!cur) return;
    const src = cur.features.filter((f) => selectedFeatureIds.includes(f.id));
    applyCopyResult(buildDuplicateCopies(src, cur), '复制一份');
  }, [selectedFeatureIds, applyCopyResult]);

  const handleSetThreadSpec = useCallback(
    (spec: string | null) => {
      const cur = partRef.current;
      if (!cur) return;
      const THREAD_DRILL: Record<string, number> = { M3: 2.5, M4: 3.3, M5: 4.2, M6: 5.0, M8: 6.8, M10: 8.5, M12: 10.2 };
      const holeIds = new Set(
        cur.features.filter((f) => f.type === 'hole' && selectedFeatureIds.includes(f.id)).map((f) => f.id),
      );
      if (holeIds.size === 0) {
        showGlobalToast('请先选中要设置螺纹的孔特征');
        return;
      }
      const next = {
        ...cur,
        features: cur.features.map((f) => {
          if (!holeIds.has(f.id)) return f;
          if (!spec) return { ...f, thread_spec: null };
          return { ...f, thread_spec: spec, diameter: THREAD_DRILL[spec] ?? f.diameter };
        }),
      };
      updatePartWithHistory(next, spec ? `设 ${spec} 螺纹（底孔 Ø${THREAD_DRILL[spec]}）` : '取消孔螺纹');
      showGlobalToast(
        spec
          ? `已设 ${spec} 螺纹：底孔 Ø${THREAD_DRILL[spec]}，Step3 会自动加一道攻丝/螺纹铣工序`
          : '已取消螺纹',
      );
    },
    [selectedFeatureIds, updatePartWithHistory, showGlobalToast],
  );

  const handleSetPocketStrategy = useCallback(
    (strategy: 'ring' | 'adaptive') => {
      const cur = partRef.current;
      if (!cur) return;
      const pocketIds = new Set(
        cur.features.filter((f) => f.type === 'pocket' && selectedFeatureIds.includes(f.id)).map((f) => f.id),
      );
      if (pocketIds.size === 0) {
        showGlobalToast('请先选中要设置开粗策略的型腔特征');
        return;
      }
      const next = {
        ...cur,
        features: cur.features.map((f) => (pocketIds.has(f.id) ? { ...f, pocket_strategy: strategy } : f)),
      };
      updatePartWithHistory(next, strategy === 'adaptive' ? '型腔改自适应摆线开粗' : '型腔改常规环切');
      showGlobalToast(strategy === 'adaptive' ? '已启用型腔自适应摆线开粗：小切宽恒定负荷' : '已恢复型腔常规环切');
    },
    [selectedFeatureIds, updatePartWithHistory, showGlobalToast],
  );

  const runSolidKernelCheck = useCallback(async () => {
    const cur = partRef.current;
    if (!cur) return;
    setSolidKernelBusy(true);
    try {
      const res = await fetchSolidMesh(cur);
      setSolidKernel(res);
      if (res.available) {
        const st = res.stats;
        showGlobalToast(`OCC 内核实体 OK：${((st?.volume_mm3 ?? 0) / 1000).toFixed(1)} cm³ · ${st?.faces ?? 0} 面`);
      } else {
        showGlobalToast(`内核实体构建失败：${res.reason ?? '未知原因'}`);
      }
    } catch (e) {
      setSolidKernel({ available: false, reason: e instanceof Error ? e.message : String(e) });
      showGlobalToast('内核体检失败，请检查后端 8000 端口');
    } finally {
      setSolidKernelBusy(false);
    }
  }, [showGlobalToast]);

  // 当零件含 revolve / sweep / loft / shell 等复杂 3D 特征时，自动拉取后端 OpenCASCADE 精确 B-Rep 三角化网格
  const hasComplexBrep = useMemo(
    () =>
      Boolean(
        part?.features.some(
          (f) => f.enabled && (f.type === 'revolve' || f.type === 'sweep' || f.type === 'loft' || f.type === 'shell'),
        ),
      ),
    [part?.features],
  );
  useEffect(() => {
    if (!hasComplexBrep || solidKernel?.mesh || solidKernelBusy) return;
    void runSolidKernelCheck();
  }, [hasComplexBrep, part?.features.length, solidKernel?.mesh, solidKernelBusy, runSolidKernelCheck]);

  // 零件几何变了 → 旧的内核网格/统计立即作废，避免显示过期实体
  useEffect(() => {
    setSolidKernel(null);
  }, [part]);

  const handleOpenSketchOnPlane = useCallback((plane: SketchPlaneContext | null) => {
    setActiveSketchPlane(plane);
    setSelectedFeatureIds([]);
    setSelectedGeomRefs([]);
    setAiReviewResult(null);
    setCurrentStep(1);
    setSketchMode(true);
    setSketchAnim('enter');
    window.setTimeout(() => setSketchAnim(null), 640);
  }, []);

  // 基准面（平行顶面，任意 Z 高度）→ 用该高度打开 2D 草图
  // 特征树布尔顺序：↑↓ 交换 features 数组顺序（实体构建也是按这个顺序做并/差）
  const handleMoveFeatureOrder = useCallback(
    (fid: string, dir: -1 | 1) => {
      const cur = partRef.current;
      if (!cur) return;
      const i = cur.features.findIndex((f) => f.id === fid);
      if (i < 0) return;
      const j = i + dir;
      if (j < 0 || j >= cur.features.length) return;
      const feats = [...cur.features];
      const [t] = feats.splice(i, 1);
      feats.splice(j, 0, t);
      updatePartWithHistory({ ...cur, features: feats }, `调整特征顺序：${t.name} ${dir < 0 ? '上移' : '下移'}`);
      showGlobalToast(`特征顺序已调整：${t.name} ${dir < 0 ? '上移' : '下移'}`);
    },
    [updatePartWithHistory, showGlobalToast],
  );

  const handleOpenDatumPlaneSketch = useCallback(
    (dp: DatumPlane) => {
      const cur = partRef.current;
      if (!cur) return;
      handleOpenSketchOnPlane(datumPlaneSketchContext(cur, dp));
    },
    [handleOpenSketchOnPlane],
  );

  const handleOpenSketchOnFaceRef = useCallback(
    (faceRef: SelectedGeomRef) => {
      if (!part) return;
      if (faceRef.linked_feature_id) {
        const linked = part.features.find((f) => f.id === faceRef.linked_feature_id);
        if (linked && linked.type === 'hole' && linked.diameter) {
          const r = linked.diameter / 2;
          handleOpenSketchOnPlane({
            id: faceRef.id,
            label: faceRef.label,
            zOffset: -linked.depth,
            boundsX: [linked.x - r, linked.x + r],
            boundsY: [linked.y - r, linked.y + r],
            linkedFeatureId: linked.id,
          });
          return;
        }
        if (linked && (linked.type === 'pocket' || linked.type === 'slot') && linked.length && linked.width) {
          handleOpenSketchOnPlane({
            id: faceRef.id,
            label: faceRef.label,
            zOffset: -linked.depth,
            boundsX: [linked.x - linked.length / 2, linked.x + linked.length / 2],
            boundsY: [linked.y - linked.width / 2, linked.y + linked.width / 2],
            linkedFeatureId: linked.id,
          });
          return;
        }
        if (linked && linked.type === 'boss') {
          const bw = linked.diameter ?? linked.length ?? 20;
          const bh = linked.diameter ?? linked.width ?? 20;
          handleOpenSketchOnPlane({
            id: faceRef.id,
            label: faceRef.label,
            zOffset: linked.depth,
            boundsX: [linked.x - bw / 2, linked.x + bw / 2],
            boundsY: [linked.y - bh / 2, linked.y + bh / 2],
            linkedFeatureId: linked.id,
          });
          return;
        }
      }
      const _fn = faceRef.normal;
      const isSide =
        ['face_front', 'face_back', 'face_left', 'face_right'].includes(faceRef.id) ||
        faceRef.label.includes('侧面') ||
        (Array.isArray(_fn) && _fn.length >= 3 && Math.abs(_fn[2] ?? 1) < 0.5);
      const zOff = faceRef.position && faceRef.position.length >= 3 ? faceRef.position[2] : 0;
      // 每个面的 2D 画板坐标尺寸不同：顶/底 = X×Y；前/后 = X×Z；左/右 = Y×Z
      let planeW = part.length_x;
      let planeH = part.width_y;
      let planeAxes: 'X–Y' | 'X–Z' | 'Y–Z' = 'X–Y';
      if (faceRef.id === 'face_front' || faceRef.id === 'face_back') {
        planeW = part.length_x;
        planeH = part.thickness_z;
        planeAxes = 'X–Z';
      } else if (faceRef.id === 'face_left' || faceRef.id === 'face_right') {
        planeW = part.width_y;
        planeH = part.thickness_z;
        planeAxes = 'Y–Z';
      } else if (isSide) {
        planeW = part.length_x;
        planeH = part.thickness_z;
        planeAxes = 'X–Z';
      }
      handleOpenSketchOnPlane({
        id: faceRef.id,
        label: faceRef.label,
        zOffset: zOff,
        isSideFace: isSide,
        planeWidth: planeW,
        planeHeight: planeH,
        planeAxes,
      });
    },
    [part, handleOpenSketchOnPlane],
  );

  // 2D 草图入口不选面 → 只提示，不直接进；选了面 → 进入该面的草图
  const handleRequestSketchEntry = useCallback(() => {
    if (!part) return;
    const faceRef = selectedGeomRefs.find((r) => r.kind === 'face');
    if (!faceRef) {
      showGlobalToast('请先在 3D 视口点选要画草图的面，再点「2D 草图」；或者直接双击那个面进入。');
      return;
    }
    handleOpenSketchOnFaceRef(faceRef);
  }, [part, selectedGeomRefs, handleOpenSketchOnFaceRef, showGlobalToast]);

  const handleToggleEnableFeature = useCallback(
    (fid: string) => {
      const target = partRef.current?.features.find((f) => f.id === fid);
      updatePartWithHistory(
        (prev) => ({
          ...prev,
          features: prev.features.map((f) => (f.id === fid ? { ...f, enabled: !f.enabled } : f)),
        }),
        `${target?.enabled === false ? '启用' : '暂停'} ${target?.name ?? '特征'}`,
      );
    },
    [updatePartWithHistory],
  );

  const handleDeleteFeature = useCallback(
    (fid: string) => {
      const target = partRef.current?.features.find((f) => f.id === fid);
      updatePartWithHistory(
        (prev) => ({
          ...prev,
          features: prev.features.filter((f) => f.id !== fid),
          // 连带删掉这个特征关联的草图实体（否则2D里会残留一个黄色/绿色幽灵轮廓、点不动）
          sketch_entities: (prev.sketch_entities ?? []).filter((s) => s.linked_feature_id !== fid),
        }),
        `删除特征 ${target?.name ?? fid}`,
      );
      setSelectedFeatureIds((prev) => prev.filter((id) => id !== fid));
      setSelectedGeomRefs((prev) => prev.filter((g) => g.linked_feature_id !== fid));
    },
    [updatePartWithHistory],
  );

  const fetchedEngraveKeysRef = useRef<Set<string>>(new Set());

  // 自动补全缺少矢量笔画的文字雕刻（兼容 AI 对话添加或旧缓存恢复），保证建模/毛坯/工艺 3D 顶面始终实时显示真实文字
  useEffect(() => {
    if (!part) return;
    const missing = part.features.filter(
      (f) =>
        f.type === 'engrave_text' &&
        f.engrave_text &&
        (!f.engrave_strokes || f.engrave_strokes.length === 0),
    );
    if (missing.length === 0) return;

    let cancelled = false;
    missing.forEach((feat) => {
      const key = `${feat.id}_${feat.engrave_text}_${feat.engrave_font_size ?? 10}_${feat.depth}`;
      if (fetchedEngraveKeysRef.current.has(key)) return;
      fetchedEngraveKeysRef.current.add(key);
      previewTextEngrave({
        text: feat.engrave_text || 'NC',
        font_size_mm: feat.engrave_font_size ?? 10,
        depth_mm: feat.depth || 0.3,
      })
        .then((res) => {
          if (cancelled || !res.strokes || res.strokes.length === 0) return;
          setPart((prev) => {
            if (!prev) return prev;
            return {
              ...prev,
              features: prev.features.map((item) =>
                item.id === feat.id
                  ? {
                      ...item,
                      engrave_strokes: res.strokes,
                      length: res.width_mm > 0 ? res.width_mm : item.length,
                      width: res.height_mm > 0 ? res.height_mm : item.width,
                    }
                  : item,
              ),
            };
          });
        })
        .catch(() => {
          // 忽略偶发网络抖动
        });
    });
    return () => {
      cancelled = true;
    };
  }, [part]);

  const handleDeleteStock = useCallback(() => {
    updatePartWithHistory((prev) => ({
      ...prev,
      has_stock: false,
      stock_x: prev.length_x,
      stock_y: prev.width_y,
      stock_z: prev.thickness_z,
      stock_top_allowance: 0,
      features: prev.features.filter((f) => f.type !== 'top_face'),
    }), '切换精料无毛坯');
  }, [updatePartWithHistory]);

  // 「整体清空成全空文档」：删除实体、毛坯、草图、基准面、夹具等，保留当前尺寸设置
  const handleClearAll = useCallback(() => {
    updatePartWithHistory((prev) => ({
      ...prev,
      has_body: false,
      has_stock: false,
      custom_mesh_positions: null,
      features: [],
      sketch_entities: [],
      datum_planes: [],
      fixtures: [],
      edge_fillet: 0,
      edge_chamfer: 0,
      top_fillet: 0,
      corner_fillets: {},
      edge_chamfers: {},
      top_edge_fillets: {},
      sketch_dimensions: [],
    }), '清空全部实体与毛坯（空白建模环境）');
    setSelectedFeatureIds([]);
    setSelectedGeomRefs([]);
    setOverrides([]);
    setAiReviewResult(null);
    setAiReviewApplied(false);
    setAiParamResult(null);
    setAiFx({ token: Date.now(), kind: 'clear' });
    showGlobalToast('已清空全部实体与毛坯 — 现在是空白建模环境');
  }, [updatePartWithHistory, showGlobalToast]);

  const handleDeleteBody = useCallback(() => {
    updatePartWithHistory(
      (prev) => ({
        ...prev,
        has_body: false,
        has_stock: false,
        custom_mesh_positions: null,
        stock_x: prev.length_x,
        stock_y: prev.width_y,
        stock_z: prev.thickness_z,
        stock_top_allowance: 0,
        features: [],
      }),
      '清空实体与毛坯',
    );
    setSelectedFeatureIds([]);
    setSelectedGeomRefs([]);
    setAiReviewResult(null);
    setAiReviewApplied(false);
  }, [updatePartWithHistory]);

  const handleRestoreStock = useCallback(() => {
    updatePartWithHistory((prev) => {
      const hasTop = prev.features.some((f) => f.type === 'top_face');
      const nextFeats = hasTop
        ? prev.features.map((f) => (f.type === 'top_face' ? { ...f, depth: 1.0, enabled: true } : f))
        : [
            {
              id: 'f_top',
              name: '顶面飞面找平',
              type: 'top_face' as const,
              x: prev.length_x / 2,
              y: prev.width_y / 2,
              length: prev.length_x,
              width: prev.width_y,
              depth: 1.0,
              through: false,
              corner_radius: 0,
              hole_strategy: 'auto' as const,
              wall_finish_allowance: 0,
              floor_finish_allowance: 0,
              chamfer: 0,
              enabled: true,
              notes: '重新创建毛坯自动添加顶面飞面',
            },
            ...prev.features,
          ];
      return {
        ...prev,
        has_body: true,
        has_stock: true,
        stock_x: prev.length_x + 4,
        stock_y: prev.width_y + 4,
        stock_z: prev.thickness_z + 1.5,
        stock_top_allowance: 1.0,
        features: nextFeats,
      };
    }, '恢复毛坯');
  }, [updatePartWithHistory]);

  const handleDeleteSketchEntity = useCallback(
    (sid: string) => {
      updatePartWithHistory(
        (prev) => ({
          ...prev,
          sketch_entities: (prev.sketch_entities ?? []).filter((s) => s.id !== sid),
        }),
        '删除草图图元',
      );
    },
    [updatePartWithHistory],
  );

  const handleStartBlankSketch = useCallback(() => {
    setPart((prev) => {
      const matId = prev?.material_id ?? 'a3_steel';
      return {
        id: `part_sketch_${Date.now().toString().slice(-4)}`,
        name: '空白草图新零件',
        source: 'preset',
        part_shape: 'rectangular',
        outline_points: [],
        length_x: 100,
        width_y: 80,
        thickness_z: 20,
        has_body: false,
        has_stock: false,
        stock_shape: 'rectangular',
        stock_x: 100,
        stock_y: 80,
        stock_z: 20,
        stock_top_allowance: 0,
        origin_mode: 'top_center',
        material_id: matId,
        dimensions_verified: true,
        edge_fillet: 0,
        edge_chamfer: 0,
        sketch_entities: [],
        fixtures: [],
        features: [],
      };
    });
    setOverrides([]);
    setSelectedFeatureIds([]);
    setAiReviewResult(null);
    setAiParamResult(null);
    setCurrentStep(1);
    setSketchMode(true);
  }, []);

  const executeNewBlankProject = useCallback(() => {
    const matId = partRef.current?.material_id ?? 'a3_steel';
    const freshBlank: PartModel = {
      id: `part_blank_${Date.now().toString().slice(-4)}`,
      name: '未命名新工程',
      source: 'preset',
      part_shape: 'rectangular',
      outline_points: [],
      length_x: 100,
      width_y: 80,
      thickness_z: 20,
      has_body: false,
      has_stock: false,
      stock_shape: 'rectangular',
      stock_x: 100,
      stock_y: 80,
      stock_z: 20,
      stock_top_allowance: 0,
      origin_mode: 'top_center',
      material_id: matId,
      dimensions_verified: true,
      edge_fillet: 0,
      edge_chamfer: 0,
      sketch_entities: [],
      fixtures: [],
      features: [],
    };
    setPart(freshBlank);
    setPartHistory([]);
    setPartRedoStack([]);
    setOverrides([]);
    setSelectedFeatureIds([]);
    setSelectedGeomRefs([]);
    setAiMessages([]);
    setRecentActions([]);
    setAiReviewResult(null);
    setAiReviewApplied(false);
    setAiParamResult(null);
    setSketchMode(false);
    setActiveSketchPlane(null);
    setCurrentStep(1);
    setHasUnsavedChanges(false);
    showGlobalToast('已新建空白工程，请点击 XY / XZ / YZ 基准面开始画草图');
  }, [showGlobalToast]);

  const handleResetBlank = () => {
    const cur = partRef.current;
    const hasWork =
      hasUnsavedChanges ||
      Boolean(cur && cur.has_body !== false && (cur.features.length > 0 || (cur.sketch_entities?.length ?? 0) > 0));
    if (hasWork) {
      setPendingProjectAction({ kind: 'new' });
      return;
    }
    executeNewBlankProject();
  };

  const handleExportStepTop = async () => {
    if (!part) return;
    try {
      const blob = await exportRealStep(part);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${part.id}.step`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      console.error('导出 STEP 失败:', e);
    }
  };

  const undoSteps = useCallback(
    (steps: number): string[] => {
      const cur = partRef.current;
      const hist = partHistoryRef.current;
      if (!cur || hist.length === 0 || steps <= 0) return [];
      const count = Math.min(steps, hist.length);
      let workingCur = cur;
      const remainingHist = hist.slice(0, hist.length - count);
      const popped = hist.slice(hist.length - count).reverse();
      const redoAdditions: HistorySnapshot[] = [];
      const undoneLabels: string[] = [];

      for (const snap of popped) {
        redoAdditions.push({ part: workingCur, label: snap.label, timestamp: Date.now() });
        workingCur = snap.part;
        undoneLabels.push(snap.label);
      }

      const nextRedo = [...partRedoStackRef.current, ...redoAdditions].slice(-30);
      partHistoryRef.current = remainingHist;
      partRedoStackRef.current = nextRedo;
      setPartHistory(remainingHist);
      setPartRedoStack(nextRedo);
      setPart(workingCur);
      setAiReviewResult(null);
      setAiReviewApplied(false);
      recordAction(`撤销：${undoneLabels.join('、')}`);
      return undoneLabels;
    },
    [recordAction],
  );

  const redoSteps = useCallback(
    (steps: number): string[] => {
      const cur = partRef.current;
      const redo = partRedoStackRef.current;
      if (!cur || redo.length === 0 || steps <= 0) return [];
      const count = Math.min(steps, redo.length);
      let workingCur = cur;
      const remainingRedo = redo.slice(0, redo.length - count);
      const popped = redo.slice(redo.length - count).reverse();
      const histAdditions: HistorySnapshot[] = [];
      const redoneLabels: string[] = [];

      for (const snap of popped) {
        histAdditions.push({ part: workingCur, label: snap.label, timestamp: Date.now() });
        workingCur = snap.part;
        redoneLabels.push(snap.label);
      }

      const nextHist = [...partHistoryRef.current, ...histAdditions].slice(-30);
      partHistoryRef.current = nextHist;
      partRedoStackRef.current = remainingRedo;
      setPartHistory(nextHist);
      setPartRedoStack(remainingRedo);
      setPart(workingCur);
      setAiReviewResult(null);
      setAiReviewApplied(false);
      recordAction(`重做：${redoneLabels.join('、')}`);
      return redoneLabels;
    },
    [recordAction],
  );

  const rollbackToKeyword = useCallback(
    (keyword: string): string[] | null => {
      const clean = keyword.replace(/[「」『』"'`]/g, '').trim();
      if (!clean) return null;
      const hist = partHistoryRef.current;
      for (let i = hist.length - 1; i >= 0; i--) {
        if (hist[i].label.includes(clean)) {
          return undoSteps(hist.length - i);
        }
      }
      return null;
    },
    [undoSteps],
  );

  const tryHandleLocalUndoIntent = useCallback(
    (rawPrompt: string, channel: 'model' | 'selection' | 'sketch'): { handled: boolean; reply: string } => {
      const prompt = rawPrompt.trim();
      if (!prompt) return { handled: false, reply: '' };

      // 含选择性保留词（如“把刚才的孔删掉，但保留槽 / 只撤孔别动其它”）交由 LLM 精确处理，不整栈回退
      const selectiveMarkers = /(?:但保留|保留后面|别动|不要动|改成|改回|改为|只删|只去掉)/;
      if (selectiveMarkers.test(prompt)) {
        return { handled: false, reply: '' };
      }

      const redoMatch = prompt.match(
        /^(?:请|帮我)?(?:重做|恢复撤销|恢复刚才撤销|取消撤销|redo)(?:\s*(?:上一步|这一步|刚才那步|([一两二三四五六]|\d+)\s*步))?[。！!]?$/i,
      );
      if (redoMatch) {
        const cnt = parseChineseCount(redoMatch[1]);
        const labels = redoSteps(cnt);
        const reply = labels.length > 0 ? `已重做：${labels.join('、')}` : '当前没有可重做的操作';
        appendAIMessage({ role: 'user', text: prompt, channel });
        appendAIMessage({ role: 'assistant', text: reply, provider: '历史引擎', channel });
        showGlobalToast(reply);
        return { handled: true, reply };
      }

      const rollbackToMatch = prompt.match(/(?:退回|回滚|撤回|恢复)到(.+?)(?:之?前|以前|那一步)/);
      if (rollbackToMatch) {
        const kw = rollbackToMatch[1].replace(/^(?:刚才的|刚才|上次的|上次|上个|那个)/, '').trim();
        const labels = rollbackToKeyword(kw);
        if (labels && labels.length > 0) {
          const reply = `已回滚 ${labels.length} 步（含：${labels.slice(0, 2).join('、')}）`;
          appendAIMessage({ role: 'user', text: prompt, channel });
          appendAIMessage({ role: 'assistant', text: reply, provider: '历史引擎', channel });
          showGlobalToast(reply);
          return { handled: true, reply };
        }
      }

      const pureUndoMatch = prompt.match(
        /^(?:请|帮我|把)?(?:撤销|撤回|退回|回退|回到上一步|取消上一步|不要刚才那个|不要上一步|算了不要了|undo)(?:\s*(?:最近|前|这)?\s*([一两二三四五六]|\d+)\s*步|\s*(?:上一步|这一步|刚才那步|那一步|上个|刚才|那个))?(?:操作|修改|一步)?[。！!]?$/i,
      );
      if (pureUndoMatch) {
        const cnt = parseChineseCount(pureUndoMatch[1]);
        const labels = undoSteps(cnt);
        const reply = labels.length > 0 ? `已撤销：${labels.join('、')}` : '当前没有可撤销的操作';
        appendAIMessage({ role: 'user', text: prompt, channel });
        appendAIMessage({ role: 'assistant', text: reply, provider: '历史引擎', channel });
        showGlobalToast(reply);
        return { handled: true, reply };
      }

      // “撤销刚才的/上次的 XXX”：若最近一步快照恰好命中该关键词，立即 1 步撤销；否则交给 AI 选择性修改
      const targetedUndoMatch = prompt.match(/^(?:请|帮我)?(?:撤销|撤回|取消)(?:刚才的|刚才|上次的|上次|上一步的)(.+)$/);
      if (targetedUndoMatch) {
        const kw = targetedUndoMatch[1].replace(/[。！!]/g, '').trim();
        const hist = partHistoryRef.current;
        const latest = hist[hist.length - 1];
        if (latest && kw && latest.label.includes(kw)) {
          const labels = undoSteps(1);
          const reply = `已撤销：${labels.join('、')}`;
          appendAIMessage({ role: 'user', text: prompt, channel });
          appendAIMessage({ role: 'assistant', text: reply, provider: '历史引擎', channel });
          showGlobalToast(reply);
          return { handled: true, reply };
        }
      }

      return { handled: false, reply: '' };
    },
    [undoSteps, redoSteps, rollbackToKeyword, appendAIMessage, showGlobalToast],
  );

  const handleUndoPart = useCallback(() => {
    const labels = undoSteps(1);
    if (labels.length > 0) showGlobalToast(`已撤销：${labels[0]}`);
  }, [undoSteps, showGlobalToast]);

  const handleRedoPart = useCallback(() => {
    const labels = redoSteps(1);
    if (labels.length > 0) showGlobalToast(`已重做：${labels[0]}`);
  }, [redoSteps, showGlobalToast]);

  const chatHistoryTurns = useMemo<AIChatTurn[]>(
    () =>
      aiMessages.slice(-10).map((m) => ({
        role: m.role,
        content: m.text,
      })),
    [aiMessages],
  );

  const handleReviewOrModify = async (prompt: string, mode: 'review' | 'modify') => {
    if (!part || (selectedFeatureIds.length === 0 && selectedGeomRefs.length === 0)) return;
    if (mode === 'modify' && prompt.trim()) {
      const localRes = tryHandleLocalUndoIntent(prompt, 'selection');
      if (localRes.handled) {
        return;
      }
    }

    const selLabels = [
      ...selectedGeomRefs.slice(0, 2).map((g) => g.label),
      ...selectedFeatures.slice(0, 2).map((f) => f.name),
    ].join('、');
    const userDisplay = prompt.trim() || '审查所选部位工艺';

    setAiReviewLoading(true);
    try {
      const res = await reviewFeaturesWithAI({
        part,
        selected_feature_ids: selectedFeatureIds,
        selected_geom_refs: selectedGeomRefs,
        user_prompt: prompt,
        mode,
        machine_id: machineId,
        tool_change_mode: toolChangeMode,
        tools,
        ai_config: aiConfig,
        chat_history: chatHistoryTurns,
        recent_actions: recentActionsRef.current.slice(-10),
        current_overrides: overrides,
        current_operations: plan?.operations ?? [],
      });

      appendAIMessage({
        role: 'user',
        text: selLabels ? `[${selLabels}] ${userDisplay}` : userDisplay,
        channel: 'selection',
      });

      if ((res.undo_steps ?? 0) > 0) {
        const labels = undoSteps(res.undo_steps || 1);
        const msg = labels.length > 0 ? `已撤销：${labels.join('、')}` : '当前没有可撤销的操作';
        appendAIMessage({ role: 'assistant', text: msg, provider: res.provider_label, channel: 'selection' });
        showGlobalToast(msg);
        return;
      }
      if ((res.redo_steps ?? 0) > 0) {
        const labels = redoSteps(res.redo_steps || 1);
        const msg = labels.length > 0 ? `已重做：${labels.join('、')}` : '当前没有可重做的操作';
        appendAIMessage({ role: 'assistant', text: msg, provider: res.provider_label, channel: 'selection' });
        showGlobalToast(msg);
        return;
      }

      const patchRisk = assessPatchRisk(res.patches, part, plan);
      if (mode === 'modify' && autoApplyAI && res.patches.length > 0 && patchRisk.level !== 'high') {
        const compact = res.patches.slice(0, 2).map(formatPatchCompact).join(' · ');
        const deletedIds = new Set(
          res.patches.filter((p) => p.target_scope === 'delete_feature').map((p) => p.feature_id),
        );
        const partPatches = res.patches.filter((p) => p.target_scope !== 'override');
        if (partPatches.length > 0) {
          updatePartWithHistory((cur) => applyPatchesToPart(cur, partPatches), `AI修改：${compact}`);
        }
        applyOverridePatches(res.patches);
        if (deletedIds.size > 0) {
          setSelectedFeatureIds((prev) => prev.filter((id) => !deletedIds.has(id)));
          setSelectedGeomRefs((prev) =>
            prev.filter((g) => !g.linked_feature_id || !deletedIds.has(g.linked_feature_id)),
          );
        }
        setAiReviewResult({
          ...res,
          summary: compact || res.summary,
        });
        setAiReviewApplied(true);
        appendAIMessage({
          role: 'assistant',
          text: compact || res.summary,
          provider: res.provider_label,
          channel: 'selection',
        });
        showGlobalToast(`已直接生效：${compact || res.summary}`);
      } else {
        setAiReviewResult(res);
        setAiReviewApplied(false);
        appendAIMessage({
          role: 'assistant',
          text:
            patchRisk.level === 'high'
              ? `${res.summary}（高风险：已暂停自动应用，请确认）`
              : res.summary,
          provider: res.provider_label,
          channel: 'selection',
        });
      }
    } catch (e) {
      console.error('AI 部位审查失败:', e);
      showGlobalToast('AI 请求失败，请重试');
    } finally {
      setAiReviewLoading(false);
    }
  };

  const applyOverridePatches = (patches: FeaturePatch[]) => {
    const ovPatches = patches.filter((p) => p.target_scope === 'override');
    if (ovPatches.length === 0) return;
    setOverrides((prev) => {
      const map = new Map(prev.map((o) => [o.feature_id, o]));
      for (const p of ovPatches) {
        const cur = map.get(p.feature_id) ?? { feature_id: p.feature_id };
        map.set(p.feature_id, { ...cur, [p.field]: p.new_value } as unknown as OperationOverride);
      }
      return Array.from(map.values());
    });
  };

  const handleApplyPatches = (patches: FeaturePatch[]) => {
    if (!part || patches.length === 0) return;
    const risk = assessPatchRisk(patches, part, plan);
    if (risk.level === 'high') {
      const ok = window.confirm(
        'AI 修改需要人工确认（高风险）\n\n' +
          risk.reasons.map((r) => '· ' + r).join('\n') +
          '\n\n确定应用这 ' +
          patches.length +
          ' 条修改吗？',
      );
      if (!ok) return;
    }
    const compact = patches.slice(0, 2).map(formatPatchCompact).join(' · ');
    const deletedIds = new Set(
      patches.filter((p) => p.target_scope === 'delete_feature').map((p) => p.feature_id),
    );
    const partPatches = patches.filter((p) => p.target_scope !== 'override');
    if (partPatches.length > 0) {
      updatePartWithHistory((cur) => applyPatchesToPart(cur, partPatches), `AI修改：${compact}`);
    }
    applyOverridePatches(patches);
    if (deletedIds.size > 0) {
      setSelectedFeatureIds((prev) => prev.filter((id) => !deletedIds.has(id)));
      setSelectedGeomRefs((prev) =>
        prev.filter((g) => !g.linked_feature_id || !deletedIds.has(g.linked_feature_id)),
      );
    }
    setAiReviewApplied(true);
    setAiFx({ token: Date.now(), kind: 'op' });
    showGlobalToast(`已生效：${compact}`);
  };

  const handleApplyAgentResult = (res: AgentPlanResponse) => {
    updatePartWithHistory(res.part, `AI Agent 方案：${res.summary.slice(0, 24)}`);
    setOverrides(res.overrides);
    const s = res.suggested_settings;
    if (s) {
      setUseArcs(s.use_arcs);
      setUseLineNumbers(s.use_line_numbers);
      setUseHsmSmoothing(s.use_hsm_smoothing);
      setIncludeFlipSetup(s.include_flip_setup);
      setWorkRotationDeg(s.work_rotation_deg);
      setIncludeDryRunTrace(s.include_dry_run_trace);
      setIncludeSoftJawFixture(s.include_soft_jaw_fixture);
      setMinimizeToolChanges(s.minimize_tool_changes);
      setCutAggressiveness(s.cut_aggressiveness);
      setToolChangeMode(s.tool_change_mode);
    }
    setSelectedFeatureIds([]);
    setSelectedGeomRefs([]);
    setAiReviewResult(null);
    setAgentDialogOpen(false);
    showGlobalToast(`已应用 AI Agent 方案（${res.rounds} 轮）`);
  };

  const handleApplyGlobalCommand = (res: GlobalCommandResponse) => {
    if (res.machine_id) {
      const found = [...machines, ...customMachines].find((m) => m.id === res.machine_id);
      if (found) {
        setMachineId(found.id);
        setToolChangeMode(found.default_tool_change_mode);
        setMachineOverride({});
        setAiParamResult(null);
      }
    }
    if (res.updated_part) {
      updatePartWithHistory(
        res.updated_part,
        res.scale_factor ? `AI 全局：模型等比缩放 ×${res.scale_factor}` : 'AI 全局：更新模型/材料',
      );
    } else if (res.material_id && part) {
      updatePartWithHistory({ ...part, material_id: res.material_id }, 'AI 全局：切换材料');
    }
    const s = res.settings;
    if (s) {
      setUseArcs(s.use_arcs);
      setUseLineNumbers(s.use_line_numbers);
      setUseHsmSmoothing(s.use_hsm_smoothing);
      setIncludeFlipSetup(s.include_flip_setup);
      setWorkRotationDeg(s.work_rotation_deg);
      setIncludeDryRunTrace(s.include_dry_run_trace);
      setIncludeSoftJawFixture(s.include_soft_jaw_fixture);
      setMinimizeToolChanges(s.minimize_tool_changes);
      setCutAggressiveness(s.cut_aggressiveness);
      setToolChangeMode(s.tool_change_mode);
    }
    if (res.updated_tools) setTools(res.updated_tools);
    if (res.overrides) setOverrides(res.overrides);
    if ((res.undo_steps ?? 0) > 0) {
      undoSteps(res.undo_steps ?? 0);
    } else if ((res.redo_steps ?? 0) > 0) {
      redoSteps(res.redo_steps ?? 0);
    }
    if (res.export_action === 'step') {
      void handleExportStepTop();
    } else if (res.export_action === 'gcode') {
      handleSelectTab(5);
    } else if (res.goto_step) {
      handleSelectTab(res.goto_step);
    }
    setGlobalAiOpen(false);
    showGlobalToast(res.warnings?.length ? `已应用全局 AI 调整（注意 ${res.warnings.length} 条行程/安全预警）` : '已应用全局 AI 调整');
  };


  // 3D 主工作区全套快捷键（支持 Windows Ctrl 与 macOS ⌘ Command + Z/Y/A/C/V/X/D/Del/Esc）
  useEffect(() => {
    const isEditable = (el: EventTarget | null): boolean => {
      const node = el as HTMLElement | null;
      if (!node) return false;
      const tag = node.tagName;
      return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || node.isContentEditable;
    };

    const clonePastedFeatures = (list: FeatureItem[], offsetMm: number, lxMax: number, lyMax: number): FeatureItem[] => {
      const ts = Date.now().toString().slice(-5);
      return list.map((f, idx) => ({
        ...f,
        id: `f_cp_${ts}_${idx}`,
        name: f.name.endsWith('副本') ? f.name : `${f.name} 副本`,
        x: Math.round(Math.min(Math.max(4, lxMax - 4), Math.max(4, f.x + offsetMm)) * 100) / 100,
        y: Math.round(Math.min(Math.max(4, lyMax - 4), Math.max(4, f.y + offsetMm)) * 100) / 100,
      }));
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (sketchMode || aiDialogOpen || toolDialogOpen || agentDialogOpen || globalAiOpen) return;
      if (isEditable(e.target) || isEditable(document.activeElement)) return;
      const curPart = partRef.current;
      if (!curPart) return;

      const mod = e.metaKey || e.ctrlKey;
      const key = e.key.toLowerCase();

      if (mod) {
        if (key === 'z') {
          e.preventDefault();
          if (e.shiftKey) {
            if (partRedoStack.length > 0) handleRedoPart();
          } else if (partHistory.length > 0) {
            handleUndoPart();
          }
          return;
        }
        if (key === 'y') {
          e.preventDefault();
          if (partRedoStack.length > 0) handleRedoPart();
          return;
        }
        if (key === 'a') {
          e.preventDefault();
          const ids = curPart.features.filter((f) => f.type !== 'top_face').map((f) => f.id);
          setSelectedGeomRefs([]);
          setSelectedFeatureIds(ids);
          showGlobalToast(ids.length > 0 ? `已全选 ${ids.length} 个加工特征` : '当前零件暂无可选择特征');
          return;
        }
        if (key === 'c') {
          const picked = curPart.features.filter(
            (f) => selectedFeatureIds.includes(f.id) && f.type !== 'top_face',
          );
          if (picked.length === 0) return;
          e.preventDefault();
          featureClipboardRef.current = picked.map((f) => ({ ...f }));
          featurePasteCountRef.current = 0;
          showGlobalToast(`已复制 ${picked.length} 个特征`);
          return;
        }
        if (key === 'x') {
          const picked = curPart.features.filter(
            (f) => selectedFeatureIds.includes(f.id) && f.type !== 'top_face',
          );
          if (picked.length === 0) return;
          e.preventDefault();
          featureClipboardRef.current = picked.map((f) => ({ ...f }));
          featurePasteCountRef.current = 0;
          const delIds = new Set(picked.map((p) => p.id));
          updatePartWithHistory(
            (prev) => ({
              ...prev,
              features: prev.features.filter((f) => !delIds.has(f.id)),
            }),
            `剪切 ${picked.length} 个特征`,
          );
          setSelectedFeatureIds([]);
          showGlobalToast(`已剪切 ${picked.length} 个特征`);
          return;
        }
        if (key === 'v') {
          if (featureClipboardRef.current.length === 0) return;
          e.preventDefault();
          featurePasteCountRef.current += 1;
          const pasted = clonePastedFeatures(
            featureClipboardRef.current,
            featurePasteCountRef.current * 12,
            curPart.length_x,
            curPart.width_y,
          );
          updatePartWithHistory(
            (prev) => ({
              ...prev,
              has_body: true,
              features: [...prev.features, ...pasted],
            }),
            `粘贴 ${pasted.length} 个特征`,
          );
          setSelectedGeomRefs([]);
          setSelectedFeatureIds(pasted.map((p) => p.id));
          showGlobalToast(`已粘贴 ${pasted.length} 个特征`);
          return;
        }
        if (key === 'd') {
          const picked = curPart.features.filter(
            (f) => selectedFeatureIds.includes(f.id) && f.type !== 'top_face',
          );
          if (picked.length === 0) return;
          e.preventDefault();
          const duped = clonePastedFeatures(picked, 12, curPart.length_x, curPart.width_y);
          updatePartWithHistory(
            (prev) => ({
              ...prev,
              features: [...prev.features, ...duped],
            }),
            `复制生成 ${duped.length} 个特征`,
          );
          setSelectedFeatureIds(duped.map((p) => p.id));
          showGlobalToast(`已复制生成 ${duped.length} 个特征`);
          return;
        }
        return;
      }

      if (e.key === 'Escape') {
        setSelectedFeatureIds([]);
        setSelectedGeomRefs([]);
        setAiReviewResult(null);
        setAiReviewApplied(false);
      } else if (e.key === 'Backspace' || e.key === 'Delete') {
        const delIds = new Set(
          curPart.features
            .filter((f) => selectedFeatureIds.includes(f.id) && f.type !== 'top_face')
            .map((f) => f.id),
        );
        if (delIds.size === 0) return;
        e.preventDefault();
        updatePartWithHistory(
          (prev) => ({
            ...prev,
            features: prev.features.filter((f) => !delIds.has(f.id)),
            sketch_entities: (prev.sketch_entities ?? []).filter(
              (se) => !se.linked_feature_id || !delIds.has(se.linked_feature_id),
            ),
          }),
          `删除 ${delIds.size} 个特征`,
        );
        setSelectedFeatureIds([]);
        showGlobalToast(`已删除 ${delIds.size} 个特征`);
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    sketchMode,
    aiDialogOpen,
    toolDialogOpen,
    selectedFeatureIds,
    partHistory.length,
    partRedoStack.length,
    handleUndoPart,
    handleRedoPart,
    updatePartWithHistory,
    showGlobalToast,
  ]);

  const handleSaveAIConfig = (cfg: AIProviderConfig) => {
    setAiConfig(cfg);
    try {
      localStorage.setItem('aicnc_ai_config_v2', JSON.stringify(cfg));
    } catch {
      // ignore
    }
  };

  const handleChangeMachine = (machine: MachineProfile) => {
    setMachineId(machine.id);
    setMachineOverride({});
    setToolChangeMode(machine.default_tool_change_mode);
    setAiParamResult(null);
  };

  const runAIOptimizeParams = async (targetPart: PartModel) => {
    setAiParamLoading(true);
    try {
      const res = await optimizeParamsWithAI({
        part: targetPart,
        machine_id: machineId,
        machine_override: machineOverride,
        cut_aggressiveness: cutAggressiveness,
        tools,
        ai_config: aiConfig,
      });
      setAiParamResult(res);
      if (res.overrides.length > 0) {
        handleApplyAIOptimizeParams(res.overrides);
        recordAction(`AI 自动应用 ${res.overrides.length} 道保守切削参数`);
        showGlobalToast(`已直接应用 ${res.overrides.length} 道工序保守切削参数`);
      }
    } catch (e) {
      console.error('AI 自动配参失败:', e);
    } finally {
      setAiParamLoading(false);
    }
  };

  const handleAddSuggestedTool = (st: any) => {
    setTools((prev) => {
      const maxN = prev.reduce((m, t) => Math.max(m, t.t_number || 0), 0) + 1;
      const id = `ai_t_${Date.now()}_${maxN}`;
      const nt = {
        ...st,
        id,
        t_number: maxN,
        enabled: true,
        spindle_direction: 'M03',
        notes: st.reason || 'AI 建议补充的刀',
      };
      return [...prev, nt as any];
    });
    showGlobalToast(`已添加 ${st.name}，刀路会按新刀重新计算`);
  };

  // 注意：这个函数会被直接当作 onClick={...} 回调（React 会把 MouseEvent 传进来）
  // → 不能带参数、不能把第一个参数当 part！（v0.9.69 曾经这么干 → JSON.stringify 循环引用报错）
  const handleRequestAIOptimizeParams = async () => {
    if (!part) return;
    await runAIOptimizeParams(part);
  };

  const handleApplyAIOptimizeParams = (newOvs: OperationOverride[]) => {
    setOverrides((prev) => {
      const map = new Map(prev.map((o) => [o.feature_id, o]));
      for (const ov of newOvs) {
        map.set(ov.feature_id, { ...(map.get(ov.feature_id) ?? { feature_id: ov.feature_id }), ...ov });
      }
      return Array.from(map.values());
    });
  };

  const handleChangeOrigin = (mode: OriginMode) => {
    if (!part || part.origin_mode === mode) return;
    updatePartWithHistory((prev) => ({ ...prev, origin_mode: mode }), `切换 G54 原点：${mode}`);
  };

  const handleUpdateOverride = (ov: OperationOverride) => {
    setOverrides((prev) => {
      const exists = prev.some((item) => item.feature_id === ov.feature_id);
      if (exists) {
        return prev.map((item) => (item.feature_id === ov.feature_id ? ov : item));
      }
      return [...prev, ov];
    });
  };

  const handleDownloadZip = async () => {
    if (!part) return;
    const skippedOps = (plan?.operations ?? []).filter((o) => o.skipped);
    if (skippedOps.length > 0) {
      const ok = window.confirm(
        `⚠ 有 ${skippedOps.length} 道工序已跳过（无法按模型加工，不会出现在 G 代码里）：\n` +
          skippedOps.map((o) => `· ${o.feature_name}：${o.skip_reason || o.messages[0] || '无法加工'}`).join('\n') +
          '\n\n仍要导出其余工序吗？',
      );
      if (!ok) return;
    }
    const activeCustomMachine = customMachines.find((m) => m.id === machineId) ?? null;
    const blob = await exportZipBundle({
      part,
      machine_id: machineId,
      custom_machine: activeCustomMachine,
      machine_override: machineOverride,
      tool_change_mode: toolChangeMode,
      cut_aggressiveness: cutAggressiveness,
      minimize_tool_changes: minimizeToolChanges,
      use_arcs: useArcs,
      use_line_numbers: useLineNumbers,
      use_hsm_smoothing: useHsmSmoothing,
      include_flip_setup: includeFlipSetup,
      work_rotation_deg: workRotationDeg,
      include_dry_run_trace: includeDryRunTrace,
      include_soft_jaw_fixture: includeSoftJawFixture,
      tools,
      overrides,
      global_cut: globalCut,
      custom_gcode: customGcode,
      post_config: postConfig,
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${part.id}_${machineId}_gcode.zip`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handlePrintSetupSheet = async () => {
    if (!part) return;
    const activeCustomMachine = customMachines.find((m) => m.id === machineId) ?? null;
    const htmlText = await exportSetupSheetHtml({
      part,
      machine_id: machineId,
      custom_machine: activeCustomMachine,
      machine_override: machineOverride,
      tool_change_mode: toolChangeMode,
      cut_aggressiveness: cutAggressiveness,
      minimize_tool_changes: minimizeToolChanges,
      use_arcs: useArcs,
      use_line_numbers: useLineNumbers,
      use_hsm_smoothing: useHsmSmoothing,
      include_flip_setup: includeFlipSetup,
      work_rotation_deg: workRotationDeg,
      include_dry_run_trace: includeDryRunTrace,
      include_soft_jaw_fixture: includeSoftJawFixture,
      tools,
      overrides,
      global_cut: globalCut,
      custom_gcode: customGcode,
      post_config: postConfig,
    });
    const win = window.open('', '_blank');
    if (win) {
      win.document.write(htmlText);
      win.document.close();
    }
  };

  const launchTour = () => {
    localStorage.setItem('aicnc_tour_seen', '1');
    startOnboardingTour({
      onGoToStep: (s) => setCurrentStep(s),
      onDemoSelectFeatures: () => {
        if (part) {
          const demoIds = part.features
            .filter((f) => f.type === 'pocket' || f.type === 'hole' || f.type === 'contour')
            .slice(0, 1)
            .map((f) => f.id);
          setSelectedFeatureIds(demoIds);
        }
      },
    });
  };

  const handleSelectTab = useCallback((s: number) => {
    setCurrentStep(s);
    if (s !== 1) setSketchMode(false);
    if (s === 4) {
      setSelectedFeatureIds([]);
      setSelectedGeomRefs([]);
      setAiReviewResult(null);
      // 每次进入「仿真与体检」一律从 0% 完整毛坯首刀进刀前开始，绝不跳过第一刀！
      setSimProgress(0);
      setSimPlaying(true);
    } else {
      setSimPlaying(false);
    }
  }, []);

  const handleQuickToggleSim = useCallback(() => {
    if (currentStep !== 4) {
      setCurrentStep(4);
      setSelectedFeatureIds([]);
      setAiReviewResult(null);
      setSimProgress(0);
      setSimPlaying(true);
      return;
    }
    setSimPlaying((v) => {
      if (!v && getSimProgress() >= 0.99) setSimProgress(0);
      return !v;
    });
  }, [currentStep]);

  if (bootLoading) {
    return (
      <div className="h-full flex items-center justify-center bg-[#dfe5ee] text-slate-700 text-xs gap-2">
        <Loader2 className="w-4 h-4 animate-spin text-[#2563eb]" />
        <span>正在初始化 OpenCASCADE 几何内核与 CNC 工艺引擎...</span>
      </div>
    );
  }

  if (bootError || !part) {
    return (
      <div className="h-full flex items-center justify-center bg-[#dfe5ee] p-6">
        <div className="max-w-md rounded-md border border-red-200 bg-white p-5 shadow-sm text-xs text-slate-700 space-y-2">
          <div className="font-semibold text-red-700 text-sm">后端连接失败</div>
          <p>{bootError}</p>
        </div>
      </div>
    );
  }

  const activeStepDef = STEPS.find((s) => s.num === currentStep) ?? STEPS[0];
  const handleAddCustomMachine = (m: MachineProfile) => {
    setCustomMachines((prev) => [...prev, m]);
    setMachineId(m.id);
    setToolChangeMode(m.default_tool_change_mode);
    setMachineOverride({});
    setAiParamResult(null);
    showGlobalToast(`已保存并切换到「${m.short_name}」`);
  };

  const handleDeleteCustomMachine = (id: string) => {
    setCustomMachines((prev) => prev.filter((m) => m.id !== id));
    if (machineId === id) {
      const fallback = machines[0];
      if (fallback) {
        setMachineId(fallback.id);
        setToolChangeMode(fallback.default_tool_change_mode);
        setMachineOverride({});
      }
    }
    showGlobalToast('已删除自定义机床');
  };

  const handleUpdateCustomMachine = (m: MachineProfile) => {
    setCustomMachines((prev) => prev.map((x) => (x.id === m.id ? m : x)));
    if (machineId === m.id) {
      setToolChangeMode(m.default_tool_change_mode);
      setMachineOverride({});
      setAiParamResult(null);
    }
    showGlobalToast(`已更新「${m.short_name}」`);
  };

  const handleSaveProject = async (): Promise<boolean> => {
    if (!part) return false;
    const payload: SavedWorkspace = {
      part,
      machineId,
      customMachines,
      machineOverride,
      toolChangeMode,
      cutAggressiveness,
      minimizeToolChanges,
      tools,
      overrides,
      globalCut,
      customGcode,
      currentStep,
      useArcs,
      useLineNumbers,
      useHsmSmoothing,
      includeFlipSetup,
      workRotationDeg,
      includeDryRunTrace,
      includeSoftJawFixture,
      aiMessages,
      recentActions,
      autoApplyAI,
    };
    const jsonText = JSON.stringify(payload, null, 2);
    const filename = `${(part.name || 'aicnc_project').replace(/[\\/:*?"<>|]/g, '_')}.aicnc.json`;

    const picker = (
      window as unknown as {
        showSaveFilePicker?: (opts?: {
          suggestedName?: string;
          types?: Array<{ description: string; accept: Record<string, string[]> }>;
        }) => Promise<{
          name: string;
          createWritable: () => Promise<{ write: (data: string) => Promise<void>; close: () => Promise<void> }>;
        }>;
      }
    ).showSaveFilePicker;

    if (typeof picker === 'function') {
      try {
        const handle = await picker({
          suggestedName: filename,
          types: [{ description: '智铣工坊工程文件', accept: { 'application/json': ['.aicnc.json', '.json'] } }],
        });
        const writable = await handle.createWritable();
        await writable.write(jsonText);
        await writable.close();
        setHasUnsavedChanges(false);
        showGlobalToast(`已保存工程文件：${handle.name}`);
        return true;
      } catch (err) {
        if ((err as { name?: string })?.name === 'AbortError') {
          return false;
        }
        showGlobalToast('保存工程文件失败，请重试');
        return false;
      }
    }

    const blob = new Blob([jsonText], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
    setHasUnsavedChanges(false);
    showGlobalToast(`已发起下载「${filename}」，请在浏览器确认保存位置`);
    return true;
  };
  handleSaveProjectRef.current = handleSaveProject;

  const executeLoadProject = async (file: File) => {
    try {
      const text = await file.text();
      const data = JSON.parse(text) as SavedWorkspace;
      if (!data || !data.part) {
        showGlobalToast('工程文件格式无效，未找到零件数据');
        return;
      }
      setPart(inferHasBody(data.part));
      setPartHistory([]);
      setPartRedoStack([]);
      if (Array.isArray(data.customMachines)) setCustomMachines(data.customMachines);
      if (data.machineId) setMachineId(data.machineId);
      if (data.machineOverride) setMachineOverride(data.machineOverride);
      if (data.toolChangeMode) setToolChangeMode(data.toolChangeMode);
      if (data.cutAggressiveness) setCutAggressiveness(data.cutAggressiveness);
      if (typeof data.minimizeToolChanges === 'boolean') setMinimizeToolChanges(data.minimizeToolChanges);
      if (Array.isArray(data.tools) && data.tools.length > 0) setTools(data.tools);
      if (Array.isArray(data.overrides)) setOverrides(data.overrides);
      if (data.globalCut) setGlobalCut(data.globalCut);
      if (data.customGcode) setCustomGcode(data.customGcode);
      if (typeof data.useArcs === 'boolean') setUseArcs(data.useArcs);
      if (typeof data.useLineNumbers === 'boolean') setUseLineNumbers(data.useLineNumbers);
      if (typeof data.useHsmSmoothing === 'boolean') setUseHsmSmoothing(data.useHsmSmoothing);
      if (typeof data.includeFlipSetup === 'boolean') setIncludeFlipSetup(data.includeFlipSetup);
      if (typeof data.workRotationDeg === 'number') setWorkRotationDeg(data.workRotationDeg);
      if (typeof data.includeDryRunTrace === 'boolean') setIncludeDryRunTrace(data.includeDryRunTrace);
      if (typeof data.includeSoftJawFixture === 'boolean') setIncludeSoftJawFixture(data.includeSoftJawFixture);
      if (Array.isArray(data.aiMessages)) setAiMessages(data.aiMessages);
      if (Array.isArray(data.recentActions)) setRecentActions(data.recentActions);
      if (typeof data.autoApplyAI === 'boolean') setAutoApplyAI(data.autoApplyAI);
      setSelectedFeatureIds([]);
      setSelectedGeomRefs([]);
      setSketchMode(false);
      setActiveSketchPlane(null);
      setCurrentStep(1);
      setHasUnsavedChanges(false);
      showGlobalToast(`已加载工程「${data.part.name}」`);
    } catch (err) {
      console.warn('[AICNC] 读取工程文件失败:', err);
      showGlobalToast('读取工程文件失败，请确认是有效的 .aicnc.json 文件');
    }
  };

  const handleLoadProject = (file: File) => {
    if (hasUnsavedChanges) {
      setPendingProjectAction({ kind: 'load', file });
      return;
    }
    void executeLoadProject(file);
  };

  const effSpindleKw = machineOverride.spindle_kw ?? plan?.machine.spindle_kw;
  // 清晰视图分离：建模/装夹=纯粹CAD，工艺/导出=清晰刀路总览，仿真=独立实时切削仿真
  const viewMode: ViewportMode =
    currentStep === 4 ? 'simulate' : currentStep === 3 || currentStep === 5 ? 'toolpath' : 'model';

  return (
    <div className="h-full flex flex-col bg-[#dfe5ee] overflow-hidden">
      {/* 顶部深石墨精密工作站顶栏（点哪个切哪个，不再强制步骤向导） */}
      <TopStepperBar
        stepStatus={{
          1: part?.features.some((f) => f.enabled) ? 'ok' : undefined,
          3: plan?.operations.some((o) => o.status === 'error' && !o.skipped)
            ? 'error'
            : plan?.operations.some((o) => o.status === 'warn' || o.skipped)
              ? 'warn'
              : plan?.operations.length
                ? 'ok'
                : undefined,
          4: plan?.safety_checks.some((c) => c.status === 'error')
            ? 'error'
            : plan?.safety_checks.some((c) => c.status === 'warn')
              ? 'warn'
              : plan?.safety_checks.length
                ? 'ok'
                : undefined,
          5: plan?.gcode_files.length ? 'ok' : undefined,
        }}
        partName={part.name}
        cadKernelName={cadKernelName}
        currentStep={currentStep}
        onSelectStep={handleSelectTab}
        aiConfig={aiConfig}
        serverAIStatus={serverAIStatus}
        toolCount={tools.length}
        enabledToolCount={tools.filter((t) => t.enabled !== false).length}
        onResetBlank={handleResetBlank}
        onSaveProject={() => {
          void handleSaveProject();
        }}
        onLoadProject={handleLoadProject}
        hasUnsavedChanges={hasUnsavedChanges}
        onExportStep={handleExportStepTop}
        canUndo={partHistory.length > 0}
        canRedo={partRedoStack.length > 0}
        onUndo={handleUndoPart}
        onRedo={handleRedoPart}
        onOpenTools={() => setToolDialogOpen(true)}
        onOpenAI={() => setAiDialogOpen(true)}
        onOpenAgent={() => setAgentDialogOpen(true)}
        onOpenGlobalAI={() => setGlobalAiOpen(true)}
        onStartTour={launchTour}
      />

      {/* 三栏精密 CAD/CAM 工作区：左侧可折叠工程树 + 中央金属 3D 视口 + 右侧精简属性面板 */}
      <main className="flex-1 min-h-0 flex overflow-hidden">
        <BrowserTree
          part={part}
          selectedFeatureIds={selectedFeatureIds}
          onToggleSelect={handleToggleFeature}
          onToggleEnable={handleToggleEnableFeature}
          onDeleteFeature={handleDeleteFeature}
          onMoveFeatureOrder={handleMoveFeatureOrder}
          onDeleteStock={handleDeleteStock}
          onDeleteBody={handleDeleteBody}
          onRestoreStock={handleRestoreStock}
          onChangeOrigin={handleChangeOrigin}
          onDeleteSketchEntity={handleDeleteSketchEntity}
          onOpenSketch={handleRequestSketchEntry}
          onStartBlankSketch={handleStartBlankSketch}
          onJumpToStep={handleSelectTab}
        />

        <section className="relative flex-1 min-w-0 flex flex-col">
          {globalToast && !sketchMode && (
            <div className="absolute top-12 left-1/2 -translate-x-1/2 z-30 px-3 py-1 rounded-full bg-[#181b20]/95 text-emerald-300 border border-slate-600/80 text-[11px] font-medium shadow-lg pointer-events-none">
              {globalToast}
            </div>
          )}
          {planError && !sketchMode && (
            <div
              role="alert"
              className="absolute top-20 left-1/2 -translate-x-1/2 z-30 max-w-[90%] px-3 py-2 rounded-md bg-red-50 border border-red-300 text-red-800 text-[11px] shadow-lg flex items-center gap-2"
            >
              <span className="break-all">{planError}</span>
              <button
                type="button"
                onClick={() => setPlanReloadNonce((n) => n + 1)}
                className="shrink-0 px-2 py-0.5 rounded border border-red-300 bg-white hover:bg-red-100 font-medium"
              >
                重试
              </button>
            </div>
          )}
          <Viewport3D
            part={part}
            onReplan={() => setPlanReloadNonce((n) => n + 1)}
            plan={plan}
            tools={tools}
            viewMode={viewMode}
            currentStep={currentStep}
            selectedFeatureIds={selectedFeatureIds}
            selectedGeomRefs={selectedGeomRefs}
            onToggleFeature={handleToggleFeature}
            onToggleGeomRef={handleToggleGeomRef}
            onClearSelection={() => {
              setSelectedFeatureIds([]);
              setSelectedGeomRefs([]);
              setAiReviewResult(null);
            }}
            onChangeOrigin={handleChangeOrigin}
            toolpathSegments={
              simSource === 'nc_backplot' && (plan?.backplot_segments?.length ?? 0) > 0
                ? plan!.backplot_segments!
                : (plan?.toolpath_segments ?? EMPTY_TOOLPATH_SEGMENTS)
            }
            simSource={simSource}
            onChangeSimSource={setSimSource}
            hasBackplotSegments={(plan?.backplot_segments?.length ?? 0) > 0}
            simPlaying={simPlaying}
            simSpeed={simSpeed}
            onTogglePlay={handleQuickToggleSim}
            onResetSim={() => {
              setSimProgress(0);
              setSimPlaying(true);
            }}
            onSeekSim={(p) => {
              setSimPlaying(false);
              setSimProgress(p);
            }}
            onChangeSimSpeed={setSimSpeed}
            highlightedOpFeatureId={highlightedOpFeatureId}
            onOpenSketch={handleRequestSketchEntry}
            onOpenSketchOnPlane={handleOpenSketchOnPlane}
            onOpenSketchOnFace={handleOpenSketchOnFaceRef}
            onStartBlankSketch={handleStartBlankSketch}
            onDeleteFeature={handleDeleteFeature}
            onToggleEnableFeature={handleToggleEnableFeature}
            onMoveFeature={(featureId, nx, ny) => {
              const target = part.features.find((f) => f.id === featureId);
              if (!target) return;
              updatePartWithHistory(
                (prev) => ({
                  ...prev,
                  features: prev.features.map((f) => {
                    if (f.id !== featureId) return f;
                    const dx = nx - f.x;
                    const dy = ny - f.y;
                    const movedPoly =
                      f.polygon_points && f.polygon_points.length >= 3
                        ? f.polygon_points.map(([px, py]) => [Number((px + dx).toFixed(2)), Number((py + dy).toFixed(2))])
                        : f.polygon_points;
                    return { ...f, x: nx, y: ny, polygon_points: movedPoly };
                  }),
                }),
                `移动${target.name || '雕刻图层'}至 (${nx.toFixed(1)}, ${ny.toFixed(1)})`,
              );
              showGlobalToast(`已移动「${target.name || '雕刻'}」到 X${nx.toFixed(1)} Y${ny.toFixed(1)} mm`);
            }}
            onDeleteStock={handleDeleteStock}
            onDeleteBody={handleDeleteBody}
            onRestoreStock={handleRestoreStock}
            onJumpToStock={() => handleSelectTab(2)}
            kernelMesh={solidKernel?.mesh ?? null}
            aiFx={aiFx}
          />

          {/* Fusion 360 风格 2D 参数化草图画板覆盖层（仅在建模阶段点击「2D 草图绘制」或选中某面「在此面新建 2D 草图」开启） */}
          {sketchMode && currentStep === 1 && (
            <div
              data-sketch-canvas="1"
              className={
                sketchAnim === 'enter'
                  ? 'sketch-plane-enter absolute inset-0 z-40'
                  : sketchAnim === 'exit'
                    ? 'sketch-plane-exit absolute inset-0 z-40 pointer-events-none'
                    : 'absolute inset-0 z-40'
              }
            >
            <React.Suspense fallback={<div className="h-full w-full flex items-center justify-center bg-[#f1f5f9] text-xs text-slate-500">正在加载 2D 草图画布...</div>}>
            <SketchCanvas2D
              part={part}
              tools={tools}
              aiConfig={aiConfig}
              sketchPlane={activeSketchPlane}
              chatHistory={chatHistoryTurns}
              recentActions={recentActions}
              onAppendAIMessage={appendAIMessage}
              onRecordAction={recordAction}
              onTryLocalUndo={(p) => tryHandleLocalUndoIntent(p, 'sketch')}
              onUndoSteps={undoSteps}
              onRedoSteps={redoSteps}
              onChangePart={(next, label) => {
                const removedIds = new Set(
                  (partRef.current?.features ?? [])
                    .filter((f) => !next.features.some((g) => g.id === f.id))
                    .map((f) => f.id),
                );
                if (removedIds.size > 0) {
                  setSelectedFeatureIds((prev) => prev.filter((id) => !removedIds.has(id)));
                  setSelectedGeomRefs((prev) => prev.filter((g) => !g.linked_feature_id || !removedIds.has(g.linked_feature_id)));
                }
                updatePartWithHistory(next, label || '草图建模更新');
                setAiParamResult(null);
              }}
              onExitSketch={() => {
                setSketchAnim('exit');
                window.setTimeout(() => {
                  setSketchMode(false);
                  setActiveSketchPlane(null);
                  setSketchAnim(null);
                }, 280);
              }}
            />
            </React.Suspense>
            </div>
          )}

          {/* 仅在非仿真模式且非草图模式（建模/工艺）下浮现部位/面/边/角 AI 审查与修改面板 */}
          {viewMode !== 'simulate' && !sketchMode && (
            <SelectionAIBar
              selectedFeatures={selectedFeatures}
              selectedGeomRefs={selectedGeomRefs}
              onClearSelection={() => {
                setSelectedFeatureIds([]);
                setSelectedGeomRefs([]);
                setAiReviewResult(null);
                setAiReviewApplied(false);
              }}
              onOpenSketchOnFace={handleOpenSketchOnFaceRef}
              onArrayFeatures={handleArraySelected}
              onCircularArrayFeatures={handleCircularArraySelected}
              partCenter={{ x: part.length_x / 2, y: part.width_y / 2 }}
              onMirrorFeatures={handleMirrorSelected}
              onDuplicateFeatures={handleDuplicateSelected}
              onSetThreadSpec={handleSetThreadSpec}
              onSetPocketStrategy={handleSetPocketStrategy}
              onReviewOrModify={handleReviewOrModify}
              reviewResult={aiReviewResult}
              applied={aiReviewApplied}
              autoApplyAI={autoApplyAI}
              onToggleAutoApplyAI={() => setAutoApplyAI((v) => !v)}
              loading={aiReviewLoading}
              onApplyPatches={handleApplyPatches}
              canUndo={partHistory.length > 0}
              onUndo={handleUndoPart}
            />
          )}

          {/* 点击底部「存在拦截项 / 安检通过」弹出的安检详情与一键修复浮窗 */}
          {safetyPopoverOpen && plan && (
            <div className="absolute bottom-10 right-3 z-30 w-[min(430px,calc(100%-24px))] rounded-md border border-[#cfd7e3] bg-white shadow-2xl overflow-hidden text-xs">
              <div
                className={`px-3 py-2 flex items-center justify-between border-b ${
                  plan.can_export
                    ? plan.operations.some((o) => o.skipped)
                      ? 'bg-amber-50 border-amber-200 text-amber-900'
                      : 'bg-emerald-50 border-emerald-200 text-emerald-900'
                    : 'bg-red-50 border-red-200 text-red-900'
                }`}
              >
                <span className="font-semibold">
                  {plan.can_export
                    ? plan.operations.some((o) => o.skipped)
                      ? `有 ${plan.operations.filter((o) => o.skipped).length} 道工序已跳过（未完整加工），其余可导出`
                      : '安检全部通过，可以安全导出 G 代码'
                    : plan.operations.length === 0
                      ? '当前暂无可加工工序（尚未生成 G 代码）'
                      : '以下拦截项阻止导出（请逐项修复）'}
                </span>
                <button
                  type="button"
                  onClick={() => setSafetyPopoverOpen(false)}
                  className="px-1.5 py-0.5 rounded hover:bg-black/5 text-slate-600 text-[11px]"
                >
                  关闭
                </button>
              </div>
              <div className="p-2.5 space-y-2 max-h-72 overflow-y-auto">
                {plan.safety_checks
                  .filter((c) => (plan.can_export ? c.status !== 'ok' : c.status === 'error' || c.status === 'warn'))
                  .map((c) => (
                    <div
                      key={c.id}
                      className={`rounded border px-2.5 py-1.5 space-y-0.5 ${
                        c.status === 'error'
                          ? 'bg-red-50/80 border-red-200 text-red-900'
                          : 'bg-amber-50/80 border-amber-200 text-amber-900'
                      }`}
                    >
                      <div className="font-semibold text-[11px]">
                        {c.status === 'error' ? '✕ 拦截：' : '⚠ 提醒：'}
                        {c.title}
                      </div>
                      <div className="text-[11px] leading-relaxed">{c.detail}</div>
                      {c.suggestion && (
                        <div className="text-[10.5px] opacity-85">建议：{c.suggestion}</div>
                      )}
                    </div>
                  ))}
                {plan.operations
                  .filter((op) => op.status === 'error' && !op.skipped)
                  .map((op) => (
                    <div
                      key={op.id}
                      className="rounded border border-red-200 bg-white px-2.5 py-1.5 space-y-0.5 text-red-900"
                    >
                      <div className="font-semibold text-[11px]">
                        工序 #{op.order}「{op.feature_name}」异常：
                      </div>
                      <div className="text-[11px] text-red-800">{op.messages.join('；')}</div>
                    </div>
                  ))}
                {!plan.can_export &&
                  plan.safety_checks.every((c) => c.status === 'ok') &&
                  plan.operations.every((op) => op.status !== 'error') && (
                    <div className="rounded border border-amber-200 bg-amber-50/80 px-2.5 py-2 text-[11px] text-amber-900 space-y-1">
                      <div className="font-semibold">当前暂无可导出的加工工序</div>
                      <div>
                        毛坯偏移均为 0 且零件上尚未添加钻孔、挖槽、倒角或雕刻特征，因此暂未生成 G 代码。请返回步骤 1 添加加工特征，或在步骤 2 设置毛坯余量。
                      </div>
                    </div>
                  )}
                {plan.can_export && plan.safety_checks.every((c) => c.status === 'ok') && (
                  <div className="text-[11px] text-emerald-700 py-1">
                    全部 {plan.safety_checks.length} 项安全检查（刀具、行程、快移防撞、控制器语法、装夹保护）均已通过。
                  </div>
                )}
              </div>
              <div className="px-2.5 py-2 bg-[#f7f8fa] border-t border-slate-200 flex items-center justify-end gap-1.5">
                {!plan.can_export && (
                  <button
                    type="button"
                    onClick={() => {
                      setSafetyPopoverOpen(false);
                      setToolDialogOpen(true);
                    }}
                    className="h-7 px-2.5 rounded border border-blue-200 bg-blue-50 hover:bg-blue-100 text-blue-800 text-[11px] font-medium"
                  >
                    打开刀库勾选/补刀
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    setSafetyPopoverOpen(false);
                    handleSelectTab(3);
                  }}
                  className="h-7 px-2.5 rounded border border-slate-300 bg-white hover:bg-slate-100 text-slate-700 text-[11px] font-medium"
                >
                  去「工艺与刀路」
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setSafetyPopoverOpen(false);
                    handleSelectTab(4);
                  }}
                  className="h-7 px-2.5 rounded bg-[#181b20] hover:bg-slate-800 text-white text-[11px] font-medium"
                >
                  去「仿真与体检」
                </button>
              </div>
            </div>
          )}

          {/* 底部超薄精密状态条 */}
          <div className="h-8 shrink-0 bg-[#f2f4f8] border-t border-[#d5dce6] px-3 flex items-center justify-between gap-2 text-[11px] text-slate-600 overflow-x-auto select-none">
            <div className="flex items-center gap-2.5 shrink-0">
              <button
                type="button"
                onClick={() => handleSelectTab(2)}
                title="点击切换机床（跳转到「机床与毛坯」）"
                className="whitespace-nowrap inline-flex items-center gap-0.5 rounded px-1 py-0.5 -mx-1 hover:bg-slate-200/80 hover:text-slate-900 transition-colors cursor-pointer group"
              >
                机床：<strong className="text-slate-900 font-medium">{plan?.machine.short_name ?? '—'}</strong>
                <ChevronRight className="w-3 h-3 text-slate-400 group-hover:text-slate-700" />
              </button>
              {effSpindleKw && (
                <>
                  <span className="text-slate-300">|</span>
                  <span className="num-mono text-slate-700 whitespace-nowrap">{effSpindleKw} kW</span>
                </>
              )}
              <span className="text-slate-300">|</span>
              <button
                type="button"
                onClick={() => handleSelectTab(2)}
                title="点击切换材料（跳转到「机床与毛坯」）"
                className="whitespace-nowrap inline-flex items-center gap-0.5 rounded px-1 py-0.5 -mx-1 hover:bg-slate-200/80 hover:text-slate-900 transition-colors cursor-pointer group"
              >
                材料：<strong className="text-slate-900 font-medium">{plan?.material.name ?? '—'}</strong>
                <ChevronRight className="w-3 h-3 text-slate-400 group-hover:text-slate-700" />
              </button>
              <span className="text-slate-300 hidden md:inline">|</span>
              <span className="whitespace-nowrap hidden md:inline">
                工序：<strong className="num-mono text-slate-900">{plan?.operations.length ?? 0}</strong> · 换刀{' '}
                <strong className="num-mono text-slate-900">{plan?.tool_changes_count ?? 0}</strong> 次
              </span>
            </div>

            <div className="flex items-center gap-2 shrink-0 whitespace-nowrap">
              {planLoading && (
                <span className="inline-flex items-center gap-1 text-[#2563eb]">
                  <Loader2 className="w-3 h-3 animate-spin" />
                  重算刀路… 已 {planElapsed}s
                  {planElapsed >= 5 && (
                    <span className="text-[10px] text-amber-700">（3D 曲面/多工序会久一点，请勿关闭页面）</span>
                  )}
                </span>
              )}
              {!planLoading && plan && (
                <button
                  type="button"
                  onClick={() => setSafetyPopoverOpen((v) => !v)}
                  title={
                    plan.can_export
                      ? plan.operations.some((o) => o.skipped)
                        ? '有工序已跳过（未完整加工），点击查看'
                        : '点击查看全部安全体检结果'
                      : plan.operations.length === 0
                        ? '当前暂无加工工序，点击查看说明'
                        : '点击立即查看拦截原因与修复办法'
                  }
                  className={`px-2 py-0.5 rounded text-[10.5px] font-medium border cursor-pointer transition-colors ${
                    plan.can_export
                      ? plan.operations.some((o) => o.skipped)
                        ? 'bg-amber-50 hover:bg-amber-100 text-amber-800 border-amber-300'
                        : 'bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border-emerald-200'
                      : plan.operations.length === 0
                        ? 'bg-amber-50 hover:bg-amber-100 text-amber-800 border-amber-300'
                        : 'bg-red-50 hover:bg-red-100 text-red-700 border-red-300 ring-1 ring-red-200'
                  }`}
                >
                  {plan.can_export
                    ? plan.operations.some((o) => o.skipped)
                      ? `有 ${plan.operations.filter((o) => o.skipped).length} 项已跳过 · 可导出其余`
                      : '安检通过 · 可导出'
                    : plan.operations.length === 0
                      ? '待添加加工特征 · 点击查看'
                      : `存在 ${Math.max(1, plan.safety_checks.filter((c) => c.status === 'error').length)} 项拦截 · 点击查看`}
                </button>
              )}
            </div>
          </div>
        </section>

        {/* 右侧精密属性检查器（2D 草图模式下自动隐藏释放全宽；1280px 下收窄至 356px 给 3D 视口留足空间） */}
        <aside className={`${sketchMode ? 'hidden' : 'flex'} w-[356px] 2xl:w-[416px] shrink-0 bg-[#e6ecf4] border-l border-[#cad4e2] flex-col min-h-0`}>
          {/* 阶段标题条（深石墨蓝呼应顶部工作站导航，视觉锚点极清晰） */}
          <div className="relative h-10 px-3.5 border-b border-[#2d3545] bg-[#1f2633] flex items-center gap-2.5 shrink-0">
            <span className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-[#2563eb] via-[#3b82f6] to-transparent" />
            <span className="inline-flex items-center justify-center w-6 h-6 rounded-md bg-white/10 text-white text-[10px] font-semibold shrink-0">
              {currentStep}/5
            </span>
            <div className="min-w-0 flex-1">
              <div className="text-[12px] font-semibold text-white leading-tight tracking-wide truncate">
                {activeStepDef.title}
              </div>
              <div className="text-[10px] text-slate-400 leading-tight truncate mt-0.5">
                {activeStepDef.shortDesc}
              </div>
            </div>
          </div>

          <div className="flex-1 overflow-y-auto p-3.5">
            {currentStep === 1 && (
              <Step1Import
                part={part}
                tools={tools}
                aiConfig={aiConfig}
                aiMessages={aiMessages}
                recentActions={recentActions}
                onAppendAIMessage={appendAIMessage}
                onRecordAction={recordAction}
                onClearAIMemory={handleClearAIMemory}
                onTryLocalUndo={(p) => tryHandleLocalUndoIntent(p, 'model')}
                onUndoSteps={undoSteps}
                onRedoSteps={redoSteps}
                canUndo={partHistory.length > 0}
                onUndo={handleUndoPart}
                onChangePart={(next, label) => {
                  updatePartWithHistory(next, label || '更新零件模型');
                  setOverrides([]);
                  if ((label || '').startsWith('AI')) setAiFx({ token: Date.now(), kind: 'build' });
                }}
                onSelectFeature={(fid) => handleToggleFeature(fid, false)}
                onOpenSketch={handleRequestSketchEntry}
                onStartBlankSketch={handleStartBlankSketch}
                solidKernel={solidKernel}
                solidKernelBusy={solidKernelBusy}
                onRunSolidKernel={runSolidKernelCheck}
                onOpenDatumPlaneSketch={handleOpenDatumPlaneSketch}
                onClearAll={handleClearAll}
                onDeleteStock={handleDeleteStock}
                onAfterAiBuild={(nextPart) => {
                  if (aiConfig.api_key || aiConfig.provider === 'ollama') {
                    void runAIOptimizeParams(nextPart);
                  }
                }}
              />
            )}
            {currentStep === 2 && (
              <Step2MachineStock
                part={part}
                machines={machines}
                customMachines={customMachines}
                materials={materials}
                machineId={machineId}
                machineOverride={machineOverride}
                toolChangeMode={toolChangeMode}
                onChangeMachine={handleChangeMachine}
                onAddCustomMachine={handleAddCustomMachine}
                onDeleteCustomMachine={handleDeleteCustomMachine}
                onUpdateCustomMachine={handleUpdateCustomMachine}
                onChangeMachineOverride={setMachineOverride}
                onChangeToolChangeMode={setToolChangeMode}
                onChangePart={updatePartWithHistory}
                onDeleteStock={handleDeleteStock}
                onRestoreStock={handleRestoreStock}
              />
            )}
            {currentStep === 3 && (
              <Step3ProcessTools
                part={part}
                plan={plan}
                tools={tools}
                overrides={overrides}
                globalCut={globalCut}
                onChangeGlobalCut={setGlobalCut}
                cutAggressiveness={cutAggressiveness}
                minimizeToolChanges={minimizeToolChanges}
                aiParamLoading={aiParamLoading}
                aiParamResult={aiParamResult}
                highlightedOpFeatureId={highlightedOpFeatureId}
                onChangeCutAggressiveness={(v) => {
                  setCutAggressiveness(v);
                  setAiParamResult(null);
                }}
                onToggleMinimizeToolChanges={setMinimizeToolChanges}
                onOpenTools={() => setToolDialogOpen(true)}
                onRequestAIOptimizeParams={handleRequestAIOptimizeParams}
                onAddSuggestedTool={handleAddSuggestedTool}
                onApplyAIOptimizeParams={handleApplyAIOptimizeParams}
                onResetOverrides={() => {
                  setOverrides([]);
                  setAiParamResult(null);
                  showGlobalToast('已恢复物理模型默认参数');
                }}
                onHighlightFeature={setHighlightedOpFeatureId}
                onSelectFeatureForAI={(fid) => {
                  setSelectedFeatureIds([fid]);
                  setAiReviewResult(null);
                }}
                onUpdateOverride={handleUpdateOverride}
              />
            )}
            {currentStep === 4 && (
              <Step4SimulateCheck
                part={part}
                plan={plan}
                simPlaying={simPlaying}
                simSpeed={simSpeed}
                onChangeSimSpeed={setSimSpeed}
                onTogglePlay={() => {
                  if (!simPlaying && getSimProgress() >= 0.99) setSimProgress(0);
                  setSimPlaying((v) => !v);
                }}
                onResetSim={() => {
                  setSimProgress(0);
                  setSimPlaying(true);
                }}
                onSeekSim={(p) => {
                  setSimPlaying(false);
                  setSimProgress(p);
                }}
              />
            )}
            {currentStep === 5 && (
              <Step5Export
                plan={plan}
                useArcs={useArcs}
                useLineNumbers={useLineNumbers}
                useHsmSmoothing={useHsmSmoothing}
                includeFlipSetup={includeFlipSetup}
                workRotationDeg={workRotationDeg}
                includeDryRunTrace={includeDryRunTrace}
                includeSoftJawFixture={includeSoftJawFixture}
                customGcode={customGcode}
                onChangeCustomGcode={setCustomGcode}
                postConfig={postConfig}
                onChangePostConfig={setPostConfig}
                onPrintSetupSheet={handlePrintSetupSheet}
                onChangeUseArcs={setUseArcs}
                onChangeUseLineNumbers={setUseLineNumbers}
                onChangeUseHsmSmoothing={setUseHsmSmoothing}
                onChangeIncludeFlipSetup={setIncludeFlipSetup}
                onChangeWorkRotationDeg={setWorkRotationDeg}
                onChangeIncludeDryRunTrace={setIncludeDryRunTrace}
                onChangeIncludeSoftJawFixture={setIncludeSoftJawFixture}
                onDownloadZip={handleDownloadZip}
                toolChangeMode={toolChangeMode}
                onChangeToolChangeMode={setToolChangeMode}
              />
            )}
          </div>

          {/* 底部向导主流程 + 快捷导出操作栏（Step 1~3 明确提示下一步，Step 4 播停仿真，Step 5 打包导出） */}
          <div className="px-3 py-2.5 border-t border-[#d5dce6] bg-[#eef0f4] flex items-center justify-between gap-2 shrink-0">
            {currentStep <= 3 ? (
              <button
                id="tour-next-btn"
                type="button"
                onClick={() => handleSelectTab(currentStep + 1)}
                className="h-8 px-3 rounded text-xs font-medium inline-flex items-center gap-1.5 transition-colors shadow-sm bg-[#181b20] hover:bg-slate-800 text-white"
                title={`进入第 ${currentStep + 1} 步`}
              >
                <span>
                  {currentStep === 1
                    ? '下一步：机床与毛坯'
                    : currentStep === 2
                      ? '下一步：工艺与刀路'
                      : '下一步：3D 切削仿真'}
                </span>
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            ) : (
              <button
                id="tour-next-btn"
                type="button"
                disabled={!plan || (plan.toolpath_segments?.length ?? 0) === 0}
                onClick={handleQuickToggleSim}
                className={`h-8 px-3 rounded text-xs font-medium inline-flex items-center gap-1.5 transition-colors shadow-sm ${
                  simPlaying
                    ? 'bg-amber-600 hover:bg-amber-700 text-white'
                    : 'bg-[#181b20] hover:bg-slate-800 disabled:bg-slate-300 text-white'
                }`}
                title={currentStep === 4 ? '播放/暂停 3D 实时切削仿真' : '返回「仿真与体检」看实时切削'}
              >
                {currentStep === 4 && simPlaying ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                <span>{currentStep === 4 ? (simPlaying ? '暂停仿真' : '继续仿真') : '去 3D 切削仿真'}</span>
              </button>
            )}

            <button
              type="button"
              disabled={!plan}
              onClick={() => {
                if (!plan) return;
                if (!plan.can_export) {
                  setSafetyPopoverOpen(true);
                  return;
                }
                if (currentStep === 5) {
                  handleDownloadZip();
                } else {
                  handleSelectTab(5);
                }
              }}
              title={
                plan?.can_export
                  ? currentStep === 5
                    ? '立即打包下载全部 .nc 程序与装夹作业单'
                    : '直接切换到 G 代码预览与打包导出'
                  : '当前存在安检拦截项，点击查看具体拦截原因与修复办法'
              }
              className={`flex-1 h-8 px-3 rounded text-xs font-medium inline-flex items-center justify-center gap-1.5 shadow-sm transition-colors ${
                plan && !plan.can_export
                  ? 'bg-red-600 hover:bg-red-700 text-white'
                  : 'bg-[#2563eb] hover:bg-[#1d4ed8] disabled:bg-slate-300 text-white'
              }`}
            >
              <Download className="w-3.5 h-3.5" />
              <span>
                {plan && !plan.can_export
                  ? '查看拦截原因'
                  : currentStep === 5
                    ? '打包下载 G 代码 (ZIP)'
                    : '导出 G 代码'}
              </span>
            </button>
          </div>
        </aside>
      </main>

      {/* 新建 / 打开工程前的未保存更改保护弹窗（避免误点丢失老项目） */}
      {pendingProjectAction && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-[2px] flex items-center justify-center p-4">
          <div className="w-full max-w-sm rounded-xl border border-slate-200 bg-white shadow-2xl overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-100 bg-slate-50/80">
              <div className="text-sm font-semibold text-slate-900">
                {pendingProjectAction.kind === 'new' ? '新建全新空白工程？' : '打开其他工程文件？'}
              </div>
              <div className="text-[11.5px] text-slate-500 mt-0.5">
                当前工程「{part.name}」尚有未保存的设计更改，是否先保存再继续？
              </div>
            </div>
            <div className="p-4 flex flex-col gap-2">
              <button
                type="button"
                onClick={async () => {
                  const action = pendingProjectAction;
                  const ok = await handleSaveProject();
                  if (!ok) return;
                  setPendingProjectAction(null);
                  if (action.kind === 'new') executeNewBlankProject();
                  else void executeLoadProject(action.file);
                }}
                className="w-full h-9 rounded-lg bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-xs font-semibold transition-colors"
              >
                先保存当前工程，再{pendingProjectAction.kind === 'new' ? '新建空白工程' : '打开'}
              </button>
              <button
                type="button"
                onClick={() => {
                  const action = pendingProjectAction;
                  setPendingProjectAction(null);
                  if (action.kind === 'new') executeNewBlankProject();
                  else void executeLoadProject(action.file);
                }}
                className="w-full h-8 rounded-lg border border-red-200 bg-red-50/70 hover:bg-red-100/70 text-red-700 text-xs font-medium transition-colors"
              >
                不保存，直接{pendingProjectAction.kind === 'new' ? '新建空白工程' : '覆盖打开'}
              </button>
              <button
                type="button"
                onClick={() => setPendingProjectAction(null)}
                className="w-full h-8 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-600 text-xs font-medium transition-colors"
              >
                取消，留在当前工程
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 原生模态框：AI 接口配置与刀库管理（按需懒加载降低首屏包体） */}
      <React.Suspense fallback={null}>
      <AISettingsDialog
        open={aiDialogOpen}
        config={aiConfig}
        serverAIStatus={serverAIStatus}
        onClose={() => setAiDialogOpen(false)}
        onSave={handleSaveAIConfig}
      />
      <AIAgentDialog
        open={agentDialogOpen}
        onClose={() => setAgentDialogOpen(false)}
        part={part}
        machineId={machineId}
        customMachine={customMachines.find((m) => m.id === machineId) ?? null}
        machineOverride={machineOverride}
        tools={tools}
        overrides={overrides}
        cutAggressiveness={cutAggressiveness}
        aiConfig={aiConfig}
        settings={{
          use_arcs: useArcs,
          use_line_numbers: useLineNumbers,
          use_hsm_smoothing: useHsmSmoothing,
          include_flip_setup: includeFlipSetup,
          work_rotation_deg: workRotationDeg,
          include_dry_run_trace: includeDryRunTrace,
          include_soft_jaw_fixture: includeSoftJawFixture,
          minimize_tool_changes: minimizeToolChanges,
          cut_aggressiveness: cutAggressiveness,
          tool_change_mode: toolChangeMode,
        }}
        onApply={handleApplyAgentResult}
      />
      <GlobalAIDialog
        open={globalAiOpen}
        onClose={() => setGlobalAiOpen(false)}
        part={part}
        machine={plan?.machine ?? [...machines, ...customMachines].find((m) => m.id === machineId) ?? machines[0] ?? null}
        machines={[...machines, ...customMachines].map((m) => ({ id: m.id, name: m.short_name }))}
        materials={materials.map((m) => ({ id: m.id, name: m.name }))}
        tools={tools}
        overrides={overrides}
        settings={{
          use_arcs: useArcs,
          use_line_numbers: useLineNumbers,
          use_hsm_smoothing: useHsmSmoothing,
          include_flip_setup: includeFlipSetup,
          work_rotation_deg: workRotationDeg,
          include_dry_run_trace: includeDryRunTrace,
          include_soft_jaw_fixture: includeSoftJawFixture,
          minimize_tool_changes: minimizeToolChanges,
          cut_aggressiveness: cutAggressiveness,
          tool_change_mode: toolChangeMode,
        }}
        aiConfig={aiConfig}
        safetyChecks={plan?.safety_checks}
        operations={plan?.operations}
        onApply={handleApplyGlobalCommand}
      />
      <ToolLibraryDialog
        open={toolDialogOpen}
        tools={tools}
        onClose={() => setToolDialogOpen(false)}
        onChangeTools={setTools}
        onResetDefaultTools={
          defaultToolsPreset.length > 0
            ? () => {
                setTools(defaultToolsPreset);
                showGlobalToast('已恢复默认实装刀库');
              }
            : undefined
        }
      />
      </React.Suspense>
    </div>
  );
}
