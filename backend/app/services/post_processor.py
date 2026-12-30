from __future__ import annotations

import math
import re
from collections import OrderedDict

from app.models.schemas import (
    GCodeFileOutput,
    MachineProfile,
    MaterialPreset,
    OperationPlan,
    PartModel,
    ToolChangeMode,
    ToolpathSegment,
)


from app.services.dialect import controller_tag, is_simple_controller


def _to_siemens_comments(content: str) -> str:
    """Siemens 840D 用分号注释而非括号注释，把单行 ( ... ) 注释转成 ; ...。"""
    out: list[str] = []
    for ln in content.split("\n"):
        if "(" in ln:
            ln = re.sub(r"\(([^()]*)\)", r";\1", ln)
        out.append(ln)
    return "\n".join(out)


def _fmt(v: float, force_dot: bool = True) -> str:
    """
    工业级坐标格式化（特别针对三菱 M60/M70）：
    force_dot=True 时整数强制保留尾随小数点（如 25 -> 25., 0 -> 0.），
    彻底杜绝三菱 M60 把无小数点的 Z25 误读为 0.025mm 导致撞刀！
    """
    if abs(v) < 0.0005:
        v = 0.0
    s = f"{v:.3f}".rstrip("0")
    if s.endswith("."):
        return s if force_dot else s[:-1]
    return s


def _apply_line_numbers(lines: list[str], use_line_numbers: bool) -> list[str]:
    if not use_line_numbers:
        return lines
    out: list[str] = []
    n = 10
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("%") or s.startswith("O") or s.startswith("("):
            out.append(ln)
        else:
            out.append(f"N{n} {ln}")
            n += 10
    return out


def _emit_coolant_on(coolant_mode: str, machine: MachineProfile) -> list[str]:
    if coolant_mode == "flood":
        if is_simple_controller(machine) and not machine.has_flood_coolant:
            return ["( COOLANT: FLOOD REQUESTED - TURN ON EXTERNAL COOLANT )"]
        return ["M08 ( FLOOD COOLANT ON )"]
    if coolant_mode == "mql_mist":
        return ["M07 ( MQL MIST COOLANT ON )"]
    return ["( DRY CUTTING / AIR BLAST ONLY )"]


