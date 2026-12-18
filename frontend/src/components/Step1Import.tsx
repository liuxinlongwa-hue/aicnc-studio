import React, { useEffect, useRef, useState } from 'react';
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  CornerDownLeft,
  Download,
  FileBox,
  Image as ImageIcon,
  Layers,
  Loader2,
  MessageSquare,
  PencilRuler,
  Plus,
  Sparkles,
  Trash2,
  Type,
  Undo2,
  Upload,
} from 'lucide-react';
import type {
  AIChatMessage,
  AIProviderConfig,
  FeatureItem,
  ImageAnalyzeResponse,
  PartModel,
  PartShape,
  SolidMeshResponse,
  ToolItem,
  DatumPlane,
} from '../types/cnc';
import { clampDatumOffset, datumOffsetExists, datumPlaneName } from '../utils/datumPlane';
import { appendStreamPreview } from '../utils/streamPreview';
import {
  analyzeDrawingImage,
  buildPartFromPrompt,
  buildPartFromPromptStream,
  exportRealStep,
  previewTextEngrave,
  upload3DModel,
  uploadEngraveImage,
} from '../api/client';

interface Step1ImportProps {
  part: PartModel;
  tools?: ToolItem[];
  aiConfig: AIProviderConfig;
  aiMessages?: AIChatMessage[];
  recentActions?: string[];
  onAppendAIMessage?: (msg: Omit<AIChatMessage, 'id' | 'timestamp'>) => void;
  onRecordAction?: (label: string) => void;
  onClearAIMemory?: () => void;
  onTryLocalUndo?: (prompt: string) => { handled: boolean; reply: string };
  onUndoSteps?: (steps: number) => string[];
  onRedoSteps?: (steps: number) => string[];
  canUndo?: boolean;
  onUndo?: () => void;
  onChangePart: (part: PartModel, actionLabel?: string) => void;
  onSelectFeature: (id: string) => void;
  onOpenSketch?: () => void;
  onStartBlankSketch?: () => void;
  solidKernel?: SolidMeshResponse | null;
  solidKernelBusy?: boolean;
  onRunSolidKernel?: () => void;
  onOpenDatumPlaneSketch?: (dp: DatumPlane) => void;
  onClearAll?: () => void;
  onDeleteStock?: () => void;
  onAfterAiBuild?: (part: PartModel) => void;
}

type Step1Tab = 'prompt' | 'engrave' | 'import';

const PROMPT_HINTS = [
  {
    label: 'A3钢定位板+刻字',
    text: '120×80厚20 A3钢毛坯，顶面飞面1.5，中间铣50×30深8的槽、内圆角R4，四角钻4个Ø8通孔，中心螺旋镗Ø16孔，顶面刻字NO.01',
  },
  {
    label: '圆形法兰+螺旋镗孔',
    text: '直径100厚18的圆形A3钢法兰，飞面1mm，中心螺旋镗Ø28通孔，周围均布4个Ø8.5通孔',
  },
  {
    label: '在当前件增量加槽',
    text: '在当前零件上增加一个40×12深6的键槽、内R角R3，并在上方刻字A3-CNC',
  },
];

type SurfaceKind = 'surface_rough' | 'surface_waterline' | 'surface_finish';

function makeSurfaceFeature(part: PartModel, kind: SurfaceKind): FeatureItem {
  const meta: Record<SurfaceKind, { name: string; notes: string; allowWall: number; allowFloor: number }> = {
    surface_rough: { name: '3D 曲面等高开粗', notes: '把毛坯大块料分层挖掉，留 0.1~0.15mm 给精加工', allowWall: 0.15, allowFloor: 0.1 },
    surface_waterline: { name: '3D 等高（水线）精加工', notes: '沿每一层高度走等高线，适合陡壁', allowWall: 0, allowFloor: 0 },
    surface_finish: { name: '3D 自由曲面平行精加工', notes: '来回横扫曲面，适合缓坡/顶面', allowWall: 0, allowFloor: 0 },
  };
  const m = meta[kind];
  return {
    id: `f_${kind}_${Date.now().toString().slice(-5)}`,
    name: m.name,
    type: kind,
    x: part.length_x / 2,
    y: part.width_y / 2,
    length: part.length_x,
    width: part.width_y,
    depth: part.thickness_z,
    through: false,
    corner_radius: 0,
    hole_strategy: 'auto',
    wall_finish_allowance: m.allowWall,
    floor_finish_allowance: m.allowFloor,
    chamfer: 0,
    enabled: true,
    notes: m.notes,
  };
}

