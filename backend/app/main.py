from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import threading
import zipfile
from collections import OrderedDict
from typing import Optional

logger = logging.getLogger(__name__)

_MAX_MODEL_BYTES = 20 * 1024 * 1024  # STEP / STL / DXF 上传上限 20 MB
_MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 图片上传上限 10 MB


async def _read_upload_limited(file: UploadFile, max_bytes: int, label: str) -> bytes:
    """安全读取上传文件，超过上限立即返回 HTTP 413，避免大文件撑爆内存。"""
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"{label}文件过大，请控制在 {max_bytes // (1024 * 1024)} MB 以内",
        )
    return data


def _sanitize_filename(raw: str, fallback: str = "part") -> str:
    """白名单清洗下载文件名，避免响应头注入或特殊字符异常。"""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (raw or "").strip()).strip("._-")
    return cleaned[:64] or fallback


def _resolve_machine(machine_id: str, custom_machine=None, machine_override=None):
    """统一校验并解析目标机床，杜绝 AI 接口对未知 machine_id 的静默回退。"""
    if custom_machine is None and machine_id not in MACHINES:
        raise HTTPException(
            status_code=400,
            detail=f"未知机床 ID: {machine_id}，可选值：{', '.join(MACHINES.keys())}",
        )
    base_machine = custom_machine if custom_machine is not None else MACHINES[machine_id]
    return apply_machine_override(base_machine, machine_override)

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

from app.data.presets import DEFAULT_BLANK_PART, DEFAULT_TOOLS, MACHINES, MATERIALS
from app.models.schemas import (
    AgentPlanRequest,
    AgentPlanResponse,
    AIOptimizeParamsRequest,
    AIOptimizeParamsResponse,
    AIProviderConfig,
    AISketchAssistRequest,
    AISketchAssistResponse,
    AITestRequest,
    AITestResponse,
    FeatureItem,
    FeatureReviewRequest,
    FeatureReviewResponse,
    GlobalCommandRequest,
    GlobalCommandResponse,
    ImageAnalyzeResponse,
    PartModel,
    PlanRequest,
    PlanResponse,
    SetupSheet,
    SolidMeshRequest,
    TextToCADRequest,
    TextToCADResponse,
)
from app.services.ai_service import (
    analyze_drawing_image,
    assist_sketch_with_ai,
    build_part_from_prompt,
    get_ai_status_summary,
    optimize_cutting_params_with_ai,
    review_and_modify_features,
    test_ai_connection,
)
from app.services.agent_service import run_process_agent
from app.services.global_assistant import run_global_assistant
from app.services.cam_engine import (
    apply_machine_override,
    build_skipped_warning_paths,
    describe_origin,
    generate_operations_and_toolpaths,
)
from app.services.cadquery_export import build_cadquery_script
from app.services.surface_toolpath import clip_poly_rect_full
from app.services.engraving import (
    generate_text_engrave_strokes,
    generate_vcarve_engrave_strokes,
    process_image_to_engrave_strokes,
)
from app.services.gcode_linter import lint_gcode_and_plan
from app.services.nc_backplot import backplot_gcode_files
from app.services.post_processor import generate_gcode_files
from app.services.setup_sheet_html import build_setup_sheet_html
from app.services.step_parser import (
    build_step_bytes_from_part,
    get_cad_kernel_status,
    parse_uploaded_3d_model,
)

app = FastAPI(
    title="智铣工坊 · AI CNC 新手编程引擎",
    version="0.9.128",
    description="面向新手的三轴 CNC（三菱 M60/M70 无刀库 & FluidNC 桌面机）工艺规划、AI 部位审查与安全 G 代码生成后端。",
)

def _get_cors_allowed_origins() -> list[str]:
    """仅允许本机 Vite 开发地址；如需追加其它来源，可用 CORS_ALLOW_ORIGINS 逗号分隔配置。"""
    origins = ["http://127.0.0.1:5173", "http://localhost:5173"]
    for item in os.getenv("CORS_ALLOW_ORIGINS", "").split(","):
        item = item.strip()
        if item and item not in origins:
            origins.append(item)
    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=_get_cors_allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1024)  # /api/plan 刀路 JSON 6MB+ → ≈0.35MB 压缩传输


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": "aicnc-backend"}


