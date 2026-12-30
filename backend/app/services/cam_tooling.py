"""刀具选择、工步校验与切削参数计算（从 cam_engine.py 抽离）。"""
from __future__ import annotations

import math
from typing import Optional

from app.models.schemas import (
    FeatureItem,
    GlobalCutParams,
    MachineProfile,
    MaterialPreset,
    OperationOverride,
    ToolItem,
)

try:
    from shapely.geometry import Polygon as ShapelyPolygon

    HAS_SHAPELY = True
except Exception:
    HAS_SHAPELY = False

_STEEL_FAMILY_IDS = frozenset({"a3_steel", "steel_45", "steel_40cr", "ss_304", "ss_316", "ti_tc4"})
_HARD_ALLOY_IDS = frozenset({"ss_304", "ss_316", "ti_tc4"})
_ALUMINUM_FAMILY_IDS = frozenset({"al_6061", "al_7075", "al_6063"})
_PLASTIC_FAMILY_IDS = frozenset({"pom", "acrylic", "peek"})
_WOOD_FAMILY_IDS = frozenset({"wood_hard", "wood_mdf"})


def is_steel_material(material_or_id: MaterialPreset | str) -> bool:
    mid = material_or_id.id if hasattr(material_or_id, "id") else str(material_or_id)
    return mid in _STEEL_FAMILY_IDS or mid.startswith(("steel_", "ss_", "ti_"))


def is_hard_alloy_material(material_or_id: MaterialPreset | str) -> bool:
    mid = material_or_id.id if hasattr(material_or_id, "id") else str(material_or_id)
    return mid in _HARD_ALLOY_IDS or mid.startswith(("ss_", "ti_"))


def is_aluminum_material(material_or_id: MaterialPreset | str) -> bool:
    mid = material_or_id.id if hasattr(material_or_id, "id") else str(material_or_id)
    return mid in _ALUMINUM_FAMILY_IDS or mid.startswith("al_")


def is_plastic_material(material_or_id: MaterialPreset | str) -> bool:
    mid = material_or_id.id if hasattr(material_or_id, "id") else str(material_or_id)
    return mid in _PLASTIC_FAMILY_IDS


def is_wood_material(material_or_id: MaterialPreset | str) -> bool:
    mid = material_or_id.id if hasattr(material_or_id, "id") else str(material_or_id)
    return mid in _WOOD_FAMILY_IDS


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
    is_steel = is_steel_material(material)
    is_stainless = is_hard_alloy_material(material)
    is_cast_iron = material.id == "cast_iron"
    is_aluminum = is_aluminum_material(material)
    is_wood = is_wood_material(material)
    is_plastic = is_plastic_material(material)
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
    is_steel = is_steel_material(material)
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


