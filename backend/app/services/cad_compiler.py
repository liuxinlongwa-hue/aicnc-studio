"""
确定性参数化 CAD 几何编译器 + 原子增量操作引擎 + AI 言行一致守门员。

设计原则：
1. 大模型只负责理解自然语言意图并输出高层工程参数（如 circular 阵列、正 N 边形、圆弧槽、S 形弯曲槽、原子增删改），
   所有精确三角坐标、多边形顶点、圆弧包络、样条曲线、公制螺纹底孔径均由本模块确定性计算，彻底杜绝手算坐标错误与形状退化。
2. 原子操作（operations）在增量修改时只动目标特征，严格保护现有圆角、毛坯余量模式（如精料无毛坯）与无关特征。
3. 言行一致守门员（verify_and_repair_part_consistency）在返回前端前校验“AI 摘要声明 vs 实际 PartModel 几何”，自动修补遗漏字段。
"""
from __future__ import annotations

import math
import re
from typing import Any, Optional

from app.models.schemas import FeatureItem, PartModel, SketchConstraint
from app.services.arc_sampling import arc_segment_count

# 国标公制粗牙螺纹 -> 推荐底孔直径 (mm)
METRIC_TAP_DRILL_MM: dict[str, float] = {
    "M3": 2.5,
    "M4": 3.3,
    "M5": 4.2,
    "M6": 5.0,
    "M8": 6.8,
    "M10": 8.5,
    "M12": 10.2,
}


def infer_regular_polygon_sides(text: str) -> Optional[int]:
    """从名称、备注或描述中识别正多边形边数。"""
    if not text:
        return None
    low = text.lower()
    if any(k in low for k in ("六角", "六边", "hex", "hexagon")):
        return 6
    if any(k in low for k in ("八角", "八边", "oct", "octagon")):
        return 8
    if any(k in low for k in ("五角", "五边", "pent", "pentagon")):
        return 5
    if any(k in low for k in ("三角", "三边", "triangle")):
        return 3
    if any(k in low for k in ("菱形", "diamond")):
        return 4
    m = re.search(r"正?\s*(\d+)\s*(?:边形|角形)", text)
    if m:
        n = int(m.group(1))
        if 3 <= n <= 16:
            return n
    return None


def build_regular_polygon_points(
    cx: float,
    cy: float,
    radius: float,
    sides: int,
    rotation_deg: float = 0.0,
) -> list[list[float]]:
    """按外接圆半径与边数确定性生成逆时针正多边形顶点 [[x, y], ...]。"""
    n = max(3, min(16, int(sides)))
    r = max(1.0, float(radius))
    rot = math.radians(rotation_deg)
    return [
        [
            round(cx + r * math.cos(rot + 2.0 * math.pi * k / n), 2),
            round(cy + r * math.sin(rot + 2.0 * math.pi * k / n), 2),
        ]
        for k in range(n)
    ]


def build_star_polygon_points(
    cx: float,
    cy: float,
    outer_radius: float,
    points_count: int = 5,
    inner_ratio: float = 0.45,
    rotation_deg: float = 90.0,
) -> list[list[float]]:
    """确定性生成正星形 / 梅花形闭合轮廓顶点。"""
    n = max(3, min(12, int(points_count)))
    r_out = max(2.0, float(outer_radius))
    r_in = max(0.8, r_out * max(0.2, min(0.85, float(inner_ratio))))
    rot = math.radians(rotation_deg)
    pts: list[list[float]] = []
    for k in range(n * 2):
        r = r_out if k % 2 == 0 else r_in
        a = rot + math.pi * k / n
        pts.append([round(cx + r * math.cos(a), 2), round(cy + r * math.sin(a), 2)])
    return pts


def build_rotated_slot_polygon(
    cx: float,
    cy: float,
    length: float,
    width: float,
    rotation_deg: float = 0.0,
    cap_steps: int = 12,
) -> list[list[float]]:
    """确定性生成任意旋转角度的跑道形直槽/键槽闭合轮廓顶点。"""
    w = max(2.0, float(width))
    l = max(w + 0.5, float(length))
    r = w / 2.0
    # 端帽半圆按弦高 ≤0.01mm 自适应（旧固定 12 段：大槽宽端帽是折线）
    cap_steps = max(int(cap_steps), arc_segment_count(r, math.pi))
    half_straight = max(0.2, (l - w) / 2.0)
    rot = math.radians(rotation_deg)
    cos_a, sin_a = math.cos(rot), math.sin(rot)

    def _rot(lx_pt: float, ly_pt: float) -> list[float]:
        return [
            round(cx + lx_pt * cos_a - ly_pt * sin_a, 2),
            round(cy + lx_pt * sin_a + ly_pt * cos_a, 2),
        ]

    pts: list[list[float]] = []
    # 右端半圆 (-90° -> +90°)
    for i in range(cap_steps + 1):
        th = -math.pi / 2.0 + math.pi * (i / cap_steps)
        pts.append(_rot(half_straight + r * math.cos(th), r * math.sin(th)))
    # 左端半圆 (+90° -> +270°)
    for i in range(cap_steps + 1):
        th = math.pi / 2.0 + math.pi * (i / cap_steps)
        pts.append(_rot(-half_straight + r * math.cos(th), r * math.sin(th)))
    return _dedupe_poly(pts)


def build_arc_slot_geometry(
    cx: float,
    cy: float,
    arc_radius: float,
    start_deg: float,
    end_deg: float,
    slot_width: float,
    steps: int = 56,
) -> tuple[list[list[float]], list[list[float]]]:
    """
    确定性生成弯曲圆弧槽的：
    1) 高密平滑闭合外轮廓 polygon_points（带两端半圆端帽）；
    2) 精确圆弧中心曲线 center_stroke [[x, y, 0], ...]（供 CAM 沿弧线分层铣槽）。
    """
    r = max(3.0, float(arc_radius))
    half_w = max(1.0, min(r * 0.65, float(slot_width) / 2.0))
    r_out = r + half_w
    r_in = max(0.6, r - half_w)

    a0 = math.radians(start_deg)
    a1 = math.radians(end_deg)
    delta = a1 - a0
    if abs(delta) < 1e-3:
        delta = math.pi / 2.0
    if abs(delta) > math.pi * 1.98:
        delta = math.copysign(math.pi * 1.95, delta)

    # 弦高 ≤0.01mm 自适应（旧 max(56, min(120, arc_len))：大半径长弧变折线）
    n = max(1, max(steps, arc_segment_count(r_out, delta)))
    ccw = delta >= 0
    end_dir = 1.0 if ccw else -1.0

    center_stroke: list[list[float]] = [
        [round(cx + r * math.cos(a0 + delta * (i / n)), 2), round(cy + r * math.sin(a0 + delta * (i / n)), 2), 0.0]
        for i in range(n + 1)
    ]

    poly: list[list[float]] = []
    # 外弧
    for i in range(n + 1):
        th = a0 + delta * (i / n)
        poly.append([round(cx + r_out * math.cos(th), 2), round(cy + r_out * math.sin(th), 2)])
    # 终点半圆帽（同样按弦高自适应）
    cap_steps = max(14, arc_segment_count(half_w, math.pi))
    end_th = a0 + delta
    end_cx = cx + r * math.cos(end_th)
    end_cy = cy + r * math.sin(end_th)
    for i in range(1, cap_steps):
        a = end_th + end_dir * math.pi * (i / cap_steps)
        poly.append([round(end_cx + half_w * math.cos(a), 2), round(end_cy + half_w * math.sin(a), 2)])
    # 内弧
    for i in range(n, -1, -1):
        th = a0 + delta * (i / n)
        poly.append([round(cx + r_in * math.cos(th), 2), round(cy + r_in * math.sin(th), 2)])
    # 起点半圆帽
    start_cx = cx + r * math.cos(a0)
    start_cy = cy + r * math.sin(a0)
    for i in range(1, cap_steps):
        a = a0 + math.pi + end_dir * math.pi * (i / cap_steps)
        poly.append([round(start_cx + half_w * math.cos(a), 2), round(start_cy + half_w * math.sin(a), 2)])

    return _dedupe_poly(poly), center_stroke