def _emit_op_body(
    op: OperationPlan,
    segs: list[ToolpathSegment],
    machine: MachineProfile,
) -> list[str]:
    force_dot = not is_simple_controller(machine)
    lines: list[str] = []
    dir_txt = "CLIMB" if op.cut_direction_used == "climb" else ("CONV" if op.cut_direction_used == "conventional" else "NA")
    cool_txt = op.coolant_mode.upper()
    lines.append(f"( --- OP {op.order:02d}: {op.feature_name} | {op.op_label} | {dir_txt} | {op.spindle_direction} | {cool_txt} --- )")
    lines.append(
        f"( TOOL: T{op.tool_number:02d} {op.tool_name} | S={op.rpm} {op.spindle_direction} F={op.feed_xy} FIN_F={op.feed_finish} AP={op.step_down}"
        + (f" | CORNER={op.corner_decel_pct}%" if op.corner_decel_pct < 95 else "")
        + (f" | G41/42 D{op.tool_number:02d}" if op.use_cutter_comp else "")
        + " )"
    )

    # 三菱原生刚性攻丝固定循环（M29 Sxxx + G98 G84 + G80）
    if op.op_type == "rigid_tap" and machine.supports_canned_cycles and segs:
        first = next((s for s in segs if s.kind == "plunge"), segs[0])
        min_z = min(min(s.z1, s.z2) for s in segs)
        lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
        lines.append(f"G00 X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)}")
        lines.append(f"( {op.thread_spec} 刚性攻丝：螺距 P={op.thread_pitch:g}mm，同步进给 F={op.feed_z} )")
        lines.append(f"M29 S{op.rpm}")
        lines.append(
            f"G98 G84 X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)} "
            f"Z{_fmt(min_z, force_dot)} R3. F{op.feed_z}"
        )
        lines.append("G80")
        lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
        return lines

    # 三菱原生支持 G83 啄钻固定循环
    if op.op_type == "peck_drill" and machine.supports_canned_cycles and segs:
        # 孔位取自第一段下钻（plunge）的 XY，而不是首段快移起点（那是上一工序的结束位置）
        first = next((s for s in segs if s.kind == "plunge"), segs[0])
        min_z = min(min(s.z1, s.z2) for s in segs)
        peck = round(op.peck_q if op.peck_q > 0 else max(1.5, min(3.5, op.tool_diameter * 0.35)), 2)
        mode = op.drill_mode or "full"
        lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
        lines.append(f"G00 X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)}")
        if mode == "straight":
            lines.append("( 浅孔：一次钻到底，无需啄钻 )")
            lines.append(
                f"G98 G81 X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)} "
                f"Z{_fmt(min_z, force_dot)} R3. F{op.feed_z}"
            )
        else:
            g_cycle = "G73" if mode == "chipbreak" else "G83"
            lines.append(
                "( 中深孔：G73 高速啄钻，每啄小退刀断屑 )" if mode == "chipbreak" else "( 深孔：G83 每啄全退刀到 R 点排屑 )"
            )
            lines.append(
                f"G98 {g_cycle} X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)} "
                f"Z{_fmt(min_z, force_dot)} R3. Q{_fmt(peck, force_dot)} F{op.feed_z}"
            )
        lines.append("G80")
        lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
        return lines

    if op.op_type == "peck_drill" and not machine.supports_canned_cycles:
        lines.append(f"( {machine.short_name} 不支持固定循环，已自动展开为逐段啄钻排屑动作 )")

    prev_pos: tuple[float, float, float] | None = None
    last_feed: int | None = None
    last_motion: str | None = None
    in_finish_pass = False
    in_spring_pass = False

    def _feed_tok(target_feed: int) -> str:
        nonlocal last_feed
        if last_feed != target_feed:
            last_feed = target_feed
            return f" F{target_feed}"
        return ""

    def _modal_xyz(x: float, y: float, z: float, force_all: bool = False) -> str:
        """Mastercam/NX 工业级模态坐标压缩：仅输出发生变化的轴地址，减少 35%~45% 冗余代码并降低老系统缓冲卡顿。"""
        parts: list[str] = []
        if force_all or prev_pos is None or abs(x - prev_pos[0]) > 0.0005:
            parts.append(f"X{_fmt(x, force_dot)}")
        if force_all or prev_pos is None or abs(y - prev_pos[1]) > 0.0005:
            parts.append(f"Y{_fmt(y, force_dot)}")
        if force_all or prev_pos is None or abs(z - prev_pos[2]) > 0.0005:
            parts.append(f"Z{_fmt(z, force_dot)}")
        return " ".join(parts)

    # 输出本工序 Z 极限深度提示，便于上机前核对装夹余高
    if segs:
        min_op_z = min(min(s.z1, s.z2) for s in segs)
        lines.append(f"( OP_MIN_Z={_fmt(min_op_z, force_dot)} | SAFE_Z={_fmt(op.safe_z, force_dot)} )")

    for s in segs:
        if s.pass_role == "finish" and not in_finish_pass:
            lines.append("( --- FULL-DEPTH FINISH PASS: ANTI-WITNESS-MARK --- )")
            in_finish_pass = True
            in_spring_pass = False
        elif s.pass_role == "spring" and not in_spring_pass:
            lines.append("( --- SPRING PASS: DEFLECTION RELIEF --- )")
            in_spring_pass = True
            in_finish_pass = False
        elif s.pass_role in ("rough", "ramp"):
            in_finish_pass = False
            in_spring_pass = False

        if prev_pos is None or (
            abs(prev_pos[0] - s.x1) > 0.002
            or abs(prev_pos[1] - s.y1) > 0.002
            or abs(prev_pos[2] - s.z1) > 0.002
        ):
            xy_same = (
                prev_pos is not None
                and abs(prev_pos[0] - s.x1) <= 0.002
                and abs(prev_pos[1] - s.y1) <= 0.002
            )
            if xy_same and prev_pos is not None:
                # 仅 Z 不连续（XY 完全重合）：竖直直接到位，不再抬到安全高度来回
                if s.z1 >= 0.0 or s.z1 > prev_pos[2]:
                    lines.append(f"G00 Z{_fmt(s.z1, force_dot)}")
                    last_motion = "G00"
                else:
                    lines.append(f"G01 Z{_fmt(s.z1, force_dot)}{_feed_tok(op.feed_z)}")
                    last_motion = "G01"
            else:
                # 严格安全轴序：先抬 Z 到安全高度，再移 XY，再降 Z，绝不三轴斜线快移撞压板！
                if prev_pos is None or prev_pos[2] < op.safe_z - 0.01:
                    lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
                lines.append(f"G00 X{_fmt(s.x1, force_dot)} Y{_fmt(s.y1, force_dot)}")
                last_motion = "G00"
                if s.z1 < op.safe_z - 0.01:
                    if s.z1 >= 0.0:
                        lines.append(f"G00 Z{_fmt(s.z1, force_dot)}")
                        last_motion = "G00"
                    else:
                        lines.append(f"G01 Z{_fmt(s.z1, force_dot)}{_feed_tok(op.feed_z)}")
                        last_motion = "G01"
            prev_pos = (s.x1, s.y1, s.z1)

        # 跳过零长度无效段
        if (
            s.kind not in ("arc_cw", "arc_ccw")
            and abs(s.x2 - s.x1) < 0.0005
            and abs(s.y2 - s.y1) < 0.0005
            and abs(s.z2 - s.z1) < 0.0005
            and not s.comp_mode
        ):
            continue

        comp_prefix = ""
        if s.comp_mode and not is_simple_controller(machine):
            if s.comp_mode in ("G41", "G42"):
                comp_prefix = f"{s.comp_mode} D{op.tool_number:02d} "
            elif s.comp_mode == "G40":
                comp_prefix = "G40 "

        seg_feed_preview = s.feed or op.feed_xy
        role_note = (
            " ( CORNER DECEL )"
            if (s.pass_role == "corner" and seg_feed_preview < (op.feed_finish or op.feed_xy))
            else ""
        )

        if s.kind == "rapid":
            if abs(s.x2 - s.x1) > 0.001 or abs(s.y2 - s.y1) > 0.001:
                if s.z1 < 0.0 or s.z2 < 0.0:
                    lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
                lines.append(f"G00 X{_fmt(s.x2, force_dot)} Y{_fmt(s.y2, force_dot)}")
                if abs(s.z2 - s.z1) > 0.001 and s.z2 >= 0.0:
                    lines.append(f"G00 Z{_fmt(s.z2, force_dot)}")
                last_motion = "G00"
            elif abs(s.z2 - s.z1) > 0.0005:
                lines.append(f"G00 Z{_fmt(s.z2, force_dot)}")
                last_motion = "G00"
        elif s.kind == "plunge":
            seg_f = s.feed or op.feed_z
            xyz = _modal_xyz(s.x2, s.y2, s.z2)
            if xyz:
                g_tok = "G01 " if last_motion != "G01" else ""
                lines.append(f"{g_tok}{xyz}{_feed_tok(seg_f)}")
                last_motion = "G01"
        elif s.kind in ("arc_cw", "arc_ccw") and s.i is not None and s.j is not None:
            # 圆弧端点半径几何自校验（防止三菱 P70 ARC ENDPOINT 与 FluidNC Error 33 报警）
            r_start = math.hypot(s.i, s.j)
            r_end = math.hypot(s.x2 - (s.x1 + s.i), s.y2 - (s.y1 + s.j))
            seg_f = s.feed or (max(60, int(op.feed_xy * 0.80)) if abs(s.z2 - s.z1) > 0.001 else op.feed_xy)
            if r_start >= 0.02 and abs(r_start - r_end) <= 0.005:
                gcode = "G02" if s.kind == "arc_cw" else "G03"
                z_part = f" Z{_fmt(s.z2, force_dot)}" if abs(s.z2 - s.z1) > 0.0005 else ""
                lines.append(
                    f"{gcode} X{_fmt(s.x2, force_dot)} Y{_fmt(s.y2, force_dot)}{z_part} "
                    f"I{_fmt(s.i, force_dot)} J{_fmt(s.j, force_dot)}{_feed_tok(seg_f)}{role_note}"
                )
                last_motion = gcode
            else:
                xyz = _modal_xyz(s.x2, s.y2, s.z2, force_all=True)
                lines.append(f"G01 {xyz}{_feed_tok(seg_f)}")
                last_motion = "G01"
        elif s.kind == "helix":
            seg_f = s.feed or max(60, int(op.feed_xy * 0.75))
            xyz = _modal_xyz(s.x2, s.y2, s.z2)
            if xyz:
                g_tok = "G01 " if last_motion != "G01" else ""
                lines.append(f"{g_tok}{xyz}{_feed_tok(seg_f)}")
                last_motion = "G01"
        else:
            seg_f = s.feed or op.feed_xy
            xyz = _modal_xyz(s.x2, s.y2, s.z2, force_all=bool(comp_prefix))
            if xyz or comp_prefix:
                g_tok = "G01 " if (last_motion != "G01" or comp_prefix) else ""
                lines.append(f"{comp_prefix}{g_tok}{xyz}{_feed_tok(seg_f)}{role_note}")
                last_motion = "G01"
        prev_pos = (s.x2, s.y2, s.z2)

    if prev_pos is None or prev_pos[2] < op.safe_z - 0.01:
        lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
    return lines


