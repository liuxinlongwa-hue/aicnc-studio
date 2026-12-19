"""自适应摆线型腔开粗：覆盖率 / 不过切 / 回退 回归测试。"""

from __future__ import annotations

import math
import unittest

from fastapi.testclient import TestClient
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from app.main import app
from app.models.schemas import FeatureItem, PartModel
from app.services.cam_engine import _skip_outline_points


def _adaptive_part(pocket_strategy: str = "adaptive", w: float = 30.0, h: float = 20.0) -> dict:
    return {
        "id": "p_ad", "name": "自适应测试", "source": "image_ai", "part_shape": "rectangular",
        "length_x": 100.0, "width_y": 80.0, "thickness_z": 20.0, "has_body": True, "has_stock": True,
        "stock_shape": "rectangular", "stock_x": 104.0, "stock_y": 84.0, "stock_z": 22.0,
        "stock_top_allowance": 1.0, "origin_mode": "top_front_left", "material_id": "a3_steel",
        "dimensions_verified": True, "edge_fillet": 0.0, "top_fillet": 0.0,
        "features": [{
            "id": "pk1", "name": "型腔", "type": "pocket", "x": 50.0, "y": 40.0,
            "length": w, "width": h, "depth": 6.0, "through": False, "corner_radius": 4.0,
            "hole_strategy": "auto", "slot_strategy": "auto", "pocket_strategy": pocket_strategy,
            "anti_witness_mark": True, "enabled": True, "notes": "",
            "wall_finish_allowance": 0.15, "floor_finish_allowance": 0.1,
            "chamfer": 0.0, "top_fillet": 0.0,
        }],
    }


def _swept_area(segs: list[dict], tool_r: float):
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
                (cx + rad * math.cos(a1 + (a2 - a1) * k / 24), cy + rad * math.sin(a1 + (a2 - a1) * k / 24))
                for k in range(25)
            ]).buffer(tool_r, quad_segs=12))
    return unary_union(buffered)


class TestAdaptivePocket(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)
        cls.tools = cls.client.get("/api/presets").json()["default_tools"]

    def _plan(self, part: dict) -> dict:
        r = self.client.post("/api/plan", json={"part": part, "machine_id": "mitsubishi_m70_manual", "tools": self.tools})
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_adaptive_strategy_used_and_coverage_ok(self) -> None:
        part = _adaptive_part("adaptive")
        res = self._plan(part)
        op = next(o for o in res["operations"] if o["feature_id"] == "pk1")
        self.assertIn("自适应摆线开粗", op["strategy_desc"])
        self.assertFalse(any("回退" in m for m in op["messages"]))
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"]]
        self.assertGreater(len(segs), 30)
        # 覆盖率（真实圆角型腔轮廓）
        feat = FeatureItem(**part["features"][0])
        poly = Polygon(_skip_outline_points(feat))
        swept = _swept_area(segs, op["tool_diameter"] / 2.0)
        cov = swept.intersection(poly).area / poly.area * 100
        self.assertGreater(cov, 99.0)
        # 允许 1% 内圆角离散误差，但不能大面积过切
        self.assertLess(swept.difference(poly).area, 2.0)

    def test_narrow_pocket_falls_back_and_does_not_crash(self) -> None:
        part = _adaptive_part("adaptive", w=8.0, h=5.0)
        res = self._plan(part)
        op = next(o for o in res["operations"] if o["feature_id"] == "pk1")
        # 空间不足时应提示回退，但仍能正常生成常规环切刀路
        self.assertFalse(op["skipped"])
        self.assertTrue(any("回退" in m for m in op["messages"]))
        self.assertIn("回退", op["strategy_desc"])

    def test_ring_strategy_keeps_old_behavior(self) -> None:
        part = _adaptive_part("ring")
        res = self._plan(part)
        op = next(o for o in res["operations"] if o["feature_id"] == "pk1")
        self.assertNotIn("自适应摆线开粗", op["strategy_desc"])


if __name__ == "__main__":
    unittest.main()
