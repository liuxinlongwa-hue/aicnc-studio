import type {
  AgentPlanResponse,
  AgentSettings,
  AIChatTurn,
  AIOptimizeParamsResponse,
  AIProviderConfig,
  AISketchAssistResponse,
  CutAggressiveness,
  FeatureItem,
  FeatureReviewResponse,
  GlobalCommandResponse,
  GlobalCutParams,
  GlobalOption,
  ImageAnalyzeResponse,
  MachineOverride,
  MachineProfile,
  OperationOverride,
  OperationPlan,
  PartModel,
  PlanResponse,
  PostConfig,
  PresetsResponse,
  SelectedGeomRef,
  ServerAIStatus,
  TextToCADResponse,
  ToolChangeMode,
  ToolItem,
  CustomGCode,
  SolidMeshResponse,
} from '../types/cnc';


export function runAiAgent(payload: {
  goal: string;
  part: PartModel;
  machine_id: string;
  custom_machine?: MachineProfile | null;
  machine_override?: MachineOverride | null;
  tools: ToolItem[];
  overrides: OperationOverride[];
  cut_aggressiveness: CutAggressiveness;
  ai_config: AIProviderConfig;
  max_rounds?: number;
  current_settings: AgentSettings;
}): Promise<AgentPlanResponse> {
  return requestJson<AgentPlanResponse>(`${API_BASE}/ai/agent-plan`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function runGlobalCommand(payload: {
  goal: string;
  part: PartModel;
  machine: MachineProfile;
  machines: GlobalOption[];
  materials: GlobalOption[];
  tools: ToolItem[];
  overrides: OperationOverride[];
  settings: AgentSettings;
  ai_config?: AIProviderConfig | null;
  mentions?: { kind: 'tool' | 'feature' | 'machine' | 'material'; id: string; label?: string }[];
  chat_history?: AIChatTurn[];
  safety_checks?: Array<Record<string, unknown>>;
  operations_summary?: Array<Record<string, unknown>>;
}): Promise<GlobalCommandResponse> {
  return requestJson<GlobalCommandResponse>(`${API_BASE}/ai/global-command`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export interface GlobalCapabilityItem {
  name: string;
  order: number;
  description: string;
  json_spec: string;
}

/** 获取全局 AI 助手当前已注册的全部能力（与后端注册表自动同步）。 */
export function fetchGlobalCapabilities(): Promise<{ capabilities: GlobalCapabilityItem[] }> {
  return requestJson<{ capabilities: GlobalCapabilityItem[] }>(`${API_BASE}/ai/global-capabilities`);
}

/** 对两个特征执行后端 Shapely 通用布尔运算（union / difference / intersect）。 */
export function booleanCombineFeatures(payload: {
  part: PartModel;
  target_id: string;
  tool_id: string;
  mode?: 'union' | 'difference' | 'intersect';
}): Promise<{ part: PartModel; notes: string[] }> {
  return requestJson<{ part: PartModel; notes: string[] }>(`${API_BASE}/model/boolean`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

const API_BASE = '/api';

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    const txt = await resp.text();
    throw new Error(`接口错误 (${resp.status}): ${txt.slice(0, 200)}`);
  }
  return (await resp.json()) as T;
}

export function fetchPresets(): Promise<PresetsResponse> {
  return requestJson<PresetsResponse>(`${API_BASE}/presets`);
}

export interface GeneratePlanOptions {
  signal?: AbortSignal;
  bypassCache?: boolean;
}

const planResponseCache = new Map<string, PlanResponse>();
const PLAN_RESPONSE_CACHE_MAX = 4;

export function generatePlan(
  payload: {
    part: PartModel;
    machine_id: string;
    custom_machine?: MachineProfile | null;
    machine_override?: MachineOverride | null;
    tool_change_mode: ToolChangeMode;
    cut_aggressiveness?: CutAggressiveness;
    minimize_tool_changes?: boolean;
    use_arcs?: boolean;
    use_line_numbers?: boolean;
    use_hsm_smoothing?: boolean;
    include_flip_setup?: boolean;
    work_rotation_deg?: number;
    include_dry_run_trace?: boolean;
    include_soft_jaw_fixture?: boolean;
    tools: ToolItem[];
    overrides: OperationOverride[];
    global_cut?: GlobalCutParams | null;
    custom_gcode?: CustomGCode | null;
    post_config?: PostConfig | null;
  },
  options?: GeneratePlanOptions,
): Promise<PlanResponse> {
  const body = JSON.stringify(payload);
  if (!options?.bypassCache) {
    const cached = planResponseCache.get(body);
    if (cached) return Promise.resolve(cached);
  }
  return requestJson<PlanResponse>(`${API_BASE}/plan`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body,
    signal: options?.signal,
  }).then((res) => {
    if (planResponseCache.size >= PLAN_RESPONSE_CACHE_MAX) {
      const oldest = planResponseCache.keys().next().value;
      if (oldest !== undefined) planResponseCache.delete(oldest);
    }
    planResponseCache.set(body, res);
    return res;
  });
}

export async function exportZipBundle(payload: {
  part: PartModel;
  machine_id: string;
  custom_machine?: MachineProfile | null;
  machine_override?: MachineOverride | null;
  tool_change_mode: ToolChangeMode;
  cut_aggressiveness?: CutAggressiveness;
  minimize_tool_changes?: boolean;
  use_arcs?: boolean;
  use_line_numbers?: boolean;
  use_hsm_smoothing?: boolean;
  include_flip_setup?: boolean;
  work_rotation_deg?: number;
  include_dry_run_trace?: boolean;
  include_soft_jaw_fixture?: boolean;
  tools: ToolItem[];
  overrides: OperationOverride[];
  global_cut?: GlobalCutParams | null;
  custom_gcode?: CustomGCode | null;
  post_config?: PostConfig | null;
}): Promise<Blob> {
  const resp = await fetch(`${API_BASE}/export-zip`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    throw new Error(`打包导出失败 (${resp.status})`);
  }
  return resp.blob();
}

export async function exportSetupSheetHtml(payload: {
  part: PartModel;
  machine_id: string;
  custom_machine?: MachineProfile | null;
  machine_override?: MachineOverride | null;
  tool_change_mode: ToolChangeMode;
  cut_aggressiveness?: CutAggressiveness;
  minimize_tool_changes?: boolean;
  use_arcs?: boolean;
  use_line_numbers?: boolean;
  use_hsm_smoothing?: boolean;
  include_flip_setup?: boolean;
  work_rotation_deg?: number;
  include_dry_run_trace?: boolean;
  include_soft_jaw_fixture?: boolean;
  tools: ToolItem[];
  overrides: OperationOverride[];
  global_cut?: GlobalCutParams | null;
  custom_gcode?: CustomGCode | null;
  post_config?: PostConfig | null;
}): Promise<string> {
  const resp = await fetch(`${API_BASE}/export/setup-sheet`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    throw new Error(`生成工艺指导书失败 (${resp.status})`);
  }
  return resp.text();
}

export async function fetchSolidMesh(part: PartModel, deflection = 0.15): Promise<SolidMeshResponse> {
  return requestJson<SolidMeshResponse>(`${API_BASE}/solid/mesh`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ part, deflection }),
  });
}


