"""第 3 轮（AI 门槛 / 多步 Agent / 新机床方言 / 3D 曲面）的回归测试。"""

from __future__ import annotations

import asyncio
import json
import math
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.data.presets import DEFAULT_TOOLS, MACHINES, MATERIALS
from app.main import app
from app.models.schemas import AIProviderConfig, FeatureItem, MentionRef, PartModel
from app.services import agent_service, ai_service, global_assistant


def _fake_resp(content: dict):
    class _R:
        status_code = 200
        def json(self):
            return {"model": "deepseek-flash", "choices": [{"message": {"content": json.dumps(content)}}]}
    return _R()


def _agent_part() -> PartModel:
    return PartModel(
        id="p_ag", name="agent test", length_x=100, width_y=80, thickness_z=20,
        features=[FeatureItem(id="h1", name="小孔", type="hole", x=50, y=40, diameter=1.2, depth=20, through=True)],
    )


class TestMultiStepAgent(unittest.TestCase):
    def test_agent_runs_two_rounds_and_repairs_small_hole(self) -> None:
        responses = [
            _fake_resp({"analysis": "小孔 Ø1.2 无刀，先改到 Ø2.0",
                        "operations": [{"op": "update_feature", "feature_id": "h1", "diameter": 2.0}], "done": False}),
            _fake_resp({"analysis": "Ø2.0 仍无钻头，改到 Ø2.5",
                        "operations": [{"op": "update_feature", "feature_id": "h1", "diameter": 2.5}],
                        "overrides": [{"feature_id": "h1", "rpm": 1500}], "done": True}),
        ]
        mock = AsyncMock(side_effect=responses)
        with patch.object(agent_service, "_post_chat_completions_with_retry", mock):
            res = asyncio.run(agent_service.run_process_agent(
                "把这个孔改成可用钻头", _agent_part(),
                MACHINES["mitsubishi_m70_manual"], MATERIALS["a3_steel"], DEFAULT_TOOLS, [],
                "conservative",
                AIProviderConfig(provider="deepseek", base_url="https://api.deepseek.com", api_key="k", model="deepseek-flash"),
                3,
            ))
        self.assertEqual(res.rounds, 2)
        self.assertEqual(mock.call_count, 2)
        self.assertTrue(res.can_export)
        self.assertEqual(res.part.features[0].diameter, 2.5)
        self.assertEqual(res.overrides[0].rpm, 1500)
        self.assertEqual(res.steps[0].can_export, False)
        self.assertEqual(res.steps[1].can_export, True)
        self.assertEqual(mock.call_args_list[0].args[2].get("reasoning_effort"), "high")

    def test_agent_no_key_never_mutates(self) -> None:
        p = _agent_part()
        res = asyncio.run(agent_service.run_process_agent(
            "x", p, MACHINES["mitsubishi_m70_manual"], MATERIALS["a3_steel"], DEFAULT_TOOLS, [],
            "conservative",
            AIProviderConfig(provider="openai", base_url="https://api.openai.com/v1", api_key="", model="gpt-4o"),
            2,
        ))
        self.assertFalse(res.used_live_ai)
        self.assertEqual(res.part.features[0].diameter, p.features[0].diameter)
        self.assertEqual(res.rounds, 0)


class TestControllerDialects(unittest.TestCase):
    def test_new_machine_presets_exist(self) -> None:
        self.assertIn("fanuc_0i_mf", MACHINES)
        self.assertIn("grbl_3018_desktop", MACHINES)
        self.assertEqual(MACHINES["fanuc_0i_mf"].controller, "fanuc")
        self.assertEqual(MACHINES["grbl_3018_desktop"].controller, "grbl")
        self.assertFalse(MACHINES["grbl_3018_desktop"].supports_canned_cycles)

    def _drill_part(self) -> dict:
        return {
            "id": "p_d8", "name": "d8", "source": "preset", "length_x": 80, "width_y": 60,
            "thickness_z": 20, "stock_x": 84, "stock_y": 64, "stock_z": 21.5,
            "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True,
            "features": [{"id": "h8", "name": "Ø8通孔", "type": "hole", "x": 40, "y": 30,
                          "diameter": 8, "depth": 20, "through": True, "hole_strategy": "peck_drill"}],
        }

    def test_grbl_gcode_never_emits_fixed_cycles_or_m06(self) -> None:
        r = TestClient(app).post("/api/plan", json={
            "part": self._drill_part(), "machine_id": "grbl_3018_desktop",
            "minimize_tool_changes": False, "include_flip_setup": False,
        }).json()
        self.assertIn("gcode_files", r)
        for gf in r.get("gcode_files", []):
            for ln in gf["content"].splitlines():
                code = ln.split("(", 1)[0].upper()
                for bad in ("G81", "G83", "G73", "G84", "G41", "G43", "M06"):
                    self.assertNotIn(bad, code, ln)

    def test_fanuc_plan_works(self) -> None:
        r = TestClient(app).post("/api/plan", json={
            "part": self._drill_part(), "machine_id": "fanuc_0i_mf",
            "minimize_tool_changes": False, "include_flip_setup": False,
        }).json()
        self.assertTrue(r["can_export"])
        self.assertEqual(r["machine"]["controller"], "fanuc")


class TestSurfaceFinish(unittest.TestCase):
    def _flat_part(self):
        mesh = [[0, 0, -2], [20, 0, -2], [20, 20, -2], [0, 0, -2], [20, 20, -2], [0, 20, -2]]
        return PartModel(
            id="p_surf", name="曲面测试", length_x=20, width_y=20, thickness_z=5,
            stock_x=24, stock_y=24, stock_z=6.5, custom_mesh_positions=[v for t in mesh for v in t],
            features=[FeatureItem(id="f_surf", name="3D 自由曲面精加工", type="surface_finish",
                                  x=10, y=10, length=20, width=20, depth=5)],
        )

    def test_surface_finish_generates_z_following_path(self) -> None:
        r = TestClient(app).post("/api/plan", json={
            "part": self._flat_part().model_dump(), "machine_id": "mitsubishi_m70_manual",
            "tool_change_mode": "split_by_tool", "include_flip_setup": False,
        }).json()
        self.assertTrue(r["can_export"])
        surf_ops = [o for o in r["operations"] if o["op_type"] == "surface_finish"]
        self.assertEqual(len(surf_ops), 1)
        surf_id = surf_ops[0]["id"]
        cuts = [s for s in r["toolpath_segments"] if s["kind"] == "cut" and s["op_id"] == surf_id]
        self.assertGreater(len(cuts), 50)
        self.assertAlmostEqual(min(s["z1"] for s in cuts), -2.0, places=1)
        self.assertAlmostEqual(max(s["z1"] for s in cuts), -2.0, places=1)

    def test_compile_surface_spec(self) -> None:
        p = PartModel(id="p_s", name="s", length_x=20, width_y=20, thickness_z=5)
        fs = __import__("app.services.cad_compiler", fromlist=["compile_parametric_spec"]).compile_parametric_spec(
            {"shape": "surface"}, p, "f_s")
        self.assertEqual(fs[0].type, "surface_finish")
        self.assertEqual(fs[0].depth, 5)


