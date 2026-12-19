"""IPW 毛坯残料追踪器与统一几何轮廓包 API 单测。"""
from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import ToolpathSegment
from app.services.cam_ipw import IPWTracker


class TestCamIPWAndUnifiedProfile(unittest.TestCase):
    def test_ipw_detects_remaining_corner_rest_region(self) -> None:
        # 20×10 型腔，用 Ø6 刀（半径 3）只走中心线 x∈[3,17], y=5 → 上下留出未切残料带
        tracker = IPWTracker(0, 0, 50, 50)
        n = tracker.record_segments(
            [
                ToolpathSegment(kind="cut", x1=3, y1=5, z1=-4, x2=17, y2=5, z2=-4, op_id="op1", tool_number=1),
                # 重复 Z 层应自动去重
                ToolpathSegment(kind="cut", x1=3, y1=5, z1=-8, x2=17, y2=5, z2=-8, op_id="op1", tool_number=1),
            ],
            tool_diameter=6.0,
        )
        self.assertEqual(n, 1)
        rep = tracker.inspect_target([(0, 0), (20, 0), (20, 10), (0, 10)], min_rest_area_mm2=0.5)
        self.assertAlmostEqual(rep.target_area_mm2, 200.0, places=2)
        self.assertTrue(rep.needs_rest_rough)
        self.assertGreater(rep.remaining_area_mm2, 20.0)
        self.assertGreaterEqual(len(rep.rest_regions), 1)
        self.assertLess(rep.clearance_ratio, 0.9)

    def test_unified_part_profile_endpoint(self) -> None:
        client = TestClient(app)
        resp = client.post(
            "/api/geometry/part-profile",
            json={
                "id": "p_geo",
                "name": "统一几何测试",
                "source": "preset",
                "length_x": 100,
                "width_y": 80,
                "thickness_z": 12,
                "stock_x": 104,
                "stock_y": 84,
                "stock_z": 13,
                "stock_top_allowance": 1,
                "origin_mode": "top_center",
                "material_id": "a3_steel",
                "has_body": True,
                "has_stock": True,
                "features": [
                    {"id": "h1", "name": "孔", "type": "hole", "x": 50, "y": 40, "diameter": 10, "depth": 12, "through": True},
                    {"id": "pk1", "name": "超边型腔", "type": "pocket", "x": 95, "y": 40, "length": 30, "width": 20, "depth": 6, "sketch_clipped": True},
                ],
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["length_x"], 100.0)
        self.assertEqual(len(data["features"]), 2)
        pk = next(f for f in data["features"] if f["id"] == "pk1")
        self.assertGreaterEqual(len(pk["regions"]), 1)
        # 所有顶点必须已被裁剪在 [0, 100] × [0, 80] 内
        for pt in pk["regions"][0]["outer"]:
            self.assertLessEqual(pt[0], 100.001)
            self.assertGreaterEqual(pt[0], -0.001)


if __name__ == "__main__":
    unittest.main()
