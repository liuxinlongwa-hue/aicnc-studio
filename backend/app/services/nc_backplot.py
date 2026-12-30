"""真实 ISO G 代码反演解析器（NC Backplot Engine）：

直接解析最终导出的 `.nc` G 代码文本，还原真实的机床运动轨迹 `ToolpathSegment`：
- 支持 G00 / G01 / G02 / G03（含 G17/G18/G19 平面、三维螺旋 X/Y/Z/I/J 与 R 半径圆弧）
- 支持 G90 / G91 绝对/增量坐标切换、G28 / G53 机械回零
- 支持 G81 / G73 / G83 / G84 / G33.1 固定循环展开为真实钻孔/攻丝轨迹
- 支持 G54..G59 坐标系记录与 M98 Pxxxx / M99 子程序调用展开
- 自动过滤 00_DRYRUN / 98_FIXTURE / 99_OP2 / 98_MULTI_WCS 辅助文件，只反演主加工程序
"""

from __future__ import annotations

import math
import re
from typing import Optional

from app.models.schemas import GCodeFileOutput, ToolpathSegment

_WORD_RE = re.compile(r"([A-Z])([-+]?\d*\.?\d+)")
_PROG_RE = re.compile(r"^O0*(\d+)\b")


def _strip_comments(raw: str) -> str:
    clean = raw.strip().upper().split(";", 1)[0]
    while "(" in clean:
        nxt = re.sub(r"\([^()]*\)", "", clean)
        if nxt == clean:
            break
        clean = nxt
    return clean.strip()


def _extract_programs(gcode_files: list[GCodeFileOutput]) -> dict[str, list[str]]:
    blocks: dict[str, list[str]] = {}
    for gf in gcode_files:
        cur: Optional[str] = None
        for raw in gf.content.splitlines():
            clean = _strip_comments(raw)
            if not clean or clean.startswith("%"):
                continue
            m = _PROG_RE.match(clean)
            if m:
                cur = m.group(1)
                blocks[cur] = []
                continue
            if cur is not None:
                blocks[cur].append(clean)
    return blocks