@app.get("/api/presets")
def get_presets():
    return {
        "machines": list(MACHINES.values()),
        "materials": list(MATERIALS.values()),
        "default_tools": DEFAULT_TOOLS,
        "default_part": DEFAULT_BLANK_PART,
        "cad_kernel": get_cad_kernel_status(),
    }


_PLAN_CACHE: "OrderedDict[str, PlanResponse]" = OrderedDict()
_PLAN_CACHE_LOCK = threading.Lock()
_PLAN_CACHE_MAX = 6


@app.post("/api/plan", response_model=PlanResponse)
def build_plan(req: PlanRequest):
    _cache_key = hashlib.sha256(req.model_dump_json().encode("utf-8")).hexdigest()
    with _PLAN_CACHE_LOCK:
        _cached_plan = _PLAN_CACHE.get(_cache_key)
        if _cached_plan is not None:
            _PLAN_CACHE.move_to_end(_cache_key)
            return _cached_plan
    machine = _resolve_machine(req.machine_id, req.custom_machine, req.machine_override)
    material = MATERIALS.get(req.part.material_id, MATERIALS["a3_steel"])
    all_tools = req.tools if req.tools else DEFAULT_TOOLS
    tools = [t for t in all_tools if getattr(t, "enabled", True)]
    feed_scale = (
        max(0.4, min(1.5, float(req.machine_override.feed_scale)))
        if (req.machine_override and req.machine_override.feed_scale is not None)
        else 1.0
    )

    enabled_setups = [s for s in (req.part.setups or []) if getattr(s, "enabled", True)]
    if enabled_setups:
        operations = []
        segments = []
        gcode_files = []
        tool_changes = 0
        warning_paths = []
        for s_idx, setup in enumerate(enabled_setups, start=1):
            wcs = (setup.wcs or "G54").strip().upper()
            if wcs not in ("G54", "G55", "G56", "G57", "G58", "G59"):
                wcs = "G54"
            feat_id_set = set(setup.feature_ids or [])
            s_feats = [
                f.model_copy(update={"enabled": (f.enabled and (not feat_id_set or f.id in feat_id_set))})
                for f in req.part.features
            ]
            setup_part = req.part.model_copy(
                update={
                    "origin_mode": setup.origin_mode,
                    "fixtures": setup.fixtures if setup.fixtures else req.part.fixtures,
                    "features": s_feats,
                }
            )
            s_ops, s_segs, s_tc = generate_operations_and_toolpaths(
                part=setup_part,
                machine=machine,
                material=material,
                tools=tools,
                overrides=req.overrides,
                use_arcs=req.use_arcs,
                cut_aggressiveness=req.cut_aggressiveness,
                minimize_tool_changes=req.minimize_tool_changes,
                feed_scale=feed_scale,
                global_cut=req.global_cut,
                drill_depth_mode=req.drill_depth_mode,
                enable_rest_machining=req.enable_rest_machining,
            )
            for o in s_ops:
                o.order = len(operations) + 1
                o.id = f"s{s_idx}_{o.id}"
                o.strategy_desc = f"[{setup.name} / {wcs}] {o.strategy_desc}"
                operations.append(o)
            s_segs_prefixed = [sg.model_copy(update={"op_id": f"s{s_idx}_{sg.op_id}"}) for sg in s_segs]
            segments.extend(s_segs_prefixed)
            tool_changes += s_tc
            warning_paths.extend(build_skipped_warning_paths(setup_part, s_ops))

            s_gcodes = generate_gcode_files(
                part=setup_part,
                machine=machine,
                material=material,
                tool_change_mode=req.tool_change_mode,
                operations=s_ops,
                segments=s_segs_prefixed,
                use_line_numbers=req.use_line_numbers,
                include_flip_setup=(req.include_flip_setup and s_idx == len(enabled_setups) and len(enabled_setups) == 1),
                work_rotation_deg=req.work_rotation_deg,
                include_dry_run_trace=(req.include_dry_run_trace and s_idx == 1),
                include_soft_jaw_fixture=(req.include_soft_jaw_fixture and s_idx == 1),
                use_hsm_smoothing=req.use_hsm_smoothing,
                custom_gcode=req.custom_gcode,
                fixture_wcs_list=req.fixture_wcs_list if len(enabled_setups) == 1 else [],
                post_config=req.post_config,
            )
            for gf in s_gcodes:
                content = gf.content
                if wcs != "G54" and not gf.filename.startswith(("00_", "98_", "99_")):
                    content = re.sub(r"\bG54\b", wcs, content)
                gcode_files.append(
                    gf.model_copy(
                        update={
                            "filename": f"OP{s_idx}_{wcs}_{gf.filename}",
                            "content": content,
                            "operations_summary": f"[{setup.name}/{wcs}] {gf.operations_summary}",
                        }
                    )
                )
    else:
        operations, segments, tool_changes = generate_operations_and_toolpaths(
            part=req.part,
            machine=machine,
            material=material,
            tools=tools,
            overrides=req.overrides,
            use_arcs=req.use_arcs,
            cut_aggressiveness=req.cut_aggressiveness,
            minimize_tool_changes=req.minimize_tool_changes,
            feed_scale=feed_scale,
            global_cut=req.global_cut,
            drill_depth_mode=req.drill_depth_mode,
            enable_rest_machining=req.enable_rest_machining,
        )
        warning_paths = build_skipped_warning_paths(req.part, operations)
        gcode_files = generate_gcode_files(
            part=req.part,
            machine=machine,
            material=material,
            tool_change_mode=req.tool_change_mode,
            operations=operations,
            segments=segments,
            use_line_numbers=req.use_line_numbers,
            include_flip_setup=req.include_flip_setup,
            work_rotation_deg=req.work_rotation_deg,
            include_dry_run_trace=req.include_dry_run_trace,
            include_soft_jaw_fixture=req.include_soft_jaw_fixture,
            use_hsm_smoothing=req.use_hsm_smoothing,
            custom_gcode=req.custom_gcode,
            fixture_wcs_list=req.fixture_wcs_list,
            post_config=req.post_config,
        )

    tool_diam_map = {t.t_number: float(t.diameter) for t in tools if t.t_number > 0 and t.diameter > 0}
    for op in operations:
        if op.tool_number > 0 and op.tool_diameter > 0:
            tool_diam_map.setdefault(op.tool_number, float(op.tool_diameter))
    backplot_segments, nc_summary = backplot_gcode_files(gcode_files, tool_diameters=tool_diam_map)
    safety_checks, can_export = lint_gcode_and_plan(
        part=req.part,
        machine=machine,
        tool_change_mode=req.tool_change_mode,
        operations=operations,
        gcode_files=gcode_files,
        segments=segments,
    )

    # 生成新手一页纸装夹与对刀作业单
    seen_tools: list[dict] = []
    seen_ids: set[int] = set()
    for op in operations:
        if op.tool_number > 0 and op.tool_number not in seen_ids:
            seen_ids.add(op.tool_number)
            t_obj = next((t for t in tools if t.t_number == op.tool_number), None)
            seen_tools.append(
                {
                    "step": len(seen_tools) + 1,
                    "tool_number": f"T{op.tool_number:02d}",
                    "tool_name": op.tool_name,
                    "diameter": op.tool_diameter,
                    "min_stickout_mm": round((t_obj.stickout if t_obj else 30.0), 1),
                    "rpm": op.rpm,
                    "ops": [o.feature_name for o in operations if o.tool_number == op.tool_number],
                }
            )

    mode_desc = {
        "split_by_tool": "手动换刀 · 按刀分文件（最安全：每换一把刀重新对一次顶面 Z0，无需管 H 刀长补）",
        "manual_m00": "手动换刀 · 单文件 M00 暂停（程序暂停抬刀，换刀对 Z 后按循环启动继续）",
        "atc": "自动换刀 ATC（程序自动调用 Txx M06 与 G43 Hxx 刀长补偿）",
    }.get(req.tool_change_mode, "")

    max_contour_depth = max(
        [f.depth for f in req.part.features if f.enabled and f.type == "contour"] or [req.part.thickness_z - 4.0]
    )
    min_vise_clearance = round(max(4.0, req.part.thickness_z - max_contour_depth + 3.0), 1)

    stock_desc = (
        f"圆形棒料 Ø{req.part.stock_diameter or req.part.stock_x:g} × 厚 {req.part.stock_z:g} mm"
        if req.part.stock_shape == "cylindrical"
        else (
            f"异型/铸锻毛坯包络 {req.part.stock_x:g} × {req.part.stock_y:g} × {req.part.stock_z:g} mm"
            if req.part.stock_shape in ("l_shaped", "irregular_cast")
            else f"{req.part.stock_x:g} × {req.part.stock_y:g} × {req.part.stock_z:g} mm"
        )
    )

    reminders = [
        f"毛坯规格：{stock_desc}，顶面预留 {req.part.stock_top_allowance:g} mm 飞面余量。",
        f"对刀原点设在：{describe_origin(req.part)}。",
        material.coolant_advice,
        "首次试切强烈建议先将机床进给倍率打到 30%~50%，手放在【进给保持 / 急停】旁观察第一刀切入！",
    ]
    if req.part.stock_shape in ("cylindrical", "l_shaped", "irregular_cast"):
        reminders.insert(
            2,
            "异型/圆棒毛坯提醒：切勿直接按毛坯毛边碰数对零！请用寻边器/百分表找【基准主孔圆心】或已加工基准面定 X0 Y0。",
        )
    if not machine.has_atc:
        reminders.insert(2, "您的机床无刀库：每次更换下一把刀后，务必重新对一次工件顶面 Z0（不要直接复用上一把刀的 Z0）。")

    if req.include_flip_setup:
        reminders.append(
            "第二序翻面（99_OP2_FLIP...nc）：第一面全部加工完后翻面，用软爪或平行垫铁顶紧已加工平面，重新对新顶面 Z0，再运行 99 号程序飞平底面工艺台。"
        )
    if req.part.fixtures:
        reminders.append(
            f"已配置 {len(req.part.fixtures)} 处压板/虎钳禁区，请按 3D 红色禁区示意位置装夹，确保压板高度不超过设定值。"
        )

    setup_sheet = SetupSheet(
        part_name=req.part.name,
        machine_name=f"{machine.name}（主轴 {machine.spindle_kw}kW / 最高 {machine.max_rpm}RPM）",
        material_name=material.name,
        stock_size_text=stock_desc,
        part_size_text=f"{req.part.length_x:g} × {req.part.width_y:g} × {req.part.thickness_z:g} mm",
        origin_desc=describe_origin(req.part),
        min_vise_clearance_mm=min_vise_clearance,
        tool_change_mode_desc=mode_desc,
        tool_sequence=seen_tools,
        operator_reminders=reminders,
    )

    # 总工时 = 各工序切削/快移时间 + 换刀时间（ATC 约 10 秒；手动换刀含装刀、对 Z0 约 120 秒）
    change_sec = tool_changes * (10.0 if machine.has_atc else 120.0)
    total_sec = round(sum(op.estimated_seconds for op in operations) + change_sec, 1)

    _plan_response = PlanResponse(
        machine=machine,
        material=material,
        tool_change_mode=req.tool_change_mode,
        operations=operations,
        toolpath_segments=segments,
        safety_checks=safety_checks,
        can_export=can_export,
        total_estimated_seconds=total_sec,
        tool_changes_count=tool_changes,
        gcode_files=gcode_files,
        setup_sheet=setup_sheet,
        warning_paths=warning_paths,
        backplot_segments=backplot_segments,
        nc_summary=nc_summary,
    )
    with _PLAN_CACHE_LOCK:
        _PLAN_CACHE[_cache_key] = _plan_response
        while len(_PLAN_CACHE) > _PLAN_CACHE_MAX:
            _PLAN_CACHE.popitem(last=False)
    return _plan_response


