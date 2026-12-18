"""第二轮形状一致性回归：多边形凸台、带岛型腔、L 型清余料、等距内缩、矮凸台飞面。"""
from __future__ import annotations

import math
import unittest

from fastapi.testclient import TestClient

from app.main import app


def _post(part: dict, machine: str = "mitsubishi_m70_manual") -> dict:
    return TestClient(app).post(
        "/api/plan",
        json={"part": part, "machine_id": machine, "include_flip_setup": False},
    ).json()


def _base_part(**kw) -> dict:
    part = {
        "id": "p", "name": "p", "source": "preset", "length_x": 100, "width_y": 80,
        "thickness_z": 20, "stock_x": 104, "stock_y": 84, "stock_z": 21.5,
        "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
        "dimensions_verified": True, "features": [],
    }
    part.update(kw)
    return part


class TestPolygonBossContour(unittest.TestCase):
    def test_triangle_boss_uses_polygon_not_bounding_rectangle(self) -> None:
        cx, cy, rad = 50.0, 40.0, 20.0
        pts = [[round(cx + rad * math.cos(math.radians(a)), 2), round(cy + rad * math.sin(math.radians(a)), 2)] for a in (90, 210, 330)]
        part = _base_part(
            stock_z=25, stock_top_allowance=5,
            features=[{"id": "b1", "name": "三角形凸台", "type": "boss", "boss_shape": "polygon",
                       "x": cx, "y": cy, "length": 40, "width": 34.64, "depth": 5,
                       "polygon_points": pts, "enabled": True}],
        )
        res = _post(part)
        self.assertTrue(res["can_export"])
        boss = next(o for o in res["operations"] if o["op_type"] == "boss_mill")
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == boss["id"] and s["kind"] == "cut"]
        self.assertTrue(segs)
        # 旧版按外接矩形走会经过 (22.3, 22.3) 附近；真实三角形凸台在右上角没有刀路
        self.assertFalse(any(s["x1"] > 18 and s["y1"] > 18 for s in segs))
        self.assertAlmostEqual(max(abs(s["x1"]) for s in segs), 22.3, delta=1.0)


class TestLShapedNotch(unittest.TestCase):
    def test_l_shaped_notch_center_is_cleared(self) -> None:
        part = _base_part(part_shape="l_shaped")
        part["features"] = [{"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
                             "length": 100, "width": 80, "depth": 1}]
        res = _post(part)
        op = next(o for o in res["operations"] if o["op_type"] == "contour_finish")
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"] and s["kind"] == "cut"]
        pts = []
        for s in segs:
            for t in range(11):
                pts.append((s["x1"] + (s["x2"] - s["x1"]) * t / 10, s["y1"] + (s["y2"] - s["y1"]) * t / 10))
        r = op["tool_diameter"] / 2.0
        for probe in ((27.5, 22.0), (15.0, 15.0), (35.0, 25.0)):
            md = min(math.hypot(probe[0] - x, probe[1] - y) for x, y in pts)
            self.assertLessEqual(md, r + 0.3, f"L 型缺口 {probe} 还没被清到")


class TestPolygonPocketOffset(unittest.TestCase):
    def test_rounded_rect_polygon_pocket_uses_true_offset(self) -> None:
        cx, cy, hw, hh, r = 50, 40, 30, 20, 8
        pts = []
        for ccx, ccy, a0 in (
            (cx + hw - r, cy + hh - r, 0.0),
            (cx - hw + r, cy + hh - r, math.pi / 2),
            (cx - hw + r, cy - hh + r, math.pi),
            (cx + hw - r, cy - hh + r, 1.5 * math.pi),
        ):
            for j in range(7):
                a = a0 + (math.pi / 2) * j / 6
                pts.append((round(ccx + r * math.cos(a), 2), round(ccy + r * math.sin(a), 2)))
        part = _base_part(features=[{
            "id": "pk", "name": "线弧闭合圆角型腔", "type": "pocket", "x": cx, "y": cy,
            "length": 60, "width": 40, "depth": 5, "corner_radius": 8,
            "polygon_points": pts, "enabled": True,
        }])
        res = _post(part)
        self.assertTrue(res["can_export"])
        op = next(o for o in res["operations"] if o["op_type"] == "pocket_adaptive")
        fin = [s for s in res["toolpath_segments"]
               if s["op_id"] == op["id"] and s.get("pass_role") == "finish" and s["kind"] == "cut"]
        ys = [y for s in fin for y in (s["y1"], s["y2"])]
        xs = [x for s in fin for x in (s["x1"], s["x2"])]
        # 模型半宽 30 / 半高 20，刀半径 5 -> 刀心边界应为 ±25 / ±15（旧等比缩放会到 ±16.6）
        self.assertAlmostEqual(max(abs(y) for y in ys), 15.0, delta=0.3)
        self.assertAlmostEqual(max(abs(x) for x in xs), 25.0, delta=0.3)