class TestAgentSettings(unittest.TestCase):
    def test_agent_returns_suggested_settings_and_counts_settings_as_action(self) -> None:
        # Ø1.2 孔本身不能导出；第 1 轮只改 settings（无 done），必须继续第 2 轮修几何。
        responses = [
            _fake_resp({"analysis": "关闭圆弧并开启翻面",
                        "operations": [], "overrides": [],
                        "settings": {"use_arcs": False, "include_flip_setup": False},
                        "done": False}),
            _fake_resp({"analysis": "小孔改到 Ø2.5",
                        "operations": [{"op": "update_feature", "feature_id": "h1", "diameter": 2.5}],
                        "overrides": [], "settings": {}, "done": True}),
        ]
        mock = AsyncMock(side_effect=responses)
        with patch.object(agent_service, "_post_chat_completions_with_retry", mock):
            res = asyncio.run(agent_service.run_process_agent(
                "关圆弧、开翻面，并把小孔修到能加工", _agent_part(),
                MACHINES["mitsubishi_m70_manual"], MATERIALS["a3_steel"], DEFAULT_TOOLS, [],
                "conservative",
                AIProviderConfig(provider="deepseek", base_url="https://api.deepseek.com", api_key="k", model="deepseek-flash"),
                3,
            ))
        self.assertEqual(res.rounds, 2)
        self.assertFalse(res.suggested_settings.use_arcs)
        self.assertFalse(res.suggested_settings.include_flip_setup)
        self.assertEqual(res.part.features[0].diameter, 2.5)


class TestFeedFinishCornerOverride(unittest.TestCase):
    def test_feed_finish_and_corner_decel_override_apply(self) -> None:
        part = {
            "id": "p_ff", "name": "ff", "source": "preset",
            "length_x": 80, "width_y": 60, "thickness_z": 20,
            "stock_x": 84, "stock_y": 64, "stock_z": 21.5, "stock_top_allowance": 1.0,
            "origin_mode": "top_center", "material_id": "a3_steel", "dimensions_verified": True,
            "features": [
                {"id": "pk1", "name": "圆角型腔", "type": "pocket", "x": 40, "y": 30,
                 "length": 24, "width": 16, "depth": 6, "corner_radius": 3},
            ],
        }
        res = TestClient(app).post("/api/plan", json={
            "part": part,
            "machine_id": "mitsubishi_m70_manual",
            "include_flip_setup": False,
            "overrides": [{"feature_id": "pk1", "feed_finish": 123, "corner_decel_pct": 50}],
        }).json()
        self.assertTrue(res["can_export"])
        op = next(o for o in res["operations"] if o["feature_id"] == "pk1")
        self.assertEqual(op["feed_finish"], 123)
        self.assertEqual(op["corner_decel_pct"], 50)


class TestMoreControllerDialects(unittest.TestCase):
    def _part(self) -> dict:
        return {
            "id": "p_d8", "name": "d8", "source": "preset", "length_x": 80, "width_y": 60,
            "thickness_z": 20, "stock_x": 84, "stock_y": 64, "stock_z": 21.5,
            "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "al_6061",
            "dimensions_verified": True,
            "features": [{"id": "h8", "name": "Ø8 通孔", "type": "hole", "x": 40, "y": 30,
                          "diameter": 8, "depth": 20, "through": True, "hole_strategy": "peck_drill"}],
        }

    def test_new_dialects_export_with_correct_tags(self) -> None:
        cases = {
            "syntec_6m": "SYNTEC",
            "haas_vf2": "HAAS",
            "linuxcnc_retrofit": "LinuxCNC",
            "mach3_desktop": "MACH3",
            "siemens_840d": "SIEMENS",
        }
        for mid, tag in cases.items():
            with self.subTest(mid=mid):
                self.assertIn(mid, MACHINES)
                res = TestClient(app).post("/api/plan", json={
                    "part": self._part(), "machine_id": mid,
                    "minimize_tool_changes": False, "include_flip_setup": False,
                }).json()
                self.assertTrue(res["can_export"], f"{mid} 应能导出：{res.get('safety_checks')}")
                names = " ".join(f["filename"] for f in res.get("gcode_files", []))
                self.assertIn(tag, names, f"{mid} 的文件名应含 {tag}")

    def test_siemens_uses_iso_subset_no_fanuc_cycles(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(), "machine_id": "siemens_840d",
            "minimize_tool_changes": False, "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        for gf in res.get("gcode_files", []):
            for ln in gf["content"].splitlines():
                code = ln.split(";", 1)[0].upper()
                for bad in ("G81", "G83", "G73", "G84", "G41", "G43", "M06"):
                    self.assertNotIn(bad, code, ln)
        head = res["gcode_files"][0]["content"].splitlines()[:4]
        self.assertTrue(any(ln.startswith("; ") for ln in head), head)


class TestHolderCollision(unittest.TestCase):
    def _hole_part(self) -> dict:
        return {
            "id": "p_h8", "name": "h8", "source": "preset", "length_x": 80, "width_y": 60,
            "thickness_z": 20, "stock_x": 84, "stock_y": 64, "stock_z": 21.5,
            "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True,
            "features": [{"id": "h8", "name": "Ø8 通孔", "type": "hole", "x": 40, "y": 30,
                          "diameter": 8, "depth": 20, "through": True, "hole_strategy": "peck_drill"}],
        }

    def test_operation_plan_carries_tool_geometry(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._hole_part(), "machine_id": "mitsubishi_m70_manual",
            "minimize_tool_changes": False, "include_flip_setup": False,
        }).json()
        op = res["operations"][0]
        self.assertIsNotNone(op.get("stickout"))
        self.assertGreater(op["stickout"], 0)
        self.assertIsNotNone(op.get("flute_length"))

    def test_chk_holder_blocks_short_stickout(self) -> None:
        tools = [{
            "id": "d8_short", "t_number": 2, "name": "Ø8 钻头(短悬伸)", "type": "drill",
            "diameter": 8, "flutes": 2, "flute_length": 2.5, "stickout": 3.0,
            "material": "HSS", "coating": "TiN", "suitable_for_steel": True,
            "spindle_direction": "M03", "enabled": True,
        }]
        res = TestClient(app).post("/api/plan", json={
            "part": self._hole_part(), "machine_id": "mitsubishi_m70_manual",
            "tools": tools, "minimize_tool_changes": False, "include_flip_setup": False,
        }).json()
        self.assertFalse(res["can_export"])
        holder = next(c for c in res["safety_checks"] if c["id"] == "chk_holder")
        self.assertEqual(holder["status"], "error")
        self.assertIn("悬伸", holder["detail"])


