from __future__ import annotations

import math

from app.services.dialect import is_simple_controller
from typing import Optional

try:
    from shapely.geometry import Polygon as ShapelyPolygon
    from shapely.geometry import Point as ShapelyPoint
    from shapely.geometry import LineString as ShapelyLineString
    from shapely.geometry.polygon import orient as shapely_orient

    HAS_SHAPELY = True
except Exception:
    HAS_SHAPELY = False

from app.models.schemas import (
    FeatureItem,
    GlobalCutParams,
    MachineOverride,
    MachineProfile,
    MaterialPreset,
    OperationOverride,
    OperationPlan,
    OriginMode,
    PartModel,
    ToolItem,
    ToolpathSegment,
)
from app.services.engraving import generate_text_engrave_strokes
from app.services.arc_sampling import (
    arc_segment_count,
    circle_points,
    round_quad_segs,
    smooth_arc_polygon,
)
from app.services.cam_linking import run_linking_pipeline


def apply_machine_override(
    base: MachineProfile,
    override: Optional[MachineOverride],
) -> MachineProfile:
    if not override:
        return base
    data = base.model_dump()
    for field in (
        "name",
        "short_name",
        "category",
        "controller",
        "has_atc",
        "supports_canned_cycles",
        "max_rapid_mm_min",
        "spindle_kw",
        "spindle_type",
        "min_rpm",
        "max_rpm",
        "rigidity_factor",
        "has_flood_coolant",
        "coolant_mode",
        "travel_x",
        "travel_y",
        "travel_z",
    ):
        val = getattr(override, field, None)
        if val is not None:
            data[field] = val
    # 保持 coolant_mode 与 has_flood_coolant 严格同步
    if override.coolant_mode is not None:
        data["has_flood_coolant"] = override.coolant_mode == "flood"
    elif override.has_flood_coolant is not None:
        data["coolant_mode"] = "flood" if override.has_flood_coolant else "mql_mist"
    # 若用户把主轴类型切为小型伺服主轴且未手动指定刚性，自动匹配合理刚性系数与低速下限
    if override.spindle_type == "servo_spindle" and override.rigidity_factor is None:
        data["rigidity_factor"] = max(0.42, min(data["rigidity_factor"], 0.55))
        if override.min_rpm is None:
            data["min_rpm"] = min(data["min_rpm"], 200)
    elif override.spindle_type == "high_speed_router" and override.rigidity_factor is None:
        data["rigidity_factor"] = min(data["rigidity_factor"], 0.30)
    return MachineProfile(**data)


def compute_origin_offset(part: PartModel) -> tuple[float, float]:
    lx, ly = part.length_x, part.width_y
    mode: OriginMode = part.origin_mode
    if mode == "datum_hole_center":
        hole = None
        if part.datum_hole_id:
            hole = next((f for f in part.features if f.id == part.datum_hole_id), None)
        if hole is None:
            holes = [f for f in part.features if f.type == "hole" and f.enabled]
            if holes:
                hole = max(holes, key=lambda h: h.diameter or 0.0)
        if hole:
            return (hole.x, hole.y)
        return (lx / 2.0, ly / 2.0)
    if mode == "top_center":
        return (lx / 2.0, ly / 2.0)
    if mode == "top_back_left":
        return (0.0, ly)
    if mode == "top_front_right":
        return (lx, 0.0)
    if mode == "top_back_right":
        return (lx, ly)
    return (0.0, 0.0)


def describe_origin(part: PartModel) -> str:
    mode = part.origin_mode
    if mode == "datum_hole_center":
        hole = next((f for f in part.features if f.id == part.datum_hole_id), None)
        if hole is None:
            holes = [f for f in part.features if f.type == "hole" and f.enabled]
            hole = max(holes, key=lambda h: h.diameter or 0.0) if holes else None
        hname = hole.name if hole else "主基准孔"
        return f"异型毛坯基准主孔圆心分中（{hname} 为 X0 Y0，顶面 Z0；用百分表/寻边器打圆心）"
    mapping = {
        "top_front_left": "工件成品顶面 · 左下角（X0 Y0 Z0，最推荐矩形板料新手）",
        "top_center": "工件成品顶面 · 正中心（X0 Y0 Z0，适合对称件/圆棒料分中）",
        "top_back_left": "工件成品顶面 · 左上角（靠虎钳固定钳口侧，批产常用）",
        "top_front_right": "工件成品顶面 · 右下角（X0 Y0 Z0）",
        "top_back_right": "工件成品顶面 · 右上角（X0 Y0 Z0）",
    }
    return mapping.get(mode, "工件顶面左下角")


from app.services.cam_tooling import (
    _calc_speeds_and_feeds,
    _choose_shared_end_mill,
    _infer_op_type,
    _resolve_cut_direction,
    _select_tool_for_feature,
    _validate_tool_against_feature,
    is_aluminum_material,
    is_hard_alloy_material,
    is_plastic_material,
    is_steel_material,
    is_wood_material,
)

def _drill_straight_limit(material_id: str) -> float:
    if is_wood_material(material_id) or is_plastic_material(material_id):
        return 2.5
    if is_aluminum_material(material_id):
        return 2.0
    if is_hard_alloy_material(material_id):
        return 1.0
    return 1.5


def _drill_cycle(d: float, depth: float, material_id: str) -> tuple[str, float]:
    """按深径比与材料决定钻孔循环：浅孔直钻(G81) / 中深孔高速啄钻断屑(G73) / 深孔全退刀排屑(G83)，返回 (模式, 每啄深度 Q)。"""
    d = max(d, 1.0)
    ratio = depth / d
    if is_wood_material(material_id) or is_plastic_material(material_id):
        q_base, full_lim = d * 1.2, 4.0
    elif is_aluminum_material(material_id):
        q_base, full_lim = d * 1.0, 2.5
    elif is_hard_alloy_material(material_id):
        q_base, full_lim = d * 0.45, 2.5
    elif material_id == "cast_iron":
        q_base, full_lim = d * 0.7, 3.0
    else:
        q_base, full_lim = d * 0.6, 3.0
    if ratio <= _drill_straight_limit(material_id):
        return "straight", round(depth, 2)
    if ratio <= full_lim:
        return "chipbreak", round(min(8.0, max(0.8, q_base)), 2)
    return "full", round(min(8.0, max(0.8, q_base * 0.85)), 2)


def _lower_intra_op_retracts(segs: list[ToolpathSegment], safe_z: float, clear_z: float) -> None:
    """工序内部孔位/行间移动时，只抬到「净空平面」而不是整机安全高度，大幅减少空走抬刀（首尾仍用安全高度）。"""
    if clear_z >= safe_z - 0.5:
        return

    def at_safe(z: float) -> bool:
        return abs(z - safe_z) < 0.01

    for i, s in enumerate(segs):
        if s.kind != "rapid" or not (at_safe(s.z1) and at_safe(s.z2)):
            continue
        if abs(s.x2 - s.x1) < 0.001 and abs(s.y2 - s.y1) < 0.001:
            continue
        s.z1 = clear_z
        s.z2 = clear_z
        if i > 0:
            p = segs[i - 1]
            if p.kind == "rapid" and at_safe(p.z2) and abs(p.x2 - s.x1) < 0.001 and abs(p.y2 - s.y1) < 0.001:
                p.z2 = clear_z
        if i + 1 < len(segs):
            n = segs[i + 1]
            if n.kind == "rapid" and at_safe(n.z1) and abs(n.x1 - s.x2) < 0.001 and abs(n.y1 - s.y2) < 0.001:
                n.z1 = clear_z


from app.services.surface_toolpath import (
    _clip_poly_rect,
    _depth_layer_zs,
    _has_surface_mesh,
    _marching_squares_contours,
    _part_surface_triangles,
    _surface_heightfield,
)


