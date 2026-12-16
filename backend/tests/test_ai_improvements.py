"""本轮 AI 智能性与导入/雕刻改进的回归测试。"""

from __future__ import annotations

import asyncio
import json
import struct
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.data.presets import DEFAULT_TOOLS, MACHINES, MATERIALS
from app.main import app
from app.models.schemas import AIProviderConfig, FeatureItem, PartModel
from app.services import ai_service
from app.services.ai_service import _guard_rebuild_against_regression, _reasoning_effort_for
from app.services.cad_compiler import apply_atomic_operations, compile_parametric_spec
from app.services.engraving import _chaikin_smooth_closed


def _slot_part(depth: float = 2.0) -> PartModel:
    p = PartModel(id="p_span_tests", name="贯通槽测试板", length_x=120, width_y=80, thickness_z=20)
    feats = compile_parametric_spec(
        {
            "shape": "slot",
            "span_axis": "x",
            "width": 8,
            "depth": depth,
            "pattern": {"kind": "linear", "count": 3, "angle_deg": 90, "spread": True, "margin": 10},
        },
        p,
        id_prefix="f_span",
    )
    p.features = [FeatureItem(id="f_top", name="顶面飞面", type="top_face", x=60, y=40, length=120, width=80, depth=1)] + feats
    return p


class TestSpanSlots(unittest.TestCase):
    def test_three_x_span_slots_are_open_and_evenly_spread(self) -> None:
        p = _slot_part()
        self.assertEqual(len(p.features), 4)
        ys = []
        for f in p.features[1:]:
            self.assertEqual(f.type, "slot")
            self.assertEqual(f.span_axis, "x")
            self.assertEqual(f.slot_strategy, "linear_ramp")
            self.assertEqual(f.length, 120.0)
            xs = [q[0] for q in f.polygon_points]
            self.assertAlmostEqual(min(xs), 0.0, places=2)
            self.assertAlmostEqual(max(xs), 120.0, places=2)
            self.assertEqual(f.engrave_strokes[0][0][0], 0.0)
            self.assertEqual(f.engrave_strokes[0][-1][0], 120.0)
            ys.append(f.y)
        self.assertEqual(len(set(ys)), 3)
        self.assertAlmostEqual(ys[0], 10.0, places=1)
        self.assertAlmostEqual(ys[2], 70.0, places=1)

    def test_sanitize_does_not_shrink_span_slot(self) -> None:
        p = _slot_part()
        out, notes = ai_service._sanitize_ai_part(p)
        for f in out.features[1:]:
            self.assertEqual(f.length, 120.0)
            self.assertEqual(min(q[0] for q in f.polygon_points), 0.0)
            self.assertEqual(max(q[0] for q in f.polygon_points), 120.0)

    def test_span_slot_plan_spans_full_x_and_cuts_only_2mm(self) -> None:
        p = _slot_part()
        res = TestClient(app).post(
            "/api/plan",
            json={
                "part": p.model_dump(),
                "machine_id": "mitsubishi_m70_manual",
                "tool_change_mode": "split_by_tool",
                "include_flip_setup": False,
                "include_dry_run_trace": False,
            },
        ).json()
        self.assertTrue(res["can_export"])
        slot_ops = [o for o in res["operations"] if o["op_type"] == "slot_mill"]
        self.assertEqual(len(slot_ops), 3)
        for op in slot_ops:
            ss = [s for s in res["toolpath_segments"] if s["op_id"] == op["id"] and s["kind"] == "cut"]
            # 贯通槽刀路两端必须超程出边界（刀半径 + 2mm），不能正好停在 0 / 120 边界上
            self.assertLess(min(min(s["x1"], s["x2"]) for s in ss), -0.5)
            self.assertGreater(max(max(s["x1"], s["x2"]) for s in ss), 120.5)
            self.assertGreaterEqual(min(s["z2"] for s in ss), -2.2)

    def test_offline_user_phrase_creates_three_x_span_slots(self) -> None:
        cfg = AIProviderConfig(provider="deepseek", base_url="https://api.deepseek.com", api_key="", model="deepseek-flash")
        with patch.object(ai_service, "get_server_default_ai_config", return_value=cfg):
            res = asyncio.run(
                ai_service.build_part_from_prompt("沿着X轴从工件最左边到右边铣槽，2毫米深，三个槽", None, None)
            )
        slots = [f for f in res.part.features if f.type == "slot"]
        self.assertEqual(len(slots), 3)
        for f in slots:
            self.assertEqual(f.span_axis, "x")
            self.assertEqual(f.depth, 2.0)
            self.assertEqual(f.x, 60.0)
        self.assertEqual(len({f.y for f in slots}), 3)

    def test_span_y_slot_goes_from_front_to_back(self) -> None:
        p = PartModel(id="p_spany", name="y", length_x=100, width_y=80, thickness_z=20)
        fs = compile_parametric_spec({"shape": "slot", "span_axis": "y", "width": 6, "depth": 2, "x": 30}, p, "f_sy")
        self.assertEqual(fs[0].span_axis, "y")
        ys = [q[1] for q in fs[0].polygon_points]
        self.assertAlmostEqual(min(ys), 0.0, places=2)
        self.assertAlmostEqual(max(ys), 80.0, places=2)
        self.assertEqual(fs[0].engrave_strokes[0][0][1], 0.0)
        self.assertEqual(fs[0].engrave_strokes[0][-1][1], 80.0)