def _rotate_xy(x: float, y: float, deg: float) -> tuple[float, float]:
    if abs(deg) < 1e-4:
        return (x, y)
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    return (x * c - y * s, x * s + y * c)


def _rotate_segments_for_fluidnc(segs: list[ToolpathSegment], deg: float) -> list[ToolpathSegment]:
    """FluidNC 不支持 G68，后端直接对坐标和 I/J 做 2D 数学预旋转。"""
    if abs(deg) < 1e-4:
        return segs
    out: list[ToolpathSegment] = []
    for seg in segs:
        x1, y1 = _rotate_xy(seg.x1, seg.y1, deg)
        x2, y2 = _rotate_xy(seg.x2, seg.y2, deg)
        ri, rj = seg.i, seg.j
        if ri is not None and rj is not None:
            ri, rj = _rotate_xy(ri, rj, deg)
            ri, rj = round(ri, 3), round(rj, 3)
        out.append(
            seg.model_copy(
                update={
                    "x1": round(x1, 3),
                    "y1": round(y1, 3),
                    "x2": round(x2, 3),
                    "y2": round(y2, 3),
                    "i": ri,
                    "j": rj,
                }
            )
        )
    return out


def _build_header(
    prog_no: str,
    title: str,
    machine: MachineProfile,
    material: MaterialPreset,
    part: PartModel,
    safe_z: float,
    work_rotation_deg: float = 0.0,
    use_hsm_smoothing: bool = False,
) -> list[str]:
    if machine.controller == "siemens_840d":
        return [
            f"; {title}",
            f"; PART: {part.name} | MATERIAL: {material.code}",
            f"; CONTROLLER: SIEMENS 840D (ISO) | SPINDLE: {machine.spindle_kw}kW | COOLANT: {machine.coolant_mode.upper()}",
            "G17 G90 G54 G40 G49 G80",
            f"G00 Z{_fmt(safe_z, False)}",
        ]
    if is_simple_controller(machine):
        rot_note = f" | ROTATED {work_rotation_deg:+.2f} DEG" if abs(work_rotation_deg) > 1e-4 else ""
        return [
            f"( {title} )",
            f"( PART: {part.name} | MATERIAL: {material.code}{rot_note} )",
            f"( CONTROLLER: FluidNC / GRBL | SPINDLE: {machine.spindle_kw}kW | COOLANT: {machine.coolant_mode.upper()} )",
            "G17 G21 G90 G54",
            f"G00 Z{_fmt(safe_z, False)}",
        ]
    lines = [
        "%",
        f"{prog_no} ({title})",
        f"( PART: {part.name} | MATERIAL: {material.code} )",
        f"( CONTROLLER: {machine.short_name} | SPINDLE: {machine.spindle_kw}kW | COOLANT: {machine.coolant_mode.upper()} | M60/M70 SAFE DECIMAL )",
        "G17 G40 G49 G80 G90 G54",
        "G91 G28 Z0.",
        "G90",
    ]
    if abs(work_rotation_deg) > 1e-4:
        lines.append(f"G68 X0. Y0. R{_fmt(work_rotation_deg, True)} ( 异形毛坯夹歪角度补偿 )")
    if use_hsm_smoothing:
        if machine.controller == "haas":
            lines.append("G187 P3 E0.02 ( HAAS 高速高光平滑：P3 精加工档，E0.02mm 轮廓公差 )")
        else:
            lines.append("G05.1 Q1 ( MITSUBISHI/FANUC 高速高精度平滑前瞻开启 - 老款M60若报警请关闭此项 )")
    return lines


