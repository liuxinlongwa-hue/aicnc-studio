"""第 3 轮（AI 门槛 / 多步 Agent / 新机床方言 / 3D 曲面）的回归测试。"""

from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.data.presets import DEFAULT_TOOLS, MACHINES, MATERIALS
from app.main import app
from app.models.schemas import AIProviderConfig, FeatureItem, PartModel
from app.services import agent_service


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
        self.assertEqual([o["op_type"] for o in r["operations"]], ["surface_finish"])
        cuts = [s for s in r["toolpath_segments"] if s["kind"] == "cut"]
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


if __name__ == "__main__":
    unittest.main()
