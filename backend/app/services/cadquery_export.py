"""CadQuery 基础重建脚本导出（接手修复版）。

原实现只支持 hole / pocket / slot，而且用 faces('>Z').workplane() 后再按世界坐标
pushPoints —— CadQuery 的 workplane 原点在面中心（矩形件是 (L/2, W/2)），
会把所有孔位平移半个零件尺寸。本模块改用绝对坐标工作平面重建，并覆盖：
  - 基础外形：rectangular / circular / l_shaped / clamp_profile / freeform
  - hole（通孔/盲孔）、pocket / slot（含 polygon_points 与 corner_radius）
  - boss（rect / circle / polygon）
未写入脚本的倒角、圆角、雕刻、原始 STEP 网格等会在 warnings 中逐条列出，
脚本头部也会同步注明，避免用户误以为这是完整 B-Rep 复刻。
"""

from __future__ import annotations

import math
from typing import Any

from app.models.schemas import PartModel


def _num(v: Any, default: float = 0.0) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(x):
        return default
    return x


def _lit(v: Any, default: float = 0.0) -> str:
    return repr(round(_num(v, default), 4))


def _clean(text: str) -> str:
    return str(text or "").replace("\r", " ").replace("\n", " ").strip()


_HELPERS = [
    "import math",
    "import cadquery as cq",
    "",
    "",
    "def _cyl(x, y, z0, height, radius):",
    '    return cq.Workplane("XY").workplane(offset=z0).center(x, y).circle(radius).extrude(height)',
    "",
    "",
    "def _poly_prism(points, z0, height):",
    '    return cq.Workplane("XY").workplane(offset=z0).polyline(points).close().extrude(height)',
    "",
    "",
    "def _rounded_rect_points(cx, cy, length, width, radius, seg=10):",
    "    radius = max(0.0, min(radius, min(length, width) / 2.0))",
    "    if radius <= 1e-9:",
    "        return [(cx - length / 2, cy - width / 2), (cx + length / 2, cy - width / 2),",
    "                (cx + length / 2, cy + width / 2), (cx - length / 2, cy + width / 2)]",
    "    hx, hy = length / 2 - radius, width / 2 - radius",
    "    pts = []",
    "    for ccx, ccy, start in ((cx + hx, cy + hy, 0.0), (cx - hx, cy + hy, 90.0),",
    "                            (cx - hx, cy - hy, 180.0), (cx + hx, cy - hy, 270.0)):",
    "        for k in range(seg + 1):",
    "            a = math.radians(start + 90.0 * k / seg)",
    "            pt = (round(ccx + radius * math.cos(a), 4), round(ccy + radius * math.sin(a), 4))",
    "            if not pts or pt != pts[-1]:",
    "                pts.append(pt)",
    "    return pts",
    "",
    "",
]


