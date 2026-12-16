from __future__ import annotations

import math
import unittest

from app.models.schemas import FeatureItem, PartModel
from app.services.ai_service import _build_regular_polygon_points, _sanitize_ai_part


class TestAIGeometrySanitizer(unittest.TestCase):
    def test_six_hex_pockets_auto_synthesize_exact_hexagons(self) -> None:
        """LLM 只写了“六角盲腔”却漏掉 polygon_points 时，后置几何核验器必须确定性补全 6 个精确正六边形顶点。"""
        feats = []
        cx, cy, bcd_r = 50.0, 40.0, 28.0
        for i in range(6):
            ang = math.radians(i * 60.0)
            feats.append(
                FeatureItem(
                    id=f"f_hex_{i+1}",
                    name=f"六角盲腔 {i+1}",
                    type="pocket",
                    x=round(cx + bcd_r * math.cos(ang), 2),
                    y=round(cy + bcd_r * math.sin(ang), 2),
                    length=20.0,
                    width=20.0,
                    depth=5.0,
                    through=False,
                    corner_radius=3.5,
                )
            )
        part = PartModel(
            id="p_hex_test",
            name="六角盲腔测试板",
            source="preset",
            length_x=100.0,
            width_y=80.0,
            thickness_z=20.0,
            stock_x=104.0,
            stock_y=84.0,
            stock_z=21.5,
            features=feats,
        )
        sanitized, notes = _sanitize_ai_part(part)
        self.assertEqual(len(sanitized.features), 6)
        for f in sanitized.features:
            self.assertEqual(len(f.polygon_points), 6, f"{f.name} 必须有 6 个顶点")
            self.assertEqual(f.corner_radius, 0.0)
            # 每个顶点到特征中心的距离应严格等于半径 10mm
            for px, py in f.polygon_points:
                self.assertAlmostEqual(math.hypot(px - f.x, py - f.y), 10.0, delta=0.15)
        self.assertTrue(any("正6边形" in n for n in notes))

    def test_hex_boss_forces_polygon_boss_shape(self) -> None:
        part = PartModel(
            id="p_boss_hex",
            name="六角凸台测试",
            source="preset",
            length_x=100.0,
            width_y=80.0,
            thickness_z=20.0,
            stock_x=104.0,
            stock_y=84.0,
            stock_z=21.5,
            features=[
                FeatureItem(
                    id="f_b1",
                    name="中心六边形凸台",
                    type="boss",
                    x=50.0,
                    y=40.0,
                    length=24.0,
                    width=24.0,
                    depth=6.0,
                    boss_shape="rect",
                )
            ],
        )
        sanitized, _ = _sanitize_ai_part(part)
        b = sanitized.features[0]
        self.assertEqual(b.boss_shape, "polygon")
        self.assertEqual(len(b.polygon_points), 6)

    def test_margin_clamping_shifts_polygon_points_synchronously(self) -> None:
        pts = _build_regular_polygon_points(2.0, 2.0, 10.0, 6)
        part = PartModel(
            id="p_clamp_hex",
            name="越界六边形收敛测试",
            source="preset",
            length_x=100.0,
            width_y=80.0,
            thickness_z=20.0,
            stock_x=104.0,
            stock_y=84.0,
            stock_z=21.5,
            features=[
                FeatureItem(
                    id="f_c1",
                    name="靠边六角槽",
                    type="pocket",
                    x=2.0,
                    y=2.0,
                    length=20.0,
                    width=20.0,
                    depth=5.0,
                    polygon_points=pts,
                )
            ],
        )
        sanitized, _ = _sanitize_ai_part(part)
        f = sanitized.features[0]
        self.assertGreaterEqual(f.x, 13.0)
        self.assertGreaterEqual(f.y, 13.0)
        for px, py in f.polygon_points:
            self.assertAlmostEqual(math.hypot(px - f.x, py - f.y), 10.0, delta=0.15)


if __name__ == "__main__":
    unittest.main()
