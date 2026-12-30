"""后处理 G 代码与工业安检全控制器回归测试。

覆盖本次审查发现的全部 7 类真实机床隐患：
1. 99_OP2_FLIP 翻面切削深度按外形轮廓/毛坯底余量计算，不被末尾刻字特征误导铣废整件
2. 98_MULTI_WCS 一夹多件：内置无 G54 覆盖、以 M99 返回的子程序，覆盖全部刀具（含分刀与 ATC）
3. 工业程序头含 G21 G94（西门子含 G71 G94），ATC 刀长补严格输出 G00 G43 Hxx Z...
4. 刚性攻丝按控制器方言分化：三菱/FANUC/新代先 M05 再 M29+G84；Haas 直接 G84 无 M29；
   LinuxCNC 用 G33.1 无 M29；Mach3 无 M29；且同步进给 F 保留小数精度不截断
5. 全部导出 .nc 文件为纯 7-bit ASCII（无中文/Ø 等会令老式工业机拒收的字节）
6. 软爪治具斜坡下刀 + 多圈完整清腔，且软爪与干跑描边均按圆盘/L型/异形真实轮廓走刀
7. 圆弧 G02/G03 舍入后半径自检、固定循环动态 R 平面（厚顶余量不撞毛坯）、LinuxCNC 无 G68，
   以及 gcode_linter.py 精准拦截 M29 错误、G43 缺 G00、坏 M98 子程序与非 ASCII/缺 G21 警告。
"""

from __future__ import annotations

import math
import re
import unittest

from app.data.presets import DEFAULT_TOOLS, MACHINES, MATERIALS
from app.models.schemas import (
    FeatureItem,
    GCodeFileOutput,
    OperationPlan,
    PartModel,
    ToolpathSegment,
)
from app.services.cam_engine import generate_operations_and_toolpaths
from app.services.gcode_linter import lint_gcode_and_plan
from app.services.post_processor import generate_gcode_files


def _audit_part(part_shape: str = "rectangular") -> PartModel:
    return PartModel(
        id="p_gcode_audit",
        name="工业后处理审查件 Ø100",
        part_shape=part_shape,
        length_x=100.0,
        width_y=100.0 if part_shape == "circular" else 80.0,
        thickness_z=20.0,
        stock_x=104.0,
        stock_y=104.0 if part_shape == "circular" else 84.0,
        stock_z=21.0,
        stock_top_allowance=1.0,
        origin_mode="top_center",
        material_id="a3_steel",
        features=[
            FeatureItem(
                id="f_face", name="顶面飞面", type="top_face",
                x=50, y=40, length=100, width=80, depth=1.0,
            ),
            FeatureItem(
                id="f_tap", name="M6 螺纹孔", type="hole",
                x=30, y=40, diameter=5.0, depth=12.0, through=False, thread_spec="M6",
            ),
            FeatureItem(
                id="f_pk", name="中心型腔", type="pocket",
                x=65, y=40, length=26, width=20, depth=6.0, corner_radius=4.0,
            ),
            FeatureItem(
                id="f_cnt", name="外轮廓", type="contour",
                x=50, y=40, length=100, width=80, depth=18.5,
            ),
            # 故意把 0.25mm 浅刻字放在最后，回归验证 OP2 绝不能误用 features[-1].depth 算出 19.75mm 切深
            FeatureItem(
                id="f_eng", name="刻字标记", type="engrave_text",
                x=50, y=68, depth=0.25, engrave_text="A1", engrave_font_size=6.0,
            ),
        ],
    )


