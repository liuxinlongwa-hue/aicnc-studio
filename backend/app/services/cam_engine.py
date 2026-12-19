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


def _calc_speeds_and_feeds(
    tool: ToolItem,
    material: MaterialPreset,
    machine: MachineProfile,
    is_drill: bool = False,
    is_trochoidal: bool = False,
    cut_aggressiveness: str = "conservative",
    max_depth: Optional[float] = None,
    feed_scale: float = 1.0,
) -> tuple[int, int, int, int, float, float, float, float, float, float, str, list[str]]:
    """
    专业 CNC 切削参数与进给智能推荐引擎：
    综合 8 种工件材料 × 刀具材质与涂层 × 悬伸长径比 L/D × 3 种冷却方式（水冷/雾冷MQL/干切吹气）×
    4 级机床刚性 × 3 类主轴扭矩特性（工业BT40 / 小型伺服恒扭矩 / 高速电主轴）× 径向切屑变薄补偿（RCTF）×
    3 档保守/标准/高效风格（默认保守首件，Z向吃刀更温和稳妥），
    输出最优粗加工/精加工转速与进给、ap/ae、扭矩负荷，并给出冷却与工艺匹配提醒。
    """
    d = max(tool.diameter, 0.5)
    is_steel = material.id in ("a3_steel", "steel_45", "ss_304")
    is_stainless = material.id == "ss_304"
    is_cast_iron = material.id == "cast_iron"
    is_aluminum = material.id in ("al_6061", "al_7075")
    is_wood = material.id in ("wood_hard", "wood_mdf")
    is_plastic = material.id in ("pom", "acrylic")
    is_soft_nonmetal = is_wood or is_plastic
    spindle_t = machine.spindle_type
    coolant_m = machine.coolant_mode
    extra_notes: list[str] = []

    # 切削风格系数：保守安全(默认)以车间实测 A3 钢稳健参数为基准，兼顾刀具寿命与效率
    if cut_aggressiveness == "conservative":
        style_ap = 0.65
        style_fz = 0.82
        style_vc = 0.88
        style_cn = "保守安全"
    elif cut_aggressiveness == "performance":
        style_ap = 1.12
        style_fz = 1.18
        style_vc = 1.06
        style_cn = "高效生产"
    else:
        style_ap = 0.88
        style_fz = 1.0
        style_vc = 1.0
        style_cn = "标准车间"

    # 1. 基准线速度 Vc（按刀具涂层、冷却方式与主轴特性精细校正）
    vc = (material.vc_drill_m_min if is_drill else material.vc_carbide_m_min) * style_vc
    coat = (tool.coating or "").lower()
    if is_steel or is_cast_iron:
        if any(k in coat for k in ("altin", "tialn", "tisin")):
            vc *= 1.0
        elif "tin" in coat:
            vc *= 0.88
        else:
            vc *= 0.68  # 无涂层切钢/不锈钢大幅降线速防烧刃
    elif is_aluminum:
        if "无涂层" in (tool.coating or "") or not coat or "dlc" in coat:
            vc *= 1.08

    # 冷却方式物理校正系数
    cool_ap_scale = 1.0
    if coolant_m == "flood":
        if is_cast_iron:
            extra_notes.append("灰铸铁建议切换为【干切/吹气】模式，避免水冷热冲击导致硬质合金微崩刃。")
        elif is_wood:
            extra_notes.append("木料严禁开启水冷切削液（会导致木材受潮膨胀糊屑），请切换为【干切/吸尘吹气】！")
    elif coolant_m == "mql_mist":
        if is_stainless:
            vc *= 0.76
            cool_ap_scale = 0.78
            extra_notes.append("304 不锈钢微量雾冷：已自动降线速与切深，请保证油雾持续直喷刃口防加工硬化。")
        elif is_steel:
            vc *= 0.85
            cool_ap_scale = 0.86
    else:  # dry_air 干切吹气
        if is_stainless:
            vc *= 0.62
            cool_ap_scale = 0.65
            extra_notes.append("高危提醒：304 不锈钢纯干切极易加工硬化烧刀，已大幅降速降切深，强烈建议开启水冷或微量油雾！")
        elif is_steel:
            vc *= 0.72
            cool_ap_scale = 0.74
            extra_notes.append("钢件干切模式：已下调线速与切深至 72%，请确保使用 AlTiN/TiSiN 涂层刀并持续吹气排屑。")
        elif is_aluminum:
            vc *= 0.80
            cool_ap_scale = 0.80
            extra_notes.append("铝合金纯干切易粘铝堵槽断刀，建议至少启用微量雾冷（酒精/切削油）并优先选 2~3 刃刀。")

    if spindle_t == "servo_spindle":
        vc *= 0.90 if is_steel else 0.92
    elif spindle_t == "high_speed_router":
        vc *= 0.92 if is_steel else 1.05

    if is_trochoidal:
        vc *= 1.15
    if tool.type == "face_mill":
        vc *= 1.3  # 面铣刀盘用涂层可转位刀片，线速度可明显高于整体立铣刀

    raw_rpm = (1000.0 * vc) / (math.pi * d)
    rpm = int(max(machine.min_rpm, min(machine.max_rpm, round(raw_rpm / 50.0) * 50)))
    vc_actual = round((math.pi * d * rpm) / 1000.0, 1)

    # 2. 轴向切深 ap 与径向切宽 ae（综合机床刚性系数、冷却与悬伸长径比 L/D）
    # 按本工序实际需要的悬伸计算长径比：浅加工时刀可以夹短一点，参数就能更积极
    eff_stick = tool.stickout
    if max_depth is not None and max_depth > 0 and not is_drill:
        eff_stick = min(tool.stickout, max(tool.flute_length, max_depth + 5.0))
        if eff_stick < tool.stickout - 1.0:
            extra_notes.append(f"刀具伸出夹头建议约 {eff_stick:g}mm（越短越刚），参数已按此悬伸提速。")
    ld_ratio = eff_stick / d
    overhang_factor = 1.0
    if ld_ratio > 5.0:
        overhang_factor = 0.62
    elif ld_ratio > 4.0:
        overhang_factor = 0.80

    rig = max(0.2, min(1.25, machine.rigidity_factor))
    ap_hard_max = tool.flute_length * 0.65 if is_soft_nonmetal else (2.8 if spindle_t == "industrial_bt" else (1.5 if spindle_t == "servo_spindle" else 1.2))
    if spindle_t == "industrial_bt" and rig >= 0.75:
        step_down = round(max(0.20, min(ap_hard_max, d * material.ap_ratio_industrial * min(1.1, rig) * overhang_factor * cool_ap_scale * style_ap)), 2)
        step_over = round(max(0.40, d * material.ae_ratio_industrial), 2)
    elif spindle_t == "servo_spindle":
        ap_k = (material.ap_ratio_desktop * (1.05 + rig * 0.45)) if is_steel else (material.ap_ratio_desktop * (1.15 + rig * 0.35))
        ae_k = (0.20 if is_stainless else 0.24) if is_steel else min(0.60, material.ae_ratio_desktop * 1.2)
        step_down = round(max(0.12, min(ap_hard_max, d * ap_k * overhang_factor * cool_ap_scale * style_ap)), 2)
        step_over = round(max(0.30, d * ae_k), 2)
    else:
        step_down = round(max(0.08, min(ap_hard_max, d * material.ap_ratio_desktop * max(0.75, min(1.25, rig * 2.8)) * overhang_factor * cool_ap_scale * style_ap)), 2)
        step_over = round(max(0.22, d * material.ae_ratio_desktop), 2)

    if is_trochoidal:
        ae_ratio = 0.14 if spindle_t == "industrial_bt" else (0.12 if spindle_t == "servo_spindle" else 0.09)
        if is_stainless:
            ae_ratio *= 0.85
        ap_ratio = 0.75 if spindle_t == "industrial_bt" else (0.38 if spindle_t == "servo_spindle" else 0.25)
        step_over = round(max(0.22, d * ae_ratio), 2)
        step_down = round(min(tool.flute_length * 0.55, max(0.20, d * ap_ratio * overhang_factor * cool_ap_scale * style_ap)), 2)

    if tool.type == "face_mill":
        # 飞面刀盘直径大（Ø50），Z向单层下刀必须保守：
        # 工业 BT 钢件保守 0.40~0.50mm，标准 ~0.75mm；铝件 0.80~1.4mm；304不锈钢再折减
        face_cap = (0.45 if cut_aggressiveness == "conservative" else (0.80 if cut_aggressiveness == "standard" else 1.1)) if is_steel else (0.90 if cut_aggressiveness == "conservative" else 1.6)
        if is_stainless:
            face_cap *= 0.75
        raw_face_ap = material.ap_ratio_industrial * 3.6 * cool_ap_scale * style_ap
        step_down = round(max(0.15, min(face_cap, raw_face_ap)), 2)
        step_over = round(d * 0.65, 2)

    # 3. 每齿进给 fz + 径向切屑变薄补偿（RCTF：窄切宽补足每齿进给，防不锈钢/A3钢蹭刃硬化）
    d_scale = min(1.35, max(0.42, d / 6.0))
    fz = material.fz_base_mm * d_scale * (0.78 if is_drill else (1.5 if tool.type == "face_mill" else 1.0)) * style_fz
    if spindle_t == "servo_spindle":
        fz *= 0.78 if is_steel else 0.88
    elif spindle_t == "high_speed_router":
        fz *= 0.62 if is_steel else 0.80
    if rig < 0.35:
        fz *= 0.88

    if not is_drill and step_over < d * 0.45:
        rctf = min(1.35, 1.0 / math.sqrt(max(0.08, step_over / (d * 0.5))))
        fz *= rctf
    fz *= overhang_factor
    # 304 不锈钢禁止 fz 低于 0.014mm/z（防摩擦硬化）
    min_fz = 0.014 if is_stainless else 0.008
    fz = round(max(min_fz, fz), 4)

    feed_xy = int(max(45, round((rpm * tool.flutes * fz) / 10.0) * 10))
    # 钻头：按每转进给 fn（mm/r）直接定进给，按材料/刚性/风格修正
    if is_drill:
        fn = min(0.25, max(0.04, 0.012 * d + 0.02))
        if is_soft_nonmetal:
            fn *= 1.8
        elif is_aluminum:
            fn *= 1.5
        elif is_stainless:
            fn *= 0.6
        if spindle_t == "servo_spindle":
            fn *= 0.75
        elif spindle_t == "high_speed_router":
            fn *= 0.55
        fn *= {"conservative": 0.85, "standard": 1.0}.get(cut_aggressiveness, 1.15)
        fz = round(fn / max(1, tool.flutes), 4)
        feed_xy = int(max(30, round(rpm * fn / 5.0) * 5))
    feed_z = int(max(25, round(feed_xy * (1.0 if is_drill else (0.24 if cut_aggressiveness == "conservative" else 0.28)) / 5.0) * 5))
    # 精加工进给比例：刀越长/机床越软/不锈钢越低，轻切量下刚性足够时接近粗加工进给，不白白拖慢
    fin_ratio = 0.9
    if rig < 0.5:
        fin_ratio -= 0.05
    if ld_ratio > 5.0:
        fin_ratio -= 0.20
    elif ld_ratio > 4.0:
        fin_ratio -= 0.12
    if is_stainless:
        fin_ratio = min(fin_ratio, 0.80)
    fin_ratio = max(0.60, fin_ratio)
    feed_finish = int(max(40, round(feed_xy * fin_ratio / 5.0) * 5))

    # 4. 真实主轴功率 + 转速扭矩曲线双校验
    mrr_cm3_min = (step_down * step_over * feed_xy) / 1000.0
    power_kw = (mrr_cm3_min * material.specific_cutting_force_kc) / 60000.0
    torque_nm = round((9550.0 * power_kw) / max(100, rpm), 2)

    if spindle_t == "servo_spindle":
        rated_rpm = 3000.0
        rated_torque = (9550.0 * machine.spindle_kw) / rated_rpm
        avail_torque = rated_torque if rpm <= rated_rpm else (9550.0 * machine.spindle_kw) / rpm
        avail_kw = min(machine.spindle_kw, (avail_torque * rpm) / 9550.0) * 0.80
    elif spindle_t == "high_speed_router":
        eff_ratio = min(1.0, (rpm / 12000.0) ** 1.35) * 0.55
        avail_kw = max(0.12, machine.spindle_kw * eff_ratio)
        avail_torque = (9550.0 * avail_kw) / max(500, rpm)
    else:
        rated_rpm = 1500.0
        rated_torque = (9550.0 * machine.spindle_kw) / rated_rpm
        avail_torque = (rated_torque if rpm <= rated_rpm else (9550.0 * machine.spindle_kw) / rpm) * 0.85
        avail_kw = machine.spindle_kw * 0.85

    power_load = (power_kw / max(0.08, avail_kw)) * 100.0
    torque_load = (torque_nm / max(0.05, avail_torque)) * 100.0
    load_pct = round(min(200.0, max(power_load, torque_load)), 1)

    # 负荷过低说明参数偏保守：按目标负荷适度提高进给（严格受实际每齿进给上限与机床进给上限约束）
    if not is_drill and load_pct < 45.0:
        target_load = {"conservative": 45.0, "standard": 58.0}.get(cut_aggressiveness, 70.0)
        boost_cap = 1.20 if tool.type in ("ball_mill", "v_bit", "chamfer_mill") else 1.45
        fz_cap = material.fz_base_mm * d_scale * (2.2 if tool.type == "face_mill" else 1.30) * style_fz
        if spindle_t == "servo_spindle":
            fz_cap *= 0.82 if is_steel else 0.92
        elif spindle_t == "high_speed_router":
            fz_cap *= 0.68 if is_steel else 0.85
        boost = min(boost_cap, target_load / max(load_pct, 1.0), fz_cap / max(fz, 1e-4))
        feed_cap = max(200.0, machine.max_rapid_mm_min * 0.5)
        boost = min(boost, feed_cap / max(feed_xy, 1))
        if boost > 1.05:
            feed_xy = int(round(feed_xy * boost / 10.0) * 10)
            fz = round(feed_xy / max(1, rpm * tool.flutes), 4)
            feed_z = int(max(25, round(feed_xy * (0.24 if cut_aggressiveness == "conservative" else 0.28) / 5.0) * 5))
            feed_finish = int(max(40, round(feed_xy * fin_ratio / 5.0) * 5))
            torque_nm = round(torque_nm * boost, 2)
            load_pct = round(load_pct * boost, 1)

    # 进给已受每齿进给上限约束、负荷仍很低：按材料与机床刚性适度校准 Z 向单层切深
    if not is_drill and tool.type in ("end_mill", "face_mill") and load_pct < 40.0:
        target_load = {"conservative": 45.0, "standard": 55.0}.get(cut_aggressiveness, 68.0)
        if tool.type == "face_mill":
            ap_cap = (0.80 if cut_aggressiveness == "conservative" else (1.10 if cut_aggressiveness == "standard" else 1.40)) if is_steel else 2.2
            if is_stainless:
                ap_cap *= 0.70
        else:
            # 稳定优先 + 严格按材料差异与机床刚性定切深上限（以实际车间 A3 钢为锚点向其他材料等比展开）
            mat_ap_ratio = (
                material.ap_ratio_industrial * 0.72
                if spindle_t == "industrial_bt"
                else (material.ap_ratio_desktop * 0.80 if spindle_t == "servo_spindle" else material.ap_ratio_desktop * 0.65)
            )
            d_ratio = mat_ap_ratio * {"conservative": 1.0, "standard": 1.25}.get(cut_aggressiveness, 1.50)
            ap_cap = min(tool.flute_length * 0.60, d * d_ratio) * overhang_factor * cool_ap_scale
        ap_boost = min(8.0, target_load / max(load_pct, 1.0), ap_cap / max(step_down, 0.05))
        if ap_boost > 1.05:
            step_down = round(step_down * ap_boost, 2)
            torque_nm = round(torque_nm * ap_boost, 2)
            load_pct = round(load_pct * ap_boost, 1)

    # 切深到上限后负荷仍低：按材料允许的最大步距比例适度加大径向步距 ae（仅平底立铣刀，非摆线）
    if not is_drill and not is_trochoidal and tool.type == "end_mill" and load_pct < 40.0:
        target_load = {"conservative": 50.0, "standard": 60.0}.get(cut_aggressiveness, 70.0)
        ae_ratio_cap = (
            material.ae_ratio_industrial
            if spindle_t == "industrial_bt"
            else min(0.65, material.ae_ratio_desktop * (1.25 if spindle_t == "servo_spindle" else 1.05))
        )
        if cut_aggressiveness == "conservative":
            ae_ratio_cap *= 0.90
        ae_boost = min(2.0, target_load / max(load_pct, 1.0), (d * ae_ratio_cap) / max(step_over, 0.1))
        if ae_boost > 1.05:
            step_over = round(step_over * ae_boost, 2)
            torque_nm = round(torque_nm * ae_boost, 2)
            load_pct = round(load_pct * ae_boost, 1)

    if load_pct > 72.0 and not is_drill:
        scale = 64.0 / load_pct
        step_down = round(max(0.10, step_down * scale), 2)
        torque_nm = round(torque_nm * scale, 2)
        load_pct = round(load_pct * scale, 1)

    # 本机试切手感总倍率（用户实测按 50%~130% 整体缩放进给，下调时同步轻微柔化切深）
    f_scale = max(0.4, min(1.5, float(feed_scale or 1.0)))
    if abs(f_scale - 1.0) > 0.01:
        feed_xy = int(max(30, round(feed_xy * f_scale / 5.0) * 5))
        feed_z = int(max(20, round(feed_z * f_scale / 5.0) * 5))
        feed_finish = int(max(30, round(feed_finish * f_scale / 5.0) * 5))
        fz = round(feed_xy / max(1, rpm * tool.flutes), 4)
        ap_scale = 0.5 + 0.5 * f_scale if f_scale < 1.0 else min(1.15, 0.7 + 0.3 * f_scale)
        if not is_drill:
            step_down = round(max(0.08, step_down * ap_scale), 2)
        torque_nm = round(torque_nm * f_scale * (1.0 if is_drill else ap_scale), 2)
        load_pct = round(min(200.0, load_pct * f_scale * (1.0 if is_drill else ap_scale)), 1)

    spindle_cn = {
        "industrial_bt": f"工业BT {machine.spindle_kw:g}kW",
        "servo_spindle": f"伺服 {int(round(machine.spindle_kw * 1000))}W" if machine.spindle_kw < 1.5 else f"伺服 {machine.spindle_kw:g}kW",
        "high_speed_router": f"电主轴 {machine.spindle_kw:g}kW",
    }.get(spindle_t, f"{machine.spindle_kw:g}kW")
    cool_cn = {"flood": "水冷", "mql_mist": "雾冷", "dry_air": "干切吹气"}.get(coolant_m, "水冷")
    scale_txt = f" · 本机手感 {int(round(f_scale * 100))}%" if abs(f_scale - 1.0) > 0.01 else ""

    rec_str = (
        f"智能推荐[{style_cn}{scale_txt}]（{material.code} · {cool_cn} · {tool.coating or '硬质合金'} Ø{d:g} {tool.flutes}刃 · {spindle_cn}）："
        f"Vc={vc_actual}m/min · fz={fz:.3f}mm/z · 每次Z下刀ap={step_down}mm / 步距ae={step_over}mm · 精修F{feed_finish}（扭矩 {torque_nm}N·m / 负荷 {load_pct}%）"
    )
    return rpm, feed_xy, feed_z, feed_finish, step_down, step_over, load_pct, vc_actual, fz, torque_nm, rec_str, extra_notes


def _resolve_cut_direction(feature: FeatureItem, machine: MachineProfile, override: Optional[OperationOverride]) -> str:
    if feature.type in ("hole", "top_face"):
        return "na"
    req = override.cut_direction if (override and override.cut_direction) else feature.cut_direction
    if req in ("climb", "conventional"):
        return req
    return "conventional" if machine.category == "desktop" else "climb"


def _choose_shared_end_mill(
    features: list[FeatureItem],
    tools: list[ToolItem],
    machine: MachineProfile,
    material: MaterialPreset,
) -> Optional[ToolItem]:
    """少换刀核心：扫描当前零件所有铣削/可螺旋镗孔特征，挑出能兼顾最严约束的最大立铣刀作为“一刀通吃”主力刀。"""
    is_steel = material.id in ("a3_steel", "steel_45", "ss_304")
    end_mills = [
        t
        for t in tools
        if getattr(t, "enabled", True)
        and t.type == "end_mill"
        and (not is_steel or t.suitable_for_steel)
        and (not is_steel or machine.spindle_kw >= 2.5 or t.diameter <= 6.0)
    ]
    if not end_mills:
        return None

    max_allowed_d = 999.0
    for f in features:
        if not f.enabled:
            continue
        if f.type == "pocket":
            min_span = min(f.width or 20.0, f.length or 20.0)
            r_corner = f.corner_radius if f.corner_radius > 0 else (min_span / 2.0)
            max_allowed_d = min(max_allowed_d, r_corner * 1.9, min_span - 0.5)
        elif f.type == "slot":
            slot_w = f.width or 8.0
            max_allowed_d = min(max_allowed_d, slot_w * (0.78 if is_steel else 0.88))
        elif f.type == "hole" and f.hole_strategy != "peck_drill":
            hd = f.diameter or 8.0
            if hd >= 5.5:
                max_allowed_d = min(max_allowed_d, hd - 1.2, hd * 0.80)

    fit = [t for t in end_mills if t.diameter <= max_allowed_d + 0.01]
    if fit:
        return max(fit, key=lambda t: t.diameter)
    return min(end_mills, key=lambda t: t.diameter)