def _catmull_rom_sample(control_pts: list[tuple[float, float]], seg_steps: int = 12) -> list[tuple[float, float]]:
    """对任意多点控制点做 Catmull-Rom 样条插值，生成平滑弯曲路径（如 S 形槽、波浪槽）。"""
    if len(control_pts) <= 2:
        return list(control_pts)
    ext = [control_pts[0]] + list(control_pts) + [control_pts[-1]]
    out: list[tuple[float, float]] = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        for s in range(seg_steps):
            t = s / seg_steps
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * (
                (2.0 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2.0 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
            )
            out.append((x, y))
    out.append(control_pts[-1])
    return out


def build_curved_path_slot_geometry(
    control_pts: list[tuple[float, float]],
    slot_width: float,
) -> tuple[list[list[float]], list[list[float]]]:
    """
    将任意多点弯曲路径（如 S 形槽、波浪槽、L 形圆滑通道）插值为平滑中心曲线与封闭槽轮廓。
    """
    sampled = _catmull_rom_sample(control_pts, seg_steps=14)
    if len(sampled) < 2:
        return [], []
    half_w = max(1.0, float(slot_width) / 2.0)
    n = len(sampled)
    left_pts: list[list[float]] = []
    right_pts: list[list[float]] = []
    normals: list[tuple[float, float]] = []

    for i, (px, py) in enumerate(sampled):
        p_prev = sampled[max(0, i - 1)]
        p_next = sampled[min(n - 1, i + 1)]
        tx = p_next[0] - p_prev[0]
        ty = p_next[1] - p_prev[1]
        tlen = math.hypot(tx, ty)
        if tlen < 1e-6:
            nx, ny = 0.0, 1.0
        else:
            nx, ny = -ty / tlen, tx / tlen
        normals.append((nx, ny))
        left_pts.append([round(px + nx * half_w, 2), round(py + ny * half_w, 2)])
        right_pts.append([round(px - nx * half_w, 2), round(py - ny * half_w, 2)])

    # 端帽半圆按弦高 ≤0.01mm 自适应（旧固定 10 段）
    _cap_steps = max(10, arc_segment_count(half_w, math.pi))
    # 终点半圆帽
    end_cap: list[list[float]] = []
    ex, ey = sampled[-1]
    enx, eny = normals[-1]
    end_a0 = math.atan2(eny, enx)
    for k in range(1, _cap_steps):
        a = end_a0 - math.pi * (k / _cap_steps)
        end_cap.append([round(ex + half_w * math.cos(a), 2), round(ey + half_w * math.sin(a), 2)])

    # 起点半圆帽
    start_cap: list[list[float]] = []
    sx, sy = sampled[0]
    snx, sny = normals[0]
    start_a0 = math.atan2(-sny, -snx)
    for k in range(1, _cap_steps):
        a = start_a0 - math.pi * (k / _cap_steps)
        start_cap.append([round(sx + half_w * math.cos(a), 2), round(sy + half_w * math.sin(a), 2)])

    poly = _dedupe_poly(left_pts + end_cap + list(reversed(right_pts)) + start_cap)
    center_stroke = [[round(px, 2), round(py, 2), 0.0] for px, py in sampled]
    return poly, center_stroke


def _dedupe_poly(pts: list[list[float]], tol: float = 0.05) -> list[list[float]]:
    clean: list[list[float]] = []
    for pt in pts:
        if not clean or math.hypot(pt[0] - clean[-1][0], pt[1] - clean[-1][1]) > tol:
            clean.append(pt)
    if len(clean) > 2 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) <= tol:
        clean.pop()
    return clean


def _clip_polygon_to_rect(points: list[list[float]], lx: float, ly: float) -> list[list[float]]:
    """Sutherland–Hodgman：把任意多边形裁剪到 [0,lx]×[0,ly] 的工件矩形内。"""
    pts = [(float(p[0]), float(p[1])) for p in (points or [])]

    def _clip(pts_in, inside, intersect):
        if not pts_in:
            return []
        out: list[tuple[float, float]] = []
        prev = pts_in[-1]
        prev_in = inside(prev)
        for cur in pts_in:
            cur_in = inside(cur)
            if cur_in:
                if not prev_in:
                    out.append(intersect(prev, cur))
                out.append(cur)
            elif prev_in:
                out.append(intersect(prev, cur))
            prev, prev_in = cur, cur_in
        return out

    def _ix(xv: float):
        return lambda a, b: (xv, a[1] + (b[1] - a[1]) * ((xv - a[0]) / (b[0] - a[0]) if b[0] != a[0] else 0.0))

    def _iy(yv: float):
        return lambda a, b: (a[0] + (b[0] - a[0]) * ((yv - a[1]) / (b[1] - a[1]) if b[1] != a[1] else 0.0), yv)

    pts = _clip(pts, lambda p: p[0] >= 0.0, _ix(0.0))
    pts = _clip(pts, lambda p: p[0] <= lx, _ix(lx))
    pts = _clip(pts, lambda p: p[1] >= 0.0, _iy(0.0))
    pts = _clip(pts, lambda p: p[1] <= ly, _iy(ly))
    out = [[round(p[0], 2), round(p[1], 2)] for p in pts]
    return _dedupe_poly(out)


