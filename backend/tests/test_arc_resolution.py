"""圆弧离散分辨率回归：弦高自适应（≤0.01mm）与 _clip_poly_rect 弧段平滑。

用户反馈 sketch_clipped 圆/弧型腔在仿真里边界「锯齿」：circle 的 polygon_points 只有 64 点。
这里用「弦高（弧中点到弦的距离）」和「相邻顶点转角」做数值断言，不靠目测。
"""
from __future__ import annotations

import math
import unittest

from fastapi.testclient import TestClient
from shapely.geometry import Polygon, box

from app.main import app
from app.services.arc_sampling import (
    ARC_CHORD_TOL_MM,
    arc_segment_count,
    circle_points,
    round_quad_segs,
    smooth_arc_polygon,
)
from app.services.cam_engine import _clip_poly_rect


def _circle(cx: float, cy: float, r: float, n: int = 64) -> list[list[float]]:
    """旧版低分辨率圆：固定 64 点。"""
    return [
        [round(cx + r * math.cos(2 * math.pi * i / n), 3), round(cy + r * math.sin(2 * math.pi * i / n), 3)]
        for i in range(n)
    ]


def _area(pts: list) -> float:
    s = 0.0
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        s += a[0] * b[1] - b[0] * a[1]
    return abs(s) / 2.0


def _arc_sagitta_metric(arc_pts: list) -> tuple[float, float]:
    """弧上连续点（按顺序，非环形）的 (最大弦高 mm, 最大转角 °)。

    弦高：用相邻三点外接圆近似局部圆弧，取「顶点到前后点弦」的圆弧矢高。
    """
    sags: list[float] = []
    turns: list[float] = []
    for i in range(1, len(arc_pts) - 1):
        a, b, c = arc_pts[i - 1], arc_pts[i], arc_pts[i + 1]
        v1x, v1y = b[0] - a[0], b[1] - a[1]
        v2x, v2y = c[0] - b[0], c[1] - b[1]
        turns.append(math.degrees(math.atan2(v1x * v2y - v1y * v2x, v1x * v2x + v1y * v2y)))
        d = 2.0 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
        if abs(d) < 1e-12:
            continue
        ux = ((a[0] ** 2 + a[1] ** 2) * (b[1] - c[1]) + (b[0] ** 2 + b[1] ** 2) * (c[1] - a[1]) + (c[0] ** 2 + c[1] ** 2) * (a[1] - b[1])) / d
        uy = ((a[0] ** 2 + a[1] ** 2) * (c[0] - b[0]) + (b[0] ** 2 + b[1] ** 2) * (a[0] - c[0]) + (c[0] ** 2 + c[1] ** 2) * (b[0] - a[0])) / d
        rr = math.hypot(a[0] - ux, a[1] - uy)
        mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
        sags.append(rr - math.hypot(mx - ux, my - uy))
    return (max(sags) if sags else 0.0, max((abs(t) for t in turns), default=0.0))


def _plan(part: dict) -> dict:
    return TestClient(app).post(
        "/api/plan",
        json={"part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False},
    ).json()


def _clipped_circle_part(pocket_strategy: str | None = None) -> tuple[dict, list[list[float]]]:
    cx, cy, rad = 89.0, 50.0, 24.0
    circle = _circle(cx, cy, rad, 64)  # 旧档低分辨率 polygon_points
    feat = {
        "id": "f_clip", "name": "超边圆", "type": "pocket", "x": cx, "y": cy,
        "length": 48, "width": 48, "depth": 8, "corner_radius": 0,
        "polygon_points": circle, "sketch_clipped": True, "enabled": True,
    }
    if pocket_strategy:
        feat["pocket_strategy"] = pocket_strategy
    part = {
        "id": "p_clip", "name": "超边圆型腔回归", "source": "preset",
        "length_x": 100, "width_y": 80, "thickness_z": 20,
        "stock_x": 104, "stock_y": 84, "stock_z": 21.5, "stock_top_allowance": 1,
        "origin_mode": "top_center", "material_id": "a3_steel",
        "dimensions_verified": True,
        "features": [
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
             "length": 100, "width": 80, "depth": 1},
            feat,
        ],
    }
    return part, circle


