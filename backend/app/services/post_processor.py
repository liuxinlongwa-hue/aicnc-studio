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
    PostConfig,
    ToolChangeMode,
    ToolpathSegment,
)


from app.services.dialect import (
    controller_tag,
    is_simple_controller,
    rigid_tap_style,
    supports_g68_rotation,
)


_ASCII_SYMBOL_MAP = str.maketrans(
    {
        "Ø": "D",
        "ø": "d",
        "×": "x",
        "±": "+/-",
        "°": "DEG",
        "≥": ">=",
        "≤": "<=",
        "→": "->",
        "·": "-",
        "—": "-",
        "–": "-",
        "（": "[",
        "）": "]",
        "：": ":",
        "，": ",",
        "、": ",",
        "；": ";",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "「": "[",
        "」": "]",
    }
)


def _ascii_label(text: str, fallback: str = "ITEM") -> str:
    """将中文/符号标签转为工业数控系统 7-bit ASCII 安全字符串（禁止嵌套括号与非 ASCII 字节）。"""
    s = str(text or "").translate(_ASCII_SYMBOL_MAP)
    s = s.replace("(", "[").replace(")", "]")
    s = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in s)
    s = re.sub(r"\[\s*\]", "", s)
    s = re.sub(r"\s+", " ", s).strip(" -|:,;")
    return s or fallback


def _sanitize_gcode_ascii(content: str) -> str:
    """最终导出兜底：确保每行 G 代码均为纯 7-bit ASCII，防止老款三菱/FANUC/Haas 传程序报字符校验错。"""
    out: list[str] = []
    for ln in content.split("\n"):
        if all(ord(ch) < 128 for ch in ln):
            out.append(ln)
            continue
        cleaned = ln.translate(_ASCII_SYMBOL_MAP)
        cleaned = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in cleaned)
        cleaned = re.sub(r"[ ]{2,}", " ", cleaned).rstrip()
        out.append(cleaned)
    return "\n".join(out)


def _part_outer_contour_points(part: PartModel) -> list[tuple[float, float]]:
    """按零件真实外形（矩形/圆盘/L型/抱箍/自由轮廓）返回闭合点列（不含重复首点，单位 mm，零件局部坐标）。"""
    lx, ly = float(part.length_x), float(part.width_y)
    if part.part_shape == "freeform" and len(part.outline_points) >= 3:
        return [(float(p[0]), float(p[1])) for p in part.outline_points]
    if part.part_shape == "circular":
        cx, cy = lx / 2.0, ly / 2.0
        rad = max(1.0, min(lx, ly) / 2.0)
        steps = 48
        return [
            (round(cx + rad * math.cos(2.0 * math.pi * k / steps), 3), round(cy + rad * math.sin(2.0 * math.pi * k / steps), 3))
            for k in range(steps)
        ]
    if part.part_shape == "l_shaped":
        cx45, cy45 = lx * 0.45, ly * 0.45
        return [
            (0.0, 0.0),
            (lx, 0.0),
            (lx, ly - cy45),
            (lx - cx45, ly - cy45),
            (lx - cx45, ly),
            (0.0, ly),
        ]
    if part.part_shape == "clamp_profile":
        rad = ly / 2.0
        ear_top = max(rad, ly - 4.0)
        ear_bot = min(rad, 4.0)
        pts: list[tuple[float, float]] = [(lx, ear_bot), (lx, ear_top), (rad, ear_top), (rad, ly)]
        steps = 24
        for k in range(1, steps):
            ang = math.pi / 2.0 + math.pi * (k / steps)
            pts.append((round(rad + rad * math.cos(ang), 3), round(rad + rad * math.sin(ang), 3)))
        pts.append((rad, ear_bot))
        return pts
    return [(0.0, 0.0), (lx, 0.0), (lx, ly), (0.0, ly)]


def _to_siemens_comments(content: str) -> str:
    """Siemens 840D 用分号注释而非括号注释，把单行 ( ... ) 注释转成 ; ...。"""
    out: list[str] = []
    for ln in content.split("\n"):
        if "(" in ln:
            ln = re.sub(r"\(([^()]*)\)", r";\1", ln)
        out.append(ln)
    return "\n".join(out)


def _fmt(v: float, force_dot: bool = True, decimals: int = 3) -> str:
    """
    工业级坐标格式化（特别针对三菱 M60/M70）：
    force_dot=True 时整数强制保留尾随小数点（如 25 -> 25., 0 -> 0.），
    彻底杜绝三菱 M60 把无小数点的 Z25 误读为 0.025mm 导致撞刀！
    """
    d = 4 if decimals == 4 else 3
    eps = 0.5 * (10.0 ** (-d))
    if abs(v) < eps:
        v = 0.0
    s = f"{v:.{d}f}".rstrip("0")
    if s.endswith("."):
        return s if force_dot else s[:-1]
    return s


def _fit_circle_3pts(
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
) -> tuple[float, float, float, bool] | None:
    """三点拟合圆心与半径，返回 (cx, cy, r, is_ccw)，共线或半径不合理则返回 None。"""
    ax, ay = p1
    bx, by = p2
    cx, cy = p3
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-6:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    if r < 0.1 or r > 2000.0:
        return None
    cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
    return (ux, uy, r, cross > 0)


