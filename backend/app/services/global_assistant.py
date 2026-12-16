"""全局 AI 助手：一条自然语言指令 -> 可应用的全局调整（机床 / 材料 / 后处理 / 工艺覆盖）。"""
from __future__ import annotations

import json
from typing import Any, Optional

from app.models.schemas import (
    AgentSettings,
    GlobalCommandRequest,
    GlobalCommandResponse,
    OperationOverride,
)
from app.services.ai_service import (
    _extract_json_block,
    _post_chat_completions_with_retry,
    _reasoning_effort_for,
    _resolve_effective_config,
)
from app.services.agent_service import _merge_agent_overrides, _merge_agent_settings

_GLOBAL_SYSTEM_PROMPT = (
    "你是 AICNC Studio 的全局 AI 助手。用户会用一句大白话要求修改整个项目的设置，"
    "例如换机床、换材料、打开/关闭后处理开关、调转速/进给/切深、换刀、改通槽超程等。"
    "请只返回一个严格 JSON 对象，不要输出别的文字：\n"
    "{\n"
    '  "summary": "一句话中文说明（<=30字）",\n'
    '  "machine_id": null 或 "现有 machines 列表里的 id",\n'
    '  "material_id": null 或 "现有 materials 列表里的 id",\n'
    '  "settings": { 可选的修改项 },\n'
    '  "overrides": [ {"feature_id":"...", "rpm":1200, ...} ],\n'
    '  "goto_step": null 或 1~5\n'
    "}\n"
    "硬性约束：\n"
    "- 只能改用户那句话说到的内容，没提到的不要动；不需要改的字段省略或 null。\n"
    "- settings 只能从以下键里选：use_arcs, use_line_numbers, use_hsm_smoothing, include_flip_setup, "
    "work_rotation_deg, include_dry_run_trace, include_soft_jaw_fixture, minimize_tool_changes, "
    "cut_aggressiveness(conservative|standard|performance), tool_change_mode(split_by_tool|manual_m00|atc)。\n"
    "- overrides 的 field 只能从：tool_id, rpm, feed_xy, feed_z, feed_finish, feed_ramp, max_feed_xy, ramp_angle_deg(0.5~45), step_down, step_over, "
    "cut_direction(climb|conventional|auto), slot_strategy(trochoidal|linear_ramp|auto), anti_witness_mark, "
    "spring_pass, use_cutter_comp, coolant, corner_decel_pct, overshoot_mm。\n"
    "- tool_id 必须填 tools 列表中真实存在的 id；用户说「用 Ø4 刀 / T5 刀」时从 tools 找最匹配的 id。"
    "用户只说换刀但没指定哪个特征，就对所有最相关特征（槽/型腔等）填同一把刀。\n"
    "- 用户说「通槽两端/超程/延伸 XX mm」→ 对相关 slot 特征填 overshoot_mm。\n"
    "- 用户说「换机床 / 换材料」→ 只能从 machines / materials 列表里选 id；否则填 null。\n"
    "- 用户说「去第 N 步 / 打开仿真」等 → goto_step 填 1~5；否则 null。\n"
    "- 不认识或含糊的要求：summary 说明无法理解，其他字段全部 null/空。\n"
)

_GLOBAL_SYSTEM_PROMPT += (
    "\n【@ 引用】context.user_mentions 是用户用 @ 选中的引用：kind=machine → 若用户要求换机床就填该 id 到 machine_id；kind=material → material_id；"
    "kind=tool → 让相关特征 overrides.tool_id 为该 id；kind=feature → 用户这句默认针对该特征（feature_id 用它）。没被 @ 的不要改。"
)