class TestPocketWithIsland(unittest.TestCase):
    def test_pocket_avoids_central_boss(self) -> None:
        part = _base_part(
            stock_z=25, stock_top_allowance=5,
            features=[
                {"id": "pk", "name": "带岛型腔", "type": "pocket", "x": 50, "y": 40,
                 "length": 60, "width": 40, "depth": 5, "corner_radius": 8},
                {"id": "b1", "name": "中央凸台", "type": "boss", "boss_shape": "circle",
                 "x": 50, "y": 40, "diameter": 20, "depth": 5},
            ],
        )
        res = _post(part)
        pocket = next(o for o in res["operations"] if o["op_type"] == "pocket_adaptive")
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == pocket["id"] and s["kind"] == "cut"]
        self.assertTrue(segs)
        md = 1e9
        for s in segs:
            for t in range(11):
                md = min(md, math.hypot(
                    s["x1"] + (s["x2"] - s["x1"]) * t / 10,
                    s["y1"] + (s["y2"] - s["y1"]) * t / 10,
                ))
        # 凸台半径 10 + 刀半径 5 + 0.3 安全间隙
        self.assertGreaterEqual(md, 15.2)


class TestShortBossFaceMill(unittest.TestCase):
    def test_face_mill_blocks_boss_only_below_its_top(self) -> None:
        part = _base_part(
            stock_x=100, stock_y=100, stock_z=25, stock_top_allowance=5,
            features=[
                {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 50,
                 "length": 100, "width": 100, "depth": 5},
                {"id": "b1", "name": "矮凸台", "type": "boss", "boss_shape": "circle",
                 "x": 50, "y": 50, "diameter": 30, "depth": 1},
            ],
        )
        res = _post(part)
        face = next(o for o in res["operations"] if o["op_type"] == "face_mill")
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == face["id"] and s["kind"] == "cut"]
        by_z: dict[float, float] = {}
        for s in segs:
            z = round(s["z1"], 2)
            d = math.hypot((s["x1"] + s["x2"]) / 2, (s["y1"] + s["y2"]) / 2)
            by_z[z] = min(by_z.get(z, 1e9), d)
        self.assertLess(min(d for z, d in by_z.items() if z >= 1.0), 20.0, "高于凸台顶的层应能飞过中心")
        self.assertGreater(min(d for z, d in by_z.items() if z < 1.0), 20.0, "低于凸台顶的层必须绕开")


class TestClippedSketchCut(unittest.TestCase):
    def test_clipped_polygon_cut_is_not_skipped_for_sharp_edge(self) -> None:
        part = _base_part(features=[
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40, "length": 100, "width": 80, "depth": 1},
            {"id": "f_clip", "name": "超边圆形（裁剪后）", "type": "pocket", "x": 90, "y": 40,
             "length": 20, "width": 40, "depth": 5, "corner_radius": 0,
             "polygon_points": [[80, 20], [100, 20], [100, 60], [80, 60]],
             "sketch_clipped": True, "enabled": True},
        ])
        res = _post(part)
        op = next(o for o in res["operations"] if o["feature_id"] == "f_clip")
        self.assertFalse(op.get("skipped"), "裁剪产生的边界直角不应被‘内角圆弧不足’误跳过")
        self.assertTrue(any(s["op_id"] == op["id"] for s in res["toolpath_segments"]))

    def test_clipped_full_outline_toolpath_overruns_edge_to_clear_corners(self) -> None:
        # 与前端一致：越界圆 polygon 也要按工件边界裁剪后给刀路（不许走完整圆）
        import math
        cx, cy, rad = 89.0, 50.0, 24.0
        circle = [[round(cx + rad * math.cos(2 * math.pi * i / 64), 3),
                   round(cy + rad * math.sin(2 * math.pi * i / 64), 3)] for i in range(64)]
        part = _base_part(features=[
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40, "length": 100, "width": 80, "depth": 1},
            {"id": "f_clip", "name": "超边圆", "type": "pocket", "x": 89, "y": 50,
             "length": 48, "width": 48, "depth": 8, "corner_radius": 0,
             "polygon_points": circle, "sketch_clipped": True, "enabled": True},
        ])
        res = _post(part)
        op = next(o for o in res["operations"] if o["feature_id"] == "f_clip")
        self.assertFalse(op.get("skipped"))
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"] and s["kind"] in ("cut", "arc_ccw", "arc_cw")]
        xs = [s["x1"] for s in segs] + [s["x2"] for s in segs]
        # top_center 原点下，零件右边界为 x=50；刀心必须能越出边界清角（否则留 2mm² 三角残料）
        self.assertLessEqual(max(xs), 50.5, "超边轮廓刀路必须裁到工件边界内（不许走完整圆）")