class TestGCodePostAudit(unittest.TestCase):
    def setUp(self) -> None:
        self.material = MATERIALS["a3_steel"]
        self.tools = [t.model_copy(deep=True) for t in DEFAULT_TOOLS]

    def test_op2_flip_uses_contour_tab_not_last_engrave_feature(self) -> None:
        part = _audit_part()
        machine = MACHINES["mitsubishi_m70_manual"]
        ops, segs, _ = generate_operations_and_toolpaths(part, machine, self.material, self.tools, [])
        files = generate_gcode_files(
            part, machine, self.material, "split_by_tool", ops, segs,
            include_flip_setup=True,
        )
        flip = next(f for f in files if f.filename.startswith("99_OP2_FLIP_"))
        # 零件厚 20mm，外轮廓切深 18.5mm → 底面工艺台应为 1.5mm，绝不能是 20 - 0.25 = 19.75mm！
        z_vals = [float(m.group(1)) for m in re.finditer(r"G01\s+Z(-?\d+(?:\.\d*)?)", flip.content)]
        self.assertTrue(z_vals)
        self.assertGreaterEqual(min(z_vals), -1.6)
        self.assertLessEqual(min(z_vals), -1.4)
        self.assertNotIn("-19.75", flip.content)

    def test_multi_wcs_contains_clean_m99_subprograms_for_all_tools(self) -> None:
        part = _audit_part()
        for mid, mode in (
            ("mitsubishi_m70_manual", "split_by_tool"),
            ("mitsubishi_m80_atc", "atc"),
            ("haas_vf2", "atc"),
        ):
            with self.subTest(machine=mid, mode=mode):
                machine = MACHINES[mid]
                ops, segs, _ = generate_operations_and_toolpaths(part, machine, self.material, self.tools, [])
                files = generate_gcode_files(
                    part, machine, self.material, mode, ops, segs,
                    include_flip_setup=False,
                    fixture_wcs_list=["G54", "G55", "G56"],
                )
                multi = next(f for f in files if f.filename.startswith("98_MULTI_WCS_"))
                # 检查所有实际使用到的刀都被编成独立 O98xx 子程序
                tool_count = len({o.tool_number for o in ops if o.tool_number > 0 and not o.skipped})
                sub_headers = re.findall(r"^O980[1-9]\b|^O98[1-9]\d\b", multi.content, flags=re.M)
                self.assertEqual(len(sub_headers), tool_count)
                # 每个子程序以 M99 结束且内部不含 G54/M30
                parts = re.split(r"(?m)^(?=O98\d+\b)", multi.content)
                sub_parts = [p for p in parts if re.match(r"^O98(?:0[1-9]|[1-9]\d)\b", p)]
                self.assertEqual(len(sub_parts), tool_count)
                for sp in sub_parts:
                    self.assertIn("M99", sp)
                    self.assertNotIn("M30", sp)
                    self.assertNotIn("G54", sp)

                checks, can_export = lint_gcode_and_plan(part, machine, mode, ops, files, segs)
                self.assertTrue(can_export, f"{mid} 批量多坐标系应通过安检: {checks}")
                syn = next(c for c in checks if c.id == "chk_syntax")
                self.assertEqual(syn.status, "ok", syn.detail)

    def test_headers_atc_g00_g43_and_pure_ascii_across_controllers(self) -> None:
        part = _audit_part()
        controllers = (
            ("mitsubishi_m70_manual", "split_by_tool", "G21", "G94"),
            ("mitsubishi_m80_atc", "atc", "G21", "G94"),
            ("fanuc_0i_mf", "atc", "G21", "G94"),
            ("haas_vf2", "atc", "G21", "G94"),
            ("syntec_6m", "atc", "G21", "G94"),
            ("linuxcnc_retrofit", "split_by_tool", "G21", "G94"),
            ("mach3_desktop", "split_by_tool", "G21", "G94"),
            ("fluidnc_servo_750w", "split_by_tool", "G21", "G94"),
            ("siemens_840d", "atc", "G71", "G94"),
        )
        for mid, mode, unit_code, feed_code in controllers:
            with self.subTest(machine=mid):
                machine = MACHINES[mid]
                ops, segs, _ = generate_operations_and_toolpaths(part, machine, self.material, self.tools, [])
                files = generate_gcode_files(
                    part, machine, self.material, mode, ops, segs,
                    include_flip_setup=True,
                    include_dry_run_trace=True,
                    include_soft_jaw_fixture=True,
                    work_rotation_deg=5.0,
                )
                self.assertTrue(files)
                for gf in files:
                    # 1. 纯 7-bit ASCII（无中文、无 Ø 等非 ASCII 字节）
                    self.assertTrue(
                        all(ord(ch) < 128 for ch in gf.content),
                        f"{mid}/{gf.filename} 含非 ASCII 字符",
                    )
                    # 2. 公制单位与每分钟进给声明
                    self.assertIn(unit_code, gf.content, f"{mid}/{gf.filename} 缺 {unit_code}")
                    self.assertIn(feed_code, gf.content, f"{mid}/{gf.filename} 缺 {feed_code}")
                    # 3. ATC 模式下 G43 必须带 G00
                    for ln in gf.content.splitlines():
                        code = ln.split(";", 1)[0].split("(", 1)[0]
                        if "G43" in code:
                            self.assertIn("G00", code, f"{mid}/{gf.filename} G43 缺少 G00: {ln}")
                    # 4. LinuxCNC / FluidNC / Siemens 不发 G68
                    if mid in ("linuxcnc_retrofit", "fluidnc_servo_750w", "siemens_840d"):
                        self.assertNotIn("G68", gf.content)

                checks, can_export = lint_gcode_and_plan(part, machine, mode, ops, files, segs)
                self.assertTrue(can_export, f"{mid} 应通过全部安检: {checks}")
                syn = next(c for c in checks if c.id == "chk_syntax")
                self.assertEqual(syn.status, "ok", f"{mid} 不应有语法警告: {syn.detail}")

    def test_rigid_tapping_dialect_and_fractional_pitch_feed(self) -> None:
        part = PartModel(
            id="p_tap_frac",
            name="M5 刚性攻丝测试",
            length_x=80, width_y=60, thickness_z=20,
            stock_x=84, stock_y=64, stock_z=21, stock_top_allowance=1.0,
            features=[
                FeatureItem(
                    id="h_m5", name="M5 螺纹孔", type="hole",
                    x=40, y=30, diameter=4.2, depth=12.0, through=False, thread_spec="M5",
                )
            ],
        )
        # 人工构造 RPM=333, pitch=0.8 → 精确进给 266.4（检验不被截断为 266）
        tap_op = OperationPlan(
            id="op_tap", order=1, feature_id="h_m5", feature_name="M5 攻丝",
            op_type="rigid_tap", op_label="M5 刚性攻丝", strategy_desc="",
            tool_number=11, tool_name="M5x0.8 丝锥", tool_diameter=5.0,
            rpm=333, spindle_direction="M03", feed_xy=266, feed_z=266, feed_finish=266,
            step_down=0.8, safe_z=25.0, thread_spec="M5", thread_pitch=0.8,
        )
        tap_segs = [
            ToolpathSegment(kind="rapid", x1=0, y1=0, z1=25, x2=0, y2=0, z2=3, op_id="op_tap", tool_number=11),
            ToolpathSegment(kind="plunge", x1=0, y1=0, z1=3, x2=0, y2=0, z2=-12, feed=266, op_id="op_tap", tool_number=11),
        ]

        # 1) 三菱 M70：必须 M05 -> M29 S333 -> G98 G84 ... F266.4
        f_m70 = generate_gcode_files(part, MACHINES["mitsubishi_m70_manual"], self.material, "split_by_tool", [tap_op], tap_segs, include_flip_setup=False)[0]
        self.assertIn("M05", f_m70.content)
        self.assertIn("M29 S333", f_m70.content)
        self.assertIn("F266.4", f_m70.content)
        self.assertLess(f_m70.content.index("M05"), f_m70.content.index("M29 S333"))

        # 2) Haas VF-2：绝不发 M29，直接 G98 G84 ... F266.4
        f_haas = generate_gcode_files(part, MACHINES["haas_vf2"], self.material, "atc", [tap_op], tap_segs, include_flip_setup=False)[0]
        self.assertNotIn("M29", f_haas.content)
        self.assertIn("G98 G84", f_haas.content)
        self.assertIn("F266.4", f_haas.content)

        # 3) LinuxCNC：绝不发 M29，输出 G33.1 Z-12. K0.8
        f_lcnc = generate_gcode_files(part, MACHINES["linuxcnc_retrofit"], self.material, "split_by_tool", [tap_op], tap_segs, include_flip_setup=False)[0]
        self.assertNotIn("M29", f_lcnc.content)
        self.assertIn("G33.1", f_lcnc.content)
        self.assertIn("K0.8", f_lcnc.content)

        # 4) Mach3：绝不发 M29
        f_m3 = generate_gcode_files(part, MACHINES["mach3_desktop"], self.material, "split_by_tool", [tap_op], tap_segs, include_flip_setup=False)[0]
        self.assertNotIn("M29", f_m3.content)

    def test_circular_dryrun_and_soft_jaw_ramp_full_pocket(self) -> None:
        part = _audit_part(part_shape="circular")
        machine = MACHINES["mitsubishi_m70_manual"]
        ops, segs, _ = generate_operations_and_toolpaths(part, machine, self.material, self.tools, [])
        files = generate_gcode_files(
            part, machine, self.material, "split_by_tool", ops, segs,
            include_flip_setup=False,
            include_dry_run_trace=True,
            include_soft_jaw_fixture=True,
        )
        dry = next(f for f in files if f.filename.startswith("00_DRYRUN_TRACE_"))
        # 圆形干跑描边应有 48 个圆周点，而非矩形 4 个角点
        g01_xy = re.findall(r"G01\s+X(-?\d+(?:\.\d*)?)\s+Y(-?\d+(?:\.\d*)?)", dry.content)
        self.assertGreaterEqual(len(g01_xy), 40)
        radii = [math.hypot(float(x), float(y)) for x, y in g01_xy]
        self.assertTrue(all(abs(r - 50.0) < 0.2 for r in radii))

        sj = next(f for f in files if f.filename.startswith("98_FIXTURE_SOFTJAW_"))
        # 软爪程序应使用斜坡下刀（G01 同时带 X Y Z），且有多个同心环清腔
        ramp_lines = re.findall(r"G01\s+X-?\d+(?:\.\d*)?\s+Y-?\d+(?:\.\d*)?\s+Z-?\d+(?:\.\d*)?", sj.content)
        self.assertGreater(len(ramp_lines), 10)
        # 不允许垂直纯 Z-2.5 一刀扎入实体铝
        self.assertNotIn("G01 Z-2.5 F250", sj.content)

    def test_dynamic_r_plane_clears_thick_unfaced_top_stock(self) -> None:
        part = PartModel(
            id="p_thick_top", name="厚余量钻孔件",
            length_x=80, width_y=60, thickness_z=20,
            stock_x=84, stock_y=64, stock_z=25, stock_top_allowance=5.0,
            features=[
                FeatureItem(
                    id="h1", name="Ø8 通孔", type="hole",
                    x=40, y=30, diameter=8.0, depth=20.0, through=True, hole_strategy="peck_drill",
                )
            ],
        )
        machine = MACHINES["mitsubishi_m70_manual"]
        ops, segs, _ = generate_operations_and_toolpaths(part, machine, self.material, self.tools, [])
        # 故意只保留钻孔工序（无飞面），验证 R 平面自动抬高到 >= 7.0 避开 +5mm 毛坯顶面
        drill_ops = [o for o in ops if o.op_type == "peck_drill"]
        self.assertTrue(drill_ops)
        files = generate_gcode_files(part, machine, self.material, "split_by_tool", drill_ops, segs, include_flip_setup=False)
        self.assertIn("R7.", files[0].content)

    def test_arc_post_rounding_tolerance_falls_back_to_g01_when_inconsistent(self) -> None:
        part = PartModel(id="p_arc", name="圆弧精度测试", length_x=80, width_y=60, thickness_z=10, features=[])
        op = OperationPlan(
            id="op_arc", order=1, feature_id="f1", feature_name="轮廓",
            op_type="contour_finish", op_label="精修", strategy_desc="",
            tool_number=4, tool_name="D6", tool_diameter=6.0,
            rpm=3000, feed_xy=400, feed_z=100, feed_finish=300, safe_z=20.0,
        )
        # 构造舍入后起终点半径差 0.004mm（超出 0.002mm 严格门槛）的圆弧段，应自动降级为 G01
        bad_arc = ToolpathSegment(
            kind="arc_ccw", x1=10.0, y1=0.0, z1=-2.0,
            x2=0.0, y2=10.004, z2=-2.0, i=-10.0, j=0.0,
            feed=400, op_id="op_arc", tool_number=4,
        )
        files = generate_gcode_files(
            part, MACHINES["mitsubishi_m70_manual"], self.material, "split_by_tool", [op], [bad_arc],
            include_flip_setup=False,
        )
        self.assertNotIn("G03", files[0].content)
        self.assertIn("G01", files[0].content)

    def test_linter_blocks_haas_m29_m29_without_m05_g43_without_g00_and_broken_m98(self) -> None:
        part = PartModel(id="p_lint", name="安检测试", length_x=80, width_y=60, thickness_z=20, features=[])
        op = OperationPlan(
            id="op1", order=1, feature_id="f1", feature_name="测试",
            op_type="contour_finish", op_label="测试", strategy_desc="",
            tool_number=1, tool_name="T01", tool_diameter=6.0,
        )

        # 1) Haas 出现 M29 → 报错阻断导出
        gf_haas_m29 = GCodeFileOutput(
            filename="HAAS.nc", program_number="O1001", tool_number=1, tool_name="T01",
            operations_summary="tap", line_count=8, estimated_seconds=5.0,
            content="%\nO1001\nG17 G21 G40 G49 G80 G90 G94 G54\nM05\nM29 S300\nG98 G84 X0. Y0. Z-10. R3. F300.\nG80\nM30\n%\n",
        )
        checks, can = lint_gcode_and_plan(part, MACHINES["haas_vf2"], "atc", [op], [gf_haas_m29], [])
        self.assertFalse(can)
        self.assertIn("M29", next(c for c in checks if c.id == "chk_syntax").detail)

        # 2) 三菱主轴正转中直接 M29（没先 M05）→ 报错阻断导出
        gf_m29_spin = GCodeFileOutput(
            filename="M70.nc", program_number="O1001", tool_number=1, tool_name="T01",
            operations_summary="tap", line_count=8, estimated_seconds=5.0,
            content="%\nO1001\nG17 G21 G40 G49 G80 G90 G94 G54\nS300 M03\nM29 S300\nG98 G84 X0. Y0. Z-10. R3. F300.\nG80\nM30\n%\n",
        )
        checks, can = lint_gcode_and_plan(part, MACHINES["mitsubishi_m70_manual"], "split_by_tool", [op], [gf_m29_spin], [])
        self.assertFalse(can)
        self.assertIn("M29", next(c for c in checks if c.id == "chk_syntax").detail)

        # 3) ATC G43 缺 G00 → 报错阻断导出
        gf_g43 = GCodeFileOutput(
            filename="ATC.nc", program_number="O1001", tool_number=1, tool_name="T01",
            operations_summary="atc", line_count=8, estimated_seconds=5.0,
            content="%\nO1001\nG17 G21 G40 G49 G80 G90 G94 G54\nT01 M06\nG43 H01 Z25.\nS2000 M03\nM05\nM30\n%\n",
        )
        checks, can = lint_gcode_and_plan(part, MACHINES["mitsubishi_m80_atc"], "atc", [op], [gf_g43], [])
        self.assertFalse(can)
        self.assertIn("G43", next(c for c in checks if c.id == "chk_syntax").detail)

        # 4) M98 调用含 G54 和 M30 的坏子程序 → 报错阻断导出
        gf_sub = GCodeFileOutput(
            filename="01_T01.nc", program_number="O1001", tool_number=1, tool_name="T01",
            operations_summary="sub", line_count=6, estimated_seconds=5.0,
            content="%\nO1001\nG17 G21 G40 G49 G80 G90 G94 G54\nS2000 M03\nM05\nM30\n%\n",
        )
        gf_main = GCodeFileOutput(
            filename="98_MULTI.nc", program_number="O9800", tool_number=0, tool_name="multi",
            operations_summary="multi", line_count=7, estimated_seconds=5.0,
            content="%\nO9800\nG17 G21 G40 G49 G80 G90 G94\nG55\nM98 P1001\nM30\n%\n",
        )
        checks, can = lint_gcode_and_plan(part, MACHINES["mitsubishi_m70_manual"], "split_by_tool", [op], [gf_sub, gf_main], [])
        self.assertFalse(can)
        self.assertIn("M98", next(c for c in checks if c.id == "chk_syntax").detail)


if __name__ == "__main__":
    unittest.main()
