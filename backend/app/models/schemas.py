from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


FeatureType = Literal[
    "top_face",
    "hole",
    "pocket",
    "slot",
    "contour",
    "boss",
    "chamfer_edge",
    "fillet_edge",
    "engrave_text",
    "engrave_image",
    "surface_finish",
    "surface_waterline",
    "surface_rough",
    "shell",
    "revolve",
    "sweep",
    "loft",
]
SketchEntityKind = Literal["centerline", "line", "arc", "rect", "circle", "slot", "polygon"]
HoleStrategy = Literal["auto", "peck_drill", "helical_bore"]
CutDirection = Literal["auto", "climb", "conventional"]
SlotStrategy = Literal["auto", "trochoidal", "linear_ramp"]
EngraveMode = Literal["line_trace", "relief_raster"]
StockShape = Literal["rectangular", "cylindrical", "l_shaped", "irregular_cast"]
PartShape = Literal["rectangular", "circular", "l_shaped", "clamp_profile", "freeform"]
ToolType = Literal[
    "face_mill",
    "end_mill",
    "bull_nose",
    "drill",
    "center_drill",
    "chamfer_mill",
    "v_bit",
    "ball_mill",
    "tap",
    "thread_mill",
    "t_slot",
]
ControllerType = Literal[
    "mitsubishi_m60_m70",
    "fluidnc",
    "mitsubishi_atc",
    "fanuc",
    "grbl",
    "haas",
    "syntec",
    "linuxcnc",
    "mach3",
    "siemens_840d",
]
SpindleType = Literal["industrial_bt", "servo_spindle", "high_speed_router"]
CoolantMode = Literal["flood", "mql_mist", "dry_air"]
SpindleDirection = Literal["M03", "M04"]
CutAggressiveness = Literal["conservative", "standard", "performance"]
ToolChangeMode = Literal["split_by_tool", "manual_m00", "atc"]
OriginMode = Literal[
    "top_front_left",
    "top_center",
    "top_back_left",
    "top_front_right",
    "top_back_right",
    "datum_hole_center",
]
Severity = Literal["ok", "warn", "error"]


class FeatureItem(BaseModel):
    id: str
    name: str
    type: FeatureType
    # 中心坐标（相对于零件左下角，单位 mm）
    x: float = 0.0
    y: float = 0.0
    # 孔径 / 型腔宽高 / 槽长宽
    diameter: Optional[float] = None
    width: Optional[float] = None
    length: Optional[float] = None
    depth: float = 0.0
    through: bool = False
    # 贯通槽方向：x=从最左贯通到最右；y=从前边贯通到后边；None=普通封闭槽（沿长度方向默认 X）
    span_axis: Optional[Literal["x", "y"]] = None
    # 型腔、槽、外轮廓的内/外 R 角半径 (mm)
    corner_radius: float = 0.0
    # 孔加工方式：auto / peck_drill / helical_bore
    hole_strategy: HoleStrategy = "auto"
    # 螺纹孔规格（如 M3 / M4 / M5 / M6 / M8 / M10 / M12；非空时自动生成底孔 + G84刚性攻丝/螺纹铣削）
    thread_spec: Optional[str] = None
    # 铣削方向：auto / climb(顺铣) / conventional(逆铣)
    cut_direction: CutDirection = "auto"
    # 铣槽策略：auto / trochoidal(摆线铣槽) / linear_ramp(斜坡直槽)
    slot_strategy: SlotStrategy = "auto"
    # 型腔开粗策略：ring（常规轮廓环切）/ adaptive（自适应摆线清腔：小切宽、恒定负荷）
    pocket_strategy: Literal["ring", "adaptive"] = "ring"
    # 是否为开放型腔（至少一侧敞开无封闭侧壁，允许从毛坯外侧切入而非螺旋硬扎）
    open_pocket: bool = False
    # 旋转特征（revolve）：polygon_points 剖面绕竖直轴（x = revolve_axis_pos）旋转 360°
    revolve_op: Optional[Literal["add", "cut"]] = None
    revolve_axis: Optional[Literal["x", "y"]] = None
    revolve_axis_pos: Optional[float] = None
    revolve_angle: Optional[float] = None
    # 扫掠特征（sweep）：沿 sweep_path 折线扫掠直径 sweep_diameter 的圆管（add 并 / cut 差）
    sweep_op: Optional[Literal["add", "cut"]] = None
    sweep_diameter: Optional[float] = None
    sweep_path: list[list[float]] = Field(default_factory=list)
    # 放样特征（loft）：多个闭合轮廓 loft_sections 按 loft_height 上下渐变（add 并 / cut 差）
    loft_op: Optional[Literal["add", "cut"]] = None
    loft_height: Optional[float] = None
    loft_sections: list[list[list[float]]] = Field(default_factory=list)
    # 降低接刀纹工艺开关：全刃侧铣精修 + 圆弧切入切出 + 弹簧光刀
    anti_witness_mark: bool = True
    spring_pass: bool = False
    # 工业精修是否启用 G41/G42 刀具半径补偿（便于车间改 D 补微调 0.02mm 公差）
    use_cutter_comp: bool = False
    # 精加工侧壁与底面余量 (mm)
    wall_finish_allowance: float = 0.15
    floor_finish_allowance: float = 0.1
    # 顶部 45° 倒斜角 C / 顶部圆润倒圆角 R (mm)
    chamfer: float = 0.0
    top_fillet: float = 0.0
    # 底部（反面）45° 倒斜角 C / 底部圆润倒圆角 R (mm)（适用于通孔反面口部）
    bottom_chamfer: float = 0.0
    bottom_fillet: float = 0.0
    # 拉伸凸台 / 自由多边形草图扩展字段
    boss_shape: Literal["rect", "circle", "polygon"] = "rect"
    polygon_points: list[list[float]] = Field(default_factory=list)
    # 雕刻专属参数（文字雕刻 / 图片线稿或浮雕雕刻）
    engrave_text: str = ""
    engrave_font_size: float = 10.0
    engrave_mode: EngraveMode = "line_trace"
    # 图片雕刻提取出的归一化折线路径集合 [[[x,y,z], ...], ...]（以当前特征中心为原点）
    engrave_strokes: list[list[list[float]]] = Field(default_factory=list)
    # 是否启用加工
    enabled: bool = True
    notes: str = ""
    # 用户 @ 提及指定用刀 / AI 按引用设的首选刀具（tool_id）
    preferred_tool_id: Optional[str] = None
    # 父子特征联动：parent_id 指向父特征；link_position=true 跟随父特征位移；link_diameter=true 跟随父孔直径
    parent_id: Optional[str] = None
    link_position: bool = False
    link_diameter: bool = False
    # 由哪个面的 2D 草图生成（face_top/face_front/face_left/...）；非顶/底面暂标红跳过
    sketch_plane_id: Optional[str] = None
    # 这个特征是否来自竖直侧面草图（True → 三轴暂不能侧向下刀，红标跳过）
    sketch_plane_is_side: Optional[bool] = None
    # 草图轮廓超出零件边界，已裁剪到边界内（允许按剩余轮廓加工）
    sketch_clipped: Optional[bool] = None


