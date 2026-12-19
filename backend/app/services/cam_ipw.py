"""IPW（In-Process Workpiece）毛坯残料追踪器。

商业 CAM（Fusion 360 / UG NX / PowerMill）的核心优势是「工序之间知道上一把刀切走了多少料」。
本模块提供基于 Shapely 的 2D/分层毛坯残料追踪：
- 记录每道工序的实际刀具扫掠区域（扣除到对应层的 `removed` 集合）；
- 精确计算任意目标型腔/槽的剩余未切残料多边形（`rest_regions`）与清除率；
- 自动判定是否需要触发「二次开粗（Rest Machining）」并输出可供小刀清角/清残的精确轮廓列表。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union

from app.models.schemas import ToolpathSegment
from app.services.arc_sampling import round_quad_segs


@dataclass
class RestMachiningReport:
    target_area_mm2: float
    removed_area_mm2: float
    remaining_area_mm2: float
    clearance_ratio: float
    needs_rest_rough: bool
    rest_regions: list[dict]  # [{"outer": [[x,y],...], "holes": [[[x,y],...]], "area": float}]


def _segment_to_swept_poly(seg: ToolpathSegment, tool_r: float) -> Polygon | None:
    if seg.kind == "rapid" or tool_r <= 0.0:
        return None
    q = max(4, min(24, round_quad_segs(tool_r)))
    if seg.kind in ("arc_cw", "arc_ccw"):
        cx = seg.x1 + float(seg.i or 0.0)
        cy = seg.y1 + float(seg.j or 0.0)
        rad = math.hypot(seg.x1 - cx, seg.y1 - cy)
        if rad < 1e-6:
            return None
        a1 = math.atan2(seg.y1 - cy, seg.x1 - cx)
        a2 = math.atan2(seg.y2 - cy, seg.x2 - cx)
        if seg.kind == "arc_ccw":
            while a2 <= a1:
                a2 += 2.0 * math.pi
        else:
            while a2 >= a1:
                a2 -= 2.0 * math.pi
        n = max(8, min(64, int(math.ceil(abs(a2 - a1) / (math.pi / 12.0)))))
        pts = [(cx + rad * math.cos(a1 + (a2 - a1) * k / n), cy + rad * math.sin(a1 + (a2 - a1) * k / n)) for k in range(n + 1)]
        return LineString(pts).buffer(tool_r, quad_segs=q)
    if abs(seg.x2 - seg.x1) < 1e-4 and abs(seg.y2 - seg.y1) < 1e-4:
        return LineString([(seg.x1, seg.y1), (seg.x1 + 1e-4, seg.y1)]).buffer(tool_r, quad_segs=q)
    return LineString([(seg.x1, seg.y1), (seg.x2, seg.y2)]).buffer(tool_r, quad_segs=q)


class IPWTracker:
    """按 2D 平面维护毛坯已切除区域（支持按层 Z 过滤与二次开粗区域提取）。"""

    def __init__(self, stock_min_x: float, stock_min_y: float, stock_max_x: float, stock_max_y: float) -> None:
        self.stock_poly = box(stock_min_x, stock_min_y, stock_max_x, stock_max_y)
        self._removed_shapes: list[Polygon] = []

    def record_segments(self, segments: list[ToolpathSegment], tool_diameter: float, max_z: float | None = None) -> int:
        """记录一道工序的扫掠切削区域。按 XY 去重以加速多层铣削。"""
        r = float(tool_diameter) / 2.0
        if r <= 0:
            return 0
        seen: set[tuple] = set()
        added = 0
        for s in segments:
            if s.kind == "rapid":
                continue
            if max_z is not None and min(s.z1, s.z2) > max_z + 1e-4:
                continue
            p1 = (round(s.x1, 3), round(s.y1, 3))
            p2 = (round(s.x2, 3), round(s.y2, 3))
            if s.kind in ("arc_cw", "arc_ccw"):
                key = (s.kind, p1, p2, round(float(s.i or 0.0), 3), round(float(s.j or 0.0), 3))
            else:
                key = (p1, p2) if p1 <= p2 else (p2, p1)
            if key in seen:
                continue
            seen.add(key)
            poly = _segment_to_swept_poly(s, r)
            if poly is not None and not poly.is_empty:
                self._removed_shapes.append(poly)
                added += 1
        return added

    def removed_union(self) -> Polygon:
        if not self._removed_shapes:
            return Polygon()
        merged = unary_union(self._removed_shapes)
        if len(self._removed_shapes) > 1:
            self._removed_shapes = [merged]
        return merged

    def inspect_target(
        self,
        outer: list[tuple[float, float]],
        holes: list[list[tuple[float, float]]] | None = None,
        min_rest_area_mm2: float = 0.5,
    ) -> RestMachiningReport:
        """检查目标型腔/槽相对于当前 IPW 的残料分布与二次开粗需求。"""
        target = Polygon(outer, holes=holes or None)
        if not target.is_valid:
            target = target.buffer(0)
        if target.is_empty or target.area < 1e-6:
            return RestMachiningReport(0.0, 0.0, 0.0, 1.0, False, [])

        rem = self.removed_union()
        rest = target if rem.is_empty else target.difference(rem)
        rem_area = float(rest.area) if not rest.is_empty else 0.0
        t_area = float(target.area)
        cut_area = max(0.0, t_area - rem_area)
        ratio = cut_area / t_area if t_area > 1e-9 else 1.0

        regions: list[dict] = []
        if not rest.is_empty:
            geoms = list(rest.geoms) if hasattr(rest, "geoms") else [rest]
            for g in geoms:
                if g.geom_type != "Polygon" or g.area < min_rest_area_mm2:
                    continue
                regions.append({
                    "outer": [[round(float(x), 3), round(float(y), 3)] for x, y in list(g.exterior.coords)[:-1]],
                    "holes": [
                        [[round(float(x), 3), round(float(y), 3)] for x, y in list(ring.coords)[:-1]]
                        for ring in g.interiors
                        if len(ring.coords) >= 4
                    ],
                    "area": round(float(g.area), 3),
                })
            regions.sort(key=lambda r: r["area"], reverse=True)

        return RestMachiningReport(
            target_area_mm2=round(t_area, 3),
            removed_area_mm2=round(cut_area, 3),
            remaining_area_mm2=round(rem_area, 3),
            clearance_ratio=round(ratio, 4),
            needs_rest_rough=bool(regions),
            rest_regions=regions,
        )