@app.post("/api/export-zip")
def export_gcode_zip(req: PlanRequest):
    """将全部按刀拆分的 .nc 文件与一页纸装夹作业单打包下载为 ZIP。"""
    plan = build_plan(req)
    if not plan.can_export:
        # 安全体检未通过时，即使绕过前端直接调 API 也不允许下载 G 代码
        blockers = [c.detail for c in plan.safety_checks if c.status == "error"]
        raise HTTPException(
            status_code=409,
            detail="安全体检未通过，已阻止导出：" + ("；".join(blockers[:3]) if blockers else "无可导出的加工工序"),
        )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for gf in plan.gcode_files:
            zf.writestr(gf.filename, gf.content)
        sheet_lines = [
            "=== 智铣工坊 · 新手上机装夹与对刀作业单 ===",
            f"零件名称：{plan.setup_sheet.part_name}",
            f"选用机床：{plan.setup_sheet.machine_name}",
            f"工件材料：{plan.setup_sheet.material_name}",
            f"毛坯尺寸：{plan.setup_sheet.stock_size_text}",
            f"成品尺寸：{plan.setup_sheet.part_size_text}",
            f"对刀原点：{plan.setup_sheet.origin_desc}",
            f"换刀模式：{plan.setup_sheet.tool_change_mode_desc}",
            "",
            "--- 按顺序装刀清单 ---",
        ]
        for t in plan.setup_sheet.tool_sequence:
            sheet_lines.append(
                f"{t['step']}. {t['tool_number']} | {t['tool_name']} | 转速 S{t['rpm']} | 加工：{'、'.join(t['ops'])}"
            )
        sheet_lines.append("")
        sheet_lines.append("--- 安全注意事项 ---")
        for i, r in enumerate(plan.setup_sheet.operator_reminders, start=1):
            sheet_lines.append(f"{i}. {r}")
        zf.writestr("00_上机装夹与对刀作业单.txt", "\n".join(sheet_lines))
        zf.writestr("00_车间工艺作业指导书.html", build_setup_sheet_html(req.part, plan))

    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=aicnc_gcode_bundle.zip"},
    )


