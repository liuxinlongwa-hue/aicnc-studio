"""全局 AI 助手：一条自然语言指令 -> 可应用的全局调整（由 global_actions 注册表自动驱动）。"""
from __future__ import annotations

import json
from typing import Any

from app.models.schemas import GlobalCommandRequest, GlobalCommandResponse
from app.services.ai_service import (
    _DEEPSEEK_RETRY_LADDER,
    _build_history_messages,
    _deepseek_needs_retry,
    _extract_json_block,
    _post_chat_completions_with_retry,
    _reasoning_effort_for,
    _resolve_effective_config,
    _response_finish_reason,
)
from app.services.global_actions import (
    GlobalActionContext,
    _check_part_vs_machine_travel,
    _find_tool_idx,
    _norm_tool_type,
    apply_fixture_ops,
    apply_tool_ops,
    build_global_system_prompt,
    dispatch_global_actions,
    list_global_capabilities,
)

__all__ = [
    "run_global_assistant",
    "list_global_capabilities",
    "apply_tool_ops",
    "apply_fixture_ops",
    "_norm_tool_type",
    "_find_tool_idx",
    "_check_part_vs_machine_travel",
]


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
            {
                "id": t.id,
                "t_number": t.t_number,
                "name": t.name,
                "type": t.type,
                "diameter": t.diameter,
                "enabled": t.enabled,
            }
            for t in req.tools
        ],
        "features": [
            {
                "id": f.id,
                "name": f.name,
                "type": f.type,
                "x": f.x,
                "y": f.y,
                "length": f.length,
                "width": f.width,
                "diameter": f.diameter,
                "depth": f.depth,
                "span_axis": f.span_axis,
                "thread_spec": f.thread_spec,
            }
            for f in req.part.features
        ],
        "part": {
            "name": req.part.name,
            "length_x": req.part.length_x,
            "width_y": req.part.width_y,
            "thickness_z": req.part.thickness_z,
            "origin_mode": req.part.origin_mode,
            "stock_top_allowance": req.part.stock_top_allowance,
            "fixtures": [z.model_dump() for z in (req.part.fixtures or [])],
        },
        "machine_travel": {
            "travel_x": req.machine.travel_x,
            "travel_y": req.machine.travel_y,
            "travel_z": req.machine.travel_z,
        },
        "current_safety_checks": list(req.safety_checks[:20]),
        "current_operations": list(req.operations_summary[:25]),
        "user_mentions": [m.model_dump() for m in req.mentions],
    }

    messages = [{"role": "system", "content": build_global_system_prompt()}]
    if req.chat_history:
        messages.extend(_build_history_messages(req.chat_history, limit=12))
    messages.append({"role": "user", "content": json.dumps(context, ensure_ascii=False)})

    payload: dict[str, Any] = {
        "model": model,
        "temperature": min(float(temperature or 0.15), 0.4),
        "response_format": {"type": "json_object"},
        "messages": messages,
        "max_tokens": 4096,
    }
    if provider == "deepseek":
        payload["reasoning_effort"] = _reasoning_effort_for(req.ai_config)

    try:
        resp = await _post_chat_completions_with_retry(base_url, api_key, payload, timeout_s=60.0, max_retries=2)
        if resp.status_code != 200:
            return GlobalCommandResponse(used_live_ai=False, summary=f"AI 接口返回 {resp.status_code}，请检查 AI 设置。")
        data = resp.json()
        content = data["choices"][0]["message"].get("content") or ""
        finish_reason = _response_finish_reason(data)
        if provider == "deepseek":
            for _eff, _budget in _DEEPSEEK_RETRY_LADDER:
                if not _deepseek_needs_retry(content, finish_reason):
                    break
                retry_resp = await _post_chat_completions_with_retry(
                    base_url,
                    api_key,
                    {**payload, "reasoning_effort": _eff, "max_tokens": max(4096, _budget)},
                    timeout_s=60.0,
                    max_retries=1,
                )
                if retry_resp.status_code != 200:
                    break
                data = retry_resp.json()
                content = data["choices"][0]["message"].get("content") or ""
                finish_reason = _response_finish_reason(data)
        parsed = _extract_json_block(content)
    except Exception as exc:  # noqa: BLE001
        return GlobalCommandResponse(used_live_ai=False, summary=f"全局 AI 调用失败：{str(exc)[:80]}")

    summary = str(parsed.get("summary") or "已生成全局调整建议").strip()[:120]

    # 统一由全局动作注册表按顺序分发执行（新增动作无需改动此处）
    ctx = GlobalActionContext(
        req=req,
        machine_ids=machine_ids,
        material_ids=material_ids,
        work_part=req.part.model_copy(deep=True),
    )
    dispatch_global_actions(ctx, parsed)

    # 应用前自动预检：目标机床行程是否超限（防止放大 2 倍后超出机床加工范围）
    from app.data.presets import MACHINES as _PRESET_MACHINES

    target_machine = _PRESET_MACHINES.get(ctx.out_machine) if ctx.out_machine else None
    tx = target_machine.travel_x if target_machine else req.machine.travel_x
    ty = target_machine.travel_y if target_machine else req.machine.travel_y
    tz = target_machine.travel_z if target_machine else req.machine.travel_z
    warnings = _check_part_vs_machine_travel(ctx.work_part, tx, ty, tz)

    return GlobalCommandResponse(
        used_live_ai=True,
        provider_label=f"{provider.upper()} · {model}",
        summary=summary,
        machine_id=ctx.out_machine,
        material_id=ctx.out_material,
        settings=ctx.out_settings,
        overrides=ctx.out_overrides,
        goto_step=ctx.out_step,
        scale_factor=ctx.out_scale,
        updated_part=ctx.work_part if ctx.part_dirty else None,
        part_notes=ctx.part_notes,
        updated_tools=ctx.updated_tools,
        tool_notes=ctx.tool_notes,
        undo_steps=ctx.undo_steps,
        redo_steps=ctx.redo_steps,
        export_action=ctx.export_action,  # type: ignore[arg-type]
        warnings=warnings,
        applied_notes=ctx.applied_notes,
    )
