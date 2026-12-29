"""全局 AI 助手的可扩展动作注册表（Single Source of Truth）。

设计目标：
- 以后新增任何全局能力（例如新参数、新批量操作、新视图指令），只需用 `@register_global_action(...)`
  注册一处：
  1. `build_global_system_prompt()` 会自动把字段 schema 与规则拼入 LLM 系统提示词；
  2. `dispatch_global_actions()` 会自动按顺序分发执行；
  3. `list_global_capabilities()` 会自动通过 `GET /api/ai/global-capabilities` 暴露给前端/调试工具；
  4. `applied_notes` 会自动渲染在前端预览清单里，无需逐个文件补丁。
- 枚举与字段列表（OriginMode / ToolType / AgentSettings / OperationOverride / SUPPORTED_DSL_OPS）
  全部直接从 Pydantic 模型与 `ai_dsl` 实时自省，避免「改了一处、另一处忘改」。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional, get_args

from app.models.schemas import (
    AgentSettings,
    FixtureZone,
    GlobalCommandRequest,
    OperationOverride,
    OriginMode,
    PartModel,
    ToolItem,
    ToolType,
)
from app.services.agent_service import _merge_agent_overrides, _merge_agent_settings
from app.services.ai_dsl import SUPPORTED_DSL_OPS, apply_ai_dsl_ops, scale_part_uniformly


@dataclass
class GlobalActionContext:
    req: GlobalCommandRequest
    machine_ids: list[str]
    material_ids: list[str]
    work_part: PartModel
    part_dirty: bool = False
    part_notes: list[str] = field(default_factory=list)
    updated_tools: Optional[list[ToolItem]] = None
    tool_notes: list[str] = field(default_factory=list)
    out_machine: Optional[str] = None
    out_material: Optional[str] = None
    out_settings: Optional[AgentSettings] = None
    out_overrides: Optional[list[OperationOverride]] = None
    out_step: Optional[int] = None
    out_scale: Optional[float] = None
    undo_steps: int = 0
    redo_steps: int = 0
    export_action: Optional[str] = None
    applied_notes: list[str] = field(default_factory=list)


ActionHandler = Callable[[GlobalActionContext, Any], None]
HintBuilder = Callable[[], str]


@dataclass
class GlobalActionSpec:
    name: str
    json_spec: str | HintBuilder
    rule: str | HintBuilder
    handler: ActionHandler
    order: int = 100
    description: str = ""


GLOBAL_ACTIONS: dict[str, GlobalActionSpec] = {}


def register_global_action(
    name: str,
    *,
    json_spec: str | HintBuilder,
    rule: str | HintBuilder,
    order: int = 100,
    description: str = "",
) -> Callable[[ActionHandler], ActionHandler]:
    """装饰器：向全局 AI 注册一个自适应动作（同时驱动 Prompt、分发与能力查询）。"""

    def _decorator(fn: ActionHandler) -> ActionHandler:
        GLOBAL_ACTIONS[name] = GlobalActionSpec(
            name=name,
            json_spec=json_spec,
            rule=rule,
            handler=fn,
            order=order,
            description=description,
        )
        return fn

    return _decorator


def _resolve_text(v: str | HintBuilder) -> str:
    return v() if callable(v) else v


def build_global_system_prompt() -> str:
    """根据当前已注册的动作与 Pydantic/DSL 元数据动态生成系统提示词。"""
    specs = sorted(GLOBAL_ACTIONS.values(), key=lambda s: (s.order, s.name))
    json_lines = ['  "summary": "一句话中文说明（<=30字）",']
    rule_lines: list[str] = [
        "- 只能改用户那句话说到的内容，没提到的不要动；不需要改的字段省略或 null。",
    ]
    for i, sp in enumerate(specs):
        comma = "," if i < len(specs) - 1 else ""
        json_lines.append(f'  "{sp.name}": {_resolve_text(sp.json_spec)}{comma}')
        rule_text = _resolve_text(sp.rule).strip()
        if rule_text:
            rule_lines.append(rule_text)

    rule_lines.extend(
        [
            "- 上下文中包含 current_safety_checks（安检拦截/提醒）和 current_operations（跳过/警告/工时/负载）：用户问「为什么拦截/报错/导不出去」时，用 summary 直接给出明确原因，并尽可能直接给出可执行的修复操作。",
            "- 不认识或含糊的要求：summary 说明无法理解，其他字段全部 null/空。",
            "【@ 引用】context.user_mentions 是用户用 @ 选中的引用：kind=machine → 若用户要求换机床就填该 id 到 machine_id；kind=material → material_id；kind=tool → 让相关特征 overrides.tool_id 为该 id；kind=feature → 用户这句默认针对该特征（feature_id 用它）。没被 @ 的不要改。",
        ]
    )

    return (
        "你是 AICNC Studio 的全局 AI 助手。用户会用一句大白话要求修改整个项目的设置，"
        "例如换机床、换材料、打开/关闭后处理开关、调转速/进给/切深、换刀、建模修改、夹具、撤销或导出。"
        "请只返回一个严格 JSON 对象，不要输出别的文字：\n{\n"
        + "\n".join(json_lines)
        + "\n}\n硬性约束：\n"
        + "\n".join(rule_lines)
    )


def dispatch_global_actions(ctx: GlobalActionContext, parsed: dict[str, Any]) -> None:
    """按注册顺序执行 LLM 输出中所有非空的动作字段。"""
    if not isinstance(parsed, dict):
        return
    for sp in sorted(GLOBAL_ACTIONS.values(), key=lambda s: (s.order, s.name)):
        if sp.name not in parsed:
            continue
        raw = parsed.get(sp.name)
        if raw is None or raw == "" or raw == [] or raw == {}:
            continue
        sp.handler(ctx, raw)


def list_global_capabilities() -> list[dict[str, Any]]:
    """自省接口数据：返回当前全局 AI 全部已注册动作及自省枚举。"""
    specs = sorted(GLOBAL_ACTIONS.values(), key=lambda s: (s.order, s.name))
    return [
        {
            "name": sp.name,
            "order": sp.order,
            "description": sp.description,
            "json_spec": _resolve_text(sp.json_spec),
        }
        for sp in specs
    ]


# ---------------- 复用的确定性执行原语 ----------------


def _norm_tool_type(raw_val: Any) -> str:
    valid = set(get_args(ToolType))
    v = str(raw_val or "end_mill").strip().lower()
    if v in valid:
        return v
    if any(k in v for k in ("face", "飞面", "面铣", "刀盘")):
        return "face_mill"
    if any(k in v for k in ("center", "定心", "中心钻")):
        return "center_drill"
    if any(k in v for k in ("drill", "钻")):
        return "drill"
    if any(k in v for k in ("chamfer", "倒角")):
        return "chamfer_mill"
    if any(k in v for k in ("v_bit", "vbit", "engr", "刻字", "尖刀")):
        return "v_bit"
    if any(k in v for k in ("ball", "球")):
        return "ball_mill"
    return "end_mill"


def _find_tool_idx(tools: list[ToolItem], raw: dict[str, Any]) -> Optional[int]:
    tid = str(raw.get("tool_id") or raw.get("id") or "").strip()
    if tid:
        for i, t in enumerate(tools):
            if t.id == tid:
                return i
    if raw.get("t_number") is not None:
        try:
            tn = int(raw["t_number"])
            for i, t in enumerate(tools):
                if t.t_number == tn:
                    return i
        except (TypeError, ValueError):
            pass
    if raw.get("diameter") is not None:
        try:
            d = float(raw["diameter"])
            for i, t in enumerate(tools):
                if abs(t.diameter - d) < 0.05:
                    return i
        except (TypeError, ValueError):
            pass
    return None


def apply_tool_ops(tools: list[ToolItem], ops: list[dict[str, Any]]) -> tuple[list[ToolItem], list[str]]:
    """执行全局 AI 的刀库增删改操作，返回 (updated_tools, notes)。"""
    out = [t.model_copy(deep=True) for t in tools]
    notes: list[str] = []
    used_ids = {t.id for t in out}
    for raw in ops or []:
        if not isinstance(raw, dict):
            continue
        op = str(raw.get("op") or "").strip().lower()
        try:
            if op == "add_tool":
                diam = float(raw.get("diameter", 6.0))
                if diam <= 0.1 or diam > 200:
                    notes.append(f"⚠ 刀具直径非法：{diam}")
                    continue
                t_type = _norm_tool_type(raw.get("type"))
                used_tn = {t.t_number for t in out}
                tn = int(raw["t_number"]) if raw.get("t_number") is not None else max(used_tn, default=0) + 1
                while tn in used_tn:
                    tn += 1
                idx = 1
                while f"t_ai_{idx}" in used_ids:
                    idx += 1
                new_id = f"t_ai_{idx}"
                used_ids.add(new_id)
                flute_len = max(2.0, float(raw.get("flute_length", max(8.0, diam * 3.0))))
                stickout = max(flute_len + 4.0, float(raw.get("stickout", flute_len + 12.0)))
                name = str(raw.get("name") or f"Ø{diam:g} {t_type}")
                out.append(
                    ToolItem(
                        id=new_id,
                        t_number=tn,
                        name=name,
                        type=t_type,  # type: ignore[arg-type]
                        diameter=diam,
                        flutes=max(1, min(12, int(raw.get("flutes", 4)))),
                        flute_length=flute_len,
                        stickout=stickout,
                        shank_diameter=float(raw["shank_diameter"]) if raw.get("shank_diameter") else None,
                        corner_radius=max(0.0, float(raw.get("corner_radius", 0.0) or 0.0)),
                        material=str(raw.get("material") or "整体硬质合金"),
                        coating=str(raw.get("coating") or "AlTiN"),
                        suitable_for_steel=bool(raw.get("suitable_for_steel", True)),
                        enabled=bool(raw.get("enabled", True)),
                    )
                )
                notes.append(f"已添加刀具 T{tn:02d} {name}（Ø{diam:g}mm）")
            elif op == "delete_tool":
                hit = _find_tool_idx(out, raw)
                if hit is None:
                    notes.append(f"⚠ 未找到要删除的刀具：{raw.get('tool_id') or raw.get('t_number') or raw.get('diameter')}")
                    continue
                if len(out) <= 1:
                    notes.append("⚠ 至少需保留 1 把刀具，已拒绝删除最后一把刀")
                    continue
                removed = out.pop(hit)
                notes.append(f"已删除刀具 T{removed.t_number:02d} {removed.name}")
            elif op == "toggle_tool":
                hit = _find_tool_idx(out, raw)
                if hit is None:
                    notes.append("⚠ 未找到要启停的刀具")
                    continue
                en = bool(raw.get("enabled", not out[hit].enabled))
                out[hit].enabled = en
                notes.append(f"已{'启用' if en else '禁用'}刀具 T{out[hit].t_number:02d} {out[hit].name}")
            elif op == "update_tool":
                hit = _find_tool_idx(out, raw)
                if hit is None:
                    notes.append("⚠ 未找到要修改的刀具")
                    continue
                t = out[hit]
                for fld in ("diameter", "flute_length", "stickout", "corner_radius"):
                    if fld in raw and raw[fld] is not None:
                        setattr(t, fld, max(0.1, float(raw[fld])))
                if raw.get("flutes") is not None:
                    t.flutes = max(1, min(12, int(raw["flutes"])))
                if raw.get("name"):
                    t.name = str(raw["name"])
                if raw.get("coating"):
                    t.coating = str(raw["coating"])
                notes.append(f"已更新刀具 T{t.t_number:02d} {t.name}")
        except (TypeError, ValueError) as exc:
            notes.append(f"⚠ 刀具操作 {op} 参数异常：{exc}")
    return out, notes


def _check_part_vs_machine_travel(part: PartModel, travel_x: float, travel_y: float, travel_z: float) -> list[str]:
    """应用前预检：工件/毛坯是否超出当前或目标机床最大行程。"""
    warns: list[str] = []
    px = max(float(part.length_x), float(part.stock_x or 0.0))
    py = max(float(part.width_y), float(part.stock_y or 0.0))
    pz = max(float(part.thickness_z), float(part.stock_z or 0.0))
    if px > travel_x + 1e-3:
        warns.append(f"⚠ X 向尺寸 {px:g}mm 超出机床 X 行程 {travel_x:g}mm，请缩小尺寸或换大行程机床！")
    if py > travel_y + 1e-3:
        warns.append(f"⚠ Y 向尺寸 {py:g}mm 超出机床 Y 行程 {travel_y:g}mm，请缩小尺寸或换大行程机床！")
    if pz > travel_z + 1e-3:
        warns.append(f"⚠ Z 向高度 {pz:g}mm 超出机床 Z 行程 {travel_z:g}mm！")
    return warns


def apply_fixture_ops(part: PartModel, ops: list[dict[str, Any]]) -> tuple[PartModel, list[str]]:
    """执行夹具禁区增删清操作。"""
    out = part.model_copy(deep=True)
    zones = list(out.fixtures or [])
    notes: list[str] = []
    used_ids = {z.id for z in zones}
    for raw in ops or []:
        if not isinstance(raw, dict):
            continue
        op = str(raw.get("op") or "").strip().lower()
        try:
            if op == "clear_fixtures":
                zones = []
                used_ids.clear()
                notes.append("已清空全部夹具禁区")
            elif op == "delete_fixture":
                fid = str(raw.get("id") or "")
                fname = str(raw.get("name") or "")
                before = len(zones)
                zones = [z for z in zones if not ((fid and z.id == fid) or (fname and fname in z.name))]
                if len(zones) < before:
                    notes.append(f"已删除 {before - len(zones)} 个夹具禁区")
                else:
                    notes.append("⚠ 未找到要删除的夹具禁区")
            elif op == "add_fixture":
                idx = 1
                while f"fix_ai_{idx}" in used_ids:
                    idx += 1
                zid = f"fix_ai_{idx}"
                used_ids.add(zid)
                kind = "vise_jaw" if str(raw.get("kind") or "").lower() == "vise_jaw" else "clamp"
                x0 = float(raw.get("x_min", 0.0))
                x1 = float(raw.get("x_max", x0 + 15.0))
                y0 = float(raw.get("y_min", 0.0))
                y1 = float(raw.get("y_max", y0 + 15.0))
                z0 = float(raw.get("z_min", 0.0))
                z1 = float(raw.get("z_max", max(z0 + 5.0, float(out.thickness_z))))
                name = str(raw.get("name") or ("虎钳钳口" if kind == "vise_jaw" else "压板禁区"))
                zones.append(
                    FixtureZone(
                        id=zid,
                        name=name,
                        kind=kind,  # type: ignore[arg-type]
                        x_min=min(x0, x1),
                        x_max=max(x0, x1),
                        y_min=min(y0, y1),
                        y_max=max(y0, y1),
                        z_min=min(z0, z1),
                        z_max=max(z0, z1),
                    )
                )
                notes.append(f"已添加夹具禁区「{name}」")
        except (TypeError, ValueError) as exc:
            notes.append(f"⚠ 夹具操作 {op} 参数异常：{exc}")
    out.fixtures = zones
    return out, notes


# ---------------- 注册全部内置全局动作 ----------------


@register_global_action(
    "machine_id",
    order=10,
    description="切换目标机床（从当前 machines 列表中选择 id）",
    json_spec='null 或 "现有 machines 列表里的 id"',
    rule='- 用户说「换机床」→ machine_id 只能从 machines 列表里选 id；否则填 null。',
)
def _handle_machine_id(ctx: GlobalActionContext, raw: Any) -> None:
    if isinstance(raw, str) and raw in ctx.machine_ids and raw != ctx.req.machine.id:
        ctx.out_machine = raw


@register_global_action(
    "material_id",
    order=20,
    description="切换工件材料（从当前 materials 列表中选择 id）",
    json_spec='null 或 "现有 materials 列表里的 id"',
    rule='- 用户说「换材料」→ material_id 只能从 materials 列表里选 id；否则填 null。',
)
def _handle_material_id(ctx: GlobalActionContext, raw: Any) -> None:
    if isinstance(raw, str) and raw in ctx.material_ids and raw != ctx.req.part.material_id:
        ctx.out_material = raw
        ctx.work_part.material_id = raw
        ctx.part_dirty = True


@register_global_action(
    "settings",
    order=30,
    description="修改后处理/排程/加工激进程度等全局开关",
    json_spec="{ 可选的修改项 }",
    rule=lambda: (
        "- settings 只能从以下键里选（自动与后端 schema 同步）："
        + ", ".join(AgentSettings.model_fields.keys())
        + "。"
    ),
)
def _handle_settings(ctx: GlobalActionContext, raw: Any) -> None:
    if isinstance(raw, dict) and raw:
        merged, _logs = _merge_agent_settings(raw, ctx.req.settings)
        if merged != ctx.req.settings:
            ctx.out_settings = merged


@register_global_action(
    "overrides",
    order=40,
    description="按特征覆盖刀具/转速/进给/切深/策略等工艺参数",
    json_spec='[ {"feature_id":"...", "rpm":1200, ...} ]',
    rule=lambda: (
        "- overrides 的字段只能从（自动与后端 schema 同步）："
        + ", ".join(k for k in OperationOverride.model_fields.keys() if k != "feature_id")
        + "；tool_id 必须填 tools 列表中真实存在的 id；用户说「通槽两端/超程/延伸 XX mm」→ 填 overshoot_mm。"
    ),
)
def _handle_overrides(ctx: GlobalActionContext, raw: Any) -> None:
    if isinstance(raw, list) and raw:
        merged_ovs, _ovlogs = _merge_agent_overrides(
            raw, ctx.req.overrides, ctx.req.part, ctx.req.machine, ctx.req.tools
        )
        if merged_ovs != ctx.req.overrides:
            ctx.out_overrides = merged_ovs


@register_global_action(
    "dsl_ops",
    order=50,
    description="增量建模/修改几何特征（板料、孔阵、型腔、槽、凸台、刻字、圆角等）",
    json_spec="[ 可选的建模/修改特征增量操作列表 ]",
    rule=lambda: (
        "- 用户想新建/增删改几何特征时使用 dsl_ops（自动同步支持原语："
        + ", ".join(SUPPORTED_DSL_OPS)
        + "）。"
    ),
)
def _handle_dsl_ops(ctx: GlobalActionContext, raw: Any) -> None:
    if isinstance(raw, list) and raw:
        ctx.work_part, dsl_notes, dsl_errs, _ = apply_ai_dsl_ops(ctx.work_part, raw)
        ctx.part_notes.extend(dsl_notes)
        ctx.part_notes.extend(f"⚠ {e}" for e in dsl_errs)
        if dsl_notes:
            ctx.part_dirty = True


@register_global_action(
    "scale_factor",
    order=60,
    description="模型与全部特征/草图等比例缩放（0.1~10 倍）",
    json_spec="null 或 0.1~10 的正数倍数（如等比例放大两倍填 2，缩小一半填 0.5）",
    rule="- 用户说「模型/工件等比例放大两倍 / 缩放 1.5 倍 / 缩小一半」→ scale_factor 填对应倍数（0.1~10）；没提缩放填 null。",
)
def _handle_scale_factor(ctx: GlobalActionContext, raw: Any) -> None:
    try:
        sf = float(raw)
    except (TypeError, ValueError):
        return
    if 0.1 <= sf <= 10.0 and abs(sf - 1.0) > 1e-4:
        ctx.out_scale = round(sf, 4)
        ctx.work_part = scale_part_uniformly(ctx.work_part, ctx.out_scale)
        ctx.part_notes.append(
            f"模型等比缩放 ×{ctx.out_scale:g}（{ctx.work_part.length_x:g}×{ctx.work_part.width_y:g}×{ctx.work_part.thickness_z:g}mm，含全部特征/孔径/深度/圆角/草图）"
        )
        ctx.part_dirty = True


@register_global_action(
    "tool_ops",
    order=70,
    description="刀库增删改及启用/禁用",
    json_spec="[ 可选的刀库增删改操作列表 ]",
    rule=lambda: (
        "- 用户想添加/删除/启用/禁用/修改刀具时用 tool_ops：\n"
        f'  • add_tool: {{"op":"add_tool","name":"Ø3 4刃铝用立铣刀","type":"{"|".join(get_args(ToolType))}","diameter":3,"flutes":4,"flute_length":12,"stickout":24,"coating":"TiAlN","suitable_for_steel":false}}\n'
        '  • delete_tool: {"op":"delete_tool","tool_id":"..." 或 "t_number":19 或 "diameter":3}\n'
        '  • toggle_tool: {"op":"toggle_tool","tool_id":"..." 或 "t_number":5,"enabled":false}\n'
        '  • update_tool: {"op":"update_tool","tool_id":"..." 或 "t_number":5,"name":"...","flutes":4,"flute_length":18,"stickout":32}'
    ),
)
def _handle_tool_ops(ctx: GlobalActionContext, raw: Any) -> None:
    if isinstance(raw, list) and raw:
        cand_tools, t_notes = apply_tool_ops(ctx.req.tools, raw)
        ctx.tool_notes.extend(t_notes)
        if cand_tools != ctx.req.tools:
            ctx.updated_tools = cand_tools


@register_global_action(
    "fixture_ops",
    order=80,
    description="夹具禁区（压板/虎钳钳口）增删清",
    json_spec="[ 可选的夹具禁区增删清操作列表 ]",
    rule=(
        "- 用户要加/删/清空虎钳或压板夹具禁区时用 fixture_ops：\n"
        '  • add_fixture: {"op":"add_fixture","name":"左压板","kind":"clamp|vise_jaw","x_min":0,"x_max":15,"y_min":0,"y_max":20,"z_min":0,"z_max":10}\n'
        '  • delete_fixture: {"op":"delete_fixture","id":"..." 或 "name":"..."}\n'
        '  • clear_fixtures: {"op":"clear_fixtures"}'
    ),
)
def _handle_fixture_ops(ctx: GlobalActionContext, raw: Any) -> None:
    if isinstance(raw, list) and raw:
        ctx.work_part, f_notes = apply_fixture_ops(ctx.work_part, raw)
        ctx.part_notes.extend(f_notes)
        ctx.part_dirty = True


@register_global_action(
    "origin_mode",
    order=90,
    description="切换 G54 工件坐标原点位置",
    json_spec=lambda: "null 或 " + "|".join(f'"{o}"' for o in get_args(OriginMode)),
    rule=lambda: (
        "- 用户说「原点改到左上角/中心/右上角/基准孔中心」→ origin_mode 填对应枚举："
        + ", ".join(get_args(OriginMode))
        + "。"
    ),
)
def _handle_origin_mode(ctx: GlobalActionContext, raw: Any) -> None:
    valid_origins = set(get_args(OriginMode))
    if isinstance(raw, str) and raw in valid_origins and raw != ctx.work_part.origin_mode:
        ctx.work_part.origin_mode = raw  # type: ignore[assignment]
        ctx.part_notes.append(f"坐标原点 G54 → {raw}")
        ctx.part_dirty = True


@register_global_action(
    "stock_top_allowance",
    order=100,
    description="设置毛坯顶面飞面余量（0~20mm）",
    json_spec="null 或 毛坯顶面飞面余量(mm, 0~20)",
    rule="- 用户说「顶面余量改 2mm」→ stock_top_allowance 填 2。",
)
def _handle_stock_top_allowance(ctx: GlobalActionContext, raw: Any) -> None:
    try:
        allow = max(0.0, min(20.0, float(raw)))
    except (TypeError, ValueError):
        return
    if abs(allow - float(ctx.work_part.stock_top_allowance or 0.0)) > 1e-3:
        ctx.work_part.stock_top_allowance = allow
        ctx.part_notes.append(f"毛坯顶面余量 → {allow:g}mm")
        ctx.part_dirty = True


@register_global_action(
    "undo_steps",
    order=110,
    description="撤销最近 N 步建模操作",
    json_spec="0",
    rule="- 用户说「撤销上一步 / 撤销两步」→ undo_steps 填正整数（最多 10）。",
)
def _handle_undo_steps(ctx: GlobalActionContext, raw: Any) -> None:
    try:
        ctx.undo_steps = max(0, min(10, int(raw or 0)))
    except (TypeError, ValueError):
        pass


@register_global_action(
    "redo_steps",
    order=120,
    description="重做最近 N 步已撤销操作",
    json_spec="0",
    rule="- 用户说「重做 / 恢复刚才撤销的」→ redo_steps 填正整数（最多 10）。",
)
def _handle_redo_steps(ctx: GlobalActionContext, raw: Any) -> None:
    try:
        ctx.redo_steps = max(0, min(10, int(raw or 0)))
    except (TypeError, ValueError):
        pass


@register_global_action(
    "export_action",
    order=130,
    description="触发导出 STEP 3D 模型或跳转导出 G 代码步骤",
    json_spec='null 或 "step"|"gcode"',
    rule='- 用户说「导出 STEP / 导出 G 代码」→ export_action 填 "step" 或 "gcode"。',
)
def _handle_export_action(ctx: GlobalActionContext, raw: Any) -> None:
    if raw in ("step", "gcode"):
        ctx.export_action = raw


@register_global_action(
    "goto_step",
    order=140,
    description="跳转到指定工作流步骤（1~5）",
    json_spec="null 或 1~5",
    rule="- 用户想切换工作流步骤（1 建模 / 2 机床毛坯 / 3 工艺刀路 / 4 仿真 / 5 导出）→ goto_step 填 1~5。",
)
def _handle_goto_step(ctx: GlobalActionContext, raw: Any) -> None:
    try:
        gs = int(raw)
        if 1 <= gs <= 5:
            ctx.out_step = gs
    except (TypeError, ValueError):
        pass