def _last_layer_finish_ring(res: dict, feature_id: str) -> list[tuple[float, float]]:
    """取 /api/plan 结果里该特征最后一层 pass_role=finish 的闭合环（局部坐标）。"""
    op = next(o for o in res["operations"] if o["feature_id"] == feature_id)
    segs = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"]]
    fin = [s for s in segs if s["kind"] == "cut" and s.get("pass_role") == "finish"]
    assert fin, "finish 环不存在"
    z = min(s["z1"] for s in fin)
    fin = [s for s in fin if abs(s["z1"] - z) < 1e-6]
    pts = [(s["x1"], s["y1"]) for s in fin]
    # 末端切向重叠段会重复第一段：去掉与首点相接的重复尾点
    while len(pts) > 1 and math.dist(pts[0], pts[-1]) < 1e-6:
        pts.pop()
    if math.dist(pts[0], (fin[-1]["x2"], fin[-1]["y2"])) > 1e-6:
        pts.append((fin[-1]["x2"], fin[-1]["y2"]))
    return pts


class TestArcSamplingMath(unittest.TestCase):
    def test_radius24_circle_polygon_chord_height_below_005(self) -> None:
        pts = circle_points(0, 0, 24.0)
        self.assertEqual(len(pts), arc_segment_count(24.0, math.pi * 2.0))
        # 旧 64 点：弦高 24*(1-cos(π/64)) = 0.0289mm（>0.02，未达 0.01 目标）
        sag = max(24.0 - math.hypot((pts[i][0] + pts[(i + 1) % len(pts)][0]) / 2,
                                    (pts[i][1] + pts[(i + 1) % len(pts)][1]) / 2) for i in range(len(pts)))
        self.assertLess(sag, 0.05)
        self.assertLessEqual(sag, ARC_CHORD_TOL_MM + 1e-9)
        self.assertGreaterEqual(len(pts), 100)

    def test_arc_segment_count_matches_chord_tolerance_formula(self) -> None:
        # n = ceil(2π / (2·acos(1 - tol/r))) 对整圆 = ceil(π / acos(1-tol/r))
        for r in (1.0, 5.0, 24.0, 60.0, 120.0):
            n = arc_segment_count(r, math.pi * 2.0)
            self.assertAlmostEqual(n, math.ceil(math.pi / math.acos(1.0 - ARC_CHORD_TOL_MM / r)), delta=1)
            self.assertLessEqual(r * (1.0 - math.cos(math.pi / n)), ARC_CHORD_TOL_MM + 1e-9)
        self.assertGreater(arc_segment_count(120.0, 2 * math.pi), arc_segment_count(24.0, 2 * math.pi))

    def test_round_quad_segs_meets_chord_tolerance(self) -> None:
        for r in (1.0, 5.0, 10.0):
            qs = round_quad_segs(r)
            # quad_segs 是每 90° 的段数 → 每段圆心角 (π/2)/qs，弦高 = r*(1-cos(π/(4*qs)))
            self.assertLessEqual(r * (1.0 - math.cos(math.pi / (4 * qs))), ARC_CHORD_TOL_MM + 1e-9)

    def test_smooth_arc_polygon_keeps_sharp_polygons(self) -> None:
        square = [[20.0, 10.0], [70.0, 10.0], [70.0, 60.0], [20.0, 60.0]]
        hexagon = [[50.0 + 20 * math.cos(math.pi / 3 * i), 40.0 + 20 * math.sin(math.pi / 3 * i)] for i in range(6)]
        p24 = [[50.0 + 30 * math.cos(2 * math.pi * i / 24), 40.0 + 30 * math.sin(2 * math.pi * i / 24)] for i in range(24)]
        for poly in (square, hexagon, p24):
            out = smooth_arc_polygon(poly)
            self.assertEqual(len(out), len(poly), "非圆弧多边形不应被误平滑")
            self.assertAlmostEqual(_area(out), _area(poly), places=6)

    def test_smooth_arc_polygon_closed_64_gon_to_chord_tol(self) -> None:
        pts = _circle(89.0, 50.0, 24.0, 64)
        out = smooth_arc_polygon(pts)
        self.assertGreater(len(out), 100)
        sag = max(24.0 - math.hypot((out[i][0] + out[(i + 1) % len(out)][0]) / 2,
                                     (out[i][1] + out[(i + 1) % len(out)][1]) / 2) for i in range(len(out)))
        self.assertLessEqual(sag, ARC_CHORD_TOL_MM + 1e-6)


