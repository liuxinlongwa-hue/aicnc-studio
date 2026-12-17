"""侧面 2D 草图特征：建模允许，三轴无法侧向下刀 → 红标跳过，其余照常。"""
from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.main import app


def _part(features: list[dict]) -> dict:
    return {
        "id": "p", "name": "侧面草图测试", "source": "preset", "length_x": 100, "width_y": 80,
        "thickness_z": 20, "stock_x": 104, "stock_y": 84, "stock_z": 21.5,
        "stock_top_allowance": 1, "origin_mode": "top_center", "material_id": "a3_steel",
        "dimensions_verified": True, "features": features,
    }


class TestSideSketchFeatures(unittest.TestCase):
    def test_side_pocket_is_skipped_red_but_modeling_kept(self) -> None:
        part = _part([
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
             "length": 100, "width": 80, "depth": 1},
            {"id": "f_side", "name": "侧面矩形切除", "type": "pocket", "x": 50, "y": 10,
             "length": 40, "width": 18, "depth": 5, "corner_radius": 2,
             "sketch_plane_id": "face_front", "sketch_plane_is_side": True, "enabled": True},
        ])
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        side = next(o for o in res["operations"] if o["feature_id"] == "f_side")
        self.assertTrue(side["skipped"])
        self.assertIn("侧面 2D 草图特征", side["skip_reason"])
        self.assertIn("三轴立式主轴", side["skip_reason"])
        self.assertEqual(sum(1 for s in res["toolpath_segments"] if s["op_id"] == side["id"]), 0)
        self.assertEqual(res.get("warning_paths", []), [], "侧面特征不得再按顶面 x/y 投影红色轮廓（会看起来像跑到顶部）")
        self.assertTrue(res["can_export"], "侧面特征跳过只 warn，其余工序仍可导出")
        self.assertTrue(any(c["id"] == "chk_skipped" and c["status"] == "warn" for c in res["safety_checks"]))

    def test_top_sketch_feature_is_still_machined(self) -> None:
        part = _part([
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
             "length": 100, "width": 80, "depth": 1},
            {"id": "f_top_pk", "name": "顶面矩形型腔", "type": "pocket", "x": 50, "y": 40,
             "length": 40, "width": 30, "depth": 5, "corner_radius": 3,
             "sketch_plane_id": "face_top", "enabled": True},
        ])
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        op = next(o for o in res["operations"] if o["feature_id"] == "f_top_pk")
        self.assertFalse(op.get("skipped"))
        self.assertTrue(any(s["op_id"] == op["id"] for s in res["toolpath_segments"]))

    def test_only_side_feature_does_not_say_no_features(self) -> None:
        part = {
            "id": "p", "name": "仅侧面特征", "source": "preset", "length_x": 120, "width_y": 120,
            "thickness_z": 20, "stock_x": 120, "stock_y": 120, "stock_z": 20,
            "stock_top_allowance": 0, "origin_mode": "top_center", "material_id": "a3_steel",
            "dimensions_verified": True, "has_stock": False,
            "features": [{
                "id": "f_side", "name": "前侧面圆孔", "type": "hole", "x": 50, "y": 10,
                "diameter": 20, "depth": 10, "sketch_plane_id": "face_front", "sketch_plane_is_side": True,
            }],
        }
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        noop = next(c for c in res["safety_checks"] if c["id"] == "chk_no_ops")
        self.assertIn("全被跳过", noop["title"])
        self.assertNotIn("尚未添加", noop["detail"])
        self.assertIn("侧面 2D 草图特征", noop["detail"])

    def test_side_boss_is_disabled_and_ignored(self) -> None:
        part = _part([
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
             "length": 100, "width": 80, "depth": 1},
            {"id": "b_side", "name": "侧面凸台", "type": "boss", "boss_shape": "circle",
             "x": 50, "y": 40, "diameter": 30, "depth": 5,
             "sketch_plane_id": "face_front", "sketch_plane_is_side": True},
        ])
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        # 侧面凸台已停用：不生成任何工序，也不投影到顶面
        self.assertFalse(any(o.get("feature_id") == "b_side" for o in res["operations"]))
        self.assertFalse(any(o["op_type"] == "boss_mill" for o in res["operations"]))
        face = next(o for o in res["operations"] if o["op_type"] == "face_mill")
        fsegs = [s for s in res["toolpath_segments"] if s["op_id"] == face["id"] and s["kind"] == "cut"]
        import math
        md = min(math.hypot((s["x1"] + s["x2"]) / 2, (s["y1"] + s["y2"]) / 2) for s in fsegs)
        self.assertLess(md, 15.0, "侧面凸台不再投影成顶面障碍（否则顶面会留白色矩形岛）")
        contour = next(o for o in res["operations"] if o["op_type"] == "contour_finish")
        pts = [(s["x1"], s["y1"]) for s in res["toolpath_segments"] if s["op_id"] == contour["id"]]
        self.assertFalse(any(y < -46.5 for x, y in pts if abs(x) < 15),
                         "侧面凸台停用后，外轮廓不应再按凸台绕行")
        self.assertEqual(res.get("warning_paths", []), [])

    def test_disabled_side_boss_not_counted_in_boss_stock_check(self) -> None:
        part = _part([
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
             "length": 100, "width": 80, "depth": 1},
            {"id": "top_boss", "name": "顶面凸台", "type": "boss", "boss_shape": "circle",
             "x": 50, "y": 40, "diameter": 10, "depth": 5, "enabled": True},
            {"id": "side_boss", "name": "侧面凸台", "type": "boss", "boss_shape": "circle",
             "x": 50, "y": 10, "diameter": 10, "depth": 5,
             "sketch_plane_id": "face_front", "sketch_plane_is_side": True, "enabled": True},
        ])
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        chk = next(c for c in res["safety_checks"] if c["id"] == "chk_boss_stock")
        self.assertNotIn("共 2 个", chk["detail"], "已停用的侧面凸台不应计入凸台不够高数量")
        self.assertIn("顶面凸台", chk["detail"])


if __name__ == "__main__":
    unittest.main()