export const Step1Import: React.FC<Step1ImportProps> = ({
  part,
  tools = [],
  aiConfig,
  aiMessages = [],
  recentActions = [],
  onAppendAIMessage,
  onRecordAction,
  onClearAIMemory,
  onTryLocalUndo,
  onUndoSteps,
  onRedoSteps,
  canUndo = false,
  onUndo,
  onChangePart,
  onSelectFeature,
  onOpenSketch,
  onStartBlankSketch,
  solidKernel = null,
  solidKernelBusy = false,
  onRunSolidKernel,
  onOpenDatumPlaneSketch,
  onClearAll,
  onDeleteStock,
  onAfterAiBuild,
}) => {
  const imgInputRef = useRef<HTMLInputElement | null>(null);
  const cadInputRef = useRef<HTMLInputElement | null>(null);
  const engraveImgRef = useRef<HTMLInputElement | null>(null);
  const chatScrollRef = useRef<HTMLDivElement | null>(null);
  const promptTextareaRef = useRef<HTMLTextAreaElement | null>(null);

  const [activeTab, setActiveTab] = useState<Step1Tab>('prompt');
  const [datumZ, setDatumZ] = useState<string>('-5');
  const [datumMsg, setDatumMsg] = useState<string>('');
  const [busy, setBusy] = useState<'prompt' | 'image' | 'cad' | 'step' | 'engrave_img' | null>(null);
  const [streamPreview, setStreamPreview] = useState('');
  const [errorMsg, setErrorMsg] = useState('');
  const [cadScriptNotes, setCadScriptNotes] = useState<string[]>([]);
  const [dragActive, setDragActive] = useState(false);

  // 大白话 AI 多轮建模状态（支持直接修改与自然语言撤销）
  const [promptText, setPromptText] = useState('');
  const [mentionMenu, setMentionMenu] = useState<{ start: number; query: string } | null>(null);
  const [mentionIndex, setMentionIndex] = useState(0);
  const [incrementalMode, setIncrementalMode] = useState(true);
  const [expandedMsgIds, setExpandedMsgIds] = useState<Record<string, boolean>>({});

  const mentionQuery = (mentionMenu?.query ?? '').toLowerCase();
  const mentionToolCandidates = mentionMenu
    ? tools
        .filter((t) => t.enabled !== false)
        .filter((t) => !mentionQuery || `t${t.t_number} ${t.name} ${t.diameter}`.toLowerCase().includes(mentionQuery))
        .slice(0, 8)
    : [];
  const mentionFeatureCandidates = mentionMenu
    ? part.features
        .filter((f) => !mentionQuery || f.name.toLowerCase().includes(mentionQuery))
        .slice(0, 6)
    : [];
  const mentionOptions: Array<{ key: string; insert: string; label: string; hint: string }> = [
    ...mentionToolCandidates.map((t) => ({
      key: `tool-${t.id}`,
      insert: `@T${t.t_number} ${t.name}`,
      label: `T${t.t_number} · ${t.name}`,
      hint: `刀具 Ø${t.diameter}mm`,
    })),
    ...mentionFeatureCandidates.map((f) => ({
      key: `feat-${f.id}`,
      insert: `@${f.name}`,
      label: f.name,
      hint: '特征引用',
    })),
  ];

  // 图纸 / STEP 导入状态
  const [imgResult, setImgResult] = useState<ImageAnalyzeResponse | null>(null);
  const [cadNotes, setCadNotes] = useState<string[]>([]);

  // 雕刻面板状态
  const [showManualSize, setShowManualSize] = useState(false);
  const [engraveText, setEngraveText] = useState('NO.01');
  const [engraveFontSize, setEngraveFontSize] = useState(8);
  const [engraveDepth, setEngraveDepth] = useState(0.3);
  const [engraveX, setEngraveX] = useState(() => Math.round(part.length_x / 2));
  const [engraveY, setEngraveY] = useState(() => Math.round(part.width_y * 0.22));
  const [engraveImgMode, setEngraveImgMode] = useState<'line_trace' | 'relief_raster'>('line_trace');
  const [engraveImgWidth, setEngraveImgWidth] = useState(40);
  const [engraveImgHeight, setEngraveImgHeight] = useState(28);
  const [engraveImgDepth, setEngraveImgDepth] = useState(0.4);
  const [engraveNotes, setEngraveNotes] = useState<string[]>([]);
  const [resolvedClarifyMap, setResolvedClarifyMap] = useState<Record<string, string>>({});
  const inFlightPromptRef = useRef(false);

  // 零件尺寸变化时，更新雕刻默认中心
  useEffect(() => {
    setEngraveX(Math.round(part.length_x / 2));
    setEngraveY(Math.round(part.width_y * 0.22));
  }, [part.id, part.length_x, part.width_y]);

  // 对话消息更新时自动滚到底部
  useEffect(() => {
    if (chatScrollRef.current) {
      chatScrollRef.current.scrollTop = chatScrollRef.current.scrollHeight;
    }
  }, [aiMessages.length, busy]);

  const updatePromptMention = (value: string, caret: number) => {
    setPromptText(value);
    const before = value.slice(0, caret);
    const m = before.match(/@([^\s@]{0,30})$/);
    if (m) {
      setMentionMenu({ start: caret - m[0].length, query: m[1] });
      setMentionIndex(0);
    } else {
      setMentionMenu(null);
    }
  };

  const applyMentionOption = (insert: string) => {
    if (!mentionMenu) return;
    const end = mentionMenu.start + 1 + mentionMenu.query.length;
    const next = promptText.slice(0, mentionMenu.start) + insert + ' ' + promptText.slice(end);
    setPromptText(next);
    setMentionMenu(null);
    const pos = mentionMenu.start + insert.length + 1;
    requestAnimationFrame(() => {
      const el = promptTextareaRef.current;
      if (el) {
        el.focus();
        el.setSelectionRange(pos, pos);
      }
    });
  };

  const runPromptText = async (rawPrompt: string, displayUserText?: string, clarifyMsgId?: string) => {
    const text = rawPrompt.trim();
    if (!text || inFlightPromptRef.current) return;
    if (clarifyMsgId && resolvedClarifyMap[clarifyMsgId]) return;
    setErrorMsg('');

    // 1. 先检查纯撤销 / 重做 / 回滚自然语言意图（零延迟即时执行）
    if (!displayUserText && onTryLocalUndo) {
      const localRes = onTryLocalUndo(text);
      if (localRes.handled) {
        setPromptText('');
        return;
      }
    }

    // 1.6 高频工艺指令（本地快车道，不依赖 LLM 是否认识这些新能力）
    {
      const finishFast = (nextPart: PartModel, label: string, reply: string) => {
        onAppendAIMessage?.({ role: 'user', text: displayUserText || text, channel: 'model' });
        onChangePart(nextPart, label);
        onAppendAIMessage?.({ role: 'assistant', text: reply, channel: 'model' });
        setPromptText('');
        inFlightPromptRef.current = false;
      };
      // 42 步进电机（NEMA17）固定板标准模板：4×Ø3.3 孔 31×31 方阵 + 中心 Ø22 让位孔
      if (/(42|nema\s*17|步进电机)/i.test(text) && /(固定板|安装板|电机板|电机座|安装座|法兰板)/.test(text)) {
        const dm = text.match(/(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)\s*(?:[×xX*]\s*(\d+(?:\.\d+)?))?/);
        let L = 46, W = 46, T = 5;
        if (dm) {
          L = Math.max(30, Math.min(200, Number(dm[1]) || 46));
          W = Math.max(30, Math.min(200, Number(dm[2]) || 46));
          if (dm[3]) T = Math.max(2, Math.min(30, Number(dm[3]) || 5));
        }
        const cx = L / 2, cy = W / 2;
        const mkHole = (id: string, name: string, x: number, y: number, d: number): FeatureItem => ({
          id, name, type: 'hole', x, y, diameter: d, depth: T, through: true,
          corner_radius: 0, hole_strategy: 'auto', wall_finish_allowance: 0.15,
          floor_finish_allowance: 0.1, chamfer: 0, enabled: true,
          notes: '42 步进电机（NEMA17）标准模板',
        });
        const n17: FeatureItem[] = [
          { id: 'f_top', name: '顶面飞面', type: 'top_face', x: cx, y: cy, length: L, width: W, depth: 1, through: false, corner_radius: 0, hole_strategy: 'auto', wall_finish_allowance: 0, floor_finish_allowance: 0, chamfer: 0, enabled: true, notes: '' },
          mkHole('f_n17_h1', '42电机安装孔 Ø3.3 (31×31 方阵)', cx - 15.5, cy - 15.5, 3.3),
          mkHole('f_n17_h2', '42电机安装孔 Ø3.3 (31×31 方阵)', cx + 15.5, cy - 15.5, 3.3),
          mkHole('f_n17_h3', '42电机安装孔 Ø3.3 (31×31 方阵)', cx - 15.5, cy + 15.5, 3.3),
          mkHole('f_n17_h4', '42电机安装孔 Ø3.3 (31×31 方阵)', cx + 15.5, cy + 15.5, 3.3),
          mkHole('f_n17_center', '中心让位孔 Ø22', cx, cy, 22),
        ];
        finishFast(
          { ...part, length_x: L, width_y: W, thickness_z: T, has_body: true, has_stock: true, stock_x: L + 4, stock_y: W + 4, stock_z: T + 1.5, stock_top_allowance: 1, features: n17 },
          `AI：42步进电机固定板 ${L}×${W}×${T}`,
          `42 步进电机固定板：${L}×${W}×${T}，4×Ø3.3 孔 31×31 方阵 + 中心 Ø22 让位孔`,
        );
        return;
      }
      const std = part.features.filter((f) => f.type === 'pocket');
      if (/自适应/.test(text) && /(开粗|型腔|摆线|清腔|粗加工)/.test(text) && std.length > 0) {
        finishFast(
          { ...part, features: part.features.map((f) => (f.type === 'pocket' ? { ...f, pocket_strategy: 'adaptive' } : f)) },
          'AI：型腔改自适应摆线开粗',
          `已把 ${std.length} 个型腔改为自适应摆线开粗（小切宽）`,
        );
        return;
      }
      if (/(常规环切|改回.*环切|取消自适应)/.test(text) && std.length > 0) {
        finishFast(
          { ...part, features: part.features.map((f) => (f.type === 'pocket' ? { ...f, pocket_strategy: 'ring' } : f)) },
          'AI：型腔改回常规环切',
          `已把 ${std.length} 个型腔改回常规环切`,
        );
        return;
      }
      const mThread = text.match(/M\s*(\d+(?:\.\d+)?)/i);
      if (mThread && /(螺纹|攻丝|牙孔)/.test(text)) {
        const spec = `M${mThread[1]}`;
        const DRILL: Record<string, number> = { M3: 2.5, M4: 3.3, M5: 4.2, M6: 5.0, M8: 6.8, M10: 8.5, M12: 10.2 };
        const drill = DRILL[spec];
        const holes = part.features.filter((f) => f.type === 'hole');
        if (drill && holes.length > 0) {
          finishFast(
            { ...part, features: part.features.map((f) => (f.type === 'hole' ? { ...f, thread_spec: spec, diameter: drill } : f)) },
            `AI：孔加 ${spec} 螺纹（底孔 Ø${drill}）`,
            `已给 ${holes.length} 个孔加 ${spec} 螺纹（底孔 Ø${drill}），自动生成攻丝/螺纹铣工序`,
          );
          return;
        }
      }
      const mShell = text.match(/抽壳[^0-9]{0,4}(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*抽壳/);
      if (/抽壳/.test(text) && mShell) {
        const hv = Number(mShell[1] ?? mShell[2]);
        const maxShell = Math.max(0.5, Math.min(part.length_x, part.width_y) / 2 - 0.5);
        const val = Math.max(0.5, Math.min(maxShell, hv));
        const others = part.features.filter((f) => f.type !== 'shell');
        const shellFeat: FeatureItem = {
          id: 'f_shell',
          name: `抽壳 壁厚${val}mm（顶面开口）`,
          type: 'shell',
          x: part.length_x / 2,
          y: part.width_y / 2,
          length: part.length_x,
          width: part.width_y,
          depth: val,
          through: true,
          corner_radius: 0,
          hole_strategy: 'auto',
          wall_finish_allowance: 0,
          floor_finish_allowance: 0,
          chamfer: 0,
          enabled: true,
          notes: '顶面开口等壁厚抽壳（AI 指令）',
        };
        finishFast({ ...part, has_body: true, features: [shellFeat, ...others] }, `AI：抽壳 壁厚 ${val}mm`, `已加抽壳 壁厚${val}mm（顶面开口）`);
        return;
      }
    }
    inFlightPromptRef.current = true;
    if (clarifyMsgId) {
      setResolvedClarifyMap((prev) => ({ ...prev, [clarifyMsgId]: displayUserText || text }));
    }

    // 1.5 确定性「清空全部 / 只删毛坯」意图：不等 AI 复述（之前 LLM 说已清空但 part 仍 has_body=True）
    if (onClearAll && /(整体清空|全部清空|清空全部|清空一切|清空所有|全空|清空文档|清空整个|全部删除|删除全部|删光|全删|删空|恢复空白|空白状态)/.test(text)) {
      onAppendAIMessage?.({ role: 'user', text: displayUserText || text, channel: 'model' });
      onClearAll();
      onAppendAIMessage?.({ role: 'assistant', text: '已清空零件实体与毛坯，恢复空白建模环境', channel: 'model' });
      setPromptText('');
      inFlightPromptRef.current = false;
      return;
    }
    if (onDeleteStock && /(只删毛坯|只删除毛坯|删除毛坯|去掉毛坯|不要毛坯|清空毛坯|仅删毛坯|删掉毛坯)/.test(text)) {
      onAppendAIMessage?.({ role: 'user', text: displayUserText || text, channel: 'model' });
      onDeleteStock();
      onAppendAIMessage?.({ role: 'assistant', text: '已删除毛坯，保留成品尺寸（精料无毛坯）', channel: 'model' });
      setPromptText('');
      inFlightPromptRef.current = false;
      return;
    }
    setBusy('prompt');
    if (!displayUserText) setPromptText('');
    onAppendAIMessage?.({ role: 'user', text: displayUserText || text, channel: 'model' });

    try {
      const mentionItems: Array<{ kind: 'tool' | 'feature'; id: string; label: string }> = [];
      for (const t of tools) {
        if (t.enabled !== false && text.includes(`@T${t.t_number} ${t.name}`)) {
          mentionItems.push({ kind: 'tool', id: t.id, label: `T${t.t_number} ${t.name}` });
        }
      }
      for (const f of part.features) {
        if (f.name && text.includes(`@${f.name}`)) {
          mentionItems.push({ kind: 'feature', id: f.id, label: f.name });
        }
      }
      const chatTurns = aiMessages.slice(-10).map((m) => ({
        role: m.role,
        content: m.text,
      }));
      setStreamPreview('');
      const res = await buildPartFromPromptStream(
        {
          prompt: text,
          current_part: incrementalMode ? part : null,
          ai_config: aiConfig,
          chat_history: chatTurns,
          recent_actions: recentActions.slice(-10),
          mentions: mentionItems,
          tools,
        },
        // 原始 delta 是模型 JSON（含 titles/datum_planes/features 等），过滤后才允许进入状态预览
        (d) => setStreamPreview((prev) => appendStreamPreview(prev, d)),
      );

      if (res.needs_clarification && res.clarification && res.clarification.options.length > 0) {
        onAppendAIMessage?.({
          role: 'assistant',
          text: res.clarification.question || res.summary,
          provider: res.provider_label,
          channel: 'model',
          clarification: res.clarification,
        });
        return;
      }

      if ((res.undo_steps ?? 0) > 0 && onUndoSteps) {
        const undone = onUndoSteps(res.undo_steps || 1);
        onAppendAIMessage?.({
          role: 'assistant',
          text: undone.length > 0 ? `已撤销：${undone.join('、')}` : '当前没有可撤销的操作',
          provider: res.provider_label,
          channel: 'model',
        });
        return;
      }
      if ((res.redo_steps ?? 0) > 0 && onRedoSteps) {
        const redone = onRedoSteps(res.redo_steps || 1);
        onAppendAIMessage?.({
          role: 'assistant',
          text: redone.length > 0 ? `已重做：${redone.join('、')}` : '当前没有可重做的操作',
          provider: res.provider_label,
          channel: 'model',
        });
        return;
      }

      onChangePart(res.part, `AI建模：${res.summary}`);
      onAfterAiBuild?.(res.part);
      if (!incrementalMode) setIncrementalMode(true);
      onRecordAction?.(`AI建模：${res.summary}`);
      onAppendAIMessage?.({
        role: 'assistant',
        text: res.summary,
        detail: res.parsed_steps,
        provider: res.provider_label,
        channel: 'model',
        selfCheck: res.self_check,
      });
    } catch (err) {
      const msg = String(err);
      setErrorMsg(msg);
      onAppendAIMessage?.({
        role: 'assistant',
        text: `请求失败：${msg.slice(0, 80)}`,
        channel: 'model',
      });
    } finally {
      inFlightPromptRef.current = false;
      setBusy(null);
      // 状态行收起后不保留流式预览，下一轮重新开始
      setStreamPreview('');
    }
  };

  const handleBuildFromPrompt = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    await runPromptText(promptText);
  };

  const handleAddTextEngrave = async () => {
    const clean = engraveText.trim();
    if (!clean) return;
    let strokes: number[][][] = [];
    let realW = Math.max(12, Math.round(clean.length * engraveFontSize * 0.95));
    let realH = Math.round(engraveFontSize);
    try {
      const res = await previewTextEngrave({
        text: clean,
        font_size_mm: engraveFontSize,
        depth_mm: Math.max(0.05, engraveDepth),
      });
      strokes = res.strokes || [];
      if (res.width_mm > 0) realW = res.width_mm;
      if (res.height_mm > 0) realH = res.height_mm;
    } catch {
      // 后端异常时仍允许先创建特征，后续规划会兜底生成
    }
    const newFeat: FeatureItem = {
      id: `f_eng_txt_${Date.now().toString().slice(-4)}`,
      name: `文字雕刻「${clean}」`,
      type: 'engrave_text',
      x: engraveX,
      y: engraveY,
      length: realW,
      width: realH,
      depth: Math.max(0.05, engraveDepth),
      through: false,
      corner_radius: 0,
      hole_strategy: 'auto',
      wall_finish_allowance: 0,
      floor_finish_allowance: 0,
      chamfer: 0,
      engrave_text: clean,
      engrave_font_size: engraveFontSize,
      engrave_mode: 'line_trace',
      engrave_strokes: strokes,
      enabled: true,
      notes: `60° V型尖刀单线阴刻（${strokes.length} 笔），深 ${engraveDepth}mm`,
    };
    onChangePart({ ...part, features: [...part.features, newFeat] });
    onSelectFeature(newFeat.id);
    setEngraveNotes([
      `已添加文字雕刻「${clean}」（${realW}×${realH}mm，${strokes.length} 条单线笔画，刻深 ${engraveDepth}mm），可在左侧 3D 顶面直接按住左键拖动位置。`,
    ]);
  };

  const handleUploadEngraveImage = async (file: File) => {
    setBusy('engrave_img');
    setErrorMsg('');
    setEngraveNotes([]);
    try {
      const res = await uploadEngraveImage({
        file,
        mode: engraveImgMode,
        width_mm: engraveImgWidth,
        height_mm: engraveImgHeight,
        depth_mm: engraveImgDepth,
        x: Math.round(part.length_x / 2),
        y: Math.round(part.width_y / 2),
      });
      onChangePart({ ...part, features: [...part.features, res.feature] });
      onSelectFeature(res.feature.id);
      const strokeCount = res.feature.engrave_strokes?.length ?? 0;
      setEngraveNotes([
        res.feature.notes ||
          `已提取 ${strokeCount} 条雕刻路径（${engraveImgWidth}×${engraveImgHeight}mm，深 ${engraveImgDepth}mm），并同步到 3D 顶面预览。`,
      ]);
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setBusy(null);
    }
  };

  const handleImageFile = async (file: File) => {
    if (file.size > 60 * 1024 * 1024) {
      setErrorMsg('图片超过 60MB，请压缩后再上传。');
      return;
    }
    setBusy('image');
    setErrorMsg('');
    try {
      const res = await analyzeDrawingImage(file, aiConfig);
      setImgResult(res);
      setCadNotes([]);
      onChangePart(res.part);
    } catch (e) {
      setErrorMsg(String(e));
    } finally {
      setBusy(null);
    }
  };

  const handleCadFile = async (file: File) => {
    if (file.size > 120 * 1024 * 1024) {
      setErrorMsg('3D 模型超过 120MB，请简化后再上传。');
      return;
    }
    setBusy('cad');
    setErrorMsg('');
    try {
      const res = await upload3DModel(file);
      setCadNotes(res.notes);
      setImgResult(null);
      onChangePart(res.part);
    } catch (e) {
      setErrorMsg(String(e));
    } finally {
      setBusy(null);
    }
  };

  const handleDownloadRealStep = async () => {
    setBusy('step');
    setErrorMsg('');
    try {
      const blob = await exportRealStep(part);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${part.id}.step`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setErrorMsg(String(e));
    } finally {
      setBusy(null);
    }
  };

  const handleDownloadCadScript = async () => {
    setErrorMsg('');
    setCadScriptNotes([]);
    try {
      const resp = await fetch('/api/export/cadquery', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(part),
      });
      if (!resp.ok) throw new Error(`CadQuery 脚本导出失败 (${resp.status})`);
      const data = await resp.json();
      if (!data.script) throw new Error('后端未返回 CadQuery 脚本');
      setCadScriptNotes(Array.isArray(data.warnings) ? data.warnings : []);
      const blob = new Blob([data.script], { type: 'text/x-python;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = data.filename || `${part.id}_cadquery.py`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setErrorMsg(String(e));
    }
  };

  const addQuickHole = () => {
    const idx = part.features.filter((f) => f.type === 'hole').length + 1;
    const newHole: FeatureItem = {
      id: `f_hole_new_${Date.now().toString().slice(-4)}`,
      name: `孔 H${idx} (Ø10)`,
      type: 'hole',
      x: Math.round(part.length_x * 0.35),
      y: Math.round(part.width_y * 0.5),
      diameter: 10,
      depth: part.thickness_z,
      through: true,
      corner_radius: 0,
      hole_strategy: 'auto',
      wall_finish_allowance: 0.15,
      floor_finish_allowance: 0.1,
      chamfer: 0,
      enabled: true,
      notes: '手动新增孔特征',
    };
    onChangePart({ ...part, features: [...part.features, newHole] });
    onSelectFeature(newHole.id);
  };

  const addQuickPocket = () => {
    const idx = part.features.filter((f) => f.type === 'pocket' || f.type === 'slot').length + 1;
    const newPocket: FeatureItem = {
      id: `f_pocket_new_${Date.now().toString().slice(-4)}`,
      name: `矩形槽 P${idx}`,
      type: 'pocket',
      x: Math.round(part.length_x * 0.5),
      y: Math.round(part.width_y * 0.5),
      length: Math.min(40, Math.round(part.length_x * 0.45)),
      width: Math.min(24, Math.round(part.width_y * 0.35)),
      depth: Math.min(6, Math.max(2, part.thickness_z - 4)),
      through: false,
      corner_radius: 4,
      hole_strategy: 'auto',
      wall_finish_allowance: 0.15,
      floor_finish_allowance: 0.1,
      chamfer: 0,
      enabled: true,
      notes: '手动新增型腔/槽特征',
    };
    onChangePart({ ...part, features: [...part.features, newPocket] });
    onSelectFeature(newPocket.id);
  };

  const handleDroppedFile = (file: File | null | undefined) => {
    if (!file) return;
    const nm = file.name.toLowerCase();
    if (nm.endsWith('.step') || nm.endsWith('.stp') || nm.endsWith('.stl') || nm.endsWith('.igs') || nm.endsWith('.iges')) {
      void handleCadFile(file);
    } else if (file.type.startsWith('image/')) {
      void handleImageFile(file);
    } else {
      setErrorMsg('仅支持图片、STEP/STP/STL 文件。');
    }
  };

  return (
    <div
      className={'space-y-3 rounded-lg ' + (dragActive ? 'ring-2 ring-blue-400 bg-blue-50/40' : '')}
      onDragOver={(e) => {
        e.preventDefault();
        setDragActive(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragActive(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragActive(false);
        handleDroppedFile(e.dataTransfer.files?.[0]);
      }}
    >
      {/* 紧凑工业分段切换栏（大白话建模 / 雕刻 / 图纸与STEP导入） */}
      <div
        id="tour-import-cards"
        className="grid grid-cols-3 rounded-md bg-[#eef0f4] p-0.5 border border-[#d5dce6]"
      >
        {(
          [
            { id: 'prompt', label: '大白话建模', icon: Sparkles },
            { id: 'engrave', label: '文字/图雕刻', icon: Type },
            { id: 'import', label: '图纸 / STEP', icon: FileBox },
          ] as Array<{ id: Step1Tab; label: string; icon: React.ComponentType<{ className?: string }> }>
        ).map((t) => {
          const Icon = t.icon;
          const active = activeTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className={`h-7 rounded-[5px] text-[11px] font-medium flex items-center justify-center gap-1 transition-all ${
                active
                  ? 'bg-white text-slate-900 shadow-sm border border-[#d5dce6]'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <Icon className={`w-3.5 h-3.5 ${active ? 'text-[#2563eb]' : 'text-slate-400'}`} />
              <span>{t.label}</span>
            </button>
          );
        })}
      </div>

      {errorMsg && (
        <div className="rounded-md border border-red-200 bg-red-50 px-2.5 py-2 text-[11px] text-red-800">
          {errorMsg}
        </div>
      )}

      {dragActive && (
        <div className="rounded-md border border-blue-300 bg-blue-50 px-2.5 py-2 text-[11px] text-blue-800">
          松开即可上传：图片 → 图纸识图；.step / .stl → 导入 3D 模型
        </div>
      )}

      {(busy === 'image' || busy === 'cad') && (
        <div className="rounded-md border border-blue-200 bg-blue-50 px-2.5 py-2 text-[11px] text-blue-800">
          {busy === 'image'
            ? '正在上传图纸并请求 AI 识图，通常 10~60 秒，请不要重复点击…'
            : '正在上传并解析 3D 模型，大文件可能要多等一会儿…'}
        </div>
      )}

      {/* ==================== TAB 1：大白话 AI 建模 ==================== */}
      {activeTab === 'prompt' && (
        <div className="space-y-2.5">
          {/* Fusion 风格 2D 草图绘制与空白草图起步入口 */}
          {onOpenSketch && (
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={onOpenSketch}
                className="flex-1 h-9 px-2.5 rounded-md bg-[#181b20] hover:bg-slate-800 text-white text-xs font-medium flex items-center justify-between gap-1.5 shadow-sm transition-colors"
              >
                <span className="inline-flex items-center gap-1.5 truncate">
                  <PencilRuler className="w-3.5 h-3.5 text-blue-400 shrink-0" />
                  <span className="truncate">2D 草图画板</span>
                </span>
                <span className="text-[10px] px-1.5 py-0.5 rounded bg-blue-600/30 text-blue-200 font-mono shrink-0">
                  {part.sketch_entities?.length ?? 0}
                </span>
              </button>
              {onStartBlankSketch && (
                <button
                  type="button"
                  onClick={onStartBlankSketch}
                  title="清空毛坯和实体，像 Fusion 360 一样从空白 2D 草图开始画轮廓再拉伸"
                  className="h-9 px-2.5 rounded-md border border-[#cfd7e3] bg-white hover:bg-slate-50 text-slate-700 text-[11px] font-medium shrink-0"
                >
                  空白草图起步
                </button>
              )}
            </div>
          )}

          {/* 紧凑多轮 AI 对话建模区（共享跨模块记忆 · 支持追问与直接撤销） */}
          <div className="space-y-2.5">
            <div className="flex items-center justify-between gap-2 px-0.5">
              <div className="flex items-center gap-1.5 min-w-0">
                <MessageSquare className="w-4 h-4 text-[#2563eb] shrink-0" />
                <span className="text-xs font-semibold text-slate-900 truncate">AI 多轮对话建模</span>
                {aiMessages.length > 0 && (
                  <span className="px-1.5 py-0.5 rounded-full bg-blue-50 border border-blue-200 text-[10px] font-medium text-[#2563eb] num-mono shrink-0">
                    {Math.ceil(aiMessages.length / 2)} 轮
                  </span>
                )}
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                {aiMessages.length > 0 && onClearAIMemory && (
                  <button
                    type="button"
                    onClick={onClearAIMemory}
                    title="清空 AI 多轮对话记忆"
                    className="h-6 px-2 rounded-md border border-[#d5dce6] bg-white hover:bg-red-50 hover:text-red-700 hover:border-red-200 text-[10.5px] text-slate-500 inline-flex items-center gap-1 transition-colors"
                  >
                    <Trash2 className="w-3 h-3" />
                    <span>清空</span>
                  </button>
                )}
                <div className="inline-flex rounded-md border border-[#d5dce6] bg-white p-0.5 text-[10.5px]">
                  <button
                    type="button"
                    onClick={() => setIncrementalMode(true)}
                    title="智能多轮模式：说“再加个孔 / 刚才那个往右移 10mm / 撤销上一步”直接修改当前模型"
                    className={`px-2 py-0.5 rounded transition-colors ${
                      incrementalMode ? 'bg-[#181b20] text-white font-medium' : 'text-slate-600'
                    }`}
                  >
                    智能修改
                  </button>
                  <button
                    type="button"
                    onClick={() => setIncrementalMode(false)}
                    title="忽略当前零件，完全从零重新生成"
                    className={`px-2 py-0.5 rounded transition-colors ${
                      !incrementalMode ? 'bg-[#181b20] text-white font-medium' : 'text-slate-600'
                    }`}
                  >
                    清空新建
                  </button>
                </div>
              </div>
            </div>

            <div
              ref={chatScrollRef}
              className="min-h-[210px] max-h-[360px] overflow-y-auto space-y-2.5 rounded-xl border border-[#dce3ee] bg-white p-3"
            >
              {aiMessages.length === 0 && busy !== 'prompt' && (
                <div className="h-full flex flex-col justify-center gap-2 py-3 text-slate-500">
                  <div className="text-xs font-medium text-slate-700">直接用大白话告诉我零件尺寸或修改要求：</div>
                  <div className="flex flex-wrap gap-1.5">
                    {PROMPT_HINTS.map((h) => (
                      <button
                        key={h.label}
                        type="button"
                        onClick={() => {
                          setPromptText(h.text);
                          setIncrementalMode(h.label.includes('增量'));
                        }}
                        className="px-2.5 py-1 rounded-full bg-white hover:bg-blue-50 hover:text-[#2563eb] border border-[#dce2ec] text-[11px] text-slate-600 transition-colors shadow-xs"
                      >
                        {h.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {aiMessages.map((msg, idx) => {
                const isLastAssistant = msg.role === 'assistant' && idx === aiMessages.length - 1;
                const isExpanded = Boolean(expandedMsgIds[msg.id]);
                if (msg.role === 'user') {
                  return (
                    <div key={msg.id} className="flex justify-end">
                      <div className="max-w-[86%] rounded-xl rounded-tr-sm bg-[#181b20] text-white px-3 py-2 text-[12px] leading-relaxed shadow-xs">
                        {msg.text}
                      </div>
                    </div>
                  );
                }
                const hasClarify = Boolean(msg.clarification && msg.clarification.options.length > 0);
                return (
                  <div
                    key={msg.id}
                    className={`rounded-xl rounded-tl-sm border px-3 py-2 text-[12px] space-y-2 shadow-xs ${
                      hasClarify
                        ? 'border-blue-300 bg-blue-50/60'
                        : 'border-[#dde5ef] bg-white'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-start gap-2 min-w-0">
                        {hasClarify ? (
                          <Sparkles className="w-4 h-4 text-[#2563eb] shrink-0 mt-0.5" />
                        ) : (
                          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0 mt-0.5" />
                        )}
                        <span className="text-slate-800 font-medium leading-relaxed break-words">{msg.text}</span>
                        {msg.selfCheck && (
                          msg.selfCheck.length > 0 ? (
                            <div className="mt-1 rounded border border-amber-200 bg-amber-50 px-1.5 py-1 text-[10.5px] text-amber-900">
                              ⚠ 自检：{msg.selfCheck.join(' · ')}
                            </div>
                          ) : (
                            <div className="mt-1 text-[10px] text-emerald-700">🔍 自检通过（数量 / 孔位 / 尺寸与要求一致）</div>
                          )
                        )}
                      </div>
                      <div className="flex items-center gap-1 shrink-0">
                        {isLastAssistant && !hasClarify && canUndo && onUndo && (
                          <button
                            type="button"
                            onClick={onUndo}
                            title="撤销这一步更改 (⌘/Ctrl+Z)"
                            className="px-2 py-0.5 rounded-md border border-slate-200 hover:bg-slate-100 text-[10.5px] text-slate-600 inline-flex items-center gap-1"
                          >
                            <Undo2 className="w-3 h-3" />
                            撤销
                          </button>
                        )}
                        {!hasClarify && msg.detail && msg.detail.length > 0 && (
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedMsgIds((prev) => ({ ...prev, [msg.id]: !prev[msg.id] }))
                            }
                            className="px-1 py-0.5 rounded text-[10px] text-slate-400 hover:text-slate-700 inline-flex items-center"
                          >
                            {isExpanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                          </button>
                        )}
                      </div>
                    </div>
                    {hasClarify && msg.clarification && (() => {
                      const chosenLabel = resolvedClarifyMap[msg.id];
                      const isLocked = Boolean(chosenLabel) || !isLastAssistant;
                      return (
                        <div className="space-y-1.5 pt-0.5">
                          {msg.clarification.options.map((opt, oi) => {
                            const isPicked = chosenLabel === opt.label;
                            return (
                              <button
                                key={oi}
                                type="button"
                                disabled={busy !== null || isLocked}
                                onClick={() => runPromptText(opt.resolved_prompt, opt.label, msg.id)}
                                className={`w-full text-left rounded-lg border px-2.5 py-2 transition-colors ${
                                  isPicked
                                    ? 'border-emerald-400 bg-emerald-50/80 text-emerald-950'
                                    : isLocked
                                      ? 'border-slate-200 bg-slate-50/70 text-slate-400 cursor-not-allowed'
                                      : 'border-blue-200 bg-white hover:border-[#2563eb] hover:bg-blue-50/70 disabled:opacity-50'
                                }`}
                              >
                                <div className="text-[11.5px] font-semibold flex items-center justify-between gap-2">
                                  <span className={isLocked && !isPicked ? 'text-slate-500' : 'text-slate-900'}>
                                    {opt.label}
                                  </span>
                                  <span
                                    className={`text-[10px] font-medium shrink-0 ${
                                      isPicked
                                        ? 'text-emerald-700'
                                        : isLocked
                                          ? 'text-slate-400'
                                          : 'text-[#2563eb]'
                                    }`}
                                  >
                                    {isPicked ? '已选择 ✓' : isLocked ? '已结束' : '点击选择 →'}
                                  </span>
                                </div>
                                {opt.description && (
                                  <div
                                    className={`text-[10.5px] mt-0.5 leading-snug ${
                                      isLocked && !isPicked ? 'text-slate-400' : 'text-slate-500'
                                    }`}
                                  >
                                    {opt.description}
                                  </div>
                                )}
                              </button>
                            );
                          })}
                        </div>
                      );
                    })()}
                    {isExpanded && msg.detail && msg.detail.length > 0 && (
                      <div className="pl-6 pt-1 space-y-0.5 text-[11px] text-slate-500 border-t border-slate-100">
                        {msg.detail.map((d, dIdx) => (
                          <div key={dIdx}>· {d}</div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
              {busy === 'prompt' && (
                <div
                  className="flex items-center gap-2 px-2.5 py-1.5 text-xs text-[#2563eb] font-medium"
                  role="status"
                  aria-live="polite"
                >
                  <Loader2 className="w-4 h-4 animate-spin shrink-0" />
                  <span>AI 正在理解并直接更新 3D 模型...</span>
                  {streamPreview && (
                    <span className="text-[10px] text-slate-500 truncate max-w-[380px]" title={streamPreview}>
                      {streamPreview}
                    </span>
                  )}
                </div>
              )}
            </div>

            <form onSubmit={handleBuildFromPrompt} className="space-y-2">
              <div className="relative">
                <textarea
                  ref={promptTextareaRef}
                  rows={3}
                  value={promptText}
                  onChange={(e) => updatePromptMention(e.target.value, e.target.selectionStart)}
                  onBlur={() => setMentionMenu(null)}
                  onKeyDown={(e) => {
                    if (mentionMenu && mentionOptions.length > 0) {
                      if (e.key === 'ArrowDown') {
                        e.preventDefault();
                        setMentionIndex((i) => (i + 1) % mentionOptions.length);
                        return;
                      }
                      if (e.key === 'ArrowUp') {
                        e.preventDefault();
                        setMentionIndex((i) => (i - 1 + mentionOptions.length) % mentionOptions.length);
                        return;
                      }
                      if (e.key === 'Escape') {
                        e.preventDefault();
                        setMentionMenu(null);
                        return;
                      }
                      if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                        e.preventDefault();
                        const pick = mentionOptions[Math.min(mentionIndex, mentionOptions.length - 1)];
                        applyMentionOption(pick.insert);
                        return;
                      }
                    }
                    if (
                      e.key === 'Enter' &&
                      !e.shiftKey &&
                      !e.nativeEvent.isComposing &&
                      e.keyCode !== 229
                    ) {
                      e.preventDefault();
                      if (promptText.trim() && busy === null) handleBuildFromPrompt();
                    }
                  }}
                  placeholder="用大白话直接建模或修改：如「做一块100×80×20钢板，中心挖Ø20通孔」「把孔径改成24」「顶部四边倒R3圆角」；输入 @ 可引用刀具/特征 (Enter 发送)"
                  className="w-full rounded-lg border border-[#cfd7e3] bg-[#fafbfd] px-3 py-2 text-[12.5px] text-slate-900 placeholder:text-slate-400 focus:bg-white focus:border-[#2563eb] focus:outline-none resize-none leading-relaxed"
                />
                {mentionMenu && mentionOptions.length > 0 && (
                  <div className="absolute left-0 right-0 bottom-full mb-1 z-40 max-h-64 overflow-y-auto rounded-lg border border-[#cbd5e1] bg-white shadow-xl p-1.5">
                    <div className="px-1.5 pb-1 text-[10px] text-slate-400">
                      输入 @ 引用刀具 / 特征（选中后继续输入 @ 可再引用多把刀）
                    </div>
                    {mentionOptions.map((opt, oi) => (
                      <button
                        key={opt.key}
                        type="button"
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => applyMentionOption(opt.insert)}
                        className={`w-full text-left px-2 py-1 rounded flex items-center gap-2 ${
                          oi === mentionIndex ? 'bg-blue-50 text-blue-900' : 'hover:bg-slate-50 text-slate-800'
                        }`}
                      >
                        <span className="text-[11.5px] font-medium truncate">{opt.label}</span>
                        <span className="ml-auto text-[10px] text-slate-400 shrink-0">{opt.hint}</span>
                      </button>
                    ))}
                  </div>
                )}
                {mentionMenu && mentionOptions.length === 0 && (
                  <div className="absolute left-0 right-0 bottom-full mb-1 z-40 rounded-lg border border-[#cbd5e1] bg-white shadow-xl px-3 py-2 text-[11px] text-slate-400">
                    没有匹配的刀具 / 特征。输入 @ 后可直接输入「4」找 Ø4 的刀。
                  </div>
                )}
              </div>

              <div className="flex items-center justify-between gap-2 pt-0.5">
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={addQuickHole}
                    className="h-8 px-2.5 rounded-md border border-[#d5dce6] bg-[#f7f8fa] hover:bg-slate-100 text-[11.5px] text-slate-700 inline-flex items-center gap-1"
                    title="手动添加一个钻孔特征"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    加孔
                  </button>
                  <button
                    type="button"
                    onClick={addQuickPocket}
                    className="h-8 px-2.5 rounded-md border border-[#d5dce6] bg-[#f7f8fa] hover:bg-slate-100 text-[11.5px] text-slate-700 inline-flex items-center gap-1"
                    title="手动添加一个型腔/铣槽特征"
                  >
                    <Layers className="w-3.5 h-3.5" />
                    加槽
                  </button>
                </div>

                <button
                  type="submit"
                  disabled={busy !== null || !promptText.trim()}
                  className="h-8 px-4 rounded-md bg-[#2563eb] hover:bg-[#1d4ed8] disabled:bg-slate-300 text-white text-xs font-medium inline-flex items-center gap-1.5 transition-colors shadow-xs"
                >
                  {busy === 'prompt' ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <CornerDownLeft className="w-3.5 h-3.5" />
                  )}
                  <span>{incrementalMode ? '发送执行' : '新建 3D'}</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ==================== TAB 2：文字 / 图片雕刻 ==================== */}
      {activeTab === 'engrave' && (
        <div className="space-y-2.5">
          {/* 文字单线/中文字雕刻 */}
          <div className="rounded-md border border-[#d5dce6] bg-white p-2.5 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold text-slate-800 flex items-center gap-1">
                <Type className="w-3.5 h-3.5 text-violet-600" />
                文字阴刻（60° V型尖刀）
              </span>
              <span className="text-[10px] text-slate-400">支持英文 / 数字 / 中文</span>
            </div>

            <div className="grid grid-cols-1 gap-1.5">
              <input
                type="text"
                value={engraveText}
                onChange={(e) => setEngraveText(e.target.value)}
                placeholder="输入铭牌号或中文，如 NO.01 / 五娟精工"
                className="h-7 px-2 rounded border border-[#cfd7e3] text-xs text-slate-900 focus:border-[#2563eb] focus:outline-none"
              />
            </div>

            <div className="grid grid-cols-4 gap-1.5">
              <label className="block">
                <span className="text-[10px] text-slate-500">字高(mm)</span>
                <input
                  type="number"
                  min={3}
                  max={60}
                  step={1}
                  value={engraveFontSize}
                  onChange={(e) => setEngraveFontSize(Math.max(3, Number(e.target.value) || 8))}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] num-mono text-xs"
                />
              </label>
              <label className="block">
                <span className="text-[10px] text-slate-500">刻深(mm)</span>
                <input
                  type="number"
                  min={0.05}
                  max={2}
                  step={0.05}
                  value={engraveDepth}
                  onChange={(e) => setEngraveDepth(Math.max(0.05, Number(e.target.value) || 0.3))}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] num-mono text-xs"
                />
              </label>
              <label className="block">
                <span className="text-[10px] text-slate-500">中心 X</span>
                <input
                  type="number"
                  value={engraveX}
                  onChange={(e) => setEngraveX(Number(e.target.value) || 0)}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] num-mono text-xs"
                />
              </label>
              <label className="block">
                <span className="text-[10px] text-slate-500">中心 Y</span>
                <input
                  type="number"
                  value={engraveY}
                  onChange={(e) => setEngraveY(Number(e.target.value) || 0)}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] num-mono text-xs"
                />
              </label>
            </div>

            {part.material_id.includes('steel') && engraveDepth > 0.45 && (
              <div className="text-[10px] text-amber-800 bg-amber-50 border border-amber-200 rounded px-2 py-1">
                钢件尖刀单次刻深超过 0.45mm 易崩尖，步骤 3 将自动分多层轻刻并提高转速。
              </div>
            )}

            <button
              type="button"
              onClick={handleAddTextEngrave}
              disabled={!engraveText.trim()}
              className="w-full h-7 rounded bg-violet-700 hover:bg-violet-800 disabled:bg-slate-300 text-white text-[11px] font-medium transition-colors"
            >
              添加文字雕刻到零件顶面
            </button>
          </div>

          {/* 图片雕刻（线稿阴刻 / 3D 灰度浮雕） */}
          <div className="rounded-md border border-[#d5dce6] bg-white p-2.5 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold text-slate-800 flex items-center gap-1">
                <ImageIcon className="w-3.5 h-3.5 text-violet-600" />
                导入图片雕刻（Logo / 浮雕）
              </span>
            </div>

            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                onClick={() => {
                  setEngraveImgMode('line_trace');
                  setEngraveImgDepth(0.3);
                }}
                className={`p-1.5 rounded border text-left transition-colors ${
                  engraveImgMode === 'line_trace'
                    ? 'border-violet-600 bg-violet-50/70 text-violet-950'
                    : 'border-[#d5dce6] bg-[#fafbfd] text-slate-700'
                }`}
              >
                <div className="text-[11px] font-semibold">线稿 / Logo 阴刻</div>
                <div className="text-[10px] text-slate-500">V型尖刀提取边缘轮廓</div>
              </button>
              <button
                type="button"
                onClick={() => {
                  setEngraveImgMode('relief_raster');
                  setEngraveImgDepth(1.2);
                }}
                className={`p-1.5 rounded border text-left transition-colors ${
                  engraveImgMode === 'relief_raster'
                    ? 'border-violet-600 bg-violet-50/70 text-violet-950'
                    : 'border-[#d5dce6] bg-[#fafbfd] text-slate-700'
                }`}
              >
                <div className="text-[11px] font-semibold">3D 灰度浮雕</div>
                <div className="text-[10px] text-slate-500">球头刀逐行深浅扫描</div>
              </button>
            </div>

            <div className="grid grid-cols-3 gap-1.5">
              <label className="block">
                <span className="text-[10px] text-slate-500">雕刻宽(mm)</span>
                <input
                  type="number"
                  min={10}
                  value={engraveImgWidth}
                  onChange={(e) => setEngraveImgWidth(Math.max(10, Number(e.target.value) || 40))}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] num-mono text-xs"
                />
              </label>
              <label className="block">
                <span className="text-[10px] text-slate-500">雕刻高(mm)</span>
                <input
                  type="number"
                  min={10}
                  value={engraveImgHeight}
                  onChange={(e) => setEngraveImgHeight(Math.max(10, Number(e.target.value) || 28))}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] num-mono text-xs"
                />
              </label>
              <label className="block">
                <span className="text-[10px] text-slate-500">最大深(mm)</span>
                <input
                  type="number"
                  min={0.1}
                  max={5}
                  step={0.1}
                  value={engraveImgDepth}
                  onChange={(e) => setEngraveImgDepth(Math.max(0.1, Number(e.target.value) || 0.4))}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] num-mono text-xs"
                />
              </label>
            </div>

            <button
              type="button"
              disabled={busy !== null}
              onClick={() => engraveImgRef.current?.click()}
              className="w-full h-8 rounded border border-dashed border-violet-400 bg-violet-50/40 hover:bg-violet-50 text-violet-900 text-[11px] font-medium flex items-center justify-center gap-1.5 transition-colors"
            >
              {busy === 'engrave_img' ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Upload className="w-3.5 h-3.5" />
              )}
              <span>选择 PNG / JPG 图片生成雕刻路径</span>
            </button>
            <input
              ref={engraveImgRef}
              type="file"
              accept="image/*"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) handleUploadEngraveImage(f);
                e.target.value = '';
              }}
            />

            {engraveNotes.length > 0 && (
              <div className="rounded border border-violet-200 bg-violet-50/70 px-2.5 py-1.5 text-[11px] text-violet-950 space-y-1">
                {engraveNotes.map((n, i) => (
                  <div key={i}>· {n}</div>
                ))}
              </div>
            )}
          </div>

          {/* 已放置的雕刻项管理：提示支持左侧 3D 顶面直接按住左键自由拖动 + 支持坐标精确微调与一键居中 */}
          {part.features.some((f) => f.type === 'engrave_text' || f.type === 'engrave_image') && (
            <div className="rounded-md border border-[#d5dce6] bg-white p-2.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-semibold text-slate-900">已放置的雕刻项</span>
                <span className="text-[10px] text-violet-700 font-medium">
                  在左侧 3D 顶面按住左键可直接拖动
                </span>
              </div>
              <div className="space-y-1.5">
                {part.features
                  .filter((f) => f.type === 'engrave_text' || f.type === 'engrave_image')
                  .map((f) => (
                    <div
                      key={f.id}
                      className="rounded border border-slate-200 bg-[#fafbfd] px-2 py-1.5 space-y-1.5"
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="text-[11px] font-medium text-slate-800 truncate">
                          {f.type === 'engrave_text'
                            ? `文字「${f.engrave_text || f.name}」`
                            : f.name || '图片雕刻'}
                        </span>
                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            onClick={() =>
                              onChangePart(
                                {
                                  ...part,
                                  features: part.features.map((item) =>
                                    item.id === f.id
                                      ? {
                                          ...item,
                                          x: Number((part.length_x / 2).toFixed(1)),
                                          y: Number((part.width_y / 2).toFixed(1)),
                                        }
                                      : item,
                                  ),
                                },
                                `居中雕刻：${f.name}`,
                              )
                            }
                            className="h-5 px-1.5 rounded border border-slate-200 bg-white hover:bg-slate-100 text-[10px] text-slate-600"
                            title="一键回到零件顶面中心"
                          >
                            居中
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              onChangePart(
                                {
                                  ...part,
                                  features: part.features.filter((item) => item.id !== f.id),
                                },
                                `删除雕刻：${f.name}`,
                              )
                            }
                            className="h-5 px-1.5 rounded border border-red-200 bg-white hover:bg-red-50 text-[10px] text-red-600"
                            title="删除此雕刻项"
                          >
                            删除
                          </button>
                        </div>
                      </div>
                      <div className="grid grid-cols-3 gap-1.5">
                        <label className="block">
                          <span className="text-[9.5px] text-slate-500">中心 X(mm)</span>
                          <input
                            type="number"
                            step={0.5}
                            value={Number(f.x.toFixed(1))}
                            onChange={(e) => {
                              const nx = Math.max(0, Math.min(part.length_x, Number(e.target.value) || 0));
                              onChangePart(
                                {
                                  ...part,
                                  features: part.features.map((item) =>
                                    item.id === f.id ? { ...item, x: nx } : item,
                                  ),
                                },
                                `微调雕刻 X 至 ${nx}`,
                              );
                            }}
                            className="mt-0.5 w-full h-6 px-1.5 rounded border border-[#cfd7e3] bg-white num-mono text-[11px]"
                          />
                        </label>
                        <label className="block">
                          <span className="text-[9.5px] text-slate-500">中心 Y(mm)</span>
                          <input
                            type="number"
                            step={0.5}
                            value={Number(f.y.toFixed(1))}
                            onChange={(e) => {
                              const ny = Math.max(0, Math.min(part.width_y, Number(e.target.value) || 0));
                              onChangePart(
                                {
                                  ...part,
                                  features: part.features.map((item) =>
                                    item.id === f.id ? { ...item, y: ny } : item,
                                  ),
                                },
                                `微调雕刻 Y 至 ${ny}`,
                              );
                            }}
                            className="mt-0.5 w-full h-6 px-1.5 rounded border border-[#cfd7e3] bg-white num-mono text-[11px]"
                          />
                        </label>
                        <label className="block">
                          <span className="text-[9.5px] text-slate-500">刻深(mm)</span>
                          <input
                            type="number"
                            min={0.1}
                            max={5}
                            step={0.1}
                            value={f.depth}
                            onChange={(e) => {
                              const nd = Math.max(0.1, Math.min(5, Number(e.target.value) || 0.25));
                              onChangePart(
                                {
                                  ...part,
                                  features: part.features.map((item) =>
                                    item.id === f.id ? { ...item, depth: nd } : item,
                                  ),
                                },
                                `微调刻深至 ${nd}`,
                              );
                            }}
                            className="mt-0.5 w-full h-6 px-1.5 rounded border border-[#cfd7e3] bg-white num-mono text-[11px]"
                          />
                        </label>
                      </div>
                    </div>
                  ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* ==================== TAB 3：图纸识图 / 导入 STEP ==================== */}
      {activeTab === 'import' && (
        <div className="space-y-2.5">
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => imgInputRef.current?.click()}
              disabled={busy !== null}
              className="flex items-center gap-2 p-2.5 rounded-md border border-[#d5dce6] bg-white hover:border-[#2563eb] hover:bg-blue-50/30 text-left transition-colors"
            >
              <div className="w-7 h-7 rounded bg-blue-50 text-[#2563eb] flex items-center justify-center shrink-0">
                {busy === 'image' ? <Loader2 className="w-4 h-4 animate-spin" /> : <ImageIcon className="w-4 h-4" />}
              </div>
              <div className="min-w-0">
                <div className="text-[11px] font-semibold text-slate-900 truncate">
                  {busy === 'image' ? '正在识图…' : '图纸 / 草图识图'}
                </div>
                <div className="text-[10px] text-slate-500 truncate">多模态 AI 还原 3D</div>
              </div>
            </button>

            <button
              type="button"
              onClick={() => cadInputRef.current?.click()}
              disabled={busy !== null}
              className="flex items-center gap-2 p-2.5 rounded-md border border-[#d5dce6] bg-white hover:border-[#2563eb] hover:bg-blue-50/30 text-left transition-colors"
            >
              <div className="w-7 h-7 rounded bg-slate-100 text-slate-700 flex items-center justify-center shrink-0">
                {busy === 'cad' ? <Loader2 className="w-4 h-4 animate-spin" /> : <FileBox className="w-4 h-4" />}
              </div>
              <div className="min-w-0">
                <div className="text-[11px] font-semibold text-slate-900 truncate">
                  {busy === 'cad' ? '正在解析模型…' : '导入 3D 模型'}
                </div>
                <div className="text-[10px] text-slate-500 truncate">STEP / STP / STL</div>
              </div>
            </button>

            <button
              type="button"
              onClick={handleDownloadRealStep}
              disabled={busy !== null}
              className="flex items-center justify-center gap-1.5 h-7 px-2 rounded border border-emerald-200 bg-emerald-50/70 hover:bg-emerald-100/70 text-emerald-900 text-[11px] font-medium"
            >
              {busy === 'step' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
              <span>导出 .STEP</span>
            </button>

            <button
              type="button"
              onClick={handleDownloadCadScript}
              disabled={busy !== null}
              title="导出 CadQuery 基础重建脚本；未写入的特征会在下载后列在下方"
              className="flex items-center justify-center gap-1.5 h-7 px-2 rounded border border-[#d5dce6] bg-white hover:bg-slate-50 text-slate-700 text-[11px] font-medium"
            >
              <Code2 className="w-3.5 h-3.5 text-[#2563eb]" />
              <span>导出 CadQuery 基础脚本</span>
            </button>

            {cadScriptNotes.length > 0 && (
              <div className="col-span-2 rounded-md border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11px] text-amber-900 leading-relaxed">
                <div className="font-semibold">CadQuery 基础脚本已下载；以下内容未写入实体：</div>
                {cadScriptNotes.map((note, i) => (
                  <div key={i}>· {note}</div>
                ))}
                <div className="text-amber-800/80">需要完整几何请使用「导出 .STEP」。</div>
              </div>
            )}

            <input
              ref={imgInputRef}
              type="file"
              accept="image/*"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) handleImageFile(f);
                e.target.value = '';
              }}
            />
            <input
              ref={cadInputRef}
              type="file"
              accept=".step,.stp,.stl,.igs,.iges"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) handleCadFile(f);
                e.target.value = '';
              }}
            />
          </div>

          {imgResult && (
            <div className="rounded-md border border-amber-200 bg-amber-50/80 p-2.5 space-y-1.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-amber-900">AI 图纸识别结果（请核对尺寸）</span>
                <span className="text-[10px] text-amber-700">{imgResult.provider_label}</span>
              </div>
              {imgResult.confidence_notes.map((n, i) => (
                <p key={i} className="text-[11px] text-amber-800 leading-relaxed">· {n}</p>
              ))}
              {imgResult.items_to_verify.map((v, i) => (
                <p key={i} className="text-[11px] font-medium text-amber-950">! {v}</p>
              ))}
              <label className="flex items-center gap-2 pt-1 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={part.dimensions_verified}
                  onChange={(e) => onChangePart({ ...part, dimensions_verified: e.target.checked })}
                />
                <span className="text-[11px] font-semibold text-amber-950">我已核对 3D 模型尺寸与原图一致</span>
              </label>
            </div>
          )}

          {cadNotes.length > 0 && (
            <div className="rounded-md border border-emerald-200 bg-emerald-50/70 px-2.5 py-2 text-[11px] text-emerald-900 space-y-1">
              {cadNotes.map((n, i) => (
                <div key={i} className="flex items-start gap-1.5">
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0 mt-0.5" />
                  <span>{n}</span>
                </div>
              ))}
            </div>
          )}
          {(Boolean(part.custom_mesh_positions && part.custom_mesh_positions.length >= 9) || part.features.some((f) => ['revolve', 'sweep', 'loft', 'shell'].includes(f.type))) && (
            <div className="rounded-md border border-violet-200 bg-violet-50/60 p-2.5 space-y-2">
              <div className="text-[11px] font-semibold text-violet-900">3D 曲面加工（Beta）— 不知道选哪个？</div>
              <div className="text-[10.5px] leading-relaxed text-violet-900/80">
                导入的曲面零件可以按下面 3 种方式加工。新手直接点 <b>「一键推荐」</b>：
              <span className="block text-[10px] text-violet-700">已含 3D 建模特征（旋转/扫掠/放样/抽壳）时，用内核 B-Rep 三角化网格自动接 3D 曲面刀路。</span>
                先 <b>开粗</b>（把大块余料挖掉）→ 再 <b>等高精加工</b>（沿每层轮廓把侧壁刮光）。
              </div>
              <div className="grid gap-1">
                {([
                  { t: 'surface_rough' as const, title: '① 3D 曲面开粗', desc: '分层挖掉毛坯余料，留 0.1~0.15mm 给精加工' },
                  { t: 'surface_waterline' as const, title: '② 等高（水线）精加工', desc: '沿每层高度画等高轮廓线走刀，适合陡壁' },
                  { t: 'surface_finish' as const, title: '③ 平行精加工', desc: '像割草机一样来回横扫曲面，适合缓坡/顶面' },
                ]).map((o) => {
                  const done = part.features.some((f) => f.type === o.t);
                  return (
                    <button
                      key={o.t}
                      type="button"
                      disabled={done}
                      onClick={() => {
                        const sf = makeSurfaceFeature(part, o.t);
                        onChangePart({ ...part, features: [...part.features, sf] }, o.title);
                        onSelectFeature(sf.id);
                      }}
                      className={`text-left rounded-md border px-2 py-1.5 transition-colors ${
                        done
                          ? 'border-emerald-200 bg-emerald-50 text-emerald-700 cursor-default'
                          : 'border-violet-300 bg-white hover:bg-violet-100 text-violet-900 cursor-pointer'
                      }`}
                    >
                      <span className="text-[11px] font-medium">{o.title}{done ? '（已添加）' : ''}</span>
                      <span className="block text-[10px] text-slate-500 mt-0.5">{o.desc}</span>
                    </button>
                  );
                })}
              </div>
              <button
                type="button"
                onClick={() => {
                  const add: FeatureItem[] = [];
                  if (!part.features.some((f) => f.type === 'surface_rough')) {
                    add.push(makeSurfaceFeature(part, 'surface_rough'));
                  }
                  if (!part.features.some((f) => f.type === 'surface_waterline')) {
                    add.push(makeSurfaceFeature(part, 'surface_waterline'));
                  }
                  if (add.length > 0) {
                    onChangePart({ ...part, features: [...part.features, ...add] }, '添加 3D 曲面推荐流程（开粗 + 等高精加工）');
                  }
                }}
                className="w-full h-7 rounded-md border border-violet-300 bg-violet-100 hover:bg-violet-200 text-violet-900 text-[11px] font-medium"
              >
                新手推荐：一键添加「开粗 → 等高精加工」流程
              </button>
            </div>
          )}

        </div>
      )}

      {/* 基准面：平行顶面任意 Z 高度 → 在该高度新建 2D 草图 */}
      {onOpenDatumPlaneSketch && (
        <details className="mt-2 rounded-md border border-amber-200 bg-amber-50/60 px-2.5 py-1.5">
          <summary className="cursor-pointer text-[11px] font-semibold text-amber-900">
            基准面 · 任意 Z 高度草图
            <span className="ml-1 font-normal text-amber-700">（{(part.datum_planes ?? []).length} 个）</span>
          </summary>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px]">
            <span className="text-amber-900">Z =</span>
            <input
              type="number"
              step={0.5}
              value={datumZ}
              onChange={(e) => setDatumZ(e.target.value)}
              className="w-20 h-6 px-1.5 rounded border border-amber-300 bg-white num-mono text-[11px]"
              title="0 = 顶面，往下为负（范围：-(厚度-0.2) ~ -0.2）"
            />
            <span className="text-[10px] text-amber-700">0=顶面，往下为负</span>
            <button
              type="button"
              onClick={() => {
                const raw = Number(datumZ);
                if (!Number.isFinite(raw)) {
                  setDatumMsg('请输入有效的 Z 高度');
                  return;
                }
                const off = clampDatumOffset(part, raw);
                if (datumOffsetExists(part, off)) {
                  setDatumMsg(`Z=${off} 已有基准面`);
                  return;
                }
                const dp: DatumPlane = { id: `dp_${Date.now().toString().slice(-6)}`, name: `Z=${off}`, offset: off };
                onChangePart({ ...part, datum_planes: [...(part.datum_planes ?? []), dp] }, `新建基准面 Z=${off}`);
                setDatumMsg('');
              }}
              className="h-6 px-2 rounded bg-amber-600 hover:bg-amber-700 text-white text-[10.5px] font-medium"
            >
              新建基准面
            </button>
            {datumMsg && <span className="text-[10px] text-red-600">{datumMsg}</span>}
          </div>
          {(part.datum_planes ?? []).length > 0 && (
            <ul className="mt-1.5 space-y-1">
              {(part.datum_planes ?? []).map((dp) => (
                <li
                  key={dp.id}
                  className="flex items-center justify-between gap-2 rounded border border-amber-200 bg-white px-2 py-1 text-[10.5px]"
                >
                  <span className="num-mono text-amber-900">{datumPlaneName(dp)}</span>
                  <span className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => onOpenDatumPlaneSketch(dp)}
                      className="h-5 px-1.5 rounded border border-amber-300 bg-amber-50 hover:bg-amber-100 text-amber-900 text-[10px] font-medium"
                    >
                      在此面画草图
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        onChangePart(
                          { ...part, datum_planes: (part.datum_planes ?? []).filter((x) => x.id !== dp.id) },
                          `删除基准面 ${datumPlaneName(dp)}`,
                        )
                      }
                      className="h-5 px-1.5 rounded border border-red-200 bg-white hover:bg-red-50 text-red-600 text-[10px]"
                    >
                      删除
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="mt-1 text-[10px] text-amber-700/90">
            基准面是平行顶面的水平面：在任意高度画草图 → 拉伸切除/凸台，深度自动按该高度衔接。
          </p>
        </details>
      )}
      {/* ==================== OpenCASCADE 实体内核体检（统一 B-Rep：体积/面积/面数/有效性） ==================== */}
      {onRunSolidKernel && (
        <div className="mt-2 rounded-md border border-sky-200 bg-sky-50/60 px-2.5 py-2">
          <div className="flex items-center justify-between gap-2">
            <div className="text-[11px] font-semibold text-sky-900">
              实体内核体检 <span className="font-normal text-sky-700">OpenCASCADE B-Rep</span>
            </div>
            <button
              type="button"
              onClick={onRunSolidKernel}
              disabled={solidKernelBusy}
              className="h-6 px-2 rounded bg-sky-700 hover:bg-sky-800 disabled:opacity-50 text-white text-[10.5px] font-medium"
            >
              {solidKernelBusy ? '内核计算中…' : solidKernel ? '重新体检' : '运行内核体检'}
            </button>
          </div>
          {!solidKernel && !solidKernelBusy && (
            <div className="mt-1 text-[10.5px] text-sky-800/80">
              把当前特征树交给后端 OCC 建成同一个精确 B-Rep 实体，并三角化回传 3D 视口（视口左上角出现「内核实体」按钮可叠加查看）。
            </div>
          )}
          {solidKernel && !solidKernel.available && (
            <div className="mt-1 text-[10.5px] text-red-700">内核不可用：{solidKernel.reason ?? '未知原因'}</div>
          )}
          {solidKernel?.available && solidKernel.stats && (
            <div className="mt-1 grid grid-cols-2 gap-x-3 gap-y-0.5 text-[10.5px] text-sky-900 num-mono">
              <span>体积 {((solidKernel.stats.volume_mm3 ?? 0) / 1000).toFixed(2)} cm³</span>
              <span>表面积 {(solidKernel.stats.area_mm2 ?? 0).toFixed(0)} mm²</span>
              <span>面 {solidKernel.stats.faces} · 边 {solidKernel.stats.edges} · 实体 {solidKernel.stats.solids}</span>
              <span className={solidKernel.stats.valid ? 'text-emerald-700' : 'text-red-600'}>
                {solidKernel.stats.valid ? '✓ 拓扑有效 (BRepCheck)' : '✗ 拓扑无效'}
              </span>
              <span className="col-span-2">
                网格 {solidKernel.mesh?.vertex_count ?? 0} 点 / {solidKernel.mesh?.triangle_count ?? 0} 三角面
              </span>
            </div>
          )}
          {solidKernel?.stats?.notes && solidKernel.stats.notes.length > 0 && (
            <div className="mt-1 text-[10px] text-sky-800">{solidKernel.stats.notes.join(' · ')}</div>
          )}
        </div>
      )}
      {/* ==================== 可折叠精简底栏：手动微调外形与尺寸（默认收起，不占 AI 建模空间） ==================== */}
      <div className="border-t border-[#dde3ec] pt-2">
        <button
          type="button"
          onClick={() => setShowManualSize((v) => !v)}
          className="w-full flex items-center justify-between px-1 py-1 text-[11px] text-slate-600 hover:text-slate-900 transition-colors"
        >
          <span className="font-medium">
            手动微调尺寸 / 顶边倒角
            <span className="ml-1.5 num-mono text-[10.5px] text-slate-400">
              {part.length_x}×{part.width_y}×{part.thickness_z}mm
              {(part.top_fillet ?? 0) > 0 ? ` · R${part.top_fillet}` : (part.edge_chamfer ?? 0) > 0 ? ` · C${part.edge_chamfer}` : ''}
            </span>
          </span>
          {showManualSize ? <ChevronUp className="w-3.5 h-3.5 text-slate-400" /> : <ChevronDown className="w-3.5 h-3.5 text-slate-400" />}
        </button>

        {showManualSize && (
          <div className="mt-2 space-y-2.5 px-0.5">

        <div className="grid grid-cols-5 gap-1">
          {(
            [
              { v: 'rectangular', label: '矩形' },
              { v: 'circular', label: '圆形' },
              { v: 'l_shaped', label: 'L型' },
              { v: 'clamp_profile', label: '抱箍' },
              { v: 'freeform', label: '自由异形' },
            ] as Array<{ v: PartShape; label: string }>
          ).map((item) => {
            const cur = part.part_shape ?? 'rectangular';
            return (
              <button
                key={item.v}
                type="button"
                onClick={() => {
                  const next: PartModel = { ...part, part_shape: item.v };
                  if (item.v === 'freeform' && (!next.outline_points || next.outline_points.length < 3)) {
                    const lx = next.length_x;
                    const ly = next.width_y;
                    next.outline_points = [
                      [0, ly * 0.12],
                      [lx * 0.35, ly * 0.12],
                      [lx * 0.6, ly * 0.45],
                      [lx * 0.85, ly * 0.28],
                      [lx, ly * 0.55],
                      [lx * 0.82, ly],
                      [lx * 0.5, ly * 0.85],
                      [lx * 0.3, ly * 0.65],
                      [0, ly * 0.65],
                    ];
                  }
                  if (item.v === 'circular') {
                    const d = Math.min(part.length_x, part.width_y);
                    next.length_x = d;
                    next.width_y = d;
                    next.stock_shape = 'cylindrical';
                    next.stock_diameter = Math.max(d + 8, part.stock_diameter ?? d + 12);
                    next.stock_x = next.stock_diameter;
                    next.stock_y = next.stock_diameter;
                  } else if (item.v === 'l_shaped') {
                    next.stock_shape = 'l_shaped';
                    next.stock_diameter = null;
                  } else {
                    // 切回矩形/抱箍/自由异形时同步毛坯形态，杜绝“圆形毛坯套长方体”残留
                    next.stock_shape = 'rectangular';
                    next.stock_diameter = null;
                    next.stock_x = Math.max(next.length_x + 4, next.stock_x);
                    next.stock_y = Math.max(next.width_y + 4, next.stock_y);
                  }
                  onChangePart(next);
                }}
                className={`h-6 rounded border text-[10.5px] font-medium transition-colors ${
                  cur === item.v
                    ? 'bg-[#181b20] border-[#181b20] text-white'
                    : 'bg-[#f7f8fa] border-[#d5dce6] text-slate-700 hover:bg-slate-100'
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </div>

        <div className="grid grid-cols-3 gap-1.5">
          {[
            { label: part.part_shape === 'circular' ? '外径 Ø' : '长度 X', key: 'length_x' as const },
            { label: part.part_shape === 'circular' ? '外径 Y' : '宽度 Y', key: 'width_y' as const },
            { label: '厚度 Z', key: 'thickness_z' as const },
          ].map((dim) => (
            <label key={dim.key} className="block">
              <span className="text-[10px] text-slate-500">{dim.label}</span>
              <input
                type="number"
                step="0.5"
                min="5"
                value={part[dim.key]}
                onChange={(e) => {
                  const val = Math.max(5, Number(e.target.value) || 10);
                  const next = { ...part, [dim.key]: val };
                  if (part.part_shape === 'circular' && (dim.key === 'length_x' || dim.key === 'width_y')) {
                    next.length_x = val;
                    next.width_y = val;
                    next.stock_diameter = Math.max(next.stock_diameter ?? 0, val + 8);
                    next.stock_x = next.stock_diameter;
                    next.stock_y = next.stock_diameter;
                  } else {
                    if (dim.key === 'length_x') next.stock_x = Math.max(next.stock_x, val + 4);
                    if (dim.key === 'width_y') next.stock_y = Math.max(next.stock_y, val + 4);
                  }
                  if (dim.key === 'thickness_z') next.stock_z = Math.max(next.stock_z, val + next.stock_top_allowance);
                  onChangePart(next);
                }}
                className="mt-0.5 w-full h-7 px-2 rounded border border-[#cfd7e3] num-mono text-xs text-slate-900 focus:border-[#2563eb] focus:outline-none"
              />
            </label>
          ))}
        </div>

        <div className="grid grid-cols-2 gap-1.5 pt-1 border-t border-slate-100">
          {(
            [
              {
                kind: 'fillet' as const,
                label: '顶边圆润 R (球头刀)',
                max: 8,
                value: part.top_fillet ?? 0,
                tip: '真实圆弧过渡 R角；CAM 自动调用 T09 球头刀 3D 轮廓多刀扫掠（或换用专用圆角刀）',
              },
              {
                kind: 'chamfer' as const,
                label: '顶边斜角 C (45°刀)',
                max: 3.5,
                value: part.edge_chamfer ?? 0,
                tip: '45° 平直倒角 C角；CAM 自动调用 T08 90° 倒角刀一刀去毛刺',
              },
            ] as const
          ).map((ctrl) => (
            <label key={ctrl.kind} className="block" title={ctrl.tip}>
              <span className="text-[10px] text-slate-500">{ctrl.label}</span>
              <input
                type="number"
                step="0.5"
                min="0"
                max={ctrl.max}
                value={ctrl.value}
                onChange={(e) => {
                  const val = Math.max(0, Math.min(ctrl.max, Number(e.target.value) || 0));
                  const isFillet = ctrl.kind === 'fillet';
                  const filtered = part.features.filter(
                    (f) => f.type !== 'fillet_edge' && f.type !== 'chamfer_edge',
                  );
                  if (val >= 0.2) {
                    filtered.push({
                      id: isFillet ? 'f_fillet_outer' : 'f_chamfer_outer',
                      name: isFillet ? `顶面外边缘圆润圆角 R${val}` : `顶面外边缘倒斜角 C${val}`,
                      type: isFillet ? 'fillet_edge' : 'chamfer_edge',
                      x: part.length_x / 2,
                      y: part.width_y / 2,
                      length: part.length_x,
                      width: part.width_y,
                      depth: val,
                      through: false,
                      corner_radius: 0,
                      hole_strategy: 'auto',
                      wall_finish_allowance: 0,
                      floor_finish_allowance: 0,
                      chamfer: isFillet ? 0 : val,
                      top_fillet: isFillet ? val : 0,
                      enabled: true,
                      notes: isFillet
                        ? 'T09 球头刀 3D 轮廓圆弧多刀扫掠（或换用专用圆角刀）'
                        : 'T08 90° 倒角刀自动去毛刺倒斜角',
                    });
                  }
                  onChangePart({
                    ...part,
                    top_fillet: isFillet ? val : 0,
                    top_edge_fillets: {},
                    edge_chamfer: isFillet ? 0 : val,
                    edge_chamfers: {},
                    features: filtered,
                  });
                }}
                className="mt-0.5 w-full h-7 px-2 rounded border border-[#cfd7e3] num-mono text-xs text-slate-900 focus:border-[#2563eb] focus:outline-none"
              />
            </label>
          ))}
        </div>

        {/* 抽壳：顶面开口等壁厚抽壳（shell feature，solid_kernel B-Rep） */}
        {(() => {
          const shellFeat = part.features.find((f) => f.type === 'shell');
          const shellVal = shellFeat ? Number(shellFeat.depth) || 0 : 0;
          const maxShell = Math.max(0.5, Math.min(part.length_x, part.width_y) / 2 - 0.5);
          return (
            <label
              className="mt-1.5 block pt-1.5 border-t border-slate-100"
              title="顶面开口的等壁厚抽壳（OpenCASCADE B-Rep MakeThickSolid）；这是建模特征，3 轴刀路需自己加型腔工序"
            >
              <span className="text-[10px] text-slate-500">抽壳壁厚 (mm) · 顶面开口</span>
              <input
                type="number"
                step="0.5"
                min="0"
                max={maxShell}
                value={shellVal}
                onChange={(e) => {
                  const val = Math.max(0, Math.min(maxShell, Number(e.target.value) || 0));
                  const filtered = part.features.filter((f) => f.type !== 'shell');
                  if (val >= 0.2) {
                    filtered.unshift({
                      id: 'f_shell',
                      name: `抽壳 壁厚${val}mm（顶面开口）`,
                      type: 'shell',
                      x: part.length_x / 2,
                      y: part.width_y / 2,
                      length: part.length_x,
                      width: part.width_y,
                      depth: val,
                      through: true,
                      corner_radius: 0,
                      hole_strategy: 'auto',
                      wall_finish_allowance: 0,
                      floor_finish_allowance: 0,
                      chamfer: 0,
                      enabled: true,
                      notes: '顶面开口等壁厚抽壳（OpenCASCADE B-Rep MakeThickSolid 建模特征）',
                    });
                  }
                  onChangePart({ ...part, features: filtered });
                }}
                className="mt-0.5 w-full h-7 px-2 rounded border border-[#cfd7e3] num-mono text-xs text-slate-900 focus:border-[#2563eb] focus:outline-none"
              />
              <span className="text-[10px] text-slate-400">建模特征：实体做顶面开口的等壁厚抽壳（用内核体检可看体积变化）</span>
            </label>
          );
        })()}
          </div>
        )}
      </div>
    </div>
  );
};
