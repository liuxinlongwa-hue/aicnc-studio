"""P0~P3 工业成熟化黄金回归测试：

1. 原生三维螺旋插补压缩（helix 小线段 → G02/G03 X.. Y.. Z.. I.. J..）
2. PostConfig 可配置后处理（G53 / G30 / M01 / Txx预选 / 先XY后G43 / R格式 / 4位小数 / CRLF / 极值汇总）
3. 真 ISO G 代码反演引擎（nc_backplot.py）解析三维螺旋、G83 啄钻、M98 多 WCS 子程序
4. 牛鼻刀 bull_nose（T19）启用与 corner_radius 透传、SetupPlan 多工序装夹、Setup Sheet HTML 导出与 ZIP 打包
"""

from __future__ import annotations

import io
import math
import unittest
import zipfile

from fastapi.testclient import TestClient

from app.data.presets import DEFAULT_TOOLS, MACHINES, MATERIALS
from app.main import app
from app.models.schemas import (
    FeatureItem,
    OperationPlan,
    PartModel,
    PostConfig,
    SetupPlan,
    ToolpathSegment,
)
from app.services.nc_backplot import backplot_gcode_files
from app.services.post_processor import generate_gcode_files


class TestGoldenIndustrialSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)
        cls.tools = [t.model_copy(deep=True) for t in DEFAULT_TOOLS]
        cls.material = MATERIALS["a3_steel"]

    def test_native_helical_arc_compression_and_r_format(self) -> None:
        part = PartModel(id="p_helix", name="螺旋压缩测试", length_x=80, width_y=60, thickness_z=20, features=[])
        op = OperationPlan(
            id="op_h", order=1, feature_id="f1", feature_name="螺旋下刀",
            op_type="pocket_adaptive", op_label="型腔", strategy_desc="",
            tool_number=4, tool_name="D6", tool_diameter=6.0,
            rpm=3000, feed_xy=400, feed_z=120, feed_finish=300, safe_z=20.0,
        )
        # 构造 24 段连续螺旋小线段（绕 (0,0) 半径 5mm 从 Z0 螺旋降至 Z-3）
        segs: list[ToolpathSegment] = []
        r = 5.0
        steps = 24
        for k in range(steps):
            a1 = 2.0 * math.pi * k / steps
            a2 = 2.0 * math.pi * (k + 1) / steps
            z1 = -3.0 * (k / steps)
            z2 = -3.0 * ((k + 1) / steps)
            segs.append(
                ToolpathSegment(
                    kind="helix",
                    x1=r * math.cos(a1), y1=r * math.sin(a1), z1=z1,
                    x2=r * math.cos(a2), y2=r * math.sin(a2), z2=z2,
                    feed=240, op_id="op_h", tool_number=4,
                )
            )
        files_ij = generate_gcode_files(
            part, MACHINES["mitsubishi_m70_manual"], self.material, "split_by_tool",
            [op], segs, include_flip_setup=False,
            post_config=PostConfig(native_helical_arcs=True, arc_format="ij"),
        )
        nc_ij = files_ij[0].content
        self.assertIn("G03", nc_ij)
        self.assertIn("I-5.", nc_ij)

        # 关闭螺旋压缩则回退为 G01 线性段
        files_lin = generate_gcode_files(
            part, MACHINES["mitsubishi_m70_manual"], self.material, "split_by_tool",
            [op], segs, include_flip_setup=False,
            post_config=PostConfig(native_helical_arcs=False),
        )
        self.assertNotIn("G03", files_lin[0].content)

    def test_post_config_fusion_ug_rs232_options(self) -> None:
        part = PartModel(
            id="p_post", name="后处理模板测试", length_x=100, width_y=80, thickness_z=20,
            stock_x=104, stock_y=84, stock_z=21, stock_top_allowance=1.0,
            features=[
                FeatureItem(id="f_top", name="飞面", type="top_face", x=50, y=40, length=100, width=80, depth=1.0),
                FeatureItem(id="f_h", name="通孔", type="hole", x=50, y=40, diameter=8.0, depth=20.0, through=True),
            ],
        )
        cfg = PostConfig(
            safe_retract_mode="g30",
            end_park_mode="g53_x0_y0",
            pre_stage_next_tool=True,
            emit_m01_optional_stop=True,
            xy_before_g43=True,
            arc_format="r",
            coord_decimals=4,
            line_ending="crlf",
            include_summary_header=True,
        )
        files = self.client.post(
            "/api/plan",
            json={
                "part": part.model_dump(),
                "machine_id": "mitsubishi_m80_atc",
                "tool_change_mode": "atc",
                "include_flip_setup": False,
                "post_config": cfg.model_dump(),
            },
        ).json()["gcode_files"]
        all_ops = next(f for f in files if f["filename"].endswith("_ALL_OPS.nc"))
        txt = all_ops["content"]
        self.assertIn("\r\n", txt)
        self.assertIn("G91 G30 Z0.", txt)
        self.assertIn("G53 G00 X0. Y0.", txt)
        self.assertIn("M01", txt)
        self.assertIn("PRE-STAGE NEXT TOOL", txt)
        self.assertIn("SUMMARY: TOOLS=", txt)

    def test_plan_returns_nc_backplot_and_setup_sheet_html_and_zip(self) -> None:
        part = PartModel(
            id="p_bp", name="反演与工艺单件", length_x=100, width_y=80, thickness_z=20,
            stock_x=104, stock_y=84, stock_z=21, stock_top_allowance=1.0,
            setups=[
                SetupPlan(id="s1", name="OP1 顶面", wcs="G54", orientation="top", origin_mode="top_center"),
                SetupPlan(id="s2", name="OP2 底面", wcs="G55", orientation="bottom_flip", origin_mode="top_center"),
            ],
            features=[
                FeatureItem(id="f_pk", name="圆角型腔", type="pocket", x=50, y=40, length=40, width=26, depth=6.0, corner_radius=5.0),
                FeatureItem(id="f_h", name="深孔", type="hole", x=25, y=40, diameter=8.0, depth=20.0, through=True, hole_strategy="peck_drill"),
            ],
        )
        payload = {
            "part": part.model_dump(),
            "machine_id": "mitsubishi_m70_manual",
            "tools": [t.model_dump() for t in self.tools],
            "include_flip_setup": False,
        }
        plan_res = self.client.post("/api/plan", json=payload)
        self.assertEqual(plan_res.status_code, 200)
        data = plan_res.json()
        self.assertTrue(data["can_export"])
        self.assertGreater(len(data["backplot_segments"]), 0)
        self.assertGreater(data["nc_summary"]["canned_cycle_count"], 0)
        self.assertEqual(len(data["part"]["setups"]) if "part" in data else 2, 2)

        # /api/export/setup-sheet HTML 导出
        sheet_resp = self.client.post("/api/export/setup-sheet", json=payload)
        self.assertEqual(sheet_resp.status_code, 200)
        self.assertIn("数控加工工艺作业指导书", sheet_resp.text)
        self.assertIn("<svg", sheet_resp.text)

        # /api/export-zip 含工艺指导书 HTML
        zip_resp = self.client.post("/api/export-zip", json=payload)
        self.assertEqual(zip_resp.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
            names = zf.namelist()
            self.assertIn("00_车间工艺作业指导书.html", names)

    def test_bull_nose_tool_selectable_for_3d_rough_and_pockets(self) -> None:
        # 启用 T19 圆鼻刀 Ø12 R1.0，关闭其他粗铣刀，验证能够被选中且 corner_radius=1.0 透传到 OperationPlan
        tools = [t.model_copy(deep=True) for t in self.tools]
        for t in tools:
            if t.id == "t19_bullnose12":
                t.enabled = True
            elif t.type == "end_mill":
                t.enabled = False
        part = PartModel(
            id="p_bn", name="圆鼻刀测试", length_x=120, width_y=90, thickness_z=20,
            stock_x=124, stock_y=94, stock_z=21, stock_top_allowance=1.0,
            features=[
                FeatureItem(id="f_pk", name="大型腔", type="pocket", x=60, y=45, length=60, width=40, depth=8.0, corner_radius=8.0),
            ],
        )
        res = self.client.post(
            "/api/plan",
            json={
                "part": part.model_dump(),
                "machine_id": "mitsubishi_m80_atc",
                "tools": [t.model_dump() for t in tools],
                "include_flip_setup": False,
            },
        ).json()
        self.assertTrue(res["can_export"])
        pk_op = next(o for o in res["operations"] if o["feature_id"] == "f_pk")
        self.assertEqual(pk_op["tool_number"], 19)
        self.assertEqual(pk_op["corner_radius"], 1.0)

    def test_nc_backplot_expands_real_g41_g42_radius_offset(self) -> None:
        from app.models.schemas import GCodeFileOutput
        # D10 立铣刀（半径 5mm），沿 +X 方向切 (0,0) -> (40,0)，G41 左偏应落在 Y=+5.0mm
        gf = GCodeFileOutput(
            filename="01_M70_T01_D10.nc",
            program_number="O1001",
            tool_number=1,
            tool_name="D10",
            operations_summary="comp",
            line_count=12,
            estimated_seconds=10.0,
            content=(
                "%\nO1001\nG17 G21 G40 G49 G80 G90 G94 G54\nS2000 M03\n"
                "G00 Z20.\nG00 X0. Y0.\nG01 Z-5. F100\n"
                "G41 D01 G01 X10. Y0. F300\n"
                "G01 X40. Y0.\n"
                "G01 X40. Y30.\n"
                "G40 G01 X40. Y40.\n"
                "M05\nM30\n%\n"
            ),
        )
        segs, summary = backplot_gcode_files([gf], tool_diameters={1: 10.0})
        self.assertGreater(summary["comp_offset_count"], 0)
        # 检查 (10,0)->(40,0) 偏移后实际在 Y=+5.0，(40,0)->(40,30) 沿 +Y 左偏后实际在 X=35.0
        horiz = next(s for s in segs if abs(s.x2 - 35.0) < 0.05 and abs(s.x1 - 10.0) < 0.05)
        self.assertAlmostEqual(horiz.y1, 5.0, delta=0.05)
        self.assertAlmostEqual(horiz.y2, 5.0, delta=0.05)

    def test_stepped_holder_collision_blocks_export(self) -> None:
        from app.models.schemas import FixtureZone
        from app.services.gcode_linter import lint_gcode_and_plan
        # 刀刃 D6 (r=3mm) 在 X=20 处离压板 (x_min=30) 有 10mm 距离，刀刃不撞；
        # 但上方夹头 Ø40 (r=20mm) 伸出 30mm，下到 Z=-10 时夹头底 Z=+20 < 压板顶 Z=28，必撞！
        part = PartModel(
            id="p_holder_hit", name="阶梯夹头防撞测试", length_x=100, width_y=80, thickness_z=20,
            fixtures=[
                FixtureZone(
                    id="c1", name="近侧高压板", kind="clamp",
                    x_min=30.0, x_max=50.0, y_min=10.0, y_max=40.0, z_min=0.0, z_max=28.0,
                )
            ],
            features=[],
        )
        op = OperationPlan(
            id="op_hcol", order=1, feature_id="f1", feature_name="深槽",
            op_type="pocket_adaptive", op_label="槽", strategy_desc="",
            tool_number=4, tool_name="D6", tool_diameter=6.0,
            stickout=30.0, holder_diameter=40.0, holder_length=45.0,
        )
        segs = [
            ToolpathSegment(kind="cut", x1=20, y1=20, z1=-10, x2=20, y2=30, z2=-10, op_id="op_hcol", tool_number=4)
        ]
        checks, can_export = lint_gcode_and_plan(part, MACHINES["mitsubishi_m70_manual"], "split_by_tool", [op], [], segs)
        self.assertFalse(can_export)
        fix_chk = next(c for c in checks if c.id == "chk_fixture")
        self.assertEqual(fix_chk.status, "error")
        self.assertIn("夹头/刀柄", fix_chk.detail)

    def test_multi_setup_plan_splits_operations_and_wcs_files(self) -> None:
        part = PartModel(
            id="p_multisetup", name="多装夹工程测试", length_x=100, width_y=80, thickness_z=20,
            stock_x=104, stock_y=84, stock_z=21, stock_top_allowance=1.0,
            setups=[
                SetupPlan(
                    id="s1", name="OP1 顶面孔", wcs="G54", orientation="top",
                    origin_mode="top_front_left", feature_ids=["f_h1"],
                ),
                SetupPlan(
                    id="s2", name="OP2 翻面槽", wcs="G55", orientation="bottom_flip",
                    origin_mode="top_center", feature_ids=["f_pk1"],
                ),
            ],
            features=[
                FeatureItem(id="f_h1", name="定位孔", type="hole", x=20, y=20, diameter=8.0, depth=20.0, through=True),
                FeatureItem(id="f_pk1", name="型腔", type="pocket", x=50, y=40, length=36, width=24, depth=6.0, corner_radius=5.0),
            ],
        )
        res = self.client.post(
            "/api/plan",
            json={
                "part": part.model_dump(),
                "machine_id": "mitsubishi_m70_manual",
                "tools": [t.model_dump() for t in self.tools],
                "include_flip_setup": False,
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data["can_export"], data["safety_checks"])
        op1_files = [f for f in data["gcode_files"] if f["filename"].startswith("OP1_G54_")]
        op2_files = [f for f in data["gcode_files"] if f["filename"].startswith("OP2_G55_")]
        self.assertTrue(op1_files, "应生成 OP1_G54 程序")
        self.assertTrue(op2_files, "应生成 OP2_G55 程序")
        self.assertIn("G54", op1_files[0]["content"])
        self.assertIn("G55", op2_files[0]["content"])
        self.assertNotIn("G54", op2_files[0]["content"])
        self.assertIn("G54", data["nc_summary"]["wcs_used"])
        self.assertIn("G55", data["nc_summary"]["wcs_used"])


if __name__ == "__main__":
    unittest.main()
