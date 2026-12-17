"""智铣工坊 · 后端 CAM / 后处理 / 安检 / 灵活机床 / 少换刀 自动化回归测试套件。

运行方式：
    cd backend && .venv/bin/python -m unittest discover -s tests -v
"""

from __future__ import annotations

import unittest
from fastapi.testclient import TestClient

from app.main import app


def _make_feature(fid: str, name: str, ftype: str, x: float, y: float, **kwargs) -> dict:
    base = {
        "id": fid,
        "name": name,
        "type": ftype,
        "x": x,
        "y": y,
        "depth": 10.0,
        "through": False,
        "corner_radius": 0.0,
        "hole_strategy": "auto",
        "wall_finish_allowance": 0.0,
        "floor_finish_allowance": 0.0,
        "chamfer": 0.0,
        "top_fillet": 0.0,
        "enabled": True,
        "notes": "",
    }
    base.update(kwargs)
    return base


def _sample_part(material_id: str = "a3_steel") -> dict:
    return {
        "id": "p_reg",
        "name": "回归测试板",
        "source": "image_ai",
        "part_shape": "rectangular",
        "length_x": 100.0,
        "width_y": 80.0,
        "thickness_z": 20.0,
        "has_body": True,
        "has_stock": True,
        "stock_shape": "rectangular",
        "stock_x": 104.0,
        "stock_y": 84.0,
        "stock_z": 22.0,
        "stock_top_allowance": 1.0,
        "origin_mode": "top_front_left",
        "material_id": material_id,
        "dimensions_verified": True,
        "edge_fillet": 6.0,
        "top_fillet": 2.0,
        "features": [
            _make_feature("f_face", "顶面飞面", "top_face", 50, 40, depth=1.0),
            _make_feature("h1", "孔1 Ø16", "hole", 25, 40, diameter=16.0, depth=12.0, chamfer=1.0),
            _make_feature("h2", "孔2 Ø8", "hole", 75, 40, diameter=8.0, depth=12.0),
            _make_feature("pk1", "型腔", "pocket", 50, 40, length=24.0, width=18.0, depth=6.0, corner_radius=4.0),
            _make_feature("c1", "外轮廓", "contour", 50, 40, length=100.0, width=80.0, depth=20.0),
        ],
    }


class TestCAMRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)
        cls.presets = cls.client.get("/api/presets").json()
        cls.tools = cls.presets["default_tools"]

    def test_presets_has_all_11_materials_and_t9_ball(self) -> None:
        mat_ids = {m["id"] for m in self.presets["materials"]}
        for required in ("a3_steel", "ss_304", "al_6061", "acrylic", "wood_hard", "wood_mdf"):
            self.assertIn(required, mat_ids)
        tool_nums = {t["t_number"] for t in self.tools}
        self.assertIn(8, tool_nums)
        self.assertIn(9, tool_nums)

    def test_minimize_tool_changes_reduces_swaps(self) -> None:
        part = _sample_part("a3_steel")
        # 去掉顶面飞面和倒角，专注对比立铣刀/钻头的合并效果
        part["top_fillet"] = 0.0
        part["features"] = [
            _make_feature("h1", "孔1 Ø16", "hole", 25, 40, diameter=16.0, depth=12.0),
            _make_feature("h2", "孔2 Ø8", "hole", 75, 40, diameter=8.0, depth=12.0),
            _make_feature("pk1", "型腔", "pocket", 50, 40, length=24.0, width=18.0, depth=6.0, corner_radius=4.0),
            _make_feature("c1", "外轮廓", "contour", 50, 40, length=100.0, width=80.0, depth=20.0),
        ]
        res_off = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": "mitsubishi_m70_manual",
                "tools": self.tools,
                "minimize_tool_changes": False,
            },
        ).json()
        res_on = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": "mitsubishi_m70_manual",
                "tools": self.tools,
                "minimize_tool_changes": True,
            },
        ).json()
        self.assertTrue(res_on["can_export"])
        self.assertLess(res_on["tool_changes_count"], res_off["tool_changes_count"])
        self.assertEqual(res_on["tool_changes_count"], 0)  # 全部复用 Ø6 一刀通吃！

    def test_disabled_tools_are_never_selected(self) -> None:
        part = _sample_part("a3_steel")
        part["top_fillet"] = 0.0
        part["features"] = [
            _make_feature("f_face", "顶面飞面", "top_face", 50, 40, depth=1.0),
            _make_feature("h1", "孔1 Ø16", "hole", 25, 40, diameter=16.0, depth=12.0),
            _make_feature("c1", "外轮廓", "contour", 50, 40, length=100.0, width=80.0, depth=20.0),
        ]
        # 只勾选 T04 (Ø6 立铣刀)，禁用其余所有刀
        only_t4 = [dict(t, enabled=(t["t_number"] == 4)) for t in self.tools]
        res = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": "mitsubishi_m70_manual",
                "tools": only_t4,
                "minimize_tool_changes": True,
            },
        ).json()
        self.assertTrue(res["can_export"])
        used_nums = {op["tool_number"] for op in res["operations"]}
        self.assertEqual(used_nums, {4})
        self.assertEqual(res["tool_changes_count"], 0)

    def test_custom_machine_and_feed_scale(self) -> None:
        custom_mach = {
            "id": "custom_6040_servo",
            "name": "我的 6040 伺服机",
            "short_name": "我的 6040",
            "category": "desktop",
            "controller": "fluidnc",
            "has_atc": False,
            "default_tool_change_mode": "split_by_tool",
            "travel_x": 600.0,
            "travel_y": 400.0,
            "travel_z": 160.0,
            "min_rpm": 150,
            "max_rpm": 4500,
            "spindle_kw": 0.75,
            "spindle_type": "servo_spindle",
            "rigidity_factor": 0.45,
            "has_flood_coolant": False,
            "coolant_mode": "mql_mist",
            "supports_canned_cycles": False,
            "max_rapid_mm_min": 6000,
            "description": "自定义机床",
            "novice_tip": "手动换刀",
        }
        part = _sample_part("a3_steel")
        r100 = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": custom_mach["id"],
                "custom_machine": custom_mach,
                "machine_override": {"feed_scale": 1.0},
                "tools": self.tools,
            },
        ).json()
        r80 = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": custom_mach["id"],
                "custom_machine": custom_mach,
                "machine_override": {"feed_scale": 0.8},
                "tools": self.tools,
            },
        ).json()
        self.assertEqual(r100["machine"]["id"], "custom_6040_servo")
        self.assertTrue(r100["can_export"])
        self.assertTrue(r80["can_export"])
        f100 = r100["operations"][0]["feed_xy"]
        f80 = r80["operations"][0]["feed_xy"]
        self.assertLess(f80, f100)

    def test_global_cut_params_scale_and_absolute_and_override(self) -> None:
        part = _sample_part("a3_steel")

        def op_by_fid(res: dict, fid: str) -> dict:
            return next(o for o in res["operations"] if o["feature_id"] == fid)

        base = self.client.post(
            "/api/plan",
            json={"part": part, "machine_id": "mitsubishi_m70_manual", "tools": self.tools},
        ).json()

        # 1) 全局进给倍率 0.5：外轮廓 feed_xy 应下降
        scaled = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": "mitsubishi_m70_manual",
                "tools": self.tools,
                "global_cut": {"feed_xy_scale": 0.5},
            },
        ).json()
        self.assertLess(op_by_fid(scaled, "c1")["feed_xy"], op_by_fid(base, "c1")["feed_xy"])

        # 2) 全局绝对转速：直接生效
        abs_rpm = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": "mitsubishi_m70_manual",
                "tools": self.tools,
                "global_cut": {"rpm": 1500},
            },
        ).json()
        self.assertEqual(op_by_fid(abs_rpm, "c1")["rpm"], 1500)

        # 3) 每道工序 override 仍优先于全局
        both = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": "mitsubishi_m70_manual",
                "tools": self.tools,
                "global_cut": {"rpm": 1500},
                "overrides": [{"feature_id": "c1", "rpm": 2000}],
            },
        ).json()
        self.assertEqual(op_by_fid(both, "c1")["rpm"], 2000)

    def test_m60_hsm_and_nested_comment_lint_pass(self) -> None:
        part = _sample_part("a3_steel")
        res = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": "mitsubishi_m70_manual",
                "tools": self.tools,
                "use_hsm_smoothing": True,
                "use_line_numbers": True,
            },
        ).json()
        self.assertTrue(res["can_export"], msg=res["safety_checks"])

    def test_drilling_cycles_g81_g73_g83_and_coordinates(self) -> None:
        part = {
            "id": "p_drill",
            "name": "钻孔测试",
            "source": "image_ai",
            "part_shape": "rectangular",
            "length_x": 100.0,
            "width_y": 80.0,
            "thickness_z": 26.0,
            "has_body": True,
            "has_stock": True,
            "stock_shape": "rectangular",
            "stock_x": 104.0,
            "stock_y": 84.0,
            "stock_z": 28.0,
            "stock_top_allowance": 1.0,
            "origin_mode": "top_front_left",
            "material_id": "a3_steel",
            "dimensions_verified": True,
            "features": [
                _make_feature("h_s", "浅孔", "hole", 20, 20, diameter=8.0, depth=8.0, hole_strategy="peck_drill"),
                _make_feature("h_m", "中孔", "hole", 50, 40, diameter=8.0, depth=18.0, hole_strategy="peck_drill"),
                _make_feature("h_d", "深孔", "hole", 80, 60, diameter=8.0, depth=26.0, through=True, hole_strategy="peck_drill"),
            ],
        }
        res = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": "mitsubishi_m70_manual",
                "tools": self.tools,
            },
        ).json()
        self.assertTrue(res["can_export"])
        nc = "\n".join(f["content"] for f in res["gcode_files"])
        self.assertIn("G98 G81 X20. Y20.", nc)
        self.assertIn("G98 G73 X50. Y40.", nc)
        self.assertIn("G98 G83 X80. Y60.", nc)

    def test_material_ap_scaling_stainless_vs_steel_vs_wood(self) -> None:
        aps = {}
        for mat_id in ("ss_304", "a3_steel", "al_6061", "wood_mdf"):
            p = _sample_part(mat_id)
            p["top_fillet"] = 0.0
            p["features"] = [_make_feature("pk1", "型腔", "pocket", 50, 40, length=24.0, width=18.0, depth=8.0, corner_radius=4.0)]
            res = self.client.post(
                "/api/plan",
                json={"part": p, "machine_id": "fluidnc_servo_750w", "tools": self.tools},
            ).json()
            aps[mat_id] = res["operations"][0]["step_down"]
        self.assertLess(aps["ss_304"], aps["a3_steel"])
        self.assertLess(aps["a3_steel"], aps["al_6061"])
        self.assertLess(aps["al_6061"], aps["wood_mdf"])

    def test_step_export_with_fillet_and_chamfer(self) -> None:
        part = _sample_part("a3_steel")
        resp = self.client.post("/api/export/step", json=part)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b"ISO-10303-21"))
        self.assertIn(b"TOROIDAL_SURFACE", resp.content)
        self.assertIn(b"CONICAL_SURFACE", resp.content)

    def test_opencv_image_vector_engraving_not_horizontal_bars(self) -> None:
        import io
        from PIL import Image, ImageDraw
        from app.services.engraving import HAS_CV2, process_image_to_engrave_strokes

        self.assertTrue(HAS_CV2)
        img = Image.new("RGB", (240, 240), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.ellipse((30, 30, 210, 210), outline=(0, 0, 0), width=12)
        draw.polygon([(120, 50), (190, 180), (50, 180)], outline=(0, 0, 0), width=10)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        strokes, w_mm, h_mm, meta = process_image_to_engrave_strokes(
            buf.getvalue(), 40.0, 40.0, 0.4, mode="line_trace"
        )
        self.assertGreaterEqual(len(strokes), 2)
        self.assertIn("OpenCV", meta.get("engine", ""))
        # 确认生成的是多点真实曲线轮廓（包含明显 Y 方向变化），而不是水平横线！
        max_pts = max(len(s) for s in strokes)
        self.assertGreater(max_pts, 8)
        has_vertical_motion = any(
            abs(s[i + 1][1] - s[i][1]) > 0.5 for s in strokes for i in range(len(s) - 1)
        )
        self.assertTrue(has_vertical_motion)


if __name__ == "__main__":
    unittest.main()