class TestRegressionGuard(unittest.TestCase):
    def test_missing_features_and_state_are_kept_when_not_asked_to_delete(self) -> None:
        old = PartModel(
            id="p_guard", name="guard", length_x=100, width_y=80, thickness_z=20,
            edge_fillet=3.0, has_stock=False,
            features=[
                FeatureItem(id="a", name="孔A", type="hole", x=20, y=20, diameter=8, depth=20, through=True),
                FeatureItem(id="b", name="槽B", type="slot", x=60, y=40, length=30, width=8, depth=5),
            ],
        )
        new = old.model_copy(deep=True)
        new.edge_fillet = 0.0
        new.has_stock = True
        new.features = [old.features[0].model_copy(deep=True)]  # 丢了槽 B
        got, notes = _guard_rebuild_against_regression(old, new, "把孔A改成 Ø10")
        self.assertTrue(any("疑似复原" in n for n in notes))
        self.assertEqual({f.id for f in got.features}, {"a", "b"})
        self.assertFalse(got.has_stock)
        self.assertEqual(got.stock_x, got.length_x)

    def test_explicit_delete_allows_removing_feature(self) -> None:
        old = PartModel(id="p_guard2", name="guard", length_x=100, width_y=80, thickness_z=20,
                        features=[FeatureItem(id="a", name="孔A", type="hole", x=20, y=20, diameter=8, depth=20, through=True)])
        new = old.model_copy(deep=True)
        new.features = []
        got, notes = _guard_rebuild_against_regression(old, new, "删除孔A")
        self.assertEqual(got.features, [])