export async function exportRealStep(part: PartModel): Promise<Blob> {
  const resp = await fetch(`${API_BASE}/export/step`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(part),
  });
  if (!resp.ok || resp.headers.get('content-type')?.includes('application/json')) {
    throw new Error('当前环境未能导出 STEP 文件');
  }
  return resp.blob();
}

export async function upload3DModel(file: File): Promise<{ part: PartModel; notes: string[] }> {
  const form = new FormData();
  form.append('file', file);
  return requestJson<{ part: PartModel; notes: string[] }>(`${API_BASE}/import/model`, {
    method: 'POST',
    body: form,
  });
}

export async function analyzeDrawingImage(
  file: File,
  aiConfig: AIProviderConfig,
): Promise<ImageAnalyzeResponse> {
  const form = new FormData();
  form.append('file', file);
  form.append('ai_config_json', JSON.stringify(aiConfig));
  return requestJson<ImageAnalyzeResponse>(`${API_BASE}/ai/analyze-image`, {
    method: 'POST',
    body: form,
  });
}

export function reviewFeaturesWithAI(payload: {
  part: PartModel;
  selected_feature_ids: string[];
  selected_geom_refs?: SelectedGeomRef[];
  user_prompt: string;
  mode: 'review' | 'modify';
  machine_id: string;
  tool_change_mode: ToolChangeMode;
  tools: ToolItem[];
  ai_config: AIProviderConfig;
  chat_history?: AIChatTurn[];
  recent_actions?: string[];
  current_overrides?: OperationOverride[];
  current_operations?: OperationPlan[];
}): Promise<FeatureReviewResponse> {
  return requestJson<FeatureReviewResponse>(`${API_BASE}/ai/review-features`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function buildPartFromPrompt(payload: {
  prompt: string;
  current_part: PartModel | null;
  ai_config: AIProviderConfig;
  chat_history?: AIChatTurn[];
  recent_actions?: string[];
  mentions?: { kind: 'tool' | 'feature'; id: string; label?: string }[];
  tools?: ToolItem[];
}): Promise<TextToCADResponse> {
  return requestJson<TextToCADResponse>(`${API_BASE}/ai/build-from-prompt`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export async function buildPartFromPromptStream(
  payload: {
    prompt: string;
    current_part: PartModel | null;
    ai_config: AIProviderConfig;
    chat_history?: AIChatTurn[];
    recent_actions?: string[];
    mentions?: { kind: 'tool' | 'feature'; id: string; label?: string }[];
    tools?: ToolItem[];
  },
  onDelta: (text: string) => void,
  signal?: AbortSignal,
): Promise<TextToCADResponse> {
  const resp = await fetch(`${API_BASE}/ai/build-from-prompt/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
  if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  let result: TextToCADResponse | null = null;
  const handleLine = (line: string) => {
    if (!line) return;
    const ev = JSON.parse(line);
    if (ev.type === 'delta') onDelta(String(ev.text || ''));
    else if (ev.type === 'result') result = ev.data as TextToCADResponse;
    else if (ev.type === 'error') throw new Error(String(ev.message || 'AI 流式请求失败'));
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) {
      buf += dec.decode();
      const tail = buf.trim();
      if (tail) handleLine(tail);
      break;
    }
    buf += dec.decode(value, { stream: true });
    let idx: number;
    while ((idx = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, idx).trim();
      buf = buf.slice(idx + 1);
      handleLine(line);
    }
  }
  if (!result) throw new Error('AI 流式响应缺失结果');
  return result;
}


export async function solveSketchConstraints(part: PartModel): Promise<{ part: PartModel; notes: string[] }> {
  return requestJson<{ part: PartModel; notes: string[] }>(`${API_BASE}/sketch/solve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ part }),
  });
}

export async function exportSketchDxf(part: PartModel): Promise<Blob> {
  const resp = await fetch(`${API_BASE}/sketch/export-dxf`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(part),
  });
  if (!resp.ok) throw new Error(`导出 DXF 失败 (HTTP ${resp.status})`);
  return resp.blob();
}