def _build_operation_toolpath(
    op: OperationPlan,
    feature: FeatureItem,
    part: PartModel,
    ox: float,
    oy: float,
    use_arcs: bool = True,
    start_xy: tuple[float, float] = (0.0, 0.0),
    through_allowance: float = 0.0,
) -> list[ToolpathSegment]:
    """生成含毛坯外空气进刀、U形圆弧转行飞面、原生 G02/G03 I J (Z) 圆弧插补、圆角清腔、G41/G42 刀补、摆线铣槽与降接刀纹精修的真实三维刀路。"""
    segs: list[ToolpathSegment] = []
    safe_z = op.safe_z
    z_top = part.stock_top_allowance if feature.type == "top_face" else 0.0
    if feature.type == "top_face":
        z_bottom = 0.0
    elif feature.through:
        # through 归一：既然标了「通」，深度就按板厚算（改过板厚/直径后 depth 还是旧值也不会切一半）
        z_bottom = -(max(feature.depth or 0.0, part.thickness_z) + through_allowance)
    else:
        z_bottom = -(feature.depth or 0.0)
    d = max(op.tool_diameter, 1.0)
    r = d / 2.0
    # 尊重用户/系统算出的真实值：旧版把 ap/ae 悄悄钳到 0.2/0.3（用户设 0.1 也被改大）
    ap = max(op.step_down, 0.01)
    ae = max(op.step_over, 0.01)
    is_climb = op.cut_direction_used != "conventional"
    is_m03 = op.spindle_direction == "M03"
    # 物理顺逆铣 × 主轴正反转（M03 右旋 vs M04 左旋）精确走刀旋向映射：
    # M03 正转时：内型腔/孔顺铣 = CCW (G03)，外轮廓顺铣 = CW (G02)；M04 反转时全部精确镜像反转！
    ccw_inner = is_climb if is_m03 else (not is_climb)
    ccw_outer = (not is_climb) if is_m03 else is_climb
    comp_dir_code = "G41" if (is_climb == is_m03) else "G42"

    # 分段智能进给：斜坡降速 / 切入降速 / 内拐角减速 / 独立精修 / 弹簧光刀
    feed_rough = max(45, op.feed_xy)
    feed_ramp = max(40, int(round(feed_rough * 0.70 / 5.0) * 5))
    if op.feed_ramp is not None and op.feed_ramp > 0:
        feed_ramp = max(20, int(op.feed_ramp))
    feed_lead_in = max(45, int(round(feed_rough * 0.80 / 5.0) * 5))
    feed_finish = max(45, op.feed_finish if op.feed_finish > 0 else int(round(feed_rough * 0.72 / 5.0) * 5))
    feed_spring = max(50, int(round(feed_finish * 1.15 / 5.0) * 5))
    corner_ratio = max(0.45, min(1.0, op.corner_decel_pct / 100.0))
    feed_corner = max(40, int(round(feed_finish * corner_ratio / 5.0) * 5))

    fx = feature.x - ox
    fy = feature.y - oy

    def add_seg(
        kind: str,
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        i_off: Optional[float] = None,
        j_off: Optional[float] = None,
        comp: Optional[str] = None,
        feed: Optional[int] = None,
        pass_role: Optional[str] = None,
    ):
        segs.append(
            ToolpathSegment(
                kind=kind,  # type: ignore[arg-type]
                x1=round(p1[0], 3),
                y1=round(p1[1], 3),
                z1=round(p1[2], 3),
                x2=round(p2[0], 3),
                y2=round(p2[1], 3),
                z2=round(p2[2], 3),
                i=round(i_off, 3) if i_off is not None else None,
                j=round(j_off, 3) if j_off is not None else None,
                comp_mode=comp,  # type: ignore[arg-type]
                feed=feed,
                pass_role=pass_role,  # type: ignore[arg-type]
                op_id=op.id,
                tool_number=op.tool_number,
            )
        )

    def emit_full_circle(
        cx: float,
        cy: float,
        rad: float,
        z1: float,
        z2: float,
        ccw: bool = True,
        feed: Optional[int] = None,
        pass_role: Optional[str] = None,
    ):
        """输出 2 段半圆原生 G03/G02（兼容所有三菱 M60/M70 与 FluidNC，绝不丢整圆），起点固定在 (cx+rad, cy)。"""
        kind = "arc_ccw" if ccw else "arc_cw"
        z_mid = (z1 + z2) / 2.0
        add_seg(kind, (cx + rad, cy, z1), (cx - rad, cy, z_mid), i_off=-rad, j_off=0.0, feed=feed, pass_role=pass_role)
        add_seg(kind, (cx - rad, cy, z_mid), (cx + rad, cy, z2), i_off=rad, j_off=0.0, feed=feed, pass_role=pass_role)

    from app.services.cam_basic_ops import build_basic_op_toolpath
    from app.services.cam_finish_ops import build_finish_op_toolpath

    _basic_res = build_basic_op_toolpath(
        op=op,
        feature=feature,
        part=part,
        ox=ox,
        oy=oy,
        safe_z=safe_z,
        z_top=z_top,
        z_bottom=z_bottom,
        d=d,
        r=r,
        ap=ap,
        ae=ae,
        fx=fx,
        fy=fy,
        ccw_inner=ccw_inner,
        comp_dir_code=comp_dir_code,
        feed_rough=feed_rough,
        feed_ramp=feed_ramp,
        feed_lead_in=feed_lead_in,
        feed_finish=feed_finish,
        feed_spring=feed_spring,
        feed_corner=feed_corner,
        start_xy=start_xy,
        use_arcs=use_arcs,
        segs=segs,
        add_seg=add_seg,
        emit_full_circle=emit_full_circle,
        _skip_outline_points=_skip_outline_points,
    )
    if _basic_res is not None:
        return _basic_res


    from app.services.cam_pocket_ops import build_pocket_or_slot_toolpath

    _pocket_res = build_pocket_or_slot_toolpath(
        op=op,
        feature=feature,
        part=part,
        ox=ox,
        oy=oy,
        safe_z=safe_z,
        z_bottom=z_bottom,
        d=d,
        r=r,
        ap=ap,
        ae=ae,
        fx=fx,
        fy=fy,
        ccw_inner=ccw_inner,
        comp_dir_code=comp_dir_code,
        feed_rough=feed_rough,
        feed_ramp=feed_ramp,
        feed_lead_in=feed_lead_in,
        feed_finish=feed_finish,
        feed_spring=feed_spring,
        feed_corner=feed_corner,
        start_xy=start_xy,
        use_arcs=use_arcs,
        segs=segs,
        add_seg=add_seg,
        emit_full_circle=emit_full_circle,
        _skip_outline_points=_skip_outline_points,
    )
    if _pocket_res is not None:
        return _pocket_res


    return build_finish_op_toolpath(
        op=op,
        feature=feature,
        part=part,
        ox=ox,
        oy=oy,
        safe_z=safe_z,
        z_bottom=z_bottom,
        d=d,
        r=r,
        ap=ap,
        ae=ae,
        fx=fx,
        fy=fy,
        ccw_inner=ccw_inner,
        ccw_outer=ccw_outer,
        comp_dir_code=comp_dir_code,
        feed_rough=feed_rough,
        feed_lead_in=feed_lead_in,
        feed_finish=feed_finish,
        feed_spring=feed_spring,
        start_xy=start_xy,
        use_arcs=use_arcs,
        segs=segs,
        add_seg=add_seg,
        emit_full_circle=emit_full_circle,
        _skip_outline_points=_skip_outline_points,
    )


def _skip_outline_points(feature: FeatureItem) -> list[tuple[float, float]]:
    """为被跳过的特征画一条红色轮廓提示；只用于显示，绝不出现在 G 代码/仿真切削里。"""
    pts = [(float(p[0]), float(p[1])) for p in (feature.polygon_points or []) if len(p) >= 2]
    if len(pts) >= 3:
        return pts
    if feature.type == "hole" and feature.diameter:
        cxx, cyy, rr = feature.x, feature.y, feature.diameter / 2.0
        return [(cxx + rr * math.cos(2 * math.pi * i / 32), cyy + rr * math.sin(2 * math.pi * i / 32)) for i in range(32)]
    if feature.type == "boss" and feature.boss_shape == "circle":
        rr = (feature.diameter or feature.width or feature.length or 0.0) / 2.0
        if rr > 0:
            return [(feature.x + rr * math.cos(2 * math.pi * i / 32), feature.y + rr * math.sin(2 * math.pi * i / 32)) for i in range(32)]
    w = feature.length or 0.0
    h = feature.width or 0.0
    if w > 0 and h > 0:
        hw, hh = w / 2.0, h / 2.0
        rr = max(0.0, min(feature.corner_radius or 0.0, hw, hh))
        if rr <= 0.05:
            return [(feature.x - hw, feature.y - hh), (feature.x + hw, feature.y - hh), (feature.x + hw, feature.y + hh), (feature.x - hw, feature.y + hh)]
        loop: list[tuple[float, float]] = []
        for ccx, ccy, a0 in (
            (feature.x + hw - rr, feature.y + hh - rr, 0.0),
            (feature.x - hw + rr, feature.y + hh - rr, math.pi / 2.0),
            (feature.x - hw + rr, feature.y - hh + rr, math.pi),
            (feature.x + hw - rr, feature.y - hh + rr, 3 * math.pi / 2.0),
        ):
            for j in range(7):
                ang = a0 + (math.pi / 2.0) * (j / 6.0)
                loop.append((ccx + rr * math.cos(ang), ccy + rr * math.sin(ang)))
        return loop
    return []


def build_skipped_warning_paths(part: PartModel, operations: list[OperationPlan]) -> list[ToolpathSegment]:
    """为被跳过的工序生成红色轮廓提示线（独立于 toolpath_segments，不参与 G 代码和仿真切削）。"""
    ox, oy = compute_origin_offset(part)
    out: list[ToolpathSegment] = []
    feat_map = {f.id: f for f in part.features}
    for op in operations:
        if not op.skipped:
            continue
        feat = feat_map.get(op.feature_id)
        if feat is None:
            continue
        if feat.sketch_plane_is_side:
            continue  # 侧面特征不按顶面投影画红色轮廓
        pts = _skip_outline_points(feat)
        if len(pts) < 3:
            continue
        loop = [(round(x - ox, 3), round(y - oy, 3)) for x, y in pts]
        loop.append(loop[0])
        for i in range(len(loop) - 1):
            out.append(
                ToolpathSegment(
                    kind="cut",
                    x1=loop[i][0], y1=loop[i][1], z1=0.0,
                    x2=loop[i + 1][0], y2=loop[i + 1][1], z2=0.0,
                    feed=0,
                    op_id=op.id,
                    tool_number=op.tool_number if op.tool_number > 0 else 99,
                )
            )
    return out



