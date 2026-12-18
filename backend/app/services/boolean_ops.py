"""通用布尔（v1）：用 Shapely 对两个「多边形/矩形」特征做 并集 / 差集 / 交集。

bolean 结果写成一个 pocket（切割体）特征（polygon_points）。
"""
from __future__ import annotations

from app.models.schemas import FeatureItem, PartModel
from app.services.arc_sampling import round_quad_segs


def _polygon_of(f: FeatureItem):
    try:
        from shapely.geometry import Polygon
        from shapely.validation import make_valid
    except Exception:
        return None
    try:
        if f.polygon_points and len(f.polygon_points) >= 3:
            g = Polygon([(float(p[0]), float(p[1])) for p in f.polygon_points])
        elif f.type in ("pocket", "slot", "boss", "contour") and f.length and f.width:
            w, h = float(f.length), float(f.width)
            x0, y0 = float(f.x) - w / 2.0, float(f.y) - h / 2.0
            g = Polygon([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)])
        elif f.type == "hole" and f.diameter:
            from shapely.geometry import Point
            # 圆按弦高 ≤0.01mm 自适应（旧固定 96 段：大圆布尔后 polygon_points 有锯齿）
            _rr = float(f.diameter) / 2.0
            g = Point(float(f.x), float(f.y)).buffer(_rr, resolution=round_quad_segs(_rr))
        else:
            return None
        if not g.is_valid:
            g = make_valid(g)
        return g
    except Exception:
        return None


def boolean_combine(part: PartModel, target_id: str, tool_id: str, mode: str = "union"):
    """mode: union(并) | difference(目标-工具) | intersect(交)。返回 (新 part, 说明列表)。"""
    out = part.model_copy(deep=True)
    ids = {f.id for f in out.features}
    if target_id not in ids or tool_id not in ids:
        return out, ["布尔：找不到特征 id"]
    tf = next(f for f in out.features if f.id == target_id)
    tl = next(f for f in out.features if f.id == tool_id)
    g1, g2 = _polygon_of(tf), _polygon_of(tl)
    if g1 is None or g2 is None:
        return out, ["布尔：这两个特征不是多边形/矩形/圆范围，无法布尔"]
    try:
        if mode == "union": g = g1.union(g2)
        elif mode == "difference": g = g1.difference(g2)
        elif mode == "intersect": g = g1.intersection(g2)
        else: return out, [f"布尔：未知模式 {mode}"]
    except Exception as e:
        return out, [f"布尔失败: {e}"]
    if g.is_empty:
        return out, ["布尔：结果为空"]
    holes = 0
    if g.geom_type == "MultiPolygon":
        g = max(g.geoms, key=lambda p: p.area)
        holes += 1
    if getattr(g, "interiors", None):
        holes = len(list(g.interiors))
    pts = [[round(float(x), 3), round(float(y), 3)] for x, y in list(g.exterior.coords)[:-1]]
    if len(pts) < 3:
        return out, ["布尔：结果轮廓点不足"]
    tf.polygon_points = pts
    tf.corner_radius = 0.0
    tf.length = round(float(g.bounds[2] - g.bounds[0]), 3)
    tf.width = round(float(g.bounds[3] - g.bounds[1]), 3)
    tf.x = round((g.bounds[0] + g.bounds[2]) / 2.0, 3)
    tf.y = round((g.bounds[1] + g.bounds[3]) / 2.0, 3)
    out.features = [f for f in out.features if f.id != tool_id]
    notes = [f"布尔 {mode}：{target_id} ← {tool_id} → {len(pts)} 点多边形"]
    if holes:
        notes.append(f"布尔结果有 {holes} 个内孔（v1 只取外轮廓）")
    return out, notes