class TestSurface3DNewStrategies(unittest.TestCase):
    def _sloped_part(self, ftype: str) -> dict:
        mesh = [[0, 0, 0], [20, 0, 0], [20, 20, -5], [0, 0, 0], [20, 20, -5], [0, 20, -5]]
        return {
            "id": "p_s", "name": "斜面", "source": "preset", "length_x": 20, "width_y": 20,
            "thickness_z": 5, "stock_x": 24, "stock_y": 24, "stock_z": 6.5,
            "stock_top_allowance": 1.0, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True,
            "custom_mesh_positions": [v for t in mesh for v in t],
            "features": [{"id": "f1", "name": "曲面", "type": ftype, "x": 10, "y": 10,
                          "length": 20, "width": 20, "depth": 5,
                          "wall_finish_allowance": 0.15, "floor_finish_allowance": 0.1}],
        }

    def test_waterline_has_multiple_z_levels(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._sloped_part("surface_waterline"), "machine_id": "mitsubishi_m70_manual",
            "tool_change_mode": "split_by_tool", "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        surf = next(o for o in res["operations"] if o["op_type"] == "surface_waterline")
        cuts = [s for s in res["toolpath_segments"] if s["kind"] == "cut" and s["op_id"] == surf["id"]]
        self.assertGreater(len(cuts), 20)
        zs = {round(s["z1"], 1) for s in cuts}
        self.assertGreaterEqual(len(zs), 3, "等高精加工应有多层 Z 轮廓")

    def test_rough_removes_layers_above_surface(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._sloped_part("surface_rough"), "machine_id": "mitsubishi_m70_manual",
            "tool_change_mode": "split_by_tool", "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        surf = next(o for o in res["operations"] if o["op_type"] == "surface_rough")
        cuts = [s for s in res["toolpath_segments"] if s["kind"] == "cut" and s["op_id"] == surf["id"]]
        self.assertGreater(len(cuts), 20)
        self.assertGreaterEqual(max(s["z1"] for s in cuts), -0.01, "开粗应从毛坯顶面附近开始分层")
        self.assertGreaterEqual(len({round(s["z1"], 1) for s in cuts}), 2, "开粗应分多层")


class TestHaasG187(unittest.TestCase):
    def _part(self) -> dict:
        return {"id": "p", "name": "p", "source": "preset", "length_x": 50, "width_y": 40,
                "thickness_z": 10, "stock_x": 54, "stock_y": 44, "stock_z": 11.5,
                "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
                "dimensions_verified": True,
                "features": [{"id": "pk", "name": "型腔", "type": "pocket", "x": 25, "y": 20,
                              "length": 20, "width": 12, "depth": 3, "corner_radius": 3}]}

    def test_haas_emits_g187_instead_of_g05_1(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(), "machine_id": "haas_vf2",
            "use_hsm_smoothing": True, "include_flip_setup": False,
        }).json()
        nc = "\n".join(f["content"] for f in res.get("gcode_files", []))
        self.assertIn("G187 P3 E0.02", nc)
        self.assertIn("G187 P1", nc)
        self.assertNotIn("G05.1", nc)

    def test_mitsubishi_still_uses_g05_1(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(), "machine_id": "mitsubishi_m70_manual",
            "use_hsm_smoothing": True, "include_flip_setup": False,
        }).json()
        nc = "\n".join(f["content"] for f in res.get("gcode_files", []))
        self.assertIn("G05.1 Q1", nc)
        self.assertNotIn("G187", nc)


class TestTapPreChamfer(unittest.TestCase):
    def test_m6_thread_gets_chamfer_before_tap(self) -> None:
        part = {"id": "p", "name": "p", "source": "preset", "length_x": 50, "width_y": 40,
                "thickness_z": 10, "stock_x": 54, "stock_y": 44, "stock_z": 11.5,
                "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
                "dimensions_verified": True,
                "features": [{"id": "h", "name": "螺纹孔", "type": "hole", "x": 25, "y": 20,
                              "diameter": 5.0, "depth": 10, "through": True, "thread_spec": "M6"}]}
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        kinds = [o["op_type"] for o in res["operations"]]
        self.assertIn("chamfer_mill", kinds)
        self.assertIn("rigid_tap", kinds)
        self.assertLess(kinds.index("chamfer_mill"), kinds.index("rigid_tap"))
        ch = next(o for o in res["operations"] if o["op_type"] == "chamfer_mill")
        self.assertTrue(ch["feature_id"].endswith("__ch"))


class TestParameterSanity(unittest.TestCase):
    """参数合理性不变量：所有机床×材料都要在机床能力范围内，桌面机不能比工业机更激进。"""

    def test_speeds_feeds_within_machine_limits(self) -> None:
        from app.services.cam_engine import _calc_speeds_and_feeds
        tool = next(t for t in DEFAULT_TOOLS if t.id == "t4_em6")
        for mid, mac in MACHINES.items():
            for matid in ("a3_steel", "al_6061", "wood_hard"):
                with self.subTest(mid=mid, mat=matid):
                    rpm, feed, feedz, ffin, ap, ae, load, vc, fz, torque, rec, notes = _calc_speeds_and_feeds(
                        tool, MATERIALS[matid], mac, cut_aggressiveness="conservative"
                    )
                    self.assertGreaterEqual(rpm, mac.min_rpm)
                    self.assertLessEqual(rpm, mac.max_rpm)
                    self.assertGreater(feed, 0)
                    self.assertLess(feed, mac.max_rapid_mm_min)
                    self.assertGreater(ap, 0)
                    self.assertLessEqual(ap, tool.flute_length)
                    self.assertLessEqual(ae, tool.diameter + 0.01)
                    self.assertGreaterEqual(load, 0)
                    self.assertLessEqual(load, 200)

    def test_desktop_surface_rough_is_not_more_aggressive_than_industrial(self) -> None:
        mesh = [[0, 0, 0], [20, 0, 0], [20, 20, -5], [0, 0, 0], [20, 20, -5], [0, 20, -5]]
        part = {
            "id": "p", "name": "s", "source": "preset", "length_x": 20, "width_y": 20,
            "thickness_z": 5, "stock_x": 24, "stock_y": 24, "stock_z": 6.5,
            "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True,
            "custom_mesh_positions": [v for t in mesh for v in t],
            "features": [{"id": "f", "name": "s", "type": "surface_rough", "x": 10, "y": 10,
                          "length": 20, "width": 20, "depth": 5}],
        }
        def op_for(mid):
            res = TestClient(app).post("/api/plan", json={
                "part": part, "machine_id": mid, "include_flip_setup": False,
            }).json()
            return res["operations"][0]

        ind = op_for("mitsubishi_m70_manual")
        desk = op_for("grbl_3018_desktop")
        self.assertLessEqual(desk["step_down"], ind["step_down"])
        self.assertLessEqual(desk["step_over"], ind["step_over"])
        self.assertLess(desk["step_down"], 0.5, "0.5kW 桌面机开粗单层切深不应被放大到 1mm")