class SketchEntity(BaseModel):
    """2D 参数化草图图元（零件本地坐标系：左下角 (0,0)，右上角 (length_x, width_y)，单位 mm）"""

    id: str
    kind: SketchEntityKind
    construction: bool = False  # 中心线 / 构造线 = True
    x1: Optional[float] = None
    y1: Optional[float] = None
    x2: Optional[float] = None
    y2: Optional[float] = None
    mid_x: Optional[float] = None
    mid_y: Optional[float] = None
    cx: Optional[float] = None
    cy: Optional[float] = None
    radius: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    diameter: Optional[float] = None
    corner_radius: float = 0.0
    points: list[list[float]] = Field(default_factory=list)
    linked_feature_id: Optional[str] = None
    sketch_plane_id: Optional[str] = None
    label: str = ""


class SketchConstraint(BaseModel):
    """2D 草图几何约束（sketch_solver 按此调整图元几何）。"""

    id: str = ""
    kind: Literal[
        "horizontal", "vertical", "parallel", "perpendicular",
        "equal_length", "concentric", "coincident", "tangent",
        "fix", "midpoint",
    ]
    a: str  # 图元 id（单图元约束，如 horizontal/vertical）
    b: Optional[str] = None  # 第二个图元 id（双图元约束）


class FixtureZone(BaseModel):
    """虚拟虎钳钳口 / 压板螺栓禁区（零件左下角坐标系，单位 mm）。"""

    id: str
    name: str
    kind: Literal["vise_jaw", "clamp"] = "clamp"
    x_min: float
    x_max: float
    y_min: float
    y_max: float
    z_min: float
    z_max: float


class DatumPlane(BaseModel):
    """基准面：平行顶面的水平面，任意 Z 高度（0 = 顶面，负值往下，mm）。"""

    id: str
    name: str = ""
    offset: float = 0.0


class ParameterItem(BaseModel):
    """全局命名参数表（公式驱动尺寸联动，如 L=120, W=80, MARGIN=12）。"""

    name: str
    value: float
    expression: str = ""
    description: str = ""


class SetupPlan(BaseModel):
    """多工序装夹工程（OP1 / OP2 / OP3）：每道装夹独立管理坐标系、朝向、夹具与纳入特征。"""

    id: str
    name: str
    wcs: str = "G54"
    orientation: Literal["top", "bottom_flip", "side_a", "side_b"] = "top"
    origin_mode: OriginMode = "top_front_left"
    feature_ids: list[str] = Field(default_factory=list)
    fixtures: list[FixtureZone] = Field(default_factory=list)
    notes: str = ""
    enabled: bool = True


