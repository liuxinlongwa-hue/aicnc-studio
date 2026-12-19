"""sketch_clipped 圆形 pocket 内尖角清残料回归（轮廓 offset 环清除 / 刀路不越界）。"""
from __future__ import annotations

import math
import unittest

from fastapi.testclient import TestClient
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from app.main import app


def _part(features: list[dict]) -> dict:
    return {
        "id": "p_clip", "name": "超边圆型腔回归", "source": "preset",
        "length_x": 100, "width_y": 80, "thickness_z": 20,
        "stock_x": 104, "stock_y": 84, "stock_z": 21.5, "stock_top_allowance": 1,
        "origin_mode": "top_center", "material_id": "a3_steel",
        "dimensions_verified": True, "features": features,
    }


def _swept_cover(segs: list[dict], tool_r: float):
    """切削段扫掠面积（先按 XY 去重 + 逐段 buffer 再 union_all，避免多层重叠线网让 GEOS 爆内存）。"""
    seen: set[tuple] = set()
    buffered = []
    for s in segs:
        if s["kind"] in ("cut", "plunge", "helix"):
            p1 = (round(s["x1"], 3), round(s["y1"], 3))
            p2 = (round(s["x2"], 3), round(s["y2"], 3))
            if p1 == p2:
                continue
            key = (p1, p2) if p1 <= p2 else (p2, p1)
            if key in seen:
                continue
            seen.add(key)
            buffered.append(LineString([p1, p2]).buffer(tool_r, quad_segs=12))
        elif s["kind"] in ("arc_cw", "arc_ccw"):
            key = (
                s["kind"],
                round(s["x1"], 3), round(s["y1"], 3),
                round(s["x2"], 3), round(s["y2"], 3),
                round(s.get("i") or 0.0, 3), round(s.get("j") or 0.0, 3),
            )
            if key in seen:
                continue
            seen.add(key)
            cx = s["x1"] + (s.get("i") or 0)
            cy = s["y1"] + (s.get("j") or 0)
            rad = math.hypot(s["x1"] - cx, s["y1"] - cy)
            a1 = math.atan2(s["y1"] - cy, s["x1"] - cx)
            a2 = math.atan2(s["y2"] - cy, s["x2"] - cx)
            if s["kind"] == "arc_ccw":
                while a2 <= a1:
                    a2 += 2 * math.pi
            else:
                while a2 >= a1:
                    a2 -= 2 * math.pi
            buffered.append(LineString([
                (cx + rad * math.cos(a1 + (a2 - a1) * k / 24),
                 cy + rad * math.sin(a1 + (a2 - a1) * k / 24)) for k in range(25)
            ]).buffer(tool_r, quad_segs=12))
    return unary_union(buffered)