def _select_tool_for_feature(
    feature: FeatureItem,
    tools: list[ToolItem],
    machine: MachineProfile,
    material: MaterialPreset,
    override: Optional[OperationOverride],
    preferred_end_mill: Optional[ToolItem] = None,
    minimize_tool_changes: bool = False,
) -> tuple[Optional[ToolItem], str, str, list[str]]:
    msgs: list[str] = []
    status = "ok"
    is_steel = material.id in ("a3_steel", "steel_45", "ss_304")
    enabled_tools = [t for t in tools if getattr(t, "enabled", True)]

    if override and override.tool_id:
        chosen = next((t for t in tools if t.id == override.tool_id), None)
        if chosen:
            op_type = _infer_op_type(feature, chosen, override, is_steel)
            status, msgs = _validate_tool_against_feature(chosen, feature, machine, material, op_type)
            return chosen, op_type, status, msgs

    if not (override and override.tool_id) and getattr(feature, "preferred_tool_id", None):
        chosen = next((t for t in enabled_tools if t.id == feature.preferred_tool_id), None)
        if chosen:
            op_type = _infer_op_type(feature, chosen, override, is_steel)
            status, msgs = _validate_tool_against_feature(chosen, feature, machine, material, op_type)
            return chosen, op_type, status, [f"按用户 @ 指定刀具：{chosen.name}"] + msgs

    if not enabled_tools:
        return None, "contour_finish", "error", ["您尚未在刀库中勾选任何可用刀具，请打开顶部「刀库」至少勾选 1 把刀具。"]

    steel_tools = [t for t in enabled_tools if (not is_steel or t.suitable_for_steel)]

    if feature.type == "top_face":
        if machine.category == "industrial" and machine.spindle_kw >= 3.0:
            face_mills = [t for t in steel_tools if t.type == "face_mill"]
            if face_mills:
                chosen = max(face_mills, key=lambda t: t.diameter)
                return chosen, "face_mill", "ok", [f"工业主轴（{machine.spindle_kw}kW）选用 {chosen.name} 快速飞平毛坯氧化皮。"]
        if machine.category == "desktop" or machine.spindle_kw < 3.0:
            small_face_mills = [t for t in steel_tools if t.type == "face_mill" and t.diameter <= 20.0]
            if small_face_mills:
                chosen = max(small_face_mills, key=lambda t: t.diameter)
                st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "face_mill")
                return chosen, "face_mill", st, msgs + [f"桌面主轴：选用 Ø{chosen.diameter:g} 刀盘轻载飞面（切深自动压低）。"] + vmsgs
        end_mills = [t for t in steel_tools if t.type == "end_mill" and (not is_steel or machine.spindle_kw >= 3.0 or t.diameter <= 6.0)]
        if end_mills:
            if minimize_tool_changes and preferred_end_mill and any(t.id == preferred_end_mill.id for t in end_mills):
                chosen = preferred_end_mill
                msgs.append(f"少换刀优先：复用主力立铣刀 Ø{chosen.diameter:g} 轻载飞面，省去换面铣刀。")
            else:
                chosen = max(end_mills, key=lambda t: t.diameter)
            if machine.category == "desktop" or machine.spindle_kw < 3.0:
                msgs.append(f"当前主轴功率 {machine.spindle_kw}kW，自动避开大刀盘，改用 Ø{chosen.diameter:g} 涂层立铣刀轻载飞面。")
                # 【不是警告】自动改用立铣刀轻载飞面 → 只做提示，不把工序涂黄
            return chosen, "face_mill", status, msgs
        return None, "face_mill", "error", ["刀库缺少已启用的涂层立铣刀或面铣刀盘。"]

    if feature.type in ("surface_finish", "surface_waterline", "surface_rough"):
        balls = [t for t in steel_tools if t.type == "ball_mill"]
        if not balls:
            balls = [t for t in steel_tools if t.type == "end_mill" and t.diameter <= 6.0]
        if not balls:
            return None, feature.type, "error", ["3D 曲面加工需要一把已启用的球头刀（T7 / T9）或 ≤Ø6 小球铣刀。"]
        chosen = min(balls, key=lambda t: t.diameter)
        if chosen.type != "ball_mill":
            msgs.append("刀库无球头刀，已改用小球铣刀近似；自由曲面质量会受限，建议启用 T7/T9。")
        surf_label = {
            "surface_finish": "3D 自由曲面平行精加工",
            "surface_waterline": "3D 等高（水线）精加工",
            "surface_rough": "3D 曲面等高开粗",
        }[feature.type]
        return chosen, feature.type, "ok", msgs + [f"{surf_label}：球头刀 Ø{chosen.diameter:g} 按网格高度场生成刀路。"]

    if feature.type == "hole":
        hole_d = feature.diameter or 8.0
        req_strategy = override.hole_strategy if (override and override.hole_strategy) else feature.hole_strategy
        exact_drills = [t for t in steel_tools if t.type == "drill" and abs(t.diameter - hole_d) <= 0.15]

        use_helical = False
        if req_strategy == "helical_bore":
            use_helical = True
        elif req_strategy == "peck_drill":
            use_helical = False
        else:
            can_reuse_em_for_hole = (
                minimize_tool_changes
                and preferred_end_mill is not None
                and preferred_end_mill.diameter <= hole_d - 1.2
                and preferred_end_mill.diameter <= hole_d * 0.80
                and preferred_end_mill.flute_length >= (feature.depth or 0.0) - 0.5
            )
            if can_reuse_em_for_hole and (not machine.has_atc or not exact_drills):
                use_helical = True
                msgs.append(
                    f"少换刀模式：直接复用已装夹的 Ø{preferred_end_mill.diameter:g} 立铣刀螺旋镗孔 Ø{hole_d:g}，省去换钻头与重新对 Z0。"
                )
            elif not exact_drills:
                use_helical = True
                msgs.append(f"刀库无已启用的 Ø{hole_d:g} 钻头，自动采用立铣刀原生 G03【螺旋镗孔】，圆度更高且少换刀。")
            elif (machine.category == "desktop" or machine.spindle_kw < 2.5) and is_steel and hole_d >= 6.0:
                use_helical = True
                msgs.append(f"主轴功率 {machine.spindle_kw}kW 钻 A3 钢 Ø{hole_d:g} 易闷车，自动切换【螺旋镗孔】。")

        if not use_helical:
            if exact_drills:
                chosen = exact_drills[0]
                st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "peck_drill")
                return chosen, "peck_drill", st, msgs + vmsgs
            return None, "peck_drill", "error", [f"刀库缺少已启用的 Ø{hole_d:g} 钻头；请改用【螺旋镗孔】或在刀库勾选对应钻头。"]

        candidates = [
            t for t in steel_tools
            if t.type == "end_mill"
            and t.diameter <= hole_d - 1.2
            and t.diameter <= hole_d * 0.80
            and (not is_steel or machine.spindle_kw >= 2.5 or t.diameter <= 6.0)
        ]
        if candidates:
            if minimize_tool_changes and preferred_end_mill and any(t.id == preferred_end_mill.id for t in candidates):
                chosen = preferred_end_mill
            else:
                chosen = max(candidates, key=lambda t: t.diameter)
            st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "helical_bore")
            return chosen, "helical_bore", st, msgs + vmsgs
        return None, "helical_bore", "error", [f"孔径 Ø{hole_d:g} 过小，刀库无合适已启用立铣刀用于螺旋镗孔。"]

    if feature.type == "slot":
        slot_w = feature.width or 8.0
        req_slot = override.slot_strategy if (override and override.slot_strategy) else feature.slot_strategy
        end_mills = [
            t for t in steel_tools
            if t.type == "end_mill" and (not is_steel or machine.spindle_kw >= 2.5 or t.diameter <= 6.0)
        ]
        # 圆弧槽/旋转槽/贯通槽带真实曲线 polygon_points/engrave_strokes：不能按 X 向直槽的摆线分支走，否则几何会丢
        _needs_profile_slot_path = bool(feature.engrave_strokes) or bool(feature.polygon_points and len(feature.polygon_points) >= 3)
        troch_fit = [t for t in end_mills if t.diameter <= slot_w * 0.78]
        any_fit = [t for t in end_mills if t.diameter <= slot_w - 0.1]

        if (not _needs_profile_slot_path) and troch_fit and (req_slot == "trochoidal" or (req_slot == "auto" and is_steel)):
            chosen = (
                preferred_end_mill
                if (minimize_tool_changes and preferred_end_mill and any(t.id == preferred_end_mill.id for t in troch_fit))
                else max(troch_fit, key=lambda t: t.diameter)
            )
            st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "slot_trochoidal")
            msgs.append(f"针对 {material.name} 窄槽（宽 {slot_w:g}mm），选用 Ø{chosen.diameter:g} 原生 G03【摆线铣槽 + 全刃侧铣精修】，杜绝满刀粘刀断刀。")
            return chosen, "slot_trochoidal", st, msgs + vmsgs

        if any_fit:
            chosen = (
                preferred_end_mill
                if (minimize_tool_changes and preferred_end_mill and any(t.id == preferred_end_mill.id for t in any_fit))
                else max(any_fit, key=lambda t: t.diameter)
            )
            st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "slot_mill")
            if chosen.diameter >= slot_w * 0.85 and is_steel:
                st = "warn" if st == "ok" else st
                msgs.append(f"警告：Ø{chosen.diameter:g} 接近槽宽 {slot_w:g}mm 属于近满刀切槽，A3 钢排屑差，建议换小刀改用【摆线铣槽】。")
            return chosen, "slot_mill", st, msgs + vmsgs

        return None, "slot_trochoidal", "error", [f"槽宽 {slot_w:g}mm 过窄，刀库缺少小于槽宽的已启用钢用立铣刀。"]

    if feature.type == "pocket":
        min_span = min(feature.width or 20.0, feature.length or 20.0)
        r_corner = feature.corner_radius if feature.corner_radius > 0 else (min_span / 2.0)
        end_mills = [
            t for t in steel_tools
            if t.type == "end_mill" and (not is_steel or machine.spindle_kw >= 2.5 or t.diameter <= 6.0)
        ]
        fit_ideal = [t for t in end_mills if t.diameter <= r_corner * 1.85 and t.diameter <= min_span - 0.5]
        fit_tight = [t for t in end_mills if t.diameter <= r_corner * 2.0 and t.diameter <= min_span]

        if fit_ideal:
            chosen = (
                preferred_end_mill
                if (minimize_tool_changes and preferred_end_mill and any(t.id == preferred_end_mill.id for t in fit_ideal))
                else max(fit_ideal, key=lambda t: t.diameter)
            )
            st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "pocket_adaptive")
            return chosen, "pocket_adaptive", st, msgs + vmsgs
        if fit_tight:
            chosen = (
                preferred_end_mill
                if (minimize_tool_changes and preferred_end_mill and any(t.id == preferred_end_mill.id for t in fit_tight))
                else max(fit_tight, key=lambda t: t.diameter)
            )
            st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "pocket_adaptive")
            return chosen, "pocket_adaptive", ("warn" if st == "ok" else st), [
                f"当前刀具 Ø{chosen.diameter:g} 紧贴内圆角 R{r_corner:g}，拐角包角大易震刀，建议适当放大 R 角或换小刀清角。"
            ] + vmsgs
        if end_mills:
            smallest = min(end_mills, key=lambda t: t.diameter)
            return smallest, "pocket_adaptive", "error", [
                f"内圆角 R{r_corner:g} 过小！刀库最小立铣刀 Ø{smallest.diameter:g}（半径 {smallest.diameter/2:g}mm）无法清根。"
            ]
        return None, "pocket_adaptive", "error", ["刀库缺少已启用的钢用立铣刀。"]

    if feature.type == "chamfer_edge":
        chamfer_tools = [t for t in steel_tools if t.type == "chamfer_mill"]
        if not chamfer_tools:
            chamfer_tools = [t for t in steel_tools if t.type == "v_bit"]
        if chamfer_tools:
            chosen = chamfer_tools[0]
            c_sz = max(0.2, feature.chamfer or 0.5)
            return chosen, "chamfer_mill", "ok", [
                f"边倒斜角 C{c_sz:g} 选用 {chosen.name}（避开刀尖用 45° 侧刃稳定切削去毛刺）。"
            ]
        return None, "chamfer_mill", "error", ["刀库缺少 90° 倒角刀或 V 型尖刀，请在刀库中启用 T08 倒角刀。"]

    if feature.type == "fillet_edge":
        ball_tools = [t for t in steel_tools if t.type == "ball_mill"]
        if feature.diameter and feature.diameter > 1.5:
            fit_balls = [t for t in ball_tools if t.diameter < feature.diameter - 0.5]
            if fit_balls:
                ball_tools = fit_balls
        if ball_tools:
            chosen = max(ball_tools, key=lambda t: t.diameter)
            r_sz = max(0.3, feature.top_fillet or 2.0)
            return chosen, "fillet_mill", "ok", [
                f"圆润倒圆角 R{r_sz:g} 选用 {chosen.name} 执行 3D 分层等高圆弧扫掠（或选用同规格内R成型刀一刀成型）。"
            ]
        return None, "fillet_mill", "error", ["刀库缺少钢用球头立铣刀（如 T09 Ø4/R2 或 T07 Ø2/R1），请在刀库中启用。"]

    if feature.type == "boss":
        end_mills = [
            t for t in steel_tools
            if t.type == "end_mill" and (not is_steel or machine.spindle_kw >= 2.5 or t.diameter <= 6.0)
        ]
        if end_mills:
            chosen = (
                preferred_end_mill
                if (minimize_tool_changes and preferred_end_mill and any(t.id == preferred_end_mill.id for t in end_mills))
                else max(end_mills, key=lambda t: t.diameter)
            )
            st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "boss_mill")
            return chosen, "boss_mill", st, [f"拉伸凸台外形精修选用 {chosen.name}。"] + vmsgs
        return None, "boss_mill", "error", ["刀库缺少已启用的凸台铣削用立铣刀。"]

    if feature.type in ("engrave_text", "engrave_image"):
        is_relief = feature.type == "engrave_image" and feature.engrave_mode == "relief_raster"
        v_bits = [t for t in steel_tools if t.type in ("v_bit", "chamfer_mill")]
        ball_mills = [t for t in steel_tools if t.type == "ball_mill"]
        op_t = "engrave_text" if feature.type == "engrave_text" else "engrave_image"
        if is_relief and ball_mills:
            chosen = min(ball_mills, key=lambda t: t.diameter)
            return chosen, op_t, "ok", [f"3D 灰度浮雕选用 {chosen.name}，球头顺滑过渡无阶梯刀痕。"]
        if v_bits:
            chosen = v_bits[0]
            msg = f"文字/线稿雕刻选用 {chosen.name}（高转速 + 单层切深 ≤ 0.15mm 保护刀尖防崩尖）。"
            return chosen, op_t, "ok", [msg]
        if ball_mills:
            chosen = min(ball_mills, key=lambda t: t.diameter)
            return chosen, op_t, "ok", [f"选用 {chosen.name} 执行雕刻。"]
        return None, op_t, "error", ["刀库缺少已启用的 V 型尖刀或小径球头雕刻刀，请在刀库中勾选/添加雕刻刀。"]

    end_mills = [
        t for t in steel_tools
        if t.type == "end_mill" and (not is_steel or machine.spindle_kw >= 2.5 or t.diameter <= 6.0)
    ]
    if end_mills:
        chosen = (
            preferred_end_mill
            if (minimize_tool_changes and preferred_end_mill and any(t.id == preferred_end_mill.id for t in end_mills))
            else max(end_mills, key=lambda t: t.diameter)
        )
        st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "contour_finish")
        return chosen, "contour_finish", st, msgs + vmsgs
    return None, "contour_finish", "error", ["刀库缺少已启用的外轮廓精修用立铣刀。"]


def _infer_op_type(feature: FeatureItem, tool: ToolItem, override: Optional[OperationOverride], is_steel: bool) -> str:
    if feature.type == "top_face":
        return "face_mill"
    if feature.type == "chamfer_edge":
        return "chamfer_mill"
    if feature.type == "fillet_edge":
        return "fillet_mill"
    if feature.type == "boss":
        return "boss_mill"
    if feature.type == "engrave_text":
        return "engrave_text"
    if feature.type == "engrave_image":
        return "engrave_image"
    if feature.type == "hole":
        if override and override.hole_strategy == "helical_bore":
            return "helical_bore"
        if tool.type == "end_mill":
            return "helical_bore"
        return "peck_drill"
    if feature.type == "pocket":
        return "pocket_adaptive"
    if feature.type == "slot":
        slot_w = feature.width or 8.0
        req = override.slot_strategy if (override and override.slot_strategy) else feature.slot_strategy
        if req == "trochoidal" or (req == "auto" and is_steel and tool.diameter <= slot_w * 0.78):
            return "slot_trochoidal"
        return "slot_mill"
    return "contour_finish"


def _validate_tool_against_feature(
    tool: ToolItem,
    feature: FeatureItem,
    machine: MachineProfile,
    material: MaterialPreset,
    op_type: str,
) -> tuple[str, list[str]]:
    msgs: list[str] = []
    status = "ok"
    is_steel = material.id in ("a3_steel", "steel_45", "ss_304")

    if is_steel and not tool.suitable_for_steel:
        status = "error"
        msgs.append(f"{tool.name} 未标明适用于钢件，加工 {material.name} 极易快速磨损断刀。")

    req_depth = feature.depth + (1.5 if feature.through else 0.0)
    if req_depth > tool.stickout - 2.0:
        status = "error"
        msgs.append(f"加工深度 {req_depth:.1f}mm 超出刀具悬伸长度 L={tool.stickout:.1f}mm（需留 ≥2mm 间隙），ER 夹头会撞击工件顶面！")
    elif tool.shank_diameter and tool.shank_diameter > tool.diameter + 0.2 and req_depth > tool.flute_length + 0.5:
        status = "error"
        msgs.append(
            f"加工深度 {req_depth:.1f}mm 超过有效刃长 Lc={tool.flute_length:.1f}mm，且粗刀柄 Ø{tool.shank_diameter:g} 大于刃径 Ø{tool.diameter:g}，刀柄会剐蹭孔/槽壁！"
        )
    elif req_depth > tool.flute_length:
        if status == "ok":
            status = "warn"
        msgs.append(f"加工深度 {req_depth:.1f}mm 略大于有效刃长 Lc={tool.flute_length:.1f}mm，请确认该刀带避空长颈。")

    if op_type in ("pocket_adaptive", "slot_mill", "slot_trochoidal"):
        r_corner = feature.corner_radius
        _is_poly_feature = bool(feature.polygon_points and len(feature.polygon_points) >= 3)
        # 多边形只看真实 polygon_points（corner_radius 可能是旧草图误带的 4，不可信）；普通矩形/槽才看 corner_radius
        if not _is_poly_feature and r_corner <= 0.01:
            status = "error"
            msgs.append(
                "内角是尖角（R=0）：圆刀无法切出与建模一致的尖角（实际会变成圆角）→ 已跳过该工序；"
                "请把内角圆角设到 ≥ 刀半径，或换更小直径刀。"
            )
        elif not _is_poly_feature and tool.diameter / 2.0 > r_corner + 0.01:
            status = "error"
            msgs.append(f"刀具半径 {tool.diameter/2:g}mm 大于内圆角 R{r_corner:g}，无法清根 → 已跳过该工序；请放大 R 角或换小刀。")
        # 多边形（三角形/六边形/异形草图）型腔：先检查向内偏置刀半径后是否还有可加工空间。
        # 内切空间不足时硬切会把轮廓切得比建模大（过切）——标记「内切空间不足」让主循环跳过并用红线提示。
        if (
            op_type == "pocket_adaptive"
            and feature.polygon_points
            and len(feature.polygon_points) >= 3
            and HAS_SHAPELY
        ):
            try:
                _poly_geom = ShapelyPolygon([(float(p[0]), float(p[1])) for p in feature.polygon_points])
                if not _poly_geom.is_valid:
                    _poly_geom = _poly_geom.buffer(0)
                _eroded = _poly_geom.buffer(-(tool.diameter / 2.0))
                if _eroded.is_empty or _eroded.area < 0.05:
                    status = "error"
                    msgs.append(
                        f"内切空间不足：该多边形型腔最窄处放不下 Ø{tool.diameter:g} 刀，"
                        f"强行加工会把轮廓切得比建模大 → 已跳过该工序；请换更小直径刀。"
                    )
                elif not feature.sketch_clipped:
                    # 刀能进得去 ≠ 能按图加工：尖角/小 R 角会被圆刀自然切圆。
                    # 用形态学开运算（先内缩刀半径、再外扩刀半径）还原实际能切出的形状；面积明显缩水即不一致。
                    _opened = _eroded.buffer(tool.diameter / 2.0)
                    _lost = _poly_geom.area - _opened.area
                    if _lost > max(0.2, _poly_geom.area * 0.005):
                        status = "error"
                        msgs.append(
                            "内角圆弧不足：当前刀会把尖角/小 R 角切圆，实际轮廓与建模不一致 → 已跳过该工序；"
                            "请把内角圆角设到 ≥ 刀半径，或换更小直径刀。"
                        )
            except Exception:
                pass

    if tool.corner_radius >= 0.75:
        if machine.category == "desktop" or machine.spindle_kw < 2.5:
            if status == "ok":
                status = "warn"
            msgs.append(
                f"当前刀具刀尖圆角 R{tool.corner_radius:g} 偏大，在小功率/桌面机上径向阻力大易震刀，建议换 R0.4 锋利刀粒。"
            )
        elif op_type in ("pocket_adaptive", "slot_mill", "contour_finish"):
            msgs.append(f"提示：刀尖圆角 R{tool.corner_radius:g} 会在台阶/型腔底角自然保留 R{tool.corner_radius:g} 圆弧过渡。")
        elif r_corner > 0 and tool.diameter / 2.0 > r_corner * 0.90:
            if status == "ok":
                status = "warn"
            msgs.append(f"刀具半径紧贴内圆角 R{r_corner:g}，拐角易震刀，建议适当加大 R 角。")

    if op_type == "helical_bore":
        hole_d = feature.diameter or 10.0
        if tool.diameter >= hole_d - 0.4:
            status = "error"
            msgs.append(f"螺旋镗孔要求立铣刀直径小于孔径 Ø{hole_d:g}。")

    if (machine.category == "desktop" or machine.spindle_kw < 2.2) and is_steel:
        if op_type == "face_mill":
            # 飞面刀盘是浅层轴向切削，不能按立铣刀“大刀径=重载”一刀切禁用。
            # 0.75kW 桌面机实测 Ø16 2刃刀盘飞面可行：系统已按小主轴自动压低飞面 ap（见 _calc_speeds_and_feeds）。
            # 【不是警告】已自动调整的补偿说明只做灰色提示，不再把工序/安检涂黄（用户反馈）
            if tool.diameter > 20.0:
                msgs.append(f"轻载主轴（{machine.spindle_kw}kW）用 Ø{tool.diameter:g} 刀盘偏大：已把飞面 ap 压低，首次试切建议进给倍率 50%。")
            else:
                msgs.append(f"飞面刀盘 Ø{tool.diameter:g} 按浅层轻载处理：已按 {machine.spindle_kw}kW 桌面主轴自动压低飞面切深。")
        else:
            # 伺服低速大扭矩主轴允许 Ø10 以内钻头钻孔（钻削转速低、轴向力小）；高速电主轴不行
            big_limit = 10.0 if (op_type == "peck_drill" and machine.spindle_type == "servo_spindle") else 6.0
            if tool.diameter > big_limit:
                status = "error"
                msgs.append(f"当前主轴（{machine.spindle_kw}kW / 桌面刚性）加工 {material.name} 严禁使用 Ø{tool.diameter:g} 大刀。")
            elif status == "ok":
                # 【不是警告】已自动压低切深/进给，只是告知，不算 warn（用户反馈：不该报黄）
                msgs.append(f"轻载主轴（{machine.spindle_kw}kW）加工 A3 钢：已自动压低切深与进给，请加强吹气/微量润滑。")

    if not msgs:
        msgs.append("刀具尺寸、有效刃长、主轴功率与当前工序匹配安全。")

    return status, msgs


def _drill_straight_limit(material_id: str) -> float:
    if material_id in ("wood_hard", "wood_mdf", "pom", "acrylic"):
        return 2.5
    if material_id.startswith("al_"):
        return 2.0
    if material_id == "ss_304":
        return 1.0
    return 1.5