def _build_footer(
    machine: MachineProfile,
    safe_z: float,
    work_rotation_deg: float = 0.0,
    use_hsm_smoothing: bool = False,
) -> list[str]:
    if is_simple_controller(machine):
        lines = []
        if machine.coolant_mode != "dry_air":
            lines.append("M09")
        lines.extend([
            "M05",
            f"G00 Z{_fmt(safe_z, False)}",
            "G00 X0 Y0",
            "M30",
        ])
        return lines
    lines = ["G40"]
    if use_hsm_smoothing:
        if machine.controller == "haas":
            lines.append("G187 P1 E0.05 ( 恢复 HAAS 默认平滑档 )")
        else:
            lines.append("G05.1 Q0 ( 高速高精度平滑前瞻关闭 )")
    if abs(work_rotation_deg) > 1e-4:
        lines.append("G69 ( 取消坐标系旋转 )")
    lines.extend([
        "M09",
        "M05",
        "G91 G28 Z0.",
        "G91 G28 Y0.",
        "G90",
        "M30",
        "%",
    ])
    return lines


def _build_dry_run_trace_file(
    part: PartModel,
    machine: MachineProfile,
    material: MaterialPreset,
    safe_z: float,
    work_rotation_deg: float,
    use_line_numbers: bool,
) -> GCodeFileOutput:
    """生成 Z+5mm 贴近工件上方慢速走一圈外轮廓的试走描边核对程序（不开主轴、不切料，10秒肉眼核对异形毛坯对刀防撞）。"""
    force_dot = not is_simple_controller(machine)
    safe_ctrl = controller_tag(machine)
    lines = _build_header("O0001", "DRY-RUN Z+5MM BOUNDARY CHECK (NO SPINDLE)", machine, material, part, safe_z, work_rotation_deg)
    lines.append("( === 异形毛坯上机防撞试走：主轴不转，刀尖停在毛坯顶面上方 Z+5mm 慢速描一圈外形 === )")
    lines.append("( 请手握进给保持/急停，肉眼确认轨迹稳稳落在毛坯范围内且不碰压板 )")

    # 取外轮廓关键点（优先异形 outline_points，否则取包络矩形）
    if part.part_shape == "freeform" and len(part.outline_points) >= 3:
        pts = [(float(p[0]), float(p[1])) for p in part.outline_points]
        pts.append(pts[0])
    else:
        pts = [(0.0, 0.0), (part.length_x, 0.0), (part.length_x, part.width_y), (0.0, part.width_y), (0.0, 0.0)]

    # 减去 G54 偏移
    from app.services.cam_engine import compute_origin_offset
    ox, oy = compute_origin_offset(part)
    g_pts = [(px - ox, py - oy) for px, py in pts]
    if is_simple_controller(machine) and abs(work_rotation_deg) > 1e-4:
        g_pts = [_rotate_xy(x, y, work_rotation_deg) for x, y in g_pts]

    lines.append(f"G00 Z{_fmt(safe_z, force_dot)}")
    lines.append(f"G00 X{_fmt(g_pts[0][0], force_dot)} Y{_fmt(g_pts[0][1], force_dot)}")
    lines.append(f"G01 Z{_fmt(5.0, force_dot)} F300")
    for x, y in g_pts[1:]:
        lines.append(f"G01 X{_fmt(x, force_dot)} Y{_fmt(y, force_dot)} F600")
    lines.append(f"G00 Z{_fmt(safe_z, force_dot)}")
    lines.extend(_build_footer(machine, safe_z, work_rotation_deg))
    lines = _apply_line_numbers(lines, use_line_numbers)
    return GCodeFileOutput(
        filename=f"00_DRYRUN_TRACE_{safe_ctrl}.nc",
        program_number="O0001",
        tool_number=None,
        tool_name="空走描边核对（主轴不转 · Z+5mm）",
        operations_summary="上机前贴近顶面 +5mm 慢速描边一圈，肉眼确认异形毛坯对刀无偏位",
        line_count=len(lines),
        estimated_seconds=18.0,
        content="\n".join(lines) + "\n",
    )


