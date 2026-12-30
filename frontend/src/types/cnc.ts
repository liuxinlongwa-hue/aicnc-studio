import type { SketchDimensionItem } from '../utils/sketchDimension';

export type FeatureType =
  | 'top_face'
  | 'hole'
  | 'pocket'
  | 'slot'
  | 'contour'
  | 'boss'
  | 'chamfer_edge'
  | 'fillet_edge'
  | 'engrave_text'
  | 'engrave_image'
  | 'surface_finish'
  | 'surface_waterline'
  | 'surface_rough'
  | 'shell'
  | 'revolve'
  | 'sweep'
  | 'loft';
export type SketchEntityKind = 'centerline' | 'line' | 'arc' | 'rect' | 'circle' | 'slot' | 'polygon';
export type HoleStrategy = 'auto' | 'peck_drill' | 'helical_bore';
export type CutDirection = 'auto' | 'climb' | 'conventional';
export type SlotStrategy = 'auto' | 'trochoidal' | 'linear_ramp';
export type EngraveMode = 'line_trace' | 'relief_raster';
export type StockShape = 'rectangular' | 'cylindrical' | 'l_shaped' | 'irregular_cast';
export type PartShape = 'rectangular' | 'circular' | 'l_shaped' | 'clamp_profile' | 'freeform';
export type ToolType =
  | 'face_mill'
  | 'end_mill'
  | 'bull_nose'
  | 'drill'
  | 'center_drill'
  | 'chamfer_mill'
  | 'v_bit'
  | 'ball_mill'
  | 'tap'
  | 'thread_mill'
  | 't_slot';
export type ControllerType =
  | 'mitsubishi_m60_m70'
  | 'fluidnc'
  | 'mitsubishi_atc'
  | 'fanuc'
  | 'grbl'
  | 'haas'
  | 'syntec'
  | 'linuxcnc'
  | 'mach3'
  | 'siemens_840d';
export type SpindleType = 'industrial_bt' | 'servo_spindle' | 'high_speed_router';
export type CoolantMode = 'flood' | 'mql_mist' | 'dry_air';
export type SpindleDirection = 'M03' | 'M04';
export type CutAggressiveness = 'conservative' | 'standard' | 'performance';
export type ToolChangeMode = 'split_by_tool' | 'manual_m00' | 'atc';
export type OriginMode =
  | 'top_front_left'
  | 'top_center'
  | 'top_back_left'
  | 'top_front_right'
  | 'top_back_right'
  | 'datum_hole_center';
export type Severity = 'ok' | 'warn' | 'error';

export interface FeatureItem {
  id: string;
  name: string;
  type: FeatureType;
  x: number;
  y: number;
  diameter?: number | null;
  width?: number | null;
  length?: number | null;
  depth: number;
  through: boolean;
  span_axis?: 'x' | 'y' | null;
  corner_radius: number;
  hole_strategy: HoleStrategy;
  thread_spec?: string | null;
  cut_direction?: CutDirection;
  slot_strategy?: SlotStrategy;
  pocket_strategy?: "ring" | "adaptive" | null;
  revolve_op?: 'add' | 'cut' | null;
  revolve_axis?: 'x' | 'y' | null;
  revolve_axis_pos?: number | null;
  revolve_angle?: number | null;
  sweep_op?: 'add' | 'cut' | null;
  sweep_diameter?: number | null;
  sweep_path?: number[][] | null;
  loft_op?: 'add' | 'cut' | null;
  loft_height?: number | null;
  loft_sections?: number[][][] | null;
  anti_witness_mark?: boolean;
  spring_pass?: boolean;
  use_cutter_comp?: boolean;
  wall_finish_allowance: number;
  floor_finish_allowance: number;
  chamfer: number;
  top_fillet?: number;
  bottom_chamfer?: number;
  bottom_fillet?: number;
  boss_shape?: 'rect' | 'circle' | 'polygon';
  polygon_points?: number[][];
  engrave_text?: string;
  engrave_font_size?: number;
  engrave_mode?: EngraveMode;
  engrave_strokes?: number[][][];
  enabled: boolean;
  notes: string;
  preferred_tool_id?: string | null;
  sketch_plane_id?: string | null;
  sketch_plane_is_side?: boolean | null;
  sketch_clipped?: boolean | null;
  parent_id?: string | null;
  link_position?: boolean;
  link_diameter?: boolean;
}