def _expand_pattern_positions(
    spec: dict[str, Any],
    lx: float,
    ly: float,
) -> list[tuple[float, float, float]]:
    """
    将高层阵列描述编译为精确的 (x, y, rotation_deg) 列表：
    - single: 单个定位（支持 center / x,y）
    - circular: 圆周均布（count, bcd 或 radius, cx, cy, start_deg, rotate_items）
    - rectangular: 矩形行列阵列（nx, ny, dx, dy 或 margin_x, margin_y, cx, cy）
    - linear: 沿任意角度直线均布（count, spacing, angle_deg, cx, cy）
    - mirror: 沿 X 或 Y 中心轴对称镜像（axis: "x" | "y" | "both"）
    """
    pat = spec.get("pattern") or {}
    if isinstance(pat, str):
        pat = {"kind": pat}
    pkind = str(pat.get("kind") or "single").lower()
    base_cx = float(pat.get("cx", spec.get("cx", spec.get("x", lx / 2.0))))
    base_cy = float(pat.get("cy", spec.get("cy", spec.get("y", ly / 2.0))))
    base_rot = float(spec.get("rotation_deg", spec.get("polygon_rotation_deg", 0.0)) or 0.0)

    if pkind == "circular":
        count = max(1, min(24, int(pat.get("count", 6))))
        bcd = pat.get("bcd") or pat.get("pcd") or pat.get("pitch_diameter")
        rad = float(pat.get("radius", float(bcd) / 2.0 if bcd else min(lx, ly) * 0.28))
        start_deg = float(pat.get("start_deg", 0.0))
        rotate_items = bool(pat.get("rotate_items", False))
        out: list[tuple[float, float, float]] = []
        for i in range(count):
            ang_deg = start_deg + 360.0 * (i / count)
            ang = math.radians(ang_deg)
            px = round(base_cx + rad * math.cos(ang), 2)
            py = round(base_cy + rad * math.sin(ang), 2)
            item_rot = (base_rot + ang_deg) if rotate_items else base_rot
            out.append((px, py, item_rot))
        return out

    if pkind == "rectangular":
        nx = max(1, min(12, int(pat.get("nx", 2))))
        ny = max(1, min(12, int(pat.get("ny", 2))))
        if pat.get("margin_x") is not None and nx > 1:
            mx = float(pat["margin_x"])
            dx = max(4.0, (lx - 2.0 * mx) / (nx - 1))
        else:
            dx = float(pat.get("dx", 40.0))
        if pat.get("margin_y") is not None and ny > 1:
            my = float(pat["margin_y"])
            dy = max(4.0, (ly - 2.0 * my) / (ny - 1))
        else:
            dy = float(pat.get("dy", 30.0))
        out = []
        for ix in range(nx):
            for iy in range(ny):
                px = round(base_cx + (ix - (nx - 1) / 2.0) * dx, 2)
                py = round(base_cy + (iy - (ny - 1) / 2.0) * dy, 2)
                out.append((px, py, base_rot))
        return out

    if pkind == "linear":
        count = max(1, min(20, int(pat.get("count", 2))))
        ang_deg = float(pat.get("angle_deg", 0.0))
        if pat.get("spread") or pat.get("distribute"):
            # 多槽等距铺满：自动在槽的垂直方向按可用长度均分（无需 AI 手算 spacing）
            margin = max(0.0, float(pat.get("margin", 8.0)))
            sin_a = abs(math.sin(math.radians(ang_deg)))
            avail = (ly if sin_a >= 0.5 else lx) - 2.0 * margin
            spacing = max(2.0, avail / max(1, count - 1)) if count > 1 else 0.0
        else:
            spacing = float(pat.get("spacing", 24.0))
        ang = math.radians(ang_deg)
        out = []
        for i in range(count):
            off = (i - (count - 1) / 2.0) * spacing
            px = round(base_cx + off * math.cos(ang), 2)
            py = round(base_cy + off * math.sin(ang), 2)
            out.append((px, py, base_rot))
        return out

    if pkind == "mirror":
        axis = str(pat.get("axis", "x")).lower()
        pts = [(round(base_cx, 2), round(base_cy, 2), base_rot)]
        if axis in ("x", "both"):
            mx = round(lx - base_cx, 2)
            if abs(mx - base_cx) > 0.2:
                pts.append((mx, round(base_cy, 2), -base_rot))
        if axis in ("y", "both"):
            for px, py, r_deg in list(pts):
                my = round(ly - py, 2)
                if abs(my - py) > 0.2:
                    pts.append((px, my, -r_deg))
        return pts

    return [(round(base_cx, 2), round(base_cy, 2), base_rot)]