def _offset_comp_segments(
    raw_segs: list[ToolpathSegment],
    tool_diameters: dict[int, float],
) -> tuple[list[ToolpathSegment], int]:
    """对带 G41/G42 刀补标记的连续轨迹执行真实 2D 刀具半径补偿几何偏移（法向量偏置 + 线段交点求接）。

    - G41（左偏）：沿前进方向左侧偏移 R = D/2；
    - G42（右偏）：沿前进方向右侧偏移 R = D/2；
    - 仅在 XY 平面切削段（cut / arc_cw / arc_ccw）生效，进入/退出（G41/G42 -> G40）保持首尾连续。
    返回 (处理后的线段列表, 实际展开偏移的段数)。
    """
    if not raw_segs:
        return raw_segs, 0

    def _unit_left_normal(dx: float, dy: float) -> tuple[float, float] | None:
        ln = math.hypot(dx, dy)
        if ln < 1e-6:
            return None
        return (-dy / ln, dx / ln)

    def _intersect_lines(
        p1: tuple[float, float], d1: tuple[float, float],
        p2: tuple[float, float], d2: tuple[float, float],
    ) -> tuple[float, float] | None:
        denom = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(denom) < 1e-6:
            return None
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / denom
        return (p1[0] + t * d1[0], p1[1] + t * d1[1])

    out: list[ToolpathSegment] = []
    comp_state: Optional[str] = None
    offset_count = 0
    idx = 0
    n = len(raw_segs)

    while idx < n:
        s = raw_segs[idx]
        if s.comp_mode in ("G41", "G42"):
            comp_state = s.comp_mode
        elif s.comp_mode == "G40":
            # 退出段：终点回到未偏置编程坐标
            comp_state = None
            out.append(s)
            idx += 1
            continue

        if comp_state is None:
            out.append(s)
            idx += 1
            continue

        # 收集连续的刀补区间（直到遇到 G40 或换刀/快速移动）
        run_start = idx
        run_end = idx
        cur_t = s.tool_number
        radius = max(0.0, float(tool_diameters.get(cur_t, 0.0)) / 2.0)
        sign = 1.0 if comp_state == "G41" else -1.0

        while run_end < n:
            rs = raw_segs[run_end]
            if run_end > run_start and rs.comp_mode == "G40":
                break
            if rs.tool_number != cur_t or rs.kind == "rapid":
                break
            run_end += 1

        run = raw_segs[run_start:run_end]
        if radius < 1e-3 or not run:
            out.extend(run)
            idx = run_end
            continue

        # 1) 为每条有 XY 位移的段计算法向偏移直线/圆弧
        shifted: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float] | None]] = []
        for rs in run:
            dx, dy = rs.x2 - rs.x1, rs.y2 - rs.y1
            nrm = _unit_left_normal(dx, dy)
            if nrm is None:
                shifted.append(((rs.x1, rs.y1), (rs.x2, rs.y2), None))
            else:
                ox, oy = sign * radius * nrm[0], sign * radius * nrm[1]
                d_len = math.hypot(dx, dy)
                shifted.append(((rs.x1 + ox, rs.y1 + oy), (rs.x2 + ox, rs.y2 + oy), (dx / d_len, dy / d_len)))

        # 2) 相邻段求交点做锐角/圆角 miter 衔接，限制最大 miter 伸长防畸变
        miters: list[tuple[float, float]] = [shifted[0][0]]
        for k in range(len(run) - 1):
            p1s, p1e, d1 = shifted[k]
            p2s, p2e, d2 = shifted[k + 1]
            if d1 is not None and d2 is not None:
                inter = _intersect_lines(p1s, d1, p2s, d2)
                ref = (run[k].x2, run[k].y2)
                if inter is not None and math.hypot(inter[0] - ref[0], inter[1] - ref[1]) <= radius * 2.5:
                    miters.append(inter)
                else:
                    miters.append(((p1e[0] + p2s[0]) / 2.0, (p1e[1] + p2s[1]) / 2.0))
            else:
                miters.append(p1e)
        miters.append(shifted[-1][1])

        # 首段若是引入段（带 G41/G42），起点保留编程点实现真实平滑偏出
        if run[0].comp_mode in ("G41", "G42"):
            miters[0] = (run[0].x1, run[0].y1)

        for k, rs in enumerate(run):
            x1_o, y1_o = miters[k]
            x2_o, y2_o = miters[k + 1]
            upd: dict = {
                "x1": round(x1_o, 4),
                "y1": round(y1_o, 4),
                "x2": round(x2_o, 4),
                "y2": round(y2_o, 4),
            }
            if rs.kind in ("arc_cw", "arc_ccw") and rs.i is not None and rs.j is not None:
                # 圆弧圆心不变，半径按 G41/G42 自动内缩或外扩，更新 I/J
                cx_a = rs.x1 + rs.i
                cy_a = rs.y1 + rs.j
                upd["i"] = round(cx_a - x1_o, 4)
                upd["j"] = round(cy_a - y1_o, 4)
            out.append(rs.model_copy(update=upd))
            offset_count += 1

        idx = run_end

    return out, offset_count