export async function importSketchDxf(file: File): Promise<{
  entities: PartModel['sketch_entities'];
  meta: { total: number; counts: Record<string, number> };
}> {
  const fd = new FormData();
  fd.append('file', file);
  const resp = await fetch(`${API_BASE}/sketch/import-dxf`, { method: 'POST', body: fd });
  if (!resp.ok) throw new Error(`导入 DXF 失败 (HTTP ${resp.status})`);
  return resp.json();
}


export function previewTextEngrave(payload: {
  text: string;
  font_size_mm: number;
  depth_mm: number;
}): Promise<{ strokes: number[][][]; width_mm: number; height_mm: number; stroke_count: number }> {
  return requestJson(`${API_BASE}/engrave/text`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function previewVCarveEngrave(payload: {
  outer_contour: number[][];
  holes?: number[][][];
  angle_deg?: number;
  max_depth_mm?: number;
  step_mm?: number;
}): Promise<{ strokes: number[][][]; stroke_count: number }> {
  return requestJson(`${API_BASE}/engrave/vcarve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export interface UnifiedPartProfileRegion {
  outer: number[][];
  holes: number[][][];
  area: number;
}

export interface UnifiedPartProfileFeature {
  id: string;
  name: string;
  type: string;
  depth: number;
  through: boolean;
  sketch_clipped: boolean;
  regions: UnifiedPartProfileRegion[];
}

export interface UnifiedPartProfile {
  part_id: string;
  length_x: number;
  width_y: number;
  thickness_z: number;
  outer: number[][];
  features: UnifiedPartProfileFeature[];
}

/** 获取后端 Shapely 单一权威源的裁剪后零件与特征轮廓包（含 MultiPolygon 与内孔）。 */
export function fetchUnifiedPartProfile(part: PartModel): Promise<UnifiedPartProfile> {
  return requestJson<UnifiedPartProfile>(`${API_BASE}/geometry/part-profile`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(part),
  });
}

export async function uploadEngraveImage(payload: {
  file: File;
  width_mm: number;
  height_mm: number;
  depth_mm: number;
  mode: 'line_trace' | 'relief_raster';
  x: number;
  y: number;
}): Promise<{ feature: FeatureItem; meta: Record<string, unknown> }> {
  const form = new FormData();
  form.append('file', payload.file);
  form.append('width_mm', String(payload.width_mm));
  form.append('height_mm', String(payload.height_mm));
  form.append('depth_mm', String(payload.depth_mm));
  form.append('mode', payload.mode);
  form.append('x', String(payload.x));
  form.append('y', String(payload.y));
  return requestJson(`${API_BASE}/engrave/image`, {
    method: 'POST',
    body: form,
  });
}

export function fetchServerAIStatus(): Promise<ServerAIStatus> {
  return requestJson<ServerAIStatus>(`${API_BASE}/ai/status`);
}

export function testAIConnection(
  aiConfig: AIProviderConfig,
): Promise<{ ok: boolean; latency_ms: number; message: string; model_used: string }> {
  return requestJson(`${API_BASE}/ai/test`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ai_config: aiConfig }),
  });
}

export function optimizeParamsWithAI(payload: {
  part: PartModel;
  machine_id: string;
  machine_override?: MachineOverride | null;
  cut_aggressiveness: CutAggressiveness;
  user_note?: string;
  tools: ToolItem[];
  ai_config: AIProviderConfig;
}): Promise<AIOptimizeParamsResponse> {
  return requestJson<AIOptimizeParamsResponse>(`${API_BASE}/ai/optimize-params`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function assistSketchWithAI(payload: {
  part: PartModel;
  prompt: string;
  selected_sketch_ids: string[];
  ai_config: AIProviderConfig;
  chat_history?: AIChatTurn[];
  recent_actions?: string[];
}): Promise<AISketchAssistResponse> {
  return requestJson<AISketchAssistResponse>(`${API_BASE}/ai/sketch-assist`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}