def _compress_helix_segments(segs: list[ToolpathSegment]) -> list[ToolpathSegment]:
    """将连续共圆心的 helix 小线段压缩为标准半圆/扇形螺旋圆弧段（带 i/j），输出原生 G02/G03 X.. Y.. Z.. I.. J..。"""
    if len(segs) < 6:
        return segs
    out: list[ToolpathSegment] = []
    idx = 0
    n = len(segs)
    while idx < n:
        if segs[idx].kind != "helix":
            out.append(segs[idx])
            idx += 1
            continue
        # 收集连续相连的 helix 段
        run_end = idx + 1
        while (
            run_end < n
            and segs[run_end].kind == "helix"
            and segs[run_end].feed == segs[idx].feed
            and math.hypot(segs[run_end].x1 - segs[run_end - 1].x2, segs[run_end].y1 - segs[run_end - 1].y2) < 0.01
            and abs(segs[run_end].z1 - segs[run_end - 1].z2) < 0.01
        ):
            run_end += 1
        run = segs[idx:run_end]
        if len(run) < 6:
            out.extend(run)
            idx = run_end
            continue
        mid = len(run) // 2
        fit = _fit_circle_3pts((run[0].x1, run[0].y1), (run[min(2, mid)].x2, run[min(2, mid)].y2), (run[min(4, len(run) - 1)].x2, run[min(4, len(run) - 1)].y2))
        if fit is None:
            out.extend(run)
            idx = run_end
            continue
        cx, cy, rad, is_ccw = fit
        # 校验所有点均落在同一圆周上（容差 0.02mm）
        pts_all = [(run[0].x1, run[0].y1, run[0].z1)] + [(s.x2, s.y2, s.z2) for s in run]
        if not all(abs(math.hypot(px - cx, py - cy) - rad) <= 0.02 for px, py, _ in pts_all):
            out.extend(run)
            idx = run_end
            continue
        # 按累计扫角 <= 170° 切分成标准螺旋圆弧段（兼顾半圆/整圆兼容所有控制器，且支持 R 格式）
        arc_kind = "arc_ccw" if is_ccw else "arc_cw"
        a0 = math.atan2(pts_all[0][1] - cy, pts_all[0][0] - cx)
        seg_start = pts_all[0]
        prev_ang = a0
        acc_sweep = 0.0
        for p_idx in range(1, len(pts_all)):
            px, py, pz = pts_all[p_idx]
            ang = math.atan2(py - cy, px - cx)
            da = ang - prev_ang
            if is_ccw:
                while da <= -math.pi:
                    da += 2.0 * math.pi
                while da > math.pi:
                    da -= 2.0 * math.pi
            else:
                while da >= math.pi:
                    da -= 2.0 * math.pi
                while da < -math.pi:
                    da += 2.0 * math.pi
            acc_sweep += abs(da)
            prev_ang = ang
            if acc_sweep >= math.radians(150.0) or p_idx == len(pts_all) - 1:
                out.append(
                    ToolpathSegment(
                        kind=arc_kind,
                        x1=round(seg_start[0], 4),
                        y1=round(seg_start[1], 4),
                        z1=round(seg_start[2], 4),
                        x2=round(px, 4),
                        y2=round(py, 4),
                        z2=round(pz, 4),
                        i=round(cx - seg_start[0], 4),
                        j=round(cy - seg_start[1], 4),
                        feed=run[0].feed,
                        pass_role=run[0].pass_role,
                        op_id=run[0].op_id,
                        tool_number=run[0].tool_number,
                    )
                )
                seg_start = (px, py, pz)
                acc_sweep = 0.0
        idx = run_end
    return out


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


def _retract_z_lines(cfg: PostConfig) -> list[str]:
    if cfg.safe_retract_mode == "g53":
        return ["G53 G00 Z0."]
    if cfg.safe_retract_mode == "g30":
        return ["G91 G30 Z0.", "G90"]
    return ["G91 G28 Z0.", "G90"]


def _format_arc_ij_or_r(
    gcode: str,
    x1_r: float,
    y1_r: float,
    x2_r: float,
    y2_r: float,
    z2: float,
    z1: float,
    i_r: float,
    j_r: float,
    r_start: float,
    force_dot: bool,
    decimals: int,
    arc_format: str,
    feed_tok: str,
    role_note: str,
) -> str:
    z_part = f" Z{_fmt(z2, force_dot, decimals)}" if abs(z2 - z1) > 0.0005 else ""
    if arc_format == "r":
        # 计算扫角；若为整圆或超 180° 仍回退 I/J（R 无法表达整圆）
        a1 = math.atan2(-j_r, -i_r)
        a2 = math.atan2(y2_r - (y1_r + j_r), x2_r - (x1_r + i_r))
        da = a2 - a1
        if gcode == "G03":
            while da <= 0:
                da += 2.0 * math.pi
        else:
            while da >= 0:
                da -= 2.0 * math.pi
        is_full_circle = math.hypot(x2_r - x1_r, y2_r - y1_r) < 0.005
        if not is_full_circle and abs(abs(da) - math.pi) > 1e-4:
            r_val = r_start if abs(da) <= math.pi else -r_start
            return (
                f"{gcode} X{_fmt(x2_r, force_dot, decimals)} Y{_fmt(y2_r, force_dot, decimals)}"
                f"{z_part} R{_fmt(r_val, force_dot, decimals)}{feed_tok}{role_note}"
            )
    return (
        f"{gcode} X{_fmt(x2_r, force_dot, decimals)} Y{_fmt(y2_r, force_dot, decimals)}{z_part} "
        f"I{_fmt(i_r, force_dot, decimals)} J{_fmt(j_r, force_dot, decimals)}{feed_tok}{role_note}"
    )