class PartModel(BaseModel):
    id: str = "part_a3_flange"
    name: str = "A3钢法兰定位板"
    source: Literal["preset", "image_ai", "step_3d", "stl_3d"] = "preset"
    # 零件成品外形（不仅支持矩形，也支持圆形法兰、L型异型件、开口抱箍夹子、以及任意自由异形轮廓）
    part_shape: PartShape = "rectangular"
    # 任意歪歪扭扭的闭合 2D 外轮廓点列 [[x, y], ...]（左下角基准 mm，用于机械手夹爪等自由异形件）
    outline_points: list[list[float]] = Field(default_factory=list)
    # 零件成品外形尺寸 (mm)
    length_x: float = 120.0
    width_y: float = 80.0
    thickness_z: float = 20.0
    # 是否已建立 3D 零件本体与毛坯（支持「纯草图起步」和右键「删除毛坯」）
    has_body: bool = True
    has_stock: bool = True
    # 毛坯形态与尺寸 (mm)
    stock_shape: StockShape = "rectangular"
    stock_x: float = 124.0
    stock_y: float = 84.0
    stock_z: float = 22.0
    stock_diameter: Optional[float] = None
    # 顶面预留飞面余量 (mm)
    stock_top_allowance: float = 1.0
    origin_mode: OriginMode = "top_front_left"
    # 异型毛坯基准孔 ID（当 origin_mode == datum_hole_center 时以该孔圆心为 X0 Y0）
    datum_hole_id: Optional[str] = None
    material_id: str = "a3_steel"
    dimensions_verified: bool = True
    # 外轮廓竖直四角倒圆角 R 与顶面外边缘去毛刺 C 倒斜角 / 圆润 R 倒圆角 (mm)
    edge_fillet: float = 0.0
    edge_chamfer: float = 0.0
    top_fillet: float = 0.0
    # 支持针对单个/多个角独立倒圆角 (keys: fl/fr/br/bl)、单条/多条顶面边独立倒斜角 C 与倒圆角 R (keys: top_front/top_back/top_left/top_right)
    corner_fillets: dict[str, float] = Field(default_factory=dict)
    edge_chamfers: dict[str, float] = Field(default_factory=dict)
    top_edge_fillets: dict[str, float] = Field(default_factory=dict)
    # 2D 参数化草图图元（中心线 / 矩形 / 圆 / 槽 / 多边形）
    sketch_entities: list[SketchEntity] = Field(default_factory=list)
    sketch_constraints: list[SketchConstraint] = Field(default_factory=list)
    # 基准面（平行顶面、任意 Z 高度的水平面）→ 在该高度画草图
    datum_planes: list[DatumPlane] = Field(default_factory=list)
    parameters: list[ParameterItem] = Field(default_factory=list)
    fixtures: list[FixtureZone] = Field(default_factory=list)
    setups: list[SetupPlan] = Field(default_factory=list)
    # 若上传了真实 STEP/STL 复杂实体，由 OpenCASCADE 输出轻量化三角网格 [x1,y1,z1, ...] 供 Three.js 原样渲染
    custom_mesh_positions: Optional[list[float]] = None
    features: list[FeatureItem] = Field(default_factory=list)


class MachineProfile(BaseModel):
    id: str
    name: str
    short_name: str
    category: Literal["industrial", "desktop"]
    controller: ControllerType
    has_atc: bool
    default_tool_change_mode: ToolChangeMode
    travel_x: float
    travel_y: float
    travel_z: float
    min_rpm: int
    max_rpm: int
    spindle_kw: float
    spindle_type: SpindleType = "industrial_bt"
    rigidity_factor: float  # 1.0 = 工业铸铁加工中心，0.45 = 小型钢架伺服机，0.28 = 桌面铝型材机
    has_flood_coolant: bool
    coolant_mode: CoolantMode = "flood"
    supports_canned_cycles: bool
    max_rapid_mm_min: int
    description: str
    novice_tip: str