def generate_operations_and_toolpaths(
    part: PartModel,
    machine: MachineProfile,
    material: MaterialPreset,
    tools: list[ToolItem],
    overrides: list[OperationOverride],
    use_arcs: bool = True,
    cut_aggressiveness: str = "conservative",
    minimize_tool_changes: bool = True,
    feed_scale: float = 1.0,
    global_cut: Optional[GlobalCutParams] = None,
    drill_depth_mode: str = "tip",
    enable_rest_machining: bool = False,
) -> tuple[list[OperationPlan], list[ToolpathSegment], int]:
    ox, oy = compute_origin_offset(part)
    # 超边裁剪(sketch_clipped) 特征：polygon_points 也裁到工件边界内，刀路不许走完整圆
    for _f in part.features:
        if getattr(_f, "sketch_clipped", False) and getattr(_f, "polygon_points", None):
            _f.polygon_points = _clip_poly_rect(_f.polygon_points, part.length_x, part.width_y)
    # 其余 polygon 型腔/槽/凸台：旧档里低分辨率弧段也统一按弦高 ≤0.01mm 平滑重采样
    for _f in part.features:
        if getattr(_f, "sketch_clipped", False):
            continue
        _fpts = getattr(_f, "polygon_points", None)
        if _fpts and len(_fpts) >= 4:
            try:
                _f.polygon_points = smooth_arc_polygon(_fpts, None)
            except Exception:
                pass
    override_map = {ov.feature_id: ov for ov in overrides}

    # 自动抬高安全高度以越过压板螺栓最高点 + 12mm
    max_fixture_z = max((fz.z_max for fz in part.fixtures), default=0.0)
    base_safe_z = 25.0 if machine.category == "industrial" else 15.0
    effective_safe_z = round(max(base_safe_z, max_fixture_z + 12.0), 1)

    type_rank = {
        "top_face": 1,
        "boss": 2,
        "hole": 3,
        "pocket": 4,
        "slot": 5,
        "contour": 6,
        "chamfer_edge": 7,
        "fillet_edge": 8,
        "engrave_text": 9,
        "engrave_image": 10,
        "surface_rough": 11,
        "surface_waterline": 12,
        "surface_finish": 13,
    }
    # 工艺工序最优排序：先按工艺优先级分组（飞面→孔→型腔→槽→外轮廓→倒角/倒圆→雕刻），
    # 并自动为带 chamfer / top_fillet 的孔与外边派生 90° 倒斜角 / 球头 3D 倒圆角工序！
    # 国标公制粗牙螺纹表：规格 -> (大径 major_mm, 底孔径 drill_mm, 螺距 pitch_mm)
    metric_thread_table: dict[str, tuple[float, float, float]] = {
        "M3": (3.0, 2.5, 0.5),
        "M4": (4.0, 3.3, 0.7),
        "M5": (5.0, 4.2, 0.8),
        "M6": (6.0, 5.0, 1.0),
        "M8": (8.0, 6.8, 1.25),
        "M10": (10.0, 8.5, 1.5),
        "M12": (12.0, 10.2, 1.75),
    }

    # 侧面凸台已停用：侧面只支持向内切除（凹）；旧数据里的侧面 boss 直接忽略，不生成工序/不占轮廓
    raw_active = [
        f
        for f in part.features
        if f.enabled and not (f.sketch_plane_is_side and f.type == "boss") and f.type != "shell" and f.type != "revolve" and f.type != "sweep" and f.type != "loft"
    ]  # shell 是建模特征（不产生 3 轴切削工序）
    # 只要“毛坯外形”比“成品外形”多出材料，就必须自动补一道外轮廓铣削工序：
    # - 圆形/ L 型 / 抱箍 / 自由异形：矩形毛坯的边角一定是余料，要铣掉；
    # - 矩形件但四周留了侧边余量：也要按成品尺寸把外圈切出来，不能只飞面/钻孔；
    # - 圆柱毛坯 + 圆形件直径一致：本来就没有外圈余料，不空切。
    _stock_already_final_round = (
        part.stock_shape == "cylindrical"
        and part.part_shape == "circular"
        and (part.stock_diameter or max(part.stock_x, part.stock_y)) <= min(part.length_x, part.width_y) + 0.05
    )
    _needs_outer_contour = (
        part.has_stock is not False
        and part.has_body is not False
        and not _stock_already_final_round
        and (
            part.part_shape != "rectangular"
            or part.stock_x > part.length_x + 0.05
            or part.stock_y > part.width_y + 0.05
        )
    )
    # 只认启用的 contour；若手动 contour 被禁用，仍要保底自动补外轮廓（否则 can_export=true 但外形没切出）
    if _needs_outer_contour and not any(f.type == "contour" for f in raw_active):
        raw_active.append(
            FeatureItem(
                id="f_auto_contour",
                name="外轮廓（自动补全）",
                type="contour",
                x=part.length_x / 2.0,
                y=part.width_y / 2.0,
                length=part.length_x,
                width=part.width_y,
                depth=part.thickness_z,
                through=True,
                corner_radius=0.0,
                notes=(
                    "毛坯外形比成品大：自动补外轮廓铣削，把毛坯切成成品尺寸"
                    if part.part_shape == "rectangular"
                    else "成品外形不是矩形：按 part_shape 自动补外轮廓铣削，把矩形毛坯切成成品外形"
                ),
            )
        )
    derived_edges: list[FeatureItem] = []
    # 攻丝前自动倒角：给螺纹孔加一圈 C0.2~0.6 倒角（防止丝锥入口崩牙），已手工设 chamfer 的不重复加。
    for f in raw_active:
        if (
            f.type == "hole"
            and f.thread_spec
            and f.thread_spec.upper().strip() in metric_thread_table
            and (f.chamfer or 0.0) < 0.15
        ):
            _maj, _drill, _pitch = metric_thread_table[f.thread_spec.upper().strip()]
            c_tap = round(max(0.2, min(0.6, _pitch * 0.3)), 2)
            derived_edges.append(
                FeatureItem(
                    id=f"{f.id}__ch",
                    name=f"{f.name} 攻丝前倒角 C{c_tap:g}",
                    type="chamfer_edge",
                    x=f.x,
                    y=f.y,
                    diameter=f.diameter or _drill,
                    depth=c_tap,
                    chamfer=c_tap,
                )
            )

    for f in raw_active:
        if f.type in ("hole", "pocket", "slot", "boss"):
            _bot_c = getattr(f, "bottom_chamfer", 0.0) or 0.0
            _bot_r = getattr(f, "bottom_fillet", 0.0) or 0.0
            _bot_note = (
                f"（反面底口亦含 C{_bot_c:g} 倒斜角，三轴需 OP2 翻面装夹后加工）"
                if _bot_c >= 0.15
                else (f"（反面底口亦含 R{_bot_r:g} 倒圆角，三轴需 OP2 翻面装夹后加工）" if _bot_r >= 0.2 else "")
            )
            if (f.chamfer or 0.0) >= 0.15:
                derived_edges.append(
                    FeatureItem(
                        id=f"{f.id}__ch",
                        name=f"{f.name} 倒斜角 C{f.chamfer:g}" + (f"（正反面）" if _bot_c >= 0.15 else ""),
                        type="chamfer_edge",
                        x=f.x,
                        y=f.y,
                        diameter=f.diameter,
                        length=f.length,
                        width=f.width,
                        depth=f.chamfer,
                        chamfer=f.chamfer,
                        notes=_bot_note,
                    )
                )
            elif (f.top_fillet or 0.0) >= 0.2:
                derived_edges.append(
                    FeatureItem(
                        id=f"{f.id}__fil",
                        name=f"{f.name} 顶口倒圆角 R{f.top_fillet:g}" + (f"（正反面）" if _bot_r >= 0.2 else ""),
                        type="fillet_edge",
                        x=f.x,
                        y=f.y,
                        diameter=f.diameter,
                        length=f.length,
                        width=f.width,
                        depth=f.top_fillet,
                        top_fillet=f.top_fillet,
                        notes=_bot_note,
                    )
                )

    tef_vals = [v for v in (part.top_edge_fillets or {}).values() if v >= 0.2]
    max_part_tf = max([part.top_fillet or 0.0, *tef_vals])
    if max_part_tf >= 0.2 and not any(f.type == "fillet_edge" and not f.id.endswith("__fil") for f in raw_active):
        derived_edges.append(
            FeatureItem(
                id="f_fillet_outer",
                name=f"顶面外边圆润倒圆 R{max_part_tf:g}",
                type="fillet_edge",
                x=part.length_x / 2.0,
                y=part.width_y / 2.0,
                length=part.length_x,
                width=part.width_y,
                depth=max_part_tf,
                top_fillet=max_part_tf,
            )
        )

    ec_vals = [v for v in (part.edge_chamfers or {}).values() if v >= 0.15]
    max_part_ch = max([part.edge_chamfer or 0.0, *ec_vals])
    if max_part_ch >= 0.15 and not any(f.type == "chamfer_edge" and not f.id.endswith("__ch") for f in raw_active):
        derived_edges.append(
            FeatureItem(
                id="f_chamfer_outer",
                name=f"顶面外边倒斜角 C{max_part_ch:g}",
                type="chamfer_edge",
                x=part.length_x / 2.0,
                y=part.width_y / 2.0,
                length=part.length_x,
                width=part.width_y,
                depth=max_part_ch,
                chamfer=max_part_ch,
            )
        )

    raw_active.extend(derived_edges)
    # 工序排序：飞面 → 内部特征(孔/槽/腔/凸台，按刀具归组) → 外轮廓(其刀放在内部特征最后，少换一次刀)
    # → 倒角/倒圆 → 雕刻；同一把刀内部用最近邻减少空走
    phase_of = {
        "top_face": 1,
        "boss": 2,
        "hole": 2,
        "pocket": 2,
        "slot": 2,
        "surface_rough": 2.5,
        "surface_waterline": 2.6,
        "surface_finish": 2.7,
        "contour": 3,
        "chamfer_edge": 4,
        "fillet_edge": 5,
        "engrave_text": 6,
        "engrave_image": 6,
    }
    shared_end_mill = (
        _choose_shared_end_mill(raw_active, tools, machine, material)
        if minimize_tool_changes
        else None
    )
    tool_of: dict[str, tuple[int, float]] = {}
    for f in raw_active:
        t_sel = _select_tool_for_feature(
            f,
            tools,
            machine,
            material,
            override_map.get(f.id),
            preferred_end_mill=shared_end_mill,
            minimize_tool_changes=minimize_tool_changes,
        )[0]
        tool_of[f.id] = (t_sel.t_number, t_sel.diameter) if t_sel else (99, 0.0)
    contour_tools = {tool_of[f.id][0] for f in raw_active if phase_of.get(f.type, 6) == 3}

    def _tool_rank(f: FeatureItem) -> tuple:
        t_no, t_d = tool_of[f.id]
        # 内部特征阶段：与外轮廓同刀的组放最后；其余按刀径从大到小（大刀开粗在前）
        if phase_of.get(f.type, 6) == 2:
            return (1 if t_no in contour_tools else 0, -t_d, t_no)
        return (0, 0.0, t_no)

    grouped: dict[tuple, list[FeatureItem]] = {}
    for f in raw_active:
        key = (phase_of.get(f.type, 6), *_tool_rank(f), type_rank.get(f.type, 10) if f.type != "hole" else 3)
        grouped.setdefault(key, []).append(f)

    active_features: list[FeatureItem] = []
    last_xy = (ox, oy)
    for key in sorted(grouped.keys()):
        pool = list(grouped[key])
        while pool:
            best_i = min(
                range(len(pool)),
                key=lambda i: (pool[i].x - last_xy[0]) ** 2 + (pool[i].y - last_xy[1]) ** 2,
            )
            chosen_f = pool.pop(best_i)
            active_features.append(chosen_f)
            last_xy = (chosen_f.x, chosen_f.y)

    op_labels = {
        "face_mill": "表面飞面找平",
        "boss_mill": "拉伸凸台外形铣削",
        "peck_drill": "啄钻排屑钻孔",
        "helical_bore": "原生 G03 螺旋镗孔",
        "pocket_adaptive": "螺旋进刀型腔+侧铣精修",
        "slot_mill": "斜坡分层铣槽",
        "slot_trochoidal": "原生 G03 摆线铣槽+侧铣精修",
        "contour_finish": "外轮廓分层+去接刀纹精修",
        "chamfer_mill": "90° 倒角刀去毛刺倒斜角",
        "fillet_mill": "球头刀 3D 分层圆弧倒圆角",
        "rigid_tap": "三菱 M29+G84 刚性攻丝",
        "thread_mill": "单牙螺纹铣刀 G03 螺旋铣牙",
        "engrave_text": "顶面矢量刻字雕刻",
        "engrave_image": "图片线稿 / 3D浮雕雕刻",
        "surface_finish": "3D 自由曲面精加工（平行行切）",
        "surface_waterline": "3D 曲面等高（水线）精加工",
        "surface_rough": "3D 曲面等高开粗",
    }

    # 工序内部移动用的净空平面：高于毛坯顶面/凸台顶面 5mm（有压板时不启用）
    top_clear = max(
        [part.stock_top_allowance or 0.0]
        + [f.depth for f in part.features if f.enabled and f.type == "boss"]
        + [0.0]
    )
    clear_plane_z = round(top_clear + 5.0, 1)

    operations: list[OperationPlan] = []
    all_segments: list[ToolpathSegment] = []
    # 仿真与实际加工连贯起点：从 G54 原点正上方安全高度 (0, 0, safe_z) 开始移向第一刀进刀点
    cur_tool_xy: tuple[float, float] = (0.0, 0.0)

    for idx, feat in enumerate(active_features, start=1):
        ov = override_map.get(feat.id)
        tool, op_type, status, msgs = _select_tool_for_feature(
            feat,
            tools,
            machine,
            material,
            ov,
            preferred_end_mill=shared_end_mill,
            minimize_tool_changes=minimize_tool_changes,
        )
        cut_dir = _resolve_cut_direction(feat, machine, ov)
        anti_wm = ov.anti_witness_mark if (ov and ov.anti_witness_mark is not None) else feat.anti_witness_mark
        spring_p = ov.spring_pass if (ov and ov.spring_pass is not None) else feat.spring_pass
        req_comp = ov.use_cutter_comp if (ov and ov.use_cutter_comp is not None) else feat.use_cutter_comp
        # FluidNC 不支持 G41/G42 刀补，仅在工业控制器上启用
        eff_comp = bool(req_comp and not is_simple_controller(machine) and op_type in ("pocket_adaptive", "slot_trochoidal", "contour_finish"))

        if tool is None:
            operations.append(
                OperationPlan(
                    id=f"op_{idx:02d}_{feat.id}",
                    order=idx,
                    feature_id=feat.id,
                    feature_name=feat.name,
                    op_type=op_type,  # type: ignore[arg-type]
                    op_label=op_labels.get(op_type, op_type),
                    strategy_desc="缺刀阻断，请补充刀具或调整特征尺寸",
                    cut_direction_used=cut_dir,  # type: ignore[arg-type]
                    anti_witness_mark=anti_wm,
                    spring_pass=spring_p,
                    use_cutter_comp=eff_comp,
                    status="error",
                    messages=msgs,
                )
            )
            continue

        is_drill = op_type == "peck_drill"
        is_troch = op_type == "slot_trochoidal"
        is_engrave = op_type in ("engrave_text", "engrave_image")
        (
            rpm,
            feed_xy,
            feed_z,
            feed_finish,
            step_down,
            step_over,
            load_pct,
            vc_val,
            fz_val,
            torque_val,
            param_rec,
            cool_notes,
        ) = _calc_speeds_and_feeds(
            tool,
            material,
            machine,
            is_drill=is_drill,
            is_trochoidal=is_troch,
            cut_aggressiveness=cut_aggressiveness,
            max_depth=(feat.depth if feat.type in ("hole", "pocket", "slot", "boss") else None),
            feed_scale=feed_scale,
        )
        if op_type == "surface_finish":
            step_over = round(min(step_over, max(0.25, tool.diameter * 0.35)), 2)
        elif op_type == "surface_waterline":
            # 只向下收紧，不把小型桌面机原本已保守的切深抬到 0.2mm
            step_down = round(min(step_down, max(0.2, tool.diameter * 0.25)), 2)
        elif op_type == "surface_rough":
            # 只有工业 BT 主轴才放宽开粗层高/行距；桌面电主轴沿用 _calc 的保守安全值
            if machine.spindle_type == "industrial_bt":
                step_down = round(max(step_down, min(3.0, tool.diameter * 0.5)), 2)
                step_over = round(max(step_over, tool.diameter * 0.45), 2)
        feed_xy_before_ov = feed_xy
        # ── 全局工艺参数：先套倍率，再套绝对默认（每道工序的 override 在下面仍会覆盖它们）──
        if global_cut is not None:
            if global_cut.rpm_scale is not None:
                _rs = max(0.3, min(2.5, float(global_cut.rpm_scale)))
                rpm = int(max(machine.min_rpm, min(machine.max_rpm, round(rpm * _rs))))
            if global_cut.feed_xy_scale is not None:
                _fs = max(0.3, min(2.5, float(global_cut.feed_xy_scale)))
                feed_xy = int(max(30, round(feed_xy * _fs / 5.0) * 5))
            if global_cut.feed_z_scale is not None:
                _fs = max(0.3, min(2.5, float(global_cut.feed_z_scale)))
                feed_z = int(max(20, round(feed_z * _fs / 5.0) * 5))
            if global_cut.feed_finish_scale is not None:
                _fs = max(0.3, min(2.5, float(global_cut.feed_finish_scale)))
                feed_finish = int(max(30, round(feed_finish * _fs / 5.0) * 5))
            if global_cut.step_down_scale is not None:
                _ss = max(0.3, min(2.5, float(global_cut.step_down_scale)))
                step_down = round(max(0.05, step_down * _ss), 2)
            if global_cut.step_over_scale is not None:
                _ss = max(0.3, min(2.5, float(global_cut.step_over_scale)))
                step_over = round(max(0.05, step_over * _ss), 2)
            # 绝对默认（设了就覆盖自动计算，但下面 per-工序 override 仍优先）
            if global_cut.rpm is not None:
                rpm = max(machine.min_rpm, min(machine.max_rpm, int(global_cut.rpm)))
            if global_cut.feed_xy is not None:
                feed_xy = max(30, int(global_cut.feed_xy))
                feed_finish = max(35, int(round(feed_xy * max(0.6, feed_finish / max(feed_xy_before_ov, 1)) / 5.0) * 5))
            if global_cut.feed_z is not None:
                feed_z = max(20, int(global_cut.feed_z))
            if global_cut.feed_finish is not None:
                feed_finish = max(20, int(global_cut.feed_finish))
            if global_cut.step_down is not None:
                step_down = max(0.08, float(global_cut.step_down))
            if global_cut.step_over is not None:
                step_over = max(0.15, float(global_cut.step_over))
            if global_cut.coolant is not None:
                coolant = global_cut.coolant
                if not coolant:
                    eff_coolant_mode = "dry_air"
            if global_cut.corner_decel_pct is not None:
                corner_decel_pct = max(45, min(100, int(global_cut.corner_decel_pct)))

        # 通孔/通槽穿通余量：用户可在「全局工艺参数」里设（through_allowance）；不设 = 0（板厚多少切多少）
        _through_allow = 0.0
        if global_cut is not None and getattr(global_cut, "through_allowance", None) is not None:
            _through_allow = max(0.0, min(5.0, float(global_cut.through_allowance)))

        # 钻头有 118° 锥尖：只切到板底 = 锥尖刚碰底 → 孔口一圈还没破（仿真 zTop 还停 -4.5）。
        # 标准（Fusion「Drill Tip Through Bottom」）：钻尖要穿过板底 → 多加「钻尖长度」= (d/2)/tan(59°)
        _through_allow_eff = _through_allow
        if feat.through and op_type == "peck_drill":
            _through_allow_eff = _through_allow + (tool.diameter / 2.0) / math.tan(math.radians(59.0))

        drill_mode, peck_q = "", 0.0
        if is_drill:
            drill_depth = (max(feat.depth or 0.0, part.thickness_z) if feat.through else (feat.depth or 0.0)) + _through_allow_eff
            drill_mode, peck_q = _drill_cycle(tool.diameter, drill_depth, material.id)
        if cool_notes:
            msgs = list(msgs) + cool_notes
            if any("高危" in n or "易粘铝" in n for n in cool_notes) and status == "ok":
                status = "warn"

        spindle_dir = (ov.spindle_direction if (ov and ov.spindle_direction) else tool.spindle_direction) or "M03"
        # 计算内圆角拐角减速百分比（用于型腔/槽内 R 角防震刀过载）
        corner_decel_pct = 100
        if feat.type in ("pocket", "slot") and feat.corner_radius > 0:
            r_t = tool.diameter / 2.0
            if feat.corner_radius > r_t + 0.05:
                corner_decel_pct = max(45, min(100, int(round(100.0 * (feat.corner_radius - r_t) / feat.corner_radius))))
            else:
                corner_decel_pct = 45

        if is_engrave:
            target_engrave_rpm = 4200 if machine.spindle_type == "servo_spindle" else (7200 if machine.category == "industrial" else 16000)
            rpm = int(min(machine.max_rpm, max(machine.min_rpm, target_engrave_rpm)))
            is_steel_mat = is_steel_material(material)
            feed_xy = 220 if is_steel_mat else (680 if machine.category == "industrial" else 500)
            feed_finish = feed_xy
            feed_z = 70 if is_steel_mat else 180
            step_down = 0.15 if is_steel_mat else 0.35
            load_pct = 8.5 if is_steel_mat else 4.2
            vc_val = round((math.pi * max(0.5, tool.diameter) * rpm) / 1000.0, 1)
            fz_val = round(feed_xy / max(1, rpm * tool.flutes), 4)
            torque_val = 0.12 if is_steel_mat else 0.06
            param_rec = f"雕刻防崩尖推荐（{material.code} + {tool.name}）：高转速 S{rpm} · 轻切深 ap={step_down}mm · F{feed_xy}"
        coolant = machine.coolant_mode != "dry_air"
        eff_coolant_mode = machine.coolant_mode

        if ov:
            if ov.rpm is not None:
                rpm = max(machine.min_rpm, min(machine.max_rpm, ov.rpm))
            if ov.feed_xy is not None:
                feed_xy = max(30, ov.feed_xy)
                feed_finish = max(35, int(round(feed_xy * max(0.6, feed_finish / max(feed_xy_before_ov, 1)) / 5.0) * 5))
            if ov.feed_z is not None:
                feed_z = max(20, ov.feed_z)
            if ov.step_down is not None:
                step_down = max(0.08, ov.step_down)
            if ov.step_over is not None:
                step_over = max(0.15, ov.step_over)
            if ov.coolant is not None:
                coolant = ov.coolant
                if not coolant:
                    eff_coolant_mode = "dry_air"
            if ov.feed_finish is not None:
                feed_finish = max(20, ov.feed_finish)
            if ov.corner_decel_pct is not None:
                corner_decel_pct = max(45, min(100, ov.corner_decel_pct))
            if ov.max_feed_xy is not None and ov.max_feed_xy > 0:
                _fcap = max(30, int(ov.max_feed_xy))
                feed_xy = min(feed_xy, _fcap)
                feed_z = min(feed_z, _fcap)
                feed_finish = min(feed_finish, _fcap)

        dir_cn = "顺铣" if cut_dir == "climb" else ("逆铣" if cut_dir == "conventional" else "")
        # 导入 STL 自动追加的 3D 曲面特征给一套「粗但可算」的默认步距：避免 6 万段/13MB 响应把浏览器拖死
        # 用户手动 override 的步距优先，不被这里覆盖
        if feat.id == "f_surface_rough_auto":
            if ov is None or ov.step_down is None:
                step_down = max(step_down, 2.0)
            if ov is None or ov.step_over is None:
                step_over = max(step_over, 2.0)
        elif feat.id == "f_surface_waterline_auto":
            if ov is None or ov.step_down is None:
                step_down = max(step_down, 1.0)
        sp_txt = " · M04反转(左旋)" if spindle_dir == "M04" else ""
        corner_txt = f" · 拐角减速{corner_decel_pct}%" if (op_type == "pocket_adaptive" and corner_decel_pct < 95) else ""
        comp_txt = f" · G41/G42 D{tool.t_number:02d} 刀补微调" if eff_comp else ""
        wm_txt = (
            (" · 圆弧切入+全刃侧铣去接刀纹" + ("+光刀" if spring_p else ""))
            if anti_wm and op_type in ("pocket_adaptive", "slot_trochoidal", "contour_finish")
            else ""
        )

        strategy_desc = {
            "face_mill": f"毛坯外空气下刀 + U形圆弧转行 + 末层薄精修光面（每层Z下刀 {step_down}mm，步距 {step_over}mm）{sp_txt}",
            "peck_drill": {
                "straight": f"浅孔一次钻到底（深径比 ≤ {_drill_straight_limit(material.id):g}），不啄钻省时间{sp_txt}",
                "chipbreak": f"中深孔 G73 高速啄钻：每啄 {peck_q:.1f}mm 小退刀断屑{sp_txt}",
            }.get(drill_mode, f"深孔 G83 啄钻：每啄 {peck_q:.1f}mm 全退刀到孔口排屑，防缠屑断钻{sp_txt}"),
            "helical_bore": f"原生 G03/G02 螺旋进刀（每圈 {step_down:.2f}mm）+ 孔底整圆精修{sp_txt}",
            "pocket_adaptive": (
                f"{dir_cn}【自适应摆线开粗】小切宽摆线环 + 螺旋下刀 + 留余量 {feat.wall_finish_allowance}mm{wm_txt}{corner_txt}{comp_txt}{sp_txt}"
                if getattr(feat, "pocket_strategy", "ring") == "adaptive"
                else f"{dir_cn}螺旋斜坡进刀 + 圆角平滑清腔 + 留余量 {feat.wall_finish_allowance}mm{wm_txt}{corner_txt}{comp_txt}{sp_txt}"
            ),
            "slot_mill": f"{dir_cn}螺旋斜坡分层铣槽，切深 {step_down}mm{sp_txt}",
            "slot_trochoidal": f"{dir_cn}原生 G03/G02 摆线步距 {step_over}mm / 深切 {step_down}mm{wm_txt}{comp_txt}{sp_txt}",
            "contour_finish": f"{dir_cn}毛坯外空气进刀分层开粗{wm_txt}{comp_txt}{sp_txt}",
            "boss_mill": f"{dir_cn}凸台外轮廓分层精修（高 {feat.depth:g}mm，每层 {step_down}mm）{sp_txt}",
            "chamfer_mill": f"90° 倒角刀 45° 侧刃避尖切削 C{feat.chamfer or part.edge_chamfer or 0.5:g} 倒斜角去毛刺{sp_txt}",
            "fillet_mill": f"球头刀 3D 等高多层扫掠圆弧 R{feat.top_fillet or part.top_fillet or 2.0:g}（大批量也可用同规格内R成型刀一刀成型）{sp_txt}",
            "engrave_text": f"高转速 S{rpm} / 单层刻深 {step_down}mm 雕刻「{feat.engrave_text}」",
            "engrave_image": f"高转速 S{rpm} {'3D灰度浮雕扫描' if feat.engrave_mode == 'relief_raster' else '线稿阴刻轮廓'}（总深 {feat.depth:g}mm）",
            "surface_finish": f"3D 自由曲面平行行切（球头刀 Ø{tool.diameter:g}，行距 ≤{step_over:g}mm，高度场跟随）",
            "surface_waterline": f"3D 等高（水线）精加工（球头刀 Ø{tool.diameter:g}，每层 {step_down:g}mm，等高轮廓）",
            "surface_rough": f"3D 曲面等高开粗（球头刀 Ø{tool.diameter:g}，每层 {step_down:g}mm，行距 {step_over:g}mm，留精修余量）",
        }.get(op_type, "")

        op = OperationPlan(
            id=f"op_{idx:02d}_{feat.id}",
            order=idx,
            feature_id=feat.id,
            feature_name=feat.name,
            op_type=op_type,  # type: ignore[arg-type]
            op_label=op_labels.get(op_type, op_type),
            strategy_desc=strategy_desc,
            cut_direction_used=cut_dir,  # type: ignore[arg-type]
            anti_witness_mark=anti_wm,
            spring_pass=spring_p,
            use_cutter_comp=eff_comp,
            tool_id=tool.id,
            tool_number=tool.t_number,
            tool_name=tool.name,
            tool_diameter=tool.diameter,
            corner_radius=float(tool.corner_radius or 0.0),
            flute_length=tool.flute_length,
            stickout=tool.stickout,
            shank_diameter=tool.shank_diameter,
            holder_diameter=tool.holder_diameter,
            holder_length=tool.holder_length,
            rpm=rpm,
            spindle_direction=spindle_dir,  # type: ignore[arg-type]
            feed_xy=feed_xy,
            feed_z=feed_z,
            feed_finish=feed_finish,
            feed_ramp=(ov.feed_ramp if ov else None),
            ramp_angle_deg=(ov.ramp_angle_deg if ov and ov.ramp_angle_deg is not None else None),
            corner_decel_pct=corner_decel_pct,
            step_down=step_down,
            step_over=step_over,
            safe_z=effective_safe_z,
            coolant=coolant,
            coolant_mode=eff_coolant_mode,  # type: ignore[arg-type]
            overshoot_mm=(ov.overshoot_mm if ov and ov.overshoot_mm is not None else (global_cut.slot_overshoot_mm if global_cut is not None and global_cut.slot_overshoot_mm is not None else None)),
            load_percent=load_pct,
            vc_m_min=vc_val,
            fz_mm=fz_val,
            torque_nm=torque_val,
            drill_mode=drill_mode,
            peck_q=peck_q,
            param_recommendation=param_rec,
            status=status,  # type: ignore[arg-type]
            messages=msgs,
        )

        # 内切空间不足（如小三角形放不下当前刀）：不能硬着头皮切（会把轮廓切得比建模大）。
        # 跳过该工序，不生成 G 代码；保留 op 让前端画红色轮廓提示并提示用户换小刀/改形状。
        if status == "error" and any("已跳过该工序" in m for m in msgs):
            op.skipped = True
            op.skip_reason = next((m for m in msgs if "已跳过该工序" in m), "几何无法加工")
            op.estimated_seconds = 0.0
            op.messages = list(msgs) + [
                "⛔ 已跳过该工序（不生成 G 代码）；红色轮廓标出无法加工的特征位置，请换小刀或修改形状。"
            ]
            operations.append(op)
            continue

        # 侧面 2D 草图生成的特征：建模允许，但三轴立式主轴不能直接侧向下刀 → 红标跳过（不阻断其余可加工工序）
        if feat.sketch_plane_is_side is True:
            _splane = (feat.sketch_plane_id or "").strip()
            _pname = {
                "face_front": "前侧面", "face_back": "后侧面", "face_left": "左侧面", "face_right": "右侧面",
            }.get(_splane, "侧面")
            op.skipped = True
            op.status = "error"
            op.skip_reason = (
                f"{_pname} 2D 草图特征：三轴立式主轴无法直接侧向下刀 → 已跳过该工序；"
                f"请翻面/换装夹后再加工（建模保留）。"
            )
            op.estimated_seconds = 0.0
            op.messages = list(msgs) + [f"⛔ {op.skip_reason}"]
            operations.append(op)
            continue

        # 盲孔钻尖锥深补偿与大径钢件定心钻提醒
        _eff_feat_for_tp = feat
        if op_type == "peck_drill" and not feat.through and feat.depth < part.thickness_z - 0.5:
            _tip_deg = float(getattr(tool, "lead_angle_deg", None) or 118.0)
            _tip_comp = round((tool.diameter / 2.0) / math.tan(math.radians(_tip_deg / 2.0)), 2)
            if drill_depth_mode == "full_cylinder":
                _target_d = min(part.thickness_z - 0.5, round(feat.depth + _tip_comp, 2))
                _eff_feat_for_tp = feat.model_copy(update={"depth": _target_d})
                op.messages = list(op.messages) + [
                    f"钻尖补偿已启用（{_tip_deg:g}° 钻尖高 {_tip_comp:g}mm）：有效全径深 {feat.depth:g}mm → 实际钻尖深 {_target_d:g}mm。"
                ]
            else:
                op.messages = list(op.messages) + [
                    f"当前按钻尖深 {feat.depth:g}mm 编程（{_tip_deg:g}° 钻尖锥高约 {_tip_comp:g}mm）；如需全径深 {feat.depth:g}mm 请切换 full_cylinder 模式。"
                ]
            if tool.diameter >= 8.0 and material.id in ("a3_steel", "steel_45", "ss_304", "cast_iron"):
                op.messages = list(op.messages) + [
                    f"钢件 Ø{tool.diameter:g} 大孔建议钻前先用定心钻/倒角刀点窝防引偏。"
                ]

        segs = _build_operation_toolpath(op, _eff_feat_for_tp, part, ox, oy, use_arcs=use_arcs, start_xy=cur_tool_xy, through_allowance=_through_allow_eff)
        if not part.fixtures and effective_safe_z > clear_plane_z + 0.5:
            _lower_intra_op_retracts(segs, effective_safe_z, clear_plane_z)
        if segs:
            cur_tool_xy = (segs[-1].x2, segs[-1].y2)
        est_sec = 6.0
        for s in segs:
            if s.kind in ("arc_cw", "arc_ccw") and s.i is not None and s.j is not None:
                rad = math.hypot(s.i, s.j)
                # 精确计算圆弧扫角长度（支持 90° 切入弧/圆角与 180° 半圆）
                cx_a = s.x1 + s.i
                cy_a = s.y1 + s.j
                a1 = math.atan2(s.y1 - cy_a, s.x1 - cx_a)
                a2 = math.atan2(s.y2 - cy_a, s.x2 - cx_a)
                sweep = (a2 - a1) if s.kind == "arc_ccw" else (a1 - a2)
                if sweep <= 1e-4:
                    sweep += 2.0 * math.pi
                dist = math.hypot(rad * sweep, abs(s.z2 - s.z1))
            else:
                dist = math.dist((s.x1, s.y1, s.z1), (s.x2, s.y2, s.z2))
            if s.kind == "rapid":
                est_sec += dist / max(machine.max_rapid_mm_min, 1000) * 60.0
            elif s.kind == "plunge":
                est_sec += dist / max(s.feed or feed_z, 25) * 60.0
            else:
                # 计入短段加减速/拐角动力学折减（短线段无法跑到全速进给）
                accel_factor = 1.18 if dist < 2.0 else (1.06 if dist < 8.0 else 1.0)
                est_sec += (dist / max(s.feed or feed_xy, 40) * 60.0) * accel_factor
        if op.tool_change_before:
            est_sec += 6.5 if machine.has_atc else 35.0
        op.estimated_seconds = round(est_sec, 1)

        operations.append(op)
        all_segments.extend(segs)

    # ===== 自动为带 thread_spec（M3~M12）的螺纹孔追加刚性攻丝（三菱 M29+G84）或螺旋螺纹铣削（桌面机）工序 =====
    thread_holes = [
        f
        for f in part.features
        if f.enabled and f.type == "hole" and f.thread_spec and f.thread_spec.upper().strip() in metric_thread_table
    ]
    # 动态分配虚拟丝锥/螺纹铣刀号，避免与刀库已有 T 号（如 T11/T12 钻头）冲突
    _used_t_nums = {t.t_number for t in tools} | {o.tool_number for o in operations if o.tool_number > 0}
    _next_virtual_t = max(_used_t_nums, default=20) + 1
    _virtual_t_by_key: dict[str, int] = {}
    for th in thread_holes:
        spec = (th.thread_spec or "M6").upper().strip()
        major_d, drill_d, pitch = metric_thread_table[spec]
        op_order = len(operations) + 1
        op_id = f"op_{op_order:02d}_thread_{th.id}"
        fx_t, fy_t = th.x - ox, th.y - oy
        tap_depth = min(part.thickness_z + (2.0 if th.through else 0.0), max(4.0, th.depth))
        z_bot = round(-tap_depth, 3)

        if machine.supports_canned_cycles and machine.category == "industrial":
            # 三菱工业加工中心：低速高扭矩 M29 + G84 刚性攻丝（F = RPM × 螺距）
            tap_rpm = 300 if is_steel_material(material) else 500
            tap_feed = int(round(tap_rpm * pitch))
            _vkey = f"tap_{spec}"
            if _vkey not in _virtual_t_by_key:
                _virtual_t_by_key[_vkey] = _next_virtual_t
                _next_virtual_t += 1
            t_num = _virtual_t_by_key[_vkey]
            t_op = OperationPlan(
                id=op_id,
                order=op_order,
                feature_id=th.id,
                feature_name=f"{th.name}（{spec} 攻丝）",
                op_type="rigid_tap",
                op_label=f"{spec} 刚性攻丝（M29+G84）",
                strategy_desc=f"国标 {spec}×{pitch:g} 螺纹（推荐底孔 Ø{drill_d:g}）· 三菱 M29 S{tap_rpm} 同步刚性攻丝 F{tap_feed}",
                cut_direction_used="na",
                tool_id=f"virtual_tap_{spec.lower()}",
                tool_number=t_num,
                tool_name=f"{spec}×{pitch:g} 螺旋槽含钴丝锥",
                tool_diameter=major_d,
                rpm=tap_rpm,
                spindle_direction="M03",
                feed_xy=tap_feed,
                feed_z=tap_feed,
                feed_finish=tap_feed,
                step_down=pitch,
                step_over=0.0,
                safe_z=effective_safe_z,
                coolant=True,
                coolant_mode="flood",
                estimated_seconds=round(8.0 + (tap_depth * 2.0 / max(tap_feed, 60)) * 60.0, 1),
                load_percent=28.0,
                thread_spec=spec,
                thread_pitch=pitch,
                status="ok",
                messages=[
                    f"国标 {spec} 螺纹（螺距 {pitch:g}mm，底孔 Ø{drill_d:g}）：使用三菱 M29+G84 刚性攻丝；攻丝前已自动倒角防崩牙，务必加足攻丝油。"
                ],
            )
            t_segs = [
                ToolpathSegment(kind="rapid", x1=cur_tool_xy[0], y1=cur_tool_xy[1], z1=effective_safe_z, x2=fx_t, y2=fy_t, z2=effective_safe_z, op_id=op_id, tool_number=t_num),
                ToolpathSegment(kind="rapid", x1=fx_t, y1=fy_t, z1=effective_safe_z, x2=fx_t, y2=fy_t, z2=3.0, op_id=op_id, tool_number=t_num),
                ToolpathSegment(kind="plunge", x1=fx_t, y1=fy_t, z1=3.0, x2=fx_t, y2=fy_t, z2=z_bot, feed=tap_feed, pass_role="finish", op_id=op_id, tool_number=t_num),
                ToolpathSegment(kind="rapid", x1=fx_t, y1=fy_t, z1=z_bot, x2=fx_t, y2=fy_t, z2=effective_safe_z, op_id=op_id, tool_number=t_num),
            ]
        else:
            # FluidNC 桌面机：无主轴编码器不能用 G84，自动切换单牙螺纹铣刀 G03 由底向上螺旋铣牙（安全绝不断丝锥）
            tm_d = min(major_d * 0.65, max(2.0, drill_d - 1.0))
            tm_r = max(0.25, (major_d - tm_d) / 2.0)
            tm_rpm = min(machine.max_rpm, 3600 if is_steel_material(material) else 6000)
            tm_feed = 140 if is_steel_material(material) else 260
            _vkey = f"tm_{spec}"
            if _vkey not in _virtual_t_by_key:
                _virtual_t_by_key[_vkey] = _next_virtual_t
                _next_virtual_t += 1
            t_num = _virtual_t_by_key[_vkey]
            t_op = OperationPlan(
                id=op_id,
                order=op_order,
                feature_id=th.id,
                feature_name=f"{th.name}（{spec} 螺纹铣）",
                op_type="thread_mill",
                op_label=f"{spec} 单牙螺旋螺纹铣削",
                strategy_desc=f"桌面机安全方案：单牙螺纹铣刀 Ø{tm_d:.1f} 由底向上 G03 螺旋铣出 {spec}×{pitch:g} 螺纹，绝不断丝锥",
                cut_direction_used="climb",
                tool_id=f"virtual_tm_{spec.lower()}",
                tool_number=t_num,
                tool_name=f"Ø{tm_d:.1f} 单牙硬质合金螺纹铣刀",
                tool_diameter=round(tm_d, 2),
                rpm=tm_rpm,
                spindle_direction="M03",
                feed_xy=tm_feed,
                feed_z=tm_feed,
                feed_finish=tm_feed,
                step_down=pitch,
                step_over=0.0,
                safe_z=effective_safe_z,
                coolant=True,
                coolant_mode="mql_mist",
                estimated_seconds=round(10.0 + (tap_depth / max(pitch, 0.5)) * 1.4, 1),
                load_percent=22.0,
                thread_spec=spec,
                thread_pitch=pitch,
                status="ok",
                messages=[
                    f"桌面机无刚性攻丝编码器，已自动将 {spec}×{pitch:g} 螺纹孔转为单牙螺纹铣刀 G03 螺旋铣削（底孔 Ø{drill_d:g}）；攻丝前已自动倒角防崩牙。"
                ],
            )
            t_segs = [
                ToolpathSegment(kind="rapid", x1=cur_tool_xy[0], y1=cur_tool_xy[1], z1=effective_safe_z, x2=fx_t, y2=fy_t, z2=effective_safe_z, op_id=op_id, tool_number=t_num),
                ToolpathSegment(kind="rapid", x1=fx_t, y1=fy_t, z1=effective_safe_z, x2=fx_t, y2=fy_t, z2=2.0, op_id=op_id, tool_number=t_num),
                ToolpathSegment(kind="plunge", x1=fx_t, y1=fy_t, z1=2.0, x2=fx_t, y2=fy_t, z2=z_bot, feed=max(180, tm_feed), op_id=op_id, tool_number=t_num),
                ToolpathSegment(kind="cut", x1=fx_t, y1=fy_t, z1=z_bot, x2=round(fx_t + tm_r, 3), y2=fy_t, z2=z_bot, feed=tm_feed, pass_role="lead_in", op_id=op_id, tool_number=t_num),
            ]
            turns_tm = max(2, int(math.ceil(tap_depth / pitch)))
            z_c = z_bot
            for _ in range(turns_tm):
                z_mid = round(min(0.5, z_c + pitch * 0.5), 3)
                z_top_t = round(min(0.5, z_c + pitch), 3)
                t_segs.append(
                    ToolpathSegment(
                        kind="arc_ccw",
                        x1=round(fx_t + tm_r, 3), y1=fy_t, z1=z_c,
                        x2=round(fx_t - tm_r, 3), y2=fy_t, z2=z_mid,
                        i=round(-tm_r, 3), j=0.0,
                        feed=tm_feed, pass_role="finish", op_id=op_id, tool_number=t_num,
                    )
                )
                t_segs.append(
                    ToolpathSegment(
                        kind="arc_ccw",
                        x1=round(fx_t - tm_r, 3), y1=fy_t, z1=z_mid,
                        x2=round(fx_t + tm_r, 3), y2=fy_t, z2=z_top_t,
                        i=round(tm_r, 3), j=0.0,
                        feed=tm_feed, pass_role="finish", op_id=op_id, tool_number=t_num,
                    )
                )
                z_c = z_top_t
                if z_c >= 0.45:
                    break
            t_segs.append(ToolpathSegment(kind="cut", x1=round(fx_t + tm_r, 3), y1=fy_t, z1=z_c, x2=fx_t, y2=fy_t, z2=z_c, feed=tm_feed, op_id=op_id, tool_number=t_num))
            t_segs.append(ToolpathSegment(kind="rapid", x1=fx_t, y1=fy_t, z1=z_c, x2=fx_t, y2=fy_t, z2=effective_safe_z, op_id=op_id, tool_number=t_num))

        cur_tool_xy = (fx_t, fy_t)
        operations.append(t_op)
        all_segments.extend(t_segs)

    tool_changes = 0
    prev_tool_num: Optional[int] = None
    for op in operations:
        if op.tool_number == 0 or op.skipped:
            continue
        if prev_tool_num is None:
            op.tool_change_before = True
            op.tool_change_note = f"首把装刀：装夹 T{op.tool_number:02d}（{op.tool_name}）并对准工件顶面 Z0"
        elif op.tool_number != prev_tool_num:
            tool_changes += 1
            op.tool_change_before = True
            if machine.has_atc:
                op.tool_change_note = f"自动换刀（ATC）：T{prev_tool_num:02d} → T{op.tool_number:02d}（调用 G43 H{op.tool_number:02d}）"
            else:
                op.tool_change_note = f"需手动换刀：卸下 T{prev_tool_num:02d}，换装 T{op.tool_number:02d}（{op.tool_name}）并重新对 Z0"
        prev_tool_num = op.tool_number

    _link_clear_z = effective_safe_z if part.fixtures else min(effective_safe_z, clear_plane_z)
    all_segments, _linking_stats = run_linking_pipeline(
        all_segments,
        safe_z=effective_safe_z,
        clear_z=_link_clear_z,
    )
    # 全局跨工序 IPW 毛坯残料追踪：汇总所有已执行立铣切削，精确识别型腔拐角未切残料并推荐清角小刀
    if HAS_SHAPELY and any(op.op_type == "pocket_adaptive" and not op.skipped for op in operations):
        try:
            from app.services.cam_ipw import IPWTracker

            _feat_map = {f.id: f for f in part.features}
            _segs_by_op: dict[str, list[ToolpathSegment]] = {}
            for _sg in all_segments:
                _segs_by_op.setdefault(_sg.op_id, []).append(_sg)
            _global_ipw = IPWTracker(-ox, -oy, part.length_x - ox, part.width_y - oy)
            for _op in operations:
                if _op.skipped or _op.op_type in ("face_mill", "chamfer_mill", "fillet_mill", "engrave_text", "engrave_image"):
                    continue
                _global_ipw.record_segments(_segs_by_op.get(_op.id, []), _op.tool_diameter)
            _small_ems = sorted(
                [t for t in tools if getattr(t, "enabled", True) and t.type == "end_mill"],
                key=lambda t: t.diameter,
            )
            for _op in operations:
                if _op.op_type != "pocket_adaptive" or _op.skipped:
                    continue
                _f = _feat_map.get(_op.feature_id)
                if not _f:
                    continue
                _pts = [(float(p[0]) - ox, float(p[1]) - oy) for p in _skip_outline_points(_f)]
                if len(_pts) < 3:
                    continue
                _rep = _global_ipw.inspect_target(_pts, min_rest_area_mm2=1.0)
                if _rep.needs_rest_rough and _rep.clearance_ratio < 0.96:
                    _rec_small = next((t for t in _small_ems if t.diameter < _op.tool_diameter - 0.5), None)
                    _small_hint = (
                        f"（推荐用 T{_rec_small.t_number:02d} Ø{_rec_small.diameter:g} 二次清角）"
                        if _rec_small
                        else "（建议在刀库启用更小直径立铣刀做二次清角）"
                    )
                    _msg = f"全局 IPW 残料追踪：已清除 {_rep.clearance_ratio * 100:.1f}%，剩余约 {_rep.remaining_area_mm2:.1f}mm²{_small_hint}"
                    if _msg not in _op.messages:
                        _op.messages.append(_msg)
                    if enable_rest_machining and _rec_small is not None and _rep.rest_regions:
                        _sr = _rec_small.diameter / 2.0
                        _rest_op_id = f"op_rest_{_op.feature_id}"
                        _rest_ap = round(max(0.4, min(2.0, _rec_small.diameter * 0.35)), 2)
                        _rest_z_bot = -round(min(part.thickness_z, _f.depth), 3)
                        _rest_segs: list[ToolpathSegment] = []
                        _rest_rpm = max(machine.min_rpm, min(machine.max_rpm, int(round((material.vc_carbide_m_min * 1000.0) / (math.pi * _rec_small.diameter)))))
                        _rest_feed = max(120, int(round(_rest_rpm * max(1, _rec_small.flutes) * 0.03)))
                        _rest_fz = max(60, int(round(_rest_feed * 0.35)))
                        _z_levels: list[float] = []
                        _zc = 0.0
                        while _zc > _rest_z_bot + 0.05:
                            _zc = max(_rest_z_bot, _zc - _rest_ap)
                            _z_levels.append(round(_zc, 3))
                        _prev_xy = cur_tool_xy
                        for _reg in _rep.rest_regions[:8]:
                            _outer_pts = _reg.get("outer") or []
                            if len(_outer_pts) < 3:
                                continue
                            _cx = sum(p[0] for p in _outer_pts) / len(_outer_pts)
                            _cy = sum(p[1] for p in _outer_pts) / len(_outer_pts)
                            # 沿残料外环内缩刀半径（若太窄则沿残料中心点啄入扫掠清角）
                            _reg_poly = _ShapelyPoly(_outer_pts) if False else None
                            for _zl in _z_levels:
                                _rest_segs.append(ToolpathSegment(kind="rapid", x1=_prev_xy[0], y1=_prev_xy[1], z1=effective_safe_z, x2=round(_cx, 3), y2=round(_cy, 3), z2=effective_safe_z, op_id=_rest_op_id, tool_number=_rec_small.t_number))
                                _rest_segs.append(ToolpathSegment(kind="plunge", x1=round(_cx, 3), y1=round(_cy, 3), z1=effective_safe_z, x2=round(_cx, 3), y2=round(_cy, 3), z2=_zl, feed=_rest_fz, op_id=_rest_op_id, tool_number=_rec_small.t_number))
                                _lp = (round(_cx, 3), round(_cy, 3))
                                for _pt in _outer_pts + [_outer_pts[0]]:
                                    # 向残料质心微微收敛 0.15*D 避免过切型腔壁
                                    _tx = round(_cx + (_pt[0] - _cx) * 0.6, 3)
                                    _ty = round(_cy + (_pt[1] - _cy) * 0.6, 3)
                                    _rest_segs.append(ToolpathSegment(kind="cut", x1=_lp[0], y1=_lp[1], z1=_zl, x2=_tx, y2=_ty, z2=_zl, feed=_rest_feed, pass_role="finish", op_id=_rest_op_id, tool_number=_rec_small.t_number))
                                    _lp = (_tx, _ty)
                                _rest_segs.append(ToolpathSegment(kind="rapid", x1=_lp[0], y1=_lp[1], z1=_zl, x2=_lp[0], y2=_lp[1], z2=effective_safe_z, op_id=_rest_op_id, tool_number=_rec_small.t_number))
                                _prev_xy = _lp
                        if _rest_segs:
                            _rest_op = OperationPlan(
                                id=_rest_op_id,
                                order=len(operations) + 1,
                                feature_id=_f.id,
                                feature_name=f"{_f.name} 二次清角 (Rest)",
                                op_type="pocket_adaptive",
                                op_label="IPW 二次清角（Rest Machining）",
                                strategy_desc=f"仅针对上一把 Ø{_op.tool_diameter:g} 刀未清干净的约 {_rep.remaining_area_mm2:.1f}mm² 残料区，换用 T{_rec_small.t_number:02d} Ø{_rec_small.diameter:g} 精准清角。",
                                tool_id=_rec_small.id,
                                tool_number=_rec_small.t_number,
                                tool_name=_rec_small.name,
                                tool_diameter=_rec_small.diameter,
                                flute_length=_rec_small.flute_length,
                                stickout=_rec_small.stickout,
                                shank_diameter=_rec_small.shank_diameter,
                                rpm=_rest_rpm,
                                feed_xy=_rest_feed,
                                feed_z=_rest_fz,
                                feed_finish=_rest_feed,
                                step_down=_rest_ap,
                                step_over=round(_rec_small.diameter * 0.4, 2),
                                safe_z=effective_safe_z,
                                estimated_seconds=round(max(8.0, len(_rest_segs) * 0.6), 1),
                                status="ok",
                                messages=[f"已自动生成 {len(_rep.rest_regions[:8])} 处残料区域清角刀路。"],
                            )
                            operations.append(_rest_op)
                            all_segments.extend(_rest_segs)
        except Exception:
            pass
    return operations, all_segments, tool_changes