@app.post("/api/export/setup-sheet", response_class=HTMLResponse)
def export_setup_sheet_html(req: PlanRequest):
    """生成可直接打印/另存 PDF 的车间工艺作业指导书（Setup Sheet HTML）。"""
    plan = build_plan(req)
    return HTMLResponse(content=build_setup_sheet_html(req.part, plan))


@app.post("/api/import/model")
async def import_3d_model(file: UploadFile = File(...)):
    content = await _read_upload_limited(file, _MAX_MODEL_BYTES, "3D 模型")
    part, notes = parse_uploaded_3d_model(file.filename or "model.step", content)
    return {"part": part, "notes": notes}


@app.post("/api/ai/build-from-prompt", response_model=TextToCADResponse)
async def ai_build_from_prompt(req: TextToCADRequest):
    """大白话 AI 精确建模（从零形容毛坯/飞面/钻孔/R角/镗孔/刻字，或基于当前零件增量修改，带多轮记忆）。"""
    return await build_part_from_prompt(
        req.prompt,
        req.current_part,
        req.ai_config,
        chat_history=req.chat_history,
        recent_actions=req.recent_actions,
        mentions=req.mentions,
        tools=req.tools,
    )


class SketchSolveRequest(BaseModel):
    part: PartModel


class BooleanRequest(BaseModel):
    part: PartModel
    target_id: str
    tool_id: str
    mode: str = "union"