async def run_global_assistant(req: GlobalCommandRequest) -> GlobalCommandResponse:
    provider, base_url, api_key, model, temperature = _resolve_effective_config(req.ai_config)
    if not (api_key or provider == "ollama"):
        return GlobalCommandResponse(
            used_live_ai=False,
            summary="未配置 AI Key，无法使用全局 AI 助手；请先在顶部模型设置里填 Key。",
        )

    machine_ids = [m.id for m in req.machines]
    material_ids = [m.id for m in req.materials]
    context = {
        "user_request": req.goal,
        "current": {
            "machine_id": req.machine.id,
            "machine_name": req.machine.short_name,
            "material_id": req.part.material_id,
            "settings": req.settings.model_dump(),
            "overrides": [o.model_dump(exclude_none=True) for o in req.overrides],
        },
        "machines": [m.model_dump() for m in req.machines],
        "materials": [m.model_dump() for m in req.materials],
        "tools": [
            {"id": t.id, "t_number": t.t_number, "name": t.name, "type": t.type,
             "diameter": t.diameter, "enabled": t.enabled}
            for t in req.tools
        ],
        "features": [
            {"id": f.id, "name": f.name, "type": f.type, "x": f.x, "y": f.y,
             "length": f.length, "width": f.width, "diameter": f.diameter, "depth": f.depth,
             "span_axis": f.span_axis, "thread_spec": f.thread_spec}
            for f in req.part.features
        ],
        "part": {"name": req.part.name, "length_x": req.part.length_x,
                 "width_y": req.part.width_y, "thickness_z": req.part.thickness_z},
        "user_mentions": [m.model_dump() for m in req.mentions],
    }
    messages = [
        {"role": "system", "content": _GLOBAL_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
    ]
    payload: dict[str, Any] = {
        "model": model,
        "temperature": min(float(temperature or 0.15), 0.4),
        "response_format": {"type": "json_object"},
        "messages": messages,
        "max_tokens": 2048,
    }
    if provider == "deepseek":
        payload["reasoning_effort"] = _reasoning_effort_for(req.ai_config)

    try:
        resp = await _post_chat_completions_with_retry(base_url, api_key, payload, timeout_s=60.0, max_retries=2)
        if resp.status_code != 200:
            return GlobalCommandResponse(used_live_ai=False, summary=f"AI 接口返回 {resp.status_code}，请检查 AI 设置。")
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        parsed = _extract_json_block(content)
    except Exception as exc:  # noqa: BLE001
        return GlobalCommandResponse(used_live_ai=False, summary=f"全局 AI 调用失败：{str(exc)[:80]}")

    summary = str(parsed.get("summary") or "已生成全局调整建议").strip()[:120]
    out_machine: Optional[str] = None
    raw_m = parsed.get("machine_id")
    if isinstance(raw_m, str) and raw_m in machine_ids and raw_m != req.machine.id:
        out_machine = raw_m
    out_material: Optional[str] = None
    raw_mat = parsed.get("material_id")
    if isinstance(raw_mat, str) and raw_mat in material_ids and raw_mat != req.part.material_id:
        out_material = raw_mat

    out_settings: Optional[AgentSettings] = None
    if isinstance(parsed.get("settings"), dict) and parsed["settings"]:
        merged, _logs = _merge_agent_settings(parsed["settings"], req.settings)
        if merged != req.settings:
            out_settings = merged

    out_overrides: Optional[list[OperationOverride]] = None
    if isinstance(parsed.get("overrides"), list) and parsed["overrides"]:
        merged_ovs, _ovlogs = _merge_agent_overrides(
            parsed["overrides"], req.overrides, req.part, req.machine, req.tools
        )
        if merged_ovs != req.overrides:
            out_overrides = merged_ovs

    out_step: Optional[int] = None
    try:
        gs = int(parsed.get("goto_step")) if parsed.get("goto_step") is not None else 0
        if 1 <= gs <= 5:
            out_step = gs
    except (TypeError, ValueError):
        pass

    return GlobalCommandResponse(
        used_live_ai=True,
        provider_label=f"{provider.upper()} · {model}",
        summary=summary,
        machine_id=out_machine,
        material_id=out_material,
        settings=out_settings,
        overrides=out_overrides,
        goto_step=out_step,
    )