class ToolItem(BaseModel):
    id: str
    t_number: int
    name: str
    type: ToolType
    diameter: float
    flutes: int
    flute_length: float
    stickout: float
    # 刀柄直径 Ds（小径刀常为 Ø4/Ø6 粗柄，用于校验深孔/深槽时柄部是否剐蹭侧壁）
    shank_diameter: Optional[float] = None
    # 夹头 / 刀柄外径与总长（用于动态 3D 刀柄防撞仿真）
    holder_diameter: Optional[float] = None
    holder_length: Optional[float] = None
    # 刀尖圆角 R（刀粒圆弧半径，如 R0.4 锋利防震 / R0.8 耐用抗崩刃；牛鼻刀/面铣刀粒用）
    corner_radius: float = 0.0
    # 面铣主偏角（如 45°/90°）或麻花钻钻尖角（如 118°/135°）
    lead_angle_deg: Optional[float] = None
    # V型雕刻刀/倒角刀角度（如 60°/90°）与刀尖平宽（如 0.2mm）
    v_angle_deg: Optional[float] = None
    tip_diameter: Optional[float] = None
    material: str
    coating: str
    suitable_for_steel: bool = True
    spindle_direction: SpindleDirection = "M03"
    enabled: bool = True
    notes: str = ""


class MaterialPreset(BaseModel):
    id: str
    name: str
    code: str
    vc_carbide_m_min: float  # 硬质合金立铣刀基准线速度 (m/min)
    vc_drill_m_min: float  # 钻头基准线速度 (m/min)
    fz_base_mm: float  # Ø6 刀具基准每齿进给 (mm/tooth)
    ap_ratio_industrial: float  # 工业机轴向切深比例 (×D)
    ae_ratio_industrial: float  # 工业机径向切宽比例 (×D)
    ap_ratio_desktop: float  # 桌面机轴向切深比例 (×D)
    ae_ratio_desktop: float  # 桌面机径向切宽比例 (×D)
    specific_cutting_force_kc: float  # 单位切削力 (N/mm^2)
    coolant_advice: str
    novice_tip: str
    # —— 公开切削数据标准（RivCut / Maritool / NS Tool 等）——
    recommended_flutes: str = ""  # 推荐刃数，如 "2–3 刃"
    recommended_tool: str = ""  # 推荐刀具类型，如 "2–3 刃 铝合金专用立铣刀"
    vc_range_text: str = ""  # 公开线速度范围，如 "800–1,000 SFM（244–305 m/min）"
    fz_range_text: str = ""  # 公开每齿进给范围，如 "Ø6 刀 0.076–0.127 mm/齿"


class AIProviderConfig(BaseModel):
    provider: Literal["deepseek", "openai", "qwen", "zhipu", "ollama", "custom"] = "deepseek"
    base_url: str = "https://api.deepseek.com"
    api_key: str = ""
    # 统一多模态模型（同时负责图纸识图与工艺审查修改，例如 DeepSeek 的 deepseek-flash）
    model: str = "deepseek-flash"
    temperature: float = 0.15
    # 深度思考强度（DeepSeek 的 reasoning_effort；默认 high，避免默认 low 太快但太笨）
    reasoning_effort: Literal["low", "medium", "high"] = "high"


class MachineOverride(BaseModel):
    name: Optional[str] = None
    short_name: Optional[str] = None
    category: Optional[Literal["industrial", "desktop"]] = None
    controller: Optional[ControllerType] = None
    has_atc: Optional[bool] = None
    supports_canned_cycles: Optional[bool] = None
    max_rapid_mm_min: Optional[int] = None
    spindle_kw: Optional[float] = None
    spindle_type: Optional[SpindleType] = None
    min_rpm: Optional[int] = None
    max_rpm: Optional[int] = None
    rigidity_factor: Optional[float] = None
    has_flood_coolant: Optional[bool] = None
    coolant_mode: Optional[CoolantMode] = None
    travel_x: Optional[float] = None
    travel_y: Optional[float] = None
    travel_z: Optional[float] = None
    # 本机试切手感总倍率（0.4 ~ 1.5，默认 1.0 = 100%）
    feed_scale: Optional[float] = None


class OperationOverride(BaseModel):
    feature_id: str
    tool_id: Optional[str] = None
    rpm: Optional[int] = None
    feed_xy: Optional[int] = None
    feed_z: Optional[int] = None
    feed_finish: Optional[int] = None
    feed_ramp: Optional[int] = None
    max_feed_xy: Optional[int] = None
    ramp_angle_deg: Optional[float] = None
    step_down: Optional[float] = None
    step_over: Optional[float] = None
    hole_strategy: Optional[HoleStrategy] = None
    cut_direction: Optional[CutDirection] = None
    slot_strategy: Optional[SlotStrategy] = None
    anti_witness_mark: Optional[bool] = None
    spring_pass: Optional[bool] = None
    use_cutter_comp: Optional[bool] = None
    spindle_direction: Optional[SpindleDirection] = None
    coolant: Optional[bool] = None
    corner_decel_pct: Optional[int] = None
    # 贯通槽两端超程长度 (mm)：None=默认(刀半径+2mm)，0=不超程
    overshoot_mm: Optional[float] = None


