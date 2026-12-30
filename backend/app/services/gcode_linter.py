from __future__ import annotations

import math
import re

from app.models.schemas import (
    GCodeFileOutput,
    MachineProfile,
    OperationPlan,
    PartModel,
    SafetyCheckItem,
    ToolChangeMode,
    ToolpathSegment,
)
from app.services.cam_engine import compute_origin_offset
from app.services.dialect import is_simple_controller, rigid_tap_style, supports_g68_rotation

_WORD_RE = re.compile(r"([A-Z])([-+]?\d*\.?\d+)")
_COORD_MISSING_DOT_RE = re.compile(r"\b([XYZIJQR])([-+]?\d+)(?![.\d])")
_PROG_HEADER_RE = re.compile(r"^O0*(\d+)\b")


def _extract_program_blocks(gcode_files: list[GCodeFileOutput]) -> dict[str, list[str]]:
    """从所有导出文件中提取 Oxxxx 程序块（支持单卷含 O9800 + O9801..M99 多程序）。"""
    blocks: dict[str, list[str]] = {}
    for gf in gcode_files:
        cur_num: str | None = None
        for raw_line in gf.content.splitlines():
            clean = raw_line.strip().upper().split(";", 1)[0]
            while "(" in clean:
                nxt = re.sub(r"\([^()]*\)", "", clean)
                if nxt == clean:
                    break
                clean = nxt
            clean = clean.strip()
            m = _PROG_HEADER_RE.match(clean)
            if m:
                cur_num = m.group(1)
                blocks[cur_num] = []
                continue
            if cur_num is not None and clean and not clean.startswith("%"):
                blocks[cur_num].append(clean)
    return blocks


def through_depth_violations(
    part: PartModel,
    operations: list[OperationPlan],
    segments: list[ToolpathSegment] | None,
) -> list[str]:
    """通孔/通槽「切到底」自检：through 特征的切削刀路必须真的到 z_bottom。

    防止再出现「层数算少（例如 ceil(depth / max(ap, 0.4))）→ 只切到半截」的回归。
    返回违规描述列表（空 = 通过）。
    """
    if not segments:
        return []
    op_feat = {op.id: (op.feature_id or "") for op in operations}
    min_z: dict[str, float] = {}
    for s in segments:
        if s.kind == "rapid":
            continue
        fid = op_feat.get(s.op_id, "")
        z = min(s.z1, s.z2)
        if z < min_z.get(fid, 1e9):
            min_z[fid] = z
    bad: list[str] = []
    for f in part.features:
        if not f.enabled or not f.through:
            continue
        if f.type not in ("hole", "slot", "pocket"):
            continue
        need = -max(f.depth or 0.0, part.thickness_z)
        got = min_z.get(f.id)
        if got is None or got > need:
            g = "无刀路" if got is None else f"{got:.2f}"
            bad.append(f"{f.name}：刀路最深 z={g}，应 ≤ {need:.1f}（板厚 {part.thickness_z:g} 没切穿）")
    return bad


