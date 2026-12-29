"""从 ai_service.py 拆出的 AI 切削参数优化模块（按机床刚性/材料/刀具给出安全参数）。"""
from __future__ import annotations

import json
from typing import Optional

from app.models.schemas import (
    AIOpParamRecommendation,
    AIOptimizeParamsResponse,
    AIProviderConfig,
    AISuggestedTool,
    MachineProfile,
    MaterialPreset,
    OperationOverride,
    OperationPlan,
    PartModel,
)


async def optimize_cutting_params_with_ai(
    part: PartModel,
    machine: MachineProfile,
    material: MaterialPreset,
    operations: list[OperationPlan],
    cut_aggressiveness: str,
    user_note: str,
    ai_config: Optional[AIProviderConfig],
) -> AIOptimizeParamsResponse:
    """
    AI 工艺参数深度分析与自动设定：
    将机床类型、刚性系数、主轴功率与驱动特性、冷却方式、材料牌号及每道工序当前基准参数发给大模型，
    结合新手保守原则输出每道工序最优保守 Z 下刀深 (ap)、步距 (ae)、转速 S、进给 F、顺逆铣与去接刀纹设置，
    并在后端严格做物理安全包络钳制（绝不允许 AI 幻觉输出超转速或超吃刀深度的危险参数）。
    """
    valid_ops = [op for op in operations if op.tool_number > 0]
    from app.services.ai_service import (
        _extract_json_block,
        _material_std_ctx,
        _post_chat_completions_with_retry,
        _reasoning_effort_for,
        _resolve_effective_config,
    )
    provider, base_url, api_key, model, _ = _resolve_effective_config(ai_config)
    style_cn = {"conservative": "保守安全(首件防断刀)", "standard": "标准车间", "performance": "高效生产"}.get(
        cut_aggressiveness, "保守安全"
    )
    cool_cn = {"flood": "水冷切削液(M08)", "mql_mist": "微量雾冷(M07)", "dry_air": "干切/吹气"}.get(
        machine.coolant_mode, "水冷"
    )

    if not valid_ops:
        return AIOptimizeParamsResponse(
            used_live_ai=False,
            provider_label="物理引擎校验",
            summary="当前没有有效匹配到刀具的工序，请先补充刀库或修复特征尺寸。",
            safety_principles=[],
            recommendations=[],
            overrides=[],
        )

    def _clamp_and_build(
        raw_items: list[dict],
        summary_txt: str,
        principles: list[str],
        live: bool,
        prov_label: str,
        raw_suggested_tools: Optional[list] = None,
    ) -> AIOptimizeParamsResponse:
        _st_sug: list[AISuggestedTool] = []
        for _s in (raw_suggested_tools or [])[:3]:
            if not isinstance(_s, dict):
                continue
            try:
                _dia = float(_s.get("diameter") or 0)
                if _dia <= 0:
                    continue
                _typ = str(_s.get("type") or "end_mill")
                if _typ not in ("end_mill", "ball_mill", "chamfer_mill", "v_bit", "drill", "face_mill"):
                    _typ = "end_mill"
                _flen = float(_s.get("flute_length") or max(6.0, round(_dia * 4, 1)))
                _stick = float(_s.get("stickout") or max(_flen + 10, 24))
                _st_sug.append(AISuggestedTool(
                    name=str(_s.get("name") or f"Ø{_dia:g} AI 建议刀").strip(),
                    type=_typ, diameter=round(_dia, 2),
                    flutes=max(1, min(8, int(_s.get("flutes") or 4))),
                    flute_length=round(_flen, 1), stickout=round(_stick, 1),
                    material=str(_s.get("material") or "硬质合金"),
                    coating=str(_s.get("coating") or "AlTiN"),
                    suitable_for_steel=bool(_s.get("suitable_for_steel", True)),
                    reason=str(_s.get("reason") or ""),
                ))
            except Exception:
                continue
        op_by_fid = {o.feature_id: o for o in valid_ops}
        recs: list[AIOpParamRecommendation] = []
        ovs: list[OperationOverride] = []
        ap_max_mult = 1.15 if cut_aggressiveness == "conservative" else 1.35

        seen_fids: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            fid = str(item.get("feature_id") or "")
            base_op = op_by_fid.get(fid)
            if not base_op or fid in seen_fids:
                continue
            seen_fids.add(fid)

            # 物理安全包络钳制：绝对禁止超出机床主轴极限或过激切深
            raw_rpm = int(float(item.get("rpm", base_op.rpm)))
            safe_rpm = int(max(machine.min_rpm, min(machine.max_rpm, round(raw_rpm / 50.0) * 50)))

            raw_ap = float(item.get("step_down", base_op.step_down))
            min_ap = 0.08 if base_op.op_type in ("engrave_text", "engrave_image") else 0.12
            max_ap = max(base_op.step_down * ap_max_mult, min_ap + 0.05)
            safe_ap = round(max(min_ap, min(max_ap, raw_ap)), 2)

            raw_ae = float(item.get("step_over", base_op.step_over))
            safe_ae = round(max(0.20, min(base_op.tool_diameter * 0.72, raw_ae)), 2)

            raw_fxy = int(float(item.get("feed_xy", base_op.feed_xy)))
            safe_fxy = int(max(40, min(base_op.feed_xy * 1.35, round(raw_fxy / 5.0) * 5)))

            raw_fz = int(float(item.get("feed_z", base_op.feed_z)))
            safe_fz = int(max(20, min(max(base_op.feed_z * 1.25, safe_fxy * 0.45), round(raw_fz / 5.0) * 5)))

            raw_dir = str(item.get("cut_direction") or "auto")
            safe_dir = raw_dir if raw_dir in ("auto", "climb", "conventional") else "auto"
            anti_wm = bool(item.get("anti_witness_mark", base_op.anti_witness_mark))
            spring_p = bool(item.get("spring_pass", base_op.spring_pass))
            reason = str(item.get("reason") or f"按 {material.code} + {machine.short_name} 物理刚性保守设定 Z 下刀 {safe_ap}mm。")

            recs.append(
                AIOpParamRecommendation(
                    feature_id=fid,
                    feature_name=base_op.feature_name,
                    op_label=base_op.op_label,
                    tool_name=f"T{base_op.tool_number:02d} {base_op.tool_name}",
                    rpm=safe_rpm,
                    feed_xy=safe_fxy,
                    feed_z=safe_fz,
                    step_down=safe_ap,
                    step_over=safe_ae,
                    cut_direction=safe_dir,  # type: ignore[arg-type]
                    anti_witness_mark=anti_wm,
                    spring_pass=spring_p,
                    reason=reason,
                )
            )
            _extra_ov = {}
            _slot_st = str(item.get("slot_strategy") or "")
            if _slot_st in ("auto", "trochoidal", "linear_ramp"):
                _extra_ov["slot_strategy"] = _slot_st
            _hole_st = str(item.get("hole_strategy") or "")
            if _hole_st in ("auto", "peck_drill", "helical_bore"):
                _extra_ov["hole_strategy"] = _hole_st
            _tool_id = str(item.get("tool_id") or "").strip()
            if _tool_id:
                _extra_ov["tool_id"] = _tool_id
            ovs.append(
                OperationOverride(
                    feature_id=fid,
                    rpm=safe_rpm,
                    feed_xy=safe_fxy,
                    feed_z=safe_fz,
                    step_down=safe_ap,
                    step_over=safe_ae,
                    cut_direction=safe_dir,  # type: ignore[arg-type]
                    anti_witness_mark=anti_wm,
                    spring_pass=spring_p,
                    **_extra_ov,
                )
            )

        # 补齐 AI 遗漏的工序（使用物理安全基准）
        for base_op in valid_ops:
            if base_op.feature_id in seen_fids:
                continue
            recs.append(
                AIOpParamRecommendation(
                    feature_id=base_op.feature_id,
                    feature_name=base_op.feature_name,
                    op_label=base_op.op_label,
                    tool_name=f"T{base_op.tool_number:02d} {base_op.tool_name}",
                    rpm=base_op.rpm,
                    feed_xy=base_op.feed_xy,
                    feed_z=base_op.feed_z,
                    step_down=base_op.step_down,
                    step_over=base_op.step_over,
                    cut_direction="auto",
                    anti_witness_mark=base_op.anti_witness_mark,
                    spring_pass=base_op.spring_pass,
                    reason=base_op.param_recommendation or "采用物理模型安全保守基准参数。",
                )
            )
            ovs.append(
                OperationOverride(
                    feature_id=base_op.feature_id,
                    rpm=base_op.rpm,
                    feed_xy=base_op.feed_xy,
                    feed_z=base_op.feed_z,
                    step_down=base_op.step_down,
                    step_over=base_op.step_over,
                )
            )

        # 确定性补刀建议：若工序有「近满刀切槽」警告且 AI 没给 suggested_tools → 自动算出合适的细一点立铣刀
        if not _st_sug:
            for _o in valid_ops:
                if any("近满刀" in _m for _m in _o.messages):
                    _feat = next((f for f in part.features if f.id == _o.feature_id), None)
                    if _feat is not None and getattr(_feat, "type", "") == "slot" and _feat.width:
                        _w = float(_feat.width)
                        _d = round(_w * 0.72, 1)
                        if _d >= 0.5:
                            _st_sug.append(AISuggestedTool(
                                name=f"Ø{_d:g} 4刃钢用立铣刀", type="end_mill", diameter=_d, flutes=4,
                                flute_length=round(max(6.0, _d * 4), 1), stickout=24.0,
                                material="硬质合金", coating="AlTiN", suitable_for_steel=True,
                                reason=f"槽宽 {_w:g}mm → Ø{_d:g} 只占 {_d / _w * 100:.0f}%，换它就能走摆线铣槽",
                            ))
                        break
        return AIOptimizeParamsResponse(
            used_live_ai=live,
            provider_label=prov_label,
            summary=summary_txt,
            safety_principles=principles,
            recommendations=recs,
            overrides=ovs,
            suggested_tools=_st_sug,
        )

    if api_key or provider == "ollama":
        system_prompt = (
            "你是拥有 20 年车间实战经验的三轴 CNC 工艺专家（精通三菱 M60/M70 无刀库立加与 FluidNC 750W 伺服桌面机）。\n"
            "请根据用户当前的【机床刚性/主轴功率与驱动类型/冷却方式】、【工件材料】和【每道工序所用刀具与特征】，"
            "给出稳妥、保守、绝不断刀不闷车的专业切削参数（尤其是每次 Z 下刀深度 step_down、径向步距 step_over、转速 rpm、平面进给 feed_xy、Z下刀进给 feed_z、顺/逆铣方向及去接刀纹/光刀策略）。\n"
            "原则：\n"
            "0. 先看上下文 material 的标准切削数据：vc_range_text 线速 / fz_range_text 每齿进给 / recommended_flutes 刃数 / recommended_tool 推荐刀 / ap_ratio / ae_ratio；推荐的 rpm 须按 rpm=1000×Vc÷(π×D) 从标准线速算出，step_down/step_over 不得超出标准比例，再按 machine.category（industrial 工业机 / desktop 桌面机）+ spindle_kw + rigidity_factor 做保守修正。\n"
            "   · 若 warnings 属「选刀/策略」问题（如近满刀切槽），请在顶层加 suggested_tools：{\"name\":\"Ø3 4刃钢用立铣刀\",\"type\":\"end_mill\",\"diameter\":3.0,\"flutes\":4,\"flute_length\":12,\"stickout\":24,\"coating\":\"AlTiN\",\"suitable_for_steel\":true,\"reason\":\"槽宽4.2→Ø3可走摆线铣槽\"}（前端会有「一键添加」按钮，加上后该槽自动改走摆线铣槽）。\n"
            "   · item 里也可带策略/选刀字段：slot_strategy（auto|trochoidal|linear_ramp）、hole_strategy（auto|peck_drill|helical_bore）、tool_id（ctx.tools 里的 id，换用库里已有刀）→ 会自动变成 overrides 应用。\n"
            "   · operations[].warnings 是系统对这道工序的提醒（如近满刀切槽 Ø4 / 槽宽4.2）—— 若警告属「选刀/策略」问题（换小刀、改摆线铣槽），参数改不动它：请在 summary 或该条 reason 里直接给中文建议，别只改数值。\n"
            "1. 首件与新手优先保守：飞面大刀盘切钢 Z 下刀应 ≤ 0.40~0.50mm；750W 伺服切 A3 钢 Ø6 立铣刀 Z 下刀 ≤ 0.18~0.25mm；304 不锈钢严禁干切且严禁每齿进给过低蹭刃硬化。\n"
            "2. 严格返回 JSON 对象（json_object 模式）：\n"
            "{\n"
            '  "summary": "2句大白话总评这套机床+材料组合的加工风险点与核心策略",\n'
            '  "safety_principles": ["要点1：Z下刀策略...", "要点2：冷却排屑...", "要点3：防接刀纹与首件试切倍率..."],\n'
            '  "items": [\n'
            '    {"feature_id":"...", "rpm": 3200, "feed_xy": 280, "feed_z": 70, "step_down": 0.25, "step_over": 1.6, "cut_direction": "climb|conventional|auto", "anti_witness_mark": true, "spring_pass": true, "reason": "简明说明为何这样设Z深与进给"}\n'
            "  ],\n"
            '  "suggested_tools": [{"name":"Ø3 4刃钢用立铣刀","type":"end_mill","diameter":3.0,"flutes":4,"flute_length":12,"stickout":24,"coating":"AlTiN","suitable_for_steel":true,"reason":"槽宽4.2mm→Ø3 只占71%，可走摆线铣槽"}]\n'
            "}"
        )
        ctx = {
            "cut_style": style_cn,
            "user_note": user_note or "请按我的机床刚性和材料给出偏保守、稳定可靠的切削参数和每次 Z 轴吃刀深度。",
            "machine": {
                "name": machine.name,
                "category": machine.category,
                "controller": machine.controller,
                "spindle_kw": machine.spindle_kw,
                "spindle_type": machine.spindle_type,
                "min_rpm": machine.min_rpm,
                "max_rpm": machine.max_rpm,
                "rigidity_factor": machine.rigidity_factor,
                "coolant_mode": cool_cn,
                "has_atc": machine.has_atc,
                "has_flood_coolant": machine.has_flood_coolant,
            },
            "material": {**_material_std_ctx(material), "coolant_advice": material.coolant_advice},
            "operations": [
                {
                    "feature_id": o.feature_id,
                    "feature_name": o.feature_name,
                    "op_type": o.op_type,
                    "op_label": o.op_label,
                    "status": o.status,
                    "warnings": list(o.messages[:3]),
                    "tool_name": o.tool_name,
                    "tool_diameter": o.tool_diameter,
                    "tool_number": o.tool_number,
                    "flute_length": o.flute_length,
                    "stickout": o.stickout,
                    "shank_diameter": o.shank_diameter,
                    "baseline_rpm": o.rpm,
                    "baseline_spindle_direction": o.spindle_direction,
                    "baseline_feed_xy": o.feed_xy,
                    "baseline_feed_z": o.feed_z,
                    "baseline_feed_finish": o.feed_finish,
                    "baseline_feed_ramp": o.feed_ramp,
                    "baseline_ramp_angle_deg": o.ramp_angle_deg,
                    "baseline_corner_decel_pct": o.corner_decel_pct,
                    "baseline_step_down": o.step_down,
                    "baseline_step_over": o.step_over,
                    "baseline_vc_m_min": o.vc_m_min,
                    "baseline_fz_mm": o.fz_mm,
                    "baseline_torque_nm": o.torque_nm,
                    "baseline_load_pct": o.load_percent,
                    "baseline_estimated_seconds": o.estimated_seconds,
                    "baseline_coolant": o.coolant,
                    "baseline_coolant_mode": o.coolant_mode,
                    "baseline_cut_direction": o.cut_direction_used,
                    "baseline_anti_witness_mark": o.anti_witness_mark,
                    "baseline_spring_pass": o.spring_pass,
                    "baseline_overshoot_mm": o.overshoot_mm,
                    "baseline_drill_mode": o.drill_mode,
                    "baseline_peck_q": o.peck_q,
                    "baseline_thread_spec": o.thread_spec,
                    "baseline_thread_pitch": o.thread_pitch,
                }
                for o in valid_ops
            ],
            "tools": [
                {"id": o.tool_id, "t": o.tool_number, "name": o.tool_name, "diameter": o.tool_diameter,
                 "flute_length": o.flute_length, "stickout": o.stickout,
                 "shank_diameter": o.shank_diameter}
                for o in {o.tool_number: o for o in valid_ops}.values()
            ],
            "total_estimated_seconds": round(sum(o.estimated_seconds for o in valid_ops), 1),
        }
        payload = {
            "model": model,
            "temperature": 0.15,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(ctx, ensure_ascii=False)},
            ],
            "max_tokens": 3072,
        }
        if provider == "deepseek":
            payload["reasoning_effort"] = _reasoning_effort_for(ai_config)

        try:
            resp = await _post_chat_completions_with_retry(base_url, api_key, payload, timeout_s=50.0, max_retries=2)
            if resp.status_code == 200:
                data = resp.json()
                actual_model = data.get("model", model)
                parsed = _extract_json_block(data["choices"][0]["message"]["content"])
                return _clamp_and_build(
                    raw_items=parsed.get("items") or [],
                    summary_txt=str(parsed.get("summary") or f"已由 {actual_model} 结合 {machine.short_name} 与 {material.name} 制定保守切削参数方案。"),
                    principles=[str(x) for x in (parsed.get("safety_principles") or [])][:5],
                    live=True,
                    prov_label=f"{provider.upper()} · {actual_model}",
                    raw_suggested_tools=(parsed.get("suggested_tools") if isinstance(parsed, dict) else None),
                )
        except Exception:
            pass

    # 离线物理兜底方案（更偏保守的 Z 下刀 + 防振刀精修光刀）
    offline_items = []
    for o in valid_ops:
        ap_safe = round(max(0.12, o.step_down * 0.85), 2)
        f_safe = max(45, int(round(o.feed_xy * 0.90 / 5.0) * 5))
        fz_safe = max(25, int(round(o.feed_z * 0.88 / 5.0) * 5))
        offline_items.append(
            {
                "feature_id": o.feature_id,
                "rpm": o.rpm,
                "feed_xy": f_safe,
                "feed_z": fz_safe,
                "step_down": ap_safe,
                "step_over": o.step_over,
                "cut_direction": "conventional" if machine.category == "desktop" else "climb",
                "anti_witness_mark": True,
                "spring_pass": o.op_type in ("pocket_adaptive", "slot_trochoidal", "contour_finish"),
                "reason": f"按 {machine.short_name}（刚性 {machine.rigidity_factor:.2f} / {machine.spindle_kw}kW）切 {material.code}，Z 每次下刀压至 {ap_safe}mm 并开启侧壁光刀防弹刀。",
            }
        )
    return _clamp_and_build(
        raw_items=offline_items,
        summary_txt=f"已根据 {machine.short_name}（{machine.spindle_kw}kW · 刚性 {machine.rigidity_factor:.2f} · {cool_cn}）与 {material.name} 生成偏保守首件参数方案（Z 下刀再降 15%，开启精修光刀）。",
        principles=[
            "飞面全程在毛坯外 6mm 空气区下 Z，再平推咬入 + U 形圆弧转行 + 末层薄精修光面。",
            "型腔/大孔全部螺旋斜坡下刀，无实心直扎，单层 Z 吃刀保守控制在安全扭矩内。",
            "首件试切建议机床进给倍率打到 40%~50%，听声音稳后再逐步拉到 100%。",
        ],
        live=False,
        prov_label="本地物理保守配参引擎",
    )