class TestClippedCirclePocketCorner(unittest.TestCase):
    def test_clipped_circle_pocket_corner_residual_below_half_mm2(self) -> None:
        # 圆 pocket 跨工件右边界（完整圆 polygon_points + sketch_clipped）→ 裁后轮廓是带两个内尖角的圆缺。
        # 旧版把裁剪直边当墙做 buffer(-刀半径)：圆弧与边界相交的内尖角刀半径进不去 → 留 4.3mm² 残料。
        cx, cy, rad = 89.0, 50.0, 24.0
        circle = [[round(cx + rad * math.cos(2 * math.pi * i / 64), 3),
                   round(cy + rad * math.sin(2 * math.pi * i / 64), 3)] for i in range(64)]
        part = _part([
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
             "length": 100, "width": 80, "depth": 1},
            {"id": "f_clip", "name": "超边圆", "type": "pocket", "x": cx, "y": cy,
             "length": 48, "width": 48, "depth": 8, "corner_radius": 0,
             "polygon_points": circle, "sketch_clipped": True, "enabled": True},
        ])
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        op = next(o for o in res["operations"] if o["feature_id"] == "f_clip")
        self.assertFalse(op.get("skipped"))
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"]]
        cut = [s for s in segs if s["kind"] in ("cut", "arc_ccw", "arc_cw", "plunge", "helix")]
        self.assertTrue(cut)

        # 1) 刀心 x/y 不许越出工件边界（top_center：x∈[-50,50], y∈[-40,40]）→ 也不许再走完整圆。
        xs = [s["x1"] for s in cut] + [s["x2"] for s in cut]
        ys = [s["y1"] for s in cut] + [s["y2"] for s in cut]
        self.assertGreaterEqual(min(xs), -50.05, f"刀心 x 越出工件左边界: {min(xs)}")
        self.assertLessEqual(max(xs), 50.05, f"刀心 x 越出工件右边界（不许走完整圆）: {max(xs)}")
        self.assertGreaterEqual(min(ys), -40.05, f"刀心 y 越出工件下边界: {min(ys)}")
        self.assertLessEqual(max(ys), 40.05, f"刀心 y 越出工件上边界: {max(ys)}")
        # 应到边界为止（不能为了不越界而整体缩太狠）
        self.assertGreater(max(xs), 49.5, "刀心应走到工件边界为止")

        # 2) 刀路面积 vs 裁剪后 polygon：内尖角残料 < 0.5 mm²
        target = Polygon([(x - 50.0, y - 40.0) for x, y in circle]).intersection(box(-50, -40, 50, 40))
        cover = _swept_cover(cut, op["tool_diameter"] / 2.0)
        residual = target.difference(cover).area
        self.assertLess(residual, 0.5, f"内尖角残料 {residual:.2f} mm² 未清掉（应 < 0.5）")

        # 3) 旧版内尖角残料区（local (49.0,-11.0) 附近 ~2.1mm²）必须被刀路覆盖
        self.assertTrue(cover.covers(Point(49.0, -11.0)), "内尖角残料区仍未被刀路覆盖")

    def test_clipped_circle_pocket_adaptive_strategy_residual_below_one_mm2(self) -> None:
        # pocket_strategy='adaptive'（摆线）原先把 _ad_poly.buffer(-(r+wall)) 当刀心许可区，
        # 裁剪直边被当成刀壁 → 圆弧与工件边界相交的内尖角刀心进不去 → 残料 4.30 mm²。
        # 现在 adaptive 分支同样并上「工件矩形 − (工件矩形 − 型腔).buffer(刀半径)」许可区：
        # 刀心可到边界为止（不越界），把内尖角残料清掉。
        cx, cy, rad = 89.0, 50.0, 24.0
        circle = [[round(cx + rad * math.cos(2 * math.pi * i / 64), 3),
                   round(cy + rad * math.sin(2 * math.pi * i / 64), 3)] for i in range(64)]
        part = _part([
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
             "length": 100, "width": 80, "depth": 1},
            {"id": "f_clip", "name": "超边圆", "type": "pocket", "x": cx, "y": cy,
             "length": 48, "width": 48, "depth": 8, "corner_radius": 0,
             "polygon_points": circle, "sketch_clipped": True, "pocket_strategy": "adaptive",
             "enabled": True},
        ])
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        op = next(o for o in res["operations"] if o["feature_id"] == "f_clip")
        self.assertFalse(op.get("skipped"))
        self.assertIn("自适应摆线开粗", op.get("strategy_desc") or "")
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"]]
        cut = [s for s in segs if s["kind"] in ("cut", "arc_ccw", "arc_cw", "plunge", "helix")]
        self.assertTrue(cut)

        # 1) 刀心 x/y 不许越出工件边界（top_center：x∈[-50,50], y∈[-40,40]）
        xs = [s["x1"] for s in cut] + [s["x2"] for s in cut]
        ys = [s["y1"] for s in cut] + [s["y2"] for s in cut]
        self.assertGreaterEqual(min(xs), -50.05, f"刀心 x 越出工件左边界: {min(xs)}")
        self.assertLessEqual(max(xs), 50.05, f"刀心 x 越出工件右边界: {max(xs)}")
        self.assertGreaterEqual(min(ys), -40.05, f"刀心 y 越出工件下边界: {min(ys)}")
        self.assertLessEqual(max(ys), 40.05, f"刀心 y 越出工件上边界: {max(ys)}")
        # 应到边界为止（不能为了不越界而整体缩太狠）
        self.assertGreater(max(xs), 49.5, "刀心应走到工件边界为止")

        # 2) 摆线刀路（含圆弧段）扫掠后：内尖角残料 < 1 mm²
        target = Polygon([(x - 50.0, y - 40.0) for x, y in circle]).intersection(box(-50, -40, 50, 40))
        cover = _swept_cover(cut, op["tool_diameter"] / 2.0)
        residual = target.difference(cover).area
        self.assertLess(residual, 1.0, f"adaptive 内尖角残料 {residual:.2f} mm² 未清掉（应 < 1）")

        # 3) 旧版内尖角残料区（local (49.0,-11.0) 附近 ~2.1mm²）必须被刀路覆盖
        self.assertTrue(cover.covers(Point(49.0, -11.0)), "adaptive 内尖角残料区仍未被刀路覆盖")


if __name__ == "__main__":
    unittest.main()