class TestClipPolyRectSmoothing(unittest.TestCase):
    def test_clipped_64pt_circle_is_smoothed_and_stays_in_box(self) -> None:
        cx, cy, rad = 89.0, 50.0, 24.0
        circle = _circle(cx, cy, rad, 64)
        out = _clip_poly_rect(circle, 100.0, 80.0)
        self.assertGreaterEqual(len(out), 60, "64 点被裁后应平滑加密到 ≥60 点（旧版 43 点）")
        for x, y in out:
            self.assertGreaterEqual(x, -1e-6)
            self.assertLessEqual(x, 100.0 + 1e-6)
            self.assertGreaterEqual(y, -1e-6)
            self.assertLessEqual(y, 80.0 + 1e-6)

        # 1) 圆弧段弦高：排除 x=100 的裁剪直边后，所有边的中点都应几乎贴在半径 24 的圆上
        sag = 0.0
        for i in range(len(out)):
            a, b = out[i], out[(i + 1) % len(out)]
            mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
            if mx > 99.9:  # 裁剪直边（x=100）不算圆弧
                continue
            sag = max(sag, rad - math.hypot(mx - cx, my - cy))
        self.assertLess(sag, 0.05, f"裁后圆弧弦高 {sag:.4f}mm 仍大（旧 64 点 0.029mm）")
        self.assertLess(sag, 0.02)

        # 2) 弧上顶点到理想圆的最大径向偏差 < 0.01mm（拟合圆重采样后应贴圆）
        dev = max(abs(math.hypot(x - cx, y - cy) - rad) for x, y in out if x < 99.9)
        self.assertLess(dev, 0.01)

        # 3) 裁剪直边保持笔直：仅 2 个 x=100 顶点，且整个边界只在那条线上
        on_edge = [(x, y) for x, y in out if abs(x - 100.0) < 1e-5]
        self.assertEqual(len(on_edge), 2, "裁剪直边应只剩 2 个端点（保留原样，不该被弧平滑磨圆）")
        self.assertAlmostEqual(on_edge[0][0], on_edge[1][0], places=6)

        # 4) 面积接近解析值（高密参考），不应被平滑改变形态
        ref = Polygon(circle_points(cx, cy, rad, 0.001)).intersection(box(0, 0, 100, 80)).area
        self.assertLess(abs(_area(out) - ref), 1.0)

    def test_sharp_clip_and_non_arc_polygons_untouched(self) -> None:
        square = [[20.0, 10.0], [90.0, 10.0], [90.0, 60.0], [20.0, 60.0]]
        out = _clip_poly_rect(square, 100.0, 80.0)
        self.assertEqual(len(out), 4)
        self.assertEqual({(round(x, 6), round(y, 6)) for x, y in out},
                         {(round(x, 6), round(y, 6)) for x, y in square})
        clip_rect = [[-20.0, 10.0], [120.0, 10.0], [120.0, 60.0], [-20.0, 60.0]]
        out = _clip_poly_rect(clip_rect, 100.0, 80.0)
        self.assertEqual(len(out), 4)
        self.assertAlmostEqual(_area(out), 5000.0, places=6)