def _poly_points(points: list[list[float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for pt in points or []:
        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
            out.append((round(_num(pt[0]), 4), round(_num(pt[1]), 4)))
    return out


def _safe_id(part: PartModel) -> str:
    raw = "".join(ch for ch in (part.id or "") if ch.isalnum() or ch in "-_")
    return raw or "part"


def build_cadquery_script(part: PartModel) -> tuple[str, list[str]]:
    """返回 (CadQuery 基础重建脚本, 未写入脚本的提醒列表)。"""
    warnings: list[str] = []
    body: list[str] = []

    lx = _num(part.length_x, 100.0)
    ly = _num(part.width_y, 80.0)
    lz = _num(part.thickness_z, 20.0)

    # ---------- 1. 基础外形 ----------
    if part.part_shape == "freeform" and len(part.outline_points) >= 3:
        pts = _poly_points(part.outline_points)
        body += [
            "_BASE_OUTLINE = " + repr(pts),
            "part = _poly_prism(_BASE_OUTLINE, -THICKNESS_Z, THICKNESS_Z)",
        ]
    elif part.part_shape == "circular":
        body += [
            "part = (cq.Workplane(\"XY\")",
            "        .transformed(offset=(LENGTH_X / 2.0, WIDTH_Y / 2.0, -THICKNESS_Z))",
            "        .circle(min(LENGTH_X, WIDTH_Y) / 2.0)",
            "        .extrude(THICKNESS_Z))",
        ]
    elif part.part_shape == "l_shaped":
        cx_cut = round(lx * 0.45, 4)
        cy_cut = round(ly * 0.45, 4)
        pts = [
            (0.0, 0.0),
            (lx, 0.0),
            (lx, round(ly - cy_cut, 4)),
            (round(lx - cx_cut, 4), round(ly - cy_cut, 4)),
            (round(lx - cx_cut, 4), ly),
            (0.0, ly),
        ]
        body += [
            "_BASE_OUTLINE = " + repr(pts),
            "part = _poly_prism(_BASE_OUTLINE, -THICKNESS_Z, THICKNESS_Z)",
        ]
    elif part.part_shape == "clamp_profile":
        body += [
            "_RAD = WIDTH_Y / 2.0",
            "_EAR_W = max(10.0, LENGTH_X - _RAD)",
            "_EAR_H = max(10.0, WIDTH_Y - 8.0)",
            "part = cq.Workplane(\"XY\").transformed(offset=(_RAD, _RAD, -THICKNESS_Z)).circle(_RAD).extrude(THICKNESS_Z)",
            "part = part.union(cq.Workplane(\"XY\").transformed(",
            "    offset=(_RAD + _EAR_W / 2.0, 4.0 + _EAR_H / 2.0, -THICKNESS_Z)).box(",
            "    _EAR_W, _EAR_H, THICKNESS_Z, centered=(True, True, False)))",
        ]
    else:
        if part.part_shape == "freeform":
            warnings.append("freeform 外轮廓点不足 3 个，已按矩形外形生成脚本")
        if part.part_shape not in ("rectangular", "freeform"):
            warnings.append(f"基础外形 {part.part_shape} 暂未在 CadQuery 脚本中复刻，已按矩形生成")
        body += [
            "part = (cq.Workplane(\"XY\")",
            "        .transformed(offset=(LENGTH_X / 2.0, WIDTH_Y / 2.0, -THICKNESS_Z))",
            "        .box(LENGTH_X, WIDTH_Y, THICKNESS_Z, centered=(True, True, False)))",
        ]

    # ---------- 2. 特征布尔 ----------
    count_engrave = 0
    count_thread = 0
    count_contour = 0
    count_bevel = 0
    for idx, f in enumerate(part.features, start=1):
        if not f.enabled:
            continue
        name = _clean(f.name or f.id)
        if f.type == "hole":
            dia = _num(f.diameter)
            if dia <= 0.5:
                warnings.append(f"孔「{name}」缺少有效直径，已跳过")
                continue
            dep = lz + 2.0 if f.through else _num(f.depth)
            if dep <= 0.05:
                warnings.append(f"孔「{name}」深度为 0，已跳过")
                continue
            body += [
                f"# 孔 {idx}: {name}",
                f"part = part.cut(_cyl({_lit(f.x)}, {_lit(f.y)}, {_lit(-dep)}, {_lit(dep + 1.0)}, {_lit(dia / 2.0)}))",
            ]
            if f.thread_spec:
                count_thread += 1
            if _num(f.chamfer) > 0.15 or _num(f.top_fillet) > 0.15:
                count_bevel += 1

        elif f.type in ("pocket", "slot"):
            depth = _num(f.depth)
            if depth <= 0.05:
                warnings.append(f"{f.type}「{name}」深度为 0，已跳过")
                continue
            poly = _poly_points(f.polygon_points or [])
            if len(poly) >= 3:
                body += [
                    f"# {f.type} {idx}: {name}（任意多边形）",
                    "_pts = " + repr(poly),
                    f"part = part.cut(_poly_prism(_pts, {_lit(-depth)}, {_lit(depth + 1.0)}))",
                ]
            elif _num(f.length) > 0 and _num(f.width) > 0:
                fl = _num(f.length)
                fw = _num(f.width)
                # 与前端 Viewport3D 一致：slot 的 default 圆角为宽的一半
                rc = (min(fl, fw) / 2.0) if f.type == "slot" else _num(f.corner_radius)
                body += [
                    f"# {f.type} {idx}: {name}（{fl:g}×{fw:g}，深 {depth:g}，R{rc:g}）",
                    f"_pts = _rounded_rect_points({_lit(f.x)}, {_lit(f.y)}, {_lit(fl)}, {_lit(fw)}, {_lit(rc)})",
                    f"part = part.cut(_poly_prism(_pts, {_lit(-depth)}, {_lit(depth + 1.0)}))",
                ]
            else:
                warnings.append(f"{f.type}「{name}」缺少尺寸，已跳过")

        elif f.type == "boss":
            h = _num(f.depth)
            if h <= 0.05:
                warnings.append(f"凸台「{name}」高度为 0，已跳过")
                continue
            if f.boss_shape == "circle":
                dia = _num(f.diameter)
                if dia <= 0.5:
                    dia = _num(f.width)
                if dia <= 0.5:
                    warnings.append(f"圆形凸台「{name}」缺少直径，已跳过")
                    continue
                body += [
                    f"# 凸台 {idx}: {name}",
                    f"part = part.union(_cyl({_lit(f.x)}, {_lit(f.y)}, -0.2, {_lit(h + 0.2)}, {_lit(dia / 2.0)}))",
                ]
            elif f.boss_shape == "polygon" and len(_poly_points(f.polygon_points or [])) >= 3:
                body += [
                    f"# 凸台 {idx}: {name}（多边形）",
                    "_pts = " + repr(_poly_points(f.polygon_points or [])),
                    f"part = part.union(_poly_prism(_pts, -0.2, {_lit(h + 0.2)}))",
                ]
            elif _num(f.length) > 0 and _num(f.width) > 0:
                body += [
                    f"# 凸台 {idx}: {name}（矩形，R{_num(f.corner_radius):g}）",
                    f"_pts = _rounded_rect_points({_lit(f.x)}, {_lit(f.y)}, {_lit(f.length)}, {_lit(f.width)}, {_lit(f.corner_radius)})",
                    f"part = part.union(_poly_prism(_pts, -0.2, {_lit(h + 0.2)}))",
                ]
            else:
                warnings.append(f"凸台「{name}」缺少尺寸，已跳过")

        elif f.type in ("engrave_text", "engrave_image"):
            count_engrave += 1
        elif f.type == "contour":
            count_contour += 1
        elif f.type in ("chamfer_edge", "fillet_edge"):
            count_bevel += 1
            warnings.append(f"边缘特征「{name}」（{f.type}）未写入基础脚本")
        # top_face 只是加工面语义，不影响实体外形

    if count_engrave:
        warnings.append(f"文字/图片雕刻（{count_engrave} 个）只是刀路，未写入实体")
    if count_contour:
        warnings.append(f"外轮廓精修（{count_contour} 个）只是刀路，未改变脚本实体外形")
    if count_thread:
        warnings.append(f"螺纹孔（{count_thread} 个）按底孔径建模，未生成螺纹牙型")
    if count_bevel:
        warnings.append("特征口部倒角/圆角未写入基础脚本")

    part_fillet = _num(part.edge_fillet) > 0.2 or any(_num(v) > 0.2 for v in (part.corner_fillets or {}).values())
    part_chamfer = (
        _num(part.edge_chamfer) > 0.15
        or any(_num(v) > 0.15 for v in (part.edge_chamfers or {}).values())
        or _num(part.top_fillet) > 0.15
        or any(_num(v) > 0.15 for v in (part.top_edge_fillets or {}).values())
    )
    if part_fillet or part_chamfer:
        warnings.append("零件级倒角/倒圆角未写入基础脚本，请用 .STEP 导出获取完整实体")
    if part.custom_mesh_positions:
        warnings.append("来自 STEP/STL 的原始三角网格不会写入脚本，请用 .STEP 导出获取原始曲面")
    if part.has_body is False:
        warnings.append("has_body=false：脚本仍按外形尺寸生成了实体")

    # ---------- 3. 组装 ----------
    header = [
        "# -*- coding: utf-8 -*-",
        "# 智铣工坊 · CadQuery 基础重建脚本（自动生成，非完整 B-Rep）",
        f"# 零件：{_clean(part.name)}",
        "# 坐标：左下角为原点、顶面 Z=0、底面 Z=-THICKNESS_Z；按成品建模，不含毛坯余量/刀路。",
        "# 运行：pip install cadquery  →  python 本文件.py",
        "# 完整几何（倒角/圆角等）请使用系统的「导出 .STEP」。",
    ]
    if warnings:
        header.append("#")
        header.append("# 本脚本未写入以下内容（详见 _WARNINGS）：")
        for w in warnings:
            header.append(f"#  - {_clean(w)}")
    header += [""]
    header += [
        f"LENGTH_X = {_lit(lx)}",
        f"WIDTH_Y = {_lit(ly)}",
        f"THICKNESS_Z = {_lit(lz)}",
        "",
        "_WARNINGS = " + repr(warnings),
        "",
    ]
    footer = [
        "",
        "# === 导出为标准 STEP 文件 ===",
        f"cq.exporters.export(part, {_safe_id(part) + '_cadquery.step'!r})",
        f"print('已导出 CadQuery 重建实体：{_safe_id(part)}_cadquery.step')",
    ]
    body_block = ["", "# === 1. 基础外形（先有实体，再用布尔操作加减料）==="] + body + ["", "# === 2. 特征布尔完成 ==="]
    script = "\n".join(header + _HELPERS + body_block + footer) + "\n"
    return script, warnings
