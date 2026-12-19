"""V-Carve 变深雕刻核心算法单测。"""
from __future__ import annotations

import math
import unittest

from app.services.engraving import generate_vcarve_engrave_strokes
from app.services.vcarve import generate_vcarve_medial_passes, vcarve_depth_for_clearance


class TestVCarve(unittest.TestCase):
    def test_depth_formula_scales_with_angle_and_clamps(self) -> None:
        # 60° V 刀半角 30°：depth = clearance / tan(30°) = clearance * sqrt(3)
        d60 = vcarve_depth_for_clearance(1.0, angle_deg=60.0, max_depth_mm=5.0)
        self.assertAlmostEqual(d60, math.sqrt(3.0), places=4)
        # 90° V 刀半角 45°：depth = clearance
        d90 = vcarve_depth_for_clearance(1.0, angle_deg=90.0, max_depth_mm=5.0)
        self.assertAlmostEqual(d90, 1.0, places=4)
        # 最大切深钳制
        d_clamped = vcarve_depth_for_clearance(10.0, angle_deg=60.0, max_depth_mm=2.5)
        self.assertAlmostEqual(d_clamped, 2.5, places=4)

    def test_medial_passes_deeper_inside_than_near_edge(self) -> None:
        rect = [(0.0, 0.0), (10.0, 0.0), (10.0, 4.0), (0.0, 4.0)]
        passes = generate_vcarve_medial_passes(rect, angle_deg=90.0, max_depth_mm=3.0, step_mm=0.4)
        self.assertGreaterEqual(len(passes), 2)
        outer_max_depth = max(-p.z for p in passes[0])
        inner_max_depth = max(-p.z for p in passes[-1])
        self.assertGreater(inner_max_depth, outer_max_depth)
        self.assertLessEqual(inner_max_depth, 3.001)

    def test_engraving_vcarve_strokes_format(self) -> None:
        rect = [(0.0, 0.0), (12.0, 0.0), (12.0, 4.0), (0.0, 4.0)]
        strokes = generate_vcarve_engrave_strokes(rect, angle_deg=60.0, max_depth_mm=2.0, step_mm=0.5)
        self.assertGreaterEqual(len(strokes), 2)
        self.assertTrue(all(len(pt) == 3 and pt[2] < 0 for st in strokes for pt in st))

    def test_vcarve_api_endpoint(self) -> None:
        from fastapi.testclient import TestClient
        from app.main import app

        client = TestClient(app)
        resp = client.post(
            "/api/engrave/vcarve",
            json={
                "outer_contour": [[0, 0], [12, 0], [12, 4], [0, 4]],
                "angle_deg": 60.0,
                "max_depth_mm": 2.0,
                "step_mm": 0.5,
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertGreaterEqual(data["stroke_count"], 2)
        self.assertEqual(len(data["strokes"]), data["stroke_count"])


if __name__ == "__main__":
    unittest.main()
