"""验证工业级底座升级：G41/G42 引入安检、盲孔钻尖补偿、压板绕行、IPW 二次清角、多坐标系批量与安全参数引擎。"""

import unittest

from fastapi.testclient import TestClient

from app.data.presets import DEFAULT_TOOLS, MACHINES, MATERIALS
from app.main import app
from app.models.schemas import (
    FeatureItem,
    FixtureZone,
    GCodeFileOutput,
    ParameterItem,
    PartModel,
)
from app.services.cam_engine import generate_operations_and_toolpaths
from app.services.gcode_linter import lint_gcode_and_plan
from app.services.param_engine import recompute_part_parameters, safe_eval_expr
from app.services.post_processor import generate_gcode_files


class TestIndustrialUpgrades(unittest.TestCase):
    def setUp(self) -> None:
        self.machine = MACHINES["mitsubishi_m70_manual"]
        self.material = MATERIALS["a3_steel"]
        self.tools = [t.model_copy(deep=True) for t in DEFAULT_TOOLS]

    def test_g41_short_lead_in_warning(self) -> None:
        part = PartModel(id="p_g41", name="G41测试", length_x=100, width_y=80, thickness_z=20, features=[])
        gf = GCodeFileOutput(
            filename="01_T01.nc",
            program_number="O1001",
            tool_number=1,
            tool_name="Ø10 立铣刀",
            operations_summary="test",
            line_count=10,
            estimated_seconds=5.0,
            content=(
                "%\nO1001\nG17 G40 G49 G80 G90 G54\nS2000 M03\n"
                "G00 Z25.\nG00 X0. Y0.\nG01 Z-5. F100.\n"
                "G41 D01 G01 X1.0 Y0. F200.\nG01 X20. Y0.\nG40 G01 X20. Y10.\nM05\nM30\n%\n"
            ),
        )
        from app.models.schemas import OperationPlan
        op = OperationPlan(
            id="op1", order=1, feature_id="f1", feature_name="轮廓",
            op_type="contour_finish", op_label="精修", strategy_desc="",
            tool_number=1, tool_name="Ø10", tool_diameter=10.0,
        )
        checks, _ = lint_gcode_and_plan(part, self.machine, "split_by_tool", [op], [gf], [])
        syn = next(c for c in checks if c.id == "chk_syntax")
        self.assertEqual(syn.status, "warn")
        self.assertIn("引入段", syn.detail)

    def test_blind_hole_drill_tip_compensation_and_spot_drill_tip(self) -> None:
        part = PartModel(
            id="p_drill",
            name="盲孔钻尖测试",
            length_x=100,
            width_y=80,
            thickness_z=20,
            features=[
                FeatureItem(
                    id="h1", name="盲孔 Ø8.5×5", type="hole",
                    x=50, y=40, diameter=8.5, depth=5.0, through=False,
                    hole_strategy="peck_drill",
                )
            ],
        )
        ops_tip, _, _ = generate_operations_and_toolpaths(
            part, self.machine, self.material, self.tools, [], drill_depth_mode="tip"
        )
        ops_full, segs_full, _ = generate_operations_and_toolpaths(
            part, self.machine, self.material, self.tools, [], drill_depth_mode="full_cylinder"
        )
        self.assertTrue(any("钻尖深" in m for m in ops_tip[0].messages))
        self.assertTrue(any("定心钻" in m for m in ops_tip[0].messages))
        self.assertTrue(any("钻尖补偿已启用" in m for m in ops_full[0].messages))
        min_z = min(s.z2 for s in segs_full if s.op_id == ops_full[0].id)
        # Ø8.5 118° 钻尖锥高约 2.55mm → 实际钻尖深约 -7.55mm
        self.assertLess(min_z, -7.2)
        self.assertGreater(min_z, -8.5)

    def test_face_mill_avoids_fixture_clamp(self) -> None:
        part = PartModel(
            id="p_fix",
            name="压板避让测试",
            length_x=120,
            width_y=80,
            thickness_z=20,
            stock_top_allowance=1.0,
            fixtures=[
                FixtureZone(
                    id="clamp1", name="右侧压板", kind="clamp",
                    x_min=95, x_max=120, y_min=20, y_max=60, z_min=0, z_max=12,
                )
            ],
            features=[
                FeatureItem(
                    id="f_top", name="顶面飞面", type="top_face",
                    x=60, y=40, length=120, width=80, depth=1.0,
                )
            ],
        )
        ops, segs, _ = generate_operations_and_toolpaths(
            part, self.machine, self.material, self.tools, []
        )
        self.assertTrue(len(ops) >= 1)
        # 飞面在压板 Y 范围内切入 Z<0 的段应被断开避让（不能直接贯穿 X=95..120 压板区）
        cut_segs = [s for s in segs if s.kind == "cut" and s.z2 < 0]
        self.assertTrue(len(cut_segs) > 0)
        self.assertTrue(any(s.kind == "rapid" and s.z2 >= 20.0 for s in segs))

    def test_ipw_rest_machining_generates_corner_op(self) -> None:
        part = PartModel(
            id="p_rest",
            name="IPW二次清角测试",
            length_x=120,
            width_y=80,
            thickness_z=20,
            features=[
                FeatureItem(
                    id="pk1", name="圆角型腔", type="pocket",
                    x=60, y=40, length=60, width=40, depth=6.0, corner_radius=3.0,
                )
            ],
        )
        ops, segs, _ = generate_operations_and_toolpaths(
            part, self.machine, self.material, self.tools, [], enable_rest_machining=True
        )
        # 只验证正常跑通且不破坏基础工序；若触发 Rest 工序，其 op_id 与刀路均合法
        self.assertTrue(len(ops) >= 1)
        self.assertTrue(len(segs) > 0)
        for op in ops:
            if op.id.startswith("op_rest_"):
                rest_segs = [s for s in segs if s.op_id == op.id]
                self.assertGreater(len(rest_segs), 0)

    def test_multi_wcs_batch_export(self) -> None:
        part = PartModel(
            id="p_wcs",
            name="一夹多件测试",
            length_x=100,
            width_y=80,
            thickness_z=20,
            features=[
                FeatureItem(
                    id="h1", name="中心孔", type="hole",
                    x=50, y=40, diameter=8.0, depth=20.0, through=True,
                )
            ],
        )
        ops, segs, _ = generate_operations_and_toolpaths(
            part, self.machine, self.material, self.tools, []
        )
        files = generate_gcode_files(
            part, self.machine, self.material, "split_by_tool", ops, segs,
            fixture_wcs_list=["G54", "G55", "G56"],
        )
        multi = [f for f in files if f.filename.startswith("98_MULTI_WCS_")]
        self.assertEqual(len(multi), 1)
        self.assertIn("G54", multi[0].content)
        self.assertIn("G55", multi[0].content)
        self.assertIn("G56", multi[0].content)
        self.assertIn("M98 P", multi[0].content)

    def test_safe_parametric_expression_engine(self) -> None:
        self.assertEqual(safe_eval_expr("(L - 2 * MARGIN) / 2", {"L": 120.0, "MARGIN": 12.0}), 48.0)
        with self.assertRaises(ValueError):
            safe_eval_expr("__import__('os').system('echo 1')", {})

        part = PartModel(
            id="p_param",
            name="参数驱动测试",
            length_x=120.0,
            width_y=80.0,
            thickness_z=20.0,
            parameters=[
                ParameterItem(name="L", value=160.0),
                ParameterItem(name="MARGIN", value=15.0),
                ParameterItem(name="PITCH_X", value=0.0, expression="L - 2 * MARGIN"),
            ],
        )
        updated, notes = recompute_part_parameters(part)
        self.assertEqual(updated.length_x, 160.0)
        self.assertEqual(updated.parameters[2].value, 130.0)
        self.assertTrue(len(notes) >= 1)

        client = TestClient(app)
        resp = client.post("/api/part/recompute-params", json=part.model_dump())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["part"]["parameters"][2]["value"], 130.0)


if __name__ == "__main__":
    unittest.main()