export interface SketchEntity {
  id: string;
  kind: SketchEntityKind;
  construction?: boolean;
  x1?: number | null;
  y1?: number | null;
  x2?: number | null;
  y2?: number | null;
  mid_x?: number | null;
  mid_y?: number | null;
  cx?: number | null;
  cy?: number | null;
  radius?: number | null;
  width?: number | null;
  height?: number | null;
  diameter?: number | null;
  corner_radius?: number;
  points?: number[][];
  linked_feature_id?: string | null;
  sketch_plane_id?: string | null;
  label?: string;
}

export interface SketchConstraint {
  id: string;
  kind: 'horizontal' | 'vertical' | 'parallel' | 'perpendicular' | 'equal_length' | 'concentric' | 'coincident' | 'tangent' | 'fix' | 'midpoint';
  a: string;
  b?: string | null;
}

export interface SetupPlan {
  id: string;
  name: string;
  wcs: string;
  orientation: 'top' | 'bottom_flip' | 'side_a' | 'side_b';
  origin_mode: OriginMode;
  feature_ids: string[];
  fixtures: FixtureZone[];
  notes?: string;
  enabled?: boolean;
}

export interface PostConfig {
  safe_retract_mode: 'g28_g91' | 'g53' | 'g30';
  end_park_mode: 'g28_y0' | 'g53_x0_y0' | 'none';
  pre_stage_next_tool: boolean;
  emit_m01_optional_stop: boolean;
  xy_before_g43: boolean;
  native_helical_arcs: boolean;
  arc_format: 'ij' | 'r';
  coord_decimals: 3 | 4;
  line_ending: 'lf' | 'crlf';
  include_summary_header: boolean;
}

export interface FixtureZone {
  id: string;
  name: string;
  kind: 'vise_jaw' | 'clamp';
  x_min: number;
  x_max: number;
  y_min: number;
  y_max: number;
  z_min: number;
  z_max: number;
}

export interface PartModel {
  id: string;
  name: string;
  source: 'preset' | 'image_ai' | 'step_3d' | 'stl_3d';
  part_shape?: PartShape;
  outline_points?: number[][];
  length_x: number;
  width_y: number;
  thickness_z: number;
  has_body?: boolean;
  has_stock?: boolean;
  stock_shape?: StockShape;
  stock_x: number;
  stock_y: number;
  stock_z: number;
  stock_diameter?: number | null;
  stock_top_allowance: number;
  origin_mode: OriginMode;
  datum_hole_id?: string | null;
  material_id: string;
  dimensions_verified: boolean;
  edge_fillet?: number;
  edge_chamfer?: number;
  top_fillet?: number;
  corner_fillets?: Record<string, number>;
  edge_chamfers?: Record<string, number>;
  top_edge_fillets?: Record<string, number>;
  sketch_entities?: SketchEntity[];
  // 草图上的可编辑尺寸标注（持久化；编辑数值可驱动草图/3D/刀路）
  sketch_dimensions?: SketchDimensionItem[];
  sketch_constraints?: SketchConstraint[];
  // 基准面（平行顶面、任意 Z 高度）
  datum_planes?: DatumPlane[];
  parameters?: ParameterItem[];
  fixtures?: FixtureZone[];
  setups?: SetupPlan[];
  custom_mesh_positions?: number[] | null;
  features: FeatureItem[];
}

export interface MachineOverride {
  name?: string;
  short_name?: string;
  category?: 'industrial' | 'desktop';
  controller?: ControllerType;
  has_atc?: boolean;
  supports_canned_cycles?: boolean;
  max_rapid_mm_min?: number;
  spindle_kw?: number;
  spindle_type?: SpindleType;
  min_rpm?: number;
  max_rpm?: number;
  rigidity_factor?: number;
  has_flood_coolant?: boolean;
  coolant_mode?: CoolantMode;
  travel_x?: number;
  travel_y?: number;
  travel_z?: number;
  feed_scale?: number;
}

export interface MachineProfile {
  id: string;
  name: string;
  short_name: string;
  category: 'industrial' | 'desktop';
  controller: ControllerType;
  has_atc: boolean;
  default_tool_change_mode: ToolChangeMode;
  travel_x: number;
  travel_y: number;
  travel_z: number;
  min_rpm: number;
  max_rpm: number;
  spindle_kw: number;
  spindle_type?: SpindleType;
  rigidity_factor: number;
  has_flood_coolant: boolean;
  coolant_mode?: CoolantMode;
  supports_canned_cycles: boolean;
  max_rapid_mm_min: number;
  description: string;
  novice_tip: string;
}