def _should_reuse_shared_mill(
    preferred: Optional[ToolItem],
    feature: FeatureItem,
    candidates: list[ToolItem],
    minimize_tool_changes: bool,
) -> tuple[bool, Optional[str]]:
    """智能权衡「少换刀」vs「防震刀/防龟速」：
    当一刀通吃的小刀对深大特征（如 20mm 深外轮廓/大腔）长径比 > 3.2 且刀库有明显更粗的大刀时，
    拒绝硬用小刀啃大件，自动拆给大刀以兼顾刚性与效率。
    """
    if not minimize_tool_changes or preferred is None:
        return False, None
    if not any(t.id == preferred.id for t in candidates):
        return False, None
    req_depth = float(feature.depth or 0.0) + (1.5 if feature.through else 0.0)
    if req_depth > preferred.flute_length + 0.5:
        return False, f"智能分刀：深度 {req_depth:.1f}mm 超出 Ø{preferred.diameter:g} 有效刃长，已改用更稳妥的粗刀。"
    largest = max(candidates, key=lambda t: t.diameter)
    if feature.type in ("contour", "boss", "pocket") and largest.diameter >= preferred.diameter * 2.0:
        if req_depth / max(preferred.diameter, 1.0) > 4.2:
            return (
                False,
                f"智能分刀：加工深度 {req_depth:.1f}mm 用 Ø{preferred.diameter:g} 小刀深径比过大（>{4.2:g}×D，易震刀且耗时暴涨），已自动切换 Ø{largest.diameter:g} 大刀高效加工。",
            )
    return True, None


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
    is_steel = is_steel_material(material)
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
        if feature.type == "surface_rough":
            bulls = [t for t in steel_tools if t.type == "bull_nose"]
            if bulls:
                chosen = max(bulls, key=lambda t: t.diameter)
                st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, feature.type)
                return chosen, feature.type, st, [
                    f"3D 曲面等高开粗优先选用圆鼻刀 {chosen.name}（R{chosen.corner_radius:g} 抗崩刃）。"
                ] + vmsgs
        balls = [t for t in steel_tools if t.type in ("ball_mill", "bull_nose")]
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
            if t.type in ("end_mill", "bull_nose") and (not is_steel or machine.spindle_kw >= 2.5 or t.diameter <= 6.0)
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
            if t.type in ("end_mill", "bull_nose") and (not is_steel or machine.spindle_kw >= 2.5 or t.diameter <= 6.0)
        ]
        fit_ideal = [t for t in end_mills if t.diameter <= r_corner * 1.85 and t.diameter <= min_span - 0.5]
        fit_tight = [t for t in end_mills if t.diameter <= r_corner * 2.0 and t.diameter <= min_span]

        if fit_ideal:
            _use_shared, _split_note = _should_reuse_shared_mill(preferred_end_mill, feature, fit_ideal, minimize_tool_changes)
            chosen = preferred_end_mill if _use_shared and preferred_end_mill is not None else max(fit_ideal, key=lambda t: t.diameter)
            if _split_note:
                msgs.append(_split_note)
            st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "pocket_adaptive")
            return chosen, "pocket_adaptive", st, msgs + vmsgs
        if fit_tight:
            _use_shared, _split_note = _should_reuse_shared_mill(preferred_end_mill, feature, fit_tight, minimize_tool_changes)
            chosen = preferred_end_mill if _use_shared and preferred_end_mill is not None else max(fit_tight, key=lambda t: t.diameter)
            if _split_note:
                msgs.append(_split_note)
            st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "pocket_adaptive")
            return chosen, "pocket_adaptive", ("warn" if st == "ok" else st), [
                f"当前刀具 Ø{chosen.diameter:g} 紧贴内圆角 R{r_corner:g}，拐角包角大易震刀，建议适当放大 R 角或换小刀清角。"
            ] + msgs + vmsgs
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
            if t.type in ("end_mill", "bull_nose") and (not is_steel or machine.spindle_kw >= 2.5 or t.diameter <= 6.0)
        ]
        if end_mills:
            _use_shared, _split_note = _should_reuse_shared_mill(preferred_end_mill, feature, end_mills, minimize_tool_changes)
            chosen = preferred_end_mill if _use_shared and preferred_end_mill is not None else max(end_mills, key=lambda t: t.diameter)
            if _split_note:
                msgs.append(_split_note)
            st, vmsgs = _validate_tool_against_feature(chosen, feature, machine, material, "boss_mill")
            return chosen, "boss_mill", st, msgs + [f"拉伸凸台外形精修选用 {chosen.name}。"] + vmsgs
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
        if t.type in ("end_mill", "bull_nose") and (not is_steel or machine.spindle_kw >= 2.5 or t.diameter <= 6.0)
    ]
    if end_mills:
        _use_shared, _split_note = _should_reuse_shared_mill(preferred_end_mill, feature, end_mills, minimize_tool_changes)
        chosen = preferred_end_mill if _use_shared and preferred_end_mill is not None else max(end_mills, key=lambda t: t.diameter)
        if _split_note:
            msgs.append(_split_note)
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
    is_steel = is_steel_material(material)
    r_corner = float(feature.corner_radius or 0.0)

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