class TestSketchClippedCircleToolpath(unittest.TestCase):
    def test_clipped_circle_finish_ring_has_no_jagged_chords(self) -> None:
        """端到端：64 点 legacy 圆 → /api/plan → 最后一层 finish 环弦高/转角达标。"""
        part, circle = _clipped_circle_part()
        res = _plan(part)
        op = next(o for o in res["operations"] if o["feature_id"] == "f_clip")
        self.assertFalse(op.get("skipped"))
        # 先确认输入确实是旧的 64 点低分辨率多边形（否则回归没意义）
        self.assertEqual(len(circle), 64)

        ring = _last_layer_finish_ring(res, "f_clip")
        self.assertGreater(len(ring), 65, "finish 环应加密（旧版 56 点）")
        tool_r = op["tool_diameter"] / 2.0
        want_r = 24.0 - tool_r
        arc = [(x, y) for x, y in ring if x < 42.0 and abs(math.hypot(x - 39.0, y - 10.0) - want_r) < 0.5]
        self.assertGreater(len(arc), 40)
        sag, max_turn = _arc_sagitta_metric(arc)
        # 旧 64 点环：转角 5.625°，弦高 0.023mm；弦高按三角测量为 0.091mm(2 边跨)
        self.assertLess(sag, 0.05, f"finish 环弧段弦高 {sag:.4f}mm 仍有锯齿")
        self.assertLess(max_turn, 4.0, f"finish 环最大转角 {max_turn:.2f}° 仍太大（旧 5.625°）")
        # 刀心不许越出工件右边界（top_center → x=50）
        self.assertLessEqual(max(x for x, _ in ring), 50.05)

    def test_legacy_64pt_circle_polygon_pocket_also_smoothed(self) -> None:
        """非 sketch_clipped 的旧 64 点圆 polygon 型腔（ring 策略）同样不受低分辨率影响。"""
        cx, cy, rad = 50.0, 40.0, 24.0
        circle = _circle(cx, cy, rad, 64)
        part = {
            "id": "p_nc", "name": "圆型腔", "source": "preset",
            "length_x": 100, "width_y": 80, "thickness_z": 20,
            "stock_x": 104, "stock_y": 84, "stock_z": 21.5, "stock_top_allowance": 1,
            "origin_mode": "top_center", "material_id": "a3_steel", "dimensions_verified": True,
            "features": [
                {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
                 "length": 100, "width": 80, "depth": 1},
                {"id": "f_c", "name": "圆", "type": "pocket", "x": cx, "y": cy,
                 "length": 48, "width": 48, "depth": 8, "corner_radius": 0,
                 "polygon_points": circle, "enabled": True},
            ],
        }
        res = _plan(part)
        ring = _last_layer_finish_ring(res, "f_c")
        self.assertGreaterEqual(len(ring), 100, "64 点圆应被平滑成 ~109 点环")
        sag, max_turn = _arc_sagitta_metric(ring)
        self.assertLess(sag, 0.05)
        self.assertLess(max_turn, 4.0, f"最大转角 {max_turn:.2f}°")

    def test_rounded_rect_outer_contour_corners_are_smooth(self) -> None:
        """外轮廓四角 R10（旧固定 6 点/90° + quad_segs=5）也走弦高自适应。"""
        part = {
            "id": "p_rc", "name": "圆角矩形", "source": "preset",
            "length_x": 100, "width_y": 80, "thickness_z": 20,
            "stock_x": 104, "stock_y": 84, "stock_z": 21.5, "stock_top_allowance": 1,
            "origin_mode": "top_center", "material_id": "a3_steel", "dimensions_verified": True,
            "edge_fillet": 10.0,
            "features": [
                {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
                 "length": 100, "width": 80, "depth": 1},
            ],
        }
        res = _plan(part)
        op = next(o for o in res["operations"] if o["op_type"] == "contour_finish")
        fin = [s for s in res["toolpath_segments"]
               if s["op_id"] == op["id"] and s["kind"] == "cut" and s.get("pass_role") == "finish"]
        self.assertGreater(len(fin), 100)
        ring = [(s["x1"], s["y1"]) for s in fin[:-1]]  # 去掉切向重叠的重复首段
        self.assertGreater(len(ring), 100)
        turns = []
        for i in range(len(ring)):
            a, b, c = ring[i - 1], ring[i], ring[(i + 1) % len(ring)]
            v1 = (b[0] - a[0], b[1] - a[1])
            v2 = (c[0] - b[0], c[1] - b[1])
            turns.append(abs(math.degrees(math.atan2(v1[0] * v2[1] - v1[1] * v2[0],
                                                      v1[0] * v2[0] + v1[1] * v2[1]))))
        self.assertLess(max(turns), 5.0, f"外轮廓圆角最大转角 {max(turns):.2f}°（旧版 ~15°）")


if __name__ == "__main__":
    unittest.main()