def _build_soft_jaw_fixture_file(
    part: PartModel,
    machine: MachineProfile,
    safe_z: float,
    use_line_numbers: bool,
) -> GCodeFileOutput:
    """针对异形毛坯，一键生成在铝板/铝软爪上铣 5mm 深仿形定位凹槽（阴模）的治具程序。"""
    force_dot = not is_simple_controller(machine)
    safe_ctrl = controller_tag(machine)
    from app.data.presets import MATERIALS
    al_mat = MATERIALS["al_6061"]
    lines = _build_header("O9001", "SOFT-JAW / AL-FIXTURE POCKET (5MM DEEP)", machine, al_mat, part, safe_z, 0.0)
    lines.append("( === 异形毛坯专用：先在废铝板或铝软爪上铣出 5mm 深仿形定位槽，放上毛坯即自动定零 === )")
    sj_rpm = min(machine.max_rpm, max(machine.min_rpm, 6000))
    sj_feed = min(800, max(250, int(sj_rpm * 0.13)))
    sj_tool_r = 3.0  # 默认 Ø6 立铣刀内偏 3mm，避免仿形槽铣大一圈导致无法定位
    lines.append(f"S{sj_rpm} M03")
    if is_simple_controller(machine):
        lines.append("G04 P3.0")
    else:
        lines.append("M08")

    from app.services.cam_engine import compute_origin_offset
    ox, oy = compute_origin_offset(part)
    if part.part_shape == "freeform" and len(part.outline_points) >= 3:
        raw_pts = [(float(p[0]) - ox, float(p[1]) - oy) for p in part.outline_points]
    else:
        raw_pts = [(-ox, -oy), (part.length_x - ox, -oy), (part.length_x - ox, part.width_y - oy), (-ox, part.width_y - oy)]
    pts = list(raw_pts)
    try:
        from shapely.geometry import Polygon as _SJPoly
        _sp = _SJPoly(raw_pts).buffer(-sj_tool_r, join_style=2)
        if not _sp.is_empty:
            _sp_one = max(_sp.geoms, key=lambda g: g.area) if hasattr(_sp, "geoms") else _sp
            if _sp_one.geom_type == "Polygon" and len(_sp_one.exterior.coords) >= 4:
                pts = [(float(q[0]), float(q[1])) for q in list(_sp_one.exterior.coords)[:-1]]
    except Exception:
        pass
    pts.append(pts[0])

    for z in (-2.5, -5.0):
        lines.append(f"( SOFT JAW LAYER Z={_fmt(z, force_dot)} )")
        lines.append(f"G00 Z{_fmt(safe_z, force_dot)}")
        lines.append(f"G00 X{_fmt(pts[0][0], force_dot)} Y{_fmt(pts[0][1], force_dot)}")
        lines.append(f"G01 Z{_fmt(z, force_dot)} F250")
        for x, y in pts[1:]:
            lines.append(f"G01 X{_fmt(x, force_dot)} Y{_fmt(y, force_dot)} F{sj_feed}")
        lines.append(f"G00 Z{_fmt(safe_z, force_dot)}")

    lines.extend(_build_footer(machine, safe_z, 0.0))
    lines = _apply_line_numbers(lines, use_line_numbers)
    return GCodeFileOutput(
        filename=f"98_FIXTURE_SOFTJAW_{safe_ctrl}.nc",
        program_number="O9001",
        tool_number=4,
        tool_name="铝软爪仿形定位凹槽治具（深 5mm）",
        operations_summary="在铝板/软爪上铣出异形定位凹槽，放入异形毛坯自动找正对零",
        line_count=len(lines),
        estimated_seconds=45.0,
        content="\n".join(lines) + "\n",
    )