class TestOverrideAndReasoning(unittest.TestCase):
    def _live(self, content_obj: dict):
        fake = type("FakeResp", (), {"status_code": 200, "json": lambda self: {
            "model": "deepseek-flash",
            "choices": [{"message": {"content": json.dumps(content_obj)}}],
        }})()
        mock = AsyncMock(return_value=fake)
        part = PartModel(id="p_rv", name="rv", length_x=100, width_y=80, thickness_z=20,
                         features=[FeatureItem(id="f1", name="型腔", type="pocket", x=50, y=40, length=30, width=20, depth=6, corner_radius=4)])
        args = dict(
            part=part, selected=[part.features[0]], geom_refs=[],
            user_prompt="转速改 1200，进给 200，每层 0.8，开弹簧光刀", mode="modify",
            machine=MACHINES["mitsubishi_m70_manual"], material=MATERIALS["a3_steel"], tools=DEFAULT_TOOLS,
            provider="deepseek", base_url="https://api.deepseek.com", api_key="k", model="deepseek-flash",
            temperature=0.15, reasoning_effort="high",
        )
        with patch.object(ai_service, "_post_chat_completions_with_retry", mock):
            res = asyncio.run(ai_service._call_live_llm_for_features(**args))
        return res, mock

    def test_override_scope_accepts_process_parameters(self) -> None:
        res, mock = self._live({"summary": "已改参数", "patches": [
            {"target_scope": "override", "feature_id": "f1", "field": "rpm", "new_value": 1200},
            {"target_scope": "override", "feature_id": "f1", "field": "feed_xy", "new_value": 200},
            {"target_scope": "override", "feature_id": "f1", "field": "step_down", "new_value": 0.8},
            {"target_scope": "override", "feature_id": "f1", "field": "spring_pass", "new_value": True},
            {"target_scope": "override", "feature_id": "f1", "field": "hole_strategy", "new_value": "not-a-strategy"},
        ], "findings": []})
        self.assertIsNotNone(res)
        self.assertEqual([p.field for p in res.patches], ["rpm", "feed_xy", "step_down", "spring_pass"])
        self.assertTrue(all(p.target_scope == "override" for p in res.patches))
        self.assertEqual(res.patches[0].new_value, 1200)

    def test_reasoning_effort_defaults_high(self) -> None:
        cfg = AIProviderConfig(provider="deepseek", base_url="https://api.deepseek.com")
        self.assertEqual(cfg.reasoning_effort, "high")
        self.assertEqual(_reasoning_effort_for(cfg), "high")
        self.assertEqual(cfg.model_dump()["reasoning_effort"], "high")

    def test_review_payload_uses_reasoning_effort_high(self) -> None:
        _, mock = self._live({"summary": "OK", "patches": [], "findings": []})
        payload = mock.call_args.args[2]
        self.assertEqual(payload["reasoning_effort"], "high")


