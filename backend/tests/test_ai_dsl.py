"""AI 增量操作 DSL 执行与错误校验单测。"""
from __future__ import annotations

import unittest

from app.services.ai_dsl import apply_ai_dsl_ops


class TestAIDsl(unittest.TestCase):
    def test_build_plate_and_patterns_without_full_json(self) -> None:
        part, notes, errors, overrides = apply_ai_dsl_ops(
            None,
            [
                {"op": "create_plate", "length_x": 120, "width_y": 80, "thickness_z": 12, "material_id": "al_6061"},
                {"op": "add_hole_pattern", "pattern": "rectangular", "nx": 2, "ny": 2, "dx": 80, "dy": 40, "diameter": 6.0, "through": True, "name": "安装孔"},
                {"op": "add_hole_pattern", "pattern": "circular", "count": 4, "bcd": 30, "diameter": 4.0, "depth": 8.0, "name": "分度孔"},
                {"op": "add_pocket", "x": 60, "y": 40, "length": 20, "width": 16, "depth": 5, "corner_radius": 3},
                {"op": "add_slot", "x": 60, "y": 15, "length": 30, "width": 6, "depth": 4},
                {"op": "set_cam_override", "feature_id": "f_dsl_pk_1", "pocket_strategy": "adaptive"},
            ],
        )
        self.assertEqual(errors, [])
        self.assertTrue(part.has_body)
        self.assertEqual(part.material_id, "al_6061")
        self.assertEqual(len(part.features), 10)  # 4 rect + 4 circ + 1 pocket + 1 slot
        self.assertEqual(len(overrides), 1)
        self.assertTrue(notes)

    def test_incremental_modify_delete_and_structured_errors(self) -> None:
        part, _, errors, _ = apply_ai_dsl_ops(
            None,
            [
                {"op": "create_plate", "length_x": 80, "width_y": 80, "thickness_z": 10},
                {"op": "add_hole_pattern", "pattern": "single", "x": 40, "y": 40, "diameter": 10, "depth": 5},
            ],
        )
        self.assertEqual(errors, [])
        hid = part.features[0].id

        part2, notes2, errors2, _ = apply_ai_dsl_ops(
            part,
            [
                {"op": "modify_feature", "feature_id": hid, "dx": 5, "diameter": 12},
                {"op": "add_hole_pattern", "pattern": "single", "x": 2, "y": 2, "diameter": 10},  # 越界
                {"op": "delete_feature", "feature_id": "not_exist"},
            ],
        )
        self.assertEqual(part2.features[0].x, 45.0)
        self.assertEqual(part2.features[0].diameter, 12.0)
        self.assertEqual(len(errors2), 2)
        self.assertTrue(any("超出板料边界" in e for e in errors2))
        self.assertTrue(any("未找到特征" in e for e in errors2))
        self.assertTrue(notes2)

    def test_extended_primitives_boss_engrave_edges_shell_clear(self) -> None:
        part, _, errors, _ = apply_ai_dsl_ops(
            None,
            [
                {"op": "create_plate", "length_x": 100, "width_y": 80, "thickness_z": 15},
                {"op": "add_boss", "boss_shape": "circle", "diameter": 24, "depth": 6},
                {"op": "add_boss", "boss_shape": "rect", "length": 20, "width": 14, "depth": 4, "x": 25, "y": 25},
                {"op": "add_engrave_text", "text": "AICNC", "font_size": 8, "depth": 0.3},
                {"op": "set_part_edges", "edge_fillet": 3, "top_fillet": 1, "edge_chamfer": 0.5},
                {"op": "add_shell", "wall_thickness": 2.5},
            ],
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(part.features), 4)
        self.assertEqual(part.edge_fillet, 3.0)
        self.assertEqual(part.top_fillet, 1.0)
        engrave = next(f for f in part.features if f.type == "engrave_text")
        self.assertEqual(engrave.engrave_text, "AICNC")
        self.assertEqual(engrave.engrave_font_size, 8.0)

        cleared, _, err_c, _ = apply_ai_dsl_ops(part, [{"op": "clear_document"}])
        self.assertEqual(err_c, [])
        self.assertFalse(cleared.has_body)
        self.assertFalse(cleared.has_stock)
        self.assertEqual(cleared.features, [])


if __name__ == "__main__":
    unittest.main()