@app.post("/api/sketch/solve")
def sketch_solve(req: SketchSolveRequest):
    """按 part.sketch_constraints 求解草图几何约束（优先 SolveSpace 工业级联立求解器，返回 DOF 自由度）。"""
    from app.services.sketch_solver import solve_sketch_constraints
    solved, notes = solve_sketch_constraints(req.part)
    return {"part": solved.model_dump(), "notes": notes}


@app.post("/api/part/recompute-params")
def recompute_params(part: PartModel):
    """按全局命名参数表（安全 AST 表达式求值）重算并同步零件尺寸。"""
    from app.services.param_engine import recompute_part_parameters
    updated, notes = recompute_part_parameters(part)
    return {"part": updated.model_dump(), "notes": notes}


@app.post("/api/sketch/export-dxf")
def export_sketch_dxf(part: PartModel):
    """使用工业标准 ezdxf 将当前零件的 2D 草图导出为 R2010 .dxf 文件。"""
    from app.services.dxf_io import export_sketch_to_dxf_bytes

    dxf_bytes = export_sketch_to_dxf_bytes(part)
    return StreamingResponse(
        io.BytesIO(dxf_bytes),
        media_type="application/dxf",
        headers={"Content-Disposition": f"attachment; filename={_sanitize_filename(part.id)}_sketch.dxf"},
    )


@app.post("/api/sketch/import-dxf")
async def import_sketch_dxf(file: UploadFile = File(...)):
    """上传 .dxf 图纸并用 ezdxf 解析为标准 SketchEntity 列表。"""
    from app.services.dxf_io import import_dxf_bytes_to_sketch

    data = await _read_upload_limited(file, _MAX_MODEL_BYTES, "DXF 图纸")
    if not data:
        raise HTTPException(status_code=400, detail="上传的 DXF 文件为空")
    entities, meta = import_dxf_bytes_to_sketch(data)
    return {"entities": [e.model_dump() for e in entities], "meta": meta}