export interface ToolItem {
  id: string;
  t_number: number;
  name: string;
  type: ToolType;
  diameter: number;
  flutes: number;
  flute_length: number;
  stickout: number;
  shank_diameter?: number | null;
  holder_diameter?: number | null;
  holder_length?: number | null;
  corner_radius?: number;
  lead_angle_deg?: number | null;
  v_angle_deg?: number | null;
  tip_diameter?: number | null;
  material: string;
  coating: string;
  suitable_for_steel: boolean;
  spindle_direction?: SpindleDirection;
  enabled?: boolean;
  notes: string;
}

export interface MaterialPreset {
  id: string;
  name: string;
  code: string;
  vc_carbide_m_min: number;
  vc_drill_m_min: number;
  fz_base_mm: number;
  ap_ratio_industrial: number;
  ae_ratio_industrial: number;
  ap_ratio_desktop: number;
  ae_ratio_desktop: number;
  specific_cutting_force_kc: number;
  coolant_advice: string;
  novice_tip: string;
  recommended_flutes?: string;
  recommended_tool?: string;
  vc_range_text?: string;
  fz_range_text?: string;
}

export interface AIProviderConfig {
  provider: 'deepseek' | 'openai' | 'qwen' | 'zhipu' | 'ollama' | 'custom';
  base_url: string;
  api_key: string;
  model: string;
  temperature: number;
  reasoning_effort?: 'low' | 'medium' | 'high';
}

export interface ServerAIStatus {
  server_configured: boolean;
  provider: string;
  base_url: string;
  model: string;
  masked_key: string;
  reasoning_effort?: string;
}

export interface OperationOverride {
  feature_id: string;
  tool_id?: string | null;
  rpm?: number | null;
  feed_xy?: number | null;
  feed_z?: number | null;
  feed_finish?: number | null;
  feed_ramp?: number | null;
  max_feed_xy?: number | null;
  ramp_angle_deg?: number | null;
  step_down?: number | null;
  step_over?: number | null;
  hole_strategy?: HoleStrategy | null;
  cut_direction?: CutDirection | null;
  spindle_direction?: SpindleDirection | null;
  slot_strategy?: SlotStrategy | null;
  anti_witness_mark?: boolean | null;
  spring_pass?: boolean | null;
  use_cutter_comp?: boolean | null;
  coolant?: boolean | null;
  corner_decel_pct?: number | null;
  overshoot_mm?: number | null;
}

export interface GlobalCutParams {
  rpm_scale?: number | null;
  feed_xy_scale?: number | null;
  feed_z_scale?: number | null;
  feed_finish_scale?: number | null;
  step_down_scale?: number | null;
  step_over_scale?: number | null;
  rpm?: number | null;
  feed_xy?: number | null;
  feed_z?: number | null;
  feed_finish?: number | null;
  feed_ramp?: number | null;
  max_feed_xy?: number | null;
  ramp_angle_deg?: number | null;
  step_down?: number | null;
  step_over?: number | null;
  through_allowance?: number | null;
  slot_overshoot_mm?: number | null;
  corner_decel_pct?: number | null;
  coolant?: boolean | null;
}

export interface ToolpathSegment {
  kind: 'rapid' | 'cut' | 'plunge' | 'helix' | 'arc_cw' | 'arc_ccw' | 'engrave';
  x1: number;
  y1: number;
  z1: number;
  x2: number;
  y2: number;
  z2: number;
  i?: number | null;
  j?: number | null;
  comp_mode?: 'G41' | 'G42' | 'G40' | null;
  feed?: number | null;
  pass_role?: 'rough' | 'ramp' | 'lead_in' | 'corner' | 'finish' | 'spring' | null;
  op_id: string;
  tool_number: number;
}

export interface OperationPlan {
  id: string;
  order: number;
  feature_id: string;
  feature_name: string;
  op_type:
    | 'face_mill'
    | 'peck_drill'
    | 'helical_bore'
    | 'pocket_adaptive'
    | 'slot_mill'
    | 'slot_trochoidal'
    | 'contour_finish'
    | 'boss_mill'
    | 'chamfer_mill'
    | 'fillet_mill'
    | 'rigid_tap'
    | 'thread_mill'
    | 'engrave_text'
    | 'engrave_image'
    | 'surface_finish'
    | 'surface_waterline'
    | 'surface_rough';
  op_label: string;
  strategy_desc: string;
  drill_mode?: '' | 'straight' | 'chipbreak' | 'full';
  peck_q?: number;
  cut_direction_used?: 'climb' | 'conventional' | 'na';
  anti_witness_mark?: boolean;
  spring_pass?: boolean;
  use_cutter_comp?: boolean;
  tool_id?: string | null;
  tool_number: number;
  tool_name: string;
  tool_diameter: number;
  rpm: number;
  spindle_direction?: SpindleDirection;
  feed_xy: number;
  feed_z: number;
  feed_finish?: number;
  feed_ramp?: number | null;
  ramp_angle_deg?: number | null;
  corner_decel_pct?: number;
  step_down: number;
  step_over: number;
  safe_z: number;
  coolant: boolean;
  coolant_mode?: CoolantMode;
  estimated_seconds: number;
  load_percent: number;
  vc_m_min?: number;
  fz_mm?: number;
  torque_nm?: number;
  param_recommendation?: string;
  status: Severity;
  skipped?: boolean;
  skip_reason?: string;
  messages: string[];
  tool_change_before: boolean;
  tool_change_note: string;
}