class GlobalCutParams(BaseModel):
    """全局工艺参数：一份默认值作用于整件所有工序，每道工序的 OperationOverride 仍可单独覆盖。

    分两层：
    - 倍率（安全，推荐新手用）：对系统按「机床功率 × 材料 × 刀径」自动算出的值做整体缩放；
    - 绝对默认（高级）：直接指定本件统一使用的值，设了就覆盖自动计算值。
    """
    # ── 全局倍率（1.0 = 不变，前端钳制在 0.3~2.5）──
    rpm_scale: Optional[float] = None            # 主轴转速 S
    feed_xy_scale: Optional[float] = None        # 横向切削进给 Fxy
    feed_z_scale: Optional[float] = None         # 垂直下刀进给 Fz
    feed_finish_scale: Optional[float] = None    # 精修/光刀进给 Ffinish
    step_down_scale: Optional[float] = None      # 每层切深 ap
    step_over_scale: Optional[float] = None      # 径向步距 ae
    # ── 全局绝对默认（高级）──
    rpm: Optional[int] = None
    feed_xy: Optional[int] = None
    feed_z: Optional[int] = None
    feed_finish: Optional[int] = None
    feed_ramp: Optional[int] = None
    max_feed_xy: Optional[int] = None
    ramp_angle_deg: Optional[float] = None
    step_down: Optional[float] = None
    step_over: Optional[float] = None
    # 通孔/通槽穿通余量：板底以下再多切多少 mm（None → 0 = 板厚多少切多少；建议 0.2~0.5 保证破边）
    through_allowance: Optional[float] = None
    # 贯通槽（span_axis=x/y）两端的端部越界：None → 默认刀半径（标准做法：刀具中心越界半个刀径）
    slot_overshoot_mm: Optional[float] = None
    corner_decel_pct: Optional[int] = None
    coolant: Optional[bool] = None


class ToolpathSegment(BaseModel):
    kind: Literal["rapid", "cut", "plunge", "helix", "arc_cw", "arc_ccw", "engrave"]
    x1: float
    y1: float
    z1: float
    x2: float
    y2: float
    z2: float
    # 原生圆弧插补中心相对起点的偏移 (G02/G03 I J)
    i: Optional[float] = None
    j: Optional[float] = None
    # 半径补偿触发标记（G41/G42 建立，G40 取消）
    comp_mode: Optional[Literal["G41", "G42", "G40"]] = None
    # 分段动态进给优化（斜坡降速 / 内拐角减速 / 圆弧切入 / 独立精修进给 / 弹簧光刀）
    feed: Optional[int] = None
    pass_role: Optional[Literal["rough", "ramp", "lead_in", "corner", "finish", "spring", "engrave"]] = None
    op_id: str
    tool_number: int


class OperationPlan(BaseModel):
    id: str
    order: int
    feature_id: str
    feature_name: str
    op_type: Literal[
        "face_mill",
        "peck_drill",
        "helical_bore",
        "pocket_adaptive",
        "slot_mill",
        "slot_trochoidal",
        "contour_finish",
        "boss_mill",
        "chamfer_mill",
        "fillet_mill",
        "rigid_tap",
        "thread_mill",
        "engrave_text",
        "engrave_image",
        "surface_finish",
        "surface_waterline",
        "surface_rough",
    ]
    op_label: str
    strategy_desc: str
    cut_direction_used: Literal["climb", "conventional", "na"] = "na"
    anti_witness_mark: bool = False
    spring_pass: bool = False
    use_cutter_comp: bool = False
    tool_id: Optional[str] = None
    tool_number: int = 0
    tool_name: str = "未匹配到合适刀具"
    tool_diameter: float = 0.0
    corner_radius: float = 0.0
    flute_length: Optional[float] = None
    stickout: Optional[float] = None
    shank_diameter: Optional[float] = None
    holder_diameter: Optional[float] = None
    holder_length: Optional[float] = None
    rpm: int = 0
    spindle_direction: SpindleDirection = "M03"
    feed_xy: int = 0
    feed_z: int = 0
    feed_finish: int = 0
    feed_ramp: Optional[int] = None
    ramp_angle_deg: Optional[float] = None
    corner_decel_pct: int = 100
    step_down: float = 0.0
    step_over: float = 0.0
    safe_z: float = 20.0
    coolant: bool = True
    coolant_mode: CoolantMode = "flood"
    overshoot_mm: Optional[float] = None
    estimated_seconds: float = 0.0
    load_percent: float = 0.0
    vc_m_min: float = 0.0
    fz_mm: float = 0.0
    torque_nm: float = 0.0
    drill_mode: str = ""
    peck_q: float = 0.0
    thread_spec: str = ""
    thread_pitch: float = 0.0
    param_recommendation: str = ""
    status: Severity = "ok"
    skipped: bool = False
    skip_reason: str = ""
    messages: list[str] = Field(default_factory=list)
    tool_change_before: bool = False
    tool_change_note: str = ""