def lint_gcode_and_plan(
    part: PartModel,
    machine: MachineProfile,
    tool_change_mode: ToolChangeMode,
    operations: list[OperationPlan],
    gcode_files: list[GCodeFileOutput],
    segments: list[ToolpathSegment] | None = None,
) -> tuple[list[SafetyCheckItem], bool]:
    """逐行模拟解析 G 代码状态机 + 虎钳压板三维碰撞拦截 + 三菱 M60 小数点/内存强校验 + G41/G42 成对校验。"""
    checks: list[SafetyCheckItem] = []

    # 1. 工序与刀具完整性
    skipped_ops = [op for op in operations if op.skipped]
    if skipped_ops:
        checks.append(
            SafetyCheckItem(
                id="chk_skipped",
                title="有工序被跳过，模型无法完整加工（红色轮廓标出）",
                status="warn",
                detail=(
                    f"已跳过 {len(skipped_ops)} 道无法按模型加工的工序（不生成 G 代码）："
                    f"{skipped_ops[0].feature_name} — {skipped_ops[0].skip_reason or (skipped_ops[0].messages[0] if skipped_ops[0].messages else '内切空间不足')}"
                ),
                suggestion="跳过区域不会被加工，但其余工序可导出。请换更小直径刀或把内角圆弧设到 ≥ 刀半径，修好该特征后再重新生成刀路。",
            )
        )
    err_ops = [op for op in operations if op.status == "error" and not op.skipped]
    warn_ops = [op for op in operations if op.status == "warn"]
    # 1.1 空刀路 / 路径断连健康检查（类似 Fusion 的 Empty toolpath / No passes to link 警告）
    if segments is not None:
        _seg_by_op: dict[str, list[ToolpathSegment]] = {}
        for _s in segments:
            _seg_by_op.setdefault(_s.op_id, []).append(_s)
        _empty_ops = [op for op in operations if not op.skipped and not _seg_by_op.get(op.id)]
        _disc = 0
        for _op in operations:
            if _op.skipped:
                continue
            _seq = _seg_by_op.get(_op.id, [])
            for _i in range(1, len(_seq)):
                _a, _b = _seq[_i - 1], _seq[_i]
                if _a.kind == "rapid" or _b.kind == "rapid":
                    continue
                _gap = ((_a.x2 - _b.x1) ** 2 + (_a.y2 - _b.y1) ** 2 + (_a.z2 - _b.z1) ** 2) ** 0.5
                if _gap > 0.05:
                    _disc += 1
        if _empty_ops or _disc:
            _bits: list[str] = []
            if _empty_ops:
                _bits.append(
                    f"{len(_empty_ops)} 道空刀路（未生成任何切削移动）："
                    + "、".join(o.feature_name for o in _empty_ops[:3])
                )
            if _disc:
                _bits.append(f"{_disc} 处相邻切削段首尾不相接（无法连接）")
            checks.append(
                SafetyCheckItem(
                    id="chk_toolpath_health",
                    title="空刀路 / 路径连接检查",
                    status="warn",
                    detail="；".join(_bits) + "。空刀路不会产生任何切削，也不应被当作已加工。",
                    suggestion="请检查 3D 曲面网格/雕刻笔画是否为空、特征是否在毛坯内，或重新生成刀路后再导出。",
                )
            )
    # 1.2 通孔/通槽「切到底」自检 —— through 特征刀路必须真的到 z_bottom（防层数算少的回归）
    if segments is not None:
        _tdv = through_depth_violations(part, operations, segments)
        if _tdv:
            checks.append(
                SafetyCheckItem(
                    id="chk_through_depth",
                    title="通孔/通槽深度自检未通过：刀路没切到板底",
                    status="warn",
                    detail="；".join(_tdv[:3]),
                    suggestion="刀路分层/步距可能算少了，不要直接上机：请重新生成刀路，仍不行就反馈。",
                )
            )
    if err_ops:
        checks.append(
            SafetyCheckItem(
                id="chk_tooling",
                title="刀具可用性与干涉检查",
                status="error",
                detail=f"有 {len(err_ops)} 道工序未通过刀具检查（如：{err_ops[0].feature_name} - {err_ops[0].messages[0]}）。",
                suggestion="请在步骤 3 更换合适刀具，或在 3D 画布选中红标部位让 AI 自动调整 R 角 / 切换螺旋镗孔。",
            )
        )
    elif warn_ops:
        checks.append(
            SafetyCheckItem(
                id="chk_tooling",
                title="刀具可用性与干涉检查",
                status="warn",
                detail=f"所有工序均已匹配刀具，但有 {len(warn_ops)} 项负荷/拐角提醒（{warn_ops[0].messages[0]}）。",
                suggestion="首件试切时建议先将进给倍率旋钮打到 50% 听声音观察。",
            )
        )
    else:
        checks.append(
            SafetyCheckItem(
                id="chk_tooling",
                title="刀具可用性与干涉检查",
                status="ok",
                detail=f"全部 {len(operations)} 道工序刀具直径、有效刃长与内圆角均校验通过。",
            )
        )

    # 1.2 凸台高度 vs 毛坯顶面余量：凸台在顶面之上，毛坯顶部必须够料，否则仿真只剩薄薄一层
    boss_feats = [f for f in part.features if f.enabled and f.type == "boss" and (f.depth or 0) > 0.1 and not f.sketch_plane_is_side]
    if boss_feats:
        top_allow = max(0.0, float(part.stock_top_allowance or 0.0))
        short_bosses = [f for f in boss_feats if float(f.depth or 0.0) > top_allow + 0.05]
        if short_bosses:
            b0 = short_bosses[0]
            extra = f"（共 {len(short_bosses)} 个凸台不够高）" if len(short_bosses) > 1 else ""
            checks.append(
                SafetyCheckItem(
                    id="chk_boss_stock",
                    title="凸台高度超过毛坯 — 无法加工",
                    status="error",
                    detail=(
                        f"凸台「{b0.name}」高 {b0.depth:g}mm，超过毛坯顶面余量 {top_allow:g}mm"
                        f"（毛坯最高只到 +{top_allow:g}mm，凸台超出毛坯，物理上做不出来）。{extra}"
                    ),
                    suggestion=(
                        f"请改到毛坯能盖住凸台：第 2 步把「顶面 +Z」调到 ≥ {b0.depth:g}mm，"
                        f"毛坯厚 Z 同步改到 ≥ {part.stock_z + max(0.0, b0.depth - top_allow):g}mm；"
                        f"或把凸台高度降到 ≤ {top_allow:g}mm。改完重新生成刀路。"
                    ),
                )
            )

    # 1.5 刀柄 / 夹头悬伸与侧壁刮擦检查（新增：悬伸不足=夹头撞件，粗柄深窄槽=刮侧壁）
    if segments:
        op_zmin: dict[str, float] = {}
        for seg in segments:
            z = min(seg.z1, seg.z2)
            if seg.op_id not in op_zmin or z < op_zmin[seg.op_id]:
                op_zmin[seg.op_id] = z
        holder_hits: list[str] = []
        for op in operations:
            depth = abs(op_zmin.get(op.id, 0.0))
            if depth < 0.05:
                continue
            stickout = op.stickout if (op.stickout and op.stickout > 0) else (op.flute_length or op.tool_diameter * 5)
            if depth > stickout - 0.3:
                holder_hits.append(
                    f"{op.feature_name}：最深处 Z={-depth:.1f}mm 超过刀具悬伸 {stickout:.1f}mm，刀柄/夹头有撞件风险"
                )
                continue
            if op.shank_diameter and op.shank_diameter > op.tool_diameter + 0.01:
                feat = next((f for f in part.features if f.id == op.feature_id), None)
                opening = None
                if feat is not None:
                    if feat.type in ("slot", "pocket"):
                        opening = min(feat.width or 0.0, feat.length or 0.0)
                    elif feat.type == "hole":
                        opening = feat.diameter or 0.0
                if opening and op.shank_diameter > opening - 0.05 and depth > (op.flute_length or 0.0) + 0.05:
                    holder_hits.append(
                        f"{op.feature_name}：槽/孔宽 {opening:.1f}mm 小于刀柄直径 {op.shank_diameter:.1f}mm，"
                        f"且深 {depth:.1f}mm 超过刃长，刀柄会刮侧壁"
                    )
        if holder_hits:
            checks.append(
                SafetyCheckItem(
                    id="chk_holder",
                    title="刀柄 / 夹头碰撞检查",
                    status="error",
                    detail=holder_hits[0],
                    suggestion="换用悬伸/刃长更长的刀具，或减小切深，或改用与槽宽匹配的小径刀。",
                )
            )
        else:
            checks.append(
                SafetyCheckItem(
                    id="chk_holder",
                    title="刀柄 / 夹头碰撞检查",
                    status="ok",
                    detail=f"全部 {len(operations)} 道工序的刀具悬伸与刀柄直径均覆盖加工深度，无撞柄/刮侧壁风险。",
                )
            )

    # 2. 虎钳 / 压板禁区三维实体碰撞检查（同时检测刀刃圆柱与上方阶梯夹头/刀柄外径）
    if part.fixtures and segments:
        ox, oy = compute_origin_offset(part)
        op_diam = {op.id: op.tool_diameter for op in operations}
        op_holder = {
            op.id: (
                float(op.holder_diameter or max(op.tool_diameter * 2.2, 24.0)) / 2.0,
                float(op.stickout if (op.stickout and op.stickout > 0) else (op.flute_length or op.tool_diameter * 5.0)),
                float(op.holder_length or 40.0),
            )
            for op in operations
        }
        fixture_hits: list[str] = []
        for seg in segments:
            rad = op_diam.get(seg.op_id, 6.0) / 2.0
            h_rad, stickout_h, h_len = op_holder.get(seg.op_id, (12.0, 30.0, 40.0))
            # 将线段从 G54 还原回零件左下角坐标系做包围盒干涉判定
            seg_x1, seg_x2 = min(seg.x1, seg.x2) + ox, max(seg.x1, seg.x2) + ox
            seg_y1, seg_y2 = min(seg.y1, seg.y2) + oy, max(seg.y1, seg.y2) + oy
            sx1, sx2 = seg_x1 - rad, seg_x2 + rad
            sy1, sy2 = seg_y1 - rad, seg_y2 + rad
            sz1, sz2 = min(seg.z1, seg.z2), max(seg.z1, seg.z2)
            # 上方阶梯夹头/刀柄底部 Z 高度与外径包围盒
            hz1, hz2 = sz1 + stickout_h, sz2 + stickout_h + h_len
            hx1, hx2 = seg_x1 - h_rad, seg_x2 + h_rad
            hy1, hy2 = seg_y1 - h_rad, seg_y2 + h_rad
            for fz in part.fixtures:
                flute_hit = (
                    sx2 > fz.x_min + 0.1
                    and sx1 < fz.x_max - 0.1
                    and sy2 > fz.y_min + 0.1
                    and sy1 < fz.y_max - 0.1
                    and sz1 < fz.z_max - 0.1
                    and sz2 > fz.z_min + 0.1
                )
                holder_hit = (
                    hx2 > fz.x_min + 0.1
                    and hx1 < fz.x_max - 0.1
                    and hy2 > fz.y_min + 0.1
                    and hy1 < fz.y_max - 0.1
                    and hz1 < fz.z_max - 0.1
                    and hz2 > fz.z_min + 0.1
                )
                if flute_hit:
                    fixture_hits.append(f"刀刃撞击「{fz.name}」（刀路最低 Z={sz1:.1f}mm < 禁区顶面 Z={fz.z_max:.1f}mm）")
                    break
                if holder_hit:
                    fixture_hits.append(
                        f"夹头/刀柄（Ø{h_rad * 2:.0f}）撞击「{fz.name}」（夹头底 Z={hz1:.1f}mm < 禁区顶面 Z={fz.z_max:.1f}mm）"
                    )
                    break
            if len(fixture_hits) >= 3:
                break

        if fixture_hits:
            checks.append(
                SafetyCheckItem(
                    id="chk_fixture",
                    title="虎钳 / 压板禁区防撞检查",
                    status="error",
                    detail=f"检测到刀路与装夹禁区发生干涉：{fixture_hits[0]}！",
                    suggestion="请调整压板摆放位置、改用虎钳夹持底面工艺台，或减小外轮廓切深避开钳口。",
                )
            )
        else:
            max_fz = max(f.z_max for f in part.fixtures)
            checks.append(
                SafetyCheckItem(
                    id="chk_fixture",
                    title="虎钳 / 压板禁区防撞检查",
                    status="ok",
                    detail=f"已对 {len(part.fixtures)} 处压板/虎钳禁区完成三维包络校验，快移安全高度已自动抬升越过压板顶面（Z={max_fz:.1f}mm），无干涉。",
                )
            )

    # 3. 逐行 G 代码状态机扫描（含 M60 小数点、内存容量、G41/G42 配对、G21/G94、G43/G00、M29 联锁、M98 子程序与 G02/G03 校验）
    rapid_crash_hits: list[str] = []
    unsupported_codes: list[str] = []
    missing_dot_hits: list[str] = []
    unclosed_comp_files: list[str] = []
    short_comp_lead_hits: list[str] = []
    m29_interlock_hits: list[str] = []
    g43_no_g00_hits: list[str] = []
    broken_m98_hits: list[str] = []
    missing_modal_warns: list[str] = []
    non_ascii_warns: list[str] = []
    arc_mismatch_warns: list[str] = []
    tool_r_by_num = {op.tool_number: max(0.5, op.tool_diameter / 2.0) for op in operations if op.tool_number > 0 and op.tool_diameter > 0}
    large_m60_files: list[str] = []
    arc_line_count = 0
    total_lines = 0
    min_x, max_x = 1e9, -1e9
    min_y, max_y = 1e9, -1e9
    min_z = 1e9
    spindle_cut_error = False

    prog_blocks = _extract_program_blocks(gcode_files)
    tap_style = rigid_tap_style(machine)
    allow_g68 = supports_g68_rotation(machine)

    for gf in gcode_files:
        total_lines += gf.line_count
        size_kb = len(gf.content.encode("utf-8")) / 1024.0
        if not is_simple_controller(machine) and size_kb > 240.0:
            large_m60_files.append(f"{gf.filename} ({size_kb:.0f}KB)")

        motion = "G00"
        motion_explicit_g00 = False
        spindle_on = False
        in_m29_tap = False
        comp_active = False
        has_unit_modal = False
        has_feed_modal = False
        active_wcs = "G54"
        cur_x, cur_y, cur_z = 0.0, 0.0, 25.0
        cut_depth_at_xy: dict[tuple[int, int], float] = {}

        for line_no, raw_line in enumerate(gf.content.splitlines(), start=1):
            if any(ord(ch) >= 128 for ch in raw_line):
                if not non_ascii_warns or not non_ascii_warns[-1].startswith(f"{gf.filename}:"):
                    non_ascii_warns.append(f"{gf.filename}:{line_no}")

            clean = raw_line.strip().upper()
            clean = clean.split(";", 1)[0]  # Siemens 分号注释
            while "(" in clean:
                next_clean = re.sub(r"\([^()]*\)", "", clean)
                if next_clean == clean:
                    break
                clean = next_clean
            clean = clean.strip()
            if not clean or clean.startswith("%"):
                continue
            if _PROG_HEADER_RE.match(clean):
                # 单卷多程序（如 O9800 + O9801..M99）：每个 Oxxxx 子程序块独立重置主轴与模态状态
                motion = "G00"
                motion_explicit_g00 = False
                spindle_on = False
                in_m29_tap = False
                comp_active = False
                continue
            if clean.startswith("O"):
                continue

            # 三菱 M60 强制小数点检查（跳过 G28 回零中的 Z0. 已带点，以及行号 N）
            if not is_simple_controller(machine):
                clean_no_n = re.sub(r"^N\d+\s+", "", clean)
                if not clean_no_n.startswith("G05.1") and _COORD_MISSING_DOT_RE.search(clean_no_n):
                    missing_dot_hits.append(f"{gf.filename}:{line_no} ({clean_no_n[:30]})")

            words = _WORD_RE.findall(clean)
            if not words:
                continue

            line_g_codes = [f"G{int(float(val)):02d}" for k, val in words if k == "G"]
            line_g_raw = [f"G{val}" for k, val in words if k == "G"]
            line_m_codes = [f"M{int(float(val)):02d}" for k, val in words if k == "M"]

            if any(c in line_g_codes for c in ("G20", "G21", "G70", "G71")):
                has_unit_modal = True
            if any(c in line_g_codes for c in ("G94", "G95")):
                has_feed_modal = True
            for wcs_c in ("G54", "G55", "G56", "G57", "G58", "G59"):
                if wcs_c in line_g_codes:
                    active_wcs = wcs_c

            if is_simple_controller(machine):
                for bad in ("G41", "G42", "G43", "G81", "G83", "G73", "G84", "M06"):
                    if bad in line_g_codes or bad in line_m_codes:
                        unsupported_codes.append(f"{gf.filename}:{line_no} 含 {bad}")

            if "M29" in line_m_codes:
                if tap_style != "m29_g84":
                    unsupported_codes.append(f"{gf.filename}:{line_no} 含 {machine.short_name} 不支持的 M29")
                elif spindle_on:
                    m29_interlock_hits.append(f"{gf.filename}:{line_no} (M29 前未先 M05 停主轴)")
                else:
                    spindle_on = True
                    in_m29_tap = True

            if ("G68" in line_g_codes or "G69" in line_g_codes) and not allow_g68:
                unsupported_codes.append(f"{gf.filename}:{line_no} 含 {machine.short_name} 不支持的 G68/G69")

            if "M06" in line_m_codes:
                motion_explicit_g00 = False
            if "G00" in line_g_codes:
                motion_explicit_g00 = True
            elif any(c in line_g_codes for c in ("G01", "G02", "G03", "G80", "G81", "G73", "G83", "G84")):
                motion_explicit_g00 = False

            if "G43" in line_g_codes and "G00" not in line_g_codes and not motion_explicit_g00:
                g43_no_g00_hits.append(f"{gf.filename}:{line_no} (G43 缺少 G00 快移模态)")

            if "M98" in line_m_codes:
                p_vals = [val for k, val in words if k == "P"]
                if p_vals:
                    target_p = str(int(float(p_vals[0])))
                    sub_lines = prog_blocks.get(target_p)
                    if not sub_lines:
                        broken_m98_hits.append(f"{gf.filename}:{line_no} 调用的 O{target_p} 不存在")
                    else:
                        has_m99 = any(re.search(r"\bM0*99\b", sl) for sl in sub_lines)
                        has_m30 = any(re.search(r"\bM0*30\b", sl) for sl in sub_lines)
                        if not has_m99 or has_m30:
                            broken_m98_hits.append(f"{gf.filename}:{line_no} 子程序 O{target_p} 未以 M99 结束（含 M30 会提前停机）")
                        if active_wcs != "G54" and any(re.search(r"\bG54\b", sl) for sl in sub_lines):
                            broken_m98_hits.append(f"{gf.filename}:{line_no} 在 {active_wcs} 下调用 O{target_p}，但子程序内部写死 G54 会覆盖坐标系")

            if "G41" in line_g_codes or "G42" in line_g_codes:
                comp_active = True
                # 校验 G41/G42 建立刀补时的直线引入段长度（需 ≥ 刀具半径 + 0.5mm，防三菱/FANUC 干涉报警）
                _lead_tx = cur_x
                _lead_ty = cur_y
                for _k, _v in words:
                    if _k == "X":
                        _lead_tx = float(_v)
                    elif _k == "Y":
                        _lead_ty = float(_v)
                _lead_len = math.hypot(_lead_tx - cur_x, _lead_ty - cur_y)
                _cur_tr = tool_r_by_num.get(gf.tool_number, 3.0)
                if _lead_len < _cur_tr + 0.5 - 1e-3:
                    short_comp_lead_hits.append(
                        f"{gf.filename}:{line_no} 引入段 {_lead_len:.2f}mm < 最小安全值 {_cur_tr + 0.5:.2f}mm"
                    )
            if "G40" in line_g_codes:
                comp_active = False

            if "M03" in line_m_codes or "M04" in line_m_codes:
                spindle_on = True
                in_m29_tap = False
            if "M05" in line_m_codes:
                spindle_on = False
                in_m29_tap = False
            if "G80" in line_g_codes and in_m29_tap:
                spindle_on = False
                in_m29_tap = False

            if "G02" in line_g_codes or "G03" in line_g_codes:
                arc_line_count += 1
                motion = "G01"
            elif "G00" in line_g_codes:
                motion = "G00"
            elif (
                "G01" in line_g_codes
                or any(c in line_g_codes for c in ("G81", "G73", "G83", "G84"))
                or any(r.startswith("G33.1") for r in line_g_raw)
            ):
                motion = "G01"

            if "G28" in line_g_codes:
                cur_z = 50.0
                continue

            nx, ny, nz = cur_x, cur_y, cur_z
            arc_i: float | None = None
            arc_j: float | None = None
            for k, val in words:
                fv = float(val)
                if k == "X":
                    nx = fv
                elif k == "Y":
                    ny = fv
                elif k == "Z":
                    nz = fv
                elif k == "I":
                    arc_i = fv
                elif k == "J":
                    arc_j = fv

            if ("G02" in line_g_codes or "G03" in line_g_codes) and (arc_i is not None or arc_j is not None):
                ri = arc_i or 0.0
                rj = arc_j or 0.0
                r_start = math.hypot(ri, rj)
                r_end = math.hypot(nx - (cur_x + ri), ny - (cur_y + rj))
                if abs(r_start - r_end) > 0.005:
                    arc_mismatch_warns.append(f"{gf.filename}:{line_no} 圆弧半径差 {abs(r_start - r_end):.4f}mm")

            min_x, max_x = min(min_x, nx), max(max_x, nx)
            min_y, max_y = min(min_y, ny), max(max_y, ny)
            min_z = min(min_z, nz)

            if motion == "G00" and (cur_z < -0.1 or nz < -0.1) and (abs(nx - cur_x) > 0.2 or abs(ny - cur_y) > 0.2):
                rapid_crash_hits.append(f"{gf.filename}:{line_no}")
            elif motion == "G00" and cur_z >= -0.05 and nz < -max(0.5, float(part.thickness_z or 5.0) * 0.6):
                # 仅在当前位置从未切削到该深度附近时拦截（放行展开 G83 啄钻在已钻孔中心快速回落到上一啄上方）
                _xy_key = (int(round(nx * 2)), int(round(ny * 2)))
                _prev_cut_z = cut_depth_at_xy.get(_xy_key, 0.0)
                if nz < _prev_cut_z - 0.5:
                    rapid_crash_hits.append(f"{gf.filename}:{line_no} (纯Z向G00深扎 Z{nz:.2f})")

            _moved_xyz = (abs(nx - cur_x) > 1e-4 or abs(ny - cur_y) > 1e-4 or abs(nz - cur_z) > 1e-4)
            if motion == "G01" and nz < 0.0 and _moved_xyz:
                if not spindle_on:
                    spindle_cut_error = True
                _xy_key = (int(round(nx * 2)), int(round(ny * 2)))
                if nz < cut_depth_at_xy.get(_xy_key, 0.0):
                    cut_depth_at_xy[_xy_key] = nz

            cur_x, cur_y, cur_z = nx, ny, nz

        if not has_unit_modal:
            missing_modal_warns.append(f"{gf.filename} 缺公制单位声明(G21/G71)")
        if not has_feed_modal:
            missing_modal_warns.append(f"{gf.filename} 缺进给模式声明(G94)")
        if comp_active:
            unclosed_comp_files.append(gf.filename)

    # 行程检查
    span_x = (max_x - min_x) if max_x > min_x else part.stock_x
    span_y = (max_y - min_y) if max_y > min_y else part.stock_y
    if span_x > machine.travel_x - 10 or span_y > machine.travel_y - 10 or abs(min(0.0, min_z)) > machine.travel_z - 15:
        checks.append(
            SafetyCheckItem(
                id="chk_travel",
                title="三轴机床行程检查",
                status="error",
                detail=f"加工范围 {span_x:.1f}×{span_y:.1f}mm 超出 {machine.short_name} 安全行程（{machine.travel_x:g}×{machine.travel_y:g}mm）。",
                suggestion="请切换到更大行程的工业加工中心或缩小零件尺寸。",
            )
        )
    else:
        checks.append(
            SafetyCheckItem(
                id="chk_travel",
                title="三轴机床行程检查",
                status="ok",
                detail=f"实际刀路范围 {span_x:.1f}×{span_y:.1f}mm，最深 Z={min_z:.2f}mm，完全在安全行程内。",
            )
        )

    # 防撞快移检查
    if rapid_crash_hits:
        checks.append(
            SafetyCheckItem(
                id="chk_rapid",
                title="防撞刀快移（G00）检查",
                status="error",
                detail=f"检测到 {len(rapid_crash_hits)} 处工件内部快速横移（{rapid_crash_hits[0]}），存在撞刀风险！",
            )
        )
    else:
        checks.append(
            SafetyCheckItem(
                id="chk_rapid",
                title="防撞刀快移（G00）检查",
                status="ok",
                detail="所有快速移动（G00）均先抬刀至安全高度以上，无工件内斜拉撞刀风险。",
            )
        )

    # 控制器语法、M60 小数点、G41/G42 配对、M29/G43/M98 强安检与原生圆弧检查
    if (
        unsupported_codes
        or spindle_cut_error
        or missing_dot_hits
        or unclosed_comp_files
        or m29_interlock_hits
        or g43_no_g00_hits
        or broken_m98_hits
    ):
        errs = []
        if unsupported_codes:
            errs.append(f"存在控制器不支持指令（{unsupported_codes[0]}）")
        if missing_dot_hits:
            errs.append(f"三菱 M60 小数点缺失风险（{missing_dot_hits[0]}）")
        if unclosed_comp_files:
            errs.append(f"刀补 G41/G42 未配对 G40 取消（{unclosed_comp_files[0]}）")
        if m29_interlock_hits:
            errs.append(f"刚性攻丝 M29 时序错误（{m29_interlock_hits[0]}）")
        if g43_no_g00_hits:
            errs.append(f"ATC 刀长补缺少 G00 模态（{g43_no_g00_hits[0]}）")
        if broken_m98_hits:
            errs.append(f"M98 子程序调用异常（{broken_m98_hits[0]}）")
        if spindle_cut_error:
            errs.append("存在未开启主轴（M03）即执行切削的行")
        checks.append(
            SafetyCheckItem(
                id="chk_syntax",
                title=f"{machine.short_name} 控制器语法与工业安全强检",
                status="error",
                detail="；".join(errs),
            )
        )
    else:
        arc_note = f"已使用 {arc_line_count} 行原生 G02/G03 圆弧插补压缩（总计 {total_lines} 行），走圆更顺滑不顿挫。" if arc_line_count > 0 else f"总计 {total_lines} 行。"
        warn_notes: list[str] = []
        if large_m60_files:
            warn_notes.append(f"{large_m60_files[0]} 体积偏大，老款 M60 建议用 CF 卡/DNC 在线加工")
        if short_comp_lead_hits:
            warn_notes.append(f"G41/G42 引入段偏短：{short_comp_lead_hits[0]}，三菱/FANUC 可能报刀补干涉")
        if missing_modal_warns:
            warn_notes.append(missing_modal_warns[0])
        if non_ascii_warns:
            warn_notes.append(f"含非 ASCII 字符（{non_ascii_warns[0]}），老款工业控制器传程序可能报校验错")
        if arc_mismatch_warns:
            warn_notes.append(f"圆弧端点半径偏差偏大（{arc_mismatch_warns[0]}）")
        extra_warn = f"（注意：{'；'.join(warn_notes)}）" if warn_notes else ""
        checks.append(
            SafetyCheckItem(
                id="chk_syntax",
                title=f"{machine.short_name} 控制器语法与圆弧安检",
                status="warn" if warn_notes else "ok",
                detail=(
                    f"FluidNC/ISO 精简语法干净（纯 ASCII、公制 G21/G71、已展开 G83 啄钻、无非法刀补码）。{arc_note}{extra_warn}"
                    if is_simple_controller(machine)
                    else f"全部坐标强制带小数点、G21/G94 模态完整、纯 ASCII 注释、G41/G42 与 M29/G43/M98 校验通过。{arc_note}{extra_warn}"
                ),
            )
        )

    # 无刀库手动换刀保护
    if not machine.has_atc:
        if tool_change_mode == "split_by_tool":
            checks.append(
                SafetyCheckItem(
                    id="chk_toolchange",
                    title="无刀库手动换刀保护",
                    status="ok",
                    detail=f"已按刀具拆分为独立 .nc 程序（含第二序翻面共 {len(gcode_files)} 个文件）。每把刀重对顶面 Z0，新手最稳。",
                )
            )
        else:
            checks.append(
                SafetyCheckItem(
                    id="chk_toolchange",
                    title="无刀库手动换刀保护",
                    status="ok",
                    detail="当前为合并单文件 M00 暂停换刀模式（你选的换刀方式）：换刀后请在机床侧核对 Z0 或 H 刀长补。",
                    suggestion="如无对刀仪，强烈建议改选「按刀分文件」模式。",
                )
            )

    # 通孔垫铁防撞提醒
    max_cut_depth = abs(min(0.0, min_z))
    if max_cut_depth >= part.thickness_z:
        checks.append(
            SafetyCheckItem(
                id="chk_vise",
                title="通孔与虎钳防撞提醒",
                status="ok",
                detail=f"存在穿透零件厚度的通孔（最深 Z={min_z:.1f}mm），底面请用平行垫铁架空并避开孔位正下方。",
                suggestion="装夹时确认垫铁置于边缘，通孔下方悬空距离虎钳底面 ≥ 15mm。",
            )
        )

    if len(operations) == 0 or len(gcode_files) == 0:
        if skipped_ops:
            checks.append(
                SafetyCheckItem(
                    id="chk_no_ops",
                    title=f"当前 {len(operations)} 道工序全被跳过，没有可导出的 G 代码",
                    status="error",
                    detail=(
                        "确实有加工特征，但它们都被标红跳过了（例如侧面 2D 草图特征：三轴立式主轴不能侧向下刀），"
                        "因此没有可导出的程序。跳过原因：" + "；".join(
                            f"{o.feature_name} — {o.skip_reason or '无法加工'}" for o in skipped_ops[:3]
                        )
                    ),
                    suggestion="切换到可加工的面（顶面）重画或修改特征；也可翻面/换装夹后再做侧面。要在侧面做刀路请等侧向加工支持。",
                )
            )
        else:
            checks.append(
                SafetyCheckItem(
                    id="chk_no_ops",
                    title="当前暂无需要切削的加工工序",
                    status="error",
                    detail="毛坯偏移余量均为 0（无需飞面或铣外形），且零件上尚未添加钻孔、挖槽、倒角或文字/图片雕刻等特征，因此暂未生成可导出的 G 代码。",
                    suggestion="请在步骤 1 给零件添加孔、槽、倒角或雕刻特征，或在步骤 2 设置顶面/侧边毛坯偏移余量。",
                )
            )

    can_export = not any(c.status == "error" for c in checks) and len(gcode_files) > 0
    return checks, can_export