class TestWideSpanSlotCoverage(unittest.TestCase):
    """20mm 宽通槽用 Ø4 刀：过去只走中心线+两侧壁，槽中间会留两道未削带。"""

    def test_wide_slot_is_fully_covered(self) -> None:
        import numpy as np
        from app.services.cam_engine import compute_origin_offset

        part = {
            "id": "p", "name": "p", "source": "preset",
            "length_x": 179, "width_y": 106, "thickness_z": 20,
            "stock_x": 179, "stock_y": 106, "stock_z": 20, "stock_top_allowance": 0,
            "origin_mode": "top_center", "material_id": "a3_steel", "dimensions_verified": True,
            "features": [{
                "id": "sl", "name": "X向通槽", "type": "slot", "x": 89.5, "y": 53,
                "length": 179, "width": 20, "depth": 5, "span_axis": "x",
                "corner_radius": 10, "slot_strategy": "linear_ramp",
                "engrave_strokes": [[[0, 53, 0], [179, 53, 0]]],
            }],
        }
        tool = next(t for t in DEFAULT_TOOLS if t.id == "t5_em4")
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual",
            "include_flip_setup": False, "tools": [tool.model_dump()],
        }).json()
        self.assertTrue(res["can_export"])
        op = res["operations"][0]
        self.assertEqual(op["tool_diameter"], 4.0)
        segs = np.array([[s["x1"], s["y1"], s["x2"], s["y2"]]
                         for s in res["toolpath_segments"] if s["kind"] == "cut"])
        self.assertGreater(len(segs), 50)
        # 槽底全宽（y=43..63）都必须被刀半径覆盖到
        ox, oy = compute_origin_offset(__import__("app.models.schemas", fromlist=["PartModel"]).PartModel(**part))
        r = op["tool_diameter"] / 2
        ax, ay, bx, by = segs.T
        vx, vy = bx - ax, by - ay
        bad = 0
        for x in range(2, 178, 5):
            for yabs in np.arange(43.25, 62.99, 0.5):
                xg, yg = x - ox, yabs - oy
                t = np.clip(((xg - ax) * vx + (yg - ay) * vy) / (vx * vx + vy * vy + 1e-9), 0, 1)
                dd = np.sqrt((ax + t * vx - xg) ** 2 + (ay + t * vy - yg) ** 2).min()
                if dd > r + 0.05:
                    bad += 1
        self.assertEqual(bad, 0, "宽槽中间不能留未削带")
        # 贯通槽两端必须超程（不能正好停在工件边界），且首层要有斜坡切入
        self.assertLess(float(segs[:, 0].min()), -89.5, "X 左端应超程")
        self.assertGreater(float(segs[:, 0].max()), 89.5, "X 右端应超程")
        self.assertTrue(any(s.get("pass_role") == "ramp" for s in res["toolpath_segments"]))


class TestOvershootAndToolOverride(unittest.TestCase):
    def _part(self) -> dict:
        return {
            "id": "p", "name": "p", "source": "preset",
            "length_x": 179, "width_y": 106, "thickness_z": 20,
            "stock_x": 179, "stock_y": 106, "stock_z": 20, "stock_top_allowance": 0,
            "origin_mode": "top_center", "material_id": "a3_steel", "dimensions_verified": True,
            "features": [{
                "id": "sl", "name": "X向通槽", "type": "slot", "x": 89.5, "y": 53,
                "length": 179, "width": 20, "depth": 5, "span_axis": "x",
                "corner_radius": 10, "slot_strategy": "linear_ramp",
                "engrave_strokes": [[[0, 53, 0], [179, 53, 0]]],
            }],
        }

    def test_overshoot_override_sets_extension(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(), "machine_id": "mitsubishi_m70_manual",
            "include_flip_setup": False,
            "overrides": [{"feature_id": "sl", "overshoot_mm": 10}],
        }).json()
        self.assertTrue(res["can_export"])
        sl = res["operations"][0]
        self.assertEqual(sl["overshoot_mm"], 10)
        ss = [s for s in res["toolpath_segments"] if s["op_id"] == sl["id"] and s["kind"] == "cut"]
        self.assertAlmostEqual(min(min(s["x1"], s["x2"]) for s in ss), -89.5 - 10, delta=0.05)
        self.assertAlmostEqual(max(max(s["x1"], s["x2"]) for s in ss), 89.5 + 10, delta=0.05)

    def test_tool_id_override_forces_user_tool(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(), "machine_id": "mitsubishi_m70_manual",
            "include_flip_setup": False,
            "overrides": [{"feature_id": "sl", "tool_id": "t5_em4"}],
        }).json()
        self.assertTrue(res["can_export"])
        sl = res["operations"][0]
        self.assertEqual(sl["tool_id"], "t5_em4")
        self.assertEqual(sl["tool_diameter"], 4.0)

    def test_feature_preferred_tool_id_is_honoured(self) -> None:
        part = self._part()
        part["features"][0]["preferred_tool_id"] = "t5_em4"
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        self.assertEqual(res["operations"][0]["tool_id"], "t5_em4")
        self.assertEqual(res["operations"][0]["tool_diameter"], 4.0)


class TestMentionRefs(unittest.TestCase):
    def test_mentions_are_forwarded_and_preferred_tool_kept(self) -> None:
        content = {"summary": "已按 @T5 指定用刀", "part": {
            "name": "p", "length_x": 100, "width_y": 60, "thickness_z": 20,
            "stock_x": 100, "stock_y": 60, "stock_z": 20, "stock_top_allowance": 0,
            "material_id": "a3_steel",
            "features": [{
                "id": "sl", "name": "X向通槽", "type": "slot", "x": 50, "y": 30,
                "length": 100, "width": 20, "depth": 5, "span_axis": "x",
                "engrave_strokes": [[[0, 30, 0], [100, 30, 0]]],
                "preferred_tool_id": "t5_em4",
            }],
        }}
        mock = AsyncMock(return_value=_fake_resp(content))
        cfg = AIProviderConfig(provider="deepseek", base_url="https://api.deepseek.com", api_key="k", model="deepseek-flash")
        with patch.object(ai_service, "_post_chat_completions_with_retry", mock):
            res = asyncio.run(ai_service.build_part_from_prompt(
                "用 @T5 Ø4 立铣刀 加工这个槽", None, cfg,
                mentions=[MentionRef(kind="tool", id="t5_em4", label="T5 Ø4 立铣刀")],
            ))
        self.assertEqual(res.part.features[0].preferred_tool_id, "t5_em4")
        payload = mock.call_args.args[2]
        up = json.loads(payload["messages"][-1]["content"])
        self.assertEqual(up["user_mentions"][0]["id"], "t5_em4")
        self.assertIn("preferred_tool_id", up.get("dynamic_note", ""))  # 动态说明已移到 user payload（system 前缀保持稳定）