class SafetyCheckItem(BaseModel):
    id: str
    title: str
    status: Severity
    detail: str
    suggestion: str = ""


class GCodeFileOutput(BaseModel):
    filename: str
    program_number: str
    tool_number: Optional[int] = None
    tool_name: str
    operations_summary: str
    line_count: int
    estimated_seconds: float
    content: str


class SetupSheet(BaseModel):
    part_name: str
    machine_name: str
    material_name: str
    stock_size_text: str
    part_size_text: str
    origin_desc: str
    min_vise_clearance_mm: float
    tool_change_mode_desc: str
    tool_sequence: list[dict]
    operator_reminders: list[str]


class CustomGCode(BaseModel):
    """高级：自定义 G 代码片段（会进入 G 代码、并参与安检扫描）"""
    header: str = ""  # 程序头之后追加
    footer: str = ""  # 程序尾之前追加


class PostConfig(BaseModel):
    """工业后处理可配置参数（对标 Fusion 360 / UG NX 后处理器模板）。"""

    safe_retract_mode: Literal["g28_g91", "g53", "g30"] = "g28_g91"
    end_park_mode: Literal["g28_y0", "g53_x0_y0", "none"] = "g28_y0"
    pre_stage_next_tool: bool = False
    emit_m01_optional_stop: bool = False
    xy_before_g43: bool = True
    native_helical_arcs: bool = True
    arc_format: Literal["ij", "r"] = "ij"
    coord_decimals: Literal[3, 4] = 3
    line_ending: Literal["lf", "crlf"] = "lf"
    include_summary_header: bool = True


class PlanRequest(BaseModel):
    part: PartModel
    machine_id: str = "mitsubishi_m70_manual"
    custom_machine: Optional[MachineProfile] = None
    machine_override: Optional[MachineOverride] = None
    tool_change_mode: ToolChangeMode = "split_by_tool"
    cut_aggressiveness: CutAggressiveness = "conservative"  # 保守首件(默认) / 标准车间 / 高效生产
    minimize_tool_changes: bool = True  # 少换刀优先：尽量用同一把立铣刀完成孔/槽/型腔/轮廓
    use_arcs: bool = True
    use_line_numbers: bool = False
    use_hsm_smoothing: bool = False  # 三菱 M70/M80 高速高精度前瞻平滑控制 (G05.1 Q1/Q0)
    include_flip_setup: bool = True
    # 异形毛坯夹歪旋转补偿角度（度）：三菱用 G68，FluidNC 后端坐标旋转
    work_rotation_deg: float = 0.0
    # 是否生成 Z+5mm 试走轮廓描边核对程序（Dry-Run 防撞压板/偏位）
    include_dry_run_trace: bool = False
    # 是否生成铝软爪/仿形定位凹槽治具程序
    include_soft_jaw_fixture: bool = False
    # 工业进阶：盲孔钻深基准（tip=钻尖深 / full_cylinder=有效全径深自动补钻尖锥高）
    drill_depth_mode: Literal["tip", "full_cylinder"] = "tip"
    # 工业进阶：是否启用跨工序 IPW 残料自动生成二次清角（Rest Machining）工序
    enable_rest_machining: bool = False
    # 工业进阶：一夹多件多坐标系输出（如 ["G54","G55","G56","G57"]；留空则按单件 G54）
    fixture_wcs_list: list[str] = Field(default_factory=list)
    tools: list[ToolItem] = Field(default_factory=list)
    overrides: list[OperationOverride] = Field(default_factory=list)
    global_cut: Optional[GlobalCutParams] = None
    custom_gcode: Optional[CustomGCode] = None
    post_config: Optional[PostConfig] = None


class SolidMeshRequest(BaseModel):
    part: PartModel
    deflection: float = 0.15


class PlanResponse(BaseModel):
    machine: MachineProfile
    material: MaterialPreset
    tool_change_mode: ToolChangeMode
    operations: list[OperationPlan]
    toolpath_segments: list[ToolpathSegment]
    safety_checks: list[SafetyCheckItem]
    can_export: bool
    total_estimated_seconds: float
    tool_changes_count: int
    gcode_files: list[GCodeFileOutput]
    setup_sheet: SetupSheet
    warning_paths: list[ToolpathSegment] = Field(default_factory=list)
    backplot_segments: list[ToolpathSegment] = Field(default_factory=list)
    nc_summary: dict = Field(default_factory=dict)


GeomRefKind = Literal["face", "edge", "corner"]