class TestSTLImportFix(unittest.TestCase):
    def _make_grid_stl(self, n: int = 180) -> tuple[bytes, float, float, float]:
        import numpy as np
        xs, ys = np.meshgrid(np.linspace(0, 44.0, n + 1), np.linspace(0, 33.0, n + 1))
        zs = 1.2 + 0.05 * np.sin(xs) * np.cos(ys)
        tris = []
        for iy in range(n):
            for ix in range(n):
                a = (ix * (n + 1) + iy, (ix + 1) * (n + 1) + iy, ix * (n + 1) + iy + 1)
                b = ((ix + 1) * (n + 1) + iy, (ix + 1) * (n + 1) + iy + 1, ix * (n + 1) + iy + 1)
                for tri in (a, b):
                    tris.append([(float(xs.ravel()[q]), float(ys.ravel()[q]), float(zs.ravel()[q])) for q in tri])
        arr = np.array(tris, dtype="<f4")
        header = b"AICNC test grid STL".ljust(80, b" ")
        buf = bytearray(header + struct.pack("<I", len(tris)))
        dtype = np.dtype([("normal", "<f4", (3,)), ("vertices", "<f4", (3, 3)), ("attr", "<u2")])
        buf += b"\x00" * (len(tris) * dtype.itemsize)
        a = np.frombuffer(buf, dtype=dtype, offset=84)
        a["vertices"] = arr
        return bytes(buf), 44.0, 33.0, 1.2

    def test_large_stl_simplifies_contiguously_instead_of_random_sampling(self) -> None:
        b, lx, ly, lz = self._make_grid_stl(180)
        from app.services.step_parser import _parse_stl_mesh_and_bbox
        r = _parse_stl_mesh_and_bbox(b)
        self.assertIsNotNone(r)
        rlx, rly, rlz, pos = r
        self.assertAlmostEqual(rlx, lx, places=2)
        self.assertAlmostEqual(rly, ly, places=2)
        self.assertAlmostEqual(rlz, 0.099997, places=2)
        ntri = len(pos) // 9
        self.assertLessEqual(ntri, 30000)
        self.assertGreater(ntri, 5000)

    def _make_box_stl(self, lx: float, ly: float, lz: float) -> bytes:
        import numpy as np
        faces = [
            [(0,0,0),(lx,0,0),(lx,ly,0),(0,ly,0)],
            [(0,0,lz),(lx,ly,lz),(lx,0,lz),(0,ly,lz)],
            [(0,0,0),(0,ly,0),(0,ly,lz),(0,0,lz)],
            [(lx,0,0),(lx,0,lz),(lx,ly,lz),(lx,ly,0)],
            [(0,0,0),(0,0,lz),(lx,0,lz),(lx,0,0)],
            [(0,ly,0),(lx,ly,0),(lx,ly,lz),(0,ly,lz)],
        ]
        tris = []
        for f in faces:
            tris += [(f[0], f[1], f[2]), (f[0], f[2], f[3])]
        arr = np.array(tris, dtype="<f4")
        header = b"AICNC thin box STL".ljust(80, b" ")
        dtype = np.dtype([("normal", "<f4", (3,)), ("vertices", "<f4", (3, 3)), ("attr", "<u2")])
        buf = bytearray(header + struct.pack("<I", len(tris))) + b"\x00" * (len(tris) * dtype.itemsize)
        a = np.frombuffer(buf, dtype=dtype, offset=84)
        a["vertices"] = arr
        return bytes(buf)

    def test_thin_stl_keeps_real_thickness_not_5mm(self) -> None:
        from app.services.step_parser import parse_uploaded_3d_model
        b = self._make_box_stl(44.0, 33.0, 1.2)
        part, notes = parse_uploaded_3d_model("thin.stl", b)
        self.assertAlmostEqual(part.thickness_z, 1.2, places=2)
        self.assertAlmostEqual(part.length_x, 44.0, places=2)


class TestModelingOpsAndEngraving(unittest.TestCase):
    def test_update_feature_supports_corner_radius_and_booleans(self) -> None:
        p = PartModel(id="p_ops", name="ops", length_x=100, width_y=80, thickness_z=20,
                      features=[FeatureItem(id="h", name="孔", type="hole", x=20, y=20, diameter=8, depth=5)])
        q, _ = apply_atomic_operations(p, [
            {"op": "update_feature", "feature_id": "h", "corner_radius": 1.5, "anti_witness_mark": False},
            {"op": "array_feature", "feature_id": "h", "count": 3, "spacing": 20, "angle_deg": 0},
        ])
        self.assertEqual(q.features[0].anti_witness_mark, False)
        self.assertEqual(len(q.features), 4)
        self.assertEqual([round(f.x, 1) for f in q.features], [20.0, 40.0, 60.0, 80.0])

    def test_mirror_feature_creates_one_mirrored_copy(self) -> None:
        p = PartModel(id="p_ops2", name="ops", length_x=100, width_y=80, thickness_z=20,
                      features=[FeatureItem(id="h", name="孔", type="hole", x=20, y=20, diameter=8, depth=5)])
        q, _ = apply_atomic_operations(p, [{"op": "mirror_feature", "feature_id": "h", "axis": "x"}])
        self.assertEqual(len(q.features), 2)
        self.assertEqual((q.features[1].x, q.features[1].y), (80.0, 20.0))

    def test_chaikin_smoothing_adds_vertices_and_keeps_closed_shape(self) -> None:
        pts = [[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [10.0, 10.0, 0.0], [0.0, 10.0, 0.0]]
        out = _chaikin_smooth_closed(pts, 1)
        self.assertGreater(len(out), len(pts))
        self.assertTrue(all(len(p) == 3 for p in out))


if __name__ == "__main__":
    unittest.main()