def _emit_op_body(
    op: OperationPlan,
    segs: list[ToolpathSegment],
    machine: MachineProfile,
    r_plane: float = 3.0,
    post_config: Optional[PostConfig] = None,
) -> list[str]:
    cfg = post_config or PostConfig()
    decimals = cfg.coord_decimals
    force_dot = not is_simple_controller(machine)
    if cfg.native_helical_arcs and segs:
        segs = _compress_helix_segments(segs)
    lines: list[str] = []
    dir_txt = "CLIMB" if op.cut_direction_used == "climb" else ("CONV" if op.cut_direction_used == "conventional" else "NA")
    cool_txt = op.coolant_mode.upper()
    feat_lbl = _ascii_label(op.feature_name, fallback=op.op_type.upper())
    op_lbl = _ascii_label(op.op_label, fallback=op.op_type.upper())
    tool_lbl = _ascii_label(op.tool_name, fallback=f"T{op.tool_number:02d}")
    lines.append(f"( --- OP {op.order:02d}: {feat_lbl} | {op_lbl} | {dir_txt} | {op.spindle_direction} | {cool_txt} --- )")
    lines.append(
        f"( TOOL: T{op.tool_number:02d} {tool_lbl} | S={op.rpm} {op.spindle_direction} F={op.feed_xy} FIN_F={op.feed_finish} AP={op.step_down}"
        + (f" | CORNER={op.corner_decel_pct}%" if op.corner_decel_pct < 95 else "")
        + (f" | G41/42 D{op.tool_number:02d}" if op.use_cutter_comp else "")
        + " )"
    )

    eff_r = round(min(max(1.0, op.safe_z - 0.5), max(3.0, float(r_plane))), 2)

    # 刚性攻丝固定循环：严格按控制器方言输出（三菱/FANUC/新代先 M05 再 M29+G84；Haas 直接 G84；LinuxCNC 用 G33.1；Mach3 浮动攻丝）
    tap_style = rigid_tap_style(machine)
    if op.op_type == "rigid_tap" and tap_style != "none" and segs:
        first = next((s for s in segs if s.kind == "plunge"), segs[0])
        min_z = min(min(s.z1, s.z2) for s in segs)
        pitch = float(op.thread_pitch) if op.thread_pitch and op.thread_pitch > 0 else 1.0
        exact_tap_feed = round(op.rpm * pitch, 2) if op.thread_pitch and op.thread_pitch > 0 else float(op.feed_z)
        spec_lbl = _ascii_label(op.thread_spec or "THREAD", fallback="THREAD")
        lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
        lines.append(f"G00 X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)}")
        lines.append(f"( {spec_lbl} RIGID TAP: P={pitch:g}MM SYNC_F={exact_tap_feed:g} )")
        if tap_style == "m29_g84":
            lines.append("M05 ( STOP SPINDLE BEFORE M29 RIGID TAP )")
            lines.append(f"M29 S{op.rpm}")
            lines.append(
                f"G98 G84 X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)} "
                f"Z{_fmt(min_z, force_dot)} R{_fmt(eff_r, force_dot)} F{_fmt(exact_tap_feed, force_dot)}"
            )
            lines.append("G80")
        elif tap_style == "haas_g84":
            lines.append(
                f"G98 G84 X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)} "
                f"Z{_fmt(min_z, force_dot)} R{_fmt(eff_r, force_dot)} F{_fmt(exact_tap_feed, force_dot)}"
            )
            lines.append("G80")
        elif tap_style == "linuxcnc_g33_1":
            lines.append(f"G00 Z{_fmt(eff_r, force_dot)}")
            lines.append(f"G33.1 Z{_fmt(min_z, force_dot)} K{_fmt(pitch, force_dot)}")
        else:
            lines.append("( FLOATING TAP HOLDER REQUIRED - DIRECT G84 )")
            lines.append(
                f"G98 G84 X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)} "
                f"Z{_fmt(min_z, force_dot)} R{_fmt(eff_r, force_dot)} F{_fmt(exact_tap_feed, force_dot)}"
            )
            lines.append("G80")
        lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
        return lines

    # 工业控制器原生支持 G81/G73/G83 钻孔固定循环
    if op.op_type == "peck_drill" and machine.supports_canned_cycles and segs:
        # 孔位取自第一段下钻（plunge）的 XY，而不是首段快移起点（那是上一工序的结束位置）
        first = next((s for s in segs if s.kind == "plunge"), segs[0])
        min_z = min(min(s.z1, s.z2) for s in segs)
        peck = round(op.peck_q if op.peck_q > 0 else max(1.5, min(3.5, op.tool_diameter * 0.35)), 2)
        mode = op.drill_mode or "full"
        lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
        lines.append(f"G00 X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)}")
        if mode == "straight":
            lines.append("( SHALLOW HOLE: G81 STRAIGHT DRILL )")
            lines.append(
                f"G98 G81 X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)} "
                f"Z{_fmt(min_z, force_dot)} R{_fmt(eff_r, force_dot)} F{op.feed_z}"
            )
        else:
            g_cycle = "G73" if mode == "chipbreak" else "G83"
            lines.append(
                "( MEDIUM HOLE: G73 CHIP-BREAK PECK DRILL )" if mode == "chipbreak" else "( DEEP HOLE: G83 FULL-RETRACT PECK DRILL )"
            )
            lines.append(
                f"G98 {g_cycle} X{_fmt(first.x1, force_dot)} Y{_fmt(first.y1, force_dot)} "
                f"Z{_fmt(min_z, force_dot)} R{_fmt(eff_r, force_dot)} Q{_fmt(peck, force_dot)} F{op.feed_z}"
            )
        lines.append("G80")
        lines.append(f"G00 Z{_fmt(op.safe_z, force_dot)}")
        return lines

    if op.op_type == "peck_drill" and not machine.supports_canned_cycles:
        lines.append(f"( {_ascii_label(machine.short_name, 'CTRL')}: EXPANDED PECK DRILL MOVES )")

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
            if s.comp_mode == "G40" and not is_simple_controller(machine):
                lines.append("G40")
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
            if s.comp_mode == "G40" and not is_simple_controller(machine):
                lines.append("G40")
            seg_f = s.feed or op.feed_z
            xyz = _modal_xyz(s.x2, s.y2, s.z2)
            if xyz:
                g_tok = "G01 " if last_motion != "G01" else ""
                lines.append(f"{g_tok}{xyz}{_feed_tok(seg_f)}")
                last_motion = "G01"
        elif s.kind in ("arc_cw", "arc_ccw") and s.i is not None and s.j is not None:
            # 舍入至目标小数位后再做圆弧端点半径几何自校验（杜绝舍入后偏差触发三菱 P70 / FluidNC Error 33）
            x1_r, y1_r = round(s.x1, decimals), round(s.y1, decimals)
            x2_r, y2_r = round(s.x2, decimals), round(s.y2, decimals)
            i_r, j_r = round(s.i, decimals), round(s.j, decimals)
            r_start = math.hypot(i_r, j_r)
            r_end = math.hypot(x2_r - (x1_r + i_r), y2_r - (y1_r + j_r))
            seg_f = s.feed or (max(60, int(op.feed_xy * 0.80)) if abs(s.z2 - s.z1) > 0.001 else op.feed_xy)
            if r_start >= 0.02 and abs(r_start - r_end) <= 0.002 and not comp_prefix:
                gcode = "G02" if s.kind == "arc_cw" else "G03"
                lines.append(
                    _format_arc_ij_or_r(
                        gcode, x1_r, y1_r, x2_r, y2_r, s.z2, s.z1, i_r, j_r, r_start,
                        force_dot, decimals, cfg.arc_format, _feed_tok(seg_f), role_note,
                    )
                )
                last_motion = gcode
            else:
                xyz = _modal_xyz(s.x2, s.y2, s.z2, force_all=True)
                lines.append(f"{comp_prefix}G01 {xyz}{_feed_tok(seg_f)}")
                last_motion = "G01"
        elif s.kind == "helix":
            seg_f = s.feed or max(60, int(op.feed_xy * 0.75))
            xyz = _modal_xyz(s.x2, s.y2, s.z2, force_all=bool(comp_prefix))
            if xyz or comp_prefix:
                g_tok = "G01 " if (last_motion != "G01" or comp_prefix) else ""
                lines.append(f"{comp_prefix}{g_tok}{xyz}{_feed_tok(seg_f)}")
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
    include_wcs: bool = True,
    post_config: Optional[PostConfig] = None,
) -> list[str]:
    cfg = post_config or PostConfig()
    safe_title = _ascii_label(title, fallback="CNC PROGRAM")
    safe_part = _ascii_label(part.name, fallback=part.id or "PART")
    safe_mat = _ascii_label(material.code, fallback=material.id)
    safe_ctrl_name = _ascii_label(machine.short_name, fallback=machine.controller.upper())
    wcs_tok = " G54" if include_wcs else ""

    if machine.controller == "siemens_840d":
        return [
            f"; {safe_title}",
            f"; PART: {safe_part} | MATERIAL: {safe_mat}",
            f"; CONTROLLER: SIEMENS 840D [ISO] | SPINDLE: {machine.spindle_kw}KW | COOLANT: {machine.coolant_mode.upper()}",
            f"G17 G71 G90 G94{wcs_tok} G40 G49 G80",
            f"G00 Z{_fmt(safe_z, False, cfg.coord_decimals)}",
        ]
    if is_simple_controller(machine):
        rot_note = f" | ROTATED {work_rotation_deg:+.2f} DEG" if abs(work_rotation_deg) > 1e-4 else ""
        return [
            f"( {safe_title} )",
            f"( PART: {safe_part} | MATERIAL: {safe_mat}{rot_note} )",
            f"( CONTROLLER: FluidNC / GRBL | SPINDLE: {machine.spindle_kw}KW | COOLANT: {machine.coolant_mode.upper()} )",
            f"G17 G21 G90 G94{wcs_tok}",
            f"G00 Z{_fmt(safe_z, False, cfg.coord_decimals)}",
        ]
    rot_note = (
        f" | PRE-ROTATED {work_rotation_deg:+.2f} DEG"
        if (abs(work_rotation_deg) > 1e-4 and not supports_g68_rotation(machine))
        else ""
    )
    lines = [
        "%",
        f"{prog_no} ({safe_title})",
        f"( PART: {safe_part} | MATERIAL: {safe_mat}{rot_note} )",
        f"( CONTROLLER: {safe_ctrl_name} | SPINDLE: {machine.spindle_kw}KW | COOLANT: {machine.coolant_mode.upper()} | METRIC SAFE DECIMAL )",
        f"G17 G21 G40 G49 G80 G90 G94{wcs_tok}",
    ]
    lines.extend(_retract_z_lines(cfg))
    if abs(work_rotation_deg) > 1e-4 and supports_g68_rotation(machine):
        lines.append(f"G68 X0. Y0. R{_fmt(work_rotation_deg, True)} ( WORK COORDINATE ROTATION )")
    if use_hsm_smoothing:
        if machine.controller == "haas":
            lines.append("G187 P3 E0.02 ( HAAS HSM SMOOTHING: P3 FINISH, E0.02MM )")
        else:
            lines.append("G05.1 Q1 ( MITSUBISHI/FANUC AICC SMOOTHING ON )")
    return lines