class SelectedGeomRef(BaseModel):
    """用户在 3D 视口中选中的几何子图元（面 / 边 / 角），支持单选与多选提交给 AI 识别与修改。"""

    id: str
    kind: GeomRefKind
    label: str
    position: list[float] = Field(default_factory=list)
    normal: list[float] = Field(default_factory=list)
    size_hint: str = ""
    current_fillet: Optional[float] = None
    current_chamfer: Optional[float] = None
    linked_feature_id: Optional[str] = None


class AIChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class FeatureReviewRequest(BaseModel):
    part: PartModel
    selected_feature_ids: list[str] = Field(default_factory=list)
    selected_geom_refs: list[SelectedGeomRef] = Field(default_factory=list)
    user_prompt: str = ""
    mode: Literal["review", "modify"] = "review"
    machine_id: str = "mitsubishi_m70_manual"
    custom_machine: Optional[MachineProfile] = None
    tool_change_mode: ToolChangeMode = "split_by_tool"
    tools: list[ToolItem] = Field(default_factory=list)
    ai_config: Optional[AIProviderConfig] = None
    chat_history: list[AIChatTurn] = Field(default_factory=list)
    recent_actions: list[str] = Field(default_factory=list)
    # 当前用户已经设置的工艺覆盖参数，以及当前 plan 的工序参数（让 AI 能“在现有数值上改”）
    current_overrides: list[OperationOverride] = Field(default_factory=list)
    current_operations: list[dict] = Field(default_factory=list)


class FeaturePatch(BaseModel):
    target_scope: Literal["feature", "part", "add_feature", "delete_feature", "override"] = "feature"
    feature_id: str
    feature_name: str
    field: str
    field_label: str
    old_value: object
    new_value: object
    reason: str


class FeatureReviewFinding(BaseModel):
    feature_id: str
    feature_name: str
    severity: Severity
    title: str
    explanation: str
    recommendation: str


class FeatureReviewResponse(BaseModel):
    used_live_ai: bool
    provider_label: str
    summary: str
    findings: list[FeatureReviewFinding]
    patches: list[FeaturePatch]
    undo_steps: int = 0
    redo_steps: int = 0


class ImageAnalyzeResponse(BaseModel):
    used_live_ai: bool
    provider_label: str
    part: PartModel
    confidence_notes: list[str]
    items_to_verify: list[str]


class MentionRef(BaseModel):
    """聊天框 @ 引用的对象：刀具或特征。"""

    kind: Literal["tool", "feature", "machine", "material"]
    id: str
    label: str = ""


class TextToCADRequest(BaseModel):
    prompt: str
    current_part: Optional[PartModel] = None
    ai_config: Optional[AIProviderConfig] = None
    chat_history: list[AIChatTurn] = Field(default_factory=list)
    recent_actions: list[str] = Field(default_factory=list)
    mentions: list[MentionRef] = Field(default_factory=list)
    tools: list[ToolItem] = Field(default_factory=list)


class ClarificationOption(BaseModel):
    label: str
    description: str = ""
    resolved_prompt: str


class ClarificationPrompt(BaseModel):
    question: str
    options: list[ClarificationOption] = Field(default_factory=list)


class TextToCADResponse(BaseModel):
    used_live_ai: bool
    provider_label: str
    part: PartModel
    summary: str
    parsed_steps: list[str]
    undo_steps: int = 0
    redo_steps: int = 0
    needs_clarification: bool = False
    clarification: Optional[ClarificationPrompt] = None
    # AI 干完活自检：问题列表（空 = 自检通过）
    self_check: list[str] = Field(default_factory=list)


class AITestRequest(BaseModel):
    ai_config: AIProviderConfig


class AITestResponse(BaseModel):
    ok: bool
    latency_ms: int
    message: str
    model_used: str


class AIOptimizeParamsRequest(BaseModel):
    part: PartModel
    machine_id: str = "mitsubishi_m70_manual"
    custom_machine: Optional[MachineProfile] = None
    machine_override: Optional[MachineOverride] = None
    overrides: list[OperationOverride] = Field(default_factory=list)
    global_cut: Optional[GlobalCutParams] = None
    cut_aggressiveness: CutAggressiveness = "conservative"
    user_note: str = ""
    tools: list[ToolItem] = Field(default_factory=list)
    ai_config: Optional[AIProviderConfig] = None


class AIOpParamRecommendation(BaseModel):
    feature_id: str
    feature_name: str
    op_label: str
    tool_name: str
    rpm: int
    feed_xy: int
    feed_z: int
    step_down: float
    step_over: float
    cut_direction: CutDirection = "auto"
    anti_witness_mark: bool = True
    spring_pass: bool = False
    reason: str


class AISuggestedTool(BaseModel):
    """AI 建议补充的刀具（如近满刀切槽 → 建议加一把 Ø3 立铣刀走摆线铣槽）。"""

    id: str = ""
    name: str
    type: str = "end_mill"
    diameter: float
    flutes: int = 4
    flute_length: float = 0.0
    stickout: float = 0.0
    material: str = "硬质合金"
    coating: str = "AlTiN"
    suitable_for_steel: bool = True
    reason: str = ""


