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

    def test_side_boss_not_projected_as_top_obstacle_for_face_mill(self) -> None:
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
        boss = next(o for o in res["operations"] if o["op_type"] == "boss_mill")
        self.assertTrue(boss.get("skipped"))
        face = next(o for o in res["operations"] if o["op_type"] == "face_mill")
        fsegs = [s for s in res["toolpath_segments"] if s["op_id"] == face["id"] and s["kind"] == "cut"]
        import math
        md = min(math.hypot((s["x1"] + s["x2"]) / 2, (s["y1"] + s["y2"]) / 2) for s in fsegs)
        self.assertLess(md, 15.0, "侧面凸台不该投影成顶面障碍，否则顶面会留一块白色矩形岛")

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

    def test_side_boss_contour_wraps_around_its_top_footprint(self) -> None:
        part = _part([
            {"id": "f_top", "name": "顶面", "type": "top_face", "x": 50, "y": 40,
             "length": 100, "width": 80, "depth": 1},
            {"id": "f_boss", "name": "前侧面圆凸台", "type": "boss", "boss_shape": "circle",
             "x": 50, "y": 10, "diameter": 8, "depth": 5,
             "sketch_plane_id": "face_front", "sketch_plane_is_side": True, "enabled": True},
        ])
        res = TestClient(app).post("/api/plan", json={
            "part": part, "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        contour = next(o for o in res["operations"] if o["op_type"] == "contour_finish")
        segs = [s for s in res["toolpath_segments"] if s["op_id"] == contour["id"]]
        pts = [(s["x1"], s["y1"]) for s in segs] + [(s["x2"], s["y2"]) for s in segs]
        # 前侧面基准外轮廓约 y=-45.1；凸台深 5 → 绕行处应到 y≈-50.1
        near_boss = [y for x, y in pts if abs(x) < 15 and y < -46]
        self.assertTrue(near_boss, "外轮廓应绕到侧面凸台外侧，而不是直穿")
        self.assertLess(min(near_boss), -48.5, "绕行路径应包含凸台深度")
        self.assertTrue(any(y > -45.5 for x, y in pts if x < -20), "非凸台区仍应回到基准外轮廓")
        self.assertEqual(res.get("warning_paths", []), [], "跳过的侧面凸台不应在顶面画红框")
        # 凸台 y=10、Ø8 → 高度 Z 6~14；只有对应 z 层应绕行，上下层照常贴原轮廓
        by_z: dict[float, float] = {}
        for s2 in segs:
            z2 = round(s2["z1"], 1)
            mn = min(s2["y1"], s2["y2"])
            by_z[z2] = min(by_z.get(z2, 1e9), mn)
        wrapped = {z2 for z2, mn in by_z.items() if mn < -46.5 and z2 < 0}
        flat = {z2 for z2, mn in by_z.items() if mn > -46 and z2 < 0}
        self.assertTrue(wrapped, "凸台高度内的 Z 层应绕行")
        self.assertTrue(flat, "凸台上方/下方层不应整列都绕开，应贴原轮廓")


if __name__ == "__main__":
    unittest.main()