@app.post("/api/model/boolean")
def model_boolean(req: BooleanRequest):
    """通用布尔：对两个多边形/矩形特征的并集 union / 差集 difference / 交集 intersect。"""
    from app.services.boolean_ops import boolean_combine
    out, notes = boolean_combine(req.part, req.target_id, req.tool_id, req.mode)
    return {"part": out.model_dump(), "notes": notes}


@app.post("/api/ai/build-from-prompt/stream")
async def ai_build_from_prompt_stream(req: TextToCADRequest):
    """AI 建模流式版：NDJSON 事件 — {"type":"delta","text":...} 逐 token，最后 {"type":"result","data": TextToCADResponse}。"""
    import asyncio

    q: asyncio.Queue = asyncio.Queue()

    async def _run():
        try:
            res = await build_part_from_prompt(
                req.prompt, req.current_part, req.ai_config,
                chat_history=req.chat_history, recent_actions=req.recent_actions,
                mentions=req.mentions, tools=req.tools,
                on_delta=lambda t: q.put_nowait({"type": "delta", "text": t}),
            )
            q.put_nowait({"type": "result", "data": res.model_dump()})
        except Exception as e:  # noqa: BLE001
            q.put_nowait({"type": "error", "message": str(e)[:300]})
        finally:
            q.put_nowait(None)

    async def _gen():
        task = asyncio.create_task(_run())
        try:
            while True:
                item = await q.get()
                if item is None:
                    break
                yield json.dumps(item, ensure_ascii=False) + "\n"
        finally:
            if not task.done():
                task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    return StreamingResponse(_gen(), media_type="application/x-ndjson")


@app.post("/api/engrave/image")
async def engrave_image_upload(
    file: UploadFile = File(...),
    width_mm: float = Form(default=48.0),
    height_mm: float = Form(default=32.0),
    depth_mm: float = Form(default=0.3),
    mode: str = Form(default="line_trace"),
    x: float = Form(default=50.0),
    y: float = Form(default=40.0),
):
    """将用户上传的 Logo/图片转为真实 CNC 线稿雕刻或 3D 灰度浮雕特征。"""
    content = await _read_upload_limited(file, _MAX_IMAGE_BYTES, "雕刻图片")
    strokes, w_mm, h_mm, meta = process_image_to_engrave_strokes(
        image_bytes=content,
        target_width_mm=width_mm,
        target_height_mm=height_mm,
        max_depth_mm=depth_mm,
        mode=mode,
    )
    fname = (file.filename or "pattern").rsplit(".", 1)[0]
    feat = FeatureItem(
        id=f"f_eng_img_{abs(hash(fname + str(len(strokes)))) % 10000}",
        name=f"图片{'3D浮雕' if mode == 'relief_raster' else '线稿雕刻'} ({fname[:10]})",
        type="engrave_image",
        x=round(x, 2),
        y=round(y, 2),
        length=w_mm,
        width=h_mm,
        depth=depth_mm,
        engrave_mode="relief_raster" if mode == "relief_raster" else "line_trace",
        engrave_strokes=strokes,
        notes=f"自动提取 {len(strokes)} 条雕刻路径（{w_mm:g}×{h_mm:g}mm，深 {depth_mm:g}mm）",
    )
    return {"feature": feat, "meta": meta}


@app.post("/api/ai/analyze-image", response_model=ImageAnalyzeResponse)
async def ai_analyze_image(
    file: UploadFile = File(...),
    ai_config_json: Optional[str] = Form(default=None),
):
    content = await _read_upload_limited(file, _MAX_IMAGE_BYTES, "图纸图片")
    ai_cfg = AIProviderConfig(**json.loads(ai_config_json)) if ai_config_json else None
    return await analyze_drawing_image(
        filename=file.filename or "drawing.png",
        image_bytes=content,
        content_type=file.content_type or "image/png",
        ai_config=ai_cfg,
    )


@app.post("/api/ai/review-features", response_model=FeatureReviewResponse)
async def ai_review_features(req: FeatureReviewRequest):
    machine = _resolve_machine(req.machine_id, custom_machine=req.custom_machine)
    material = MATERIALS.get(req.part.material_id, MATERIALS["a3_steel"])
    tools = req.tools if req.tools else DEFAULT_TOOLS
    return await review_and_modify_features(
        part=req.part,
        selected_feature_ids=req.selected_feature_ids,
        selected_geom_refs=req.selected_geom_refs,
        user_prompt=req.user_prompt,
        mode=req.mode,
        machine=machine,
        material=material,
        tools=tools,
        ai_config=req.ai_config,
        chat_history=req.chat_history,
        recent_actions=req.recent_actions,
        current_overrides=req.current_overrides,
        current_operations=req.current_operations,
    )