class TestGlobalAssistant(unittest.TestCase):
    def test_global_command_returns_global_changes(self) -> None:
        part = PartModel(
            id="p", name="p", length_x=179, width_y=106, thickness_z=20,
            stock_x=179, stock_y=106, stock_z=20, stock_top_allowance=0,
            material_id="a3_steel", dimensions_verified=True,
            features=[FeatureItem(id="sl", name="X向通槽", type="slot", x=89.5, y=53,
                                  length=179, width=20, depth=5, span_axis="x",
                                  corner_radius=10, slot_strategy="linear_ramp",
                                  engrave_strokes=[[[0, 53, 0], [179, 53, 0]]])],
        )
        req = {
            "goal": "换 Haas 并打开高速平滑，通槽延伸 6mm，材料换铝",
            "part": part.model_dump(),
            "machine": MACHINES["mitsubishi_m70_manual"].model_dump(),
            "machines": [{"id": "haas_vf2", "name": "Haas VF-2"},
                         {"id": "mitsubishi_m70_manual", "name": "三菱"}],
            "materials": [{"id": "al_6061", "name": "6061 铝"}],
            "tools": [t.model_dump() for t in DEFAULT_TOOLS],
            "overrides": [],
            "settings": {},
            "mentions": [{"kind": "machine", "id": "haas_vf2", "label": "Haas VF-2"}],
        }
        content = {
            "summary": "换 Haas、铝，开高速平滑，通槽延伸 6mm",
            "machine_id": "haas_vf2", "material_id": "al_6061",
            "settings": {"use_hsm_smoothing": True, "use_arcs": False},
            "overrides": [{"feature_id": "sl", "overshoot_mm": 6}],
            "goto_step": None,
        }
        mock = AsyncMock(return_value=_fake_resp(content))
        with patch.object(global_assistant, "_post_chat_completions_with_retry", mock):
            res = TestClient(app).post("/api/ai/global-command", json=req).json()
        self.assertTrue(res["used_live_ai"])
        self.assertEqual(res["machine_id"], "haas_vf2")
        self.assertEqual(res["material_id"], "al_6061")
        self.assertTrue(res["settings"]["use_hsm_smoothing"])
        self.assertFalse(res["settings"]["use_arcs"])
        self.assertEqual(res["overrides"][0]["overshoot_mm"], 6)
        ctx = json.loads(mock.call_args.args[2]["messages"][-1]["content"])
        self.assertEqual(ctx["user_mentions"][0]["kind"], "machine")

    def test_global_command_validates_unknown_ids(self) -> None:
        part = PartModel(id="p", name="p", length_x=50, width_y=40, thickness_z=10)
        req = {"goal": "换机床", "part": part.model_dump(),
               "machine": MACHINES["mitsubishi_m70_manual"].model_dump(),
               "machines": [{"id": "haas_vf2", "name": "Haas"}], "materials": [],
               "tools": [], "overrides": [], "settings": {}}
        mock = AsyncMock(return_value=_fake_resp(
            {"summary": "x", "machine_id": "not_exist", "material_id": "no_mat"}))
        with patch.object(global_assistant, "_post_chat_completions_with_retry", mock):
            res = TestClient(app).post("/api/ai/global-command", json=req).json()
        self.assertIsNone(res["machine_id"])
        self.assertIsNone(res["material_id"])


class TestFeedOverrides(unittest.TestCase):
    def _part(self) -> dict:
        return {
            "id": "p", "name": "p", "source": "preset",
            "length_x": 100, "width_y": 60, "thickness_z": 20,
            "stock_x": 104, "stock_y": 64, "stock_z": 21.5, "stock_top_allowance": 1,
            "origin_mode": "top_center", "material_id": "a3_steel", "dimensions_verified": True,
            "features": [{"id": "pk", "name": "型腔", "type": "pocket", "x": 50, "y": 30,
                          "length": 30, "width": 20, "depth": 5, "corner_radius": 3}],
        }

    def test_feed_ramp_override_is_used_by_ramp_moves(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(), "machine_id": "mitsubishi_m70_manual",
            "include_flip_setup": False,
            "overrides": [{"feature_id": "pk", "feed_ramp": 77}],
        }).json()
        op = res["operations"][0]
        self.assertEqual(op["feed_ramp"], 77)
        ramps = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"] and s.get("pass_role") == "ramp"]
        self.assertTrue(ramps)
        self.assertTrue(all(s.get("feed") == 77 for s in ramps))

    def test_max_feed_xy_caps_all_feeds(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(), "machine_id": "mitsubishi_m70_manual",
            "include_flip_setup": False,
            "overrides": [{"feature_id": "pk", "feed_xy": 500, "max_feed_xy": 180}],
        }).json()
        op = res["operations"][0]
        self.assertLessEqual(op["feed_xy"], 180)
        self.assertLessEqual(op["feed_finish"], 180)
        self.assertLessEqual(op["feed_z"], 180)


class TestDesktopFaceMill(unittest.TestCase):
    def test_16mm_2flute_face_mill_allowed_on_750w_desktop_steel(self) -> None:
        t16 = DEFAULT_TOOLS[0].model_copy(update={
            "id": "face16", "t_number": 20, "name": "Ø16 2刃刀盘", "diameter": 16,
            "flutes": 2, "flute_length": 8.0, "stickout": 30.0, "suitable_for_steel": True,
        })
        part = {
            "id": "p", "name": "p", "source": "preset", "length_x": 70, "width_y": 60,
            "thickness_z": 20, "stock_x": 70, "stock_y": 60, "stock_z": 21.5,
            "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True,
            "features": [{"id": "f_top", "name": "顶面飞面", "type": "top_face",
                          "x": 35, "y": 30, "length": 70, "width": 60, "depth": 1}],
        }
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "fluidnc_servo_750w",
            "include_flip_setup": False, "tools": [t16.model_dump()],
        }).json()
        self.assertTrue(res["can_export"])
        op = res["operations"][0]
        self.assertEqual(op["op_type"], "face_mill")
        self.assertEqual(op["tool_diameter"], 16.0)
        # 自动压低飞面切深的说明只是提示 → 不再涂黄（status=ok，但 messages 里仍有说明）
        self.assertEqual(op["status"], "ok")
        self.assertTrue(any("刀盘" in m for m in op["messages"]))