def _drill_cycle(d: float, depth: float, material_id: str) -> tuple[str, float]:
    """按深径比与材料决定钻孔循环：浅孔直钻(G81) / 中深孔高速啄钻断屑(G73) / 深孔全退刀排屑(G83)，返回 (模式, 每啄深度 Q)。"""
    d = max(d, 1.0)
    ratio = depth / d
    if material_id in ("wood_hard", "wood_mdf", "pom", "acrylic"):
        q_base, full_lim = d * 1.2, 4.0
    elif material_id.startswith("al_"):
        q_base, full_lim = d * 1.0, 2.5
    elif material_id == "ss_304":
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


def _part_surface_triangles(part: PartModel):
    """3D 曲面三角网格：优先用导入的 custom_mesh_positions，没有则用统一内核 solid_kernel 的 OCC 三角化。

    这样 revolve / sweep / loft / shell 等 3D 建模特征也能直接生成 3D 曲面（高度场）刀路。
    返回 (N,3,3) numpy 数组或 None。
    """
    import numpy as np

    vals = part.custom_mesh_positions or []
    if len(vals) >= 9:
        return np.asarray(vals[: len(vals) // 9 * 9], dtype=float).reshape(-1, 3, 3)
    try:
        from app.services.solid_kernel import HAS_OCP, tessellate_part

        if not HAS_OCP:
            return None
        mesh = tessellate_part(part, 0.2)
        if not mesh.get("available"):
            return None
        pos = np.asarray(mesh.get("positions") or [], dtype=float).reshape(-1, 3)
        idx = np.asarray(mesh.get("indices") or [], dtype=int).reshape(-1, 3)
        if len(idx) == 0:
            return None
        return pos[idx]
    except Exception:
        return None


def _has_surface_mesh(part: PartModel) -> bool:
    """是否存在可用的 3D 曲面网格（导入网格 或 内核三角化）。"""
    if part.custom_mesh_positions and len(part.custom_mesh_positions) >= 9:
        return True
    try:
        from app.services.solid_kernel import HAS_OCP

        return bool(HAS_OCP)
    except Exception:
        return False


def _surface_heightfield(part: PartModel, step: float):
    """把导入的三角网格 (custom_mesh_positions) 投影成顶部高度场，用于 3D 自由曲面精加工。

    返回 (xs, ys, h) 或 None；h[j,i] 为该 (x,y) 的顶面 Z（未覆盖处为 -1e9）。
    只做 Z 向高度场近似：适合 3D 打印件/自由曲面岛台等单值顶面，不适合倒扣/多值曲面。
    """
    import numpy as np

    arr = _part_surface_triangles(part)
    if arr is None:
        return None
    lx, ly = max(part.length_x, 1e-3), max(part.width_y, 1e-3)
    step = max(0.15, float(step))
    nx = max(2, min(420, int(round(lx / step)) + 1))
    ny = max(2, min(420, int(round(ly / step)) + 1))
    xs = np.linspace(0.0, lx, nx)
    ys = np.linspace(0.0, ly, ny)
    h = np.full((ny, nx), -1e9, dtype=float)
    for t in arr:
        x1, y1, z1 = t[0]
        x2, y2, z2 = t[1]
        x3, y3, z3 = t[2]
        xmin, xmax = min(x1, x2, x3), max(x1, x2, x3)
        ymin, ymax = min(y1, y2, y3), max(y1, y2, y3)
        ix0 = max(0, int(np.searchsorted(xs, xmin, side="left")) - 1)
        ix1 = min(nx, int(np.searchsorted(xs, xmax, side="right")) + 1)
        iy0 = max(0, int(np.searchsorted(ys, ymin, side="left")) - 1)
        iy1 = min(ny, int(np.searchsorted(ys, ymax, side="right")) + 1)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        denom = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
        if abs(denom) < 1e-12:
            continue
        X = xs[ix0:ix1][None, :]
        Y = ys[iy0:iy1][:, None]
        a = ((y2 - y3) * (X - x3) + (x3 - x2) * (Y - y3)) / denom
        b = ((y3 - y1) * (X - x3) + (x1 - x3) * (Y - y3)) / denom
        c = 1.0 - a - b
        mask = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6)
        if not mask.any():
            continue
        z = a * z1 + b * z2 + c * z3
        sub = h[iy0:iy1, ix0:ix1]
        np.maximum(sub, np.where(mask, z, -1e9), out=sub)
    return xs, ys, h


def _marching_squares_contours(xs, ys, h, z):
    """高度场在指定 Z 平面上的等高线（折线集合）。用于 surface_waterline 等高精加工。"""
    ny, nx = h.shape
    segs = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            v00 = float(h[j, i])
            v10 = float(h[j, i + 1])
            v11 = float(h[j + 1, i + 1])
            v01 = float(h[j + 1, i])
            if min(v00, v10, v11, v01) < -1e8:
                continue
            pts = []
            edges = (
                (v00, v10, xs[i], ys[j], xs[i + 1], ys[j]),
                (v10, v11, xs[i + 1], ys[j], xs[i + 1], ys[j + 1]),
                (v01, v11, xs[i], ys[j + 1], xs[i + 1], ys[j + 1]),
                (v00, v01, xs[i], ys[j], xs[i], ys[j + 1]),
            )
            for va, vb, ax, ay, bx, by in edges:
                if (va >= z) != (vb >= z):
                    t = (z - va) / (vb - va) if vb != va else 0.5
                    pts.append((round(float(ax + t * (bx - ax)), 3), round(float(ay + t * (by - ay)), 3)))
            if len(pts) == 2:
                segs.append((pts[0], pts[1]))
            elif len(pts) == 4:
                segs.append((pts[0], pts[1]))
                segs.append((pts[2], pts[3]))
    if not segs:
        return []
    from collections import defaultdict

    adj = defaultdict(list)
    for idx, (a, b) in enumerate(segs):
        adj[a].append((idx, b))
        adj[b].append((idx, a))
    used = [False] * len(segs)
    polylines = []
    for i in range(len(segs)):
        if used[i]:
            continue
        used[i] = True
        a, b = segs[i]
        chain = [a, b]
        while True:
            nxt = None
            for j2, other in adj.get(chain[-1], []):
                if not used[j2]:
                    nxt = (j2, other)
                    break
            if nxt is None:
                break
            used[nxt[0]] = True
            chain.append(nxt[1])
        while True:
            nxt = None
            for j2, other in adj.get(chain[0], []):
                if not used[j2]:
                    nxt = (j2, other)
                    break
            if nxt is None:
                break
            used[nxt[0]] = True
            chain.insert(0, nxt[1])
        if len(chain) >= 2:
            polylines.append(chain)
    return polylines


def _depth_layer_zs(z_bottom: float, ap: float, z_top: float = 0.0) -> list[float]:
    """统一的 Z 分层（cam_engine 全部分支共用）。

    从 z_top 往下按 ap 切分，**最后一层精确落到 z_bottom**。
    禁止再写 ceil(depth / max(ap, 0.4)) 这类「分母被钳过 → 层数变少 → 没切到底」的公式
    （v0.9.54 的 FluidNC step_down=0.17 大孔只切到 -3.2 就是它造成的）。
    """
    total = max(0.0, z_top - z_bottom)
    if total <= 1e-9:
        return [round(z_bottom, 3)]
    n = max(1, int(math.ceil(total / max(ap, 1e-6))))
    return [round(z_top - total * i / n, 3) for i in range(1, n + 1)]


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

    if op.op_type == "surface_finish":
        # 3D 自由曲面精加工（Beta）：对导入 STL/STEP 网格的顶面高度场做平行行切。
        # 仅支持单值顶面（不允许倒扣）；球头刀尖贴面近似，适合 3D 打印件/自由曲面精修。
        if not _has_surface_mesh(part):
            return segs
        step = max(0.25, min(0.8, op.step_over, max(0.25, d * 0.35)))
        hf = _surface_heightfield(part, step)
        if hf is None:
            return segs
        xs, ys, h = hf
        prev = (start_xy[0], start_xy[1], safe_z)
        for j in range(len(ys)):
            row = h[j]
            good = row > -1e8
            i = 0
            while i < len(xs):
                if not good[i]:
                    i += 1
                    continue
                i0 = i
                while i < len(xs) and good[i]:
                    i += 1
                i1 = i - 1
                if i1 - i0 < 1:
                    continue
                rng = range(i0, i1 + 1) if j % 2 == 0 else range(i1, i0 - 1, -1)
                p0 = (float(xs[rng[0]]), float(ys[j]), float(row[rng[0]]))
                add_seg("rapid", (prev[0], prev[1], safe_z), (p0[0], p0[1], safe_z))
                add_seg("plunge", (p0[0], p0[1], safe_z), p0, feed=op.feed_z, pass_role="lead_in")
                prev = p0
                for k in rng[1:]:
                    cur = (float(xs[k]), float(ys[j]), float(row[k]))
                    add_seg("cut", prev, cur, feed=op.feed_xy, pass_role="finish")
                    prev = cur
                add_seg("rapid", prev, (prev[0], prev[1], safe_z))
                prev = (prev[0], prev[1], safe_z)
        return segs

    if op.op_type == "surface_waterline":
        # 3D 等高（水线）精加工：沿高度场每个层高的等高轮廓走刀，适合陡壁/侧壁光顺。
        if not _has_surface_mesh(part):
            return segs
        import numpy as np
        step = max(0.25, min(0.8, op.step_over if op.step_over > 0 else d * 0.35))
        hf = _surface_heightfield(part, step)
        if hf is None:
            return segs
        xs, ys, h = hf
        valid = h > -1e8
        if not valid.any():
            return segs
        zmin = float(h[valid].min())
        zmax = float(h[valid].max())
        if zmax - zmin < 1e-4:
            return segs
        level_step = max(0.15, float(op.step_down or 0.5))
        nlevels = int(np.ceil((zmax - zmin) / level_step))
        if nlevels > 240:
            level_step = (zmax - zmin) / 240.0
            nlevels = 240
        prev = (start_xy[0], start_xy[1], safe_z)
        for k in range(1, nlevels + 1):
            z = zmax - level_step * k
            if z < zmin + 0.01:
                break
            polylines = _marching_squares_contours(xs, ys, h, z)
            for chain in polylines:
                if len(chain) < 2:
                    continue
                x0, y0 = chain[0]
                add_seg("rapid", (prev[0], prev[1], safe_z), (x0, y0, safe_z))
                add_seg("plunge", (x0, y0, safe_z), (x0, y0, z), feed=op.feed_z, pass_role="lead_in")
                for a, b in zip(chain, chain[1:]):
                    add_seg("cut", (a[0], a[1], z), (b[0], b[1], z), feed=feed_finish, pass_role="finish")
                add_seg("rapid", (chain[-1][0], chain[-1][1], z), (chain[-1][0], chain[-1][1], safe_z))
                prev = (chain[-1][0], chain[-1][1], safe_z)
        return segs

    if op.op_type == "surface_rough":
        # 3D 曲面等高开粗：按层高把毛坯上高于目标曲面的材料用平行行切扫掉，留精修余量。
        if not _has_surface_mesh(part):
            return segs
        step = max(0.4, min(1.5, op.step_over if op.step_over > 0 else d * 0.45))
        hf = _surface_heightfield(part, step)
        if hf is None:
            return segs
        xs, ys, h = hf
        valid = h > -1e8
        if not valid.any():
            return segs
        zmin = float(h[valid].min())
        zmax = float(h[valid].max())
        allow = max(0.0, float(feature.floor_finish_allowance or 0.0), float(feature.wall_finish_allowance or 0.0))
        top = zmax + float(part.stock_top_allowance or 0.0)
        ap = max(0.2, float(op.step_down or 0.5))
        levels = []
        z = top - ap
        while z > zmin + allow + 0.05:
            levels.append(z)
            z -= ap
        if not levels:
            return segs
        prev = (start_xy[0], start_xy[1], safe_z)
        for z in levels:
            for j in range(len(ys)):
                row = h[j]
                good = valid[j] & (row < z - allow)
                i = 0
                while i < len(xs):
                    if not good[i]:
                        i += 1
                        continue
                    i0 = i
                    while i < len(xs) and good[i]:
                        i += 1
                    i1 = i - 1
                    if i1 - i0 < 1:
                        continue
                    rng = range(i0, i1 + 1) if j % 2 == 0 else range(i1, i0 - 1, -1)
                    p0 = (float(xs[rng[0]]), float(ys[j]), z)
                    add_seg("rapid", (prev[0], prev[1], safe_z), (p0[0], p0[1], safe_z))
                    add_seg("plunge", (p0[0], p0[1], safe_z), p0, feed=op.feed_z, pass_role="lead_in")
                    prev = p0
                    for kk in rng[1:]:
                        cur = (float(xs[kk]), float(ys[j]), z)
                        add_seg("cut", prev, cur, feed=op.feed_xy, pass_role="rough")
                        prev = cur
                    add_seg("rapid", prev, (prev[0], prev[1], safe_z))
                    prev = (prev[0], prev[1], safe_z)
        return segs

    if op.op_type == "face_mill":
        # 工业级飞面工艺（绝不直接扎进金属！）：
        # 1. 在毛坯边缘之外 r + 6mm 的纯空气区快降到 R 平面 (z_top + 2mm)，再在空气中下 Z；
        # 2. 低速平稳从侧面切入毛坯，全速走完后彻底脱出毛坯外侧 r + 5mm；
        # 3. 换行时在毛坯外侧以原生 G03/G02 180° 平滑 U 形圆弧过渡（无直角急停刀痕）；
        # 4. 自动分层 + 末层 0.15~0.20mm 薄精修光面（镜面顶面）。
        stock_x_min = -ox - (part.stock_x - part.length_x) / 2.0
        stock_x_max = part.length_x - ox + (part.stock_x - part.length_x) / 2.0
        stock_y_min = -oy - (part.stock_y - part.width_y) / 2.0
        stock_y_max = part.width_y - oy + (part.stock_y - part.width_y) / 2.0

        # 整把刀盘外缘完全退出毛坯边界之外（左 6mm / 右 5mm 纯空气区）
        x_left = stock_x_min - r - 6.0
        x_right = stock_x_max + r + 5.0
        # 左侧平稳咬入点（刚接触毛坯边缘前 1mm）
        x_bite_l = stock_x_min - r + 1.5
        x_bite_r = stock_x_max + r - 1.5

        # 合理排布 Y 行距（至少覆盖整个毛坯宽度，并避免末行极薄残边）
        y_first = stock_y_min + min(r * 0.45, ae * 0.45)
        y_last = stock_y_max - min(r * 0.45, ae * 0.45)
        if y_last <= y_first + 0.5:
            y_rows = [(stock_y_min + stock_y_max) / 2.0]
        else:
            n_rows = max(2, int(math.ceil((y_last - y_first) / ae)) + 1)
            y_rows = [y_first + (y_last - y_first) * (i / (n_rows - 1)) for i in range(n_rows)]

        # 分层 Z 深度规划：保守多刀分层 + 末层独立薄精修光刀 (0.15~0.20mm)
        total_al = max(0.05, z_top - z_bottom)
        z_levels: list[tuple[float, bool]] = []  # (z_val, is_finish_skim)
        skim = min(0.18, ap * 0.45) if total_al > 0.32 else 0.0
        if skim >= 0.08 and total_al > skim + 0.05:
            rough_span = total_al - skim
            rough_layers = max(1, int(math.ceil(rough_span / ap)))
            for li in range(1, rough_layers + 1):
                z_levels.append((round(z_top - rough_span * (li / rough_layers), 3), False))
            z_levels.append((round(z_bottom, 3), True))
        else:
            layers = max(1, int(math.ceil(total_al / ap)))
            for li in range(1, layers + 1):
                z_val = round(max(z_bottom, z_top - total_al * (li / layers)), 3)
                z_levels.append((z_val, li == layers))

        cur = (start_xy[0], start_xy[1], safe_z)
        r_plane = round(z_top + 2.0, 3)

        # 凸台避让：顶面飞面遇到凸台（岛）必须断开、抬刀跨过，不能直接从凸台顶扫过去把它整平
        boss_obstacles: list[tuple[str, float, float, float, float, float]] = []
        # 多边形凸台障碍要用真实 polygon 外扩刀半径（不是 bbox）：用 bbox 会围出大块三角残料
        boss_poly_obstacles: list[tuple[object, float]] = []
        for bf in part.features:
            if not bf.enabled or bf.type != "boss" or (bf.depth or 0.0) <= 0.1:
                continue
            if bf.sketch_plane_is_side:
                continue  # 侧面凸台不在顶面；不能投影成顶面障碍留下矩形岛（会在顶面看到白块）
            if bf.boss_shape == "circle" and (bf.diameter or bf.width or bf.length):
                boss_obstacles.append(("circle", float(bf.x) - ox, float(bf.y) - oy, float(bf.diameter or bf.width or bf.length) / 2.0, 0.0, float(bf.depth or 0.0)))
            elif bf.polygon_points and len(bf.polygon_points) >= 3:
                _poly_done = False
                if HAS_SHAPELY:
                    try:
                        _ob_pts = [(float(p[0]) - ox, float(p[1]) - oy) for p in _skip_outline_points(bf)]
                        _ob_pg = ShapelyPolygon(_ob_pts)
                        if not _ob_pg.is_valid:
                            _ob_pg = _ob_pg.buffer(0)
                        _ob_pg = _ob_pg.buffer(r, join_style="round", quad_segs=round_quad_segs(r))
                        boss_poly_obstacles.append((_ob_pg, float(bf.depth or 0.0)))
                        _poly_done = True
                    except Exception:
                        _poly_done = False
                if not _poly_done:
                    _xs = [float(p[0]) - ox for p in bf.polygon_points]
                    _ys = [float(p[1]) - oy for p in bf.polygon_points]
                    boss_obstacles.append(("rect", (min(_xs) + max(_xs)) / 2.0, (min(_ys) + max(_ys)) / 2.0, (max(_xs) - min(_xs)) / 2.0, (max(_ys) - min(_ys)) / 2.0, float(bf.depth or 0.0)))
            elif bf.length and bf.width:
                boss_obstacles.append(("rect", float(bf.x) - ox, float(bf.y) - oy, float(bf.length) / 2.0, float(bf.width) / 2.0, float(bf.depth or 0.0)))

        if boss_obstacles or boss_poly_obstacles:
            cur_xy = (start_xy[0], start_xy[1], safe_z)
            for z_val, is_fin_layer in z_levels:
                l_feed = feed_finish if is_fin_layer else feed_rough
                l_role = "finish" if is_fin_layer else "rough"
                for ri, y in enumerate(y_rows):
                    row_blocks: list[tuple[float, float]] = []
                    for _kind, _bx, _by, _rx, _ry, _bh in boss_obstacles:
                        if z_val >= _bh - 0.01:
                            continue  # 这个 z 比凸台顶还高/相等：可以整面飞过，不会切到凸台
                        if _kind == "circle":
                            reach = _rx + r + 0.02
                            _dy = y - _by
                            if abs(_dy) < reach:
                                _half = math.sqrt(max(0.0, reach * reach - _dy * _dy))
                                row_blocks.append((_bx - _half, _bx + _half))
                        elif abs(y - _by) < _ry + r + 0.02:
                            row_blocks.append((_bx - _rx - r - 0.02, _bx + _rx + r + 0.02))
                    for _pg_obs, _bh in boss_poly_obstacles:
                        if z_val >= _bh - 0.01:
                            continue
                        try:
                            _hit = _pg_obs.intersection(ShapelyLineString([(x_left, y), (x_right, y)]))
                            if _hit.is_empty:
                                continue
                            _hit_parts = list(_hit.geoms) if hasattr(_hit, "geoms") else [_hit]
                            for _hg in _hit_parts:
                                if _hg.is_empty:
                                    continue
                                _hb = _hg.bounds
                                if _hb[2] > _hb[0]:
                                    row_blocks.append((_hb[0], _hb[2]))
                        except Exception:
                            continue
                    row_blocks.sort()
                    merged: list[list[float]] = []
                    for a, b in row_blocks:
                        a = max(a, x_left)
                        b = min(b, x_right)
                        if b <= a:
                            continue
                        if merged and a <= merged[-1][1]:
                            merged[-1][1] = max(merged[-1][1], b)
                        else:
                            merged.append([a, b])
                    spans: list[tuple[float, float]] = []
                    cursor = x_left
                    for a, b in merged:
                        if a > cursor + 0.01:
                            spans.append((cursor, a))
                        cursor = max(cursor, b)
                    if cursor < x_right - 0.01:
                        spans.append((cursor, x_right))
                    if ri % 2 == 1:
                        spans = [(b, a) for a, b in reversed(spans)]
                    for a, b in spans:
                        if abs(cur_xy[2] - safe_z) > 0.05:
                            add_seg("rapid", cur_xy, (cur_xy[0], cur_xy[1], safe_z))
                            cur_xy = (cur_xy[0], cur_xy[1], safe_z)
                        if math.hypot(cur_xy[0] - a, cur_xy[1] - y) > 0.05:
                            add_seg("rapid", cur_xy, (a, y, safe_z))
                            cur_xy = (a, y, safe_z)
                        add_seg("rapid", cur_xy, (a, y, r_plane))
                        add_seg("plunge", (a, y, r_plane), (a, y, z_val), feed=op.feed_z, pass_role="lead_in")
                        add_seg("cut", (a, y, z_val), (b, y, z_val), feed=l_feed, pass_role=l_role)
                        cur_xy = (b, y, z_val)
                if abs(cur_xy[2] - safe_z) > 0.05:
                    add_seg("rapid", cur_xy, (cur_xy[0], cur_xy[1], safe_z))
                    cur_xy = (cur_xy[0], cur_xy[1], safe_z)
            return segs

        for z_val, is_fin_layer in z_levels:
            l_feed = feed_finish if is_fin_layer else feed_rough
            l_role = "finish" if is_fin_layer else "rough"
            y0 = y_rows[0]
            # 1. 安全高度快移至毛坯左侧纯空气进刀点上方 -> 快降 R 平面 -> 空气中慢速下 Z（绝不扎钢！）
            add_seg("rapid", cur, (x_left, y0, safe_z))
            add_seg("rapid", (x_left, y0, safe_z), (x_left, y0, r_plane))
            add_seg("plunge", (x_left, y0, r_plane), (x_left, y0, z_val), feed=op.feed_z, pass_role="lead_in")
            cur = (x_left, y0, z_val)

            direction = 1
            for r_idx, y in enumerate(y_rows):
                if direction == 1:
                    # 左侧平稳切入毛坯侧缘（lead_in 降速抗初次冲击）-> 全宽飞面至右侧空气区
                    if x_bite_l > cur[0] + 0.5 and x_bite_l < x_right - 1.0:
                        add_seg("cut", cur, (x_bite_l, y, z_val), feed=feed_lead_in, pass_role="lead_in")
                        cur = (x_bite_l, y, z_val)
                    add_seg("cut", cur, (x_right, y, z_val), feed=l_feed, pass_role=l_role)
                    cur = (x_right, y, z_val)
                else:
                    if x_bite_r < cur[0] - 0.5 and x_bite_r > x_left + 1.0:
                        add_seg("cut", cur, (x_bite_r, y, z_val), feed=feed_lead_in, pass_role="lead_in")
                        cur = (x_bite_r, y, z_val)
                    add_seg("cut", cur, (x_left, y, z_val), feed=l_feed, pass_role=l_role)
                    cur = (x_left, y, z_val)

                # 换行：在毛坯外部纯空气中走原生 180° 平滑 U 形圆弧（G03 右侧 / G02 左侧）
                if r_idx + 1 < len(y_rows):
                    y_next = y_rows[r_idx + 1]
                    u_r = (y_next - y) / 2.0
                    if use_arcs and u_r >= 0.5:
                        arc_k = "arc_ccw" if direction == 1 else "arc_cw"
                        add_seg(arc_k, cur, (cur[0], y_next, z_val), i_off=0.0, j_off=u_r, feed=feed_lead_in, pass_role="lead_in")
                    else:
                        add_seg("cut", cur, (cur[0], y_next, z_val), feed=feed_lead_in, pass_role="lead_in")
                    cur = (cur[0], y_next, z_val)
                direction *= -1

            # 本层结束后在毛坯外部纯空气区抬至安全高度
            add_seg("rapid", cur, (cur[0], cur[1], safe_z))
            cur = (cur[0], cur[1], safe_z)
        return segs

    if op.op_type == "peck_drill":
        mode = op.drill_mode or "full"
        q = op.peck_q if op.peck_q > 0 else max(1.5, min(3.5, d * 0.35))
        if math.hypot(fx - start_xy[0], fy - start_xy[1]) > 0.1:
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (fx, fy, safe_z))
        add_seg("rapid", (fx, fy, safe_z), (fx, fy, 3.0))
        if mode == "straight":
            add_seg("plunge", (fx, fy, 3.0), (fx, fy, z_bottom))
            add_seg("rapid", (fx, fy, z_bottom), (fx, fy, safe_z))
            return segs
        z_cur = 0.0
        first = True
        while z_cur > z_bottom + 0.01:
            z_next = max(z_bottom, z_cur - q)
            if first:
                start_z = 3.0
            elif mode == "full":
                add_seg("rapid", (fx, fy, 3.0), (fx, fy, z_cur + 0.5))
                start_z = z_cur + 0.5
            else:
                start_z = z_cur + 0.8
            add_seg("plunge", (fx, fy, start_z), (fx, fy, z_next))
            first = False
            if z_next > z_bottom + 0.01:
                add_seg("rapid", (fx, fy, z_next), (fx, fy, 3.0 if mode == "full" else z_next + 0.8))
            z_cur = z_next
        add_seg("rapid", (fx, fy, z_cur), (fx, fy, safe_z))
        return segs

    if op.op_type == "helical_bore":
        hole_d = feature.diameter or 12.0
        max_r = max(0.3, (hole_d - d) / 2.0)
        pitch = max(0.01, ap)
        total_depth = abs(z_bottom)
        # 紧贴材料顶面 +0.3mm 起旋（不再从 Z+2.0mm 高空慢转 5~6 圈空气！）
        has_top_face_op = any(f.enabled and f.type == "top_face" and f.depth > 0.05 for f in part.features)
        mat_top_z = 0.0 if (has_top_face_op or part.stock_top_allowance <= 0.05) else part.stock_top_allowance
        ramp_start_z = round(mat_top_z + 0.3, 3)
        rapid_approach_z = round(max(2.0, ramp_start_z + 1.5), 3)

        if math.hypot(fx - start_xy[0], fy - start_xy[1]) > 0.1:
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (fx, fy, safe_z))
        add_seg("rapid", (fx, fy, safe_z), (fx, fy, rapid_approach_z))
        add_seg("plunge", (fx, fy, rapid_approach_z), (fx, fy, ramp_start_z), feed=op.feed_z)

        # 大孔防中心残料孤岛：当孔径 > 1.85 × 刀具直径（例如 Ø30 大孔配 Ø10 立铣刀）时，
        # 自动采用【分层中心螺旋下刀 + 同心圆由内向外逐圈扩铣】，彻底清空孔心圆柱残料！
        if hole_d > d * 1.85:
            _zs = _depth_layer_zs(z_bottom, ap)   # 统一 Z 分层：最后一层一定 = z_bottom
            layers = len(_zs)
            inner_r = min(max_r, max(0.4, d * 0.38))
            radial_step = max(0.05, min(ae, d * 0.55))
            radii: list[float] = []
            cur_r = inner_r
            while cur_r < max_r - 0.05:
                radii.append(cur_r)
                cur_r += radial_step
            radii.append(max_r)

            for li in range(1, layers + 1):
                z_prev = ramp_start_z if li == 1 else _zs[li - 2]
                z_layer = _zs[li - 1]
                # 1. 中心螺旋斜坡下刀至本层深度（自动降速至斜坡进给 feed_ramp 防轴向冲击）
                add_seg("plunge", (fx, fy, z_prev), (fx + inner_r, fy, z_prev))
                if use_arcs:
                    emit_full_circle(fx, fy, inner_r, z_prev, z_layer, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                    emit_full_circle(fx, fy, inner_r, z_layer, z_layer, ccw=ccw_inner, feed=feed_rough, pass_role="rough")
                else:
                    steps = 48
                    dir_sign = 1.0 if ccw_inner else -1.0
                    prev = (fx + inner_r, fy, z_prev)
                    for s in range(1, steps + 1):
                        t = s / steps
                        ang = dir_sign * 2.0 * math.pi * t
                        nxt = (fx + inner_r * math.cos(ang), fy + inner_r * math.sin(ang), z_prev + (z_layer - z_prev) * t)
                        add_seg("helix", prev, nxt, feed=feed_ramp, pass_role="ramp")
                        prev = nxt
                # 2. 同心圆逐圈向外扩铣清空全底面（最外一圈以精修进给光孔壁）
                prev_r = inner_r
                for r_idx, rr in enumerate(radii[1:], start=1):
                    is_outer_fin = (r_idx == len(radii) - 1) and (li == layers)
                    r_feed = feed_finish if is_outer_fin else feed_rough
                    r_role = "finish" if is_outer_fin else "rough"
                    add_seg("cut", (fx + prev_r, fy, z_layer), (fx + rr, fy, z_layer), feed=feed_lead_in, pass_role="lead_in")
                    if use_arcs:
                        emit_full_circle(fx, fy, rr, z_layer, z_layer, ccw=ccw_inner, feed=r_feed, pass_role=r_role)
                    else:
                        steps = 48
                        dir_sign = 1.0 if ccw_inner else -1.0
                        prev = (fx + rr, fy, z_layer)
                        for s in range(1, steps + 1):
                            ang = dir_sign * 2.0 * math.pi * (s / steps)
                            nxt = (fx + rr * math.cos(ang), fy + rr * math.sin(ang), z_layer)
                            add_seg("cut", prev, nxt, feed=r_feed, pass_role=r_role)
                            prev = nxt
                    prev_r = rr
                # 3. 退回孔心准备下一层或抬刀（避免划伤已精修孔壁）
                add_seg("cut", (fx + prev_r, fy, z_layer), (fx, fy, z_layer), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (fx, fy, z_bottom), (fx, fy, safe_z))
            return segs

        # 常规单环螺旋镗孔（hole_d <= 1.85 * d，刀刃可完全覆盖孔心无残料）
        helix_span = ramp_start_z + total_depth
        turns = max(1, int(math.ceil(helix_span / pitch)))
        add_seg("plunge", (fx, fy, ramp_start_z), (fx + max_r, fy, ramp_start_z))

        if use_arcs:
            z_cur = ramp_start_z
            for ti in range(1, turns + 1):
                z_next = max(z_bottom, ramp_start_z - helix_span * (ti / turns))
                emit_full_circle(fx, fy, max_r, z_cur, z_next, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                z_cur = z_next
            # 孔底整圆精修消除螺旋底痕（切换精修进给 feed_finish）
            emit_full_circle(fx, fy, max_r, z_bottom, z_bottom, ccw=ccw_inner, feed=feed_finish, pass_role="finish")
            # 脱离孔壁回到孔心，防止抬刀留下竖直划痕
            add_seg("cut", (fx + max_r, fy, z_bottom), (fx, fy, z_bottom), feed=feed_lead_in, pass_role="lead_in")
        else:
            steps_per_turn = 48
            total_steps = turns * steps_per_turn
            dir_sign = 1.0 if ccw_inner else -1.0
            prev = (fx + max_r, fy, ramp_start_z)
            for i in range(1, total_steps + 1):
                t = i / total_steps
                angle = dir_sign * 2.0 * math.pi * turns * t
                z = max(z_bottom, ramp_start_z - helix_span * t)
                nxt = (fx + max_r * math.cos(angle), fy + max_r * math.sin(angle), z)
                add_seg("helix", prev, nxt, feed=feed_ramp, pass_role="ramp")
                prev = nxt
            add_seg("cut", prev, (fx, fy, z_bottom), feed=feed_lead_in, pass_role="lead_in")

        add_seg("rapid", (fx, fy, z_bottom), (fx, fy, safe_z))
        return segs

    if op.op_type == "slot_trochoidal":
        slot_len = max(d + 2.0, feature.length or 36.0)
        slot_w = max(d + 0.6, feature.width or 7.0)
        wall_al = feature.wall_finish_allowance if op.anti_witness_mark else 0.0
        troch_r = max(0.35, (slot_w - d) / 2.0 - wall_al)
        x_start = fx - (slot_len - d) / 2.0 + troch_r
        x_end = fx + (slot_len - d) / 2.0 - troch_r
        layers = max(1, math.ceil(abs(z_bottom) / ap))
        step_advance = max(0.05, min(ae, 1.2))
        loops = max(3, int(math.ceil(max(1.0, x_end - x_start) / step_advance)))

        add_seg("rapid", (x_start, fy, safe_z), (x_start, fy, 2.0))
        for li in range(1, layers + 1):
            z = max(z_bottom, -li * ap)
            z_prev = 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)
            add_seg("plunge", (x_start, fy, z_prev), (x_start + troch_r, fy, z_prev))
            if use_arcs:
                # 起点原生螺旋下刀 + 原生半圆弧摆线前进（将 28,000 行直线压缩至 ~2,500 行原生 G03/G02！）
                emit_full_circle(x_start, fy, troch_r, z_prev, z, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                prev_cx = x_start
                for lp in range(1, loops + 1):
                    cx = x_start + (x_end - x_start) * (lp / loops)
                    add_seg("cut", (prev_cx + troch_r, fy, z), (cx + troch_r, fy, z), feed=feed_rough, pass_role="rough")
                    emit_full_circle(cx, fy, troch_r, z, z, ccw=ccw_inner, feed=feed_rough, pass_role="rough")
                    prev_cx = cx
                add_seg("rapid", (prev_cx + troch_r, fy, z), (prev_cx + troch_r, fy, safe_z))
            else:
                prev = (x_start + troch_r, fy, z)
                for lp in range(loops + 1):
                    cx = x_start + (x_end - x_start) * (lp / max(1, loops))
                    for s in range(1, 11):
                        ang = (2.0 * math.pi * (s / 10.0)) * (1.0 if ccw_inner else -1.0)
                        nxt = (cx + troch_r * math.cos(ang), fy + troch_r * math.sin(ang), z)
                        add_seg("cut", prev, nxt, feed=feed_rough, pass_role="rough")
                        prev = nxt
                add_seg("rapid", prev, (prev[0], prev[1], safe_z))

        # 槽侧壁全刃顺/逆铣精修 + 切向重叠 + 独立精修进给 + 可选 G41/G42 刀补 + 弹簧光刀
        if op.anti_witness_mark:
            fin_half_w = max(0.2, (slot_w - d) / 2.0)
            fin_half_l = max(0.5, (slot_len - d) / 2.0)
            # 槽端圆角必须按设计 corner_radius 走真实圆弧（腰形槽 corner_radius=槽宽/2 → 全圆端）：
            # 旧版精修环是纯矩形 → 实际只切出「圆角=刀半径」的方头槽，与设计轮廓 / 仿真 liner 错位，
            # 槽端留残料或过切、liner 与切削面之间露锯齿。r_path = 设计圆角半径 − 刀半径 = 刀心圆弧半径。
            r_path = max(0.0, min(fin_half_w, fin_half_l, float(feature.corner_radius or 0.0) - r))
            use_round = bool(use_arcs and r_path >= 0.25)
            use_poly_round = bool((not use_arcs) and r_path >= 0.25)
            passes = 2 if op.spring_pass else 1
            comp_on = comp_dir_code if op.use_cutter_comp else None
            comp_off = "G40" if op.use_cutter_comp else None
            for pass_i in range(passes):
                p_feed = feed_spring if pass_i == 1 else feed_finish
                p_corner_feed = feed_spring if pass_i == 1 else feed_corner
                p_role = "spring" if pass_i == 1 else "finish"
                add_seg("rapid", (fx, fy, safe_z), (fx, fy, 2.0))
                add_seg("plunge", (fx, fy, 2.0), (fx, fy, z_bottom))
                add_seg("cut", (fx, fy, z_bottom), (fx, fy - fin_half_w, z_bottom), comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                prev = (fx, fy - fin_half_w, z_bottom)
                if use_poly_round:
                    # 控制器禁用 G02/G03（use_arcs=False）时，仍按弦高自适应离散圆角，绝不退回直角方头槽
                    n_q = max(4, arc_segment_count(r_path, math.pi / 2.0))
                    if ccw_inner:
                        corners = [
                            (fx + fin_half_l - r_path, fy - fin_half_w + r_path, -math.pi / 2.0, math.pi / 2.0),
                            (fx + fin_half_l - r_path, fy + fin_half_w - r_path, 0.0, math.pi / 2.0),
                            (fx - fin_half_l + r_path, fy + fin_half_w - r_path, math.pi / 2.0, math.pi / 2.0),
                            (fx - fin_half_l + r_path, fy - fin_half_w + r_path, math.pi, math.pi / 2.0),
                        ]
                        ov_pt = (fx + min(2.5, max(0.3, fin_half_l - r_path) * 0.5), fy - fin_half_w, z_bottom)
                    else:
                        corners = [
                            (fx - fin_half_l + r_path, fy - fin_half_w + r_path, -math.pi / 2.0, -math.pi / 2.0),
                            (fx - fin_half_l + r_path, fy + fin_half_w - r_path, -math.pi, -math.pi / 2.0),
                            (fx + fin_half_l - r_path, fy + fin_half_w - r_path, -math.pi * 1.5, -math.pi / 2.0),
                            (fx + fin_half_l - r_path, fy - fin_half_w + r_path, -math.pi * 2.0, -math.pi / 2.0),
                        ]
                        ov_pt = (fx - min(2.5, max(0.3, fin_half_l - r_path) * 0.5), fy - fin_half_w, z_bottom)
                    for ccx_r, ccy_r, a0_r, sw_r in corners:
                        c_start = (ccx_r + r_path * math.cos(a0_r), ccy_r + r_path * math.sin(a0_r), z_bottom)
                        add_seg("cut", prev, c_start, feed=p_feed, pass_role=p_role)
                        prev = c_start
                        for k in range(1, n_q + 1):
                            ang = a0_r + sw_r * (k / n_q)
                            nxt = (ccx_r + r_path * math.cos(ang), ccy_r + r_path * math.sin(ang), z_bottom)
                            add_seg("cut", prev, nxt, feed=p_corner_feed, pass_role="corner")
                            prev = nxt
                    add_seg("cut", prev, ov_pt, feed=p_feed, pass_role=p_role)
                    prev = ov_pt
                elif use_round:
                    if ccw_inner:
                        p1 = (fx + fin_half_l - r_path, fy - fin_half_w, z_bottom)
                        p2 = (fx + fin_half_l, fy - fin_half_w + r_path, z_bottom)
                        p3 = (fx + fin_half_l, fy + fin_half_w - r_path, z_bottom)
                        p4 = (fx + fin_half_l - r_path, fy + fin_half_w, z_bottom)
                        p5 = (fx - fin_half_l + r_path, fy + fin_half_w, z_bottom)
                        p6 = (fx - fin_half_l, fy + fin_half_w - r_path, z_bottom)
                        p7 = (fx - fin_half_l, fy - fin_half_w + r_path, z_bottom)
                        p8 = (fx - fin_half_l + r_path, fy - fin_half_w, z_bottom)
                        ov_pt = (fx + min(2.5, max(0.3, fin_half_l - r_path) * 0.5), fy - fin_half_w, z_bottom)
                        add_seg("cut", prev, p1, feed=p_feed, pass_role=p_role)
                        add_seg("arc_ccw", p1, p2, i_off=0.0, j_off=r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p2, p3, feed=p_feed, pass_role=p_role)
                        add_seg("arc_ccw", p3, p4, i_off=-r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p4, p5, feed=p_feed, pass_role=p_role)
                        add_seg("arc_ccw", p5, p6, i_off=0.0, j_off=-r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p6, p7, feed=p_feed, pass_role=p_role)
                        add_seg("arc_ccw", p7, p8, i_off=r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p8, ov_pt, feed=p_feed, pass_role=p_role)
                        prev = ov_pt
                    else:
                        p1 = (fx - fin_half_l + r_path, fy - fin_half_w, z_bottom)
                        p2 = (fx - fin_half_l, fy - fin_half_w + r_path, z_bottom)
                        p3 = (fx - fin_half_l, fy + fin_half_w - r_path, z_bottom)
                        p4 = (fx - fin_half_l + r_path, fy + fin_half_w, z_bottom)
                        p5 = (fx + fin_half_l - r_path, fy + fin_half_w, z_bottom)
                        p6 = (fx + fin_half_l, fy + fin_half_w - r_path, z_bottom)
                        p7 = (fx + fin_half_l, fy - fin_half_w + r_path, z_bottom)
                        p8 = (fx + fin_half_l - r_path, fy - fin_half_w, z_bottom)
                        ov_pt = (fx - min(2.5, max(0.3, fin_half_l - r_path) * 0.5), fy - fin_half_w, z_bottom)
                        add_seg("cut", prev, p1, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p1, p2, i_off=0.0, j_off=r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p2, p3, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p3, p4, i_off=r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p4, p5, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p5, p6, i_off=0.0, j_off=-r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p6, p7, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p7, p8, i_off=-r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p8, ov_pt, feed=p_feed, pass_role=p_role)
                        prev = ov_pt
                else:
                    loop_pts = (
                        [
                            (fx + fin_half_l, fy - fin_half_w, z_bottom),
                            (fx + fin_half_l, fy + fin_half_w, z_bottom),
                            (fx - fin_half_l, fy + fin_half_w, z_bottom),
                            (fx - fin_half_l, fy - fin_half_w, z_bottom),
                            (fx + 2.0, fy - fin_half_w, z_bottom),
                        ]
                        if ccw_inner
                        else [
                            (fx - fin_half_l, fy - fin_half_w, z_bottom),
                            (fx - fin_half_l, fy + fin_half_w, z_bottom),
                            (fx + fin_half_l, fy + fin_half_w, z_bottom),
                            (fx + fin_half_l, fy - fin_half_w, z_bottom),
                            (fx - 2.0, fy - fin_half_w, z_bottom),
                        ]
                    )
                    for p in loop_pts:
                        add_seg("cut", prev, p, feed=p_feed, pass_role=p_role)
                        prev = p
                add_seg("cut", prev, (fx, fy, z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                add_seg("rapid", (fx, fy, z_bottom), (fx, fy, safe_z))
        return segs

    if op.op_type in ("pocket_adaptive", "slot_mill"):
        # 带岛（型腔内凸台）型腔：Shapely 轮廓并行环切，刀心必须避开凸台外扩刀半径+0.3 的禁区
        if op.op_type == "pocket_adaptive" and HAS_SHAPELY:
            try:
                _pkt_pts = [(float(p[0]) - ox, float(p[1]) - oy) for p in _skip_outline_points(feature)]
                if len(_pkt_pts) >= 3:
                    _pkt_geom = ShapelyPolygon(_pkt_pts)
                    if not _pkt_geom.is_valid:
                        _pkt_geom = _pkt_geom.buffer(0)
                    _isle_geoms = []
                    for _bf in part.features:
                        if not _bf.enabled or _bf.type != "boss":
                            continue
                        _bpts = [(float(p[0]) - ox, float(p[1]) - oy) for p in _skip_outline_points(_bf)]
                        if len(_bpts) < 3:
                            continue
                        _bg = ShapelyPolygon(_bpts)
                        if not _bg.is_valid:
                            _bg = _bg.buffer(0)
                        if _bg.area > 0.01 and _pkt_geom.intersects(_bg):
                            _isle_geoms.append(_bg)
                    if _isle_geoms:
                        _allowed = _pkt_geom.buffer(-(d / 2.0) - 0.05, join_style="round", quad_segs=round_quad_segs(d / 2.0 + 0.05))
                        for _ig in _isle_geoms:
                            _allowed = _allowed.difference(_ig.buffer(d / 2.0 + 0.3, join_style="round", quad_segs=round_quad_segs(d / 2.0 + 0.3)))
                        if _allowed.is_empty or _allowed.area < 0.05:
                            op.status = "error"
                            op.messages.append("型腔内有凸台岛，避让后没有可下刀空间 → 请改小刀或调整凸台/型腔尺寸。")
                            return segs
                        _rings: list[list[tuple[float, float]]] = []
                        _cr = _allowed
                        _step = max(1.0, float(ae))
                        for _k in range(40):
                            if _cr.is_empty:
                                break
                            _polys = [g for g in (list(_cr.geoms) if hasattr(_cr, "geoms") else [_cr]) if g.geom_type == "Polygon"]
                            for _pg in _polys:
                                if _pg.is_empty:
                                    continue
                                _rg0 = list(_pg.exterior.coords)[:-1]
                                if len(_rg0) >= 3:
                                    _rings.append(_rg0)
                                for _intr in _pg.interiors:
                                    _rg1 = list(_intr.coords)[:-1]
                                    if len(_rg1) >= 3:
                                        _rings.append(_rg1)
                            if _cr.area < 0.2:
                                break
                            _cr = _cr.buffer(-_step, join_style="round", quad_segs=round_quad_segs(_step))
                        if _rings:
                            _p0 = _allowed.representative_point()
                            _p0x, _p0y = float(_p0.x), float(_p0.y)
                            _zs2 = _depth_layer_zs(z_bottom, ap)
                            layers = len(_zs2)
                            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (_p0x, _p0y, safe_z))
                            add_seg("rapid", (_p0x, _p0y, safe_z), (_p0x, _p0y, 2.0))
                            _cur_xy2 = (_p0x, _p0y)
                            for li in range(1, layers + 1):
                                z = _zs2[li - 1]
                                z_prev = 2.0 if li == 1 else _zs2[li - 2]
                                if li > 1:
                                    add_seg("rapid", (_cur_xy2[0], _cur_xy2[1], safe_z), (_p0x, _p0y, safe_z))
                                    add_seg("rapid", (_p0x, _p0y, safe_z), (_p0x, _p0y, z_prev + 0.6))
                                _clr = _allowed.boundary.distance(_p0)
                                _rr = min(d * 0.35, max(0.0, _clr - 0.2))
                                if use_arcs and _rr >= 0.4:
                                    add_seg("plunge", (_p0x, _p0y, z_prev), (_p0x + _rr, _p0y, z_prev), feed=op.feed_z)
                                    emit_full_circle(_p0x, _p0y, _rr, z_prev, z, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                                    _cur_xy2 = (_p0x + _rr, _p0y)
                                else:
                                    add_seg("plunge", (_p0x, _p0y, z_prev), (_p0x, _p0y, z), feed=op.feed_z, pass_role="lead_in")
                                    _cur_xy2 = (_p0x, _p0y)
                                is_fin = li == layers
                                for _rp in _rings:
                                    # 每圈之间抬刀回安全高度再进下一圈：避免 lead 直线横穿中央凸台岛
                                    add_seg("rapid", (_cur_xy2[0], _cur_xy2[1], z), (_cur_xy2[0], _cur_xy2[1], safe_z))
                                    _best_i = min(
                                        range(len(_rp)),
                                        key=lambda _i: (_rp[_i][0] - _cur_xy2[0]) ** 2 + (_rp[_i][1] - _cur_xy2[1]) ** 2,
                                    )
                                    _rrp = _rp[_best_i:] + _rp[:_best_i]
                                    _sx, _sy = _rrp[0]
                                    add_seg("rapid", (_cur_xy2[0], _cur_xy2[1], safe_z), (_sx, _sy, safe_z))
                                    add_seg("plunge", (_sx, _sy, safe_z), (_sx, _sy, z), feed=op.feed_z, pass_role="lead_in")
                                    for _pi in range(len(_rrp)):
                                        _q1 = _rrp[_pi]
                                        _q2 = _rrp[(_pi + 1) % len(_rrp)]
                                        add_seg("cut", (_q1[0], _q1[1], z), (_q2[0], _q2[1], z), feed=feed_finish if is_fin else feed_rough, pass_role="finish" if is_fin else "rough")
                                    _cur_xy2 = (_sx, _sy)
                            return segs
            except Exception:
                pass

        # 若为圆弧槽（带有中心弧线轨迹 engrave_strokes），严格沿弧线中心分层斜坡切入与顺逆往复铣槽，绝不把凹弧内侧误切空！
        if op.op_type == "slot_mill" and feature.engrave_strokes and len(feature.engrave_strokes[0]) >= 2:
            raw_curve = [(pt[0] - ox, pt[1] - oy) for pt in feature.engrave_strokes[0]]
            # 贯通槽：两端各超程 (刀半径 + 2mm)，保证槽壁真正导出到边界之外、不留端头毛刺
            if feature.span_axis in ("x", "y") and len(raw_curve) >= 2:
                _ps, _pe = raw_curve[0], raw_curve[-1]
                _dx, _dy = _pe[0] - _ps[0], _pe[1] - _ps[1]
                _plen = math.hypot(_dx, _dy)
                if _plen > 1e-6:
                    # 标准做法：贯通槽端部越界 = 刀半径（刀具中心走过端面，刀刃刚好清到端）
                    _over = d / 2.0 if op.overshoot_mm is None else max(0.0, min(50.0, op.overshoot_mm))
                    _ux, _uy = _dx / _plen, _dy / _plen
                    raw_curve = (
                        [(_ps[0] - _ux * _over, _ps[1] - _uy * _over)]
                        + raw_curve
                        + [(_pe[0] + _ux * _over, _pe[1] + _uy * _over)]
                    )
            slot_w = max(d, feature.width or d)
            side_off = max(0.0, (slot_w - d) / 2.0)
            n_layers = max(1, math.ceil(abs(z_bottom) / max(0.2, ap)))
            z_levels = [round(max(z_bottom, -k * ap), 3) for k in range(1, n_layers + 1)]
            if abs(z_levels[-1] - z_bottom) > 0.01:
                z_levels[-1] = round(z_bottom, 3)

            def _offset_curve(pts: list[tuple[float, float]], off: float) -> list[tuple[float, float]]:
                if abs(off) < 0.05 or len(pts) < 2:
                    return list(pts)
                out: list[tuple[float, float]] = []
                n_pts = len(pts)
                for idx, (px, py) in enumerate(pts):
                    p_prev = pts[max(0, idx - 1)]
                    p_next = pts[min(n_pts - 1, idx + 1)]
                    tx = p_next[0] - p_prev[0]
                    ty = p_next[1] - p_prev[1]
                    tlen = math.hypot(tx, ty)
                    if tlen < 1e-6:
                        out.append((px, py))
                    else:
                        nx, ny = -ty / tlen, tx / tlen
                        out.append((px + nx * off, py + ny * off))
                return out

            curve_start_xy = raw_curve[0]
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (curve_start_xy[0], curve_start_xy[1], safe_z))
            add_seg("rapid", (curve_start_xy[0], curve_start_xy[1], safe_z), (curve_start_xy[0], curve_start_xy[1], 2.0))
            cur_z = 2.0
            prev = (curve_start_xy[0], curve_start_xy[1], cur_z)
            for li, z_lvl in enumerate(z_levels):
                curve = raw_curve if li % 2 == 0 else list(reversed(raw_curve))
                p0 = curve[0]
                if li == 0:
                    add_seg("plunge", (p0[0], p0[1], cur_z), (p0[0], p0[1], 0.3), feed=max(op.feed_z * 2, 240), pass_role="ramp")
                    p1 = curve[1]
                    add_seg("cut", (p0[0], p0[1], 0.3), (p1[0], p1[1], z_lvl), feed=feed_ramp, pass_role="ramp")
                    add_seg("cut", (p1[0], p1[1], z_lvl), (p0[0], p0[1], z_lvl), feed=op.feed_xy, pass_role="rough")
                else:
                    p1 = curve[1]
                    add_seg("cut", (p0[0], p0[1], cur_z), (p1[0], p1[1], z_lvl), feed=feed_ramp, pass_role="ramp")
                    add_seg("cut", (p1[0], p1[1], z_lvl), (p0[0], p0[1], z_lvl), feed=op.feed_xy, pass_role="rough")
                prev = (p0[0], p0[1], z_lvl)
                for pt in curve[1:]:
                    nxt = (pt[0], pt[1], z_lvl)
                    add_seg("cut", prev, nxt, feed=op.feed_xy, pass_role="rough")
                    prev = nxt
                if side_off >= 0.12:
                    # 槽宽 > 刀径：只在中心线 + 两侧壁各走一刀会在槽中间留两道未削带（实机仿真会看到）。
                    # 必须按步距在整槽宽度上排满平行偏置交线（含 ±side_off 壁），蛇形往返逐条扫过去。
                    cover_step = max(0.02, min(ae, d * 0.80))
                    n_pass = max(1, int(math.ceil((2.0 * side_off) / cover_step)))
                    off_seq = [-side_off + (2.0 * side_off) * i / n_pass for i in range(n_pass + 1)]
                    off_seq = [o for o in off_seq if abs(o) > max(0.05, d * 0.10)]  # 中心线已走
                    reversed_first = li % 2 == 0
                    for oi, off in enumerate(off_seq):
                        oc = _offset_curve(raw_curve, off)
                        go_rev = reversed_first if oi % 2 == 0 else (not reversed_first)
                        if go_rev:
                            oc = list(reversed(oc))
                        add_seg("cut", prev, (oc[0][0], oc[0][1], z_lvl), feed=feed_lead_in, pass_role="lead_in")
                        prev = (oc[0][0], oc[0][1], z_lvl)
                        for pt in oc[1:]:
                            nxt = (pt[0], pt[1], z_lvl)
                            add_seg(
                                "cut", prev, nxt,
                                feed=feed_finish if oi == len(off_seq) - 1 else op.feed_xy,
                                pass_role="finish" if oi == len(off_seq) - 1 else "rough",
                            )
                            prev = nxt
                    # 退回当前端头中心线，避免下一层斜坡横穿弧口
                    end_center = raw_curve[-1] if li % 2 == 0 else raw_curve[0]
                    add_seg("cut", prev, (end_center[0], end_center[1], z_lvl), feed=feed_lead_in, pass_role="lead_in")
                    prev = (end_center[0], end_center[1], z_lvl)
                cur_z = z_lvl
            add_seg("rapid", (prev[0], prev[1], cur_z), (prev[0], prev[1], safe_z))
            return segs

        # ===== 自适应开粗（摆线清腔）：小切宽 + 摆线环逐行进给，恒定负荷 ===== 
        if (
            op.op_type == "pocket_adaptive"
            and getattr(feature, "pocket_strategy", "ring") == "adaptive"
            and HAS_SHAPELY
        ):
            _ad_done = False
            try:
                from shapely.geometry import LineString as _AdLine

                _ad_pts = [(float(p[0]) - ox, float(p[1]) - oy) for p in _skip_outline_points(feature)]
                if len(_ad_pts) >= 3:
                    _ad_poly = ShapelyPolygon(_ad_pts)
                    if not _ad_poly.is_valid:
                        _ad_poly = _ad_poly.buffer(0)
                    _ad_tool_r = d / 2.0
                    _ad_wall = feature.wall_finish_allowance if op.anti_witness_mark else 0.0
                    _ad_rough = _ad_poly.buffer(-(_ad_tool_r + _ad_wall), join_style="round", quad_segs=round_quad_segs(_ad_tool_r + _ad_wall))
                    _ad_fin_region = _ad_poly.buffer(-_ad_tool_r, join_style="round", quad_segs=round_quad_segs(_ad_tool_r))
                    if getattr(feature, "sketch_clipped", False):
                        # 与常规环切同一思路：sketch_clipped 裁出的工件边界是「开口」不是刀壁，
                        # 裁剪后轮廓贴到工件边界时，许可区并上
                        # 工件矩形 − (工件矩形 − 型腔).buffer(刀半径) → 刀心可到边界为止，但不越界。
                        from shapely.geometry import box as _sbox

                        _ad_rect = _sbox(-ox, -oy, part.length_x - ox, part.width_y - oy)
                        if _ad_poly.distance(_ad_rect.boundary) <= 1e-6:
                            _ad_keep = _ad_rect.difference(_ad_poly)
                            _ad_edge_open_fin = _ad_rect.difference(
                                _ad_keep.buffer(_ad_tool_r, join_style="round", quad_segs=round_quad_segs(_ad_tool_r))
                            )
                            _ad_edge_open_rough = (
                                _ad_rect.difference(
                                    _ad_keep.buffer(
                                        _ad_tool_r + _ad_wall,
                                        join_style="round",
                                        quad_segs=round_quad_segs(_ad_tool_r + _ad_wall),
                                    )
                                )
                                if _ad_wall > 1e-6
                                else _ad_edge_open_fin
                            )
                            _ad_rough = _ad_rough.union(_ad_edge_open_rough)
                            _ad_fin_region = _ad_fin_region.union(_ad_edge_open_fin)
                    _ad_loop_r = max(0.35, min(_ad_tool_r, 0.45 * d))
                    _ad_core = _ad_rough.buffer(-_ad_loop_r, join_style="round", quad_segs=max(8, round_quad_segs(_ad_loop_r)))

                    if (
                        not _ad_rough.is_empty
                        and _ad_rough.area > 0.05
                        and not _ad_core.is_empty
                        and _ad_core.area > 0.05
                    ):
                        _ad_minx, _ad_miny, _ad_maxx, _ad_maxy = _ad_core.bounds
                        _ad_adv = max(0.35, min(float(ae), 0.55 * d, 1.5))
                        _ad_row_step = max(0.5, min(1.6 * d, 1.5 * (_ad_loop_r + _ad_tool_r)))
                        _ad_nrows = max(1, int(math.ceil((_ad_maxy - _ad_miny) / _ad_row_step)) + 1)

                        _ad_rows: list[list[tuple[float, float]]] = []
                        for _ri in range(_ad_nrows):
                            _ry = (
                                (_ad_miny + _ad_maxy) / 2.0
                                if _ad_nrows == 1
                                else _ad_miny + (_ad_maxy - _ad_miny) * _ri / (_ad_nrows - 1)
                            )
                            _hit = _ad_core.intersection(_AdLine([(_ad_minx - 1.0, _ry), (_ad_maxx + 1.0, _ry)]))
                            if _hit.is_empty:
                                continue
                            _hits = list(_hit.geoms) if hasattr(_hit, "geoms") else [_hit]
                            _ints: list[tuple[float, float]] = []
                            for _hg in _hits:
                                if _hg.geom_type != "LineString":
                                    continue
                                _hx = [q[0] for q in _hg.coords]
                                if _hx and max(_hx) - min(_hx) >= 0.05:
                                    _ints.append((min(_hx), max(_hx)))
                            _ints.sort()
                            _centers: list[tuple[float, float]] = []
                            for _xa, _xb in _ints:
                                _span = _xb - _xa
                                if _span < 1e-3:
                                    _centers.append(((_xa + _xb) / 2.0, _ry))
                                else:
                                    _nc = max(2, int(math.ceil(_span / _ad_adv)) + 1)
                                    for _ci in range(_nc):
                                        _centers.append((_xa + _span * _ci / (_nc - 1), _ry))
                            if _centers:
                                _ad_rows.append(_centers)

                        if _ad_rows:
                            _ad_layers = max(1, int(math.ceil(abs(z_bottom) / ap)))
                            _ad_last: tuple[float, float, float] = (start_xy[0], start_xy[1], safe_z)
                            for _li in range(1, _ad_layers + 1):
                                _z = max(z_bottom, -_li * ap)
                                _zp = 0.3 if _li == 1 else max(z_bottom, -(_li - 1) * ap)
                                for _centers in _ad_rows:
                                    _c0x, _c0y = _centers[0]
                                    _sx0 = _c0x + _ad_loop_r
                                    add_seg("rapid", _ad_last, (_sx0, _c0y, safe_z))
                                    add_seg("rapid", (_sx0, _c0y, safe_z), (_sx0, _c0y, _zp))
                                    emit_full_circle(_c0x, _c0y, _ad_loop_r, _zp, _z, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                                    _pcx = _c0x
                                    for _cx, _cy in _centers[1:]:
                                        add_seg(
                                            "cut",
                                            (_pcx + _ad_loop_r, _c0y, _z),
                                            (_cx + _ad_loop_r, _cy, _z),
                                            feed=feed_rough,
                                            pass_role="rough",
                                        )
                                        emit_full_circle(_cx, _cy, _ad_loop_r, _z, _z, ccw=ccw_inner, feed=feed_rough, pass_role="rough")
                                        _pcx = _cx
                                    _ad_last = (_pcx + _ad_loop_r, _c0y, _z)
                                    add_seg("rapid", _ad_last, (_ad_last[0], _ad_last[1], safe_z))
                                    _ad_last = (_ad_last[0], _ad_last[1], safe_z)

                            # 最后一层沿允许边界绕一圈精修（去掉 wall_finish_allowance 余量）
                            _ad_fin_polys = (
                                list(_ad_fin_region.geoms)
                                if hasattr(_ad_fin_region, "geoms")
                                else [_ad_fin_region]
                            )
                            _ad_fin_polys = [g for g in _ad_fin_polys if g is not None and g.geom_type == "Polygon"]
                            if _ad_fin_polys:
                                _ad_fin_poly = max(_ad_fin_polys, key=lambda g: g.area)
                                _ad_fc = [(float(q[0]), float(q[1])) for q in list(_ad_fin_poly.exterior.coords)[:-1]]
                                if len(_ad_fc) >= 3:
                                    add_seg("rapid", _ad_last, (_ad_fc[0][0], _ad_fc[0][1], safe_z))
                                    add_seg("rapid", (_ad_fc[0][0], _ad_fc[0][1], safe_z), (_ad_fc[0][0], _ad_fc[0][1], z_bottom))
                                    for _fi in range(len(_ad_fc)):
                                        _fp1 = _ad_fc[_fi]
                                        _fp2 = _ad_fc[(_fi + 1) % len(_ad_fc)]
                                        add_seg(
                                            "cut",
                                            (_fp1[0], _fp1[1], z_bottom),
                                            (_fp2[0], _fp2[1], z_bottom),
                                            feed=feed_finish,
                                            pass_role="finish",
                                        )
                                    _ad_last = (_ad_fc[0][0], _ad_fc[0][1], z_bottom)
                            _ad_done = True
            except Exception:
                _ad_done = False

            if _ad_done:
                return segs
            op.messages.append("自适应摆线开粗空间不足（刀具偏大 / 型腔偏窄）→ 已回退常规环切。")
            if "自适应摆线开粗" in (op.strategy_desc or ""):
                op.strategy_desc = op.strategy_desc.replace("【自适应摆线开粗】", "【常规环切·自适应空间不足已回退】")

        # 若为六边形 / 自由多边形草图切除型腔，按真实多边形轮廓向内偏置生成同心环切与精修刀路（绝不切成矩形！）
        if feature.polygon_points and len(feature.polygon_points) >= 3:
            poly_local = [(pt[0] - ox, pt[1] - oy) for pt in feature.polygon_points]
            cx_p = sum(p[0] for p in poly_local) / len(poly_local)
            cy_p = sum(p[1] for p in poly_local) / len(poly_local)
            # 统一顶点绕序与顺/逆铣方向一致
            area2 = sum(
                poly_local[i][0] * poly_local[(i + 1) % len(poly_local)][1]
                - poly_local[(i + 1) % len(poly_local)][0] * poly_local[i][1]
                for i in range(len(poly_local))
            )
            if (ccw_inner and area2 < 0) or (not ccw_inner and area2 > 0):
                poly_local.reverse()

            # 计算中心到各顶点最小距离，按刀具半径向内缩进生成安全多边形切削边界
            min_rad = min(math.hypot(p[0] - cx_p, p[1] - cy_p) for p in poly_local)
            tool_r = d / 2.0
            # 用 Shapely 真·等距内缩（buffer(-刀半径)）；旧版“向质心等比缩放”只对正多边形近似成立，
            # 对圆角矩形/不规则多边形会过切或欠切。
            _center_region = None
            try:
                _pp = ShapelyPolygon(poly_local)
                if not _pp.is_valid:
                    _pp = _pp.buffer(0)
                _pp = shapely_orient(_pp, sign=1.0 if ccw_inner else -1.0)
                _cr = _pp.buffer(-tool_r, join_style="round", quad_segs=round_quad_segs(tool_r))
                if getattr(feature, "sketch_clipped", False):
                    # sketch_clipped 裁出的工件边界是「开口」不是刀壁：若把裁剪直边也当墙
                    # 做 buffer(-刀半径)，圆弧与边界相交处的内尖角刀半径进不去 → 留残料。
                    # 仅当裁剪后轮廓确实贴到工件边界时，启用边界开口许可区：
                    # 工件矩形内「到保留材料 (矩形 − 型腔) 的距离 ≥ 刀半径」的点；
                    # 刀心可到边界为止，但不越过边界，也不啃伤型腔外的材料。
                    from shapely.geometry import box as _sbox

                    _rect_local = _sbox(-ox, -oy, part.length_x - ox, part.width_y - oy)
                    if _pp.distance(_rect_local.boundary) <= 1e-6:
                        _keep_mat = _rect_local.difference(_pp)
                        _edge_open = _rect_local.difference(
                            _keep_mat.buffer(tool_r, join_style="round", quad_segs=round_quad_segs(tool_r))
                        )
                        _cr = _cr.union(_edge_open)
                if _cr.geom_type == "MultiPolygon":
                    _cr = max(_cr.geoms, key=lambda g: g.area)
                if not _cr.is_empty:
                    _center_region = _cr
                    outer_poly = [(float(x), float(y)) for x, y in list(_cr.exterior.coords)[:-1]]
            except Exception:
                _center_region = None
            if _center_region is None:
                inset_ratio = max(0.18, (min_rad - tool_r) / max(min_rad, 0.5))
                outer_poly = [
                    (cx_p + (p[0] - cx_p) * inset_ratio, cy_p + (p[1] - cy_p) * inset_ratio)
                    for p in poly_local
                ]
            layers = max(1, math.ceil(abs(z_bottom) / ap))
            _anchor = (cx_p, cy_p)
            if _center_region is not None:
                _arp = _center_region.representative_point()
                _anchor = (float(_arp.x), float(_arp.y))
            _ax, _ay = _anchor

            # 用刀具半径得到刀心允许区域 P⊖r；按 ≤吃刀量(ae) 逐圈向内侵蚀直到为空。
            # 每层的所有 Polygon 分量与内环都要输出（不能只取最大一块/只取外环，否则会大面积漏切）。
            _ring_levels: list[list[list[tuple[float, float]]]] = []
            if _center_region is not None:
                _cur_geom = _center_region
                # 步距 ≤ 吃刀量 ae，且 ≤ 刀半径（0.5d），保证相邻两圈扫掠重叠，不留环间残带
                _ring_step = max(0.4, min(float(ae), d * 0.5))
                for _ in range(300):
                    if _cur_geom.is_empty:
                        break
                    _glist = list(_cur_geom.geoms) if hasattr(_cur_geom, "geoms") else [_cur_geom]
                    _lvl_rings: list[list[tuple[float, float]]] = []
                    for _pg in _glist:
                        if _pg.geom_type != "Polygon" or _pg.is_empty:
                            continue
                        _ext = [(float(x), float(y)) for x, y in list(_pg.exterior.coords)[:-1]]
                        if len(_ext) >= 3:
                            _lvl_rings.append(_ext)
                        for _intr in _pg.interiors:
                            _ic = [(float(x), float(y)) for x, y in list(_intr.coords)[:-1]]
                            if len(_ic) >= 3:
                                _lvl_rings.append(_ic)
                    if _lvl_rings:
                        _ring_levels.append(_lvl_rings)
                    _cur_geom = _cur_geom.buffer(-_ring_step, join_style="round", quad_segs=round_quad_segs(_ring_step))
            else:
                _ring_levels = [[[(float(x), float(y)) for x, y in outer_poly]]]

            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (_ax, _ay, safe_z))
            add_seg("rapid", (_ax, _ay, safe_z), (_ax, _ay, 2.0))

            _anchor_clr = 0.0
            if _center_region is not None:
                _anchor_clr = float(_center_region.boundary.distance(ShapelyPoint(_ax, _ay)))

            for li in range(1, layers + 1):
                z = max(z_bottom, -li * ap)
                z_prev = 0.3 if li == 1 else max(z_bottom, -(li - 1) * ap)
                if _anchor_clr > 0.15:
                    ramp_r = min(max(0.4, _anchor_clr * 0.5), max(0.5, d * 0.35))
                else:
                    ramp_r = min(max(0.4, (min_rad - tool_r) * 0.35), max(0.5, d * 0.35))
                if op.ramp_angle_deg is not None and op.ramp_angle_deg > 0:
                    _ang = math.radians(max(0.5, min(45.0, float(op.ramp_angle_deg))))
                    _want_r = abs(z_prev - z) / (2.0 * math.pi * math.tan(_ang))
                    ramp_r = max(0.3, min(max(0.5, max(0.5, _anchor_clr) * 0.85), _want_r))
                if _anchor_clr > 0.15:
                    ramp_r = min(ramp_r, max(0.15, _anchor_clr * 0.8))
                if li == 1:
                    add_seg("plunge", (_ax, _ay, 2.0), (_ax, _ay, z_prev), feed=max(op.feed_z * 2, 240))
                else:
                    add_seg("rapid", (_ax, _ay, safe_z), (_ax, _ay, z_prev + 0.6))
                add_seg("plunge", (_ax, _ay, z_prev), (_ax + ramp_r, _ay, z_prev))
                if use_arcs:
                    emit_full_circle(_ax, _ay, ramp_r, z_prev, z, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                else:
                    prev_h = (_ax + ramp_r, _ay, z_prev)
                    dsign = 1.0 if ccw_inner else -1.0
                    for s in range(1, 25):
                        t = s / 24.0
                        ang = dsign * 2.0 * math.pi * t
                        nxt_h = (_ax + ramp_r * math.cos(ang), _ay + ramp_r * math.sin(ang), z_prev + (z - z_prev) * t)
                        add_seg("helix", prev_h, nxt_h, feed=feed_ramp, pass_role="ramp")
                        prev_h = nxt_h

                cur_xy = (_ax + ramp_r, _ay)
                cur_z = z
                # 从最内圈往外走：每圈之间抬刀走安全高度，避免横向连接线横穿未切区。
                for _lvi, _level in enumerate(reversed(_ring_levels)):
                    is_outer = _lvi == len(_ring_levels) - 1
                    is_fin = is_outer and li == layers
                    r_feed = feed_finish if is_fin else feed_rough
                    r_role = "finish" if is_fin else "rough"
                    for ring_pts in _level:
                        if len(ring_pts) < 3:
                            continue
                        _sx, _sy = ring_pts[0]
                        add_seg("rapid", (cur_xy[0], cur_xy[1], cur_z), (_sx, _sy, safe_z))
                        add_seg("rapid", (_sx, _sy, safe_z), (_sx, _sy, 2.0))
                        add_seg("plunge", (_sx, _sy, 2.0), (_sx, _sy, z), feed=op.feed_z, pass_role="lead_in")
                        for pi in range(len(ring_pts)):
                            p1 = ring_pts[pi]
                            p2 = ring_pts[(pi + 1) % len(ring_pts)]
                            add_seg("cut", (p1[0], p1[1], z), (p2[0], p2[1], z), feed=r_feed, pass_role=r_role)
                        cur_xy = (_sx, _sy)
                        add_seg("rapid", (_sx, _sy, z), (_sx, _sy, safe_z))
                        cur_z = safe_z
                add_seg("rapid", (cur_xy[0], cur_xy[1], cur_z), (_ax, _ay, safe_z))

            # 覆盖自检（按刀半径扫掠）：若仍有残料，自动补点（圆刀半径覆盖）清掉，避免任何“漏一小块”
            if HAS_SHAPELY and segs:
                try:
                    from shapely.geometry import LineString as _LineString
                    from shapely.ops import unary_union as _unary_union

                    def _sweep_cover() -> object:
                        _ls = []
                        _seen = set()  # 各 Z 层刀路 XY 通常相同 → 去重后 union 从 20k+ 段降到几百段
                        for _sg in segs:
                            if _sg.kind in ("cut", "plunge", "helix"):
                                _key = (_sg.kind, _sg.x1, _sg.y1, _sg.x2, _sg.y2)
                                if _key in _seen:
                                    continue
                                _seen.add(_key)
                                _ls.append(_LineString([(_sg.x1, _sg.y1), (_sg.x2, _sg.y2)]))
                            elif _sg.kind in ("arc_ccw", "arc_cw"):
                                _key = (_sg.kind, _sg.x1, _sg.y1, _sg.x2, _sg.y2, _sg.i or 0.0, _sg.j or 0.0)
                                if _key in _seen:
                                    continue
                                _seen.add(_key)
                                _cx = _sg.x1 + (_sg.i or 0.0)
                                _cy = _sg.y1 + (_sg.j or 0.0)
                                _a1 = math.atan2(_sg.y1 - _cy, _sg.x1 - _cx)
                                _a2 = math.atan2(_sg.y2 - _cy, _sg.x2 - _cx)
                                if _sg.kind == "arc_ccw":
                                    while _a2 < _a1:
                                        _a2 += 2.0 * math.pi
                                else:
                                    while _a2 > _a1:
                                        _a2 -= 2.0 * math.pi
                                _rr = math.hypot(_sg.x1 - _cx, _sg.y1 - _cy)
                                _ls.append(_LineString([
                                    (_cx + _rr * math.cos(_a1 + (_a2 - _a1) * k / 24.0),
                                     _cy + _rr * math.sin(_a1 + (_a2 - _a1) * k / 24.0)) for k in range(25)
                                ]))
                        if not _ls:
                            return None
                        return _unary_union(_ls).buffer(tool_r)

                    _cov = _sweep_cover()
                    if _cov is not None:
                        _left_geom = _pp.difference(_cov)
                        _thr = max(0.25, _pp.area * 0.002)
                        for _round in range(4):
                            if _left_geom.is_empty or _left_geom.area <= _thr:
                                break
                            _parts = list(_left_geom.geoms) if hasattr(_left_geom, "geoms") else [_left_geom]
                            _pts: list[tuple[float, float]] = []
                            for _pg2 in _parts:
                                if _pg2.geom_type != "Polygon" or _pg2.area <= 0.02:
                                    continue
                                _rp2 = _pg2.representative_point()
                                _pts.append((float(_rp2.x), float(_rp2.y)))
                            if not _pts:
                                break
                            _zs = [max(z_bottom, -li2 * ap) for li2 in range(1, layers + 1)]
                            _last = (_ax, _ay, safe_z)
                            for _cxp, _cyp in _pts:
                                for _zc in _zs:
                                    add_seg("rapid", _last, (_cxp, _cyp, safe_z))
                                    add_seg("rapid", (_cxp, _cyp, safe_z), (_cxp, _cyp, 2.0))
                                    add_seg("plunge", (_cxp, _cyp, 2.0), (_cxp, _cyp, _zc), feed=op.feed_z, pass_role="lead_in")
                                    add_seg("rapid", (_cxp, _cyp, _zc), (_cxp, _cyp, safe_z))
                                    _last = (_cxp, _cyp, safe_z)
                            _cover_pts = _unary_union([_cov] + [ShapelyPoint(px2, py2).buffer(tool_r) for px2, py2 in _pts])
                            _left_geom = _pp.difference(_cover_pts)
                except Exception:
                    pass
            return segs


        wall_al = feature.wall_finish_allowance if op.anti_witness_mark else 0.0
        if op.op_type == "slot_mill":
            # 直槽：刀心轨迹只能铺 (槽宽 − 刀径)；原 max(d + 0.4) 的夹取会把窄槽撑大 → 实际切出来比设计宽一圈
            pw = max(0.2, (feature.length or 30.0) - d - wall_al * 2.0)
            ph = max(0.2, (feature.width or 20.0) - d - wall_al * 2.0)
        else:
            pw = max(d + 0.4, (feature.length or 30.0) - d - wall_al * 2.0)
            ph = max(d + 0.4, (feature.width or 20.0) - d - wall_al * 2.0)
        half_w = max(0.2, pw / 2.0)
        half_h = max(0.2, ph / 2.0)
        layers = max(1, math.ceil(abs(z_bottom) / ap))
        add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (fx, fy, safe_z))
        add_seg("rapid", (fx, fy, safe_z), (fx, fy, 2.0))
        for li in range(1, layers + 1):
            z = max(z_bottom, -li * ap)
            z_prev = 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)
            ramp_r = min(half_w * 0.45, half_h * 0.45, max(0.5, d * 0.35))
            if op.ramp_angle_deg is not None and op.ramp_angle_deg > 0:
                _ang = math.radians(max(0.5, min(45.0, float(op.ramp_angle_deg))))
                _want_r = abs(z_prev - z) / (2.0 * math.pi * math.tan(_ang))
                ramp_r = max(0.3, min(max(0.5, min(half_w, half_h) * 0.9), _want_r))
            if li > 1:
                add_seg("rapid", (fx, fy, safe_z), (fx, fy, z_prev + 1.0))
            add_seg("plunge", (fx, fy, z_prev + (0.5 if li == 1 else 1.0)), (fx + ramp_r, fy, z_prev))
            if use_arcs:
                emit_full_circle(fx, fy, ramp_r, z_prev, z, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                prev = (fx + ramp_r, fy, z)
            else:
                prev = (fx + ramp_r, fy, z_prev)
                dir_sign = 1.0 if ccw_inner else -1.0
                for s in range(1, 9):
                    ang = dir_sign * 2.0 * math.pi * (s / 8.0)
                    zz = z_prev - (z_prev - z) * (s / 8.0)
                    nxt = (fx + ramp_r * math.cos(ang), fy + ramp_r * math.sin(ang), zz)
                    add_seg("helix", prev, nxt, feed=feed_ramp, pass_role="ramp")
                    prev = nxt
            rings = max(1, int(math.ceil(max(half_w, half_h) / ae)))
            for ri in range(1, rings + 1):
                ratio = ri / rings
                rw = half_w * ratio
                rh = half_h * ratio
                # 粗切环的角半径必须与最终精修轮廓一致（扣刀半径后）：
                # 以前用固定 rc（~0.3d）给粗切环导圆角，而最后精修按实际 corner_radius 走；
                # 两者不一致时，最后一步到四角会突然按矩形补切一大块（卡刀/吃刀突增）。
                _fin_w = max(0.3, ((feature.length or 30.0) - d) / 2.0)
                _fin_h = max(0.3, ((feature.width or 20.0) - d) / 2.0)
                _r_corner_c = max(0.0, min(_fin_w, _fin_h, (feature.corner_radius or 0.0) - r))
                rc = min(rw, rh, max(0.0, _r_corner_c - wall_al) * ratio)
                if use_arcs and rc >= 0.45:
                    if ccw_inner:
                        c1 = (fx - rw + rc, fy - rh, z)
                        c2 = (fx + rw - rc, fy - rh, z)
                        c3 = (fx + rw, fy - rh + rc, z)
                        c4 = (fx + rw, fy + rh - rc, z)
                        c5 = (fx + rw - rc, fy + rh, z)
                        c6 = (fx - rw + rc, fy + rh, z)
                        c7 = (fx - rw, fy + rh - rc, z)
                        c8 = (fx - rw, fy - rh + rc, z)
                        add_seg("cut", prev, c1, feed=feed_lead_in, pass_role="lead_in")
                        add_seg("cut", c1, c2, feed=feed_rough, pass_role="rough")
                        add_seg("arc_ccw", c2, c3, i_off=0.0, j_off=rc, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c3, c4, feed=feed_rough, pass_role="rough")
                        add_seg("arc_ccw", c4, c5, i_off=-rc, j_off=0.0, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c5, c6, feed=feed_rough, pass_role="rough")
                        add_seg("arc_ccw", c6, c7, i_off=0.0, j_off=-rc, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c7, c8, feed=feed_rough, pass_role="rough")
                        add_seg("arc_ccw", c8, c1, i_off=rc, j_off=0.0, feed=feed_rough, pass_role="rough")
                        prev = c1
                    else:
                        c1 = (fx + rw - rc, fy - rh, z)
                        c2 = (fx - rw + rc, fy - rh, z)
                        c3 = (fx - rw, fy - rh + rc, z)
                        c4 = (fx - rw, fy + rh - rc, z)
                        c5 = (fx - rw + rc, fy + rh, z)
                        c6 = (fx + rw - rc, fy + rh, z)
                        c7 = (fx + rw, fy + rh - rc, z)
                        c8 = (fx + rw, fy - rh + rc, z)
                        add_seg("cut", prev, c1, feed=feed_lead_in, pass_role="lead_in")
                        add_seg("cut", c1, c2, feed=feed_rough, pass_role="rough")
                        add_seg("arc_cw", c2, c3, i_off=0.0, j_off=rc, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c3, c4, feed=feed_rough, pass_role="rough")
                        add_seg("arc_cw", c4, c5, i_off=rc, j_off=0.0, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c5, c6, feed=feed_rough, pass_role="rough")
                        add_seg("arc_cw", c6, c7, i_off=0.0, j_off=-rc, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c7, c8, feed=feed_rough, pass_role="rough")
                        add_seg("arc_cw", c8, c1, i_off=-rc, j_off=0.0, feed=feed_rough, pass_role="rough")
                        prev = c1
                else:
                    corners = (
                        [
                            (fx - rw, fy - rh, z),
                            (fx + rw, fy - rh, z),
                            (fx + rw, fy + rh, z),
                            (fx - rw, fy + rh, z),
                            (fx - rw, fy - rh, z),
                        ]
                        if ccw_inner
                        else [
                            (fx - rw, fy - rh, z),
                            (fx - rw, fy + rh, z),
                            (fx + rw, fy + rh, z),
                            (fx + rw, fy - rh, z),
                            (fx - rw, fy - rh, z),
                        ]
                    )
                    add_seg("cut", prev, corners[0], feed=feed_rough, pass_role="rough")
                    for c_idx in range(len(corners) - 1):
                        add_seg("cut", corners[c_idx], corners[c_idx + 1], feed=feed_rough, pass_role="rough")
                    prev = corners[-1]
            add_seg("rapid", prev, (prev[0], prev[1], safe_z))
            if li < layers:
                add_seg("rapid", (prev[0], prev[1], safe_z), (fx, fy, safe_z))

        # 降接刀纹精加工（四合一）：全刃侧铣 + 90°原生圆弧切入/切出 + 真实内圆角 G02/G03 拐角减速 + 2.5mm切向重叠 + 独立精修进给 + 可选弹簧光刀
        if op.anti_witness_mark:
            fin_w = max(0.3, ((feature.length or 30.0) - d) / 2.0)
            fin_h = max(0.3, ((feature.width or 20.0) - d) / 2.0)
            # 内圆角中心轨迹半径（R_corner - R_tool）：若 > 0.25mm 则输出真实 G03/G02 圆角并自动启用拐角减速 feed_corner！
            r_path = max(0.0, min(fin_w, fin_h, (feature.corner_radius or 0.0) - r))
            arc_r = min(2.5, fin_h * 0.42, fin_w * 0.42)
            passes = 2 if op.spring_pass else 1
            comp_on = comp_dir_code if op.use_cutter_comp else None
            comp_off = "G40" if op.use_cutter_comp else None
            arc_kind = "arc_ccw" if ccw_inner else "arc_cw"

            for pass_i in range(passes):
                p_feed = feed_spring if pass_i == 1 else feed_finish
                p_corner_feed = feed_spring if pass_i == 1 else feed_corner
                p_role = "spring" if pass_i == 1 else "finish"

                add_seg("rapid", (fx, fy, safe_z), (fx, fy, 2.0))
                add_seg("plunge", (fx, fy, 2.0), (fx, fy, z_bottom))

                wall_entry = (fx, fy - fin_h, z_bottom)
                if ccw_inner:
                    # 逆时针（M03 顺铣内壁 / M04 逆铣内壁）
                    entry_start = (fx - arc_r, fy - fin_h + arc_r, z_bottom)
                    add_seg("cut", (fx, fy, z_bottom), entry_start, comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                    if use_arcs and arc_r >= 0.4:
                        add_seg("arc_ccw", entry_start, wall_entry, i_off=arc_r, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                    else:
                        add_seg("cut", entry_start, wall_entry, feed=feed_lead_in, pass_role="lead_in")

                    if use_arcs and r_path >= 0.25:
                        # 带真实内圆角 G03 + 拐角自动减速的顺滑闭合精修轮廓
                        p1 = (fx + fin_w - r_path, fy - fin_h, z_bottom)
                        p2 = (fx + fin_w, fy - fin_h + r_path, z_bottom)
                        p3 = (fx + fin_w, fy + fin_h - r_path, z_bottom)
                        p4 = (fx + fin_w - r_path, fy + fin_h, z_bottom)
                        p5 = (fx - fin_w + r_path, fy + fin_h, z_bottom)
                        p6 = (fx - fin_w, fy + fin_h - r_path, z_bottom)
                        p7 = (fx - fin_w, fy - fin_h + r_path, z_bottom)
                        p8 = (fx - fin_w + r_path, fy - fin_h, z_bottom)
                        ov_pt = (fx + min(2.5, max(0.3, fin_w - r_path) * 0.5), fy - fin_h, z_bottom)
                        add_seg("cut", wall_entry, p1, feed=p_feed, pass_role=p_role)
                        add_seg(arc_kind, p1, p2, i_off=0.0, j_off=r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p2, p3, feed=p_feed, pass_role=p_role)
                        add_seg(arc_kind, p3, p4, i_off=-r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p4, p5, feed=p_feed, pass_role=p_role)
                        add_seg(arc_kind, p5, p6, i_off=0.0, j_off=-r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p6, p7, feed=p_feed, pass_role=p_role)
                        add_seg(arc_kind, p7, p8, i_off=r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p8, ov_pt, feed=p_feed, pass_role=p_role)
                        prev = ov_pt
                    else:
                        wall_pts = [
                            (fx + fin_w, fy - fin_h, z_bottom),
                            (fx + fin_w, fy + fin_h, z_bottom),
                            (fx - fin_w, fy + fin_h, z_bottom),
                            (fx - fin_w, fy - fin_h, z_bottom),
                            (fx + min(2.5, fin_w * 0.4), fy - fin_h, z_bottom),
                        ]
                        prev = wall_entry
                        for p in wall_pts:
                            add_seg("cut", prev, p, feed=p_feed, pass_role=p_role)
                            prev = p

                    exit_end = (prev[0] + arc_r, prev[1] + arc_r, z_bottom)
                    if use_arcs and arc_r >= 0.4:
                        add_seg("arc_ccw", prev, exit_end, i_off=0.0, j_off=arc_r, feed=feed_lead_in, pass_role="lead_in")
                    else:
                        add_seg("cut", prev, exit_end, feed=feed_lead_in, pass_role="lead_in")
                else:
                    # 顺时针（M03 逆铣内壁 / M04 顺铣内壁）：对称镜像切入、绕行与切出
                    entry_start = (fx + arc_r, fy - fin_h + arc_r, z_bottom)
                    add_seg("cut", (fx, fy, z_bottom), entry_start, comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                    if use_arcs and arc_r >= 0.4:
                        add_seg("arc_cw", entry_start, wall_entry, i_off=-arc_r, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                    else:
                        add_seg("cut", entry_start, wall_entry, feed=feed_lead_in, pass_role="lead_in")

                    if use_arcs and r_path >= 0.25:
                        p1 = (fx - fin_w + r_path, fy - fin_h, z_bottom)
                        p2 = (fx - fin_w, fy - fin_h + r_path, z_bottom)
                        p3 = (fx - fin_w, fy + fin_h - r_path, z_bottom)
                        p4 = (fx - fin_w + r_path, fy + fin_h, z_bottom)
                        p5 = (fx + fin_w - r_path, fy + fin_h, z_bottom)
                        p6 = (fx + fin_w, fy + fin_h - r_path, z_bottom)
                        p7 = (fx + fin_w, fy - fin_h + r_path, z_bottom)
                        p8 = (fx + fin_w - r_path, fy - fin_h, z_bottom)
                        ov_pt = (fx - min(2.5, max(0.3, fin_w - r_path) * 0.5), fy - fin_h, z_bottom)
                        add_seg("cut", wall_entry, p1, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p1, p2, i_off=0.0, j_off=r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p2, p3, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p3, p4, i_off=r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p4, p5, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p5, p6, i_off=0.0, j_off=-r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p6, p7, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p7, p8, i_off=-r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p8, ov_pt, feed=p_feed, pass_role=p_role)
                        prev = ov_pt
                    else:
                        wall_pts = [
                            (fx - fin_w, fy - fin_h, z_bottom),
                            (fx - fin_w, fy + fin_h, z_bottom),
                            (fx + fin_w, fy + fin_h, z_bottom),
                            (fx + fin_w, fy - fin_h, z_bottom),
                            (fx - min(2.5, fin_w * 0.4), fy - fin_h, z_bottom),
                        ]
                        prev = wall_entry
                        for p in wall_pts:
                            add_seg("cut", prev, p, feed=p_feed, pass_role=p_role)
                            prev = p

                    exit_end = (prev[0] - arc_r, prev[1] + arc_r, z_bottom)
                    if use_arcs and arc_r >= 0.4:
                        add_seg("arc_cw", prev, exit_end, i_off=0.0, j_off=arc_r, feed=feed_lead_in, pass_role="lead_in")
                    else:
                        add_seg("cut", prev, exit_end, feed=feed_lead_in, pass_role="lead_in")

                add_seg("cut", exit_end, (fx, fy, z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                add_seg("rapid", (fx, fy, z_bottom), (fx, fy, safe_z))
        return segs

    if op.op_type == "chamfer_mill":
        # 90° 倒角刀 45° 侧刃避尖精准倒斜角 C（外边缘 / 圆形外边 / 孔口圆边 / 型腔内边）
        c_size = max(0.2, min(3.5, feature.chamfer or part.edge_chamfer or 0.5))
        tip_clear = 0.45  # 刀尖避空偏移，防止刀尖线速度=0崩尖
        z_ch = round(-(c_size + tip_clear), 3)
        rad_off = tip_clear  # 45° 刀刃：Z 深入 (c + tip_clear) 时，刀心偏离棱边 +tip_clear 正好切出 C 宽斜角
        if feature.diameter and feature.diameter > 2.0 and (feature.id.endswith("__ch") or "孔" in feature.name):
            # 圆形孔口倒 45° 斜角（原生整圆 G03/G02）
            ch_r = max(0.3, feature.diameter / 2.0 - rad_off)
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (fx, fy, safe_z))
            add_seg("rapid", (fx, fy, safe_z), (fx, fy, 2.0))
            add_seg("plunge", (fx, fy, 2.0), (fx, fy, z_ch), feed=op.feed_z, pass_role="lead_in")
            add_seg("cut", (fx, fy, z_ch), (fx + ch_r, fy, z_ch), feed=feed_lead_in, pass_role="lead_in")
            emit_full_circle(fx, fy, ch_r, z_ch, z_ch, ccw=ccw_inner, feed=feed_finish, pass_role="finish")
            add_seg("cut", (fx + ch_r, fy, z_ch), (fx, fy, z_ch), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (fx, fy, z_ch), (fx, fy, safe_z))
            return segs

        if part.part_shape == "circular" and not feature.id.endswith("__ch"):
            # 圆形法兰外顶边 45° 倒斜角
            ch_r = min(part.length_x, part.width_y) / 2.0 + rad_off
            cx_c = part.length_x / 2.0 - ox
            cy_c = part.width_y / 2.0 - oy
            ex_c = cx_c + ch_r + r + 3.0
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (ex_c, cy_c, safe_z))
            add_seg("rapid", (ex_c, cy_c, safe_z), (ex_c, cy_c, 2.0))
            add_seg("plunge", (ex_c, cy_c, 2.0), (ex_c, cy_c, z_ch), feed=op.feed_z, pass_role="lead_in")
            add_seg("cut", (ex_c, cy_c, z_ch), (cx_c + ch_r, cy_c, z_ch), feed=feed_lead_in, pass_role="lead_in")
            emit_full_circle(cx_c, cy_c, ch_r, z_ch, z_ch, ccw=ccw_outer, feed=feed_finish, pass_role="finish")
            add_seg("cut", (cx_c + ch_r, cy_c, z_ch), (ex_c, cy_c, z_ch), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (ex_c, cy_c, z_ch), (ex_c, cy_c, safe_z))
            return segs

        # 顶面外围（或选定单边 edge_chamfers / 型腔内口）45° 去毛刺倒斜角
        is_inner_pocket = feature.id.endswith("__ch") and feature.length and feature.width
        sign = -1.0 if is_inner_pocket else 1.0
        hw = max(1.0, (feature.length or part.length_x) / 2.0 + sign * rad_off)
        hh = max(1.0, (feature.width or part.width_y) / 2.0 + sign * rad_off)
        ec_map = {} if is_inner_pocket else (part.edge_chamfers or {})
        active_edges = [(k, v) for k, v in ec_map.items() if v > 0.15]
        if active_edges and len(active_edges) < 4:
            # 仅对用户选中的单条/多条顶面棱边精准走刀（两头空切引刀防啃角）
            over = r + 3.0
            edge_tracks: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {
                "top_front": ((fx - hw - over, fy - hh), (fx + hw + over, fy - hh)),
                "top_back": ((fx + hw + over, fy + hh), (fx - hw - over, fy + hh)),
                "top_left": ((fx - hw, fy + hh + over), (fx - hw, fy - hh - over)),
                "top_right": ((fx + hw, fy - hh - over), (fx + hw, fy + hh + over)),
            }
            cur_xy = start_xy
            for ek, c_e in active_edges:
                if ek not in edge_tracks:
                    continue
                p_start, p_end = edge_tracks[ek]
                ze = round(-(max(0.2, min(3.5, float(c_e))) + tip_clear), 3)
                add_seg("rapid", (cur_xy[0], cur_xy[1], safe_z), (p_start[0], p_start[1], safe_z))
                add_seg("rapid", (p_start[0], p_start[1], safe_z), (p_start[0], p_start[1], 2.0))
                add_seg("plunge", (p_start[0], p_start[1], 2.0), (p_start[0], p_start[1], ze), feed=op.feed_z, pass_role="lead_in")
                add_seg("cut", (p_start[0], p_start[1], ze), (p_end[0], p_end[1], ze), feed=feed_finish, pass_role="finish")
                add_seg("rapid", (p_end[0], p_end[1], ze), (p_end[0], p_end[1], safe_z))
                cur_xy = p_end
            return segs

        lead_x = fx if is_inner_pocket else (fx - hw - r - 3.0)
        lead_y = fy if is_inner_pocket else (fy - hh)
        add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (lead_x, lead_y, safe_z))
        add_seg("rapid", (lead_x, lead_y, safe_z), (lead_x, lead_y, 2.0))
        add_seg("plunge", (lead_x, lead_y, 2.0), (lead_x, lead_y, z_ch), feed=op.feed_z, pass_role="lead_in")
        pts_ch = (
            [
                (fx - hw, fy - hh, z_ch),
                (fx - hw, fy + hh, z_ch),
                (fx + hw, fy + hh, z_ch),
                (fx + hw, fy - hh, z_ch),
                (fx - hw, fy - hh, z_ch),
                (lead_x, lead_y, z_ch),
            ]
            if not ccw_outer
            else [
                (fx - hw, fy - hh, z_ch),
                (fx + hw, fy - hh, z_ch),
                (fx + hw, fy + hh, z_ch),
                (fx - hw, fy + hh, z_ch),
                (fx - hw, fy - hh, z_ch),
                (lead_x, lead_y, z_ch),
            ]
        )
        prev = (lead_x, lead_y, z_ch)
        for i_p, p in enumerate(pts_ch):
            add_seg("cut", prev, p, feed=feed_lead_in if i_p in (0, len(pts_ch) - 1) else feed_finish, pass_role="lead_in" if i_p in (0, len(pts_ch) - 1) else "finish")
            prev = p
        add_seg("rapid", prev, (prev[0], prev[1], safe_z))
        return segs

    if op.op_type == "fillet_mill":
        # 球头刀 3D 分层等高圆弧扫掠（在顶边 / 孔口铣出真正圆润顺滑的 R 圆弧过渡面）
        r_f = max(0.3, min(6.0, feature.top_fillet or part.top_fillet or 2.0))
        r_b = max(0.5, d / 2.0)
        n_passes = max(5, min(10, int(round(r_f * 2.5))))
        tef_map = part.top_edge_fillets or {}

        # A) 圆形孔口圆润倒圆角
        if feature.diameter and feature.diameter > 1.5 and (feature.id.endswith("__fil") or "孔" in feature.name):
            r_h = feature.diameter / 2.0
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (fx, fy, safe_z))
            add_seg("rapid", (fx, fy, safe_z), (fx, fy, 2.0))
            prev_z = 2.0
            for k in range(1, n_passes + 1):
                theta = (k / n_passes) * (math.pi / 2.0)
                z_prog = round(-(r_f + r_b) * (1.0 - math.cos(theta)), 3)
                r_path = max(0.25, round(r_h + r_f - (r_f + r_b) * math.sin(theta), 3))
                add_seg("plunge", (fx, fy, prev_z), (fx, fy, z_prog), feed=op.feed_z, pass_role="lead_in")
                add_seg("cut", (fx, fy, z_prog), (fx + r_path, fy, z_prog), feed=feed_lead_in, pass_role="lead_in")
                emit_full_circle(fx, fy, r_path, z_prog, z_prog, ccw=ccw_inner, feed=feed_finish, pass_role="finish")
                add_seg("cut", (fx + r_path, fy, z_prog), (fx, fy, z_prog), feed=feed_lead_in, pass_role="lead_in")
                prev_z = z_prog
            add_seg("rapid", (fx, fy, prev_z), (fx, fy, safe_z))
            return segs

        # B) 圆形零件外顶边圆润倒圆角
        if part.part_shape == "circular" and not feature.id.endswith("__fil"):
            part_rad = min(part.length_x, part.width_y) / 2.0
            cx_c = part.length_x / 2.0 - ox
            cy_c = part.width_y / 2.0 - oy
            ex_c = cx_c + part_rad + r_b + 3.0
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (ex_c, cy_c, safe_z))
            add_seg("rapid", (ex_c, cy_c, safe_z), (ex_c, cy_c, 2.0))
            prev_z = 2.0
            for k in range(1, n_passes + 1):
                theta = (k / n_passes) * (math.pi / 2.0)
                z_prog = round(-(r_f + r_b) * (1.0 - math.cos(theta)), 3)
                off_out = -r_f + (r_f + r_b) * math.sin(theta)
                r_path = round(part_rad + off_out, 3)
                add_seg("plunge", (ex_c, cy_c, prev_z), (ex_c, cy_c, z_prog), feed=op.feed_z, pass_role="lead_in")
                add_seg("cut", (ex_c, cy_c, z_prog), (cx_c + r_path, cy_c, z_prog), feed=feed_lead_in, pass_role="lead_in")
                emit_full_circle(cx_c, cy_c, r_path, z_prog, z_prog, ccw=ccw_outer, feed=feed_finish, pass_role="finish")
                add_seg("cut", (cx_c + r_path, cy_c, z_prog), (ex_c, cy_c, z_prog), feed=feed_lead_in, pass_role="lead_in")
                prev_z = z_prog
            add_seg("rapid", (ex_c, cy_c, prev_z), (ex_c, cy_c, safe_z))
            return segs

        # C) 矩形零件顶面外边（全部四边或选定 1~3 条单边）3D 球头刀分层扫掠
        is_inner_pocket = feature.id.endswith("__fil") and feature.length and feature.width
        hw_base = (feature.length or part.length_x) / 2.0
        hh_base = (feature.width or part.width_y) / 2.0
        active_edges = [] if is_inner_pocket else [(k, v) for k, v in tef_map.items() if v > 0.15]

        if active_edges and len(active_edges) < 4:
            cur_xy = start_xy
            over = r_b + 3.0
            for ek, r_edge_raw in active_edges:
                re_val = max(0.3, min(6.0, float(r_edge_raw)))
                n_ep = max(5, min(10, int(round(re_val * 2.5))))
                for k in range(1, n_ep + 1):
                    theta = (k / n_ep) * (math.pi / 2.0)
                    z_prog = round(-(re_val + r_b) * (1.0 - math.cos(theta)), 3)
                    off_out = -re_val + (re_val + r_b) * math.sin(theta)
                    if ek == "top_front":
                        p_s, p_e = (fx - hw_base - over, fy - hh_base - off_out), (fx + hw_base + over, fy - hh_base - off_out)
                    elif ek == "top_back":
                        p_s, p_e = (fx + hw_base + over, fy + hh_base + off_out), (fx - hw_base - over, fy + hh_base + off_out)
                    elif ek == "top_left":
                        p_s, p_e = (fx - hw_base - off_out, fy + hh_base + over), (fx - hw_base - off_out, fy - hh_base - over)
                    else:
                        p_s, p_e = (fx + hw_base + off_out, fy - hh_base - over), (fx + hw_base + off_out, fy + hh_base + over)
                    if k == 1:
                        add_seg("rapid", (cur_xy[0], cur_xy[1], safe_z), (p_s[0], p_s[1], safe_z))
                        add_seg("rapid", (p_s[0], p_s[1], safe_z), (p_s[0], p_s[1], 2.0))
                        add_seg("plunge", (p_s[0], p_s[1], 2.0), (p_s[0], p_s[1], z_prog), feed=op.feed_z, pass_role="lead_in")
                    else:
                        add_seg("rapid", (cur_xy[0], cur_xy[1], z_prog + 0.5), (p_s[0], p_s[1], z_prog))
                    add_seg("cut", (p_s[0], p_s[1], z_prog), (p_e[0], p_e[1], z_prog), feed=feed_finish, pass_role="finish")
                    cur_xy = p_e
                add_seg("rapid", (cur_xy[0], cur_xy[1], -(re_val + r_b)), (cur_xy[0], cur_xy[1], safe_z))
            return segs

        lead_x = fx if is_inner_pocket else (fx - hw_base - r_b - 3.5)
        lead_y = fy if is_inner_pocket else (fy - hh_base)
        add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (lead_x, lead_y, safe_z))
        add_seg("rapid", (lead_x, lead_y, safe_z), (lead_x, lead_y, 2.0))
        prev_z = 2.0
        for k in range(1, n_passes + 1):
            theta = (k / n_passes) * (math.pi / 2.0)
            z_prog = round(-(r_f + r_b) * (1.0 - math.cos(theta)), 3)
            off_out = -r_f + (r_f + r_b) * math.sin(theta)
            sign = -1.0 if is_inner_pocket else 1.0
            hw = max(0.8, hw_base + sign * off_out)
            hh = max(0.8, hh_base + sign * off_out)
            add_seg("plunge", (lead_x, lead_y, prev_z), (lead_x, lead_y, z_prog), feed=op.feed_z, pass_role="lead_in")
            pts_f = (
                [
                    (fx - hw, fy - hh, z_prog),
                    (fx - hw, fy + hh, z_prog),
                    (fx + hw, fy + hh, z_prog),
                    (fx + hw, fy - hh, z_prog),
                    (fx - hw, fy - hh, z_prog),
                    (lead_x, lead_y, z_prog),
                ]
                if not ccw_outer
                else [
                    (fx - hw, fy - hh, z_prog),
                    (fx + hw, fy - hh, z_prog),
                    (fx + hw, fy + hh, z_prog),
                    (fx - hw, fy + hh, z_prog),
                    (fx - hw, fy - hh, z_prog),
                    (lead_x, lead_y, z_prog),
                ]
            )
            prev = (lead_x, lead_y, z_prog)
            for i_p, p in enumerate(pts_f):
                add_seg(
                    "cut",
                    prev,
                    p,
                    feed=feed_lead_in if i_p in (0, len(pts_f) - 1) else feed_finish,
                    pass_role="lead_in" if i_p in (0, len(pts_f) - 1) else "finish",
                )
                prev = p
            prev_z = z_prog
        add_seg("rapid", (lead_x, lead_y, prev_z), (lead_x, lead_y, safe_z))
        return segs

    if op.op_type == "boss_mill":
        # 拉伸凸台外周分层轮廓铣削（从 Z=+depth 向下分层清至 Z=0 基准顶面）
        boss_h = max(0.5, feature.depth or 4.0)
        b_layers = max(1, math.ceil(boss_h / ap))
        if feature.boss_shape == "circle" and (feature.diameter or feature.width):
            b_rad = (feature.diameter or feature.width or 20.0) / 2.0 + r
            ex_x = fx + b_rad + d * 0.8
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (ex_x, fy, safe_z))
            add_seg("rapid", (ex_x, fy, safe_z), (ex_x, fy, boss_h + 2.0))
            for li in range(1, b_layers + 1):
                z = round(max(0.0, boss_h - li * ap), 3)
                is_fin = li == b_layers
                add_seg("plunge", (ex_x, fy, boss_h + 2.0 if li == 1 else round(max(0.0, boss_h - (li - 1) * ap), 3)), (ex_x, fy, z), feed=op.feed_z, pass_role="lead_in")
                add_seg("cut", (ex_x, fy, z), (fx + b_rad, fy, z), feed=feed_lead_in, pass_role="lead_in")
                emit_full_circle(fx, fy, b_rad, z, z, ccw=ccw_outer, feed=feed_finish if is_fin else feed_rough, pass_role="finish" if is_fin else "rough")
                add_seg("cut", (fx + b_rad, fy, z), (ex_x, fy, z), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (ex_x, fy, 0.0), (ex_x, fy, safe_z))
            return segs

        # 多边形 / 带圆角矩形凸台：按真实轮廓向外偏置刀半径走，不能再拿外接矩形瞎切
        if (feature.boss_shape == "polygon" and feature.polygon_points and len(feature.polygon_points) >= 3) or (
            feature.boss_shape not in ("circle", "polygon") and (feature.corner_radius or 0.0) > 0.05 and feature.length and feature.width
        ):
            _boss_loop = _skip_outline_points(feature)
            if len(_boss_loop) >= 3 and HAS_SHAPELY:
                _boss_pg = ShapelyPolygon([(float(p[0]) - ox, float(p[1]) - oy) for p in _boss_loop])
                if not _boss_pg.is_valid:
                    _boss_pg = _boss_pg.buffer(0)
                _boss_buf = _boss_pg.buffer(r, join_style="round", quad_segs=round_quad_segs(r))
                if _boss_buf.geom_type == "MultiPolygon":
                    _boss_buf = max(_boss_buf.geoms, key=lambda g: g.area)
                _boss_ring = [(x, y) for x, y in shapely_orient(_boss_buf, sign=1.0 if ccw_outer else -1.0).exterior.coords]
                if len(_boss_ring) >= 3:
                    if _boss_ring[0] == _boss_ring[-1]:
                        _boss_ring = _boss_ring[:-1]
                    _bcx = sum(p[0] for p in _boss_ring) / len(_boss_ring)
                    _bcy = sum(p[1] for p in _boss_ring) / len(_boss_ring)
                    _bdx, _bdy = _boss_ring[0][0] - _bcx, _boss_ring[0][1] - _bcy
                    _blen = max(1e-6, math.hypot(_bdx, _bdy))
                    _lead = (_boss_ring[0][0] + _bdx / _blen * (d * 0.8 + 1.0), _boss_ring[0][1] + _bdy / _blen * (d * 0.8 + 1.0))
                    add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (_lead[0], _lead[1], safe_z))
                    add_seg("rapid", (_lead[0], _lead[1], safe_z), (_lead[0], _lead[1], boss_h + 2.0))
                    for li in range(1, b_layers + 1):
                        z = round(max(0.0, boss_h - li * ap), 3)
                        is_fin = li == b_layers
                        prev_z = boss_h + 2.0 if li == 1 else round(max(0.0, boss_h - (li - 1) * ap), 3)
                        add_seg("plunge", (_lead[0], _lead[1], prev_z), (_lead[0], _lead[1], z), feed=op.feed_z, pass_role="lead_in")
                        add_seg("cut", (_lead[0], _lead[1], z), (_boss_ring[0][0], _boss_ring[0][1], z), feed=feed_lead_in, pass_role="lead_in")
                        _prev = (_boss_ring[0][0], _boss_ring[0][1], z)
                        for _p in _boss_ring[1:]:
                            add_seg("cut", _prev, (_p[0], _p[1], z), feed=feed_finish if is_fin else feed_rough, pass_role="finish" if is_fin else "rough")
                            _prev = (_p[0], _p[1], z)
                        add_seg("cut", _prev, (_lead[0], _lead[1], z), feed=feed_lead_in, pass_role="lead_in")
                    add_seg("rapid", (_lead[0], _lead[1], 0.0), (_lead[0], _lead[1], safe_z))
                    return segs

        bhw = (feature.length or 30.0) / 2.0 + r
        bhh = (feature.width or 20.0) / 2.0 + r
        lx_in = fx - bhw - d * 0.8
        ly_in = fy - bhh
        add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (lx_in, ly_in, safe_z))
        add_seg("rapid", (lx_in, ly_in, safe_z), (lx_in, ly_in, boss_h + 2.0))
        for li in range(1, b_layers + 1):
            z = round(max(0.0, boss_h - li * ap), 3)
            is_fin = li == b_layers
            add_seg("plunge", (lx_in, ly_in, boss_h + 2.0 if li == 1 else round(max(0.0, boss_h - (li - 1) * ap), 3)), (lx_in, ly_in, z), feed=op.feed_z, pass_role="lead_in")
            b_pts = (
                [
                    (fx - bhw, fy - bhh, z),
                    (fx - bhw, fy + bhh, z),
                    (fx + bhw, fy + bhh, z),
                    (fx + bhw, fy - bhh, z),
                    (fx - bhw, fy - bhh, z),
                    (lx_in, ly_in, z),
                ]
                if not ccw_outer
                else [
                    (fx - bhw, fy - bhh, z),
                    (fx + bhw, fy - bhh, z),
                    (fx + bhw, fy + bhh, z),
                    (fx - bhw, fy + bhh, z),
                    (fx - bhw, fy - bhh, z),
                    (lx_in, ly_in, z),
                ]
            )
            prev = (lx_in, ly_in, z)
            for p in b_pts:
                add_seg("cut", prev, p, feed=feed_finish if is_fin else feed_rough, pass_role="finish" if is_fin else "rough")
                prev = p
        add_seg("rapid", (lx_in, ly_in, 0.0), (lx_in, ly_in, safe_z))
        return segs

    if op.op_type in ("engrave_text", "engrave_image"):
        # 文字雕刻 / 图片线稿与浮雕雕刻：自动按 A3 钢安全单层刻深分层雕刻
        if op.op_type == "engrave_text":
            strokes, _, _ = generate_text_engrave_strokes(
                feature.engrave_text or "NC-01",
                feature.engrave_font_size or 8.0,
                feature.depth or 0.25,
            )
        else:
            strokes = feature.engrave_strokes

        if not strokes:
            return segs

        total_depth = max(0.08, abs(feature.depth or 0.25))
        max_pass_depth = max(0.08, op.step_down)
        # 灰度浮雕一次扫描到位（已自带起伏 Z），线稿/刻字若深度超单层限制则自动分层防崩尖
        is_relief = op.op_type == "engrave_image" and feature.engrave_mode == "relief_raster"
        layers = 1 if is_relief else max(1, math.ceil(total_depth / max_pass_depth))
        retract_z = min(safe_z, 3.0)

        for li in range(1, layers + 1):
            scale = 1.0 if is_relief else (li / layers)
            for stroke in strokes:
                if len(stroke) < 2:
                    continue
                sx0 = fx + stroke[0][0]
                sy0 = fy + stroke[0][1]
                sz0 = stroke[0][2] * scale
                add_seg("rapid", (sx0, sy0, retract_z), (sx0, sy0, 1.5))
                add_seg("plunge", (sx0, sy0, 1.5), (sx0, sy0, sz0))
                prev = (sx0, sy0, sz0)
                for pt in stroke[1:]:
                    nx = fx + pt[0]
                    ny = fy + pt[1]
                    nz = pt[2] * scale
                    add_seg("engrave", prev, (nx, ny, nz))
                    prev = (nx, ny, nz)
                add_seg("rapid", prev, (prev[0], prev[1], retract_z))
        add_seg("rapid", (fx, fy, retract_z), (fx, fy, safe_z))
        return segs

    # contour_finish 外轮廓（支持圆形法兰原生 G02 整圆、L型异型轮廓、抱箍异型轮廓与矩形轮廓！）
    wall_al = feature.wall_finish_allowance if op.anti_witness_mark else 0.0
    cx = part.length_x / 2.0 - ox
    cy = part.width_y / 2.0 - oy
    layers = max(1, math.ceil(abs(z_bottom) / ap))

    if part.part_shape == "circular":
        # 真正的圆形外轮廓：先用同心圆向外清掉方毛坯四角的余料，再 G02/G03 整圆精修！
        part_rad = min(part.length_x, part.width_y) / 2.0
        rough_rad = part_rad + r + wall_al
        fin_rad = part_rad + r

        # 外圈余料清除圈：方毛坯四角离圆心最远；从外圈往里按步距铺满同心圆，避免只切一圈、四角留大块
        rough_radii = [rough_rad]
        if part.has_stock is not False:
            _stock_corner = math.hypot(
                max(part.length_x / 2.0, part.stock_x / 2.0),
                max(part.width_y / 2.0, part.stock_y / 2.0),
            )
            _outer_r = _stock_corner - r + 0.5
            _rr = _outer_r
            _step = max(0.5, ae * 0.9)
            while _rr > rough_rad + max(0.2, _step * 0.8) and len(rough_radii) < 30:
                rough_radii.append(round(_rr, 3))
                _rr -= _step
        rough_radii = sorted(set(round(x, 3) for x in rough_radii), reverse=True)

        _cur_sx, _cur_sy = start_xy[0], start_xy[1]
        for rr in rough_radii:
            entry_x = cx + rr + d * 0.8
            add_seg("rapid", (_cur_sx, _cur_sy, safe_z), (entry_x, cy, safe_z))
            add_seg("rapid", (entry_x, cy, safe_z), (entry_x, cy, 2.0))
            for li in range(1, layers + 1):
                z = max(z_bottom, -li * ap)
                add_seg("plunge", (entry_x, cy, 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)), (entry_x, cy, z))
                add_seg("cut", (entry_x, cy, z), (cx + rr, cy, z), feed=feed_lead_in, pass_role="lead_in")
                emit_full_circle(cx, cy, rr, z, z, ccw=ccw_outer, feed=feed_rough, pass_role="rough")
                add_seg("cut", (cx + rr, cy, z), (entry_x, cy, z), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (entry_x, cy, z_bottom), (entry_x, cy, safe_z))
            _cur_sx, _cur_sy = entry_x, cy

        if op.anti_witness_mark:
            arc_r = min(3.0, d * 0.5)
            passes = 2 if op.spring_pass else 1
            comp_on = comp_dir_code if op.use_cutter_comp else None
            comp_off = "G40" if op.use_cutter_comp else None
            for pass_i in range(passes):
                p_feed = feed_spring if pass_i == 1 else feed_finish
                p_role = "spring" if pass_i == 1 else "finish"
                w_pt = (cx + fin_rad, cy, z_bottom)
                if not ccw_outer:
                    # 外圆顺时针 CW（M03 顺铣 / M04 逆铣）：从上方切向 G02 弧切入，下方切向 G02 弧切出
                    e_far = (cx + fin_rad + arc_r + 3.0, cy + arc_r, z_bottom)
                    e_arc = (cx + fin_rad + arc_r, cy + arc_r, z_bottom)
                    exit_pt = (cx + fin_rad + arc_r, cy - arc_r, z_bottom)
                    lead_kind = "arc_cw"
                    in_i, out_i = -arc_r, arc_r
                else:
                    # 外圆逆时针 CCW（M03 逆铣 / M04 顺铣）：从下方切向 G03 弧切入，上方切向 G03 弧切出
                    e_far = (cx + fin_rad + arc_r + 3.0, cy - arc_r, z_bottom)
                    e_arc = (cx + fin_rad + arc_r, cy - arc_r, z_bottom)
                    exit_pt = (cx + fin_rad + arc_r, cy + arc_r, z_bottom)
                    lead_kind = "arc_ccw"
                    in_i, out_i = -arc_r, arc_r
                add_seg("rapid", (e_far[0], e_far[1], safe_z), (e_far[0], e_far[1], 2.0))
                add_seg("plunge", (e_far[0], e_far[1], 2.0), e_far)
                add_seg("cut", e_far, e_arc, comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                if use_arcs:
                    add_seg(lead_kind, e_arc, w_pt, i_off=in_i, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", e_arc, w_pt, feed=feed_lead_in, pass_role="lead_in")
                emit_full_circle(cx, cy, fin_rad, z_bottom, z_bottom, ccw=ccw_outer, feed=p_feed, pass_role=p_role)
                if use_arcs:
                    add_seg(lead_kind, w_pt, exit_pt, i_off=out_i, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", w_pt, exit_pt, feed=feed_lead_in, pass_role="lead_in")
                add_seg("cut", exit_pt, (exit_pt[0] + 3.0, exit_pt[1], z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                add_seg("rapid", (exit_pt[0] + 3.0, exit_pt[1], z_bottom), (exit_pt[0] + 3.0, exit_pt[1], safe_z))
        return segs

    # 矩形件四角 R（edge_fillet / corner_fillets）也要进外轮廓：否则 3D/2D 有 R、刀路却切尖角
    _rect_round = min(part.edge_fillet or 0.0, part.length_x * 0.25, part.width_y * 0.25)
    if _rect_round <= 0.05 and part.part_shape == "rectangular":
        _rect_round = min(feature.corner_radius or 0.0, part.length_x * 0.25, part.width_y * 0.25)
    _rect_cf = part.corner_fillets or {}
    _has_rect_fillets = part.part_shape == "rectangular" and (
        _rect_round > 0.05 or any(float(v or 0.0) > 0.05 for v in _rect_cf.values())
    )

    if (part.part_shape in ("freeform", "clamp_profile", "l_shaped") or _has_rect_fillets) and HAS_SHAPELY:
        # 任意歪歪扭扭的自由异形外轮廓（机械手弯钩夹爪、抱箍、任意复杂 STEP 提取外环）、
        # 以及带四角 R 的矩形：用 Shapely 2D 等距偏置生成贴合真实曲线的多道开粗 + 全刃侧铣精修！
        if part.part_shape == "freeform" and len(part.outline_points) >= 3:
            raw_poly_pts = [(float(p[0]), float(p[1])) for p in part.outline_points]
        elif part.part_shape == "l_shaped":
            _lx, _ly = part.length_x, part.width_y
            _cx45, _cy45 = _lx * 0.45, _ly * 0.45
            raw_poly_pts = [
                (0.0, 0.0), (_lx, 0.0), (_lx, _ly - _cy45),
                (_lx - _cx45, _ly - _cy45), (_lx - _cx45, _ly), (0.0, _ly),
            ]
        elif part.part_shape == "rectangular":
            lx, ly = part.length_x, part.width_y
            _r_fl = max(0.0, float(_rect_cf.get("fl", _rect_round)))
            _r_fr = max(0.0, float(_rect_cf.get("fr", _rect_round)))
            _r_br = max(0.0, float(_rect_cf.get("br", _rect_round)))
            _r_bl = max(0.0, float(_rect_cf.get("bl", _rect_round)))
            raw_poly_pts = []
            for _ccx, _ccy, _rr, _a0 in (
                (_r_fl, _r_fl, _r_fl, math.pi),
                (lx - _r_fr, _r_fr, _r_fr, 1.5 * math.pi),
                (lx - _r_br, ly - _r_br, _r_br, 0.0),
                (_r_bl, ly - _r_bl, _r_bl, 0.5 * math.pi),
            ):
                if _rr <= 0.05:
                    raw_poly_pts.append((_ccx, _ccy))
                    continue
                # 圆角按弦高 ≤0.01mm 自适应采样（旧版固定 6 点/90° → 大 R 角是折线）
                _qs = arc_segment_count(_rr, math.pi / 2.0)
                for _j in range(_qs + 1):
                    _ang = _a0 + (math.pi / 2.0) * (_j / _qs)
                    raw_poly_pts.append((_ccx + _rr * math.cos(_ang), _ccy + _rr * math.sin(_ang)))
        else:
            # clamp_profile 抱箍异形轮廓离散化
            lx, ly = part.length_x, part.width_y
            rad = ly / 2.0
            ear_top = ly - 4.0
            ear_bot = 4.0
            raw_poly_pts = [(lx, ear_bot), (lx, ear_top), (rad, ear_top), (rad, ly)]
            # 抱箍半圆按弦高 ≤0.01mm 自适应（旧版固定 16 段 → 大半径是折线）
            _n_clamp = arc_segment_count(rad, math.pi)
            for k in range(1, _n_clamp):
                ang = math.pi / 2.0 + math.pi * (k / _n_clamp)
                raw_poly_pts.append((rad + rad * math.cos(ang), rad + rad * math.sin(ang)))
            raw_poly_pts.append((rad, ear_bot))

        base_poly0 = ShapelyPolygon(raw_poly_pts)
        if not base_poly0.is_valid:
            base_poly0 = base_poly0.buffer(0)
        base_poly = base_poly0

        def build_offset_ring(offset_dist: float, ccw_dir: bool, poly=None) -> list[tuple[float, float]]:
            buffered = (poly if poly is not None else base_poly).buffer(offset_dist, join_style="round", quad_segs=round_quad_segs(abs(offset_dist)))
            # 若偏置产生多个壳，取面积最大的外环
            if buffered.geom_type == "MultiPolygon":
                buffered = max(buffered.geoms, key=lambda g: g.area)
            # orient sign=+1.0 为 CCW，sign=-1.0 为 CW（已由 ccw_outer 综合 M03/M04 与顺逆铣决定）
            oriented = shapely_orient(buffered, sign=1.0 if ccw_dir else -1.0)
            return [(x - ox, y - oy) for x, y in oriented.exterior.coords]

        # 多道径向步距去毛坯多余外料（防止第一刀吃料过猛）+ 留 wall_al 精修余量。
        # 不能只看外接余量并截断 3 圈：L 型缺口/异形凹口离轮廓很远，必须按“毛坯角到轮廓的最大距离”铺圈。
        _sx0 = (part.length_x - part.stock_x) / 2.0
        _sx1 = part.length_x - _sx0
        _sy0 = (part.width_y - part.stock_y) / 2.0
        _sy1 = part.width_y - _sy0
        _max_stock_d = max(
            base_poly.distance(ShapelyPoint(_px, _py))
            for _px, _py in ((_sx0, _sy0), (_sx1, _sy0), (_sx1, _sy1), (_sx0, _sy1))
        )
        _extra_need = max(0.0, _max_stock_d - (r + wall_al))
        radial_passes = max(1, min(60, int(math.ceil(_extra_need / max(ae, 1.0))) + 1))

        for rp in range(radial_passes - 1, -1, -1):
            cur_offset = r + wall_al + rp * max(ae, 1.0)
            lead_ring = build_offset_ring(cur_offset, ccw_outer, base_poly0)
            if len(lead_ring) < 3:
                continue
            lead_x = lead_ring[0][0] - d * 0.7
            lead_y = lead_ring[0][1] - d * 0.4
            add_seg("rapid", (lead_x, lead_y, safe_z), (lead_x, lead_y, 2.0))
            for li in range(1, layers + 1):
                z = max(z_bottom, -li * ap)
                ring = build_offset_ring(cur_offset, ccw_outer)
                if len(ring) < 3:
                    continue
                add_seg("plunge", (lead_x, lead_y, 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)), (lead_x, lead_y, z))
                prev = (lead_x, lead_y, z)
                for px, py in ring:
                    add_seg("cut", prev, (px, py, z), feed=feed_rough, pass_role="rough")
                    prev = (px, py, z)
                add_seg("cut", prev, (lead_x, lead_y, z), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (lead_x, lead_y, z_bottom), (lead_x, lead_y, safe_z))

        # 全刃深顺/逆铣侧铣精修 + 切向重叠 + 独立精修进给 + G41/G42 刀补 + 可选弹簧光刀
        if op.anti_witness_mark:
            fin_ring = build_offset_ring(r, ccw_outer)
            if len(fin_ring) >= 3:
                passes = 2 if op.spring_pass else 1
                comp_on = comp_dir_code if op.use_cutter_comp else None
                comp_off = "G40" if op.use_cutter_comp else None
                lx0, ly0 = fin_ring[0][0] - d * 0.8, fin_ring[0][1] - d * 0.5
                for pass_i in range(passes):
                    p_feed = feed_spring if pass_i == 1 else feed_finish
                    p_role = "spring" if pass_i == 1 else "finish"
                    add_seg("rapid", (lx0, ly0, safe_z), (lx0, ly0, 2.0))
                    add_seg("plunge", (lx0, ly0, 2.0), (lx0, ly0, z_bottom))
                    add_seg("cut", (lx0, ly0, z_bottom), (fin_ring[0][0], fin_ring[0][1], z_bottom), comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                    prev = (fin_ring[0][0], fin_ring[0][1], z_bottom)
                    for px, py in fin_ring[1:]:
                        add_seg("cut", prev, (px, py, z_bottom), feed=p_feed, pass_role=p_role)
                        prev = (px, py, z_bottom)
                    # 切向多走 1 段消除接刀纹再安全退刀取消 G40
                    add_seg("cut", prev, (fin_ring[1][0], fin_ring[1][1], z_bottom), feed=p_feed, pass_role=p_role)
                    add_seg("cut", (fin_ring[1][0], fin_ring[1][1], z_bottom), (lx0, ly0, z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                    add_seg("rapid", (lx0, ly0, z_bottom), (lx0, ly0, safe_z))
        return segs

    if part.part_shape == "l_shaped":
        # 真正的 L 型 6 边异型外轮廓（右上角缺口，绝不按外接矩形空切！）
        lx, ly = part.length_x, part.width_y
        cut_x = lx * 0.45
        cut_y = ly * 0.45
        off = r + wall_al
        # 默认顺时针 CW（ccw_outer=False）
        l_pts = [
            (-ox - off, -oy - off),
            (-ox - off, ly - oy + off),
            (lx - cut_x - ox + off, ly - oy + off),
            (lx - cut_x - ox + off, ly - cut_y - oy + off),
            (lx - ox + off, ly - cut_y - oy + off),
            (lx - ox + off, -oy - off),
            (-ox - off, -oy - off),
        ]
        if ccw_outer:
            l_pts = list(reversed(l_pts))
        lead_x, lead_y = l_pts[0][0] - d * 0.8, l_pts[0][1]
        add_seg("rapid", (lead_x, lead_y, safe_z), (lead_x, lead_y, 2.0))
        for li in range(1, layers + 1):
            z = max(z_bottom, -li * ap)
            add_seg("plunge", (lead_x, lead_y, 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)), (lead_x, lead_y, z))
            prev = (lead_x, lead_y, z)
            for px, py in l_pts:
                add_seg("cut", prev, (px, py, z), feed=feed_rough, pass_role="rough")
                prev = (px, py, z)
            add_seg("cut", prev, (lead_x, lead_y, z), feed=feed_lead_in, pass_role="lead_in")
        add_seg("rapid", (lead_x, lead_y, z_bottom), (lead_x, lead_y, safe_z))
        return segs

    half_x_rough = part.length_x / 2.0 + r + wall_al
    half_y_rough = part.width_y / 2.0 + r + wall_al
    # 保证外轮廓下刀点在毛坯实际外缘之外至少 5mm 纯空气区，绝不扎进毛坯余料！
    stock_outer_x = part.stock_x / 2.0 + r + 5.0
    lead_in_x = cx - max(half_x_rough + d * 0.9, stock_outer_x)
    lead_in_y = cy - half_y_rough - d * 0.4

    if math.hypot(lead_in_x - start_xy[0], lead_in_y - start_xy[1]) > 0.1:
        add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (lead_in_x, lead_in_y, safe_z))
    add_seg("rapid", (lead_in_x, lead_in_y, safe_z), (lead_in_x, lead_in_y, 2.0))
    for li in range(1, layers + 1):
        z = max(z_bottom, -li * ap)
        add_seg("plunge", (lead_in_x, lead_in_y, 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)), (lead_in_x, lead_in_y, z))
        pts = (
            [
                (cx - half_x_rough, cy - half_y_rough, z),
                (cx - half_x_rough, cy + half_y_rough, z),
                (cx + half_x_rough, cy + half_y_rough, z),
                (cx + half_x_rough, cy - half_y_rough, z),
                (cx - half_x_rough, cy - half_y_rough, z),
                (lead_in_x, lead_in_y, z),
            ]
            if not ccw_outer
            else [
                (cx - half_x_rough, cy - half_y_rough, z),
                (cx + half_x_rough, cy - half_y_rough, z),
                (cx + half_x_rough, cy + half_y_rough, z),
                (cx - half_x_rough, cy + half_y_rough, z),
                (cx - half_x_rough, cy - half_y_rough, z),
                (lead_in_x, lead_in_y, z),
            ]
        )
        prev = (lead_in_x, lead_in_y, z)
        for p in pts:
            add_seg("cut", prev, p, feed=feed_rough, pass_role="rough")
            prev = p
    add_seg("rapid", (lead_in_x, lead_in_y, z_bottom), (lead_in_x, lead_in_y, safe_z))

    if op.anti_witness_mark:
        hx = part.length_x / 2.0 + r
        hy = part.width_y / 2.0 + r
        arc_r = min(3.0, d * 0.5)
        passes = 2 if op.spring_pass else 1
        comp_on = comp_dir_code if op.use_cutter_comp else None
        comp_off = "G40" if op.use_cutter_comp else None
        for pass_i in range(passes):
            p_feed = feed_spring if pass_i == 1 else feed_finish
            p_role = "spring" if pass_i == 1 else "finish"
            wall_entry = (cx - hx, cy, z_bottom)
            if not ccw_outer:
                # 外轮廓顺时针 CW（M03 顺铣 / M04 逆铣）
                entry_far = (cx - hx - arc_r - 3.0, cy - arc_r, z_bottom)
                entry_arc_start = (cx - hx - arc_r, cy - arc_r, z_bottom)
                add_seg("rapid", (entry_far[0], entry_far[1], safe_z), (entry_far[0], entry_far[1], 2.0))
                add_seg("plunge", (entry_far[0], entry_far[1], 2.0), entry_far)
                add_seg("cut", entry_far, entry_arc_start, comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                if use_arcs:
                    add_seg("arc_cw", entry_arc_start, wall_entry, i_off=0.0, j_off=arc_r, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", entry_arc_start, wall_entry, feed=feed_lead_in, pass_role="lead_in")

                fin_pts = [
                    (cx - hx, cy + hy, z_bottom),
                    (cx + hx, cy + hy, z_bottom),
                    (cx + hx, cy - hy, z_bottom),
                    (cx - hx, cy - hy, z_bottom),
                    (cx - hx, cy + 2.5, z_bottom),  # 2.5mm 重叠消除接刀纹
                ]
                prev = wall_entry
                for p in fin_pts:
                    add_seg("cut", prev, p, feed=p_feed, pass_role=p_role)
                    prev = p
                exit_arc_end = (cx - hx - arc_r, cy + 2.5 + arc_r, z_bottom)
                if use_arcs:
                    add_seg("arc_cw", prev, exit_arc_end, i_off=-arc_r, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", prev, exit_arc_end, feed=feed_lead_in, pass_role="lead_in")
                add_seg("cut", exit_arc_end, (exit_arc_end[0] - 3.0, exit_arc_end[1], z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                add_seg("rapid", (exit_arc_end[0] - 3.0, exit_arc_end[1], z_bottom), (exit_arc_end[0] - 3.0, exit_arc_end[1], safe_z))
            else:
                # 外轮廓逆时针 CCW（M03 逆铣 / M04 顺铣）
                entry_far = (cx - hx - arc_r - 3.0, cy + arc_r, z_bottom)
                entry_arc_start = (cx - hx - arc_r, cy + arc_r, z_bottom)
                add_seg("rapid", (entry_far[0], entry_far[1], safe_z), (entry_far[0], entry_far[1], 2.0))
                add_seg("plunge", (entry_far[0], entry_far[1], 2.0), entry_far)
                add_seg("cut", entry_far, entry_arc_start, comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                if use_arcs:
                    add_seg("arc_ccw", entry_arc_start, wall_entry, i_off=0.0, j_off=-arc_r, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", entry_arc_start, wall_entry, feed=feed_lead_in, pass_role="lead_in")

                fin_pts = [
                    (cx - hx, cy - hy, z_bottom),
                    (cx + hx, cy - hy, z_bottom),
                    (cx + hx, cy + hy, z_bottom),
                    (cx - hx, cy + hy, z_bottom),
                    (cx - hx, cy - 2.5, z_bottom),  # 2.5mm 重叠消除接刀纹
                ]
                prev = wall_entry
                for p in fin_pts:
                    add_seg("cut", prev, p, feed=p_feed, pass_role=p_role)
                    prev = p
                exit_arc_end = (cx - hx - arc_r, cy - 2.5 - arc_r, z_bottom)
                if use_arcs:
                    add_seg("arc_ccw", prev, exit_arc_end, i_off=-arc_r, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", prev, exit_arc_end, feed=feed_lead_in, pass_role="lead_in")
                add_seg("cut", exit_arc_end, (exit_arc_end[0] - 3.0, exit_arc_end[1], z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                add_seg("rapid", (exit_arc_end[0] - 3.0, exit_arc_end[1], z_bottom), (exit_arc_end[0] - 3.0, exit_arc_end[1], safe_z))
    return segs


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


def _clip_poly_rect(points: list, lx: float, ly: float) -> list:
    """用 Shapely 把 polygon 裁到工件矩形 [0,lx]×[0,ly]（统一几何内核第一步）。

    裁剪后对仍然「像圆弧」的边界段做圆拟合 + 弦高 ≤0.01mm 的自适应重采样：
    64 点低分辨率圆被裁后单弦弦高约 0.03mm（半径越大越夸张）→ 仿真边界锯齿；
    只平滑弧段（含弧与裁剪直边的桥接点），工件边界直边与尖角保持原样。
    """
    try:
        from shapely.geometry import Polygon as _SP, box as _sbox
        g = _SP([(float(p[0]), float(p[1])) for p in points]).intersection(_sbox(0.0, 0.0, lx, ly))
        if g.geom_type == "MultiPolygon" and not g.is_empty:
            g = max(g.geoms, key=lambda q: q.area)
        if g.geom_type == "Polygon" and not g.is_empty:
            coords = [[float(x), float(y)] for x, y in list(g.exterior.coords)[:-1]]
            try:
                _sm = smooth_arc_polygon(coords, (0.0, 0.0, float(lx), float(ly)))
                if _sm and len(_sm) >= 3:
                    _sg = _SP([(float(q[0]), float(q[1])) for q in _sm])
                    # 平滑只允许小幅改变面积（防止误拟合成别的形状）
                    if _sg.is_valid and g.area > 1e-9 and 0.97 * g.area <= _sg.area <= 1.03 * g.area:
                        coords = _sm
            except Exception:
                pass
            return coords
        return []
    except Exception:
        return points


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
            if (f.chamfer or 0.0) >= 0.15:
                derived_edges.append(
                    FeatureItem(
                        id=f"{f.id}__ch",
                        name=f"{f.name} 倒斜角 C{f.chamfer:g}",
                        type="chamfer_edge",
                        x=f.x,
                        y=f.y,
                        diameter=f.diameter,
                        length=f.length,
                        width=f.width,
                        depth=f.chamfer,
                        chamfer=f.chamfer,
                    )
                )
            elif (f.top_fillet or 0.0) >= 0.2:
                derived_edges.append(
                    FeatureItem(
                        id=f"{f.id}__fil",
                        name=f"{f.name} 顶口倒圆角 R{f.top_fillet:g}",
                        type="fillet_edge",
                        x=f.x,
                        y=f.y,
                        diameter=f.diameter,
                        length=f.length,
                        width=f.width,
                        depth=f.top_fillet,
                        top_fillet=f.top_fillet,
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
        "contour": 3,
        "chamfer_edge": 4,
        "fillet_edge": 5,
        "engrave_text": 6,
        "engrave_image": 6,
        "surface_finish": 5.5,
        "surface_waterline": 5.5,
        "surface_rough": 5.5,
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
            is_steel_mat = material.id in ("a3_steel", "steel_45", "ss_304")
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
            flute_length=tool.flute_length,
            stickout=tool.stickout,
            shank_diameter=tool.shank_diameter,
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

        segs = _build_operation_toolpath(op, feat, part, ox, oy, use_arcs=use_arcs, start_xy=cur_tool_xy, through_allowance=_through_allow_eff)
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
                est_sec += dist / max(s.feed or feed_xy, 40) * 60.0
        op.estimated_seconds = round(est_sec, 1)

        operations.append(op)
        all_segments.extend(segs)

    # ===== 自动为带 thread_spec（M3~M12）的螺纹孔追加刚性攻丝（三菱 M29+G84）或螺旋螺纹铣削（桌面机）工序 =====
    thread_holes = [
        f
        for f in part.features
        if f.enabled and f.type == "hole" and f.thread_spec and f.thread_spec.upper().strip() in metric_thread_table
    ]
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
            tap_rpm = 300 if material.id in ("a3_steel", "steel_45", "ss_304") else 500
            tap_feed = int(round(tap_rpm * pitch))
            t_num = 11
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
            tm_rpm = min(machine.max_rpm, 3600 if material.id in ("a3_steel", "steel_45", "ss_304") else 6000)
            tm_feed = 140 if material.id in ("a3_steel", "steel_45", "ss_304") else 260
            t_num = 12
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

    return operations, all_segments, tool_changes