@app.get("/api/ai/status")
def ai_status():
    return get_ai_status_summary()


@app.post("/api/ai/agent-plan", response_model=AgentPlanResponse)
async def ai_agent_plan(req: AgentPlanRequest):
    """多步自主工艺 Agent：计划→执行→CAM 安检复核→再修，返回候选方案（需用户确认后应用）。"""
    machine = _resolve_machine(req.machine_id, req.custom_machine, req.machine_override)
    material = MATERIALS.get(req.part.material_id, MATERIALS["a3_steel"])
    tools = req.tools if req.tools else DEFAULT_TOOLS
    return await run_process_agent(
        goal=req.goal,
        part=req.part,
        machine=machine,
        material=material,
        tools=tools,
        overrides=req.overrides,
        cut_aggressiveness=req.cut_aggressiveness,
        ai_config=req.ai_config,
        max_rounds=req.max_rounds,
        current_settings=req.current_settings,
    )


@app.post("/api/ai/test", response_model=AITestResponse)
async def ai_test(req: AITestRequest):
    return await test_ai_connection(req.ai_config)


@app.post("/api/ai/global-command", response_model=GlobalCommandResponse)
async def ai_global_command(req: GlobalCommandRequest):
    """全局 AI 助手：一句大白话 → 候选的机床/材料/后处理设置/工艺覆盖（需前端确认后应用）。"""
    return await run_global_assistant(req)


@app.get("/api/ai/global-capabilities")
async def ai_global_capabilities():
    """返回全局 AI 助手当前已注册的全部动作能力（单一权威源，自动随注册表更新）。"""
    from app.services.global_actions import list_global_capabilities

    return {"capabilities": list_global_capabilities()}


@app.post("/api/ai/optimize-params", response_model=AIOptimizeParamsResponse)
async def ai_optimize_params(req: AIOptimizeParamsRequest):
    machine = _resolve_machine(req.machine_id, custom_machine=req.custom_machine, machine_override=req.machine_override)
    material = MATERIALS.get(req.part.material_id, MATERIALS["a3_steel"])
    tools = req.tools if req.tools else DEFAULT_TOOLS
    operations, _, _ = generate_operations_and_toolpaths(
        part=req.part,
        machine=machine,
        material=material,
        tools=tools,
        overrides=req.overrides,
        use_arcs=True,
        cut_aggressiveness=req.cut_aggressiveness,
        global_cut=req.global_cut,
    )
    return await optimize_cutting_params_with_ai(
        part=req.part,
        machine=machine,
        material=material,
        operations=operations,
        cut_aggressiveness=req.cut_aggressiveness,
        user_note=req.user_note,
        ai_config=req.ai_config,
    )


@app.post("/api/ai/sketch-assist", response_model=AISketchAssistResponse)
async def ai_sketch_assist(req: AISketchAssistRequest):
    return await assist_sketch_with_ai(
        part=req.part,
        prompt=req.prompt,
        selected_sketch_ids=req.selected_sketch_ids,
        ai_config=req.ai_config,
        chat_history=req.chat_history,
        recent_actions=req.recent_actions,
    )


class TextEngravePreviewRequest(BaseModel):
    text: str
    font_size_mm: float = 10.0
    depth_mm: float = 0.3


@app.post("/api/engrave/text")
def preview_text_engrave(req: TextEngravePreviewRequest):
    """实时生成中英文单线矢量雕刻笔画，供 3D 建模/毛坯/工艺视口即时预览与拖拽定位。"""
    strokes, w_mm, h_mm = generate_text_engrave_strokes(
        text=req.text,
        font_size_mm=req.font_size_mm,
        depth_mm=req.depth_mm,
    )
    return {
        "strokes": strokes,
        "width_mm": w_mm,
        "height_mm": h_mm,
        "stroke_count": len(strokes),
    }


class VCarveEngraveRequest(BaseModel):
    outer_contour: list[list[float]]
    holes: list[list[list[float]]] = []
    angle_deg: float = 60.0
    max_depth_mm: float = 2.0
    step_mm: float = 0.25