def _build_footer(
    machine: MachineProfile,
    safe_z: float,
    work_rotation_deg: float = 0.0,
    use_hsm_smoothing: bool = False,
    post_config: Optional[PostConfig] = None,
) -> list[str]:
    cfg = post_config or PostConfig()
    if is_simple_controller(machine):
        lines = []
        if machine.coolant_mode != "dry_air":
            lines.append("M09")
        lines.extend([
            "M05",
            f"G00 Z{_fmt(safe_z, False, cfg.coord_decimals)}",
            "G00 X0 Y0",
            "M30",
        ])
        return lines
    lines = ["G40"]
    if use_hsm_smoothing:
        if machine.controller == "haas":
            lines.append("G187 P1 E0.05 ( RESTORE HAAS DEFAULT SMOOTHING )")
        else:
            lines.append("G05.1 Q0 ( AICC SMOOTHING OFF )")
    if abs(work_rotation_deg) > 1e-4 and supports_g68_rotation(machine):
        lines.append("G69 ( CANCEL COORDINATE ROTATION )")
    lines.extend([
        "M09",
        "M05",
    ])
    lines.extend(_retract_z_lines(cfg))
    if cfg.end_park_mode == "g53_x0_y0":
        lines.append("G53 G00 X0. Y0.")
    elif cfg.end_park_mode == "g28_y0":
        lines.extend(["G91 G28 Y0.", "G90"])
    lines.extend(["M30", "%"])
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
    lines = _build_header("O0001", "DRY-RUN Z+5MM BOUNDARY CHECK - NO SPINDLE", machine, material, part, safe_z, work_rotation_deg)
    lines.append("( DRY-RUN BOUNDARY TRACE: SPINDLE OFF, TOOL TIP AT Z+5MM OVER PART PROFILE )")
    lines.append("( KEEP HAND ON FEED HOLD / E-STOP AND VERIFY CLEARANCE AROUND CLAMPS )")

    # 按零件真实外形（圆盘/L型/抱箍/自由轮廓/矩形）描边
    pts = _part_outer_contour_points(part)
    pts.append(pts[0])

    # 减去 G54 偏移
    from app.services.cam_engine import compute_origin_offset
    ox, oy = compute_origin_offset(part)
    g_pts = [(px - ox, py - oy) for px, py in pts]
    if not supports_g68_rotation(machine) and abs(work_rotation_deg) > 1e-4:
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
        operations_summary="上机前贴近顶面 +5mm 慢速描边一圈，肉眼确认毛坯对刀无偏位",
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
    """针对各类外形毛坯，一键生成在铝板/铝软爪上铣 5mm 深仿形定位凹槽（完整清腔 + 斜坡下刀，非直扎开槽）的治具程序。"""
    force_dot = not is_simple_controller(machine)
    safe_ctrl = controller_tag(machine)
    from app.data.presets import MATERIALS
    al_mat = MATERIALS["al_6061"]
    lines = _build_header("O9001", "SOFT-JAW / AL-FIXTURE POCKET 5MM DEEP", machine, al_mat, part, safe_z, 0.0)
    lines.append("( SOFT-JAW FIXTURE POCKET: 5MM DEEP CONFORMAL CAVITY WITH RAMP ENTRY + FULL CLEARING )")
    sj_rpm = min(machine.max_rpm, max(machine.min_rpm, 6000))
    sj_feed = min(800, max(250, int(sj_rpm * 0.13)))
    sj_ramp_feed = max(120, int(sj_feed * 0.45))
    sj_tool_r = 3.0  # 默认 D6 立铣刀内偏 3mm，保证仿形凹槽与零件外形精准配合
    sj_stepover = round(sj_tool_r * 1.25, 2)  # ~62.5% 刀径步距清空内部余料
    lines.append(f"S{sj_rpm} M03")
    if is_simple_controller(machine):
        lines.append("G04 P3.0")
    else:
        lines.append("M08")

    from app.services.cam_engine import compute_origin_offset
    ox, oy = compute_origin_offset(part)
    raw_pts = [(px - ox, py - oy) for px, py in _part_outer_contour_points(part)]

    # 生成由内向外的同心清腔环（确保完整清空凹槽内部，而非只铣一圈窄槽）
    rings: list[list[tuple[float, float]]] = []
    try:
        from shapely.geometry import Polygon as _SJPoly
        base_poly = _SJPoly(raw_pts)
        if not base_poly.is_valid:
            base_poly = base_poly.buffer(0)
        offset_d = sj_tool_r
        for _ in range(40):
            sp = base_poly.buffer(-offset_d, join_style=2)
            if sp.is_empty:
                break
            sp_one = max(sp.geoms, key=lambda g: g.area) if hasattr(sp, "geoms") else sp
            if sp_one.geom_type != "Polygon" or len(sp_one.exterior.coords) < 4:
                break
            ring = [(round(float(q[0]), 3), round(float(q[1]), 3)) for q in list(sp_one.exterior.coords)[:-1]]
            rings.append(ring)
            offset_d += sj_stepover
    except Exception:
        rings = []

    if not rings:
        rings = [raw_pts]
    # 由最内圈向外圈清腔，最后精修外轮廓壁
    rings.reverse()

    z_levels = (-2.5, -5.0)
    z_prev = 0.0
    for z in z_levels:
        lines.append(f"( SOFT JAW LAYER Z={_fmt(z, force_dot)} - RAMP ENTRY + FULL POCKET )")
        inner = rings[0]
        inner_closed = inner + [inner[0]]
        lines.append(f"G00 Z{_fmt(safe_z, force_dot)}")
        lines.append(f"G00 X{_fmt(inner_closed[0][0], force_dot)} Y{_fmt(inner_closed[0][1], force_dot)}")
        ramp_top = round(z_prev + 0.5, 3)
        lines.append(f"G00 Z{_fmt(max(0.5, ramp_top), force_dot)}")
        if ramp_top < 0.5:
            lines.append(f"G01 Z{_fmt(ramp_top, force_dot)} F{sj_ramp_feed}")

        # 沿最内圈轮廓做斜坡渐进下刀（杜绝平底铣刀垂直直扎实体铝块粘刀断刀）
        seg_lens = [
            math.hypot(inner_closed[k + 1][0] - inner_closed[k][0], inner_closed[k + 1][1] - inner_closed[k][1])
            for k in range(len(inner_closed) - 1)
        ]
        total_len = sum(seg_lens)
        if total_len > 1.0:
            acc = 0.0
            for k in range(len(inner_closed) - 1):
                acc += seg_lens[k]
                frac = min(1.0, acc / total_len)
                z_step = round(ramp_top + (z - ramp_top) * frac, 3)
                nx, ny = inner_closed[k + 1]
                lines.append(
                    f"G01 X{_fmt(nx, force_dot)} Y{_fmt(ny, force_dot)} Z{_fmt(z_step, force_dot)} F{sj_ramp_feed}"
                )
        else:
            lines.append(f"G01 Z{_fmt(z, force_dot)} F{sj_ramp_feed}")

        # 兜底平切最内圈，再依次向外扩圈清空整个软爪型腔
        for r_idx, ring in enumerate(rings):
            rc = ring + [ring[0]]
            if r_idx > 0:
                lines.append(f"G01 X{_fmt(rc[0][0], force_dot)} Y{_fmt(rc[0][1], force_dot)} F{sj_feed}")
            for nx, ny in rc[1:]:
                lines.append(f"G01 X{_fmt(nx, force_dot)} Y{_fmt(ny, force_dot)} F{sj_feed}")
        lines.append(f"G00 Z{_fmt(safe_z, force_dot)}")
        z_prev = z

    lines.extend(_build_footer(machine, safe_z, 0.0))
    lines = _apply_line_numbers(lines, use_line_numbers)
    return GCodeFileOutput(
        filename=f"98_FIXTURE_SOFTJAW_{safe_ctrl}.nc",
        program_number="O9001",
        tool_number=4,
        tool_name="铝软爪仿形定位凹槽治具（深 5mm）",
        operations_summary="在铝板/软爪上斜坡下刀并完整清腔铣出 5mm 深仿形定位凹槽",
        line_count=len(lines),
        estimated_seconds=round(35.0 + len(rings) * 14.0, 1),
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
    contour_feat = (
        next((f for f in part.features if f.id == contour_op.feature_id), None)
        if contour_op
        else next((f for f in part.features if f.enabled and f.type == "contour"), None)
    )
    # 严格按毛坯底面实留余量或外形轮廓实际留台高度计算，绝不误取 features[-1]（如 0.25mm 刻字）导致铣废整件！
    if remain_bottom >= 0.3:
        cut_amount = remain_bottom
    elif contour_feat is not None and (contour_feat.depth or 0.0) > 0.0:
        tab_h = round(part.thickness_z - float(contour_feat.depth), 2)
        cut_amount = tab_h if 0.3 <= tab_h <= max(6.0, part.thickness_z * 0.45) else 1.5
    else:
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
        f"OP2 FLIP FACE BACKSIDE {cut_amount:g}MM T{ref_op.tool_number:02d}",
        machine,
        material,
        part,
        safe_z,
    )
    lines.append("( OP2 FLIP SETUP: CLAMP FINISHED OP1 FACE DOWN ON PARALLELS / SOFT JAWS, SET NEW Z0 ON BACKSIDE TOP )")
    lines.append(f"( TARGET: REMOVE {cut_amount:g}MM BACKSIDE CARRIER STOCK TO FINAL THICKNESS {part.thickness_z:g}MM )")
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
    post_config: Optional[PostConfig] = None,
) -> list[GCodeFileOutput]:
    cfg = post_config or PostConfig()
    def _custom_gc_lines(attr: str) -> list[str]:
        txt = getattr(custom_gcode, attr, None) if custom_gcode is not None else None
        if not txt:
            return []
        return [ln.rstrip() for ln in str(txt).replace("\r\n", "\n").split("\n") if ln.strip()]

    eff_segments = (
        _rotate_segments_for_fluidnc(segments, work_rotation_deg)
        if not supports_g68_rotation(machine) and abs(work_rotation_deg) > 1e-4
        else segments
    )
    seg_by_op: dict[str, list[ToolpathSegment]] = {}
    for seg in eff_segments:
        seg_by_op.setdefault(seg.op_id, []).append(seg)

    valid_ops = [op for op in operations if op.tool_number > 0 and not op.skipped]
    if not valid_ops:
        return []

    effective_mode = tool_change_mode
    if (not machine.has_atc or is_simple_controller(machine)) and effective_mode == "atc":
        effective_mode = "split_by_tool"

    force_dot = not is_simple_controller(machine)
    tap_style = rigid_tap_style(machine)
    has_face_mill = any(op.op_type == "face_mill" for op in valid_ops)
    cycle_r_plane = round(
        max(3.0, (float(part.stock_top_allowance or 0.0) + 2.0) if not has_face_mill else 3.0),
        2,
    )

    max_safe_z = max(o.safe_z for o in valid_ops)
    outputs: list[GCodeFileOutput] = []

    if include_dry_run_trace:
        outputs.append(
            _build_dry_run_trace_file(part, machine, material, max_safe_z, work_rotation_deg, use_line_numbers)
        )

    tool_groups: OrderedDict[int, list[OperationPlan]] = OrderedDict()
    for op in valid_ops:
        tool_groups.setdefault(op.tool_number, []).append(op)

    if effective_mode == "split_by_tool":
        for file_idx, (t_num, ops_in_group) in enumerate(tool_groups.items(), start=1):
            prog_no = f"O{1000 + file_idx}"
            t_name = ops_in_group[0].tool_name.replace("(", "[").replace(")", "]")
            t_name_ascii = _ascii_label(t_name, fallback=f"T{t_num:02d}")
            d_str = f"D{ops_in_group[0].tool_diameter:g}"
            summary = " + ".join(op.op_label for op in ops_in_group)
            title = f"STEP {file_idx:02d} T{t_num:02d} {d_str} MANUAL SETUP"

            lines = _build_header(
                prog_no, title, machine, material, part, max_safe_z,
                work_rotation_deg, use_hsm_smoothing, post_config=cfg,
            )
            lines.extend(_custom_gc_lines("header"))
            group_segs = [s for op in ops_in_group for s in seg_by_op.get(op.id, [])]
            g_min_z = min((min(s.z1, s.z2) for s in group_segs), default=0.0)
            req_stickout = round(abs(min(0.0, g_min_z)) + 4.0, 1)
            lines.append(f"( MANUAL SETUP: LOAD T{t_num:02d} {t_name_ascii} AND SET WORK Z0 ON TOP FACE )")
            lines.append(
                f"( Z_EXTREMES: MIN_Z={_fmt(g_min_z, force_dot, cfg.coord_decimals)} | MAX_Z={_fmt(max_safe_z, force_dot, cfg.coord_decimals)} | MIN_STICKOUT>={req_stickout:g}MM )"
            )
            if cfg.include_summary_header and group_segs:
                gx_min = min(min(s.x1, s.x2) for s in group_segs)
                gx_max = max(max(s.x1, s.x2) for s in group_segs)
                gy_min = min(min(s.y1, s.y2) for s in group_segs)
                gy_max = max(max(s.y1, s.y2) for s in group_segs)
                est_min = round(sum(o.estimated_seconds for o in ops_in_group) / 60.0, 2)
                lines.append(
                    f"( BOUNDS X[{_fmt(gx_min, force_dot)}..{_fmt(gx_max, force_dot)}] Y[{_fmt(gy_min, force_dot)}..{_fmt(gy_max, force_dot)}] EST={est_min:g}MIN )"
                )
            first_op = ops_in_group[0]
            active_rpm: int | None = None
            active_dir: str | None = None
            active_cool = first_op.coolant_mode
            if not (first_op.op_type == "rigid_tap" and tap_style == "m29_g84"):
                active_rpm = first_op.rpm
                active_dir = first_op.spindle_direction
                lines.append(f"S{active_rpm} {active_dir}")
                if is_simple_controller(machine):
                    lines.append("G04 P3.0 ( WAIT SPINDLE UP TO SPEED )")
            lines.extend(_emit_coolant_on(active_cool, machine))

            for op in ops_in_group:
                is_m29_tap = op.op_type == "rigid_tap" and tap_style == "m29_g84"
                if not is_m29_tap and (op.rpm != active_rpm or op.spindle_direction != active_dir):
                    if active_dir is not None and op.spindle_direction != active_dir:
                        lines.append("M05 ( STOP BEFORE SPINDLE DIRECTION REVERSAL )")
                    lines.append(f"S{op.rpm} {op.spindle_direction}")
                    active_rpm = op.rpm
                    active_dir = op.spindle_direction
                if op.coolant_mode != active_cool:
                    if active_cool != "dry_air":
                        lines.append("M09")
                    lines.extend(_emit_coolant_on(op.coolant_mode, machine))
                    active_cool = op.coolant_mode
                lines.extend(_emit_op_body(op, seg_by_op.get(op.id, []), machine, r_plane=cycle_r_plane, post_config=cfg))
                if is_m29_tap:
                    active_rpm = None
                    active_dir = None

            lines.extend(_custom_gc_lines("footer"))
            lines.extend(_build_footer(machine, max_safe_z, work_rotation_deg, use_hsm_smoothing, post_config=cfg))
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
        lines = _build_header(
            prog_no, f"{part.name} ALL OPS {effective_mode.upper()}", machine, material, part,
            max_safe_z, work_rotation_deg, use_hsm_smoothing, post_config=cfg,
        )
        if cfg.include_summary_header and eff_segments:
            gx_min = min(min(s.x1, s.x2) for s in eff_segments)
            gx_max = max(max(s.x1, s.x2) for s in eff_segments)
            gy_min = min(min(s.y1, s.y2) for s in eff_segments)
            gy_max = max(max(s.y1, s.y2) for s in eff_segments)
            gz_min = min(min(s.z1, s.z2) for s in eff_segments)
            est_min = round(sum(o.estimated_seconds for o in valid_ops) / 60.0, 2)
            lines.append(
                f"( SUMMARY: TOOLS={len(tool_groups)} | X[{_fmt(gx_min, force_dot)}..{_fmt(gx_max, force_dot)}] Y[{_fmt(gy_min, force_dot)}..{_fmt(gy_max, force_dot)}] ZMIN={_fmt(gz_min, force_dot)} | EST={est_min:g}MIN )"
            )
        lines.extend(_custom_gc_lines("header"))

        tool_order_list = list(tool_groups.keys())
        current_tool: int | None = None
        active_rpm = None
        active_dir = None
        active_cool = None
        for op_idx, op in enumerate(valid_ops):
            is_m29_tap = op.op_type == "rigid_tap" and tap_style == "m29_g84"
            if current_tool != op.tool_number:
                if current_tool is not None:
                    if not is_simple_controller(machine):
                        lines.append("G40")
                        lines.append("M09")
                    elif active_cool and active_cool != "dry_air":
                        lines.append("M09")
                    lines.append("M05")
                    if is_simple_controller(machine):
                        lines.append(f"G00 Z{_fmt(max_safe_z, False, cfg.coord_decimals)}")
                        lines.append("G00 X0 Y0")
                    else:
                        lines.extend(_retract_z_lines(cfg))
                        if cfg.emit_m01_optional_stop:
                            lines.append("M01")

                t_lbl = _ascii_label(op.tool_name, fallback=f"T{op.tool_number:02d}")
                if effective_mode == "atc":
                    lines.append(f"( --- SAFE RESTART BLOCK: T{op.tool_number:02d} {t_lbl} --- )")
                    lines.append("G17 G21 G40 G49 G80 G90 G94 G54")
                    lines.append(f"T{op.tool_number:02d} M06 ( AUTO TOOL CHANGE: {t_lbl} )")
                    if cfg.pre_stage_next_tool:
                        cur_t_idx = tool_order_list.index(op.tool_number)
                        if cur_t_idx + 1 < len(tool_order_list):
                            lines.append(f"T{tool_order_list[cur_t_idx + 1]:02d} ( PRE-STAGE NEXT TOOL )")
                    if not is_m29_tap:
                        lines.append(f"S{op.rpm} {op.spindle_direction}")
                        active_rpm = op.rpm
                        active_dir = op.spindle_direction
                    else:
                        active_rpm = None
                        active_dir = None
                    op_segs = seg_by_op.get(op.id, [])
                    if cfg.xy_before_g43 and op_segs:
                        lines.append(f"G00 X{_fmt(op_segs[0].x1, True, cfg.coord_decimals)} Y{_fmt(op_segs[0].y1, True, cfg.coord_decimals)}")
                    lines.append(f"G00 G43 H{op.tool_number:02d} Z{_fmt(op.safe_z, True, cfg.coord_decimals)}")
                else:
                    lines.append(f"( MANUAL TOOL CHANGE PAUSE: LOAD T{op.tool_number:02d} {t_lbl} AND CHECK Z0 )")
                    lines.append("M00")
                    if not is_simple_controller(machine):
                        lines.append("G17 G21 G40 G49 G80 G90 G94 G54 ( SAFE MODAL RESTART )")
                    if not is_m29_tap:
                        lines.append(f"S{op.rpm} {op.spindle_direction}")
                        if is_simple_controller(machine):
                            lines.append("G04 P3.0")
                        active_rpm = op.rpm
                        active_dir = op.spindle_direction
                    else:
                        active_rpm = None
                        active_dir = None
                lines.extend(_emit_coolant_on(op.coolant_mode, machine))
                current_tool = op.tool_number
                active_cool = op.coolant_mode
            else:
                if not is_m29_tap and (op.rpm != active_rpm or op.spindle_direction != active_dir):
                    if active_dir is not None and op.spindle_direction != active_dir:
                        lines.append("M05 ( STOP BEFORE SPINDLE DIRECTION REVERSAL )")
                    lines.append(f"S{op.rpm} {op.spindle_direction}")
                    active_rpm = op.rpm
                    active_dir = op.spindle_direction
                if op.coolant_mode != active_cool:
                    if active_cool and active_cool != "dry_air":
                        lines.append("M09")
                    lines.extend(_emit_coolant_on(op.coolant_mode, machine))
                    active_cool = op.coolant_mode

            lines.extend(_emit_op_body(op, seg_by_op.get(op.id, []), machine, r_plane=cycle_r_plane, post_config=cfg))
            if is_m29_tap:
                active_rpm = None
                active_dir = None

        lines.extend(_custom_gc_lines("footer"))
        lines.extend(_build_footer(machine, max_safe_z, work_rotation_deg, use_hsm_smoothing, post_config=cfg))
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
        # 一夹多件采用“按刀优先遍历所有 WCS + 内置无 G54/以 M99 结尾的子程序 O9801..O98xx”，
        # 彻底杜绝子程序内部 G54 覆盖 G55~G59、M30 提前停机及分刀模式漏刀问题！
        multi_lines = _build_header(
            "O9800",
            f"MULTI-WCS BATCH {' '.join(valid_wcs)}",
            machine,
            material,
            part,
            max_safe_z,
            work_rotation_deg,
            use_hsm_smoothing,
            include_wcs=False,
        )
        sub_blocks: list[list[str]] = []
        for idx_t, (t_num, ops_in_group) in enumerate(tool_groups.items(), start=1):
            sub_p = 9800 + idx_t
            first_op = ops_in_group[0]
            t_lbl = _ascii_label(first_op.tool_name, fallback=f"T{t_num:02d}")
            first_is_m29 = first_op.op_type == "rigid_tap" and tap_style == "m29_g84"

            if effective_mode == "atc":
                multi_lines.append(f"( === TOOL {idx_t}/{len(tool_groups)}: T{t_num:02d} {t_lbl} ACROSS {' '.join(valid_wcs)} === )")
                multi_lines.append("G17 G21 G40 G49 G80 G90 G94")
                multi_lines.append(f"T{t_num:02d} M06 ( AUTO TOOL CHANGE: {t_lbl} )")
                if not first_is_m29:
                    multi_lines.append(f"S{first_op.rpm} {first_op.spindle_direction}")
                multi_lines.append(f"G00 G43 H{t_num:02d} Z{_fmt(max_safe_z, True)}")
            else:
                if idx_t > 1:
                    multi_lines.append("M09")
                    multi_lines.append("M05")
                    multi_lines.append("G91 G28 Z0.")
                    multi_lines.append("G90")
                    multi_lines.append(f"( MANUAL TOOL CHANGE: LOAD T{t_num:02d} {t_lbl} AND VERIFY Z0 )")
                    multi_lines.append("M00")
                    multi_lines.append("G17 G21 G40 G49 G80 G90 G94")
                else:
                    multi_lines.append(f"( MANUAL SETUP: LOAD T{t_num:02d} {t_lbl} FOR {' '.join(valid_wcs)} )")
                if not first_is_m29:
                    multi_lines.append(f"S{first_op.rpm} {first_op.spindle_direction}")
            multi_lines.extend(_emit_coolant_on(first_op.coolant_mode, machine))

            for idx_w, wcs_code in enumerate(valid_wcs, start=1):
                multi_lines.append(f"( WORKPIECE {idx_w}/{len(valid_wcs)} : {wcs_code} )")
                multi_lines.append(f"{wcs_code}")
                multi_lines.append(f"M98 P{sub_p} ( CALL SUB O{sub_p} T{t_num:02d} )")

            multi_lines.append("G40")
            multi_lines.append("M09")
            multi_lines.append("M05")
            multi_lines.append("G91 G28 Z0.")
            multi_lines.append("G90")

            # 构建对应子程序 O9801..O98xx（不含 G54..G59，以 M99 返回主程序）
            sub_lines = [
                f"O{sub_p} ( SUBPROGRAM T{t_num:02d} {t_lbl} - WCS INHERITED FROM CALLER )",
                f"G00 Z{_fmt(max_safe_z, True)}",
            ]
            sub_rpm: int | None = None
            sub_dir: str | None = None
            sub_cool = first_op.coolant_mode
            if not first_is_m29:
                sub_rpm = first_op.rpm
                sub_dir = first_op.spindle_direction
                sub_lines.append(f"S{sub_rpm} {sub_dir}")
            for op in ops_in_group:
                is_m29 = op.op_type == "rigid_tap" and tap_style == "m29_g84"
                if not is_m29 and (op.rpm != sub_rpm or op.spindle_direction != sub_dir):
                    if sub_dir is not None and op.spindle_direction != sub_dir:
                        sub_lines.append("M05 ( STOP BEFORE SPINDLE DIRECTION REVERSAL )")
                    sub_lines.append(f"S{op.rpm} {op.spindle_direction}")
                    sub_rpm = op.rpm
                    sub_dir = op.spindle_direction
                if op.coolant_mode != sub_cool:
                    if sub_cool != "dry_air":
                        sub_lines.append("M09")
                    sub_lines.extend(_emit_coolant_on(op.coolant_mode, machine))
                    sub_cool = op.coolant_mode
                sub_lines.extend(_emit_op_body(op, seg_by_op.get(op.id, []), machine, r_plane=cycle_r_plane))
                if is_m29:
                    sub_rpm = None
                    sub_dir = None
            sub_lines.append("G40")
            sub_lines.append(f"G00 Z{_fmt(max_safe_z, True)}")
            sub_lines.append("M99")
            sub_blocks.append(sub_lines)

        footer_lines = _build_footer(machine, max_safe_z, work_rotation_deg, use_hsm_smoothing)
        # 把末尾 "%" 留到全部子程序之后，使 O9800 与 O9801..O98xx 构成单卷合规工业程序
        has_end_pct = bool(footer_lines and footer_lines[-1].strip() == "%")
        if has_end_pct:
            footer_lines = footer_lines[:-1]
        multi_lines.extend(footer_lines)
        for sb in sub_blocks:
            multi_lines.append("")
            multi_lines.extend(sb)
        if has_end_pct:
            multi_lines.append("%")

        multi_lines = _apply_line_numbers(multi_lines, use_line_numbers)
        outputs.append(
            GCodeFileOutput(
                filename=f"98_MULTI_WCS_{safe_ctrl}_{len(valid_wcs)}PCS.nc",
                program_number="O9800",
                tool_number=0,
                tool_name=f"一夹多件批量程序（{' / '.join(valid_wcs)} · 含 M99 子程序）",
                operations_summary=f"按刀优先遍历 {'、'.join(valid_wcs)} 共 {len(valid_wcs)} 个工件，内置 {len(sub_blocks)} 个 M99 子程序（无 G54 覆盖）",
                line_count=len(multi_lines),
                estimated_seconds=round(sum(o.estimated_seconds for o in valid_ops) * len(valid_wcs), 1),
                content="\n".join(multi_lines) + "\n",
            )
        )

    if machine.controller == "siemens_840d":
        outputs = [o.model_copy(update={"content": _to_siemens_comments(o.content)}) for o in outputs]

    # 统一确保所有导出 .nc 文件均为纯 7-bit ASCII（防止 RS232 / CF 卡 / 老款控制器中文乱码或拒收）
    def _finalize_content(raw: str) -> str:
        s = _sanitize_gcode_ascii(raw)
        if cfg.line_ending == "crlf":
            s = s.replace("\r\n", "\n").replace("\n", "\r\n")
        return s

    outputs = [o.model_copy(update={"content": _finalize_content(o.content)}) for o in outputs]

    return outputs
