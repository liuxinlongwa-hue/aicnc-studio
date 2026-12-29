"""回归测试：覆盖全栈成熟度审计中修复的核心 CAM 安全、AI DSL 与 Linking 缺陷。"""
from __future__ import annotations

import unittest

from app.data.presets import DEFAULT_TOOLS, MACHINES, MATERIALS
from app.models.schemas import FeatureItem, PartModel, ToolpathSegment
from app.services.ai_dsl import apply_ai_dsl_ops
from app.services.cam_engine import generate_operations_and_toolpaths
from app.services.cam_linking import run_linking_pipeline
from app.services.cam_tooling import is_aluminum_material, is_hard_alloy_material, is_steel_material
from app.services.surface_toolpath import _apply_drop_cutter_offset


class TestMaturityAuditFixes(unittest.TestCase):
    def test_new_materials_covered_by_safety_families(self) -> None:
        for mid in ("ss_316", "steel_40cr", "ti_tc4", "a3_steel", "ss_304"):
            self.assertTrue(is_steel_material(MATERIALS[mid]), f"{mid} 应受钢/难加工材料保护")
        for mid in ("ss_304", "ss_316", "ti_tc4"):
            self.assertTrue(is_hard_alloy_material(MATERIALS[mid]), f"{mid} 应受高难加工合金保护")
        for mid in ("al_6061", "al_7075", "al_6063"):
            self.assertTrue(is_aluminum_material(MATERIALS[mid]), f"{mid} 应受铝合金家族识别")

    def test_linking_never_creates_diagonal_3axis_rapid(self) -> None:
        segs = [
            ToolpathSegment(kind="rapid", x1=0, y1=0, z1=-2, x2=0, y2=0, z2=25.0, op_id="op1", tool_number=1),
            ToolpathSegment(kind="rapid", x1=0, y1=0, z1=25.0, x2=30, y2=15, z2=25.0, op_id="op1", tool_number=1),
            ToolpathSegment(kind="rapid", x1=30, y1=15, z1=25.0, x2=30, y2=15, z2=2.0, op_id="op1", tool_number=1),
        ]
        cleaned, stats = run_linking_pipeline(segs, safe_z=25.0, clear_z=6.0)
        self.assertEqual(stats.lowered_retracts, 1)
        # 水平段必须保持纯水平（z1 == z2 == 6.0），绝不能出现三轴斜拉
        self.assertAlmostEqual(cleaned[1].z1, 6.0)
        self.assertAlmostEqual(cleaned[1].z2, 6.0)
        self.assertAlmostEqual(cleaned[2].z1, 6.0)

    def test_tap_tool_number_does_not_collide_with_default_drills(self) -> None:
        part = PartModel(
            id="p_tap_tno",
            name="攻丝刀号防撞测试",
            length_x=80,
            width_y=60,
            thickness_z=12,
            stock_x=84,
            stock_y=64,
            stock_z=13.5,
            material_id="a3_steel",
            features=[
                FeatureItem(
                    id="f_m6",
                    name="M6 螺纹孔",
                    type="hole",
                    x=40,
                    y=30,
                    diameter=5.0,
                    depth=10.0,
                    through=False,
                    thread_spec="M6",
                    enabled=True,
                ),
            ],
        )
        ops, _, _ = generate_operations_and_toolpaths(
            part=part,
            machine=MACHINES["mitsubishi_m70_manual"],
            material=MATERIALS["a3_steel"],
            tools=DEFAULT_TOOLS,
            overrides=[],
        )
        default_t_nums = {t.t_number for t in DEFAULT_TOOLS}
        tap_ops = [o for o in ops if o.op_type == "rigid_tap"]
        self.assertEqual(len(tap_ops), 1)
        self.assertNotIn(tap_ops[0].tool_number, default_t_nums)

    def test_ai_dsl_preserves_revolve_sweep_loft_params(self) -> None:
        part, _notes, errs, _ovs = apply_ai_dsl_ops(
            None,
            [
                {
                    "op": "add_sweep",
                    "name": "冷却管路",
                    "sweep_op": "cut",
                    "sweep_diameter": 8.0,
                    "sweep_path": [[10, 10, 0], [50, 10, -5], [80, 40, -5]],
                },
                {
                    "op": "add_loft",
                    "name": "渐变台",
                    "loft_op": "add",
                    "loft_height": 12.0,
                    "loft_sections": [
                        [[20, 20], [60, 20], [60, 60], [20, 60]],
                        [[30, 30], [50, 30], [50, 50], [30, 50]],
                    ],
                },
            ],
        )
        self.assertEqual(errs, [])
        sw = next(f for f in part.features if f.type == "sweep")
        lf = next(f for f in part.features if f.type == "loft")
        self.assertEqual(sw.sweep_op, "cut")
        self.assertEqual(len(sw.sweep_path), 3)
        self.assertEqual(lf.loft_height, 12.0)
        self.assertEqual(len(lf.loft_sections), 2)

    def test_drop_cutter_raises_center_over_step_wall(self) -> None:
        import numpy as np

        xs = np.linspace(0.0, 20.0, 41)
        ys = np.linspace(0.0, 20.0, 41)
        h = np.full((41, 41), -10.0)
        h[:, 20:] = 0.0  # 右半边是高台，左半边是低台阶
        h_cl = _apply_drop_cutter_offset(xs, ys, h, tool_radius=2.0, is_ball_nose=True)
        # 在高台边缘左侧 1.0mm（x=9.0，索引 18）处，半径 2.0mm 的球头刀必须抬高以避免侧刃过切高台
        self.assertGreater(h_cl[20, 18], -5.0)


if __name__ == "__main__":
    unittest.main()
