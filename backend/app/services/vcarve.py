"""V-Carve 变深雕刻核心算法（基于轮廓内缩距离场近似中轴变深）。

原理：
- 对于任意闭合雕刻轮廓（文字/徽标/花纹）和 V 型雕刻刀（顶角 angle_deg，常用 60° / 90°）：
  刀心点 (x, y) 若恰好切到轮廓两侧边界，其切深满足：
    depth = min(max_depth, dist_to_boundary / tan(angle_deg / 2))
- 在笔画变窄 / 尖角处 dist_to_boundary → 0，刀具自动抬起收尖（尖角清角质感），
  在笔画宽处自动压深，相比等深轮廓刻字显著更接近 Fusion / ArtCAM / Vectric。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from shapely.geometry import Point, Polygon

from app.services.arc_sampling import round_quad_segs


@dataclass
class VCarvePoint:
    x: float
    y: float
    z: float  # 负值（0 为工件顶面）
    clearance: float  # 到最近轮廓边界的距离（mm）


def vcarve_depth_for_clearance(clearance_mm: float, angle_deg: float = 60.0, max_depth_mm: float = 3.0) -> float:
    """根据到边界最小距离、V 刀顶角和最大允许切深，返回切深（正数 mm）。"""
    c = max(0.0, float(clearance_mm))
    half_rad = math.radians(max(10.0, min(160.0, float(angle_deg))) / 2.0)
    raw = c / max(math.tan(half_rad), 1e-6)
    return min(max(0.05, float(max_depth_mm)), raw)


def generate_vcarve_medial_passes(
    outer: list[tuple[float, float]],
    angle_deg: float = 60.0,
    max_depth_mm: float = 3.0,
    step_mm: float = 0.25,
    holes: list[list[tuple[float, float]]] | None = None,
) -> list[list[VCarvePoint]]:
    """生成多级等距内缩的 V-Carve 变深雕刻路径（每条路径携带精确 (x, y, z)）。"""
    if len(outer) < 3:
        return []
    poly = Polygon(outer, holes=holes or None)
    if not poly.is_valid:
        poly = poly.buffer(0)
    if poly.is_empty or poly.area < 1e-4:
        return []

    boundary = poly.boundary
    half_rad = math.radians(max(10.0, min(160.0, float(angle_deg))) / 2.0)
    max_clearance = max(0.1, float(max_depth_mm) * math.tan(half_rad))
    step = max(0.08, float(step_mm))

    passes: list[list[VCarvePoint]] = []
    # 从外层浅切逐圈向内逼近中轴深切，兼顾尖角清角与负荷控制
    dist = step * 0.5
    max_rings = 64
    for _ in range(max_rings):
        eroded = poly.buffer(-dist, join_style="round", quad_segs=round_quad_segs(dist))
        if eroded.is_empty or eroded.area < 1e-4:
            break
        geoms = [g for g in (list(eroded.geoms) if hasattr(eroded, "geoms") else [eroded]) if g.geom_type == "Polygon" and not g.is_empty]
        for g in geoms:
            ring_coords = list(g.exterior.coords)
            pts: list[VCarvePoint] = []
            for x, y in ring_coords:
                d_edge = float(boundary.distance(Point(x, y)))
                dep = vcarve_depth_for_clearance(d_edge, angle_deg=angle_deg, max_depth_mm=max_depth_mm)
                pts.append(VCarvePoint(x=round(float(x), 3), y=round(float(y), 3), z=round(-dep, 3), clearance=round(d_edge, 3)))
            if len(pts) >= 2:
                passes.append(pts)
        if dist >= max_clearance:
            break
        dist += step

    return passes