class AIOptimizeParamsResponse(BaseModel):
    used_live_ai: bool
    provider_label: str
    summary: str
    safety_principles: list[str] = Field(default_factory=list)
    recommendations: list[AIOpParamRecommendation] = Field(default_factory=list)
    overrides: list[OperationOverride] = Field(default_factory=list)
    suggested_tools: list[AISuggestedTool] = Field(default_factory=list)


class AISketchAssistRequest(BaseModel):
    part: PartModel
    prompt: str
    selected_sketch_ids: list[str] = Field(default_factory=list)
    ai_config: Optional[AIProviderConfig] = None
    chat_history: list[AIChatTurn] = Field(default_factory=list)
    recent_actions: list[str] = Field(default_factory=list)


class AISketchAssistResponse(BaseModel):
    used_live_ai: bool
    provider_label: str
    summary: str
    actions: list[str] = Field(default_factory=list)
    auto_exit_to_3d: bool = False
    part: PartModel
    undo_steps: int = 0
    redo_steps: int = 0


class AgentStep(BaseModel):
    """多步自主 Agent 的一轮记录。"""

    index: int
    title: str
    detail: str = ""
    actions: int = 0
    can_export: Optional[bool] = None
    status: Severity = "ok"


class AgentSettings(BaseModel):
    """后处理 / 排程层参数（由多步 Agent 可建议修改，也用于展示当前状态）。"""

    use_arcs: bool = True
    use_line_numbers: bool = False
    use_hsm_smoothing: bool = False
    include_flip_setup: bool = True
    work_rotation_deg: float = 0.0
    include_dry_run_trace: bool = True
    include_soft_jaw_fixture: bool = False
    minimize_tool_changes: bool = True
    cut_aggressiveness: CutAggressiveness = "conservative"
    tool_change_mode: ToolChangeMode = "split_by_tool"


class AgentPlanRequest(BaseModel):
    goal: str
    part: PartModel
    machine_id: str = "mitsubishi_m70_manual"
    custom_machine: Optional[MachineProfile] = None
    machine_override: Optional[MachineOverride] = None
    tools: list[ToolItem] = Field(default_factory=list)
    overrides: list[OperationOverride] = Field(default_factory=list)
    cut_aggressiveness: CutAggressiveness = "conservative"
    ai_config: Optional[AIProviderConfig] = None
    max_rounds: int = 3
    current_settings: AgentSettings = Field(default_factory=AgentSettings)


class AgentPlanResponse(BaseModel):
    used_live_ai: bool
    provider_label: str
    summary: str
    goal: str = ""
    steps: list[AgentStep] = Field(default_factory=list)
    part: PartModel
    overrides: list[OperationOverride] = Field(default_factory=list)
    can_export: bool = False
    remaining_errors: list[str] = Field(default_factory=list)
    question: str = ""
    rounds: int = 0
    suggested_settings: AgentSettings = Field(default_factory=AgentSettings)



class GlobalOption(BaseModel):
    """全局 AI 助手可见的机床 / 材料选项。"""

    id: str
    name: str = ""


class GlobalCommandRequest(BaseModel):
    goal: str
    part: PartModel
    machine: MachineProfile
    machines: list[GlobalOption] = Field(default_factory=list)
    materials: list[GlobalOption] = Field(default_factory=list)
    tools: list[ToolItem] = Field(default_factory=list)
    overrides: list[OperationOverride] = Field(default_factory=list)
    settings: AgentSettings = Field(default_factory=AgentSettings)
    ai_config: Optional[AIProviderConfig] = None
    mentions: list[MentionRef] = Field(default_factory=list)
    chat_history: list[AIChatTurn] = Field(default_factory=list)
    safety_checks: list[dict] = Field(default_factory=list)
    operations_summary: list[dict] = Field(default_factory=list)


class GlobalCommandResponse(BaseModel):
    used_live_ai: bool
    provider_label: str = ""
    summary: str = ""
    machine_id: Optional[str] = None
    material_id: Optional[str] = None
    settings: Optional[AgentSettings] = None
    overrides: Optional[list[OperationOverride]] = None
    goto_step: Optional[int] = None
    scale_factor: Optional[float] = None
    updated_part: Optional[PartModel] = None
    part_notes: list[str] = Field(default_factory=list)
    updated_tools: Optional[list[ToolItem]] = None
    tool_notes: list[str] = Field(default_factory=list)
    undo_steps: int = 0
    redo_steps: int = 0
    export_action: Optional[Literal["step", "gcode"]] = None
    warnings: list[str] = Field(default_factory=list)
    applied_notes: list[str] = Field(default_factory=list)