class TestPolygonPocketFullCoverage(unittest.TestCase):
    def test_l_shape_polygon_ring_clearing_covers_almost_whole_pocket(self) -> None:
        # 旧算法只取 erosion 后最大一块的 exterior → L 形内角与分叉处留下 7%+ 残料。
        # 新算法按刀半径 buffer(-r)、步距≤r 逐圈侵蚀，并走全部 Polygon 分量/内环。
        from shapely.geometry import LineString, Polygon
        from shapely.ops import unary_union
        pts = [[30, 20], [70, 20], [70, 45], [45, 45], [45, 60], [30, 60]]
        part = _base_part(features=[
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
             "length": 100, "width": 80, "depth": 1},
            {"id": "f_l", "name": "L形腔", "type": "pocket", "x": 50, "y": 40,
             "length": 40, "width": 40, "depth": 5, "corner_radius": 0,
             "polygon_points": pts, "sketch_clipped": True, "enabled": True},
        ])
        res = _post(part)
        op = next(o for o in res["operations"] if o["feature_id"] == "f_l")
        segs = [x for x in res["toolpath_segments"] if x["op_id"] == op["id"]]
        from shapely.geometry import Point
        shapes = []
        for x in segs:
            if x["kind"] not in ("cut", "plunge", "helix"):
                continue
            if x["x1"] == x["x2"] and x["y1"] == x["y2"]:
                shapes.append(Point(x["x1"], x["y1"]))  # 补刀 plunge 是点状扫掠（整刀盘）
            else:
                shapes.append(LineString([(x["x1"], x["y1"]), (x["x2"], x["y2"])]))
        cover = unary_union(shapes).buffer(op["tool_diameter"] / 2.0)
        target = Polygon([(x - 50.0, y - 40.0) for x, y in pts])
        left = target.difference(cover).area
        # 逐圈侵蚀后仍残留的 27mm² 由「覆盖自检→按刀半径自动补刀」清掉
        self.assertLess(left / target.area, 0.01, f"L 形 pocket 残留面积过大: {left:.1f}mm²")


class TestPolygonBossFaceMillObstacle(unittest.TestCase):
    def test_face_mill_polygon_boss_obstacle_not_bbox(self) -> None:
        # 用户工程（134.65×98）：五边形凸台 bbox 的右上角 45mm² 区域在凸台外，
        # 旧逻辑用 bbox 做飞面障碍 → 该三角区没飞面；应改用真实 polygon 外扩刀半径。
        from shapely.geometry import LineString, Point
        from shapely.ops import unary_union
        pts = [[67.33, 64.51], [67.33, 53.49], [83.33, 53.49], [103, 69], [69.47, 72.26]]
        part = _base_part(
            length_x=134.65, width_y=98, thickness_z=20,
            stock_x=138.65, stock_y=102, stock_z=21.5, stock_top_allowance=1,
            features=[
                {"id": "f_top", "name": "顶面", "type": "top_face", "x": 67.33, "y": 49,
                 "length": 134.65, "width": 98, "depth": 1, "enabled": True},
                {"id": "b", "name": "异形凸台", "type": "boss", "boss_shape": "polygon",
                 "x": 85.17, "y": 62.88, "length": 35.67, "width": 18.77, "depth": 5,
                 "polygon_points": pts, "enabled": True},
            ],
        )
        res = _post(part)
        face = next(o for o in res["operations"] if o["op_type"] == "face_mill")
        lines = [LineString([(x["x1"], x["y1"]), (x["x2"], x["y2"])])
                 for x in res["toolpath_segments"]
                 if x["op_id"] == face["id"] and x["kind"] == "cut"]
        cover = unary_union(lines).buffer(face["tool_diameter"] / 2.0)
        # 凸台 bbox 内、但真实多边形外的点（旧 bbox 障碍一定漏掉）
        pit = Point(95 - 67.325, 58 - 49)
        self.assertTrue(cover.buffer(1e-6).contains(pit), "飞面把 bbox 障碍内、凸台外的三角区漏成残料")


if __name__ == "__main__":
    unittest.main()