class TestBossStockCheck(unittest.TestCase):
    def _part(self, allow: float) -> dict:
        return {
            "id": "p", "name": "p", "source": "preset", "length_x": 100, "width_y": 80,
            "thickness_z": 20, "stock_x": 104, "stock_y": 84, "stock_z": 20 + allow + 0.5,
            "stock_top_allowance": allow, "origin_mode": "top_center",
            "material_id": "a3_steel", "dimensions_verified": True,
            "features": [
                {"id": "f_top", "name": "顶面飞面", "type": "top_face", "x": 50, "y": 40,
                 "length": 100, "width": 80, "depth": 1},
                {"id": "b1", "name": "中心圆形凸台", "type": "boss", "boss_shape": "circle",
                 "x": 50, "y": 40, "diameter": 30, "depth": 5, "through": False},
            ],
        }

    def test_boss_taller_than_stock_allowance_still_avoids_and_warns(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(1), "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        self.assertFalse(res["can_export"], "凸台超过毛坯必须爆红拦截，不能导出")
        boss_op = next(o for o in res["operations"] if o["op_type"] == "boss_mill")
        self.assertFalse(boss_op["skipped"], "不能跳过凸台工序；飞面抬 Z 避让、凸台仍按轮廓加工")
        self.assertTrue([s for s in res["toolpath_segments"] if s["op_id"] == boss_op["id"]], "凸台刀路应保留")
        chk = next(c for c in res["safety_checks"] if c["id"] == "chk_boss_stock")
        self.assertEqual(chk["status"], "error")
        self.assertIn("超过毛坯", chk["title"])
        self.assertIn("物理上做不出来", chk["detail"])
        # 飞面必须避开凸台：不能从凸台中心飞过（抬 Z）
        face = next(o for o in res["operations"] if o["op_type"] == "face_mill")
        fsegs = [s for s in res["toolpath_segments"] if s["op_id"] == face["id"] and s["kind"] == "cut"]
        self.assertGreater(
            min(math.hypot((s["x1"] + s["x2"]) / 2, (s["y1"] + s["y2"]) / 2) for s in fsegs), 20.0
        )
        self.assertFalse(res.get("warning_paths"), "凸台没有被跳过，不应有红色跳过轮廓")

    def test_boss_fits_when_stock_allowance_is_enough(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(5), "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        self.assertFalse(any(c["id"] == "chk_boss_stock" for c in res["safety_checks"]))


class TestAutoOuterContour(unittest.TestCase):
    def _flange(self, with_contour: bool = False) -> dict:
        feats = [
            {"id": "f_top", "name": "顶面飞面", "type": "top_face", "x": 50, "y": 50,
             "length": 100, "width": 100, "depth": 1},
            {"id": "f_h1", "name": "中心螺旋镗 Ø28", "type": "hole", "x": 50, "y": 50,
             "diameter": 28, "depth": 18, "through": True, "hole_strategy": "helical_bore"},
            {"id": "f_h2", "name": "Ø8.5 孔1", "type": "hole", "x": 50, "y": 15,
             "diameter": 8.5, "depth": 18, "through": True},
            {"id": "f_h3", "name": "Ø8.5 孔2", "type": "hole", "x": 85, "y": 50,
             "diameter": 8.5, "depth": 18, "through": True},
            {"id": "f_h4", "name": "Ø8.5 孔3", "type": "hole", "x": 50, "y": 85,
             "diameter": 8.5, "depth": 18, "through": True},
            {"id": "f_h5", "name": "Ø8.5 孔4", "type": "hole", "x": 15, "y": 50,
             "diameter": 8.5, "depth": 18, "through": True},
        ]
        if with_contour:
            feats.append({"id": "f_contour", "name": "外轮廓精修", "type": "contour",
                          "x": 50, "y": 50, "length": 100, "width": 100, "depth": 18,
                          "through": True})
        return {
            "id": "p", "name": "圆形法兰", "source": "preset", "part_shape": "circular",
            "length_x": 100, "width_y": 100, "thickness_z": 18,
            "stock_shape": "rectangular", "stock_x": 100, "stock_y": 100, "stock_z": 19,
            "stock_top_allowance": 1, "origin_mode": "top_center",
            "material_id": "a3_steel", "dimensions_verified": True, "features": feats,
        }

    def test_circular_flange_without_contour_gets_auto_outer_contour(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._flange(), "machine_id": "fluidnc_servo_750w", "include_flip_setup": False,
        }).json()
        contours = [o for o in res["operations"] if o["op_type"] == "contour_finish"]
        self.assertEqual(len(contours), 1)
        self.assertIn("外轮廓", contours[0]["feature_name"])
        self.assertTrue(res["can_export"])

    def test_existing_contour_is_not_duplicated(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._flange(with_contour=True), "machine_id": "fluidnc_servo_750w",
            "include_flip_setup": False,
        }).json()
        contours = [o for o in res["operations"] if o["op_type"] == "contour_finish"]
        self.assertEqual(len(contours), 1)
        self.assertEqual(contours[0]["feature_name"], "外轮廓精修")