def _build_flip_op2_file(
    part: PartModel,
    machine: MachineProfile,
    material: MaterialPreset,
    operations: list[OperationPlan],
    use_line_numbers: bool,
) -> GCodeFileOutput | None:
    """当第一序毛坯底面留有夹持工艺台时，自动生成第二序翻面飞底面程序。"""
    remain_bottom = round(part.stock_z - part.stock_top_allowance - part.thickness_z, 2)
    contour_op = next((o for o in operations if o.op_type == "contour_finish"), None)
    # 若毛坯厚度比成品厚留了余量，或外轮廓留了夹持台阶（底面需要翻面飞平），即生成 OP2
    cut_amount = remain_bottom if remain_bottom >= 0.3 else (round(max(0.0, part.thickness_z - (part.features[-1].depth if part.features else 16.0)), 2) if contour_op else 0.0)
    if cut_amount < 0.3:
        cut_amount = 1.5

    face_op = next((o for o in operations if o.op_type == "face_mill" and o.tool_number > 0), None)
    ref_op = face_op or next((o for o in operations if o.tool_number > 0), None)
    if not ref_op:
        return None

    force_dot = not is_simple_controller(machine)
    safe_z = ref_op.safe_z
    ap = max(0.3, min(1.0, ref_op.step_down))
    ae = max(1.0, ref_op.step_over)
    r = ref_op.tool_diameter / 2.0
    layers = max(1, math.ceil(cut_amount / ap))

    prog_no = "O2001"
    safe_ctrl = controller_tag(machine)
    lines = _build_header(
        prog_no,
        f"OP2 FLIP FACE BACKSIDE ({cut_amount:g}mm) T{ref_op.tool_number:02d}",
        machine,
        material,
        part,
        safe_z,
    )
    lines.append("( === 第二序翻面加工：将第一面已加工平面贴紧平行垫铁/软爪，以翻面后顶面为新 Z0 === )")
    lines.append(f"( 目标：去除底面工艺台 {cut_amount:g}mm，使零件最终厚度达到 {part.thickness_z:g}mm )")
    lines.append(f"S{ref_op.rpm} {ref_op.spindle_direction}")
    if is_simple_controller(machine):
        lines.append("G04 P3.0")
    lines.extend(_emit_coolant_on(ref_op.coolant_mode, machine))

    from app.services.cam_engine import compute_origin_offset
    ox_flip, oy_flip = compute_origin_offset(part)
    x_min = -ox_flip - r * 0.5 - 2.0
    x_max = part.length_x - ox_flip + r * 0.5 + 2.0
    y_min = -oy_flip + r * 0.3
    y_max = part.width_y - oy_flip - r * 0.3

    for li in range(1, layers + 1):
        z = -min(cut_amount, li * ap)
        lines.append(f"( OP2 LAYER {li}/{layers}: Z={_fmt(z, force_dot)} )")
        lines.append(f"G00 Z{_fmt(safe_z, force_dot)}")
        lines.append(f"G00 X{_fmt(x_min, force_dot)} Y{_fmt(y_min, force_dot)}")
        lines.append(f"G01 Z{_fmt(z, force_dot)} F{ref_op.feed_z}")
        y = y_min
        direction = 1
        while y <= y_max + 0.01:
            nx = x_max if direction == 1 else x_min
            lines.append(f"G01 X{_fmt(nx, force_dot)} Y{_fmt(y, force_dot)} F{ref_op.feed_xy}")
            y_next = y + ae
            if y_next <= y_max + 0.01:
                lines.append(f"G01 Y{_fmt(min(y_next, y_max), force_dot)} F{ref_op.feed_xy}")
            y = y_next
            direction *= -1
        lines.append(f"G00 Z{_fmt(safe_z, force_dot)}")

    lines.extend(_build_footer(machine, safe_z))
    lines = _apply_line_numbers(lines, use_line_numbers)
    content = "\n".join(lines) + "\n"
    return GCodeFileOutput(
        filename=f"99_OP2_FLIP_{safe_ctrl}_T{ref_op.tool_number:02d}_D{ref_op.tool_diameter:g}.nc",
        program_number=prog_no,
        tool_number=ref_op.tool_number,
        tool_name=f"{ref_op.tool_name}（第二序翻面飞底面）",
        operations_summary=f"第二序翻面飞掉底面 {cut_amount:g}mm 至成品总厚 {part.thickness_z:g}mm",
        line_count=len(lines),
        estimated_seconds=round(layers * 22.0, 1),
        content=content,
    )