export interface SafetyCheckItem {
  id: string;
  title: string;
  status: Severity;
  detail: string;
  suggestion: string;
}

export interface GCodeFileOutput {
  filename: string;
  program_number: string;
  tool_number?: number | null;
  tool_name: string;
  operations_summary: string;
  line_count: number;
  estimated_seconds: number;
  content: string;
}

export interface SetupSheet {
  part_name: string;
  machine_name: string;
  material_name: string;
  stock_size_text: string;
  part_size_text: string;
  origin_desc: string;
  min_vise_clearance_mm: number;
  tool_change_mode_desc: string;
  tool_sequence: Array<{
    step: number;
    tool_number: string;
    tool_name: string;
    diameter: number;
    min_stickout_mm: number;
    rpm: number;
    ops: string[];
  }>;
  operator_reminders: string[];
}

export interface PlanResponse {
  machine: MachineProfile;
  material: MaterialPreset;
  tool_change_mode: ToolChangeMode;
  operations: OperationPlan[];
  toolpath_segments: ToolpathSegment[];
  safety_checks: SafetyCheckItem[];
  can_export: boolean;
  total_estimated_seconds: number;
  tool_changes_count: intLike;
  gcode_files: GCodeFileOutput[];
  setup_sheet: SetupSheet;
  warning_paths?: ToolpathSegment[];
  backplot_segments?: ToolpathSegment[];
  nc_summary?: Record<string, unknown>;
}

type intLike = number;

export type GeomRefKind = 'face' | 'edge' | 'corner';

export interface SelectedGeomRef {
  id: string;
  kind: GeomRefKind;
  label: string;
  position?: number[];
  normal?: number[];
  size_hint?: string;
  current_fillet?: number;
  current_chamfer?: number;
  linked_feature_id?: string | null;
}

export interface SketchPlaneContext {
  id: string;
  label: string;
  zOffset: number; // Z 高度（0 = 顶面，-depth = 型腔底面，+height = 凸台顶面）
  boundsX?: [number, number]; // 可选局部草图区域 X 范围（如型腔或凸台内边界）
  boundsY?: [number, number];
  linkedFeatureId?: string | null;
  isSideFace?: boolean;
  planeWidth?: number; // 这个面的 2D 草图宽度（顶/底=X长；前/后=X长；左/右=Y宽）
  planeHeight?: number; // 这个面的 2D 草图高度（顶/底=Y宽；侧面=厚度 Z）
  planeAxes?: 'X–Y' | 'X–Z' | 'Y–Z';
}

export interface AIChatTurn {
  role: 'user' | 'assistant';
  content: string;
}

export interface ClarificationOption {
  label: string;
  description?: string;
  resolved_prompt: string;
}

export interface ClarificationPrompt {
  question: string;
  options: ClarificationOption[];
}

export interface AIChatMessage {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  detail?: string[];
  provider?: string;
  channel?: 'model' | 'selection' | 'sketch';
  clarification?: ClarificationPrompt;
  selfCheck?: string[];
  timestamp: number;
}

export interface HistorySnapshot {
  part: PartModel;
  label: string;
  timestamp: number;
}

export interface FeaturePatch {
  target_scope?: 'feature' | 'part' | 'add_feature' | 'delete_feature' | 'override';
  feature_id: string;
  feature_name: string;
  field: string;
  field_label: string;
  old_value: unknown;
  new_value: unknown;
  reason: string;
}

export interface FeatureReviewFinding {
  feature_id: string;
  feature_name: string;
  severity: Severity;
  title: string;
  explanation: string;
  recommendation: string;
}

export interface FeatureReviewResponse {
  used_live_ai: boolean;
  provider_label: string;
  summary: string;
  findings: FeatureReviewFinding[];
  patches: FeaturePatch[];
  undo_steps?: number;
  redo_steps?: number;
}