class TestAutoContourAllShapes(unittest.TestCase):
    def _part(self, shape: str, sx: float = 104, sy: float = 84) -> dict:
        p = {
            "id": "p", "name": shape, "source": "preset", "part_shape": shape,
            "length_x": 100, "width_y": 80, "thickness_z": 20,
            "stock_shape": "rectangular", "stock_x": sx, "stock_y": sy, "stock_z": 21.5,
            "stock_top_allowance": 1, "origin_mode": "top_center",
            "material_id": "a3_steel", "dimensions_verified": True,
            "features": [{"id": "f_top", "name": "顶面飞面", "type": "top_face",
                          "x": 50, "y": 40, "length": 100, "width": 80, "depth": 1}],
        }
        if shape == "freeform":
            p["outline_points"] = [[0, 0], [100, 0], [100, 30], [60, 40], [100, 80], [0, 80]]
        return p

    def test_every_non_rectangular_shape_gets_an_outer_contour(self) -> None:
        for shape in ("circular", "l_shaped", "clamp_profile", "freeform"):
            with self.subTest(shape=shape):
                res = TestClient(app).post("/api/plan", json={
                    "part": self._part(shape), "machine_id": "mitsubishi_m70_manual",
                    "include_flip_setup": False,
                }).json()
                self.assertTrue(res["can_export"], res.get("safety_checks"))
                self.assertTrue(any(o["op_type"] == "contour_finish" for o in res["operations"]))

    def test_rectangular_with_side_stock_margin_gets_outer_contour(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part("rectangular"), "machine_id": "mitsubishi_m70_manual",
            "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        self.assertTrue(any(o["op_type"] == "contour_finish" for o in res["operations"]))

    def test_rectangular_exact_stock_does_not_add_empty_contour(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part("rectangular", 100, 80), "machine_id": "mitsubishi_m70_manual",
            "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        self.assertFalse(any(o["op_type"] == "contour_finish" for o in res["operations"]))

    def test_cylindrical_round_stock_same_diameter_does_not_add_contour(self) -> None:
        p = self._part("circular")
        p.update({"stock_shape": "cylindrical", "stock_diameter": 80.0})
        res = TestClient(app).post("/api/plan", json={
            "part": p, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        self.assertFalse(any(o["op_type"] == "contour_finish" for o in res["operations"]))


class TestCircularContourClearsStockCorners(unittest.TestCase):
    def test_circular_flange_clears_rectangular_stock_corners(self) -> None:
        part = {
            "id": "p", "name": "圆形法兰", "source": "preset", "part_shape": "circular",
            "length_x": 100, "width_y": 100, "thickness_z": 18,
            "stock_shape": "rectangular", "stock_x": 100, "stock_y": 100, "stock_z": 19,
            "stock_top_allowance": 1, "origin_mode": "top_center",
            "material_id": "a3_steel", "dimensions_verified": True,
            "features": [
                {"id": "f_top", "name": "顶面飞面", "type": "top_face", "x": 50, "y": 50,
                 "length": 100, "width": 100, "depth": 1},
                {"id": "f_h1", "name": "中心孔", "type": "hole", "x": 50, "y": 50,
                 "diameter": 28, "depth": 18, "through": True, "hole_strategy": "helical_bore"},
            ],
        }
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        op = next(o for o in res["operations"] if o["op_type"] == "contour_finish")
        r = op["tool_diameter"] / 2.0
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"] and s["kind"] != "rapid"]
        # 采样所有外轮廓刀路段（含圆弧），确认方毛坯的角点落在刀具半径内
        pts: list[tuple[float, float]] = []
        for s in segs:
            if "arc" in s["kind"] and s.get("i") is not None:
                cx, cy = s["x1"] + s["i"], s["y1"] + s["j"]
                rad = math.hypot(s["i"], s["j"])
                a1 = math.atan2(s["y1"] - cy, s["x1"] - cx)
                a2 = math.atan2(s["y2"] - cy, s["x2"] - cx)
                sweep = a2 - a1
                if s["kind"] == "arc_ccw":
                    if sweep <= 1e-5:
                        sweep += 2 * math.pi
                elif sweep >= -1e-5:
                    sweep -= 2 * math.pi
                pts.extend((cx + rad * math.cos(a1 + sweep * t / 24), cy + rad * math.sin(a1 + sweep * t / 24)) for t in range(25))
            else:
                pts.extend((s["x1"] + (s["x2"] - s["x1"]) * t / 12, s["y1"] + (s["y2"] - s["y1"]) * t / 12) for t in range(13))
        for corner in [(49.5, 49.5), (-49.5, 49.5), (49.5, -49.5), (-49.5, -49.5)]:
            md = min(math.hypot(corner[0] - x, corner[1] - y) for x, y in pts)
            self.assertLessEqual(md, r + 0.1, f"方毛坯角点 {corner} 未被半径 {r} 的刀路覆盖：最近 {md:.2f}mm")


class TestSkipUnmachinableTriangle(unittest.TestCase):
    def _part(self) -> dict:
        cx, cy, rad = 50.0, 40.0, 10.0
        pts = [[round(cx + rad * math.cos(math.radians(a)), 2), round(cy + rad * math.sin(math.radians(a)), 2)] for a in (90, 210, 330)]
        return {
            "id": "p", "name": "三角形测试", "source": "preset", "length_x": 100, "width_y": 80,
            "thickness_z": 20, "stock_x": 104, "stock_y": 84, "stock_z": 21.5,
            "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True,
            "features": [{
                "id": "f_tri", "name": "小三角形型腔", "type": "pocket", "x": cx, "y": cy,
                "length": 20, "width": 17.32, "depth": 3, "corner_radius": 0,
                "polygon_points": pts, "enabled": True,
            }],
        }

    def test_small_triangle_is_skipped_marked_red_not_forced(self) -> None:
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(), "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        tri = next(o for o in res["operations"] if o["feature_id"] == "f_tri")
        self.assertTrue(tri["skipped"])
        self.assertEqual(tri["status"], "error")
        self.assertIn("已跳过该工序", tri["messages"][0])
        self.assertTrue(res["can_export"], "跳过项只警告，其余工序仍可导出")
        self.assertTrue(any(c["id"] == "chk_skipped" and c["status"] == "warn" for c in res["safety_checks"]))
        self.assertEqual(len(res["warning_paths"]), 3, "三角形三边应生成红色轮廓提示线")
        self.assertTrue(all(s["op_id"] == tri["id"] for s in res["warning_paths"]))
        self.assertEqual(sum(1 for s in res["toolpath_segments"] if s["op_id"] == tri["id"]), 0)
        self.assertTrue(res["gcode_files"], "其余工序仍生成 G 代码（chk_skipped 为警告）")
        self.assertTrue(all("小三角形型腔" not in g["operations_summary"] for g in res["gcode_files"]))

    def test_large_sharp_triangle_is_also_skipped_for_sharp_corners(self) -> None:
        part = self._part()
        part["features"][0]["polygon_points"] = [
            [round(50 + (p[0] - 50) * 2.0, 2), round(40 + (p[1] - 40) * 2.0, 2)]
            for p in part["features"][0]["polygon_points"]
        ]
        part["features"][0]["length"] = 40
        part["features"][0]["width"] = 34.64
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        tri = next(o for o in res["operations"] if o["feature_id"] == "f_tri")
        self.assertTrue(tri["skipped"])
        self.assertIn("尖角", tri["messages"][0])
        self.assertEqual(len(res["warning_paths"]), 3)
    def test_polygon_with_legacy_corner_radius_4_but_sharp_points_still_skipped(self) -> None:
        part = self._part()
        part["features"][0]["polygon_points"] = [
            [round(50 + (p[0] - 50) * 2.0, 2), round(40 + (p[1] - 40) * 2.0, 2)]
            for p in part["features"][0]["polygon_points"]
        ]
        part["features"][0].update({"length": 40, "width": 34.64, "corner_radius": 4})
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        tri = next(o for o in res["operations"] if o["feature_id"] == "f_tri")
        self.assertTrue(tri["skipped"])
        self.assertIn("内角圆弧不足", tri["messages"][0])





class TestFaceMillBossAvoidance(unittest.TestCase):
    def test_face_mill_does_not_mow_down_centered_boss(self) -> None:
        part = {
            "id": "p", "name": "带凸台零件", "source": "preset", "length_x": 100, "width_y": 100,
            "thickness_z": 20, "stock_x": 100, "stock_y": 100, "stock_z": 25,
            "stock_top_allowance": 5, "origin_mode": "top_center",
            "material_id": "a3_steel", "dimensions_verified": True,
            "features": [
                {"id": "f_top", "name": "顶面飞面", "type": "top_face", "x": 50, "y": 50,
                 "length": 100, "width": 100, "depth": 5, "through": False},
                {"id": "b1", "name": "中心圆形凸台", "type": "boss", "boss_shape": "circle",
                 "x": 50, "y": 50, "diameter": 30, "depth": 5, "through": False},
            ],
        }
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        face = next(o for o in res["operations"] if o["op_type"] == "face_mill")
        boss_r = 15.0
        tool_r = face["tool_diameter"] / 2.0
        cut_segs = [s for s in res["toolpath_segments"] if s["op_id"] == face["id"] and s["kind"] != "rapid"]
        self.assertTrue(cut_segs)
        # 所有飞面切削段到凸台中心的距离都必须 ≥ 凸台半径+刀半径，不能扫到凸台
        for s in cut_segs:
            x1, y1, x2, y2 = s["x1"], s["y1"], s["x2"], s["y2"]
            dx, dy = x2 - x1, y2 - y1
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 < 1e-9 else max(0.0, min(1.0, (-x1 * dx - y1 * dy) / L2))
            self.assertGreaterEqual(math.hypot(x1 + t * dx, y1 + t * dy), boss_r + tool_r - 0.05)


class TestRectRoundedOuterContour(unittest.TestCase):
    def test_rect_edge_fillet_outer_contour_is_rounded(self) -> None:
        part = {
            "id": "p", "name": "圆角矩形", "source": "preset", "part_shape": "rectangular",
            "length_x": 100, "width_y": 80, "thickness_z": 20,
            "stock_x": 104, "stock_y": 84, "stock_z": 21.5, "stock_top_allowance": 1,
            "origin_mode": "top_center", "material_id": "a3_steel", "dimensions_verified": True,
            "edge_fillet": 5,
            "features": [{"id": "f_top", "name": "顶面飞面", "type": "top_face",
                          "x": 50, "y": 40, "length": 100, "width": 80, "depth": 1}],
        }
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        contour = next(o for o in res["operations"] if o["op_type"] == "contour_finish")
        fin = [s for s in res["toolpath_segments"] if s["op_id"] == contour["id"] and s["kind"] == "cut" and s.get("pass_role") == "finish"]
        self.assertGreater(len(fin), 20, "带 R5 的矩形外轮廓应是多段圆弧逼近，不是 4 个尖角点")
        corner_tx, corner_ty = 45.0, 35.0
        r_off = 5.0 + contour["tool_diameter"] / 2.0
        self.assertTrue(
            any(abs(math.hypot(s["x1"] - corner_tx, s["y1"] - corner_ty) - r_off) < 0.4 for s in fin),
            "外轮廓应沿 R5 + 刀半径的圆角路径走",
        )


class TestRampAngleOverride(unittest.TestCase):
    def _part(self) -> dict:
        return {
            "id": "p", "name": "p", "source": "preset", "length_x": 100, "width_y": 80,
            "thickness_z": 20, "stock_x": 104, "stock_y": 84, "stock_z": 21.5,
            "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True,
            "features": [{"id": "pk", "name": "型腔", "type": "pocket", "x": 50, "y": 40,
                          "length": 40, "width": 30, "depth": 5, "corner_radius": 5}],
        }

    def _ramp_angle(self, ramp_angle: float | None) -> float:
        overrides = [] if ramp_angle is None else [{"feature_id": "pk", "ramp_angle_deg": ramp_angle}]
        res = TestClient(app).post("/api/plan", json={
            "part": self._part(), "machine_id": "mitsubishi_m70_manual",
            "include_flip_setup": False, "overrides": overrides,
        }).json()
        op = next(o for o in res["operations"] if o["op_type"] == "pocket_adaptive")
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"] and s.get("pass_role") == "ramp"]
        horiz = 0.0
        dz = 0.0
        for s in segs:
            if "arc" in s["kind"] and s.get("i") is not None:
                rad = math.hypot(s["i"], s["j"])
                cx, cy = s["x1"] + s["i"], s["y1"] + s["j"]
                a1 = math.atan2(s["y1"] - cy, s["x1"] - cx)
                a2 = math.atan2(s["y2"] - cy, s["x2"] - cx)
                sw = a2 - a1
                if s["kind"] == "arc_ccw":
                    if sw <= 1e-5:
                        sw += 2 * math.pi
                elif sw >= -1e-5:
                    sw -= 2 * math.pi
                horiz += rad * abs(sw)
            else:
                horiz += math.hypot(s["x2"] - s["x1"], s["y2"] - s["y1"])
            dz += abs(s["z2"] - s["z1"])
        return math.degrees(math.atan2(dz, max(horiz, 1e-6)))

    def test_ramp_angle_changes_pocket_entry_slope(self) -> None:
        self.assertAlmostEqual(self._ramp_angle(10.0), 10.0, delta=1.5)
        self.assertAlmostEqual(self._ramp_angle(20.0), 20.0, delta=2.0)


class TestEmptyToolpathHealthWarning(unittest.TestCase):
    def test_surface_finish_without_mesh_uses_kernel_mesh(self) -> None:
        part = {
            "id": "p", "name": "空刀路测试", "source": "preset", "length_x": 100, "width_y": 80,
            "thickness_z": 20, "stock_x": 104, "stock_y": 84, "stock_z": 21.5,
            "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True,
            "features": [
                {"id": "f_top", "name": "顶面飞面", "type": "top_face", "x": 50, "y": 40,
                 "length": 100, "width": 80, "depth": 1},
                {"id": "sf", "name": "无网格曲面", "type": "surface_finish", "x": 50, "y": 40,
                 "length": 100, "width": 80, "depth": 5},
            ],
        }
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        # v0.9.42：没有导入网格时回落到 solid_kernel 的 OCC 三角化 → 3D 曲面刀路能生成
        op = next(o for o in res["operations"] if o["op_type"] == "surface_finish")
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"]]
        self.assertGreater(len(segs), 100)
        health = [c for c in res["safety_checks"] if c["id"] == "chk_toolpath_health"]
        self.assertFalse(any(c["status"] == "warn" and "空刀路" in c["detail"] for c in health))

    def test_disconnected_adjacent_cut_segments_are_reported(self) -> None:
        from app.models.schemas import PlanResponse
        from app.services.gcode_linter import lint_gcode_and_plan

        part = {
            "id": "p", "name": "p", "source": "preset", "length_x": 100, "width_y": 80,
            "thickness_z": 20, "stock_x": 104, "stock_y": 84, "stock_z": 21.5,
            "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True,
            "features": [{"id": "pk", "name": "型腔", "type": "pocket", "x": 50, "y": 40,
                          "length": 40, "width": 30, "depth": 5, "corner_radius": 5}],
        }
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        plan = PlanResponse(**res)
        segs = list(plan.toolpath_segments)
        for i in range(1, len(segs)):
            if segs[i - 1].kind != "rapid" and segs[i].kind != "rapid":
                segs[i] = segs[i].model_copy(update={"x1": segs[i].x1 + 5.0})
                break
        checks, _can = lint_gcode_and_plan(
            part=PartModel(**part), machine=plan.machine, tool_change_mode=plan.tool_change_mode,
            operations=plan.operations, gcode_files=plan.gcode_files, segments=segs,
        )
        health = next(c for c in checks if c.id == "chk_toolpath_health")
        self.assertEqual(health.status, "warn")
        self.assertIn("无法连接", health.detail)


class TestPocketCornerRFidelity(unittest.TestCase):
    def test_large_corner_radius_is_not_capped_at_45_percent(self) -> None:
        part = {
            "id": "p", "name": "大R型腔", "source": "preset", "length_x": 100, "width_y": 80,
            "thickness_z": 20, "stock_x": 104, "stock_y": 84, "stock_z": 21.5,
            "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True,
            "features": [{"id": "pk", "name": "大R型腔", "type": "pocket", "x": 50, "y": 40,
                          "length": 60, "width": 40, "depth": 6, "corner_radius": 15}],
        }
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        self.assertTrue(res["can_export"])
        op = next(o for o in res["operations"] if o["op_type"] == "pocket_adaptive")
        # 刀 Ø10 => 半径5；R15 的中心轨迹圆弧半径应为 15-5=10（旧代码被 45% 上限截成 6.75）
        radii = [
            math.hypot(s["i"], s["j"])
            for s in res["toolpath_segments"]
            if s["op_id"] == op["id"] and s["kind"] == "arc_ccw" and s.get("pass_role") == "corner"
        ]
        self.assertTrue(radii)
        self.assertAlmostEqual(max(radii), 10.0, delta=0.3)


if __name__ == "__main__":
    unittest.main()