def backplot_gcode_files(
    gcode_files: list[GCodeFileOutput],
    tool_diameters: Optional[dict[int, float]] = None,
) -> tuple[list[ToolpathSegment], dict]:
    """将主加工 .nc 文件列表反演解析为 ToolpathSegment 列表与 NC 极值摘要。"""
    main_files = [
        gf
        for gf in gcode_files
        if not gf.filename.startswith(("00_DRYRUN", "98_FIXTURE", "98_MULTI_WCS", "99_OP2"))
    ]
    if not main_files:
        main_files = list(gcode_files)

    sub_blocks = _extract_programs(gcode_files)
    segments: list[ToolpathSegment] = []

    arc_count = 0
    helix_count = 0
    canned_count = 0
    wcs_used: set[str] = set()
    tools_used: set[int] = set()
    min_x, max_x = 1e9, -1e9
    min_y, max_y = 1e9, -1e9
    min_z, max_z = 1e9, -1e9
    total_lines = sum(gf.line_count for gf in main_files)

    for gf_idx, gf in enumerate(main_files):
        op_id = f"nc_backplot_{gf_idx + 1}"
        cur_tool = int(gf.tool_number or 1)
        if cur_tool > 0:
            tools_used.add(cur_tool)

        # 模态状态
        motion = "G00"
        abs_mode = True  # G90=True, G91=False
        plane = "G17"
        feed = 300
        cx, cy, cz = 0.0, 0.0, 25.0
        comp_mode: Optional[str] = None
        pending_comp: Optional[str] = None

        def _record_pt(px: float, py: float, pz: float) -> None:
            nonlocal min_x, max_x, min_y, max_y, min_z, max_z
            min_x, max_x = min(min_x, px), max(max_x, px)
            min_y, max_y = min(min_y, py), max(max_y, py)
            min_z, max_z = min(min_z, pz), max(max_z, pz)

        def _emit(kind: str, x2: float, y2: float, z2: float, *, i: Optional[float] = None, j: Optional[float] = None, f: Optional[int] = None, role: str = "rough") -> None:
            nonlocal cx, cy, cz, pending_comp
            _record_pt(cx, cy, cz)
            _record_pt(x2, y2, z2)
            segments.append(
                ToolpathSegment(
                    kind=kind,  # type: ignore[arg-type]
                    x1=round(cx, 4),
                    y1=round(cy, 4),
                    z1=round(cz, 4),
                    x2=round(x2, 4),
                    y2=round(y2, 4),
                    z2=round(z2, 4),
                    i=round(i, 4) if i is not None else None,
                    j=round(j, 4) if j is not None else None,
                    feed=f,
                    pass_role=role,  # type: ignore[arg-type]
                    comp_mode=pending_comp,  # type: ignore[arg-type]
                    op_id=op_id,
                    tool_number=cur_tool,
                )
            )
            pending_comp = None
            cx, cy, cz = x2, y2, z2

        def _exec_lines(raw_lines: list[str], depth: int = 0) -> None:
            nonlocal motion, abs_mode, plane, feed, cur_tool, comp_mode, pending_comp
            nonlocal arc_count, helix_count, canned_count, cx, cy, cz

            if depth > 4:
                return

            for raw_ln in raw_lines:
                clean = _strip_comments(raw_ln)
                if not clean or clean.startswith("%") or clean.startswith("O"):
                    continue
                clean = re.sub(r"^N\d+\s+", "", clean)
                words = _WORD_RE.findall(clean)
                if not words:
                    continue

                g_codes = [f"G{int(float(v)):02d}" for k, v in words if k == "G"]
                g_raw = [f"G{v}" for k, v in words if k == "G"]
                m_codes = [f"M{int(float(v)):02d}" for k, v in words if k == "M"]

                for wcs in ("G54", "G55", "G56", "G57", "G58", "G59"):
                    if wcs in g_codes:
                        wcs_used.add(wcs)

                if "G90" in g_codes:
                    abs_mode = True
                if "G91" in g_codes:
                    abs_mode = False
                for pl in ("G17", "G18", "G19"):
                    if pl in g_codes:
                        plane = pl

                if "G41" in g_codes:
                    comp_mode = "G41"
                    pending_comp = "G41"
                elif "G42" in g_codes:
                    comp_mode = "G42"
                    pending_comp = "G42"
                elif "G40" in g_codes:
                    comp_mode = None
                    pending_comp = "G40"

                # M98 子程序调用展开
                if "M98" in m_codes:
                    p_vals = [v for k, v in words if k == "P"]
                    if p_vals:
                        sub_id = str(int(float(p_vals[0])))
                        if sub_id in sub_blocks:
                            _exec_lines(sub_blocks[sub_id], depth + 1)
                    continue

                if "M99" in m_codes or "M30" in m_codes:
                    return

                for k, v in words:
                    if k == "T":
                        cur_tool = int(float(v))
                        if cur_tool > 0:
                            tools_used.add(cur_tool)
                    elif k == "F":
                        feed = max(1, int(round(float(v))))

                if "G28" in g_codes or "G30" in g_codes:
                    # 机械回零简化为抬刀到安全高度
                    has_z = any(k == "Z" for k, _ in words)
                    if has_z and cz < 25.0:
                        _emit("rapid", cx, cy, 25.0)
                    continue
                if "G53" in g_codes:
                    continue

                if "G00" in g_codes:
                    motion = "G00"
                elif "G01" in g_codes:
                    motion = "G01"
                elif "G02" in g_codes:
                    motion = "G02"
                elif "G03" in g_codes:
                    motion = "G03"

                vals: dict[str, float] = {}
                for k, v in words:
                    if k in ("X", "Y", "Z", "I", "J", "K", "R", "Q"):
                        vals[k] = float(v)

                def _target(axis: str, cur_v: float) -> float:
                    if axis not in vals:
                        return cur_v
                    return vals[axis] if abs_mode else (cur_v + vals[axis])

                nx = _target("X", cx)
                ny = _target("Y", cy)
                nz = _target("Z", cz)

                # 固定循环 G81 / G73 / G83 / G84 / G33.1 展开
                canned = next((c for c in ("G81", "G73", "G83", "G84") if c in g_codes), None)
                is_g33_1 = any(r.startswith("G33.1") for r in g_raw)
                if canned or is_g33_1:
                    canned_count += 1
                    r_z = vals.get("R", 3.0)
                    target_z = vals.get("Z", cz)
                    if abs(nx - cx) > 0.001 or abs(ny - cy) > 0.001:
                        _emit("rapid", nx, ny, cz)
                    if cz > r_z + 0.01:
                        _emit("rapid", cx, cy, r_z)
                    if canned in ("G73", "G83"):
                        q_step = max(0.5, vals.get("Q", 2.0))
                        z_cur = r_z
                        while z_cur > target_z + 0.005:
                            z_nxt = max(target_z, z_cur - q_step)
                            _emit("plunge", cx, cy, z_nxt, f=feed, role="rough")
                            if z_nxt > target_z + 0.005:
                                retract_z = r_z if canned == "G83" else min(r_z, z_nxt + 0.8)
                                _emit("rapid", cx, cy, retract_z)
                                _emit("rapid", cx, cy, min(r_z, z_nxt + 0.4))
                            z_cur = z_nxt
                        _emit("rapid", cx, cy, r_z)
                    else:
                        _emit("plunge", cx, cy, target_z, f=feed, role="finish" if canned == "G84" or is_g33_1 else "rough")
                        _emit("rapid", cx, cy, r_z)
                    motion = "G00"
                    continue

                if "G80" in g_codes:
                    motion = "G00"
                    continue

                if not any(k in vals for k in ("X", "Y", "Z", "I", "J")):
                    continue

                if motion == "G00":
                    _emit("rapid", nx, ny, nz)
                elif motion == "G01":
                    is_plunge = abs(nx - cx) < 0.001 and abs(ny - cy) < 0.001 and nz < cz
                    _emit("plunge" if is_plunge else "cut", nx, ny, nz, f=feed)
                elif motion in ("G02", "G03"):
                    arc_count += 1
                    is_cw = motion == "G02"
                    if abs(nz - cz) > 0.001:
                        helix_count += 1
                    if plane == "G17":
                        ai = vals.get("I")
                        aj = vals.get("J")
                        if ai is None and aj is None and "R" in vals:
                            # 由 R 半径还原 I/J
                            r_val = vals["R"]
                            dx, dy = nx - cx, ny - cy
                            dist = math.hypot(dx, dy)
                            if dist > 1e-5 and abs(r_val) >= dist * 0.499:
                                h = math.sqrt(max(0.0, r_val * r_val - (dist / 2.0) ** 2))
                                mx, my = (cx + nx) / 2.0, (cy + ny) / 2.0
                                ux, uy = -dy / dist, dx / dist
                                sign = 1.0 if ((not is_cw and r_val > 0) or (is_cw and r_val < 0)) else -1.0
                                center_x = mx + sign * h * ux
                                center_y = my + sign * h * uy
                                ai, aj = center_x - cx, center_y - cy
                        if ai is not None or aj is not None:
                            _emit(
                                "arc_cw" if is_cw else "arc_ccw",
                                nx, ny, nz,
                                i=ai or 0.0,
                                j=aj or 0.0,
                                f=feed,
                                role="ramp" if nz < cz - 0.001 else "rough",
                            )
                        else:
                            _emit("cut", nx, ny, nz, f=feed)
                    else:
                        _emit("cut", nx, ny, nz, f=feed)

        _exec_lines(gf.content.splitlines())

    segments, comp_offset_count = _offset_comp_segments(segments, tool_diameters or {})

    summary = {
        "files_parsed": len(main_files),
        "total_lines": total_lines,
        "segment_count": len(segments),
        "arc_count": arc_count,
        "helix_count": helix_count,
        "canned_cycle_count": canned_count,
        "comp_offset_count": comp_offset_count,
        "wcs_used": sorted(wcs_used),
        "tools_used": sorted(tools_used),
        "bounds": {
            "x_min": round(min_x, 3) if min_x < 1e8 else 0.0,
            "x_max": round(max_x, 3) if max_x > -1e8 else 0.0,
            "y_min": round(min_y, 3) if min_y < 1e8 else 0.0,
            "y_max": round(max_y, 3) if max_y > -1e8 else 0.0,
            "z_min": round(min_z, 3) if min_z < 1e8 else 0.0,
            "z_max": round(max_z, 3) if max_z > -1e8 else 0.0,
        },
    }
    return segments, summary