def generate_gcode_files(
    part: PartModel,
    machine: MachineProfile,
    material: MaterialPreset,
    tool_change_mode: ToolChangeMode,
    operations: list[OperationPlan],
    segments: list[ToolpathSegment],
    use_line_numbers: bool = False,
    include_flip_setup: bool = True,
    work_rotation_deg: float = 0.0,
    include_dry_run_trace: bool = False,
    include_soft_jaw_fixture: bool = False,
    use_hsm_smoothing: bool = False,
    custom_gcode: Optional[object] = None,
    fixture_wcs_list: Optional[list[str]] = None,
) -> list[GCodeFileOutput]:
    def _custom_gc_lines(attr: str) -> list[str]:
        txt = getattr(custom_gcode, attr, None) if custom_gcode is not None else None
        if not txt:
            return []
        return [ln.rstrip() for ln in str(txt).replace("\r\n", "\n").split("\n") if ln.strip()]

    eff_segments = (
        _rotate_segments_for_fluidnc(segments, work_rotation_deg)
        if is_simple_controller(machine) and abs(work_rotation_deg) > 1e-4
        else segments
    )
    seg_by_op: dict[str, list[ToolpathSegment]] = {}
    for seg in eff_segments:
        seg_by_op.setdefault(seg.op_id, []).append(seg)

    valid_ops = [op for op in operations if op.tool_number > 0 and not op.skipped]
    if not valid_ops:
        return []

    effective_mode = tool_change_mode
    if not machine.has_atc and effective_mode == "atc":
        effective_mode = "split_by_tool"

    max_safe_z = max(o.safe_z for o in valid_ops)
    outputs: list[GCodeFileOutput] = []

    if include_dry_run_trace:
        outputs.append(
            _build_dry_run_trace_file(part, machine, material, max_safe_z, work_rotation_deg, use_line_numbers)
        )

    if effective_mode == "split_by_tool":
        groups: OrderedDict[int, list[OperationPlan]] = OrderedDict()
        for op in valid_ops:
            groups.setdefault(op.tool_number, []).append(op)

        for file_idx, (t_num, ops_in_group) in enumerate(groups.items(), start=1):
            prog_no = f"O{1000 + file_idx}"
            t_name = ops_in_group[0].tool_name.replace("(", "[").replace(")", "]")
            d_str = f"D{ops_in_group[0].tool_diameter:g}"
            summary = " + ".join(op.op_label for op in ops_in_group)
            title = f"STEP {file_idx:02d} T{t_num:02d} {d_str} MANUAL SETUP"

            lines = _build_header(prog_no, title, machine, material, part, max_safe_z, work_rotation_deg, use_hsm_smoothing)
            lines.extend(_custom_gc_lines("header"))
            group_segs = [s for op in ops_in_group for s in seg_by_op.get(op.id, [])]
            g_min_z = min((min(s.z1, s.z2) for s in group_segs), default=0.0)
            req_stickout = round(abs(min(0.0, g_min_z)) + 4.0, 1)
            lines.append(f"( === 请手动装夹 T{t_num:02d}: {t_name}，并对好当前刀具顶面 Z0 === )")
            lines.append(
                f"( Z_EXTREMES: MIN_Z={_fmt(g_min_z, machine.controller != 'fluidnc')} | MAX_Z={_fmt(max_safe_z, machine.controller != 'fluidnc')} | MIN_STICKOUT>={req_stickout:g}mm )"
            )
            first_op = ops_in_group[0]
            active_rpm = first_op.rpm
            active_dir = first_op.spindle_direction
            active_cool = first_op.coolant_mode
            lines.append(f"S{active_rpm} {active_dir}")
            if is_simple_controller(machine):
                lines.append("G04 P3.0 ( WAIT SPINDLE UP TO SPEED )")
            lines.extend(_emit_coolant_on(active_cool, machine))

            for op in ops_in_group:
                if op.rpm != active_rpm or op.spindle_direction != active_dir:
                    if op.spindle_direction != active_dir:
                        lines.append("M05 ( STOP BEFORE SPINDLE DIRECTION REVERSAL )")
                    lines.append(f"S{op.rpm} {op.spindle_direction}")
                    active_rpm = op.rpm
                    active_dir = op.spindle_direction
                if op.coolant_mode != active_cool:
                    if active_cool != "dry_air":
                        lines.append("M09")
                    lines.extend(_emit_coolant_on(op.coolant_mode, machine))
                    active_cool = op.coolant_mode
                lines.extend(_emit_op_body(op, seg_by_op.get(op.id, []), machine))

            lines.extend(_custom_gc_lines("footer"))
            lines.extend(_build_footer(machine, max_safe_z, work_rotation_deg, use_hsm_smoothing))
            lines = _apply_line_numbers(lines, use_line_numbers)
            content = "\n".join(lines) + "\n"
            safe_ctrl = controller_tag(machine)
            outputs.append(
                GCodeFileOutput(
                    filename=f"{file_idx:02d}_{safe_ctrl}_T{t_num:02d}_{d_str}.nc",
                    program_number=prog_no,
                    tool_number=t_num,
                    tool_name=t_name,
                    operations_summary=summary,
                    line_count=len(lines),
                    estimated_seconds=round(sum(o.estimated_seconds for o in ops_in_group), 1),
                    content=content,
                )
            )
    else:
        prog_no = "O1001"
        safe_ctrl = controller_tag(machine, atc=(effective_mode == "atc"))
        lines = _build_header(prog_no, f"{part.name} ALL OPS ({effective_mode.upper()})", machine, material, part, max_safe_z, work_rotation_deg, use_hsm_smoothing)
        lines.extend(_custom_gc_lines("header"))

        current_tool: int | None = None
        active_rpm: int | None = None
        active_dir: str | None = None
        active_cool: str | None = None
        for op in valid_ops:
            if current_tool != op.tool_number:
                if current_tool is not None:
                    if not is_simple_controller(machine):
                        lines.append("G40")
                        lines.append("M09")
                    elif active_cool and active_cool != "dry_air":
                        lines.append("M09")
                    lines.append("M05")
                    if is_simple_controller(machine):
                        lines.append(f"G00 Z{_fmt(max_safe_z, False)}")
                        lines.append("G00 X0 Y0")
                    else:
                        lines.append("G91 G28 Z0.")
                        lines.append("G90")

                if effective_mode == "atc":
                    lines.append(f"( --- SAFE RESTART BLOCK: T{op.tool_number:02d} {op.tool_name} --- )")
                    lines.append("G17 G40 G49 G80 G90 G54")
                    lines.append(f"T{op.tool_number:02d} M06 ( AUTO TOOL CHANGE: {op.tool_name} )")
                    lines.append(f"G43 H{op.tool_number:02d} Z{_fmt(op.safe_z, True)}")
                else:
                    lines.append(f"( >>> 手动换刀停顿：请换装 T{op.tool_number:02d} {op.tool_name} 并核对 Z 零点 <<< )")
                    lines.append("M00")
                    if not is_simple_controller(machine):
                        lines.append("G17 G40 G49 G80 G90 G54 ( SAFE MODAL RESTART )")
                lines.append(f"S{op.rpm} {op.spindle_direction}")
                if is_simple_controller(machine):
                    lines.append("G04 P3.0")
                lines.extend(_emit_coolant_on(op.coolant_mode, machine))
                current_tool = op.tool_number
                active_rpm = op.rpm
                active_dir = op.spindle_direction
                active_cool = op.coolant_mode
            else:
                if op.rpm != active_rpm or op.spindle_direction != active_dir:
                    if op.spindle_direction != active_dir:
                        lines.append("M05 ( STOP BEFORE SPINDLE DIRECTION REVERSAL )")
                    lines.append(f"S{op.rpm} {op.spindle_direction}")
                    active_rpm = op.rpm
                    active_dir = op.spindle_direction
                if op.coolant_mode != active_cool:
                    if active_cool and active_cool != "dry_air":
                        lines.append("M09")
                    lines.extend(_emit_coolant_on(op.coolant_mode, machine))
                    active_cool = op.coolant_mode

            lines.extend(_emit_op_body(op, seg_by_op.get(op.id, []), machine))

        lines.extend(_custom_gc_lines("footer"))
        lines.extend(_build_footer(machine, max_safe_z, work_rotation_deg, use_hsm_smoothing))
        lines = _apply_line_numbers(lines, use_line_numbers)
        content = "\n".join(lines) + "\n"
        outputs.append(
            GCodeFileOutput(
                filename=f"{safe_ctrl}_ALL_OPS.nc",
                program_number=prog_no,
                tool_number=None,
                tool_name="多刀合并程序" + ("（含 M00 手动换刀暂停）" if effective_mode == "manual_m00" else "（ATC 自动换刀）"),
                operations_summary=" → ".join(op.op_label for op in valid_ops),
                line_count=len(lines),
                estimated_seconds=round(sum(o.estimated_seconds for o in valid_ops), 1),
                content=content,
            )
        )

    if include_soft_jaw_fixture:
        outputs.append(_build_soft_jaw_fixture_file(part, machine, max_safe_z, use_line_numbers))

    if include_flip_setup:
        flip_file = _build_flip_op2_file(part, machine, material, valid_ops, use_line_numbers)
        if flip_file:
            outputs.append(flip_file)

    valid_wcs = [w.strip().upper() for w in (fixture_wcs_list or []) if w.strip().upper() in ("G54", "G55", "G56", "G57", "G58", "G59")]
    if len(valid_wcs) >= 2 and outputs and not is_simple_controller(machine):
        safe_ctrl = controller_tag(machine)
        base_body_files = [f for f in outputs if not f.filename.startswith(("00_", "99_"))]
        if base_body_files:
            ref_f = base_body_files[0]
            p_num = ref_f.program_number.lstrip("O") or "1001"
            multi_lines = [
                "%",
                f"O9800 ( MULTI-WCS BATCH: {' '.join(valid_wcs)} )",
                f"( PART: {part.name} | MACHINE: {machine.short_name} )",
                "G17 G40 G49 G80 G90",
            ]
            for idx_w, wcs_code in enumerate(valid_wcs, start=1):
                multi_lines.append(f"( === WORKPIECE {idx_w}/{len(valid_wcs)} : {wcs_code} === )")
                multi_lines.append(f"{wcs_code}")
                multi_lines.append(f"M98 P{p_num} ( CALL {ref_f.filename} )")
            multi_lines.extend(_build_footer(machine, max_safe_z))
            multi_lines = _apply_line_numbers(multi_lines, use_line_numbers)
            outputs.append(
                GCodeFileOutput(
                    filename=f"98_MULTI_WCS_{safe_ctrl}_{len(valid_wcs)}PCS.nc",
                    program_number="O9800",
                    tool_number=0,
                    tool_name=f"一夹多件批量调用（{' / '.join(valid_wcs)}）",
                    operations_summary=f"通过 M98 子程序调用依次加工 {len(valid_wcs)} 个工件坐标系（{'、'.join(valid_wcs)}）",
                    line_count=len(multi_lines),
                    estimated_seconds=round(sum(f.estimated_seconds for f in base_body_files) * len(valid_wcs), 1),
                    content="\n".join(multi_lines) + "\n",
                )
            )

    if machine.controller == "siemens_840d":
        outputs = [o.model_copy(update={"content": _to_siemens_comments(o.content)}) for o in outputs]

    return outputs
