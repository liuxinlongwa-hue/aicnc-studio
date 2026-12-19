from __future__ import annotations

import math
import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import FeatureItem, PartModel
from app.services.cad_compiler import (
    apply_atomic_operations,
    compile_parametric_spec,
    verify_and_repair_part_consistency,
)


def _make_base_part(has_stock: bool = True) -> PartModel:
    return PartModel(
        id="p_eval",
        name="回归测试板",
        source="preset",
        has_body=True,
        has_stock=has_stock,
        length_x=100.0,
        width_y=80.0,
        thickness_z=20.0,
        stock_x=104.0 if has_stock else 100.0,
        stock_y=84.0 if has_stock else 80.0,
        stock_z=21.5 if has_stock else 20.0,
        stock_top_allowance=1.5 if has_stock else 0.0,
        material_id="al_6061",
        edge_fillet=6.0,
        top_fillet=2.0,
        features=[],
    )


class TestCADCompilerGoldenEval(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_circular_six_hexagons_and_cam_plan(self) -> None:
        """Golden Case 1: 围绕中心均布 6 个 Ø20 深 5mm 六角盲腔（Ø56 分度圆），必须输出 6 个精确正六边形并成功生成 CAM 刀路。"""
        part = _make_base_part()
        feats = compile_parametric_spec(
            {
                "shape": "polygon",
                "action": "cut",
                "name": "六角盲腔",
                "sides": 6,
                "diameter": 20,
                "depth": 5,
                "pattern": {"kind": "circular", "count": 6, "bcd": 56},
            },
            part,
        )
        self.assertEqual(len(feats), 6)
        for f in feats:
            self.assertEqual(f.type, "pocket")
            self.assertEqual(len(f.polygon_points), 6)
            self.assertEqual(f.corner_radius, 0.0)
            self.assertAlmostEqual(math.hypot(f.x - 50.0, f.y - 40.0), 28.0, delta=0.1)
            for px, py in f.polygon_points:
                self.assertAlmostEqual(math.hypot(px - f.x, py - f.y), 10.0, delta=0.1)

        part.features = feats
        res = self.client.post(
            "/api/plan",
            json={"part": part.model_dump(), "machine_id": "mitsubishi_m70_manual", "origin_mode": "top_center"},
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertGreaterEqual(len(data["operations"]), 6)

    def test_arc_slot_and_curved_s_slot_compile_and_plan(self) -> None:
        """Golden Case 2: 弯曲圆弧槽 (arc_slot) 与 S 形样条弯曲槽 (curved_path) 生成高密封闭轮廓 + 中心曲线并成功出刀路。"""
        part = _make_base_part()
        arc_feats = compile_parametric_spec(
            {
                "shape": "arc_slot",
                "action": "cut",
                "cx": 50,
                "cy": 40,
                "arc_radius": 24,
                "start_deg": 20,
                "end_deg": 160,
                "slot_width": 6,
                "depth": 5,
            },
            part,
            id_prefix="f_arc",
        )
        self.assertEqual(len(arc_feats), 1)
        af = arc_feats[0]
        self.assertEqual(af.type, "slot")
        self.assertGreaterEqual(len(af.polygon_points), 60)
        self.assertEqual(len(af.engrave_strokes), 1)
        self.assertGreaterEqual(len(af.engrave_strokes[0]), 50)

        s_feats = compile_parametric_spec(
            {
                "shape": "curved_path",
                "action": "cut",
                "slot_width": 6,
                "depth": 4,
                "control_points": [[20, 20], [40, 55], [60, 25], [80, 58]],
            },
            part,
            id_prefix="f_spl",
        )
        self.assertEqual(len(s_feats), 1)
        sf = s_feats[0]
        self.assertEqual(sf.type, "slot")
        self.assertGreaterEqual(len(sf.polygon_points), 40)
        self.assertEqual(len(sf.engrave_strokes), 1)

        part.features = [af, sf]
        res = self.client.post(
            "/api/plan",
            json={"part": part.model_dump(), "machine_id": "mitsubishi_m70_manual", "origin_mode": "top_center"},
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertGreater(len(data["toolpath_segments"]), 40)
        arc_op = next(o for o in data["operations"] if o["feature_id"].startswith("f_arc"))
        self.assertEqual(arc_op["op_type"], "slot_mill")

    def test_star_boss_and_rotated_slot(self) -> None:
        """Golden Case 3: 五角星凸台 + 45° 斜直槽。"""
        part = _make_base_part()
        star = compile_parametric_spec(
            {"shape": "star", "action": "boss", "sides": 5, "diameter": 26, "depth": 5},
            part,
            id_prefix="f_star",
        )[0]
        self.assertEqual(star.type, "boss")
        self.assertEqual(star.boss_shape, "polygon")
        self.assertEqual(len(star.polygon_points), 10)

        rslot = compile_parametric_spec(
            {"shape": "slot", "length": 30, "width": 8, "rotation_deg": 45, "depth": 6},
            part,
            id_prefix="f_rslot",
        )[0]
        self.assertEqual(rslot.type, "slot")
        self.assertGreaterEqual(len(rslot.polygon_points), 20)
        self.assertEqual(len(rslot.engrave_strokes), 1)

    def test_atomic_operations_preserve_stock_and_fillets(self) -> None:
        """Golden Case 4: 原子操作在增量修改时严格保护精料无毛坯(has_stock=False)、已有圆角与无关特征。"""
        base = _make_base_part(has_stock=False)
        base.features = [
            FeatureItem(id="f_keep", name="保留型腔", type="pocket", x=25, y=40, length=16, width=16, depth=5),
            FeatureItem(id="f_old_h", name="旧孔", type="hole", x=75, y=40, diameter=8, depth=20, through=True),
        ]
        next_part, logs = apply_atomic_operations(
            base,
            [
                {
                    "op": "replace_by_type",
                    "replace_types": ["hole"],
                    "spec": {
                        "shape": "hole",
                        "thread_spec": "M6",
                        "depth": 12,
                        "pattern": {"kind": "linear", "count": 2, "spacing": 24, "cx": 65, "cy": 40},
                    },
                },
                {"op": "set_part_dimensions", "length_x": 120},
                {"op": "update_feature", "feature_id": "f_keep", "dx": 5, "dy": -3},
            ],
        )
        self.assertTrue(len(logs) >= 3)
        self.assertFalse(next_part.has_stock)
        self.assertEqual(next_part.stock_x, 120.0)
        self.assertEqual(next_part.stock_top_allowance, 0.0)
        self.assertEqual(next_part.edge_fillet, 6.0)
        self.assertEqual(next_part.top_fillet, 2.0)
        holes = [f for f in next_part.features if f.type == "hole"]
        self.assertEqual(len(holes), 2)
        for h in holes:
            self.assertEqual(h.thread_spec, "M6")
            self.assertAlmostEqual(h.diameter or 0.0, 5.0, delta=0.05)
        kept = next(f for f in next_part.features if f.id == "f_keep")
        self.assertEqual(kept.x, 30.0)
        self.assertEqual(kept.y, 37.0)

    def test_consistency_verifier_catches_hallucinations(self) -> None:
        """Golden Case 5: 言行一致守门员自动修补摘要声称但模型漏填的多边形、螺纹孔与顶边圆角。"""
        part = _make_base_part()
        part.top_fillet = 0.0
        part.features = [
            FeatureItem(id="f1", name="六角盲腔", type="pocket", x=50, y=40, length=20, width=20, depth=5),
            FeatureItem(id="f2", name="M6 螺纹孔", type="hole", x=20, y=40, diameter=6.0, depth=12, through=False),
        ]
        repaired, notes = verify_and_repair_part_consistency(
            part,
            summary="已建 1 个六角盲腔、1 个 M6 螺纹孔，并给顶部四边倒 R3 圆角",
            user_prompt="中间加六角盲腔，左侧加 M6 螺纹孔，顶部四边倒 R3 圆角",
        )
        self.assertEqual(len(repaired.features[0].polygon_points), 6)
        self.assertEqual(repaired.features[1].thread_spec, "M6")
        self.assertAlmostEqual(repaired.features[1].diameter or 0.0, 5.0, delta=0.05)
        self.assertAlmostEqual(repaired.top_fillet, 3.0, delta=0.05)
        self.assertGreaterEqual(len(notes), 3)


if __name__ == "__main__":
    unittest.main()