def compile_parametric_spec(
    spec: dict[str, Any],
    part: PartModel,
    id_prefix: str = "f_prm",
) -> list[FeatureItem]:
    """
    将一条高层参数化几何指令编译为一个或多个精确的 FeatureItem：
    支持形状：hole | rect | slot | polygon | star | arc_slot | curved_path
    支持模式：cut (凹槽/孔) | boss (凸台) | engrave (刻线轮廓)
    """
    lx, ly, lz = part.length_x, part.width_y, part.thickness_z
    shape = str(spec.get("shape") or spec.get("type") or "hole").lower()
    action = str(spec.get("action") or ("boss" if shape == "boss" else "cut")).lower()
    base_name = str(spec.get("name") or "").strip()
    depth = max(0.1, float(spec.get("depth", 0.5 if action == "engrave" else (lz if shape == "hole" else 6.0))))
    through_raw = spec.get("through")
    is_through = (bool(through_raw) and depth >= lz - 0.5) if through_raw is not None else (shape == "hole" and depth >= lz - 0.5)
    chamfer = max(0.0, float(spec.get("chamfer", 0.0)))
    top_fillet = max(0.0, float(spec.get("top_fillet", 0.0)))
    bottom_chamfer = max(0.0, float(spec.get("bottom_chamfer", 0.0))) if is_through else 0.0
    bottom_fillet = max(0.0, float(spec.get("bottom_fillet", 0.0))) if is_through else 0.0
    notes = str(spec.get("notes") or "由参数化 CAD 几何内核精确编译")

    if shape in (
        "surface", "surface_finish", "3d_surface",
        "surface_waterline", "waterline", "3d_waterline",
        "surface_rough", "rough_surface", "3d_rough",
    ):
        if shape in ("surface_waterline", "waterline", "3d_waterline"):
            surf_type = "surface_waterline"
            surf_name = "3D 等高（水线）精加工"
            surf_notes = "对导入的 STL/STEP 三角网格做等高（水线）轮廓精加工（Beta）"
        elif shape in ("surface_rough", "rough_surface", "3d_rough"):
            surf_type = "surface_rough"
            surf_name = "3D 曲面等高开粗"
            surf_notes = "对导入的 STL/STEP 三角网格做等高分层开粗，留精修余量（Beta）"
        else:
            surf_type = "surface_finish"
            surf_name = "3D 自由曲面精加工"
            surf_notes = "对导入的 STL/STEP 三角网格做高度场平行行切（3D 曲面精修 Beta）"
        return [
            FeatureItem(
                id=f"{id_prefix}_surf_1",
                name=base_name or surf_name,
                type=surf_type,
                x=round(lx / 2.0, 2),
                y=round(ly / 2.0, 2),
                length=round(lx, 2),
                width=round(ly, 2),
                depth=round(lz, 2),
                enabled=True,
                notes=notes or surf_notes,
            )
        ]

    # 1) 弯曲圆弧槽 (arc_slot)
    if shape in ("arc_slot", "curved_arc", "arc"):
        cx = float(spec.get("cx", spec.get("x", lx / 2.0)))
        cy = float(spec.get("cy", spec.get("y", ly / 2.0)))
        arc_r = float(spec.get("arc_radius", spec.get("radius", min(lx, ly) * 0.28)))
        start_deg = float(spec.get("start_deg", 20.0))
        end_deg = float(spec.get("end_deg", 160.0))
        slot_w = max(2.0, float(spec.get("slot_width", spec.get("width", 6.0))))
        poly, stroke = build_arc_slot_geometry(cx, cy, arc_r, start_deg, end_deg, slot_w)
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        fx = round((min(xs) + max(xs)) / 2.0, 2)
        fy = round((min(ys) + max(ys)) / 2.0, 2)
        fl = round(max(4.0, max(xs) - min(xs)), 2)
        if action == "boss":
            return [
                FeatureItem(
                    id=f"{id_prefix}_aboss_1",
                    name=base_name or f"圆弧凸筋 R{arc_r:g}×宽{slot_w:g}×高{depth:g}",
                    type="boss",
                    boss_shape="polygon",
                    x=fx,
                    y=fy,
                    length=fl,
                    width=round(max(4.0, max(ys) - min(ys)), 2),
                    depth=round(depth, 2),
                    through=False,
                    polygon_points=poly,
                    notes=notes,
                )
            ]
        return [
            FeatureItem(
                id=f"{id_prefix}_aslot_1",
                name=base_name or f"圆弧槽 R{arc_r:g}×宽{slot_w:g}×深{depth:g}",
                type="slot",
                x=fx,
                y=fy,
                length=fl,
                width=round(slot_w, 2),
                depth=round(min(lz, depth), 2),
                through=depth >= lz - 0.3,
                corner_radius=round(slot_w / 2.0, 2),
                polygon_points=poly,
                engrave_strokes=[stroke],
                notes=notes,
            )
        ]

    # 2) 任意多点平滑弯曲路径槽 (curved_path / spline_slot / s_slot)
    if shape in ("curved_path", "spline_slot", "s_slot", "wave_slot"):
        raw_ctrl = spec.get("control_points") or spec.get("points") or []
        ctrl = [(float(p[0]), float(p[1])) for p in raw_ctrl if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(ctrl) < 3:
            # 默认生成一条穿过零件中部的平滑 S 形弯曲槽
            cx0, cy0 = lx / 2.0, ly / 2.0
            span_x = lx * 0.32
            amp_y = ly * 0.18
            ctrl = [
                (cx0 - span_x, cy0 - amp_y),
                (cx0 - span_x * 0.33, cy0 + amp_y),
                (cx0 + span_x * 0.33, cy0 - amp_y),
                (cx0 + span_x, cy0 + amp_y),
            ]
        slot_w = max(2.0, float(spec.get("slot_width", spec.get("width", 6.0))))
        poly, stroke = build_curved_path_slot_geometry(ctrl, slot_w)
        if len(poly) >= 3:
            xs = [p[0] for p in poly]
            ys = [p[1] for p in poly]
            fx = round((min(xs) + max(xs)) / 2.0, 2)
            fy = round((min(ys) + max(ys)) / 2.0, 2)
            fl = round(max(4.0, max(xs) - min(xs)), 2)
            if action == "boss":
                return [
                    FeatureItem(
                        id=f"{id_prefix}_cboss_1",
                        name=base_name or f"弯曲凸筋 宽{slot_w:g}×高{depth:g}",
                        type="boss",
                        boss_shape="polygon",
                        x=fx,
                        y=fy,
                        length=fl,
                        width=round(max(4.0, max(ys) - min(ys)), 2),
                        depth=round(depth, 2),
                        through=False,
                        polygon_points=poly,
                        notes=notes,
                    )
                ]
            return [
                FeatureItem(
                    id=f"{id_prefix}_cslot_1",
                    name=base_name or f"弯曲槽 宽{slot_w:g}×深{depth:g}",
                    type="slot",
                    x=fx,
                    y=fy,
                    length=fl,
                    width=round(slot_w, 2),
                    depth=round(min(lz, depth), 2),
                    through=depth >= lz - 0.3,
                    corner_radius=round(slot_w / 2.0, 2),
                    polygon_points=poly,
                    engrave_strokes=[stroke],
                    notes=notes,
                )
            ]

    positions = _expand_pattern_positions(spec, lx, ly)
    created: list[FeatureItem] = []

    for idx, (px, py, rot_deg) in enumerate(positions, start=1):
        suffix = f" #{idx}" if len(positions) > 1 else ""
        fid = f"{id_prefix}_{idx}"

        if shape in ("hole", "circle"):
            t_spec = str(spec["thread_spec"]).upper().strip() if spec.get("thread_spec") else None
            if t_spec and t_spec in METRIC_TAP_DRILL_MM:
                dia = METRIC_TAP_DRILL_MM[t_spec]
            else:
                dia = max(1.0, float(spec.get("diameter", 10.0)))
            if action == "boss":
                created.append(
                    FeatureItem(
                        id=fid,
                        name=(base_name or f"圆柱凸台 Ø{dia:g}") + suffix,
                        type="boss",
                        boss_shape="circle",
                        x=px,
                        y=py,
                        diameter=round(dia, 2),
                        depth=round(depth, 2),
                        through=False,
                        notes=notes,
                    )
                )
            else:
                created.append(
                    FeatureItem(
                        id=fid,
                        name=(base_name or (f"{t_spec} 螺纹孔" if t_spec else f"圆孔 Ø{dia:g}")) + suffix,
                        type="hole",
                        x=px,
                        y=py,
                        diameter=round(dia, 2),
                        depth=round(lz if is_through else min(lz, depth), 2),
                        through=is_through,
                        hole_strategy="helical_bore" if dia > 12.5 else "auto",
                        thread_spec=t_spec if (t_spec in METRIC_TAP_DRILL_MM) else None,
                        chamfer=chamfer,
                        top_fillet=top_fillet,
                        bottom_chamfer=bottom_chamfer,
                        bottom_fillet=bottom_fillet,
                        notes=notes,
                    )
                )
            continue

        if shape in ("polygon", "hexagon", "pentagon", "octagon", "triangle", "star"):
            if shape == "star":
                pts_cnt = int(spec.get("sides", spec.get("points_count", 5)))
                dia = max(6.0, float(spec.get("diameter", spec.get("length", 24.0))))
                pts = build_star_polygon_points(px, py, dia / 2.0, pts_cnt, float(spec.get("inner_ratio", 0.45)), rot_deg)
                shape_cn = f"{pts_cnt}角星"
            else:
                default_sides = {"triangle": 3, "pentagon": 5, "hexagon": 6, "octagon": 8}.get(shape, 6)
                sides = int(spec.get("sides", spec.get("polygon_sides", default_sides)))
                dia = max(4.0, float(spec.get("diameter", spec.get("length", spec.get("width", 20.0)))))
                pts = build_regular_polygon_points(px, py, dia / 2.0, sides, rot_deg)
                shape_cn = f"正{sides}边形"

            if action == "boss":
                created.append(
                    FeatureItem(
                        id=fid,
                        name=(base_name or f"{shape_cn}凸台 Ø{dia:g}") + suffix,
                        type="boss",
                        boss_shape="polygon",
                        x=px,
                        y=py,
                        length=round(dia, 2),
                        width=round(dia, 2),
                        depth=round(depth, 2),
                        through=False,
                        corner_radius=0.0,
                        polygon_points=pts,
                        notes=notes,
                    )
                )
            else:
                created.append(
                    FeatureItem(
                        id=fid,
                        name=(base_name or f"{shape_cn}{'通槽' if is_through else '盲腔'} Ø{dia:g}") + suffix,
                        type="pocket",
                        x=px,
                        y=py,
                        length=round(dia, 2),
                        width=round(dia, 2),
                        depth=round(min(lz, depth), 2),
                        through=depth >= lz - 0.3,
                        corner_radius=0.0,
                        polygon_points=pts,
                        notes=notes,
                    )
                )
            continue

        if shape == "slot":
            sl = max(6.0, float(spec.get("length", 30.0)))
            sw = max(2.0, float(spec.get("width", 8.0)))
            span_axis = str(spec.get("span_axis") or "").lower().strip()
            if span_axis in ("horizontal", "full_x", "through_x"):
                span_axis = "x"
            elif span_axis in ("vertical", "full_y", "through_y"):
                span_axis = "y"
            if span_axis in ("x", "y") and action != "boss":
                # 贯通槽：横贯整件、两端开口。先用「超长跑道形」生成圆形端帽，再裁剪到工件边界，
                # 并给出贯穿中心线让 CAM 按真实槽宽两侧偏置走刀（不能只做中间一段！）
                if span_axis == "x":
                    sw = min(sw, max(2.0, ly - 2.0))
                    py = min(max(py, sw / 2.0 + 0.1), max(sw / 2.0 + 0.1, ly - sw / 2.0 - 0.1))
                    raw_poly = build_rotated_slot_polygon(lx / 2.0, py, lx + sw, sw, 0.0)
                    poly = _clip_polygon_to_rect(raw_poly, lx, ly)
                    stroke = [[0.0, round(py, 2), 0.0], [round(lx, 2), round(py, 2), 0.0]]
                    fx_costume, fy_costume = round(lx / 2.0, 2), round(py, 2)
                    fl_costume = round(lx, 2)
                else:
                    sw = min(sw, max(2.0, lx - 2.0))
                    px = min(max(px, sw / 2.0 + 0.1), max(sw / 2.0 + 0.1, lx - sw / 2.0 - 0.1))
                    raw_poly = build_rotated_slot_polygon(px, ly / 2.0, ly + sw, sw, 90.0)
                    poly = _clip_polygon_to_rect(raw_poly, lx, ly)
                    stroke = [[round(px, 2), 0.0, 0.0], [round(px, 2), round(ly, 2), 0.0]]
                    fx_costume, fy_costume = round(px, 2), round(ly / 2.0, 2)
                    fl_costume = round(ly, 2)
                created.append(
                    FeatureItem(
                        id=fid,
                        name=(base_name or ("X轴贯通槽" if span_axis == "x" else "Y轴贯通槽") + f" 宽{sw:g}") + suffix,
                        type="slot",
                        x=fx_costume,
                        y=fy_costume,
                        length=fl_costume,
                        width=round(sw, 2),
                        depth=round(min(lz, depth), 2),
                        through=depth >= lz - 0.3,
                        span_axis=span_axis,  # type: ignore[arg-type]
                        corner_radius=round(sw / 2.0, 2),
                        slot_strategy="linear_ramp",
                        polygon_points=poly,
                        engrave_strokes=[stroke],
                        notes=notes or f"{span_axis.upper()} 轴贯通槽：两端开口，横贯 {fl_costume:g}mm",
                    )
                )
                continue
            if abs(rot_deg % 180.0) > 1.0:
                pts = build_rotated_slot_polygon(px, py, sl, sw, rot_deg)
                rad = math.radians(rot_deg)
                half_c = max(0.5, (sl - sw) / 2.0)
                stroke = [
                    [round(px - half_c * math.cos(rad), 2), round(py - half_c * math.sin(rad), 2), 0.0],
                    [round(px + half_c * math.cos(rad), 2), round(py + half_c * math.sin(rad), 2), 0.0],
                ]
                created.append(
                    FeatureItem(
                        id=fid,
                        name=(base_name or f"斜直槽 {sl:g}×{sw:g}") + suffix,
                        type="slot",
                        x=px,
                        y=py,
                        length=round(sl, 2),
                        width=round(sw, 2),
                        depth=round(min(lz, depth), 2),
                        through=depth >= lz - 0.3,
                        corner_radius=round(sw / 2.0, 2),
                        polygon_points=pts,
                        engrave_strokes=[stroke],
                        notes=notes,
                    )
                )
            else:
                created.append(
                    FeatureItem(
                        id=fid,
                        name=(base_name or f"直槽 {sl:g}×{sw:g}") + suffix,
                        type="slot",
                        x=px,
                        y=py,
                        length=round(sl, 2),
                        width=round(sw, 2),
                        depth=round(min(lz, depth), 2),
                        through=depth >= lz - 0.3,
                        corner_radius=round(sw / 2.0, 2),
                        notes=notes,
                    )
                )
            continue

        # 默认 rect 矩形型腔或凸台
        rw = max(4.0, float(spec.get("length", 24.0)))
        rh = max(4.0, float(spec.get("width", 16.0)))
        cr = max(0.0, min(min(rw, rh) * 0.45, float(spec.get("corner_radius", 3.0))))
        if action == "boss":
            created.append(
                FeatureItem(
                    id=fid,
                    name=(base_name or f"矩形凸台 {rw:g}×{rh:g}") + suffix,
                    type="boss",
                    boss_shape="rect",
                    x=px,
                    y=py,
                    length=round(rw, 2),
                    width=round(rh, 2),
                    depth=round(depth, 2),
                    through=False,
                    corner_radius=round(cr, 2),
                    notes=notes,
                )
            )
        else:
            created.append(
                FeatureItem(
                    id=fid,
                    name=(base_name or f"矩形型腔 {rw:g}×{rh:g}") + suffix,
                    type="pocket",
                    x=px,
                    y=py,
                    length=round(rw, 2),
                    width=round(rh, 2),
                    depth=round(min(lz, depth), 2),
                    through=depth >= lz - 0.3,
                    corner_radius=round(cr, 2),
                    notes=notes,
                )
            )

    return created


def apply_atomic_operations(
    base_part: PartModel,
    operations: list[dict[str, Any]],
) -> tuple[PartModel, list[str]]:
    """
    在现有零件上执行结构化原子增量操作（不覆盖未涉及的圆角、毛坯模式、其它特征）：
    支持 op:
    - add_parametric: 通过参数化编译器添加特征/阵列
    - replace_by_type: 替换指定类型的旧特征再添加新特征（避免多孔叠加）
    - update_feature: 局部更新指定特征的尺寸/位置/相对偏移/倒角/螺纹
    - delete_feature: 按 id/name/type 精准删除特征
    - set_part_edges: 修改外圆角/局部外角圆角/顶边圆角/顶边斜角
    - set_part_dimensions: 修改零件长宽厚或材料，同时保持毛坯模式设置
    """
    part = base_part.model_copy(deep=True)
    part.has_body = True
    logs: list[str] = []

    for idx, op in enumerate(operations, start=1):
        if not isinstance(op, dict):
            continue
        kind = str(op.get("op") or "").lower()

        if kind == "set_part_dimensions":
            old_lx, old_ly, old_lz = part.length_x, part.width_y, part.thickness_z
            if op.get("length_x") is not None:
                part.length_x = max(12.0, round(float(op["length_x"]), 2))
            if op.get("width_y") is not None:
                part.width_y = max(12.0, round(float(op["width_y"]), 2))
            if op.get("thickness_z") is not None:
                part.thickness_z = max(3.0, round(float(op["thickness_z"]), 2))
            if op.get("material_id"):
                part.material_id = str(op["material_id"])
            # 尊重现有毛坯模式（若精料无毛坯则保持 stock === part；否则保留原有单边余量）
            if part.has_stock is False:
                part.stock_x = part.length_x
                part.stock_y = part.width_y
                part.stock_z = part.thickness_z
                part.stock_top_allowance = 0.0
            else:
                sx_pad = max(0.0, part.stock_x - old_lx)
                sy_pad = max(0.0, part.stock_y - old_ly)
                sz_pad = max(0.0, part.stock_z - old_lz)
                part.stock_x = round(part.length_x + sx_pad, 2)
                part.stock_y = round(part.width_y + sy_pad, 2)
                part.stock_z = round(part.thickness_z + sz_pad, 2)
            logs.append(f"已更新尺寸至 {part.length_x:g}×{part.width_y:g}×{part.thickness_z:g}mm")

        elif kind == "set_part_edges":
            if op.get("edge_fillet") is not None:
                part.edge_fillet = max(0.0, round(float(op["edge_fillet"]), 2))
                part.corner_fillets = {}
            if isinstance(op.get("corner_fillets"), dict):
                merged = dict(part.corner_fillets or {})
                for k, v in op["corner_fillets"].items():
                    if k in ("fl", "fr", "br", "bl"):
                        merged[k] = max(0.0, round(float(v), 2))
                part.corner_fillets = merged
            if op.get("top_fillet") is not None:
                part.top_fillet = max(0.0, round(float(op["top_fillet"]), 2))
                part.top_edge_fillets = {}
                if part.top_fillet > 0.15:
                    part.edge_chamfer = 0.0
                    part.edge_chamfers = {}
            if isinstance(op.get("top_edge_fillets"), dict):
                merged_tef = dict(part.top_edge_fillets or {})
                for k, v in op["top_edge_fillets"].items():
                    if k in ("top_front", "top_back", "top_left", "top_right"):
                        merged_tef[k] = max(0.0, round(float(v), 2))
                part.top_edge_fillets = merged_tef
            if op.get("edge_chamfer") is not None:
                part.edge_chamfer = max(0.0, round(float(op["edge_chamfer"]), 2))
                part.edge_chamfers = {}
                if part.edge_chamfer > 0.15:
                    part.top_fillet = 0.0
                    part.top_edge_fillets = {}
            logs.append("已原子更新零件倒圆角/倒斜角")

        elif kind in ("add_parametric", "replace_by_type"):
            spec = op.get("spec") if isinstance(op.get("spec"), dict) else op
            new_feats = compile_parametric_spec(spec, part, id_prefix=f"f_op{idx}")
            _ptid = op.get("preferred_tool_id") or (spec.get("preferred_tool_id") if isinstance(spec, dict) else None)
            if _ptid:
                for _nf in new_feats:
                    _nf.preferred_tool_id = str(_ptid).strip()
            if kind == "replace_by_type":
                rep_types = set(op.get("replace_types") or [])
                if not rep_types and new_feats:
                    rep_types = {f.type for f in new_feats}
                part.features = [f for f in part.features if f.type not in rep_types]
            part.features.extend(new_feats)
            logs.append(f"已精确生成 {len(new_feats)} 个参数化特征")

        elif kind == "update_feature":
            fid = str(op.get("feature_id") or "")
            fname = str(op.get("feature_name") or "")
            target_type = str(op.get("feature_type") or "")
            matched = 0
            for f in part.features:
                if fid and f.id != fid:
                    continue
                if not fid and fname and fname not in f.name:
                    continue
                if not fid and not fname and target_type and f.type != target_type:
                    continue
                dx = float(op.get("dx", 0.0) or 0.0)
                dy = float(op.get("dy", 0.0) or 0.0)
                if op.get("x") is not None:
                    dx = float(op["x"]) - f.x
                if op.get("y") is not None:
                    dy = float(op["y"]) - f.y
                if abs(dx) > 1e-4 or abs(dy) > 1e-4:
                    f.x = round(f.x + dx, 2)
                    f.y = round(f.y + dy, 2)
                    if f.polygon_points:
                        f.polygon_points = [[round(pt[0] + dx, 2), round(pt[1] + dy, 2)] for pt in f.polygon_points]
                    if f.engrave_strokes:
                        f.engrave_strokes = [
                            [[round(pt[0] + dx, 2), round(pt[1] + dy, 2), pt[2]] for pt in stroke]
                            for stroke in f.engrave_strokes
                        ]
                if op.get("diameter") is not None:
                    f.diameter = max(1.0, round(float(op["diameter"]), 2))
                if op.get("depth") is not None:
                    f.depth = max(0.1, round(float(op["depth"]), 2))
                    f.through = f.depth >= part.thickness_z - 0.4
                if op.get("through") is not None:
                    f.through = bool(op["through"])
                    if f.through:
                        f.depth = part.thickness_z
                if op.get("chamfer") is not None:
                    f.chamfer = max(0.0, round(float(op["chamfer"]), 2))
                if op.get("top_fillet") is not None:
                    f.top_fillet = max(0.0, round(float(op["top_fillet"]), 2))
                if op.get("bottom_chamfer") is not None:
                    f.bottom_chamfer = max(0.0, round(float(op["bottom_chamfer"]), 2))
                if op.get("bottom_fillet") is not None:
                    f.bottom_fillet = max(0.0, round(float(op["bottom_fillet"]), 2))
                if op.get("thread_spec") is not None:
                    ts = str(op["thread_spec"]).upper().strip()
                    f.thread_spec = ts if ts in METRIC_TAP_DRILL_MM else None
                    if f.thread_spec:
                        f.diameter = METRIC_TAP_DRILL_MM[f.thread_spec]
                if op.get("parent_id") is not None:
                    f.parent_id = (str(op["parent_id"]).strip() or None)
                if op.get("link_position") is not None:
                    f.link_position = bool(op["link_position"])
                if op.get("link_diameter") is not None:
                    f.link_diameter = bool(op["link_diameter"])
                if op.get("length") is not None:
                    f.length = max(0.5, round(float(op["length"]), 2))
                if op.get("width") is not None:
                    f.width = max(0.5, round(float(op["width"]), 2))
                if op.get("corner_radius") is not None:
                    f.corner_radius = max(0.0, round(float(op["corner_radius"]), 2))
                if op.get("hole_strategy") in ("auto", "peck_drill", "helical_bore"):
                    f.hole_strategy = op["hole_strategy"]
                if op.get("cut_direction") in ("auto", "climb", "conventional"):
                    f.cut_direction = op["cut_direction"]
                if op.get("slot_strategy") in ("auto", "trochoidal", "linear_ramp"):
                    f.slot_strategy = op["slot_strategy"]
                if op.get("preferred_tool_id") is not None:
                    f.preferred_tool_id = str(op["preferred_tool_id"]).strip() or None
                for _bf in ("anti_witness_mark", "spring_pass", "use_cutter_comp", "enabled"):
                    if op.get(_bf) is not None:
                        setattr(f, _bf, bool(op[_bf]))
                if op.get("engrave_text") is not None:
                    f.engrave_text = str(op["engrave_text"])
                if op.get("engrave_font_size") is not None:
                    f.engrave_font_size = max(3.0, round(float(op["engrave_font_size"]), 2))
                matched += 1
            if matched:
                logs.append(f"已局部更新 {matched} 个特征")

        elif kind == "delete_feature":
            fid = str(op.get("feature_id") or "")
            fname = str(op.get("feature_name") or "")
            target_type = str(op.get("feature_type") or "")
            before = len(part.features)
            if fid:
                part.features = [f for f in part.features if f.id != fid]
            elif fname:
                part.features = [f for f in part.features if fname not in f.name]
            elif target_type:
                part.features = [f for f in part.features if f.type != target_type]
            removed = before - len(part.features)
            if removed:
                logs.append(f"已移除 {removed} 个特征")

        elif kind in ("duplicate_feature", "array_feature", "mirror_feature"):
            # 复制 / 线性阵列 / 镜像现有特征（AI 建模缺失的常用操作）
            fid = str(op.get("feature_id") or "")
            src = next((f for f in part.features if f.id == fid), None)
            if src is None:
                continue
            count = max(1, min(20, int(op.get("count", 2) if kind != "duplicate_feature" else 1)))
            if kind == "mirror_feature":
                axis = str(op.get("axis") or "x").lower()
                count = 1
            copies: list[FeatureItem] = []
            for ci in range(1, count + 1):
                if kind == "duplicate_feature":
                    dx = float(op.get("dx", 12.0)); dy = float(op.get("dy", 0.0))
                    nx, ny = src.x + dx, src.y + dy
                elif kind == "array_feature":
                    dx = float(op.get("dx", 0.0)); dy = float(op.get("dy", 0.0))
                    if op.get("spacing") is not None:
                        ang = math.radians(float(op.get("angle_deg", 0.0)))
                        sp = float(op["spacing"])
                        dx, dy = sp * math.cos(ang), sp * math.sin(ang)
                    nx, ny = src.x + dx * ci, src.y + dy * ci
                else:
                    axis = str(op.get("axis") or "x").lower()
                    nx = part.length_x - src.x if axis in ("x", "both") else src.x
                    ny = part.width_y - src.y if axis in ("y", "both") else src.y
                cp = src.model_copy(deep=True)
                cp.id = f"{src.id}_{kind[:3]}{ci}"
                cp.name = f"{src.name} 副本{ci}"
                if cp.polygon_points:
                    if kind == "mirror_feature":
                        axis = str(op.get("axis") or "x").lower()
                        cp.polygon_points = [[round((part.length_x - q[0]) if axis in ("x", "both") else q[0], 2), round((part.width_y - q[1]) if axis in ("y", "both") else q[1], 2)] for q in cp.polygon_points]
                    else:
                        cp.polygon_points = [[round(q[0] + (nx - src.x), 2), round(q[1] + (ny - src.y), 2)] for q in cp.polygon_points]
                if cp.engrave_strokes:
                    if kind == "mirror_feature":
                        axis = str(op.get("axis") or "x").lower()
                        cp.engrave_strokes = [[[round((part.length_x - q[0]) if axis in ("x", "both") else q[0], 2), round((part.width_y - q[1]) if axis in ("y", "both") else q[1], 2), q[2]] for q in st] for st in cp.engrave_strokes]
                    else:
                        cp.engrave_strokes = [[[round(q[0] + (nx - src.x), 2), round(q[1] + (ny - src.y), 2), q[2]] for q in st] for st in cp.engrave_strokes]
                cp.x, cp.y = round(nx, 2), round(ny, 2)
                copies.append(cp)
            part.features.extend(copies)
            logs.append(f"已生成 {len(copies)} 个「{src.name}」副本")

        elif kind == "boolean_features":
            try:
                from app.services.boolean_ops import boolean_combine
                part, _bn = boolean_combine(part, str(op.get("target_id") or ""), str(op.get("tool_id") or ""), str(op.get("mode") or "union"))
                logs.extend(_bn)
            except Exception as _be:  # noqa: BLE001
                logs.append(f"布尔失败: {_be}")

        elif kind == "add_sketch_constraint":
            kk = str(op.get("kind") or "")
            aa = str(op.get("a") or "")
            bb = op.get("b")
            if kk in ("horizontal", "vertical", "parallel", "perpendicular", "equal_length", "concentric", "coincident", "tangent") and aa:
                cid = str(op.get("id") or f"sc_{len(part.sketch_constraints) + 1}")
                part.sketch_constraints = list(part.sketch_constraints) + [
                    SketchConstraint(id=cid, kind=kk, a=aa, b=str(bb) if bb else None)
                ]
                logs.append(f"已加草图约束 {kk}（{aa}" + (f" ↔ {bb})" if bb else "）"))
            else:
                logs.append("add_sketch_constraint 参数不合法")

    return part, logs


def verify_and_repair_part_consistency(
    part: PartModel,
    summary: str = "",
    user_prompt: str = "",
) -> tuple[PartModel, list[str]]:
    """
    言行一致守门员（Anti-Hallucination & Geometric Consistency Verifier）：
    在 AI 结果返回前端前，交叉核验“AI 摘要/用户指令”与“实际 PartModel 几何”，自动修补遗漏或退化的几何字段：
    1. 声明了正多边形（六角/五边/八边/三角）但特征缺 polygon_points -> 确定性补全精确顶点；
    2. 声明了公制螺纹（M3~M12）但孔缺 thread_spec 或底孔径不符 -> 自动补齐国标底孔与螺纹规格；
    3. 声明了顶边圆角/外圆角但对应字段仍为 0 -> 自动从描述回补；
    4. 声明了通孔但 through=False 且深度不足 -> 自动修正；
    5. 保护凸台 polygon_points 与 boss_shape="polygon" 一致。
    """
    repairs: list[str] = []
    combined_text = f"{summary} {user_prompt}"

    # 1. 多边形防退化核验：若摘要或指令明确要求正多边形，检查所有 pocket/boss 是否真的带 polygon_points
    claimed_sides = infer_regular_polygon_sides(summary) or infer_regular_polygon_sides(user_prompt)
    if claimed_sides:
        for f in part.features:
            if f.type in ("pocket", "boss") and len(f.polygon_points) < 3:
                # 若特征名本身提到多边形，或它就是本轮新建的等宽高方形特征，自动升级为精确正 N 边形
                own_sides = infer_regular_polygon_sides(f"{f.name} {f.notes}") or (
                    claimed_sides if abs((f.length or 0) - (f.width or 0)) < 1.0 else None
                )
                if own_sides:
                    dia = max(4.0, float(f.diameter or f.length or f.width or 20.0))
                    f.length = round(dia, 2)
                    f.width = round(dia, 2)
                    f.corner_radius = 0.0
                    f.polygon_points = build_regular_polygon_points(f.x, f.y, dia / 2.0, own_sides)
                    if f.type == "boss":
                        f.boss_shape = "polygon"
                    repairs.append(f"一致核验已将「{f.name}」补全为精确正{own_sides}边形顶点")

    # 2. 公制螺纹防漏检核验（如摘要说“M6螺纹孔”但模型只给了普通圆孔）
    m_thread = re.search(r"\b(M(?:3|4|5|6|8|10|12))\b", combined_text, re.IGNORECASE)
    if m_thread and any(k in combined_text for k in ("螺纹", "攻丝", "牙孔", "tap")):
        ts = m_thread.group(1).upper()
        for f in part.features:
            if f.type == "hole" and not f.thread_spec and (ts in f.name.upper() or "螺纹" in f.name or "攻丝" in f.name):
                f.thread_spec = ts
                f.diameter = METRIC_TAP_DRILL_MM[ts]
                repairs.append(f"一致核验已为「{f.name}」补全 {ts} 螺纹与 Ø{f.diameter:g} 国标底孔")

    # 3. 顶边圆润圆角防漏检核验（摘要明确声称“顶边R3圆角”但 top_fillet 仍为 0）
    if any(k in summary for k in ("顶边", "顶部四边", "顶面四边")) and "圆角" in summary:
        if part.top_fillet <= 0.15 and not any(v > 0.15 for v in (part.top_edge_fillets or {}).values()):
            rm = re.search(r"[Rr]\s*(\d+(?:\.\d+)?)", summary)
            if rm:
                part.top_fillet = min(6.0, max(0.5, float(rm.group(1))))
                repairs.append(f"一致核验已回补顶边圆润圆角 R{part.top_fillet:g}")

    # 4. 凸台与多边形类型一致性
    for f in part.features:
        if f.type == "boss" and len(f.polygon_points) >= 3 and f.boss_shape != "polygon":
            f.boss_shape = "polygon"
            repairs.append(f"已同步凸台「{f.name}」为多边形实体模式")

    # 5. 方阵孔位自检：用户说「31×31 方阵 / 孔距」但 4 个同径孔排成一条线 → 自动重排成 2×2 方阵
    if re.search(r"方阵|方形|正方形|孔距", combined_text):
        _sqm = re.search(r"(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)", combined_text)
        if _sqm:
            _sqdx, _sqdy = float(_sqm.group(1)), float(_sqm.group(2))
            if _sqdx >= 3 and _sqdy >= 3:
                from collections import defaultdict as _dd2
                _hgrp: dict[float, list] = _dd2(list)
                for _hf in part.features:
                    if _hf.type == "hole" and _hf.enabled:
                        _hgrp[round(_hf.diameter or 0.0, 1)].append(_hf)
                for _dia, _grp in _hgrp.items():
                    if len(_grp) != 4:
                        continue
                    _xs = sorted({round(h.x, 1) for h in _grp})
                    _ys = sorted({round(h.y, 1) for h in _grp})
                    if len(_xs) < 2 or len(_ys) < 2:
                        _cx = sum(h.x for h in _grp) / 4.0
                        _cy = sum(h.y for h in _grp) / 4.0
                        _pos = [
                            (_cx - _sqdx / 2.0, _cy - _sqdy / 2.0),
                            (_cx + _sqdx / 2.0, _cy - _sqdy / 2.0),
                            (_cx - _sqdx / 2.0, _cy + _sqdy / 2.0),
                            (_cx + _sqdx / 2.0, _cy + _sqdy / 2.0),
                        ]
                        for _h, (_px, _py) in zip(sorted(_grp, key=lambda q: (round(q.x, 1), round(q.y, 1))), _pos):
                            _h.x = round(_px, 2)
                            _h.y = round(_py, 2)
                        repairs.append(f"方阵自检：4 个 Ø{_dia:g} 孔原排成一条线 → 已重排成 {_sqdx:g}×{_sqdy:g} 方阵")
                    break

    # 6. 正反面 / 底面通孔倒角一致性补全（防 AI 嘴上说正反面倒角却只写了正面 chamfer）
    _cancel_bevel = bool(re.search(r"取消|去掉|删掉|不要|清零|归零", user_prompt or ""))
    _want_both_sides = bool(re.search(r"正反面|正反两面|双面|两面|上下两面|上下都", combined_text))
    _want_bottom_side = _want_both_sides or bool(re.search(r"底面|反面|背面|底部", combined_text))
    _want_bevel = bool(re.search(r"倒角|倒斜角|倒圆角|倒\s*[CcRr]\s*\d|去毛刺", combined_text))
    if _want_bevel and _want_bottom_side and not _cancel_bevel:
        _synced_cnt = 0
        for _hf in part.features:
            if not _hf.enabled or _hf.type != "hole":
                continue
            _is_thru = bool(_hf.through) or (_hf.depth >= part.thickness_z - 0.15)
            if not _is_thru:
                continue
            if _hf.chamfer > 0.15 and _hf.bottom_chamfer <= 0.15:
                _hf.bottom_chamfer = _hf.chamfer
                _synced_cnt += 1
            elif _hf.top_fillet > 0.15 and _hf.bottom_fillet <= 0.15:
                _hf.bottom_fillet = _hf.top_fillet
                _synced_cnt += 1
        if _synced_cnt > 0:
            repairs.append(f"一致核验已为 {_synced_cnt} 个通孔同步补齐底面（反面）倒角")

    return part, repairs