export interface ImageAnalyzeResponse {
  used_live_ai: boolean;
  provider_label: string;
  part: PartModel;
  confidence_notes: string[];
  items_to_verify: string[];
}

export interface TextToCADResponse {
  used_live_ai: boolean;
  provider_label: string;
  part: PartModel;
  summary: string;
  parsed_steps: string[];
  undo_steps?: number;
  redo_steps?: number;
  needs_clarification?: boolean;
  clarification?: ClarificationPrompt | null;
  self_check?: string[];
}

export interface AIOpParamRecommendation {
  feature_id: string;
  feature_name: string;
  op_label: string;
  tool_name: string;
  rpm: number;
  feed_xy: number;
  feed_z: number;
  step_down: number;
  step_over: number;
  cut_direction: CutDirection;
  anti_witness_mark: boolean;
  spring_pass: boolean;
  reason: string;
}

export interface AISuggestedTool {
  id?: string;
  name: string;
  type: string;
  diameter: number;
  flutes: number;
  flute_length: number;
  stickout: number;
  material?: string;
  coating?: string;
  suitable_for_steel?: boolean;
  reason?: string;
}

export interface AIOptimizeParamsResponse {
  used_live_ai: boolean;
  provider_label: string;
  summary: string;
  safety_principles: string[];
  recommendations: AIOpParamRecommendation[];
  overrides: OperationOverride[];
  suggested_tools?: AISuggestedTool[];
}

export interface AISketchAssistResponse {
  used_live_ai: boolean;
  provider_label: string;
  summary: string;
  actions: string[];
  auto_exit_to_3d?: boolean;
  part: PartModel;
  undo_steps?: number;
  redo_steps?: number;
}

export interface PresetsResponse {
  machines: MachineProfile[];
  materials: MaterialPreset[];
  default_tools: ToolItem[];
  default_part: PartModel;
  cad_kernel?: {
    ocp_available: boolean;
    kernel_name: string;
  };
}


export interface AgentStep {
  index: number;
  title: string;
  detail: string;
  actions: number;
  can_export?: boolean | null;
  status: Severity;
}

export interface AgentSettings {
  use_arcs: boolean;
  use_line_numbers: boolean;
  use_hsm_smoothing: boolean;
  include_flip_setup: boolean;
  work_rotation_deg: number;
  include_dry_run_trace: boolean;
  include_soft_jaw_fixture: boolean;
  minimize_tool_changes: boolean;
  cut_aggressiveness: CutAggressiveness;
  tool_change_mode: ToolChangeMode;
}

export interface GlobalOption {
  id: string;
  name: string;
}

export interface GlobalCommandResponse {
  used_live_ai: boolean;
  provider_label: string;
  summary: string;
  machine_id?: string | null;
  material_id?: string | null;
  settings?: AgentSettings | null;
  overrides?: OperationOverride[] | null;
  goto_step?: number | null;
  scale_factor?: number | null;
  updated_part?: PartModel | null;
  part_notes?: string[];
  updated_tools?: ToolItem[] | null;
  tool_notes?: string[];
  undo_steps?: number;
  redo_steps?: number;
  export_action?: 'step' | 'gcode' | null;
  warnings?: string[];
  applied_notes?: string[];
}

export interface AgentPlanResponse {
  used_live_ai: boolean;
  provider_label: string;
  summary: string;
  goal: string;
  steps: AgentStep[];
  part: PartModel;
  overrides: OperationOverride[];
  can_export: boolean;
  remaining_errors: string[];
  question: string;
  rounds: number;
  suggested_settings: AgentSettings;
}

export interface CustomGCode {
  header?: string;
  footer?: string;
}


export interface SolidKernelStats {
  available: boolean;
  valid?: boolean;
  volume_mm3?: number;
  area_mm2?: number;
  faces?: number;
  edges?: number;
  solids?: number;
  bbox?: number[];
  reason?: string;
  notes?: string[];
}

export interface SolidKernelMesh {
  available: boolean;
  deflection?: number;
  vertex_count?: number;
  triangle_count?: number;
  positions?: number[];
  normals?: number[];
  indices?: number[];
  reason?: string;
}

export interface SolidMeshResponse {
  available: boolean;
  stats?: SolidKernelStats;
  mesh?: SolidKernelMesh;
  reason?: string;
}

export interface DatumPlane {
  id: string;
  name?: string;
  offset: number;
}

export interface ParameterItem {
  name: string;
  value: number;
  expression?: string;
  description?: string;
}
