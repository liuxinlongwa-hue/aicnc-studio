"""全覆盖建模与刀路矩阵端到端回归测试。

覆盖：
- 普通建模：飞面铣刀盘(top_face) + 钻头(peck_drill) + 螺旋镗(helical_bore) + 外轮廓清边(contour)
- 复杂零件建模：圆角型腔(ring/adaptive) + 直槽(trochoidal) + 凸台(boss) + 刻字(engrave_text)
- 攻丝/螺纹孔：M6/M8（工业机三菱 M70 刚性攻丝 vs 桌面机 FluidNC 螺纹铣刀，含攻丝前倒角）
- 倒角与去刀痕：chamfer + anti_witness_mark + spring_pass（finish / spring 光刀角色）
- 强健性：无 NaN/Inf、无空 G 代码、全场景 /api/plan 200
"""
from __future__ import annotations

import math
import unittest

from fastapi.testclient import TestClient

from app.main import app


def _base_part(features: list[dict], *, name: str = "矩阵测试件", mat: str = "a3_steel", lz: float = 16.0) -> dict:
    return {
        "id": "p_matrix",
        "name": name,
        "source": "preset",
        "part_shape": "rectangular",
        "length_x": 120.0,
        "width_y": 80.0,
        "thickness_z": lz,
        "has_body": True,
        "has_stock": True,
        "stock_shape": "rectangular",
        "stock_x": 124.0,
        "stock_y": 84.0,
        "stock_z": lz + 1.5,
        "stock_top_allowance": 1.0,
        "origin_mode": "top_center",
        "material_id": mat,
        "dimensions_verified": True,
        "features": features,
    }


def _assert_segments_finite(tc: unittest.TestCase, segments: list[dict]) -> None:
    tc.assertTrue(segments, "toolpath_segments 不能为空")
    for s in segments:
        for k in ("x1", "y1", "z1", "x2", "y2", "z2"):
            v = float(s[k])
            tc.assertTrue(math.isfinite(v), f"出现非法坐标 {k}={v} in {s}")


class TestFullMachiningMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)
        cls.tools = cls.client.get("/api/presets").json()["default_tools"]

    def _plan(self, part: dict, machine_id: str = "mitsubishi_m70_manual") -> dict:
        r = self.client.post(
            "/api/plan",
            json={
                "part": part,
                "machine_id": machine_id,
                "tools": self.tools,
                "include_flip_setup": False,
            },
        )
        self.assertEqual(r.status_code, 200, r.text[:400])
        data = r.json()
        self.assertTrue(data["operations"], "operations 不能为空")
        _assert_segments_finite(self, data["toolpath_segments"])
        self.assertTrue(data["gcode_files"], "gcode_files 不能为空")
        return data

    def test_standard_plate_facemill_drill_bore_contour(self) -> None:
        part = _base_part([
            {"id": "f_top", "name": "顶面飞面", "type": "top_face", "x": 60, "y": 40, "length": 120, "width": 80, "depth": 1.0},
            {"id": "f_drill", "name": "钻孔 Ø6", "type": "hole", "x": 20, "y": 20, "diameter": 6.0, "depth": 16.0, "through": True, "hole_strategy": "peck_drill", "chamfer": 0.5},
            {"id": "f_bore", "name": "螺旋镗孔 Ø22", "type": "hole", "x": 60, "y": 40, "diameter": 22.0, "depth": 10.0, "through": False, "hole_strategy": "helical_bore"},
            {"id": "f_cont", "name": "外轮廓清边", "type": "contour", "x": 60, "y": 40, "length": 120, "width": 80, "depth": 16.0, "anti_witness_mark": True, "spring_pass": True},
        ])
        data = self._plan(part)
        op_types = {o["op_type"] for o in data["operations"] if not o.get("skipped")}
        self.assertIn("face_mill", op_types)
        self.assertIn("peck_drill", op_types)
        self.assertIn("helical_bore", op_types)
        self.assertIn("contour_finish", op_types)
        self.assertIn("chamfer_mill", op_types)
        # 去刀痕 / 弹簧光刀角色校验
        roles = {s.get("pass_role") for s in data["toolpath_segments"]}
        self.assertIn("finish", roles)
        self.assertIn("spring", roles)

    def test_complex_part_pockets_slot_boss_engrave(self) -> None:
        part = _base_part([
            {"id": "f_top", "name": "顶面飞面", "type": "top_face", "x": 60, "y": 40, "length": 120, "width": 80, "depth": 1.0},
            {"id": "f_pk1", "name": "常规型腔", "type": "pocket", "x": 30, "y": 40, "length": 28, "width": 20, "depth": 6.0, "corner_radius": 4.0, "pocket_strategy": "ring", "anti_witness_mark": True, "spring_pass": True},
            {"id": "f_pk2", "name": "摆线型腔", "type": "pocket", "x": 85, "y": 45, "length": 30, "width": 22, "depth": 6.0, "corner_radius": 4.0, "pocket_strategy": "adaptive", "anti_witness_mark": True},
            {"id": "f_slot", "name": "直槽", "type": "slot", "x": 60, "y": 16, "length": 40, "width": 10, "depth": 4.0, "corner_radius": 5.0, "slot_strategy": "trochoidal", "anti_witness_mark": True},
            {"id": "f_boss", "name": "圆形凸台", "type": "boss", "boss_shape": "circle", "x": 30, "y": 40, "diameter": 8.0, "depth": 4.0},
            {"id": "f_eng", "name": "刻字", "type": "engrave_text", "x": 60, "y": 70, "depth": 0.3, "engrave_text": "M70", "engrave_font_size": 8.0},
        ], mat="al_6061")
        data = self._plan(part)
        op_types = {o["op_type"] for o in data["operations"] if not o.get("skipped")}
        self.assertIn("pocket_adaptive", op_types)
        self.assertTrue("slot_trochoidal" in op_types or "slot_mill" in op_types)
        self.assertIn("boss_mill", op_types)
        self.assertIn("engrave_text", op_types)
        gcode_all = "\n".join(gf["content"] for gf in data["gcode_files"])
        self.assertIn("G90", gcode_all)
        self.assertIn("M03", gcode_all)

    def test_tapping_industrial_vs_desktop_thread_mill(self) -> None:
        part = _base_part([
            {"id": "f_top", "name": "顶面飞面", "type": "top_face", "x": 60, "y": 40, "length": 120, "width": 80, "depth": 1.0},
            {"id": "f_m6", "name": "M6 螺纹孔", "type": "hole", "x": 40, "y": 40, "diameter": 5.0, "depth": 12.0, "through": False, "thread_spec": "M6"},
            {"id": "f_m8", "name": "M8 螺纹孔", "type": "hole", "x": 80, "y": 40, "diameter": 6.8, "depth": 14.0, "through": False, "thread_spec": "M8"},
        ], mat="al_6061")
        # 工业机（三菱 M70）：攻丝 / 螺纹加工 + 底孔钻
        ind = self._plan(part, machine_id="mitsubishi_m70_manual")
        ind_ops = [o for o in ind["operations"] if not o.get("skipped")]
        self.assertTrue(any(o["thread_spec"] == "M6" for o in ind_ops))
        self.assertTrue(any(o["thread_spec"] == "M8" for o in ind_ops))
        # 桌面机（FluidNC）：无刚性攻丝 → 自动转螺纹铣刀
        dsk = self._plan(part, machine_id="fluidnc_servo_750w")
        dsk_ops = [o for o in dsk["operations"] if not o.get("skipped")]
        self.assertTrue(any("螺纹" in (o["tool_name"] + o["op_label"]) for o in dsk_ops))
        dsk_gcode = "\n".join(gf["content"] for gf in dsk["gcode_files"])
        self.assertNotIn("G84", dsk_gcode)  # 桌面机绝不允许输出刚性攻丝 G84


if __name__ == "__main__":
    unittest.main()