@app.post("/api/engrave/vcarve")
def preview_vcarve_engrave(req: VCarveEngraveRequest):
    """基于轮廓内缩距离场生成 V 型刀变深中轴雕刻 3D 笔画（尖角自动收尖、宽处压深）。"""
    if len(req.outer_contour) < 3:
        raise HTTPException(status_code=400, detail="outer_contour 至少需要 3 个顶点")
    outer = [(float(p[0]), float(p[1])) for p in req.outer_contour if len(p) >= 2]
    holes = [[(float(q[0]), float(q[1])) for q in h if len(q) >= 2] for h in req.holes if len(h) >= 3]
    strokes = generate_vcarve_engrave_strokes(
        outer_contour=outer,
        angle_deg=req.angle_deg,
        max_depth_mm=req.max_depth_mm,
        step_mm=req.step_mm,
        holes=holes or None,
    )
    return {"strokes": strokes, "stroke_count": len(strokes)}


@app.post("/api/geometry/part-profile")
def get_unified_part_profile(part: PartModel):
    """前后端几何单一权威源：一次性输出经过 Shapely 裁剪后的零件外轮廓与全部特征区域（保留 MultiPolygon + 内孔）。"""
    from app.services.arc_sampling import circle_points

    lx, ly = float(part.length_x), float(part.width_y)
    outer = (
        [[float(p[0]), float(p[1])] for p in part.outline_points]
        if part.outline_points and len(part.outline_points) >= 3
        else [[0.0, 0.0], [lx, 0.0], [lx, ly], [0.0, ly]]
    )
    feats_out: list[dict] = []
    for f in part.features:
        if not f.enabled:
            continue
        regions: list[dict] = []
        if f.polygon_points and len(f.polygon_points) >= 3:
            regions = clip_poly_rect_full(f.polygon_points, lx, ly)
        elif f.type == "hole" and f.diameter:
            pts = [[x, y] for x, y in circle_points(f.x, f.y, float(f.diameter) / 2.0)]
            regions = clip_poly_rect_full(pts, lx, ly)
        elif f.length and f.width:
            hw, hh = float(f.length) / 2.0, float(f.width) / 2.0
            pts = [[f.x - hw, f.y - hh], [f.x + hw, f.y - hh], [f.x + hw, f.y + hh], [f.x - hw, f.y + hh]]
            regions = clip_poly_rect_full(pts, lx, ly)
        feats_out.append({
            "id": f.id,
            "name": f.name,
            "type": f.type,
            "depth": f.depth,
            "through": bool(f.through),
            "sketch_clipped": bool(f.sketch_clipped),
            "regions": regions,
        })
    return {
        "part_id": part.id,
        "length_x": lx,
        "width_y": ly,
        "thickness_z": float(part.thickness_z),
        "outer": outer,
        "features": feats_out,
    }


@app.post("/api/export/step")
def export_real_step_file(part: PartModel):
    """使用 OpenCASCADE (OCP) 将当前精确参数化零件直接导出为标准工业 .step 3D 模型文件。"""
    step_bytes = build_step_bytes_from_part(part)
    if not step_bytes:
        return {"ok": False, "message": "当前环境未启用 OpenCASCADE 内核，请使用导出 CadQuery 脚本。"}
    return StreamingResponse(
        io.BytesIO(step_bytes),
        media_type="application/step",
        headers={"Content-Disposition": f"attachment; filename={part.id}.step"},
    )


@app.post("/api/solid/mesh")
def solid_kernel_mesh(req: SolidMeshRequest):
    """统一建模内核：OpenCASCADE B-Rep 实体 → 三角网格 + 实体体检（体积/面积/包围盒/面数/有效性）。"""
    from app.services.solid_kernel import solid_payload

    return solid_payload(req.part, req.deflection)


@app.post("/api/export/cadquery")
def export_cadquery_script(part: PartModel):
    """导出 CadQuery 基础重建脚本（绝对坐标重建；未覆盖项在 warnings 与脚本头部列出）。"""
    script, warnings = build_cadquery_script(part)
    return {
        "filename": f"{part.id}_cadquery.py",
        "script": script,
        "warnings": warnings,
        "is_full_brep": False,
        "note": "基础脚本只重建主要实体特征；完整几何请用 /api/export/step。",
    }
